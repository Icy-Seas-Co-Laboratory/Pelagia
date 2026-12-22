"""Exercise the registry's preservation boundary with a real Pelagia archive."""

import hashlib
import json
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path
from uuid import uuid4

import pytest
from test_roi_interchange_acceptance import (
    _curate_native_graph,
    _export_operation,
    _freeze,
    _oracle_classification_source,
    _publish_native_observation,
)
from test_roi_interchange_postgres import _operation, roi_repository

from Pelagia.services.roi_interchange import export_training_dataset, import_roi_dataset

_SERVICE = (
    Path(__file__).resolve().parents[1]
    / "apps/pelagic-registry/service/pelagic_registry_service.py"
)


def _registry(*messages):
    process = subprocess.run(
        [sys.executable, str(_SERVICE)],
        input="".join(json.dumps(message) + "\n" for message in messages),
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
    )
    return list(map(json.loads, process.stdout.splitlines()))


def _import_copy(repository, copy):
    project = str(repository.create_project(f"registry-roundtrip-{uuid4().hex}")["id"])
    import_id = _operation(repository, project, copy)
    result = import_roi_dataset(
        repository,
        copy,
        project_id=project,
        import_id=import_id,
        collection_name="Registry preservation copy",
        actor_user_id=None,
        actor_username="curator",
        duplicate_policy="reject",
        mask_policy="preserve",
        mask_preset_revision_id=None,
        expected_source_sha256=hashlib.sha256(copy.read_bytes()).hexdigest(),
    )
    assert result["imported_count"] == 1
    return project


def test_registry_preserves_bound_archive_and_pelagia_can_reimport(
    roi_repository, tmp_path
):
    pytest.importorskip("PIL", reason="Pelagic Registry preview dependency")
    project_id, observation_id, *_ = _publish_native_observation(roi_repository)
    _curate_native_graph(
        roi_repository, project_id=project_id, observation_id=observation_id
    )
    selection_id = str(
        _freeze(
            roi_repository, project_id=project_id, observation_ids=[observation_id]
        )["id"]
    )
    export_id = _export_operation(
        roi_repository, project_id=project_id, selection_id=selection_id
    )
    source = tmp_path / "pelagia.sqlite"
    export_training_dataset(
        roi_repository,
        source,
        project_id=project_id,
        export_id=export_id,
        selection_id=selection_id,
        task="classification",
        name="registry-preservation",
    )

    with closing(sqlite3.connect(source)) as connection:
        [(item_id, label_id)] = connection.execute(
            "SELECT item_id,label_id FROM classification_annotations WHERE is_current=1"
        ).fetchall()
        expected = list(connection.iterdump())
    original_digest = hashlib.sha256(source.read_bytes()).hexdigest()

    copy = tmp_path / "preserved.sqlite"
    inspection, detail, attempted_edit, export = _registry(
        {"method": "inspect_dataset", "params": {"path": str(source)}},
        {"method": "item_detail", "params": {"path": str(source), "item_id": item_id}},
        {
            "method": "assign_classification",
            "params": {
                "path": str(source),
                "item_ids": [item_id],
                "label_id": label_id,
                "actor": "curator",
            },
        },
        {
            "method": "export_preservation",
            "params": {"path": str(source), "destination": str(copy)},
        },
    )
    assert inspection["result"]["pelagia_preserved"] is True
    assert inspection["result"]["editable"] is False
    assert detail["result"]["preview_data_url"].startswith("data:image/png;base64,")
    assert "read-only" in attempted_edit["error"]
    assert export["result"]["pelagia_preserved"] is True
    assert hashlib.sha256(source.read_bytes()).hexdigest() == original_digest
    with closing(sqlite3.connect(copy)) as connection:
        assert list(connection.iterdump()) == expected
    _import_copy(roi_repository, copy)


