"""High-consequence acceptance coverage for the ROI interchange boundary.

These tests deliberately compare scientific meaning rather than row counts.  IDs
which are local to a Pelagia project may change, but source IDs, graph topology,
opaque fields, and payload bytes must survive an export/import/export cycle.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import uuid
from collections.abc import Iterable
from pathlib import Path

import cv2
import numpy as np
import pytest
from oracle_data_contracts.datasets import initialize_database
from oracle_data_contracts.datasets.repository import SQLiteDatasetRepository

from Pelagia.domain import PipelineStage
from Pelagia.services.refinement_runs import RefinementRunService
from Pelagia.services.roi_interchange import (
    RoiInterchangeError,
    export_training_dataset,
    import_roi_dataset,
)
from Pelagia.storage.observation_annotations import ObservationAnnotationRepository
from Pelagia.storage.observation_reviews import ObservationReviewRepository
from Pelagia.storage.refinement_generations import RefinementGenerationRepository
from Pelagia.storage.review_collections import ReviewCollectionRepository
from Pelagia.storage.review_vocabularies import ReviewVocabularyRepository
from Pelagia.storage.scientific_selections import ScientificSelectionRepository
from test_refinement_generations import _candidate, _worker
from test_roi_interchange_postgres import _operation, roi_repository  # noqa: F401


_CREATED_1 = "2025-01-02T03:04:05+00:00"
_CREATED_2 = "2025-01-02T03:05:05+00:00"


def _sha256(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _oracle_classification_source(
    path: Path, *, item_count: int = 1, include_whole_graph: bool = True,
) -> dict[str, object]:
    """Create an Oracle dataset containing both understood and future data."""

    images: dict[str, bytes] = {}
    with sqlite3.connect(path) as connection:
        initialize_database(connection, "classification", name="external-whole-graph")
        dataset = SQLiteDatasetRepository(connection)
        dataset_id = str(connection.execute(
            "SELECT dataset_id FROM dataset WHERE singleton=1"
        ).fetchone()[0])
        parent_label = dataset.add_classification_label(
            class_index=0, name="external-parent",
            metadata={"label-sentinel": "external-parent-metadata"},
        )
        child_label = dataset.add_classification_label(
            class_index=1, name="external-child",
            metadata={"label-sentinel": "external-child-metadata"},
        )
        connection.execute(
            "UPDATE classification_labels SET parent_label_id=? WHERE label_id=?",
            (parent_label, child_label),
        )

        item_ids: list[str] = []
        annotation_ids: list[str] = []
        for index in range(item_count):
            image = (np.arange(30, dtype=np.uint8).reshape(5, 6) + index)
            ok, encoded = cv2.imencode(".png", image)
            assert ok
            payload = encoded.tobytes()
            asset = dataset.add_asset(
                payload, encoding="png", media_type="image/png",
                shape=image.shape, dtype=image.dtype.str,
                original_filename=f"external-{index}.png",
                metadata={"asset-sentinel": f"external-asset-{index}"},
            )
            item_id = dataset.add_item(
                source_key=f"external-source-{index}",
                metadata={"item-sentinel": f"external-item-{index}"},
                image_shape=image.shape,
            )
            annotation_id = dataset.add_classification_item(
                item_id=item_id, image_asset_id=asset.asset_id,
                label_id=parent_label, annotator="external:scientist",
                metadata={"annotation-sentinel": "external-first-annotation"},
            )
            connection.execute(
                """UPDATE classification_annotations
                   SET created_at=?, status='deprecated', is_current=0,
                       notes='external first label'
                   WHERE annotation_id=?""",
                (_CREATED_1, annotation_id),
            )
            current_id = f"external-current-annotation-{index}"
            connection.execute(
                """INSERT INTO classification_annotations
                   (annotation_id,item_id,label_id,created_at,annotator,source,
                    confidence,status,is_current,parent_annotation_id,notes,metadata_json)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    current_id, item_id, child_label, _CREATED_2,
                    "external:scientist", "manual", 0.99, "accepted", 1,
                    annotation_id, "external current label",
                    json.dumps({"annotation-sentinel": "external-current-annotation"}),
                ),
            )
            item_ids.append(str(item_id))
            annotation_ids.extend([str(annotation_id), current_id])
            images[str(item_id)] = payload

        evidence_payloads: dict[str, bytes] = {}
        unknown_blob_payload = b"\x00future-known-table-column\xff"
        evidence_ids: dict[str, str] = {}
        if include_whole_graph:
            connection.execute(
                """INSERT INTO classification_annotation_reviews
                   (review_id,annotation_id,reviewer,decision,created_at,notes,metadata_json)
                   VALUES (?,?,?,?,?,?,?)""",
                (
                    "external-annotation-review", annotation_ids[-1],
                    "external:reviewer", "verified", _CREATED_2,
                    "external review notes",
                    json.dumps({"review-sentinel": "external-annotation-review"}),
                ),
            )
            connection.execute(
                """INSERT INTO inference_runs
                   (inference_run_id,dataset_id,dataset_fingerprint_sha256,
                    model_artifact_id,model_run_id,model_artifact_fingerprint_sha256,
                    name,status,created_at,completed_at,input_contract_json,
                    parameters_json,software_environment_json,metadata_json)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    "external-inference-run", dataset_id, "1" * 64,
                    "external-model-artifact", "external-model-run", "2" * 64,
                    "external model evidence", "complete", _CREATED_1, _CREATED_2,
                    json.dumps({"contract-sentinel": "external-contract"}),
                    json.dumps({"parameter-sentinel": "external-parameters"}),
                    json.dumps({"environment-sentinel": "external-environment"}),
                    json.dumps({"run-sentinel": "external-inference-run"}),
                ),
            )
            connection.execute(
                """INSERT INTO annotation_labels
                   (label_id,dataset_id,name,display_name,parent_label_id,rank,
                    description,metadata_json,created_at)
                   VALUES (?,?,?,?,NULL,?,?,?,?)""",
                (
                    "external-evidence-label", dataset_id, "external-evidence-label",
                    "External evidence label", "species", "Evidence-only label",
                    json.dumps({"evidence-label-sentinel": "external-evidence-label"}),
                    _CREATED_1,
                ),
            )
            for role, payload in {
                "logits": np.array([0.1, 0.9], dtype=np.float32).tobytes(),
                "embedding": np.array([1.25, 2.5, 5.0], dtype=np.float32).tobytes(),
                "output": b"opaque-external-model-output",
            }.items():
                array_id = f"external-{role}-array"
                evidence_payloads[role] = payload
                evidence_ids[role] = array_id
                connection.execute(
                    """INSERT INTO evidence_arrays
                       (array_id,content_sha256,payload,encoding,media_type,shape_json,
                        dtype,created_at,metadata_json)
                       VALUES (?,?,?,?,?,?,?,?,?)""",
                    (
                        array_id, _sha256(payload), payload, "raw",
                        "application/octet-stream", json.dumps([len(payload)]),
                        "|u1", _CREATED_1,
                        json.dumps({"array-sentinel": f"external-{role}"}),
                    ),
                )
            connection.execute(
                """INSERT INTO model_evidence
                   (evidence_id,inference_run_id,item_id,predicted_label_id,
                    prediction_confidence,nearest_neighbor_similarity,
                    top_k_label_agreement,weighted_label_support,label_margin,
                    logits_array_id,embedding_array_id,output_array_id,
                    packet_json,metadata_json,created_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    "external-model-evidence", "external-inference-run", item_ids[0],
                    "external-evidence-label", 0.99, 0.88, 1.0, 0.91, 0.82,
                    evidence_ids["logits"], evidence_ids["embedding"],
                    evidence_ids["output"],
                    json.dumps({"packet-sentinel": "external-evidence-packet"}),
                    json.dumps({"evidence-sentinel": "external-model-evidence"}),
                    _CREATED_2,
                ),
            )
            # A future column in a known table and an entirely unknown table must
            # survive even though this Pelagia build cannot interpret either.
            connection.execute(
                "ALTER TABLE assets ADD COLUMN future_payload_json TEXT"
            )
            connection.execute(
                # SQLite typing is dynamic; a future producer need not declare
                # BLOB affinity in order to store bytes in an unknown column.
                "ALTER TABLE assets ADD COLUMN future_payload_blob"
            )
            connection.execute(
                "UPDATE assets SET future_payload_json=?,future_payload_blob=?",
                (
                    json.dumps({"unknown-column-sentinel": [1, {"kept": True}]}),
                    unknown_blob_payload,
                ),
            )
            connection.execute(
                "CREATE TABLE future_oracle_json(id TEXT PRIMARY KEY, document_json TEXT NOT NULL)"
            )
            connection.execute(
                "INSERT INTO future_oracle_json VALUES (?,?)",
                (
                    "future-row",
                    json.dumps({"unknown-table-sentinel": {"nested": [1, 2, 3]}}),
                ),
            )
        connection.commit()
    return {
        "item_ids": item_ids,
        "annotation_ids": annotation_ids,
        "image_payloads": images,
        "evidence_payloads": evidence_payloads,
        "unknown_blob_payload": unknown_blob_payload,
        "parent_label_id": str(parent_label),
        "child_label_id": str(child_label),
    }


