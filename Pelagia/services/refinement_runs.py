"""Submission of immutable, versioned ROI-refinement generations.

This service deliberately snapshots candidate records before it queues work.  A
worker therefore never needs to consult the mutable legacy candidate table to
reconstruct a requested generation.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Sequence
from types import MappingProxyType
from typing import Any
from uuid import UUID

import numpy as np

from ..storage.postgres import PostgresRepository
from ..storage.processing_runs import ProcessingRunRepository, _uuid


VERSIONED_REFINEMENT_PIPELINE_VERSION = "versioned_roi_refinement.v1"
MAX_VERSIONED_REFINEMENT_ASSETS = 16
MAX_VERSIONED_REFINEMENT_CANDIDATES_PER_ASSET = 1_000
MAX_VERSIONED_REFINEMENT_REFERENCE_BYTES_PER_ASSET = 64 * 1024 * 1024
_POLICIES = frozenset({"complete", "experiment", "refresh", "reprocess"})
_CONTENT_HASH = re.compile(r"[0-9a-f]{64}\Z")
_LOSSLESS_ARRAY_ENCODINGS = {
    "raw": "raw_ndarray_c_order",
    "zstd": "zstd_ndarray_c_order",
}
VERSIONED_REFINEMENT_FROZEN_SETTINGS = MappingProxyType({
    "algorithm": "identity_refinement",
    "identity_options": MappingProxyType({
        "overlap_reconciliation_enabled": False,
        "residual_discovery_enabled": False,
    }),
    "output": MappingProxyType({"roi_encoding": "raw", "mask_encoding": "raw"}),
})


def _canonical_json(value: Any) -> bytes:
    """Return the stable JSON representation used for content fingerprints."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


def _supported_array_dtype(value: object) -> bool:
    if not isinstance(value, str) or not value:
        return False
    try:
        return np.dtype(value).kind in {"b", "u", "i", "f"}
    except TypeError:
        return False


def _fingerprint(*, project_id: UUID, asset_id: UUID, inputs: Sequence[dict[str, Any]]) -> str:
    """Fingerprint the exact candidate records and immutable payload identities."""
    snapshot = {
        "pipeline_version": VERSIONED_REFINEMENT_PIPELINE_VERSION,
        "project_id": str(project_id),
        "asset_id": str(asset_id),
        "inputs": [
            {
                "candidate_id": str(row["candidate_id"]),
                "frame_id": str(row["frame_id"]),
                "record": row["record"],
                "roi_payload_ref": row["roi_payload_ref"],
                "mask_payload_ref": row["mask_payload_ref"],
            }
            for row in inputs
        ],
    }
    return hashlib.sha256(b"pelagia-refinement-generation:v1\0" + _canonical_json(snapshot)).hexdigest()


