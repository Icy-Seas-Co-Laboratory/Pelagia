"""Project Production recipe target orchestration."""

from __future__ import annotations

from typing import Any

from ..storage.project_preset_targets import ProjectPresetTargetRepository


class ProjectPresetTargetService:
    """Resolve or change a pinned comparison target without scheduling work."""

    def __init__(self, repository: Any) -> None:
        self.repository = repository
        self.storage = ProjectPresetTargetRepository(repository)

    def get(self, *, project_id: str) -> dict[str, Any]:
        return self.storage.get(project_id=project_id)

    def set(self, **kwargs: Any) -> dict[str, Any]:
        revision_id = kwargs.get("preset_revision_id")
        if revision_id is not None:
            from ..storage.processing_presets import ProcessingPresetRepository
            from .processing_populations import ProcessingPopulationService

            # Preserve project isolation before reporting scientific-execution
            # compatibility. A revision from another project is unavailable,
            # not an invalid recipe whose details should be disclosed.
            if ProcessingPresetRepository(self.repository).get_revision(
                str(revision_id), project_id=str(kwargs["project_id"]),
            ) is None:
                raise KeyError("Preset revision is unavailable in this project.")
            ProcessingPopulationService(self.repository)._preset_snapshot(
                str(kwargs["project_id"]), str(revision_id),
            )
        return self.storage.set(**kwargs)

    def comparison(
        self, *, project_id: str, preset_revision_id: str | None
    ) -> dict[str, Any]:
        if preset_revision_id:
            return {
                "source": "explicit_revision",
                "target_key": None,
                "preset_revision_id": preset_revision_id,
                "target_revision": None,
                "preset_name": None,
                "preset_revision_number": None,
            }
        target = self.get(project_id=project_id)
        return {
            "source": (
                "project_production_target"
                if target["preset_revision_id"] is not None
                else "recorded_production"
            ),
            "target_key": target["target_key"],
            "preset_revision_id": (
                None
                if target["preset_revision_id"] is None
                else str(target["preset_revision_id"])
            ),
            "target_revision": target["revision"],
            "preset_name": target["preset_name"],
            "preset_revision_number": target["preset_revision_number"],
        }