def _export_operation(repository, *, project_id: str, selection_id: str) -> str:
    export_id = str(uuid.uuid4())
    with repository.connect() as connection, connection.cursor() as cursor:
        cursor.execute(
            f"""INSERT INTO {repository.schema}.roi_interchange_exports
               (id,project_id,request_id,request_digest,selection_id,task,name)
               VALUES (%s,%s,%s,%s,%s,'classification','semantic roundtrip')""",
            (
                export_id, project_id, uuid.uuid4(),
                hashlib.sha256(export_id.encode()).hexdigest(), selection_id,
            ),
        )
        connection.commit()
    return export_id


def _freeze(repository, *, project_id: str, observation_ids: Iterable[str]) -> dict:
    return ScientificSelectionRepository(repository).freeze_observations(
        project_id=project_id, owner_user_id=None, request_id=uuid.uuid4(), scope={},
        observation_ids=list(observation_ids),
    )


def _sqlite_semantic_text(path: Path) -> str:
    """Return all non-BLOB SQLite values, including extension JSON, as text."""

    values: list[str] = []
    with sqlite3.connect(path) as connection:
        connection.row_factory = sqlite3.Row
        tables = [row[0] for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
        ) if not str(row[0]).startswith("sqlite_")]
        for table in tables:
            quoted = str(table).replace('"', '""')
            values.append(str(connection.execute(
                "SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (table,),
            ).fetchone()[0]))
            for row in connection.execute(f'SELECT * FROM "{quoted}"'):
                values.extend(str(value) for value in row if not isinstance(value, bytes))
    return "\n".join(values)


