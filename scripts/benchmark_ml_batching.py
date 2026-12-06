#!/usr/bin/env python3
"""Read-only reproducible benchmark for cross-job preset-ML batching.

Example (the RPC sweep must run only while the production ML consumer is
drained):

  .venv/bin/python scripts/benchmark_ml_batching.py \
    --project-id <uuid> --model-ref <artifact-id> --fingerprint <sha256> \
    --job-id <recipe-job-1> --job-id <recipe-job-2> --run-rpc

The script never creates jobs, inference runs, batches, evidence, or blobs.
Its Oracle request IDs are benchmark-only UUIDs and its output contains the
checkpoint/job/observation provenance and input hashes needed to audit a run.
The 256 MiB comparison is a decoded/staging work budget only: every actual
Oracle V2 request retains the configured 32 MiB wire cap and 1024-item cap.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import resource
import subprocess
import sys
import math
import numpy as np
import time
from collections import defaultdict
from dataclasses import dataclass, replace
from typing import Any, Iterable

from Pelagia.processing.classification import refined_bbox_classification_crop
from Pelagia.processing.oracle_client import (
    ORACLE_PROTOCOL_MAX_ITEMS,
    OracleInferenceClient,
    OracleInferenceItem,
    oracle_image_admission_bytes,
)
from Pelagia.services.context import AppContext
from Pelagia.services.scientific_array_io import StoredArray, read_array

DEFAULT_OUTPUTS = (
    "class_probabilities", "diagnostics", "embedding", "embedding_normalized",
    "knn", "primary_decision", "prototype_similarity",
)


@dataclass(frozen=True)
class BenchmarkItem:
    job_id: str
    checkpoint_id: str
    observation_id: str
    input_sha256: str
    bytes: int
    item: OracleInferenceItem


def _rss_mib() -> float:
    value = float(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
    return value / (1024 * 1024) if sys.platform == "darwin" else value / 1024


def _runtime_rss_mib() -> float | None:
    """Best-effort observation only; the runtime remains external."""
    try:
        pids = subprocess.check_output(["pgrep", "-f", "oracle-inference-runtime"], text=True).split()
        rss = subprocess.check_output(["ps", "-o", "rss=", "-p", ",".join(pids)], text=True).split()
        return sum(float(value) for value in rss) / 1024
    except (OSError, subprocess.CalledProcessError):
        return None


def _arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-id", required=True)
    parser.add_argument("--model-ref", required=True)
    parser.add_argument("--fingerprint", required=True)
    parser.add_argument("--job-id", action="append", required=True,
                        help="Compatible producing recipe job; repeat at least twice.")
    parser.add_argument("--cohort-size", type=int, default=4096)
    parser.add_argument("--checkpoint-limit", type=int, default=64)
    parser.add_argument("--outputs", default=",".join(DEFAULT_OUTPUTS))
    parser.add_argument("--run-rpc", action="store_true",
                        help="Submit ephemeral read-only benchmark requests to Oracle.")
    return parser.parse_args()


def _rows(context: AppContext, args: argparse.Namespace) -> list[dict[str, Any]]:
    if context.repository is None:
        raise RuntimeError("PostgreSQL is required")
    jobs = list(dict.fromkeys(args.job_id))
    if len(jobs) < 2:
        raise ValueError("Provide at least two --job-id values to benchmark cross-job aggregation.")
    schema = context.repository.schema
    with context.repository.connect() as connection:
        with connection.cursor() as cursor:
            cursor.execute("SET TRANSACTION READ ONLY")
            cursor.execute(
                f"""
                WITH candidate AS (
                  SELECT checkpoint.id AS checkpoint_id, checkpoint.job_id,
                       roi.id, roi.bbox_x, roi.bbox_y, roi.bbox_w, roi.bbox_h,
                       roi.crop_bbox_x, roi.crop_bbox_y, roi.crop_bbox_w, roi.crop_bbox_h,
                       roi.metadata,
                       row_number() OVER (
                         PARTITION BY checkpoint.job_id
                         ORDER BY checkpoint.completed_at, checkpoint.id, roi.roi_index, roi.id
                       ) AS job_ordinal
                  FROM {schema}.processing_recipe_checkpoints AS checkpoint
                  JOIN {schema}.versioned_refined_rois AS roi
                    ON roi.project_id=checkpoint.project_id
                   AND roi.metadata->>'recipe_checkpoint_id'=checkpoint.id::text
                  WHERE checkpoint.project_id=%s AND checkpoint.job_id = ANY(%s::uuid[])
                )
                SELECT * FROM candidate WHERE job_ordinal <= %s
                ORDER BY job_id, job_ordinal
                LIMIT %s
                """,
                (args.project_id, jobs, max(1, math.ceil(args.cohort_size / len(jobs))), args.cohort_size),
            )
            return list(cursor.fetchall())


def _load_items(context: AppContext, rows: Iterable[dict[str, Any]], args: argparse.Namespace) -> list[BenchmarkItem]:
    if context.hot_storage is None:
        raise RuntimeError("Hot storage is required")
    result: list[BenchmarkItem] = []
    for row in rows:
        descriptor = dict(((row["metadata"] or {}).get("recipe_product_descriptors") or {}).get("roi") or {})
        if not descriptor:
            raise RuntimeError(f"Observation {row['id']} lacks its frozen ROI descriptor")
        image = read_array(context.hot_storage, StoredArray.from_dict(descriptor), trusted_metadata=True)
        crop = refined_bbox_classification_crop(image, row)
        observation_id = str(row["id"])
        metadata = {
            **crop.metadata,
            "project_id": args.project_id,
            "source_job_id": str(row["job_id"]),
            "recipe_checkpoint_id": str(row["checkpoint_id"]),
        }
        admission = oracle_image_admission_bytes(crop.image, metadata)
        # Stable resource identity and source context, with benchmark-only item IDs.
        item = OracleInferenceItem(
            resource_type="versioned_refined_roi", resource_id=observation_id,
            inputs={"image": crop.image}, metadata=metadata, item_id=observation_id,
        )
        result.append(BenchmarkItem(
            job_id=str(row["job_id"]), checkpoint_id=str(row["checkpoint_id"]),
            observation_id=observation_id,
            input_sha256=hashlib.sha256(crop.image.tobytes()).hexdigest(),
            bytes=admission, item=item,
        ))
    return result


def _plan(items: list[BenchmarkItem], *, byte_limit: int, checkpoint_limit: int,
          reset_at_checkpoint_window: bool, reset_at_job_boundary: bool = False) -> list[list[BenchmarkItem]]:
    """Model staging policy only; final RPCs remain capped at 1024 items."""
    groups: list[list[BenchmarkItem]] = []
    batch: list[BenchmarkItem] = []
    used = 0
    seen_checkpoints: set[str] = set()
    for value in items:
        if value.bytes > byte_limit:
            raise RuntimeError("One ROI exceeds the declared staging work budget")
        job_boundary = bool(batch and reset_at_job_boundary and value.job_id != batch[-1].job_id)
        next_window = value.checkpoint_id not in seen_checkpoints and len(seen_checkpoints) >= checkpoint_limit
        if batch and (job_boundary or next_window and reset_at_checkpoint_window or used + value.bytes > byte_limit):
            groups.append(batch); batch = []; used = 0
            if next_window or job_boundary:
                seen_checkpoints.clear()
        seen_checkpoints.add(value.checkpoint_id)
        batch.append(value); used += value.bytes
    if batch:
        groups.append(batch)
    return groups


def _summary(items: list[BenchmarkItem], groups: list[list[BenchmarkItem]]) -> dict[str, Any]:
    return {
        "staging_groups": len(groups), "items": len(items),
        "group_items": [len(group) for group in groups],
        "group_bytes": [sum(value.bytes for value in group) for group in groups],
        "checkpoint_count": len({value.checkpoint_id for value in items}),
        "job_count": len({value.job_id for value in items}),
        "item_provenance_sha256": hashlib.sha256(
            "\n".join(f"{value.job_id}|{value.checkpoint_id}|{value.observation_id}|{value.input_sha256}" for value in items).encode()
        ).hexdigest(),
    }


def _rpc(client: OracleInferenceClient, args: argparse.Namespace, items: list[BenchmarkItem], size: int, outputs: tuple[str, ...]) -> dict[str, Any]:
    selected = items[:size]
    rss_before = _rss_mib()
    runtime_rss_before = _runtime_rss_mib()
    started = time.perf_counter()
    attestations = {str(value.item_id): str(value.input_sha256) for value in client.prepare_items(
        [value.item for value in selected], request_id="benchmark-attestation"
    )}
    replies = client.predict_batch(args.model_ref, [value.item for value in selected],
                                   fingerprint=args.fingerprint, task="classification",
                                   outputs=outputs)
    elapsed = time.perf_counter() - started
    expected = {value.observation_id for value in selected}
    actual = {str(reply.result.get("item_id") or "") for reply in replies}
    if (len(replies) != len(selected) or actual != expected
            or any(reply.result.get("status") != "ok" or reply.result.get("input_sha256") != attestations.get(str(reply.result.get("item_id"))) for reply in replies)):
        raise RuntimeError("Oracle response failed benchmark item provenance validation")
    return {"items": size, "elapsed_seconds": elapsed, "items_per_second": size / elapsed,
            "wire_request_count": len({reply.transport_request_id for reply in replies}),
            "diagnostics": replies[0].batch_parameters.get("batch_diagnostics", {})}


def _signature(row: dict[str, Any]) -> tuple[tuple[Any, ...], list[float]]:
    """Annotation-relevant categorical outputs plus all finite numeric leaves."""
    output = row.get("output") if isinstance(row.get("output"), dict) else {}
    def get(*path: str) -> Any:
        value: Any = output
        for key in path:
            value = value.get(key) if isinstance(value, dict) else None
        return value
    categorical = (
        get("primary_decision", "class_index"),
        get("prototype_similarity", "predicted_class"),
        get("knn", "strongest_label"),
        tuple(item.get("uuid") for item in (get("knn", "neighbors") or []) if isinstance(item, dict)),
    )
    values: list[float] = []
    def visit(value: Any) -> None:
        if isinstance(value, bool): return
        if isinstance(value, (int, float, np.number)):
            if not np.isfinite(value):
                raise RuntimeError("Oracle output contains a non-finite numeric value")
            values.append(float(value))
            return
        if isinstance(value, np.ndarray):
            array = np.asarray(value)
            if not np.isfinite(array).all():
                raise RuntimeError("Oracle output contains a non-finite numeric array")
            values.extend(float(item) for item in array.reshape(-1))
            return
        if isinstance(value, dict):
            for child in value.values(): visit(child)
        elif isinstance(value, list):
            for child in value: visit(child)
    visit(output)
    return categorical, values


def _rpc_plan(client: OracleInferenceClient, args: argparse.Namespace,
              groups: list[list[BenchmarkItem]], outputs: tuple[str, ...]) -> tuple[dict[str, Any], dict[str, tuple[tuple[Any, ...], list[float]]]]:
    """Run a fixed population under a staging plan, never exceeding wire/RPC caps."""
    requests: list[dict[str, Any]] = []
    signatures: dict[str, tuple[tuple[Any, ...], list[float]]] = {}
    submitted: list[str] = []
    rss_before = _rss_mib()
    runtime_rss_before = _runtime_rss_mib()
    started = time.perf_counter()
    for group in groups:
        for start in range(0, len(group), ORACLE_PROTOCOL_MAX_ITEMS):
            chunk = group[start:start + ORACLE_PROTOCOL_MAX_ITEMS]
            if not chunk:
                continue
            attestations = {str(value.item_id): str(value.input_sha256) for value in client.prepare_items(
                [value.item for value in chunk], request_id="benchmark-attestation"
            )}
            replies = client.predict_batch(
                args.model_ref, [value.item for value in chunk], fingerprint=args.fingerprint,
                # Let the client split an oversized encoded frame under its
                # existing wire guard; this benchmark never raises that cap.
                task="classification", outputs=outputs,
            )
            expected = {value.observation_id for value in chunk}
            actual = {str(reply.result.get("item_id") or "") for reply in replies}
            if (len(replies) != len(chunk) or actual != expected
                    or any(reply.result.get("status") != "ok" or reply.result.get("input_sha256") != attestations.get(str(reply.result.get("item_id"))) for reply in replies)):
                raise RuntimeError("Oracle response failed benchmark item provenance validation")
            submitted.extend(value.observation_id for value in chunk)
            signatures.update({str(reply.result["item_id"]): _signature(reply.result) for reply in replies})
            requests.append({
                "submitted_items": len(chunk),
                "wire_request_ids": sorted({reply.transport_request_id for reply in replies}),
                "diagnostics": replies[0].batch_parameters.get("batch_diagnostics", {}),
            })
    elapsed = time.perf_counter() - started
    if len(submitted) != len(set(submitted)):
        raise RuntimeError("Benchmark plan submitted an observation more than once")
    return {"items": len(submitted),
            "outer_request_count": len(requests),
            "wire_request_count": len({request_id for request in requests for request_id in request["wire_request_ids"]}),
            "elapsed_seconds": elapsed,
            "items_per_second": len(submitted) / elapsed if submitted else 0.0,
            "client_peak_rss_mib_before": rss_before, "client_peak_rss_mib_after": _rss_mib(),
            "runtime_rss_mib_before": runtime_rss_before, "runtime_rss_mib_after": _runtime_rss_mib(),
            "requests": requests}, signatures


def _compare_signatures(reference: dict[str, tuple[tuple[Any, ...], list[float]]],
                        candidate: dict[str, tuple[tuple[Any, ...], list[float]]]) -> dict[str, Any]:
    if reference.keys() != candidate.keys():
        raise RuntimeError("Benchmark plans did not cover the identical item population")
    categorical_disagreements = 0
    max_numeric_delta = 0.0
    for item_id, (expected_categories, expected_values) in reference.items():
        actual_categories, actual_values = candidate[item_id]
        categorical_disagreements += int(expected_categories != actual_categories)
        if len(expected_values) != len(actual_values):
            raise RuntimeError("Oracle output shape changed between benchmark plans")
        max_numeric_delta = max(max_numeric_delta, *(abs(a - b) for a, b in zip(expected_values, actual_values)))
    return {"categorical_disagreements": categorical_disagreements, "max_numeric_delta": max_numeric_delta}


def main() -> None:
    args = _arguments()
    if args.cohort_size < 1 or args.checkpoint_limit < 1:
        raise ValueError("Cohort and checkpoint limits must be positive")
    outputs = tuple(value.strip() for value in args.outputs.split(",") if value.strip())
    context = AppContext.from_config()
    oracle_config = replace(
        context.config.oracle,
        max_payload_bytes=min(context.config.oracle.max_payload_bytes, 32 * 1024**2),
        max_items_per_request=min(context.config.oracle.max_items_per_request, ORACLE_PROTOCOL_MAX_ITEMS),
    )
    try:
        items = _load_items(context, _rows(context, args), args)
        if not items:
            raise RuntimeError("No frozen ROIs matched the supplied project/job cohort")
        by_job: dict[str, int] = defaultdict(int)
        for value in items:
            by_job[value.job_id] += 1
        if len(by_job) < 2:
            raise RuntimeError("The selected cohort did not contain two producing jobs")
        current_plan = _plan(items, byte_limit=32 * 1024**2,
                             checkpoint_limit=args.checkpoint_limit,
                             reset_at_checkpoint_window=True, reset_at_job_boundary=True)
        expanded_within_job_plan = _plan(items, byte_limit=256 * 1024**2,
                                         checkpoint_limit=256,
                                         reset_at_checkpoint_window=True, reset_at_job_boundary=True)
        aggregate_plan = _plan(items, byte_limit=256 * 1024**2,
                               checkpoint_limit=10**9, reset_at_checkpoint_window=False)
        expected_ids = [value.observation_id for value in items]
        for name, plan in (("current", current_plan), ("within_job", expanded_within_job_plan), ("aggregate", aggregate_plan)):
            planned_ids = [value.observation_id for group in plan for value in group]
            if planned_ids != expected_ids or len(planned_ids) != len(set(planned_ids)):
                raise RuntimeError(f"{name} staging plan did not preserve the exact cohort once")
        result = {"read_only": True, "project_id": args.project_id, "model_ref": args.model_ref,
                  "fingerprint": args.fingerprint, "outputs": outputs, "jobs": by_job,
                  "cohort_manifest": [{
                      "job_id": value.job_id, "checkpoint_id": value.checkpoint_id,
                      "observation_id": value.observation_id, "pixel_sha256": value.input_sha256,
                  } for value in items],
                  "wire_byte_limit": oracle_config.max_payload_bytes,
                  "configured_item_limit": oracle_config.max_items_per_request,
                  "memory_scope": "The entire frozen cohort and comparison signatures remain resident; RSS is a cumulative process high-water mark, not an isolated per-plan memory measurement.",
                  "client_peak_rss_mib_after_loading_cohort": _rss_mib(),
                  "runtime_rss_mib_before_rpc": _runtime_rss_mib(),
                  "current_32m_checkpoint_windows": _summary(items, current_plan),
                  "within_job_256m_256_checkpoint_windows": _summary(items, expanded_within_job_plan),
                  "aggregate_256m": _summary(items, aggregate_plan)}
        if args.run_rpc:
            client = OracleInferenceClient(oracle_config)
            try:
                result["rpc_size_sweep"] = [_rpc(client, args, items, size, outputs) for size in (256, 512, 1024) if size <= len(items) and size <= ORACLE_PROTOCOL_MAX_ITEMS]
                current, current_signatures = _rpc_plan(client, args, current_plan, outputs)
                expanded, expanded_signatures = _rpc_plan(client, args, expanded_within_job_plan, outputs)
                aggregate, aggregate_signatures = _rpc_plan(client, args, aggregate_plan, outputs)
                result["fixed_cohort_plan_comparison"] = {
                    "current_32m_checkpoint_windows": current,
                    "within_job_256m_256_checkpoint_windows": expanded,
                    "aggregate_256m": aggregate,
                    "output_comparison": {
                        "within_job_vs_current": _compare_signatures(current_signatures, expanded_signatures),
                        "aggregate_vs_current": _compare_signatures(current_signatures, aggregate_signatures),
                    },
                }
            finally:
                client.close()
        print(json.dumps(result, sort_keys=True, default=list))
    finally:
        context.close()


if __name__ == "__main__":
    main()
