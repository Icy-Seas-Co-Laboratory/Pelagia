"""Durable postprocessing for one sealed project asset revision."""

from __future__ import annotations

import io
from typing import Any

import numpy as np

from ..services.feature_space import (
    FeatureSpaceError,
    FeatureSpaceService,
    MAX_UMAP_VECTOR_SCAN,
    UMAP_DIMENSIONS,
    UMAP_RANDOM_SEED,
)
from ..storage.project_finalization import ProjectFinalizationRepository
from ..workers.progress import JobProgressReporter
from .model_artifact_analysis import build_model_artifacts


class ProjectAnalysisError(RuntimeError):
    """A required finalized-project product could not be produced."""


def _geometry_pca(
    repository: ProjectFinalizationRepository, *, product: dict[str, Any],
    project_id: str, finalization_id: str, lifecycle_revision: int,
) -> dict[str, Any]:
    statistics = repository.geometry_statistics(finalization_id, project_id=project_id)
    candidate_fields = (
        "bbox_w", "bbox_h", "area", "perimeter", "major_axis_length",
        "minor_axis_length", "mean_gray_value",
    )
    eligible = int(statistics.get("geometry_eligible_count") or 0)
    if eligible == 0:
        return repository.mark_product_unavailable(
            product["id"], project_id=project_id, finalization_id=finalization_id,
            lifecycle_revision=lifecycle_revision,
            manifest={"schema": "pelagia.project-analysis.geometry-pca.v1", "scope": "unavailable",
                      "reason": "No finalized observations have recorded scientific geometry.",
                      "input_observation_count": int(statistics["total"]),
                      "geometry_eligible_count": 0, "excluded_unknown_geometry_count": int(statistics["total"])},
        )
    fields = [
        field for field in candidate_fields
        if statistics.get(f"{field}_mean") is not None
        and statistics.get(f"{field}_stddev") is not None
    ]
    if len(fields) < 2:
        raise ProjectAnalysisError(
            "Geometry PCA requires at least two recorded measurements."
        )
    means = {field: float(statistics[f"{field}_mean"]) for field in fields}
    constant_fields = [
        field for field in fields if float(statistics[f"{field}_stddev"]) <= 0.0
    ]
    observed_stddevs = {
        field: float(statistics[f"{field}_stddev"]) for field in fields
    }
    stddevs = {
        field: max(float(statistics[f"{field}_stddev"]), 1.0) for field in fields
    }
    covariance = np.asarray(
        repository.standardized_covariance(
            finalization_id, project_id=project_id, fields=fields,
            means=means, stddevs=stddevs,
        ),
        dtype="float64",
    )
    if covariance.shape != (len(fields), len(fields)) or not np.isfinite(covariance).all():
        raise ProjectAnalysisError("Geometry covariance is incomplete or nonfinite.")
    # Numerical query aggregation can make a symmetric covariance differ by a
    # few ulps. PCA requires a real symmetric eigensystem.
    covariance = (covariance + covariance.T) / 2.0
    eigenvalues, eigenvectors = np.linalg.eigh(covariance)
    order = np.argsort(eigenvalues)[::-1]
    component_count = min(3, len(fields))
    selected = order[:component_count]
    values = np.maximum(eigenvalues[selected], 0.0)
    components = eigenvectors[:, selected].T
    # Eigenvector direction is mathematically arbitrary. Canonicalize each
    # component so retry/platform differences cannot mirror published axes.
    for component in components:
        anchor = int(np.argmax(np.abs(component)))
        if component[anchor] < 0.0:
            component *= -1.0
    total_variance = float(np.maximum(eigenvalues, 0.0).sum())
    explained = [0.0 if total_variance <= 0.0 else float(value / total_variance) for value in values]
    manifest = {
        "schema": "pelagia.project-analysis.geometry-pca.v1",
        "scope": "full_finalization_population",
        "input_observation_count": int(statistics["total"]),
        "geometry_eligible_count": eligible,
        "excluded_unknown_geometry_count": int(statistics["total"]) - eligible,
        "features": fields,
        "missing_value_policy": "feature mean imputation recorded in this manifest",
        "means": means,
        "standard_deviations": stddevs,
        "observed_standard_deviations": observed_stddevs,
        "constant_features": constant_fields,
        "components": components.tolist(),
        "eigenvalues": values.tolist(),
        "explained_variance_ratio": explained,
        "component_count": component_count,
        "implementation": "numpy.linalg.eigh over PostgreSQL population covariance",
        "numpy_version": np.__version__,
        "component_sign_convention": "largest-absolute-loading is nonnegative",
    }
    return repository.publish_geometry_pca(
        product["id"], project_id=project_id, finalization_id=finalization_id,
        lifecycle_revision=lifecycle_revision, fields=fields, means=means,
        stddevs=stddevs, components=components.tolist(), manifest=manifest,
    )