def _sqlite_blob_hashes(path: Path) -> set[str]:
    hashes: set[str] = set()
    with sqlite3.connect(path) as connection:
        tables = [row[0] for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
        ) if not str(row[0]).startswith("sqlite_")]
        for table in tables:
            quoted = str(table).replace('"', '""')
            for row in connection.execute(f'SELECT * FROM "{quoted}"'):
                hashes.update(_sha256(value) for value in row if isinstance(value, bytes))
    return hashes


def _publish_native_observation(repository) -> tuple[str, str, bytes, bytes, bytes]:
    project, asset, _candidate_id, record = _candidate(repository, encoding="raw")
    run = RefinementRunService(repository).submit(
        project_id=project, request_id=uuid.uuid4(), asset_ids=[asset],
    )
    assert _worker(repository).run_once(
        stages=[PipelineStage.VERSIONED_ROI_REFINEMENT]
    ) == 1
    [generation] = RefinementGenerationRepository(repository).list_for_run(
        run, project_id=project,
    )
    [observation] = RefinementGenerationRepository(repository).list_outputs(
        generation["id"], project_id=project, limit=10,
    )
    truth_mask = bytes(repository.hot_store.get_store(observation["mask_payload_ref"]))
    candidate_mask = bytes(record.mask_payload)
    assert _sha256(truth_mask) != _sha256(candidate_mask)
    return (
        str(project), str(observation["id"]), bytes(record.roi_payload),
        truth_mask, candidate_mask,
    )


