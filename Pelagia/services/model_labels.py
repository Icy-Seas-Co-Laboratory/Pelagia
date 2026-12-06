"""Upgrade repair for project model catalogs, without scanning ROI evidence."""

from __future__ import annotations

from collections import OrderedDict
from typing import Any
from uuid import UUID, uuid4

from ..processing.oracle_client import OracleInferenceClient
from ..storage.model_labels import register_model_label_catalog


def sync_used_model_labels(context, *, project_id: str | None = None) -> dict[str, Any]:
    """Import full sealed catalogs for models already attached to project runs.

    Normal processing registers catalogs when preparing a model. This bounded
    administrative repair also handles projects created before that behavior.
    It never derives a taxonomy from predictions and never annotates an ROI.
    """
    repository = context.repository
    if repository is None:
        raise RuntimeError("Model label repair requires PostgreSQL.")
    if project_id is not None:
        project_id = str(UUID(project_id))
    owned = context.oracle is None
    oracle = context.oracle if not owned else OracleInferenceClient(context.config.oracle)
    fetched: OrderedDict[tuple[str, str], Any] = OrderedDict()
    report: dict[str, Any] = {"models_examined": 0, "models_synced": 0,
                              "labels_created": 0, "unavailable": [], "errors": []}
    try:
        with repository.connect() as connection, connection.cursor(name=f"model_label_repair_{uuid4().hex}") as stream:
            stream.execute(
                f"""SELECT artifact.id,artifact.project_id,artifact.artifact_id,
                           artifact.artifact_fingerprint,artifact.metadata
                    FROM {repository.schema}.model_artifacts artifact
                    WHERE (%s::uuid IS NULL OR artifact.project_id=%s::uuid)
                      AND artifact.task IN ('classification','embedding')
                      AND EXISTS (SELECT 1 FROM {repository.schema}.classification_inference_runs run
                        WHERE run.project_id=artifact.project_id AND run.model_artifact_id=artifact.id)
                    ORDER BY artifact.project_id,artifact.id""",
                (project_id, project_id),
            )
            while rows := stream.fetchmany(8):
                for artifact in rows:
                    report["models_examined"] += 1
                    identity = {"project_id": str(artifact["project_id"]), "artifact_id": str(artifact["artifact_id"])}
                    try:
                        metadata = artifact.get("metadata") or {}
                        registration = metadata.get("label_catalog_registration") or {}
                        catalog = registration.get("labels")
                        if catalog is None:
                            catalog = (metadata.get("capabilities") or {}).get("labels")
                        if catalog is None:
                            fingerprint = artifact.get("artifact_fingerprint")
                            if not fingerprint:
                                report["unavailable"].append({**identity, "reason": "No pinned model fingerprint"})
                                continue
                            key = str(artifact["artifact_id"]), str(fingerprint)
                            if key not in fetched:
                                fetched[key] = oracle.get_model_labels(*key)
                                if len(fetched) > 8:
                                    fetched.popitem(last=False)
                            fetched.move_to_end(key)
                            payload = fetched[key]
                            catalog = None if payload is None else payload["labels"]
                        if catalog is None:
                            report["unavailable"].append({**identity, "reason": "The sealed model has no available label catalog"})
                            continue
                        with repository.connect() as write, write.cursor() as cursor:
                            result = register_model_label_catalog(
                                cursor, schema=repository.schema, project_id=identity["project_id"],
                                model_artifact_id=str(artifact["id"]), labels=catalog,
                            )
                            write.commit()
                        report["models_synced"] += 1
                        report["labels_created"] += result["created_label_count"]
                    except Exception as exc:
                        report["errors"].append({**identity, "message": str(exc)})
    finally:
        if owned:
            oracle.close()
    return report
