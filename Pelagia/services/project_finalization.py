"""Application workflow for project asset finalization and thaw."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from ..storage.project_finalization import ProjectFinalizationRepository


class ProjectFinalizationService:
    def __init__(self, repository) -> None:
        self.storage = ProjectFinalizationRepository(repository)

    def preview(self, *, project_id: str) -> dict[str, Any]:
        return self.storage.preview(project_id=project_id)

    def submit(
        self, *, project_id: str, request_id: UUID, expected_revision: int,
        requested_by_user_id: str | None, requested_by_username: str,
        include_embedding_analysis: bool,
        postprocessing_config: dict[str, int] | None = None,
    ) -> tuple[dict[str, Any], str]:
        return self.storage.seal(
            project_id=project_id, request_id=request_id,
            expected_revision=expected_revision,
            requested_by_user_id=requested_by_user_id,
            requested_by_username=requested_by_username,
            recipes={
                "geometry_pca": False,
                # Existing finalized per-run products remain readable, but new
                # work is grouped by immutable model artifact.
                "embedding_umap_hdbscan": False,
                "model_embedding_artifacts": {
                    "enabled": include_embedding_analysis,
                    "config": dict(postprocessing_config or {}),
                },
            },
        )

    def current(self, *, project_id: str) -> dict[str, Any]:
        row = self.storage.get_current(project_id=project_id)
        if row is None:
            raise KeyError("Project was not found.")
        lifecycle = {
            "project_id": row["lifecycle_project_id"], "state": row["state"],
            "revision": row["revision"],
            "active_finalization_id": row["active_finalization_id"],
            "updated_at": row["lifecycle_updated_at"],
        }
        finalization = None if row.get("id") is None else {
            key: value for key, value in row.items()
            if key not in {
                "lifecycle_project_id", "state", "revision",
                "active_finalization_id", "lifecycle_updated_at",
            }
        }
        return {"lifecycle": lifecycle, "finalization": finalization}

    def get(self, finalization_id: UUID, *, project_id: str) -> dict[str, Any]:
        row = self.storage.get(finalization_id, project_id=project_id)
        if row is None:
            raise KeyError("Finalization was not found.")
        return row

    def products(self, finalization_id: UUID, *, project_id: str) -> list[dict[str, Any]]:
        rows = self.storage.list_products(finalization_id, project_id=project_id)
        if rows is None:
            raise KeyError("Finalization was not found.")
        return rows

    def points(
        self, product_id: UUID, *, project_id: str,
        after_observation_id: UUID | None, limit: int,
    ) -> list[dict[str, Any]]:
        rows = self.storage.list_points(
            product_id, project_id=project_id,
            after_observation_id=after_observation_id, limit=limit,
        )
        if rows is None:
            raise KeyError("Analysis product was not found.")
        return rows

    def artifact_batches(
        self, product_id: UUID, *, project_id: str,
    ) -> list[dict[str, Any]]:
        rows = self.storage.list_artifact_batches(product_id, project_id=project_id)
        if rows is None:
            raise KeyError("Analysis product was not found.")
        return rows

    def artifact_batch(
        self, product_id: UUID, *, project_id: str, ordinal: int,
    ) -> dict[str, Any]:
        row = self.storage.get_artifact_batch(
            product_id, project_id=project_id, ordinal=ordinal,
        )
        if row is None:
            raise KeyError("Analysis artifact batch was not found.")
        return row

    def thaw(
        self, finalization_id: UUID, *, project_id: str,
        request_id: UUID, expected_revision: int,
    ) -> tuple[dict[str, Any], str]:
        return self.storage.thaw(
            finalization_id, project_id=project_id, request_id=request_id,
            expected_revision=expected_revision,
        )

    def retry(
        self, finalization_id: UUID, *, project_id: str,
        request_id: UUID, expected_revision: int,
        requested_by_user_id: str | None, requested_by_username: str,
    ) -> tuple[dict[str, Any], str]:
        return self.storage.retry(
            finalization_id, project_id=project_id, request_id=request_id,
            expected_revision=expected_revision,
            requested_by_user_id=requested_by_user_id,
            requested_by_username=requested_by_username,
        )