def _curate_native_graph(
    repository, *, project_id: str, observation_id: str,
) -> dict[str, object]:
    parent = repository.create_curation_label(
        project_id=project_id, name="native-parent", display_name="Native parent",
        stable_concept_id="native:parent",
        metadata={"label-sentinel": "native-parent-metadata"},
    )
    child = repository.create_curation_label(
        project_id=project_id, name="native-child", display_name="Native child",
        stable_concept_id="native:child", parent_label_id=str(parent["id"]),
        metadata={"label-sentinel": "native-child-metadata"},
    )
    annotations = ObservationAnnotationRepository(repository)
    first_annotation = annotations.assign(
        project_id=project_id, observation_id=observation_id,
        label_id=str(parent["id"]), expected_current_id=None,
        actor_user_id=None, actor_username="local:scientist",
        notes="native first annotation",
    )
    second_annotation = annotations.assign(
        project_id=project_id, observation_id=observation_id,
        label_id=str(child["id"]), expected_current_id=str(first_annotation["id"]),
        actor_user_id=None, actor_username="local:scientist",
        notes="native current annotation",
    )
    reviews = ObservationReviewRepository(repository)
    first_review = reviews.assign(
        project_id=project_id, observation_id=observation_id,
        status="needs_review", expected_current_id=None,
        actor_user_id=None, actor_username="local:reviewer",
    )
    second_review = reviews.assign(
        project_id=project_id, observation_id=observation_id,
        status="verified", expected_current_id=str(first_review["id"]),
        actor_user_id=None, actor_username="local:reviewer",
    )

    vocabularies = ReviewVocabularyRepository(repository)
    vocabulary = vocabularies.create_revision_with_concepts(
        project_id=project_id, name="native vocabulary", source_key="acceptance",
        manifest={"vocabulary-sentinel": "native-vocabulary"},
        concepts=[
            {
                "stable_concept_id": "native:tag-parent", "kind": "target_tag",
                "name": "Native tag parent", "selectable": True,
                "metadata": {"tag-sentinel": "native-tag-parent"},
            },
            {
                "stable_concept_id": "native:tag-child", "kind": "target_tag",
                "name": "Native tag child", "selectable": True,
                "parent_stable_concept_id": "native:tag-parent",
                "metadata": {"tag-sentinel": "native-tag-child"},
            },
        ], actor_user_id=None, actor_username="local:manager",
    )
    vocabularies.publish(project_id=project_id, vocabulary_id=str(vocabulary["id"]))
    concepts = vocabularies.get_revision(
        project_id=project_id, vocabulary_id=str(vocabulary["id"]),
    )["concepts"]
    child_concept = next(
        concept for concept in concepts
        if concept["stable_concept_id"] == "native:tag-child"
    )
    vocabularies.apply_tags(
        project_id=project_id, observation_id=observation_id,
        concept_ids=[str(child_concept["id"])], action="add",
        actor_user_id=None, actor_username="local:scientist",
        expected_current_ids=[],
    )

    embedding = np.array([3.5, 7.0, 14.0], dtype=np.float32).tobytes()
    embedding_ref = str(repository.hot_store.put_store(embedding))
    inference = repository.create_classification_inference_run(
        project_id=project_id, job_id=None, model_selector="native:model",
        artifact_id="native-model-artifact", artifact_fingerprint="3" * 64,
        output_schema_version="acceptance-v1",
        parameters={"run-sentinel": "native-inference-run"},
    )
    evidence_id = str(uuid.uuid4())
    with repository.connect() as connection, connection.cursor() as cursor:
        cursor.execute(
            f"""INSERT INTO {repository.schema}.classification_evidence
               (id,project_id,refined_detection_id,versioned_observation_id,
                inference_run_id,predicted_label_id,predicted_class_index,
                predicted_label_name,confidence,embedding_payload_ref,
                embedding_dtype,embedding_shape,embedding_sha256,probabilities,
                evidence_packet,oracle_result)
               VALUES (%s,%s,NULL,%s,%s,%s,1,'native-child',0.97,%s,'<f4',
                       '[3]'::jsonb,%s,%s::jsonb,%s::jsonb,%s::jsonb)""",
            (
                evidence_id, project_id, observation_id, inference["id"], child["id"],
                embedding_ref, _sha256(embedding),
                json.dumps([{"class_index": 1, "probability": 0.97}]),
                json.dumps({"evidence-sentinel": "native-evidence-packet"}),
                json.dumps({"result-sentinel": "native-oracle-result"}),
            ),
        )
        collection = ReviewCollectionRepository(repository).create_imported_in_cursor(
            cursor, project_id=project_id, name="Native acceptance collection",
            actor_user_id=None, actor_username="local:manager",
        )
        ReviewCollectionRepository(repository).attach_members_in_cursor(
            cursor, project_id=project_id, collection_id=str(collection["id"]),
            observation_ids=[observation_id], actor_user_id=None,
            actor_username="local:manager",
        )
        connection.commit()
    return {
        "annotation_ids": [str(first_annotation["id"]), str(second_annotation["id"])],
        "review_ids": [str(first_review["id"]), str(second_review["id"])],
        "evidence_id": evidence_id, "embedding": embedding,
    }