@pytest.mark.parametrize("verify_edit", [False, True])
def test_registry_oracle_edit_imports_into_pelagia_with_prior_annotations_and_reviews(
    roi_repository,
    tmp_path,
    verify_edit,
):
    working = tmp_path / "working.sqlite"
    portable = tmp_path / "portable.sqlite"
    _oracle_classification_source(working)
    with closing(sqlite3.connect(working)) as connection:
        [(item_id,)] = connection.execute(
            "SELECT item_id FROM dataset_items"
        ).fetchall()
        [(label_id,)] = connection.execute(
            "SELECT label_id FROM classification_labels WHERE name='external-parent'"
        ).fetchall()
    [assignment] = _registry(
        {
            "method": "assign_classification",
            "params": {
                "path": str(working),
                "item_ids": [item_id],
                "label_id": label_id,
                "actor": "registry-curator",
            },
        }
    )
    [annotation_id] = assignment["result"]["annotation_ids"]
    [detail] = _registry(
        {"method": "item_detail", "params": {"path": str(working), "item_id": item_id}}
    )
    assert detail["result"]["label_name"] == "external-parent"
    [evidence] = detail["result"]["model_evidence"]
    assert evidence["model_artifact_id"] == "external-model-artifact"
    assert evidence["embedding_array_id"]
    target_tag, image_tag = _registry(
        {
            "method": "assign_descriptor",
            "params": {
                "path": str(working),
                "item_ids": [item_id],
                "scope": "target",
                "name": "damaged",
                "actor": "registry-curator",
            },
        },
        {
            "method": "assign_descriptor",
            "params": {
                "path": str(working),
                "item_ids": [item_id],
                "scope": "image",
                "name": "blurred",
                "actor": "registry-curator",
            },
        },
    )
    assert "result" in target_tag and "result" in image_tag
    if verify_edit:
        [review] = _registry(
            {
                "method": "review_classification",
                "params": {
                    "path": str(working),
                    "annotation_ids": [annotation_id],
                    "decision": "verified",
                    "reviewer": "registry-reviewer",
                },
            }
        )
        assert len(review["result"]["review_ids"]) == 1
    [export] = _registry(
        {
            "method": "export_preservation",
            "params": {"path": str(working), "destination": str(portable)},
        }
    )
    assert export["result"]["editable"] is True

    project = _import_copy(roi_repository, portable)
    with roi_repository.connect() as connection, connection.cursor() as cursor:
        cursor.execute(
            f"""SELECT label.name, ann.is_current, ann.actor_username
            FROM {roi_repository.schema}.roi_label_annotations ann
            JOIN {roi_repository.schema}.classification_labels label ON label.id=ann.label_id
            WHERE ann.project_id=%s""",
            (project,),
        )
        assert {
            (row["name"], row["is_current"], row["actor_username"]) for row in cursor
        } >= {
            ("external-child", False, "external:scientist"),
            ("external-parent", True, "registry-curator"),
        }
        cursor.execute(
            f"""SELECT status,actor_username,is_current
            FROM {roi_repository.schema}.observation_review_assertions WHERE project_id=%s""",
            (project,),
        )
        assert {
            (row["status"], row["actor_username"], row["is_current"]) for row in cursor
        } == (
            {
                ("verified", "external:reviewer", False),
                ("verified", "registry-reviewer", True),
            }
            if verify_edit
            else {("verified", "external:reviewer", False)}
        )
        cursor.execute(
            f"""SELECT concept.kind,concept.name,assertion.actor_username
            FROM {roi_repository.schema}.observation_tag_assertions assertion
            JOIN {roi_repository.schema}.vocabulary_concepts concept ON concept.id=assertion.concept_id
            WHERE assertion.project_id=%s AND assertion.is_current""",
            (project,),
        )
        assert {
            (row["kind"], row["name"], row["actor_username"]) for row in cursor
        } == {
            ("target_tag", "damaged", "registry-curator"),
            ("image_tag", "blurred", "registry-curator"),
        }
