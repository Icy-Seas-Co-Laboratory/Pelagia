"""Materialize a sealed model cohort's projection and adjacency artifacts."""

from __future__ import annotations

import hashlib
import io
from pathlib import Path
import platform
import tempfile
from typing import Any

import numpy as np

from .embedding_postprocessing import (
    BATCH_SIZE, DIMENSIONS, EmbeddingAnalysisUnavailable, encode_batch,
    fit_pca, neighbor_batches, project_batches, reservoir_sample,
)
from .oracle_client import OracleInferenceClient


def _bundled_pca(context, manifest):
    if not manifest.get("external_artifact_id") or not manifest.get("artifact_fingerprint"):
        return None
    owned = context.oracle is None
    oracle = context.oracle if not owned else OracleInferenceClient(context.config.oracle)
    try:
        result = oracle.get_pca(manifest["external_artifact_id"], manifest["artifact_fingerprint"])
    finally:
        if owned:
            oracle.close()
    if result is None:
        return None
    if result.get("schema") != "oracle_builder_embedding_pca/v1":
        raise ValueError("Oracle returned an unsupported PCA schema.")
    mean = np.asarray(result["mean"], dtype=np.float64)
    components = np.asarray(result["components"], dtype=np.float64)
    if mean.ndim != 1 or not DIMENSIONS <= len(mean) <= 8192 or components.shape != (DIMENSIONS, len(mean)) or not all(
        np.isfinite(value).all() for value in (mean, components)
    ):
        raise ValueError("Oracle returned an invalid 32-D PCA basis.")
    if not np.allclose(components @ components.T, np.eye(DIMENSIONS), rtol=1e-5, atol=1e-6):
        raise ValueError("Oracle PCA components are not an orthonormal basis.")
    return mean, components, {
        "source": "oracle_artifact", "npz_sha256": result["npz_sha256"],
        "fit_sample_count": result.get("sample_count"), "run_id": result.get("run_id"),
        "explained_variance": result.get("explained_variance"),
        "explained_variance_ratio": result.get("explained_variance_ratio"),
        "centered": True, "scaled": False, "whiten": False,
    }