def test_export_import_reexport_preserves_semantic_graph_and_all_payloads(
    roi_repository, tmp_path: Path,
) -> None:
    (
        project_a, native_id, native_roi, native_truth_mask,
        native_candidate_mask,
    ) = _publish_native_observation(roi_repository)
    native_graph = _curate_native_graph(
        roi_repository, project_id=project_a, observation_id=native_id,
    )

    oracle_source = tmp_path / "external.sqlite"
    external = _oracle_classification_source(oracle_source)
    import_a = _operation(roi_repository, project_a, oracle_source)
    report_a = import_roi_dataset(
        roi_repository, oracle_source, project_id=project_a, import_id=import_a,
        collection_name="External acceptance collection", actor_user_id=None,
        actor_username="importer:a", duplicate_policy="reject", mask_policy="preserve",
        mask_preset_revision_id=None,
        expected_source_sha256=_sha256(oracle_source.read_bytes()),
    )
    assert report_a["imported_count"] == 1
    with roi_repository.connect() as connection, connection.cursor() as cursor:
        cursor.execute(
            f"""SELECT item.observation_id FROM {roi_repository.schema}.roi_interchange_items item
                WHERE item.import_id=%s AND item.project_id=%s""", (import_a, project_a),
        )
        external_a_id = str(cursor.fetchone()["observation_id"])
        cursor.execute(
            f"""SELECT id,parent_annotation_id,is_current,notes
                FROM {roi_repository.schema}.roi_label_annotations
                WHERE project_id=%s AND versioned_observation_id=%s
                ORDER BY created_at,id""", (project_a, external_a_id),
        )
        external_annotations = cursor.fetchall()
        assert len(external_annotations) == 2
        assert external_annotations[1]["parent_annotation_id"] == external_annotations[0]["id"]
        assert [row["is_current"] for row in external_annotations] == [False, True]
        assert [row["notes"] for row in external_annotations] == [
            "external first label", "external current label",
        ]
        cursor.execute(
            f"""SELECT child.name,parent.name AS parent_name
                FROM {roi_repository.schema}.roi_label_annotations annotation
                JOIN {roi_repository.schema}.classification_labels child
                  ON child.id=annotation.label_id AND child.project_id=annotation.project_id
                LEFT JOIN {roi_repository.schema}.classification_labels parent
                  ON parent.id=child.parent_label_id AND parent.project_id=child.project_id
                WHERE annotation.project_id=%s
                  AND annotation.versioned_observation_id=%s AND annotation.is_current""",
            (project_a, external_a_id),
        )
        assert cursor.fetchone() == {
            "name": "external-child", "parent_name": "external-parent",
        }
        cursor.execute(
            f"""SELECT status,is_current FROM {roi_repository.schema}.observation_review_assertions
                WHERE project_id=%s AND versioned_observation_id=%s
                ORDER BY created_at,id""", (project_a, external_a_id),
        )
        assert cursor.fetchall() == [{"status": "verified", "is_current": True}]
        cursor.execute(
            f"""SELECT evidence.embedding_sha256,evidence.evidence_packet,
                       run.oracle_artifact_id,run.parameters
                FROM {roi_repository.schema}.classification_evidence evidence
                JOIN {roi_repository.schema}.classification_inference_runs run
                  ON run.id=evidence.inference_run_id AND run.project_id=evidence.project_id
                WHERE evidence.project_id=%s AND evidence.versioned_observation_id=%s""",
            (project_a, external_a_id),
        )
        [external_evidence] = cursor.fetchall()
        assert external_evidence["oracle_artifact_id"] == "external-model-artifact"
        assert external_evidence["parameters"]["parameter-sentinel"] == "external-parameters"
        assert external_evidence["evidence_packet"]["packet-sentinel"] == "external-evidence-packet"
        assert external_evidence["embedding_sha256"] == _sha256(
            external["evidence_payloads"]["embedding"]
        )
        cursor.execute(
            f"""SELECT payload_sha256 FROM {roi_repository.schema}.roi_interchange_payloads
                WHERE import_id=%s AND project_id=%s""", (import_a, project_a),
        )
        retained_source_hashes = {row["payload_sha256"] for row in cursor.fetchall()}
        assert {
            *(_sha256(payload) for payload in external["image_payloads"].values()),
            *(_sha256(payload) for payload in external["evidence_payloads"].values()),
        } <= retained_source_hashes

    selection_a = _freeze(
        roi_repository, project_id=project_a,
        observation_ids=[native_id, external_a_id],
    )
    archive_a = tmp_path / "archive-a.sqlite"
    export_a = _export_operation(
        roi_repository, project_id=project_a, selection_id=str(selection_a["id"]),
    )
    export_training_dataset(
        roi_repository, archive_a, project_id=project_a, export_id=export_a,
        selection_id=str(selection_a["id"]), task="classification", name="archive-a",
    )

    project_b = str(roi_repository.create_project(
        f"roi-acceptance-b-{uuid.uuid4().hex}"
    )["id"])
    import_b = _operation(roi_repository, project_b, archive_a)
    report_b = import_roi_dataset(
        roi_repository, archive_a, project_id=project_b, import_id=import_b,
        collection_name="Roundtrip acceptance", actor_user_id=None,
        actor_username="importer:b", duplicate_policy="reject", mask_policy="preserve",
        mask_preset_revision_id=None,
        expected_source_sha256=_sha256(archive_a.read_bytes()),
    )
    assert report_b["imported_count"] == 2

    with roi_repository.connect() as connection, connection.cursor() as cursor:
        cursor.execute(
            f"""SELECT item.source_observation_id,item.observation_id,
                       item.source_candidate_mask_asset_id,
                       observation.project_id,observation.asset_id,observation.frame_id,
                           observation.acquisition_run_id,observation.roi_payload_ref,
                           observation.roi_encoding,observation.roi_format,
                           observation.roi_dtype,observation.roi_shape,
                           observation.mask_payload_ref,
                           observation.mask_encoding,observation.mask_format,
                           observation.mask_dtype,observation.mask_shape
                FROM {roi_repository.schema}.roi_interchange_items item
                JOIN {roi_repository.schema}.versioned_refined_rois observation
                  ON observation.id=item.observation_id AND observation.project_id=item.project_id
                WHERE item.import_id=%s AND item.project_id=%s""", (import_b, project_b),
        )
        restored = {str(row["source_observation_id"]): row for row in cursor.fetchall()}
        assert set(restored) == {native_id, external_a_id}
        assert all(str(row["project_id"]) == project_b for row in restored.values())
        assert {str(row["observation_id"]) for row in restored.values()}.isdisjoint(
            {native_id, external_a_id}
        )
        assert all(
            row["asset_id"] is row["frame_id"] is row["acquisition_run_id"] is None
            for row in restored.values()
        )
        assert restored[external_a_id]["mask_payload_ref"] is None
        native_roi_ref = restored[native_id]["roi_payload_ref"]
        assert native_roi_ref is not None
        from Pelagia.processing.frame_codec import decode_array_payload
        restored_roi = decode_array_payload(
            bytes(roi_repository.hot_store.get_store(native_roi_ref)),
            {
                "kvstore_encoding": restored[native_id]["roi_encoding"],
                "kvstore_format": restored[native_id]["roi_format"],
                "dtype": restored[native_id]["roi_dtype"],
                "shape": restored[native_id]["roi_shape"],
            },
        )
        np.testing.assert_array_equal(restored_roi, [[3, 5], [7, 9]])
        native_mask_ref = restored[native_id]["mask_payload_ref"]
        assert native_mask_ref is not None
        restored_mask = decode_array_payload(
            bytes(roi_repository.hot_store.get_store(native_mask_ref)),
            {
                "kvstore_encoding": restored[native_id]["mask_encoding"],
                "kvstore_format": restored[native_id]["mask_format"],
                "dtype": restored[native_id]["mask_dtype"],
                "shape": restored[native_id]["mask_shape"],
            },
        )
        np.testing.assert_array_equal(restored_mask, np.full((2, 2), 255, dtype=np.uint8))
        candidate_source_id = restored[native_id]["source_candidate_mask_asset_id"]
        assert candidate_source_id is not None
        cursor.execute(
            f"""SELECT payload_ref,payload_sha256
                FROM {roi_repository.schema}.roi_interchange_payloads
                WHERE import_id=%s AND project_id=%s AND source_asset_id=%s""",
            (import_b, project_b, candidate_source_id),
        )
        retained_candidate = cursor.fetchone()
        assert retained_candidate is not None
        assert retained_candidate["payload_sha256"] == _sha256(native_candidate_mask)
        assert _sha256(bytes(roi_repository.hot_store.get_store(
            retained_candidate["payload_ref"]
        ))) == _sha256(native_candidate_mask)

        native_b_id = str(restored[native_id]["observation_id"])
        cursor.execute(
            f"""SELECT id,parent_annotation_id,is_current,notes
                FROM {roi_repository.schema}.roi_label_annotations
                WHERE project_id=%s AND versioned_observation_id=%s
                ORDER BY created_at,id""", (project_b, native_b_id),
        )
        annotations_b = cursor.fetchall()
        assert len(annotations_b) == 2
        assert annotations_b[0]["is_current"] is False
        assert annotations_b[1]["is_current"] is True
        assert annotations_b[1]["parent_annotation_id"] == annotations_b[0]["id"]
        assert [row["notes"] for row in annotations_b] == [
            "native first annotation", "native current annotation",
        ]
        cursor.execute(
            f"""SELECT child.stable_concept_id,
                       parent.stable_concept_id AS parent_stable_concept_id
                FROM {roi_repository.schema}.roi_label_annotations annotation
                JOIN {roi_repository.schema}.classification_labels child
                  ON child.id=annotation.label_id AND child.project_id=annotation.project_id
                LEFT JOIN {roi_repository.schema}.classification_labels parent
                  ON parent.id=child.parent_label_id AND parent.project_id=child.project_id
                WHERE annotation.project_id=%s
                  AND annotation.versioned_observation_id=%s AND annotation.is_current""",
            (project_b, native_b_id),
        )
        restored_label = cursor.fetchone()
        assert restored_label == {
            "stable_concept_id": "native:child",
            "parent_stable_concept_id": "native:parent",
        }

        cursor.execute(
            f"""SELECT id,parent_review_id,is_current,status
                FROM {roi_repository.schema}.observation_review_assertions
                WHERE project_id=%s AND versioned_observation_id=%s
                ORDER BY created_at,id""", (project_b, native_b_id),
        )
        reviews_b = cursor.fetchall()
        assert len(reviews_b) == 2
        assert reviews_b[1]["parent_review_id"] == reviews_b[0]["id"]
        assert [row["status"] for row in reviews_b] == ["needs_review", "verified"]

        cursor.execute(
            f"""SELECT child.stable_concept_id,
                       parent.stable_concept_id AS parent_stable_concept_id,
                       assertion.is_current
                FROM {roi_repository.schema}.observation_tag_assertions assertion
                JOIN {roi_repository.schema}.vocabulary_concepts child
                  ON child.id=assertion.concept_id AND child.project_id=assertion.project_id
                LEFT JOIN {roi_repository.schema}.vocabulary_concepts parent
                  ON parent.id=child.parent_concept_id AND parent.project_id=child.project_id
                WHERE assertion.project_id=%s
                  AND assertion.versioned_observation_id=%s""",
            (project_b, native_b_id),
        )
        assert cursor.fetchall() == [{
            "stable_concept_id": "native:tag-child",
            "parent_stable_concept_id": "native:tag-parent",
            "is_current": True,
        }]

        cursor.execute(
            f"""SELECT collection.name
                FROM {roi_repository.schema}.review_collection_members member
                JOIN {roi_repository.schema}.review_collections collection
                  ON collection.id=member.collection_id AND collection.project_id=member.project_id
                WHERE member.project_id=%s AND member.versioned_observation_id=%s
                ORDER BY collection.name""", (project_b, native_b_id),
        )
        assert [row["name"] for row in cursor.fetchall()] == [
            "Native acceptance collection", "Roundtrip acceptance",
        ]

        cursor.execute(
            f"""SELECT evidence.*,run.oracle_artifact_id,run.parameters
                FROM {roi_repository.schema}.classification_evidence evidence
                JOIN {roi_repository.schema}.classification_inference_runs run
                  ON run.id=evidence.inference_run_id AND run.project_id=evidence.project_id
                WHERE evidence.project_id=%s AND evidence.versioned_observation_id=%s""",
            (project_b, native_b_id),
        )
        [evidence_b] = cursor.fetchall()
        assert evidence_b["oracle_artifact_id"] == "native-model-artifact"
        assert evidence_b["parameters"]["run-sentinel"] == "native-inference-run"
        assert evidence_b["evidence_packet"]["evidence-sentinel"] == "native-evidence-packet"
        assert evidence_b["embedding_sha256"] == _sha256(native_graph["embedding"])
        assert _sha256(bytes(roi_repository.hot_store.get_store(
            evidence_b["embedding_payload_ref"]
        ))) == evidence_b["embedding_sha256"]

    selection_b = _freeze(
        roi_repository, project_id=project_b,
        observation_ids=[str(row["observation_id"]) for row in restored.values()],
    )
    archive_b = tmp_path / "archive-b.sqlite"
    export_b = _export_operation(
        roi_repository, project_id=project_b, selection_id=str(selection_b["id"]),
    )
    export_training_dataset(
        roi_repository, archive_b, project_id=project_b, export_id=export_b,
        selection_id=str(selection_b["id"]), task="classification", name="archive-b",
    )

    semantic_text = _sqlite_semantic_text(archive_b)
    # Source identities and complete histories remain inspectable after UUID remap.
    for sentinel in [
        project_a, native_id, external_a_id,
        *native_graph["annotation_ids"], *native_graph["review_ids"],
        native_graph["evidence_id"],
        *external["annotation_ids"], external["parent_label_id"],
        external["child_label_id"], "external-annotation-review",
        "external-inference-run", "external-model-artifact",
        "external-model-evidence", "unknown-column-sentinel",
        "unknown-table-sentinel", "native:tag-parent", "native:tag-child",
    ]:
        assert str(sentinel) in semantic_text

    expected_payload_hashes = {
        _sha256(native_candidate_mask),
        _sha256(native_graph["embedding"]),
        _sha256(external["unknown_blob_payload"]),
        *(_sha256(payload) for payload in external["image_payloads"].values()),
        *(_sha256(payload) for payload in external["evidence_payloads"].values()),
    }
    assert expected_payload_hashes <= _sqlite_blob_hashes(archive_b)