def _embedding_umap_hdbscan(
    repository: ProjectFinalizationRepository, context, *, product: dict[str, Any],
    project_id: str, finalization_id: str, lifecycle_revision: int,
) -> dict[str, Any]:
    pinned_run_id = (product.get("manifest") or {}).get("inference_run_id")
    declared_source = dict(product.get("manifest") or {})
    inference_run_id, rows, total, excluded_other_sources = repository.embedding_rows(
        finalization_id, project_id=project_id, inference_run_id=pinned_run_id,
        limit=MAX_UMAP_VECTOR_SCAN + 1,
    )
    source_manifest = {
        "selection_policy": "one_product_per_frozen_inference_run",
        "inference_run_id": inference_run_id,
        "input_embedding_count": total,
        "excluded_other_source_embedding_count": excluded_other_sources,
        "frozen_evidence_count": int(declared_source.get("frozen_evidence_count") or 0),
        "model_artifact_id": declared_source.get("model_artifact_id"),
        "model_selector": declared_source.get("model_selector"),
    }
    if inference_run_id is None:
        return repository.mark_product_unavailable(
            product["id"], project_id=project_id, finalization_id=finalization_id,
            lifecycle_revision=lifecycle_revision,
            manifest={
                "schema": "pelagia.project-analysis.embedding-umap-hdbscan.v1",
                "reason": "No persisted compatible embedding source is present in the finalization.",
                "scope": "unavailable",
                **source_manifest,
            },
        )
    if total > MAX_UMAP_VECTOR_SCAN:
        return repository.mark_product_unavailable(
            product["id"], project_id=project_id, finalization_id=finalization_id,
            lifecycle_revision=lifecycle_revision,
            manifest={
                "schema": "pelagia.project-analysis.embedding-umap-hdbscan.v1",
                "reason": (
                    f"The exact embedding cohort has {total} records; the validated UMAP/HDBSCAN "
                    f"bound is {MAX_UMAP_VECTOR_SCAN}. No sampled result was substituted."
                ),
                "scope": "unavailable_exact_bound",
                **source_manifest,
                "validated_limit": MAX_UMAP_VECTOR_SCAN,
            },
        )
    kvstore = context.kvstore_for_project(project_id, initialize=False)
    if kvstore is None:
        return repository.mark_product_unavailable(
            product["id"], project_id=project_id, finalization_id=finalization_id,
            lifecycle_revision=lifecycle_revision,
            manifest={
                "schema": "pelagia.project-analysis.embedding-umap-hdbscan.v1",
                "reason": "The project embedding store is unavailable.",
                "scope": "unavailable",
                **source_manifest,
            },
        )
    readable: list[tuple[str, np.ndarray]] = []
    unreadable = 0
    for row in rows:
        snapshot = row["evidence_snapshot"]
        try:
            values = np.asarray(
                np.load(io.BytesIO(kvstore.get_store(snapshot["embedding_payload_ref"])), allow_pickle=False),
                dtype="float64",
            ).reshape(-1)
        except (KeyError, OSError, TypeError, ValueError):
            unreadable += 1
            continue
        if values.size == 0 or not np.isfinite(values).all():
            unreadable += 1
            continue
        readable.append((str(row["observation_id"]), values))
    by_dimension: dict[int, list[tuple[str, np.ndarray]]] = {}
    for item in readable:
        by_dimension.setdefault(int(item[1].size), []).append(item)
    if not by_dimension:
        reason = "No readable finite embeddings are available in the sealed source."
        return repository.mark_product_unavailable(
            product["id"], project_id=project_id, finalization_id=finalization_id,
            lifecycle_revision=lifecycle_revision,
            manifest={"schema": "pelagia.project-analysis.embedding-umap-hdbscan.v1",
                      "reason": reason, "scope": "unavailable",
                      **source_manifest,
                      "unreadable_embedding_count": unreadable},
        )
    dimension, compatible = min(by_dimension.items(), key=lambda item: (-len(item[1]), item[0]))
    if len(compatible) < 5:
        return repository.mark_product_unavailable(
            product["id"], project_id=project_id, finalization_id=finalization_id,
            lifecycle_revision=lifecycle_revision,
            manifest={"schema": "pelagia.project-analysis.embedding-umap-hdbscan.v1",
                      "reason": "UMAP/HDBSCAN requires at least five compatible embeddings.",
                      "scope": "unavailable", **source_manifest,
                      "compatible_embedding_count": len(compatible),
                      "vector_dimension": dimension},
        )
    matrix = np.vstack([values for _, values in compatible])
    try:
        coordinates = FeatureSpaceService._reduce_umap(matrix)
        labels, probabilities = FeatureSpaceService._cluster_hdbscan(
            coordinates, min_cluster_size=max(5, min(50, len(compatible) // 20)),
            min_samples=None, cluster_selection_epsilon=0.0,
            cluster_selection_method="eom",
        )
    except (FeatureSpaceError, FloatingPointError, TypeError, ValueError) as exc:
        return repository.mark_product_unavailable(
            product["id"], project_id=project_id, finalization_id=finalization_id,
            lifecycle_revision=lifecycle_revision,
            manifest={"schema": "pelagia.project-analysis.embedding-umap-hdbscan.v1",
                      "reason": str(exc), "scope": "unavailable_dependency",
                      **source_manifest},
        )
    if coordinates.shape != (len(compatible), UMAP_DIMENSIONS) or not np.isfinite(coordinates).all():
        raise ProjectAnalysisError("UMAP returned invalid finalized-project coordinates.")
    points = [
        {"observation_id": observation_id, "coordinates": coordinates[index].tolist(),
         "cluster_label": int(labels[index]), "membership_strength": float(probabilities[index])}
        for index, (observation_id, _) in enumerate(compatible)
    ]
    min_cluster_size = max(5, min(50, len(compatible) // 20))
    manifest = {
        "schema": "pelagia.project-analysis.embedding-umap-hdbscan.v1",
        "scope": "full_compatible_inference_run",
        **source_manifest,
        "compatible_embedding_count": len(compatible),
        "incompatible_embedding_count": len(readable) - len(compatible),
        "unreadable_embedding_count": unreadable,
        "vector_dimension": dimension,
        "component_count": UMAP_DIMENSIONS,
        "random_seed": UMAP_RANDOM_SEED,
        "umap": {"metric": "cosine", "n_neighbors": min(15, len(compatible) - 1),
                 "min_dist": 0.1, "init": "random"},
        "hdbscan": {"metric": "euclidean", "min_cluster_size": min_cluster_size,
                    "min_samples": None, "cluster_selection_epsilon": 0.0,
                    "cluster_selection_method": "eom"},
        "cluster_count": len({int(label) for label in labels if int(label) >= 0}),
        "noise_count": int(np.count_nonzero(labels < 0)),
    }
    return repository.publish_embedding_analysis(
        product["id"], project_id=project_id, finalization_id=finalization_id,
        lifecycle_revision=lifecycle_revision, points=points, manifest=manifest,
    )


def run_finalization_analysis(job: dict[str, Any], context) -> dict[str, Any]:
    """Produce and atomically publish products for one fenced lifecycle revision."""
    payload = dict(job.get("payload") or {})
    finalization_id = str(payload.get("finalization_id") or "")
    lifecycle_revision = int(payload.get("lifecycle_revision") or -1)
    project_id = str(job["project_id"])
    if not finalization_id or lifecycle_revision < 1:
        raise ProjectAnalysisError("Finalization analysis job payload is incomplete.")
    repository = ProjectFinalizationRepository(context.repository)
    reporter = JobProgressReporter(
        job, context, stage="feature_space_analysis", unit="finalization_phase",
        total=3, emit_every=1,
    )
    try:
        reporter.start("Capturing finalized project population")
        repository.capture_snapshot(
            finalization_id, project_id=project_id,
            lifecycle_revision=lifecycle_revision,
        )
        reporter.update(1, current={"phase": "geometry_pca"},
                        message="Computing finalized geometry PCA", force=True)
        finalization, products = repository.begin_analysis(
            finalization_id, project_id=project_id, lifecycle_revision=lifecycle_revision,
        )
        by_key = {str(product["product_key"]): product for product in products}
        geometry = by_key.get("geometry_pca")
        recipes = dict((finalization.get("manifest") or {}).get("recipes") or {})
        if geometry is None and "model_embedding_artifacts" not in recipes:
            raise ProjectAnalysisError("Required geometry PCA product was not declared.")
        if geometry is not None and geometry["status"] not in {"ready", "unavailable"}:
            _geometry_pca(
                repository, product=geometry, project_id=project_id,
                finalization_id=finalization_id, lifecycle_revision=lifecycle_revision,
            )
        reporter.update(2, current={"phase": "embedding_analysis"},
                        message="Computing finalized embedding products", force=True)
        for embedding in products:
            if (
                embedding["kind"] == "embedding_umap_hdbscan"
                and embedding["status"] not in {"ready", "unavailable"}
            ):
                reporter.checkpoint()
                _embedding_umap_hdbscan(
                    repository, context, product=embedding, project_id=project_id,
                    finalization_id=finalization_id, lifecycle_revision=lifecycle_revision,
                )
        build_model_artifacts(
            repository, context, products=products, project_id=project_id,
            finalization_id=finalization_id, lifecycle_revision=lifecycle_revision,
            checkpoint=reporter.checkpoint,
        )
        completed = repository.complete_analysis(
            finalization_id, project_id=project_id, lifecycle_revision=lifecycle_revision,
        )
        products = repository.list_products(finalization_id, project_id=project_id) or []
        reporter.finish(completed=3, message="Finalized project assets are ready")
        return {
            "operation": "project_finalization_postprocessing",
            "finalization_id": str(completed["id"]),
            "lifecycle_revision": lifecycle_revision,
            "status": completed["status"],
            "products": [
                {"id": str(product["id"]), "product_key": product["product_key"],
                 "status": product["status"], "point_count": int(product["point_count"])}
                for product in products
            ],
        }
    except Exception as exc:
        repository.fail_analysis(
            finalization_id, project_id=project_id, lifecycle_revision=lifecycle_revision,
            message=str(exc),
        )
        raise


def handle(job: dict[str, Any], context) -> dict[str, Any]:
    """Worker-stage entrypoint used by the shared feature-space dispatcher."""
    return run_finalization_analysis(job, context)
