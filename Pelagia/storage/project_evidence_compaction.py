"""Lossless, resumable compaction for historical classification evidence.

This deliberately does not route old evidence through the ML-claim writer:
claim IDs attest a particular leased request and inventing one would alter the
proof carried by historical rows.  Instead, batches receive a separate,
immutable archive identity and the original JSONB is restored on demand.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any
from uuid import UUID, uuid4

import zstandard

from .preset_ml_result_spool import (
    HISTORICAL_RAW_ARCHIVE_FORMAT,
    pack_historical_rows,
)


@dataclass(frozen=True, slots=True)
class HistoricalEvidenceCompactionEstimate:
    eligible_rows: int
    eligible_oracle_result_bytes: int
    already_compacted_rows: int


@dataclass(frozen=True, slots=True)
class HistoricalEvidenceCompactionResult:
    archive_id: str | None
    compacted_rows: int
    raw_bytes: int
    compressed_bytes: int


@dataclass(frozen=True, slots=True)
class HistoricalEvidenceRangeResult(HistoricalEvidenceCompactionResult):
    next_key: str | None


class HistoricalEvidenceCompactionError(ValueError):
    """A historical evidence archive cannot be safely created or restored."""


def _historical_evidence_projection(packet: Any) -> Any:
    """Retain only the compact Review projection beside a lossless archive.

    Existing gallery queries already omit these two high-cardinality fields.
    The historical archive retains their exact values for export and detail
    hydration, while all other packet fields remain inline for legacy readers.
    """
    if not isinstance(packet, dict):
        return packet
    evidence = packet.get("evidence")
    nested = isinstance(evidence, dict)
    if not nested:
        # Older direct writes stored the model evidence packet itself rather
        # than the current envelope containing an ``evidence`` member.
        evidence = packet
    projected_evidence = dict(evidence)
    changed = False
    for key, nested_key in (("prototype", "similarities"), ("knn", "neighbors")):
        value = projected_evidence.get(key)
        if isinstance(value, dict) and nested_key in value:
            projected = dict(value)
            projected.pop(nested_key)
            projected_evidence[key] = projected
            changed = True
    if not changed:
        return packet
    return {**packet, "evidence": projected_evidence} if nested else projected_evidence


class HistoricalClassificationEvidenceCompactor:
    """Compact one independently committed batch at a time.

    Selecting rows with ``FOR UPDATE SKIP LOCKED`` makes concurrent operators
    safe: each transaction either publishes one archive and all its pointers,
    or publishes neither.  The next invocation resumes from remaining rows.
    """

    def __init__(self, repository: Any) -> None:
        self.repository = repository
        self.schema = repository.schema

    def estimate(self, *, project_id: str) -> HistoricalEvidenceCompactionEstimate:
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"""SELECT
                    count(*) FILTER (WHERE ml_claim_id IS NULL
                        AND oracle_result ? 'output'
                        AND NOT oracle_result ? 'pelagia_historical_raw_archive')::bigint AS eligible_rows,
                    coalesce(sum(octet_length(oracle_result::text)) FILTER (WHERE ml_claim_id IS NULL
                        AND oracle_result ? 'output'
                        AND NOT oracle_result ? 'pelagia_historical_raw_archive'), 0)::bigint
                        AS eligible_oracle_result_bytes,
                    count(*) FILTER (WHERE oracle_result ? 'pelagia_historical_raw_archive')::bigint
                        AS already_compacted_rows
                FROM {self.schema}.classification_evidence
                WHERE project_id=%s""",
                (project_id,),
            )
            row = cursor.fetchone()
        return HistoricalEvidenceCompactionEstimate(
            eligible_rows=int(row["eligible_rows"]),
            eligible_oracle_result_bytes=int(row["eligible_oracle_result_bytes"]),
            already_compacted_rows=int(row["already_compacted_rows"]),
        )

    def compact_batch(
        self, *, project_id: str, limit: int = 250,
        evidence_start: UUID | None = None, evidence_stop: UUID | None = None,
        after: UUID | None = None,
    ) -> HistoricalEvidenceCompactionResult:
        if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 2_000:
            raise HistoricalEvidenceCompactionError("limit must be between 1 and 2000.")
        ranged = evidence_start is not None
        if (evidence_stop is not None or after is not None) and not ranged:
            raise HistoricalEvidenceCompactionError("An evidence range requires a start.")
        scope = ""
        parameters: list[Any] = [project_id]
        lock = "FOR UPDATE SKIP LOCKED"
        if ranged:
            scope = "AND id >= %s"
            parameters.append(evidence_start)
            if evidence_stop is not None:
                scope += " AND id < %s"
                parameters.append(evidence_stop)
            if after is not None:
                scope += " AND id > %s"
                parameters.append(after)
            lock = "FOR UPDATE"
        parameters.append(limit)
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"""SELECT id,inference_run_id,oracle_result,probabilities,evidence_packet
                    FROM {self.schema}.classification_evidence
                    WHERE project_id=%s
                      AND ml_claim_id IS NULL
                      AND oracle_result ? 'output'
                      AND NOT oracle_result ? 'pelagia_historical_raw_archive'
                      {scope}
                    ORDER BY id
                    {lock}
                    LIMIT %s""",
                parameters,
            )
            selected = [dict(row) for row in cursor.fetchall()]
            if not selected:
                connection.commit()
                if ranged:
                    return HistoricalEvidenceRangeResult(None, 0, 0, 0, None)
                return HistoricalEvidenceCompactionResult(None, 0, 0, 0)
            # Keep the exact three JSONB fields so interchange/export can
            # reconstruct a row whose observable evidence is byte-for-byte
            # equivalent at JSON value level.
            archived_rows = [
                {
                    "oracle_result": row["oracle_result"],
                    "probabilities": row["probabilities"],
                    "evidence_packet": row["evidence_packet"],
                }
                for row in selected
            ]
            try:
                raw = pack_historical_rows(archived_rows)
            except (TypeError, ValueError) as exc:
                raise HistoricalEvidenceCompactionError(
                    "Historical evidence contains non-JSON data and cannot be compacted losslessly."
                ) from exc
            compressed = zstandard.ZstdCompressor(level=1, write_checksum=True).compress(raw)
            archive_id = uuid4()
            # Archives may span inference runs; no fabricated claim or run
            # ownership is recorded.  Member rows retain their original run.
            cursor.execute(
                f"""INSERT INTO {self.schema}.preset_ml_historical_result_archives
                    (id,project_id,raw_bytes,payload_zstd,format)
                    VALUES (%s,%s,%s,%s,%s)""",
                (archive_id, project_id, len(raw), compressed, HISTORICAL_RAW_ARCHIVE_FORMAT),
            )
            with cursor.copy(
                f"""COPY {self.schema}.preset_ml_historical_result_archive_members
                    (archive_id,project_id,evidence_id,row_index) FROM STDIN"""
            ) as copy:
                copy.set_types(["uuid", "uuid", "uuid", "int4"])
                project = UUID(str(project_id))
                for index, row in enumerate(selected):
                    copy.write_row((archive_id, project, UUID(str(row["id"])), index))
            projections = json.dumps([
                {"id": str(row["id"]), "evidence_packet": _historical_evidence_projection(row["evidence_packet"])}
                for row in selected
            ])
            cursor.execute(
                f"""WITH projected AS (
                    SELECT (entries.entry->>'id')::uuid AS evidence_id,
                           entries.entry->'evidence_packet' AS evidence_packet
                    FROM jsonb_array_elements(%s::jsonb) AS entries(entry)
                )
                UPDATE {self.schema}.classification_evidence evidence
                SET oracle_result=jsonb_build_object(
                    'pelagia_historical_raw_archive',
                    jsonb_build_object('archive_id', %s::text, 'index', member.row_index,
                                       'format', %s::text)
                ),
                evidence_packet=projected.evidence_packet
                FROM {self.schema}.preset_ml_historical_result_archive_members member
                JOIN projected ON projected.evidence_id=member.evidence_id
                WHERE member.archive_id=%s AND member.project_id=%s
                  AND evidence.id=member.evidence_id AND evidence.project_id=member.project_id""",
                (projections, str(archive_id), HISTORICAL_RAW_ARCHIVE_FORMAT, archive_id, project_id),
            )
            if cursor.rowcount != len(selected):
                raise HistoricalEvidenceCompactionError("Historical evidence changed during compaction.")
            connection.commit()
        if ranged:
            return HistoricalEvidenceRangeResult(
                archive_id=str(archive_id),
                compacted_rows=len(selected),
                raw_bytes=len(raw),
                compressed_bytes=len(compressed),
                next_key=str(selected[-1]["id"]),
            )
        return HistoricalEvidenceCompactionResult(
            archive_id=str(archive_id), compacted_rows=len(selected),
            raw_bytes=len(raw), compressed_bytes=len(compressed),
        )