def test_partial_import_selection_excludes_unselected_item_payloads_and_metadata(
    roi_repository, tmp_path: Path,
) -> None:
    source = tmp_path / "partial-cohort.sqlite"
    external = _oracle_classification_source(source, item_count=2)
    # The intentionally unknown table is unscoped by definition and correctly
    # requires a whole-cohort export.  This case instead exercises known rows
    # whose item ownership and payload dependencies are exact.
    with sqlite3.connect(source) as connection:
        connection.execute("DROP TABLE future_oracle_json")
        connection.commit()

    project = str(roi_repository.create_project(
        f"roi-partial-cohort-{uuid.uuid4().hex}"
    )["id"])
    import_id = _operation(roi_repository, project, source)
    import_roi_dataset(
        roi_repository, source, project_id=project, import_id=import_id,
        collection_name="Partial cohort", actor_user_id=None,
        actor_username="importer", duplicate_policy="reject", mask_policy="preserve",
        mask_preset_revision_id=None,
        expected_source_sha256=_sha256(source.read_bytes()),
    )
    selected_source_id = external["item_ids"][1]
    unselected_source_id = external["item_ids"][0]
    with roi_repository.connect() as connection, connection.cursor() as cursor:
        cursor.execute(
            f"""SELECT source_item_id,observation_id
                FROM {roi_repository.schema}.roi_interchange_items
                WHERE import_id=%s AND project_id=%s""", (import_id, project),
        )
        observations = {
            str(row["source_item_id"]): str(row["observation_id"])
            for row in cursor.fetchall()
        }

    selection = _freeze(
        roi_repository, project_id=project,
        observation_ids=[observations[str(selected_source_id)]],
    )
    archive = tmp_path / "partial-cohort-export.sqlite"
    export_id = _export_operation(
        roi_repository, project_id=project, selection_id=str(selection["id"]),
    )
    export_training_dataset(
        roi_repository, archive, project_id=project, export_id=export_id,
        selection_id=str(selection["id"]), task="classification",
        name="partial-cohort",
    )

    blob_hashes = _sqlite_blob_hashes(archive)
    assert _sha256(external["image_payloads"][str(selected_source_id)]) in blob_hashes
    assert _sha256(external["image_payloads"][str(unselected_source_id)]) not in blob_hashes
    assert not {
        _sha256(payload) for payload in external["evidence_payloads"].values()
    } & blob_hashes
    semantic_text = _sqlite_semantic_text(archive)
    assert "external-item-1" in semantic_text
    assert "external-item-0" not in semantic_text
    assert "external-model-evidence" not in semantic_text


