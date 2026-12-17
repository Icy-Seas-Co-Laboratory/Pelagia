"""Submission of immutable, versioned ROI-refinement generations.

This service deliberately snapshots candidate records before it queues work.  A
worker therefore never needs to consult the mutable legacy candidate table to
reconstruct a requested generation.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any
from uuid import UUID

import numpy as np

from ..processing.roi_codec import ROI_ZSTD_LEVEL, roi_plane_dtype, roi_plane_index
from ..storage.postgres import PostgresRepository
from ..storage.processing_runs import ProcessingRunRepository, _uuid
from .asset_preparation import AssetPreparationService


VERSIONED_REFINEMENT_PIPELINE_VERSION = "versioned_roi_refinement.v1"
MAX_VERSIONED_REFINEMENT_ASSETS = 16
VERSIONED_REFINEMENT_SNAPSHOT_PAGE_SIZE = 256
MAX_VERSIONED_REFINEMENT_REFERENCE_BYTES_PER_INPUT = 64 * 1024 * 1024
MAX_VERSIONED_REFINEMENT_DECODED_BYTES_PER_INPUT = 64 * 1024 * 1024
MAX_VERSIONED_REFINEMENT_MANIFEST_BYTES_PER_ASSET = 16 * 1024 * 1024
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
    "output": MappingProxyType({
        "roi_encoding": "zstd", "mask_encoding": "zstd", "packed_roi": True, "level": ROI_ZSTD_LEVEL,
    }),
})


class RefinementPlanChanged(ValueError):
    """The submitted preview no longer describes the locked refinement plan."""


@dataclass(frozen=True)
class RefinementTargetPlan:
    asset_id: UUID
    decision: str
    candidate_count: int | None
    generation_id: UUID | None
    reason: str | None
    fingerprint: str | None
    inputs: Sequence[dict[str, Any]]

    def public(self) -> dict[str, Any]:
        return {
            "asset_id": self.asset_id,
            "decision": self.decision,
            "candidate_count": self.candidate_count,
            "generation_id": self.generation_id,
            "reason": self.reason,
        }


@dataclass(frozen=True)
class RefinementRunPreview:
    targets: Sequence[RefinementTargetPlan]
    plan_digest: str | None

    def public(self) -> dict[str, Any]:
        return {
            "targets": [target.public() for target in self.targets],
            "plan_digest": self.plan_digest,
        }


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
        "inputs": [_frozen_input_identity(row) for row in inputs],
    }
    return hashlib.sha256(b"pelagia-refinement-generation:v1\0" + _canonical_json(snapshot)).hexdigest()


def _frozen_input_identity(row: Mapping[str, Any]) -> dict[str, Any]:
    """Return the exact persisted identity used by fingerprints and manifests."""
    return {
        "candidate_id": str(row["candidate_id"]),
        "frame_id": str(row["frame_id"]),
        "record": row["record"],
        "roi_payload_ref": row["roi_payload_ref"],
        "mask_payload_ref": row["mask_payload_ref"],
    }


class RefinementRunService:
    """Create, reuse, and queue immutable versioned refinement generations.

    A submission is intentionally bounded to 16 assets. Each asset's complete
    candidate population is accepted only while each input's encoded payloads
    and decoded arrays, plus the complete frozen input manifest, remain within
    explicit worker resource budgets. Oversized or incompletely-provenanced selections are rejected
    before a run intent, generation, result mapping, or job can be committed.
    """

    def __init__(self, repository: PostgresRepository) -> None:
        self.repository = repository
        self.processing_runs = ProcessingRunRepository(repository)
        self.asset_preparation = AssetPreparationService(repository)

    def submit(
        self,
        *,
        project_id: UUID | str,
        request_id: UUID | str,
        asset_ids: Sequence[UUID | str],
        policy: str = "complete",
        expected_plan_digest: str | None = None,
        submitted_by_user_id: str | None = None,
        submitted_by_username: str | None = None,
    ) -> UUID:
        project, assets = self._normalize_request(
            project_id=project_id, asset_ids=asset_ids, policy=policy,
        )
        request = _uuid(request_id, name="request_id")
        if expected_plan_digest is not None and _CONTENT_HASH.fullmatch(expected_plan_digest) is None:
            raise ValueError("expected_plan_digest must be a lowercase SHA-256 digest.")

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
        if expected_plan_digest is not None:
            # A confirmed preview is part of the caller's frozen intent. Keep
            # this absent for legacy callers so their idempotency hash remains
            # byte-for-byte compatible with pre-preview submissions.
            config["expected_plan_digest"] = expected_plan_digest
        with self.repository.connect() as connection:
            try:
                # Paging must see one candidate population. If a concurrent
                # legacy replacement changes a not-yet-visited page, PostgreSQL
                # aborts this transaction instead of freezing a mixed snapshot.
                connection.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
                with connection.cursor() as cursor:
                    cursor.execute(
                        f"""SELECT resolved_config FROM {self.repository.schema}.processing_runs
                            WHERE project_id=%s AND request_id=%s""",
                        (project, request),
                    )
                    previous = cursor.fetchone()
                # Preserve the request identity of submissions made before
                # the packed format was introduced. freeze still checks the
                # request's remaining intent, including selected assets.
                if previous and previous["resolved_config"].get("frozen_settings", {}).get("output") == {
                    "roi_encoding": "raw", "mask_encoding": "raw",
                }:
                    config["frozen_settings"]["output"] = {"roi_encoding": "raw", "mask_encoding": "raw"}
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
                if "zstd" not in self.repository.config.image_data_storage.allowed_encodings:
                    raise ValueError("Storage codec zstd is disabled by image_data_storage.allowed_encodings.")

                with connection.cursor() as cursor:
                    planned_targets: list[tuple[RefinementTargetPlan, dict[str, Any]]] = []
                    for asset in assets:
                        target = self._locked_target(cursor, project, run_id, asset)
                        plan = self._plan_target(cursor, project, asset, policy=policy, lock=True)
                        if plan.decision == "blocked":
                            if expected_plan_digest is not None:
                                raise RefinementPlanChanged(
                                    "Refinement plan changed since preview and is now blocked: "
                                    f"{plan.reason or f'Asset {asset} cannot be processed.'} "
                                    "Request a new preview before submitting."
                                )
                            raise ValueError(plan.reason or f"Asset {asset} cannot be processed.")
                        planned_targets.append((plan, target))

                    plans = [plan for plan, _target in planned_targets]
                    target_metadata = {plan.asset_id: target for plan, target in planned_targets}
                    digest = self._plan_digest(
                        project=project, policy=policy, targets=plans, target_metadata=target_metadata,
                    )
                    if expected_plan_digest is not None and digest != expected_plan_digest:
                        raise RefinementPlanChanged(
                            "Refinement plan changed since preview; request a new preview before submitting "
                            f"(expected {expected_plan_digest}, current {digest})."
                        )

                    for plan, target in planned_targets:
                        asset = plan.asset_id
                        if plan.decision == "reuse":
                            assert plan.generation_id is not None
                            self._map_result(cursor, project, run_id, asset, plan.generation_id)
                            continue
                        assert plan.fingerprint is not None
                        generation_id = self._create_generation(
                            cursor, project, asset, run_id, plan.fingerprint
                        )
                        self._store_inputs(cursor, project, generation_id, plan.inputs)
                        job = self.repository.create_job(
                            "versioned_roi_refinement",
                            _connection=connection,
                            project_id=str(project),
                            asset_id=str(asset),
                            run_id=str(target["acquisition_run_id"]),
                            payload={"generation_id": str(generation_id), "packed_roi": True},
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

    def preview(
        self,
        *,
        project_id: UUID | str,
        asset_ids: Sequence[UUID | str],
        policy: str = "complete",
    ) -> dict[str, Any]:
        """Compute the submission plan from one coherent, read-only snapshot."""
        project, assets = self._normalize_request(
            project_id=project_id, asset_ids=asset_ids, policy=policy,
        )
        with self.repository.connect() as connection:
            try:
                with connection.cursor() as cursor:
                    cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
                    target_metadata = self._available_asset_metadata(cursor, project, assets)
                    targets = [
                        self._plan_target(cursor, project, asset, policy=policy, lock=False)
                        for asset in assets
                    ]
                digest = None
                if all(target.decision != "blocked" for target in targets):
                    digest = self._plan_digest(
                        project=project, policy=policy, targets=targets, target_metadata=target_metadata,
                    )
                connection.commit()
                return RefinementRunPreview(targets=targets, plan_digest=digest).public()
            except Exception:
                connection.rollback()
                raise

    @staticmethod
    def _normalize_request(
        *, project_id: UUID | str, asset_ids: Sequence[UUID | str], policy: str,
    ) -> tuple[UUID, list[UUID]]:
        project = _uuid(project_id, name="project_id")
        if not isinstance(policy, str) or policy not in _POLICIES:
            raise ValueError("policy must be complete, experiment, reprocess, or refresh.")
        assets = sorted({_uuid(asset_id, name="asset_ids item") for asset_id in asset_ids})
        if not assets:
            raise ValueError("asset_ids must contain at least one asset.")
        if len(assets) > MAX_VERSIONED_REFINEMENT_ASSETS:
            raise ValueError(f"asset_ids may contain at most {MAX_VERSIONED_REFINEMENT_ASSETS} assets.")
        return project, assets

    def _available_asset_metadata(
        self, cursor, project: UUID, assets: Sequence[UUID],
    ) -> dict[UUID, dict[str, Any]]:
        cursor.execute(
            f"""SELECT assets.id, assets.run_id AS acquisition_run_id,
                       assets.checksum AS source_checksum, assets.size_bytes AS source_size_bytes
            FROM {self.repository.schema}.raw_assets assets
            JOIN {self.repository.schema}.runs acquisition_runs
              ON acquisition_runs.id = assets.run_id
             AND acquisition_runs.project_id = assets.project_id
            WHERE assets.project_id = %s AND assets.id = ANY(%s::uuid[])""",
            (project, list(assets)),
        )
        rows = {row["id"]: row for row in cursor.fetchall()}
        if set(rows) != set(assets):
            raise ValueError("One or more selected assets are unavailable in this project.")
        return rows

    def _plan_target(
        self, cursor, project: UUID, asset: UUID, *, policy: str, lock: bool,
    ) -> RefinementTargetPlan:
        try:
            readiness_error = self.asset_preparation.refinement_readiness_error(
                cursor, project, asset, lock=lock,
            )
            if readiness_error is not None:
                raise ValueError(readiness_error)
            inputs = self._snapshot_inputs(cursor, project, asset, lock=lock)
            if not inputs:
                self._validate_empty_generation(cursor, project, asset, lock=lock)
            fingerprint = _fingerprint(project_id=project, asset_id=asset, inputs=inputs)
            source_generation = None
            if policy in {"complete", "refresh"}:
                source_generation = self._find_completed_generation(
                    cursor, project, asset, fingerprint, lock=lock,
                )
            if source_generation is not None:
                return RefinementTargetPlan(
                    asset, "reuse", len(inputs), source_generation, None, fingerprint, inputs,
                )
            if policy == "refresh":
                return RefinementTargetPlan(
                    asset,
                    "blocked",
                    len(inputs),
                    None,
                    f"Asset {asset} has no completed generation with the requested frozen inputs.",
                    fingerprint,
                    inputs,
                )
            return RefinementTargetPlan(asset, "queue", len(inputs), None, None, fingerprint, inputs)
        except ValueError as exc:
            return RefinementTargetPlan(asset, "blocked", None, None, str(exc), None, ())

    @staticmethod
    def _plan_digest(
        *,
        project: UUID,
        policy: str,
        targets: Sequence[RefinementTargetPlan],
        target_metadata: Mapping[UUID, Mapping[str, Any]],
    ) -> str:
        plan = {
            "pipeline_version": VERSIONED_REFINEMENT_PIPELINE_VERSION,
            "project_id": str(project),
            "policy": policy,
            "targets": [
                {
                    "asset_id": str(target.asset_id),
                    "acquisition_run_id": str(target_metadata[target.asset_id]["acquisition_run_id"]),
                    "source_checksum": target_metadata[target.asset_id]["source_checksum"],
                    "source_size_bytes": target_metadata[target.asset_id]["source_size_bytes"],
                    "candidate_fingerprint": target.fingerprint,
                    "decision": target.decision,
                    "generation_id": None if target.generation_id is None else str(target.generation_id),
                }
                for target in targets
            ],
        }
        return hashlib.sha256(b"pelagia-refinement-plan:v1\0" + _canonical_json(plan)).hexdigest()

    def _locked_target(self, cursor, project: UUID, run_id: UUID, asset: UUID) -> dict[str, Any]:
        cursor.execute(
            f"""SELECT processing_run_id, asset_id, acquisition_run_id,
                       source_checksum, source_size_bytes
            FROM {self.repository.schema}.processing_run_targets
            WHERE processing_run_id = %s AND project_id = %s AND asset_id = %s
            FOR UPDATE""",
            (run_id, project, asset),
        )
        target = cursor.fetchone()
        if target is None:
            raise RuntimeError("Frozen processing-run target is missing.")
        return target

    def _snapshot_inputs(
        self, cursor, project: UUID, asset: UUID, *, lock: bool = True,
    ) -> list[dict[str, Any]]:
        lock_clause = "FOR SHARE OF candidates, frames, assets" if lock else ""
        rows: list[dict[str, Any]] = []
        # Brackets and commas make this the exact canonical JSON byte size of
        # the frozen input array, without constructing a second large object.
        total_manifest_bytes = 2
        after: tuple[int, int, UUID] | None = None
        while True:
            seek_clause = ""
            params: list[Any] = [project, asset]
            if after is not None:
                seek_clause = (
                    "AND (frames.frame_index, candidates.roi_index, candidates.id) "
                    "> (%s, %s, %s)"
                )
                params.extend(after)
            params.append(VERSIONED_REFINEMENT_SNAPSHOT_PAGE_SIZE)
            cursor.execute(
                f"""SELECT candidates.id AS candidate_id, candidates.frame_id,
                           to_jsonb(candidates) AS record,
                           candidates.roi_payload_ref, candidates.mask_payload_ref,
                           candidates.roi_payload_bytes, candidates.mask_payload_bytes,
                           frames.frame_index AS snapshot_frame_index,
                           candidates.roi_index AS snapshot_roi_index
                FROM {self.repository.schema}.detection_candidate candidates
                JOIN {self.repository.schema}.frames frames
                  ON frames.id = candidates.frame_id
                JOIN {self.repository.schema}.raw_assets assets
                  ON assets.id = frames.asset_id
                 AND assets.run_id = candidates.run_id
                WHERE assets.project_id = %s AND assets.id = %s
                  {seek_clause}
                ORDER BY frames.frame_index, candidates.roi_index, candidates.id
                LIMIT %s
                {lock_clause}""",
                params,
            )
            page = cursor.fetchall()
            if not page:
                break
            last = page[-1]
            after = (
                int(last["snapshot_frame_index"]),
                int(last["snapshot_roi_index"]),
                last["candidate_id"],
            )
            for fetched in page:
                row = dict(fetched)
                row.pop("snapshot_frame_index")
                row.pop("snapshot_roi_index")
                record = row["record"]
                if not isinstance(record, Mapping):
                    raise ValueError(f"Candidate {row['candidate_id']} has no frozen input record.")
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
                candidate_decoded_bytes = 0
                packed_dtypes = []
                for prefix in ("roi", "mask"):
                    encoding = record.get(f"{prefix}_encoding")
                    payload_format = record.get(f"{prefix}_format")
                    plane = roi_plane_index(payload_format)
                    packed = encoding == "zstd" and plane == (0 if prefix == "roi" else 1)
                    if not packed and (encoding not in _LOSSLESS_ARRAY_ENCODINGS
                                       or _LOSSLESS_ARRAY_ENCODINGS[encoding] != payload_format):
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
                    dtype = np.dtype(record[f"{prefix}_dtype"])
                    physical = roi_plane_dtype(payload_format, dtype) if packed else dtype
                    if packed:
                        packed_dtypes.append(physical)
                    candidate_decoded_bytes += int(np.prod(shape, dtype=object)) * physical.itemsize
                if packed_dtypes:
                    if (len(packed_dtypes) != 2 or packed_dtypes[0] != packed_dtypes[1]
                            or row["roi_payload_ref"] != row["mask_payload_ref"]
                            or record["roi_shape"] != record["mask_shape"] or roi_bytes != mask_bytes):
                        raise ValueError(f"Candidate {row['candidate_id']} has inconsistent packed ROI provenance.")
                    mask_bytes = 0
                crop = tuple(record.get(field) for field in (
                    "crop_bbox_x", "crop_bbox_y", "crop_bbox_w", "crop_bbox_h"
                ))
                if not all(isinstance(value, int) for value in crop[:2]) or not all(
                    isinstance(value, int) and value > 0 for value in crop[2:]
                ):
                    raise ValueError(f"Candidate {row['candidate_id']} has no complete crop provenance.")
                if roi_bytes + mask_bytes > MAX_VERSIONED_REFINEMENT_REFERENCE_BYTES_PER_INPUT:
                    raise ValueError(
                        f"Candidate {row['candidate_id']} encoded payloads exceed the per-input limit of "
                        f"{MAX_VERSIONED_REFINEMENT_REFERENCE_BYTES_PER_INPUT} bytes."
                    )
                if candidate_decoded_bytes > MAX_VERSIONED_REFINEMENT_DECODED_BYTES_PER_INPUT:
                    raise ValueError(
                        f"Candidate {row['candidate_id']} decoded arrays exceed the per-input limit of "
                        f"{MAX_VERSIONED_REFINEMENT_DECODED_BYTES_PER_INPUT} bytes."
                    )
                manifest_row_bytes = len(_canonical_json(_frozen_input_identity(row)))
                total_manifest_bytes += manifest_row_bytes + (1 if rows else 0)
                if total_manifest_bytes > MAX_VERSIONED_REFINEMENT_MANIFEST_BYTES_PER_ASSET:
                    raise ValueError(
                        f"Asset {asset} frozen input manifest exceeds "
                        f"{MAX_VERSIONED_REFINEMENT_MANIFEST_BYTES_PER_ASSET} bytes."
                    )
                rows.append(row)
            if len(page) < VERSIONED_REFINEMENT_SNAPSHOT_PAGE_SIZE:
                break
        return rows

    def _validate_empty_generation(
        self, cursor, project: UUID, asset: UUID, *, lock: bool = True,
    ) -> None:
        """Allow zero candidates only after the legacy segmentation result is final."""
        lock_clause = "FOR SHARE OF frames, status" if lock else ""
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
            {lock_clause}""",
            (project, asset),
        )
        statuses = cursor.fetchall()
        if not statuses or any(row["candidate_detection_status"] != "succeeded" for row in statuses):
            raise ValueError(
                f"Asset {asset} has no candidate inputs and no completed legacy segmentation record."
            )

    def _find_completed_generation(
        self, cursor, project: UUID, asset: UUID, fingerprint: str, *, lock: bool = True,
    ):
        lock_clause = "FOR KEY SHARE" if lock else ""
        cursor.execute(
            f"""SELECT id FROM {self.repository.schema}.refinement_generations
            WHERE project_id = %s AND asset_id = %s AND fingerprint = %s
              AND completed_at IS NOT NULL
            ORDER BY completed_at DESC, id DESC
            LIMIT 1
            {lock_clause}""",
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
        statement = f"""INSERT INTO {self.repository.schema}.refinement_generation_inputs
        (generation_id, project_id, candidate_id, frame_id, record, roi_payload_ref, mask_payload_ref)
        VALUES (%s, %s, %s, %s, %s::jsonb, %s, %s)"""
        for start in range(0, len(inputs), VERSIONED_REFINEMENT_SNAPSHOT_PAGE_SIZE):
            cursor.executemany(
                statement,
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
                    for row in inputs[start:start + VERSIONED_REFINEMENT_SNAPSHOT_PAGE_SIZE]
                ],
            )

    def _map_result(self, cursor, project: UUID, run_id: UUID, asset: UUID, generation_id: UUID) -> None:
        cursor.execute(
            f"""INSERT INTO {self.repository.schema}.refinement_run_results
            (processing_run_id, project_id, asset_id, generation_id)
            VALUES (%s, %s, %s, %s)""",
            (run_id, project, asset, generation_id),
        )