def build_model_artifacts(repository, context, *, products: list[dict[str, Any]],
                          project_id: str, finalization_id: str,
                          lifecycle_revision: int, checkpoint) -> None:
    by_source: dict[str, dict[str, dict[str, Any]]] = {}
    for product in products:
        if product["kind"] in {"model_embedding_pca", "model_neighbor_graph"}:
            source = str(product["manifest"]["model_source_id"])
            by_source.setdefault(source, {})[product["kind"]] = product
    store = context.kvstore_for_project(project_id, initialize=False)
    for source, pair in by_source.items():
        if len(pair) != 2:
            raise ValueError("Frozen model cohort must declare projection and graph together.")
        if all(product["status"] in {"ready", "unavailable"} for product in pair.values()):
            continue
        checkpoint()
        projection = pair["model_embedding_pca"]
        graph = pair["model_neighbor_graph"]
        frozen = dict(projection["manifest"])
        config = frozen["config"]

        def rows():
            for batch in repository.iter_model_embedding_rows(
                finalization_id, project_id=project_id, model_source_id=source, batch_size=BATCH_SIZE,
            ):
                checkpoint()
                yield from batch

        def unavailable(reason):
            for product in pair.values():
                if product["status"] not in {"ready", "unavailable"}:
                    repository.mark_product_unavailable(
                        product["id"], project_id=project_id, finalization_id=finalization_id,
                        lifecycle_revision=lifecycle_revision,
                        manifest={**product["manifest"], "scope": "unavailable", "reason": reason},
                    )

        if store is None:
            unavailable("The project embedding store is unavailable.")
            continue
        published = projection["status"] == "ready"
        if published:
            count = int(projection["point_count"])
            sample = []
        else:
            sample, count = reservoir_sample(rows(), int(config["pca_sample_count"]), int(config["seed"]), checkpoint)
        if not count:
            unavailable("No eligible frozen ROI embeddings exist for this model source.")
            continue
        if not published:
            try:
                basis = _bundled_pca(context, frozen)
                mean, components, transform = basis if basis is not None else fit_pca(sample, store, checkpoint)
            except EmbeddingAnalysisUnavailable as exc:
                unavailable(str(exc))
                continue
            checkpoint()
            transform_stream = io.BytesIO()
            np.savez(transform_stream, mean=mean, components=components)
            transform_payload = transform_stream.getvalue()
            transform.update({"payload_ref": store.put_store(transform_payload),
                              "sha256": hashlib.sha256(transform_payload).hexdigest(),
                              "input_dimension": len(mean), "component_count": DIMENSIONS,
                              "formula": "(embeddings - mean) @ components.T"})
        # Temporary mappings bound Python/NumPy allocation independently of N.
        # The filesystem must have capacity for 144*N bytes plus the IVF index.
        with tempfile.TemporaryDirectory(prefix="pelagia-model-analysis-") as directory:
            scratch = Path(directory)
            vectors = np.memmap(scratch / "projection.f32", mode="w+", dtype=np.float32, shape=(count, DIMENSIONS))
            ids = np.memmap(scratch / "observation-ids.u8", mode="w+", dtype=np.uint8, shape=(count, 16))
            try:
                if published:
                    offset = 0
                    for batch in repository.list_artifact_batches(projection["id"], project_id=project_id) or []:
                        checkpoint()
                        payload = store.get_store(batch["payload_ref"])
                        if hashlib.sha256(payload).hexdigest() != batch["sha256"]:
                            raise ValueError("Published projection batch checksum mismatch.")
                        with np.load(io.BytesIO(payload), allow_pickle=False) as archive:
                            coordinates, identifiers = archive["coordinates"], archive["observation_ids"]
                            size = len(coordinates)
                            if coordinates.shape != (size, DIMENSIONS) or identifiers.shape != (size, 16) or identifiers.dtype != np.uint8:
                                raise ValueError("Published projection batch has an invalid layout.")
                            vectors[offset:offset + size] = coordinates
                            ids[offset:offset + size] = identifiers
                            offset += size
                    if offset != count:
                        raise ValueError("Published projection batch count is incomplete.")
                else:
                    try:
                        projected_batches = project_batches(rows(), store, mean, components, vectors, ids, checkpoint)
                    except EmbeddingAnalysisUnavailable as exc:
                        unavailable(str(exc))
                        continue
                    projection_manifest = {
                        **frozen, "schema": "pelagia.model-embedding-pca.v1",
                        "input_observation_count": count, "component_count": DIMENSIONS,
                        "storage": "npz_batches", "transform": transform,
                        "fit_sample_limit": int(config["pca_sample_count"]),
                        "sampling_seed": int(config["seed"]),
                        "sampling_algorithm": "python_random_reservoir_v1",
                        "python_version": platform.python_version(),
                    }
                    repository.publish_analysis_artifact(
                        projection["id"], project_id=project_id, finalization_id=finalization_id,
                        lifecycle_revision=lifecycle_revision, batches=projected_batches,
                        point_count=count, manifest=projection_manifest,
                    )
                adjacency, graph_details = neighbor_batches(vectors, int(config["neighbors"]), int(config["seed"]), scratch, checkpoint)
                batches = []
                pending = []
                pending_count = 0
                pending_offset = 0

                def save_adjacency():
                    indices = np.concatenate(pending)
                    batches.append(encode_batch(store, len(batches), {
                        "observation_ids": np.array(ids[pending_offset:pending_offset + len(indices)]),
                        "neighbors": np.asarray(ids[indices]),
                    }, {"row_offset": pending_offset, "uuid_encoding": "rfc4122_uint8",
                        "projection_product_id": str(projection["id"])}))

                for offset, indices in adjacency:
                    checkpoint()
                    if not pending:
                        pending_offset = offset
                    pending.append(indices)
                    pending_count += len(indices)
                    if pending_count >= BATCH_SIZE:
                        save_adjacency()
                        pending = []
                        pending_count = 0
                if pending:
                    save_adjacency()
                if graph["status"] != "ready":
                    repository.publish_analysis_artifact(
                        graph["id"], project_id=project_id, finalization_id=finalization_id,
                        lifecycle_revision=lifecycle_revision, batches=batches, point_count=count,
                        manifest={**graph["manifest"], "schema": "pelagia.model-neighbor-graph.v1",
                                  "projection_product_id": str(projection["id"]),
                                  "input_observation_count": count, **graph_details},
                    )
            finally:
                vectors._mmap.close()
                ids._mmap.close()