def test_cancel_before_final_publication_is_invisible_and_retry_is_exactly_once(
    roi_repository, tmp_path: Path,
) -> None:
    source = tmp_path / "cancel-retry.sqlite"
    _oracle_classification_source(source, item_count=2, include_whole_graph=False)
    project = str(roi_repository.create_project(
        f"roi-cancel-retry-{uuid.uuid4().hex}"
    )["id"])
    import_id = _operation(roi_repository, project, source)
    calls = 0

    def cancel_at_publication() -> None:
        nonlocal calls
        calls += 1
        if calls != 3:  # two item checkpoints, then the final publication fence
            return
        with roi_repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"""UPDATE {roi_repository.schema}.roi_interchange_imports
                    SET status='cancelled' WHERE id=%s AND project_id=%s""",
                (import_id, project),
            )
            connection.commit()

    with pytest.raises(RoiInterchangeError, match="lost ownership|cancel"):
        import_roi_dataset(
            roi_repository, source, project_id=project, import_id=import_id,
            collection_name="Cancelled import", actor_user_id=None,
            actor_username="importer", duplicate_policy="reject", mask_policy="preserve",
            mask_preset_revision_id=None,
            expected_source_sha256=_sha256(source.read_bytes()),
            checkpoint=cancel_at_publication,
        )

    with roi_repository.connect() as connection, connection.cursor() as cursor:
        cursor.execute(
            f"SELECT status FROM {roi_repository.schema}.roi_interchange_imports WHERE id=%s",
            (import_id,),
        )
        assert cursor.fetchone()["status"] == "cancelled"
        cursor.execute(
            f"""SELECT generation.completed_at,
                       (SELECT count(*) FROM {roi_repository.schema}.roi_interchange_items
                         WHERE import_id=%s) AS staged_items,
                       (SELECT count(*) FROM {roi_repository.schema}.review_collection_members member
                         JOIN {roi_repository.schema}.review_collections collection
                           ON collection.id=member.collection_id
                        WHERE collection.project_id=%s AND collection.name='Cancelled import') AS published_members
                FROM {roi_repository.schema}.roi_interchange_generations generation
                WHERE generation.import_id=%s AND generation.project_id=%s""",
            (import_id, project, import_id, project),
        )
        staged = cursor.fetchone()
        assert staged["completed_at"] is None
        assert staged["staged_items"] == 2
        assert staged["published_members"] == 0
        # Simulate the durable scheduler explicitly authorizing a retry.
        cursor.execute(
            f"""UPDATE {roi_repository.schema}.roi_interchange_imports
                SET status='queued' WHERE id=%s AND project_id=%s""", (import_id, project),
        )
        connection.commit()

    report = import_roi_dataset(
        roi_repository, source, project_id=project, import_id=import_id,
        collection_name="Cancelled import", actor_user_id=None,
        actor_username="importer", duplicate_policy="reject", mask_policy="preserve",
        mask_preset_revision_id=None,
        expected_source_sha256=_sha256(source.read_bytes()), checkpoint=lambda: None,
    )
    assert report["imported_count"] == 2
    with roi_repository.connect() as connection, connection.cursor() as cursor:
        cursor.execute(
            f"""SELECT count(DISTINCT item.source_item_id) AS items,
                       count(DISTINCT item.observation_id) AS observations,
                       count(DISTINCT generation.id) AS generations,
                       bool_and(generation.completed_at IS NOT NULL) AS published
                FROM {roi_repository.schema}.roi_interchange_items item
                JOIN {roi_repository.schema}.roi_interchange_generations generation
                  ON generation.import_id=item.import_id AND generation.project_id=item.project_id
                WHERE item.import_id=%s AND item.project_id=%s""", (import_id, project),
        )
        resumed = cursor.fetchone()
        assert resumed == {
            "items": 2, "observations": 2, "generations": 1, "published": True,
        }
