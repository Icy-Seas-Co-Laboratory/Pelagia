"""Project label registration from an immutable, trusted model catalog."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from typing import Any

from ..utils.serialization import json_ready


CATALOG_SCHEMA = "pelagia.model-label-catalog.v1"


def _text(value: object, *, required: bool) -> str | None:
    if value is None and not required:
        return None
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Model label catalog text fields must be non-empty strings.")
    return value.strip()


def normalize_model_label_catalog(labels: object) -> tuple[list[dict[str, Any]], str]:
    """Return a deterministic full catalog and its immutable digest."""
    if not isinstance(labels, Sequence) or isinstance(labels, (str, bytes, bytearray)):
        raise ValueError("Model label catalog must be a list.")
    normalized: list[dict[str, Any]] = []
    seen_indices: set[int] = set()
    seen_ids: dict[str, int] = {}
    for value in labels:
        if not isinstance(value, Mapping):
            raise ValueError("Model label catalog entries must be objects.")
        index = value.get("class_index")
        if isinstance(index, bool) or not isinstance(index, int) or index < 0:
            raise ValueError("Model label class_index must be a nonnegative integer.")
        if index in seen_indices:
            raise ValueError("Model label catalog contains a duplicate class_index.")
        name = _text(value.get("name") or value.get("label_name"), required=True)
        label_id = _text(value.get("label_id"), required=False)
        if label_id is not None:
            other_index = seen_ids.get(label_id)
            if other_index is not None and other_index != index:
                raise ValueError("Model label catalog contains a duplicate label_id.")
            seen_ids[label_id] = index
        seen_indices.add(index)
        row = {"class_index": index, "label_id": label_id, "name": name}
        for key in ("concept_id", "concept_node_id", "concept_relationship"):
            identity = _text(value.get(key), required=False)
            if identity is not None:
                row[key] = identity
        normalized.append(row)
    normalized.sort(key=lambda row: row["class_index"])
    canonical = json.dumps(
        {"schema": CATALOG_SCHEMA, "labels": normalized},
        sort_keys=True, separators=(",", ":"), ensure_ascii=False,
    )
    return normalized, hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def register_model_label_catalog(
    cursor: Any, *, schema: str, project_id: str, model_artifact_id: str,
    labels: object | None,
) -> dict[str, Any]:
    """Register one full sealed catalog without changing existing label semantics.

    The caller owns the transaction. An absent catalog is truthful absence: it
    never creates labels from top predictions or positional guesses.
    """
    cursor.execute(
        f"""SELECT id,task,metadata FROM {schema}.model_artifacts
            WHERE id=%s AND project_id=%s FOR UPDATE""",
        (model_artifact_id, project_id),
    )
    artifact = cursor.fetchone()
    if artifact is None:
        raise KeyError(model_artifact_id)
    if labels is None:
        return {
            "model_artifact_id": str(artifact["id"]), "catalog_digest": None,
            "label_count": 0, "created_label_count": 0, "mappings": {},
        }
    if str(artifact["task"]) not in {"classification", "embedding"}:
        raise ValueError(
            "Only classification or class-aware embedding artifacts may register a label catalog."
        )

    catalog, digest = normalize_model_label_catalog(labels)
    metadata = dict(artifact.get("metadata") or {})
    watermark = metadata.get("label_catalog_registration")
    if isinstance(watermark, Mapping):
        existing_digest = watermark.get("digest")
        if existing_digest is not None and existing_digest != digest:
            raise ValueError(
                "Immutable model artifact is already registered with a different label catalog."
            )

    # Normal job retries should be one verification query, not one upsert per
    # class. The join also proves every mapping remains project-local.
    if isinstance(watermark, Mapping) and watermark.get("digest") == digest:
        cursor.execute(
            f"""SELECT mapping.class_index,mapping.oracle_label_id,
                       mapping.oracle_label_name,mapping.project_label_id,
                       mapping.metadata,label.name AS project_label_name
                FROM {schema}.model_class_mappings mapping
                JOIN {schema}.classification_labels label
                  ON label.id=mapping.project_label_id AND label.project_id=%s
                WHERE mapping.model_artifact_id=%s
                ORDER BY mapping.class_index""",
            (project_id, model_artifact_id),
        )
        mapped = cursor.fetchall()
        expected = {int(row["class_index"]): row for row in catalog}
        valid = len(mapped) == len(catalog)
        for row in mapped:
            item = expected.get(int(row["class_index"]))
            valid = valid and item is not None
            if item is None:
                continue
            valid = valid and str(row["oracle_label_name"]) == str(item["name"])
            valid = valid and str(row["project_label_name"]) == str(item["name"])
            if item["label_id"] is not None:
                valid = valid and str(row["oracle_label_id"]) == str(item["label_id"])
            identity = {
                key: item[key]
                for key in ("concept_id", "concept_node_id", "concept_relationship")
                if key in item
            }
            if identity:
                valid = valid and dict(row.get("metadata") or {}).get("sealed_catalog") == identity
        if valid:
            if watermark.get("labels") != catalog or watermark.get("schema") != CATALOG_SCHEMA:
                registration = {
                    "schema": CATALOG_SCHEMA, "digest": digest,
                    "label_count": len(catalog), "labels": catalog,
                }
                cursor.execute(
                    f"""UPDATE {schema}.model_artifacts
                        SET metadata=metadata || %s::jsonb
                        WHERE id=%s AND project_id=%s""",
                    (
                        json.dumps(json_ready({"label_catalog_registration": registration})),
                        model_artifact_id, project_id,
                    ),
                )
            return {
                "model_artifact_id": str(artifact["id"]), "catalog_digest": digest,
                "label_count": len(catalog), "created_label_count": 0,
                "mappings": {
                    int(row["class_index"]): str(row["project_label_id"])
                    for row in mapped
                },
            }

    names = sorted({str(row["name"]) for row in catalog})
    labels_by_name: dict[str, dict[str, Any]] = {}
    if names:
        cursor.execute(
            f"""SELECT id,name,display_name,metadata,deprecated_at
                FROM {schema}.classification_labels
                WHERE project_id=%s AND name=ANY(%s::text[]) FOR UPDATE""",
            (project_id, names),
        )
        labels_by_name = {str(row["name"]): row for row in cursor.fetchall()}

    created = 0
    for name in names:
        if name in labels_by_name:
            continue
        cursor.execute(
            f"""INSERT INTO {schema}.classification_labels
                (project_id,name,display_name,metadata)
                VALUES (%s,%s,%s,%s::jsonb)
                ON CONFLICT (project_id,name) DO NOTHING
                RETURNING id,name,display_name,metadata,deprecated_at""",
            (project_id, name, name, json.dumps({"source": "oracle_builder_model_catalog"})),
        )
        row = cursor.fetchone()
        if row is None:
            cursor.execute(
                f"""SELECT id,name,display_name,metadata,deprecated_at
                    FROM {schema}.classification_labels
                    WHERE project_id=%s AND name=%s FOR UPDATE""",
                (project_id, name),
            )
            row = cursor.fetchone()
        else:
            created += 1
        if row is None:  # pragma: no cover - unique insert/select is atomic
            raise RuntimeError("Project label registration did not return a row.")
        labels_by_name[name] = row

    cursor.execute(
        f"""SELECT class_index,oracle_label_id,oracle_label_name,project_label_id,metadata
            FROM {schema}.model_class_mappings
            WHERE model_artifact_id=%s FOR UPDATE""",
        (model_artifact_id,),
    )
    existing_mappings = {int(row["class_index"]): row for row in cursor.fetchall()}
    catalog_indices = {int(row["class_index"]) for row in catalog}
    if set(existing_mappings) - catalog_indices:
        raise ValueError("Model class mappings contain classes absent from the sealed catalog.")
    mappings: dict[int, str] = {}
    for item in catalog:
        index = int(item["class_index"])
        label_id = item["label_id"]
        name = str(item["name"])
        identity = {
            key: item[key]
            for key in ("concept_id", "concept_node_id", "concept_relationship")
            if key in item
        }
        project_label_id = str(labels_by_name[name]["id"])
        existing = existing_mappings.get(index)
        if existing is None:
            cursor.execute(
                f"""INSERT INTO {schema}.model_class_mappings
                    (model_artifact_id,class_index,oracle_label_id,
                     oracle_label_name,project_label_id,metadata)
                    VALUES (%s,%s,%s,%s,%s,%s::jsonb)""",
                (
                    model_artifact_id, index, label_id, name, project_label_id,
                    json.dumps({"sealed_catalog": identity} if identity else {}),
                ),
            )
        else:
            existing_id = existing.get("oracle_label_id")
            existing_name = existing.get("oracle_label_name")
            existing_project_label = existing.get("project_label_id")
            if existing_id is not None and label_id is not None and str(existing_id) != label_id:
                raise ValueError("Model class mapping conflicts with the sealed label identifier.")
            if existing_name is not None and str(existing_name) != name:
                raise ValueError("Model class mapping conflicts with the sealed label name.")
            if existing_project_label is not None and str(existing_project_label) != project_label_id:
                raise ValueError("Model class mapping conflicts with the project label.")
            stored_identity = dict(existing.get("metadata") or {}).get("sealed_catalog")
            if isinstance(stored_identity, Mapping):
                for key, value in identity.items():
                    if stored_identity.get(key) not in {None, value}:
                        raise ValueError(
                            "Model class mapping conflicts with sealed concept identity."
                        )
            cursor.execute(
                f"""UPDATE {schema}.model_class_mappings
                    SET oracle_label_id=coalesce(oracle_label_id,%s),
                        oracle_label_name=coalesce(oracle_label_name,%s),
                        project_label_id=coalesce(project_label_id,%s),
                        metadata=CASE WHEN %s::jsonb = '{{}}'::jsonb THEN metadata
                                      ELSE jsonb_set(
                                          metadata, '{{sealed_catalog}}',
                                          coalesce(metadata->'sealed_catalog', '{{}}'::jsonb)
                                              || %s::jsonb,
                                          true
                                      ) END
                    WHERE model_artifact_id=%s AND class_index=%s""",
                (
                    label_id, name, project_label_id, json.dumps(identity),
                    json.dumps(identity), model_artifact_id, index,
                ),
            )
        mappings[index] = project_label_id

    registration = {
        "schema": CATALOG_SCHEMA, "digest": digest,
        "label_count": len(catalog), "labels": catalog,
    }
    cursor.execute(
        f"""UPDATE {schema}.model_artifacts
            SET metadata=metadata || %s::jsonb
            WHERE id=%s AND project_id=%s""",
        (
            json.dumps(json_ready({"label_catalog_registration": registration})),
            model_artifact_id, project_id,
        ),
    )
    return {
        "model_artifact_id": str(artifact["id"]), "catalog_digest": digest,
        "label_count": len(catalog), "created_label_count": created,
        "mappings": mappings,
    }