class RefinementRunService:
    """Create, reuse, and queue immutable versioned refinement generations.

    A submission is intentionally bounded to 16 assets, 1,000 candidate inputs
    per asset, and 64 MiB of referenced candidate payloads per asset. These
    limits keep the transaction and resulting worker messages inspectable; an
    oversized or incompletely-provenanced selection is rejected before a run
    intent, generation, result mapping, or job can be committed.
    """

    def __init__(self, repository: PostgresRepository) -> None:
        self.repository = repository
        self.processing_runs = ProcessingRunRepository(repository)

    def submit(
        self,
        *,
        project_id: UUID | str,
        request_id: UUID | str,
        asset_ids: Sequence[UUID | str],
        policy: str = "complete",
        submitted_by_user_id: str | None = None,
        submitted_by_username: str | None = None,
    ) -> UUID:
        project = _uuid(project_id, name="project_id")
        request = _uuid(request_id, name="request_id")
        if not isinstance(policy, str) or policy not in _POLICIES:
            raise ValueError("policy must be complete, experiment, reprocess, or refresh.")
        assets = sorted({_uuid(asset_id, name="asset_ids item") for asset_id in asset_ids})
        if not assets:
            raise ValueError("asset_ids must contain at least one asset.")
        if len(assets) > MAX_VERSIONED_REFINEMENT_ASSETS:
            raise ValueError(f"asset_ids may contain at most {MAX_VERSIONED_REFINEMENT_ASSETS} assets.")

        config = {
            "pipeline": VERSIONED_REFINEMENT_PIPELINE_VERSION,
            "policy": policy,
            # Keep the persisted form ordinary JSON, while the exported
            # constant remains immutable for worker-side alignment.
            "frozen_settings": {
                "algorithm": VERSIONED_REFINEMENT_FROZEN_SETTINGS["algorithm"],
                "identity_options": dict(VERSIONED_REFINEMENT_FROZEN_SETTINGS["identity_options"]),
                "output": dict(VERSIONED_REFINEMENT_FROZEN_SETTINGS["output"]),
            },
        }
        with self.repository.connect() as connection:
            try:
                run_id, created = self.processing_runs.freeze(
                    project_id=project,
                    request_id=request,
                    pipeline_version=VERSIONED_REFINEMENT_PIPELINE_VERSION,
                    resolved_config=config,
                    asset_ids=assets,
                    _connection=connection,
                    _return_created=True,
                )
                if not created:
                    # The frozen intent is authoritative for an idempotent
                    # request.  Do not inspect current candidates or assets.
                    connection.commit()
                    return run_id

                with connection.cursor() as cursor:
                    for asset in assets:
                        target = self._locked_target(cursor, project, run_id, asset)
                        inputs = self._snapshot_inputs(cursor, project, asset)
                        if not inputs:
                            self._validate_empty_generation(cursor, project, asset)
                        fingerprint = _fingerprint(project_id=project, asset_id=asset, inputs=inputs)

                        source_generation = None
                        if policy in {"complete", "refresh"}:
                            source_generation = self._find_completed_generation(
                                cursor, project, asset, fingerprint
                            )
                        if source_generation is not None:
                            self._map_result(cursor, project, run_id, asset, source_generation)
                            continue
                        if policy == "refresh":
                            raise ValueError(
                                f"Asset {asset} has no completed generation with the requested frozen inputs."
                            )

                        generation_id = self._create_generation(
                            cursor, project, asset, run_id, fingerprint
                        )
                        self._store_inputs(cursor, project, generation_id, inputs)
                        job = self.repository.create_job(
                            "versioned_roi_refinement",
                            _connection=connection,
                            project_id=str(project),
                            asset_id=str(asset),
                            run_id=str(target["acquisition_run_id"]),
                            payload={"generation_id": str(generation_id)},
                            submitted_by_user_id=submitted_by_user_id,
                            submitted_by_username=submitted_by_username,
                        )
                        cursor.execute(
                            f"""UPDATE {self.repository.schema}.refinement_generations
                            SET job_id = %s WHERE id = %s AND project_id = %s""",
                            (job["id"], generation_id, project),
                        )
                        if cursor.rowcount != 1:
                            raise RuntimeError("New refinement generation disappeared before job binding.")
                        self._map_result(cursor, project, run_id, asset, generation_id)
                connection.commit()
                return run_id
            except Exception:
                connection.rollback()
                raise

    def _locked_target(self, cursor, project: UUID, run_id: UUID, asset: UUID) -> dict[str, Any]:
        cursor.execute(
            f"""SELECT processing_run_id, asset_id, acquisition_run_id
            FROM {self.repository.schema}.processing_run_targets
            WHERE processing_run_id = %s AND project_id = %s AND asset_id = %s
            FOR UPDATE""",
            (run_id, project, asset),
        )
        target = cursor.fetchone()
        if target is None:
            raise RuntimeError("Frozen processing-run target is missing.")
        return target

    def _snapshot_inputs(self, cursor, project: UUID, asset: UUID) -> list[dict[str, Any]]:
        cursor.execute(
            f"""SELECT candidates.id AS candidate_id, candidates.frame_id,
                       to_jsonb(candidates) AS record,
                       candidates.roi_payload_ref, candidates.mask_payload_ref,
                       candidates.roi_payload_bytes, candidates.mask_payload_bytes
            FROM {self.repository.schema}.detection_candidate candidates
            JOIN {self.repository.schema}.frames frames
              ON frames.id = candidates.frame_id
            JOIN {self.repository.schema}.raw_assets assets
              ON assets.id = frames.asset_id
             AND assets.run_id = candidates.run_id
            WHERE assets.project_id = %s AND assets.id = %s
            ORDER BY frames.frame_index, candidates.roi_index, candidates.id
            LIMIT %s
            FOR SHARE OF candidates, frames, assets""",
            (project, asset, MAX_VERSIONED_REFINEMENT_CANDIDATES_PER_ASSET + 1),
        )
        rows = cursor.fetchall()
        if len(rows) > MAX_VERSIONED_REFINEMENT_CANDIDATES_PER_ASSET:
            raise ValueError(
                f"Asset {asset} has more than {MAX_VERSIONED_REFINEMENT_CANDIDATES_PER_ASSET} candidate inputs."
            )
        total_bytes = 0
        for row in rows:
            for field in ("roi_payload_ref", "mask_payload_ref"):
                reference = row[field]
                if not isinstance(reference, str) or _CONTENT_HASH.fullmatch(reference) is None:
                    raise ValueError(
                        f"Candidate {row['candidate_id']} has no immutable content-addressed {field}."
                    )
            roi_bytes = row["roi_payload_bytes"]
            mask_bytes = row["mask_payload_bytes"]
            if (
                roi_bytes is None
                or mask_bytes is None
                or roi_bytes < 0
                or mask_bytes < 0
            ):
                raise ValueError(f"Candidate {row['candidate_id']} has incomplete payload provenance.")
            record = row["record"]
            for prefix in ("roi", "mask"):
                encoding = record.get(f"{prefix}_encoding")
                payload_format = record.get(f"{prefix}_format")
                if _LOSSLESS_ARRAY_ENCODINGS.get(encoding) != payload_format:
                    raise ValueError(
                        f"Candidate {row['candidate_id']} {prefix} input must use raw or zstd array encoding."
                    )
                if not _supported_array_dtype(record.get(f"{prefix}_dtype")):
                    raise ValueError(
                        f"Candidate {row['candidate_id']} {prefix} input has an unsupported numeric dtype."
                    )
                shape = record.get(f"{prefix}_shape")
                if (
                    not isinstance(shape, list)
                    or len(shape) != 2
                    or any(isinstance(item, bool) or not isinstance(item, int) or item < 1 for item in shape)
                ):
                    raise ValueError(
                        f"Candidate {row['candidate_id']} {prefix} input needs a positive two-dimensional shape."
                    )
            crop = tuple(record.get(field) for field in (
                "crop_bbox_x", "crop_bbox_y", "crop_bbox_w", "crop_bbox_h"
            ))
            if not all(isinstance(value, int) for value in crop[:2]) or not all(
                isinstance(value, int) and value > 0 for value in crop[2:]
            ):
                raise ValueError(f"Candidate {row['candidate_id']} has no complete crop provenance.")
            total_bytes += roi_bytes + mask_bytes
            if total_bytes > MAX_VERSIONED_REFINEMENT_REFERENCE_BYTES_PER_ASSET:
                raise ValueError(
                    f"Asset {asset} candidate payloads exceed "
                    f"{MAX_VERSIONED_REFINEMENT_REFERENCE_BYTES_PER_ASSET} bytes."
                )
        return rows

    def _validate_empty_generation(self, cursor, project: UUID, asset: UUID) -> None:
        """Allow zero candidates only after the legacy segmentation result is final."""
        cursor.execute(
            f"""SELECT status.candidate_detection_status
            FROM {self.repository.schema}.frames frames
            JOIN {self.repository.schema}.frame_processing_status status
              ON status.frame_id = frames.id AND status.project_id = %s
            WHERE frames.asset_id = %s
              AND NOT EXISTS (
                  SELECT 1
                  FROM {self.repository.schema}.detection_candidate candidates
                  JOIN {self.repository.schema}.frames candidate_frames
                    ON candidate_frames.id = candidates.frame_id
                  WHERE candidate_frames.asset_id = frames.asset_id
              )
            FOR SHARE OF frames, status""",
            (project, asset),
        )
        statuses = cursor.fetchall()
        if not statuses or any(row["candidate_detection_status"] != "succeeded" for row in statuses):
            raise ValueError(
                f"Asset {asset} has no candidate inputs and no completed legacy segmentation record."
            )

    def _find_completed_generation(self, cursor, project: UUID, asset: UUID, fingerprint: str):
        cursor.execute(
            f"""SELECT id FROM {self.repository.schema}.refinement_generations
            WHERE project_id = %s AND asset_id = %s AND fingerprint = %s
              AND completed_at IS NOT NULL
            ORDER BY completed_at DESC, id DESC
            LIMIT 1
            FOR KEY SHARE""",
            (project, asset, fingerprint),
        )
        row = cursor.fetchone()
        return None if row is None else row["id"]

    def _create_generation(self, cursor, project: UUID, asset: UUID, run_id: UUID, fingerprint: str) -> UUID:
        cursor.execute(
            f"""INSERT INTO {self.repository.schema}.refinement_generations
            (project_id, asset_id, processing_run_id, fingerprint)
            VALUES (%s, %s, %s, %s)
            RETURNING id""",
            (project, asset, run_id, fingerprint),
        )
        row = cursor.fetchone()
        if row is None:
            raise RuntimeError("Refinement generation creation did not return an ID.")
        return row["id"]

    def _store_inputs(self, cursor, project: UUID, generation_id: UUID, inputs: Sequence[dict[str, Any]]) -> None:
        if not inputs:
            return
        cursor.executemany(
            f"""INSERT INTO {self.repository.schema}.refinement_generation_inputs
            (generation_id, project_id, candidate_id, frame_id, record, roi_payload_ref, mask_payload_ref)
            VALUES (%s, %s, %s, %s, %s::jsonb, %s, %s)""",
            [
                (
                    generation_id,
                    project,
                    row["candidate_id"],
                    row["frame_id"],
                    json.dumps(row["record"], sort_keys=True, separators=(",", ":")),
                    row["roi_payload_ref"],
                    row["mask_payload_ref"],
                )
                for row in inputs
            ],
        )

    def _map_result(self, cursor, project: UUID, run_id: UUID, asset: UUID, generation_id: UUID) -> None:
        cursor.execute(
            f"""INSERT INTO {self.repository.schema}.refinement_run_results
            (processing_run_id, project_id, asset_id, generation_id)
            VALUES (%s, %s, %s, %s)""",
            (run_id, project, asset, generation_id),
        )
