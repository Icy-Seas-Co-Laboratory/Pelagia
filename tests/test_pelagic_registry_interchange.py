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


def _call(method, **params):
    [response] = _registry({"method": method, "params": params})
    assert "result" in response, response
    return response["result"]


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
    inspection, detail, export = _registry(
        {"method": "inspect_dataset", "params": {"path": str(source)}},
        {"method": "item_detail", "params": {"path": str(source), "item_id": item_id}},
        {
            "method": "export_preservation",
            "params": {"path": str(source), "destination": str(copy)},
        },
    )
    assert inspection["result"]["pelagia_preserved"] is True
    assert inspection["result"]["editable"] is True
    assert detail["result"]["preview_data_url"].startswith("data:image/png;base64,")
    assert export["result"]["pelagia_preserved"] is True
    assert hashlib.sha256(source.read_bytes()).hexdigest() == original_digest
    with closing(sqlite3.connect(copy)) as connection:
        assert list(connection.iterdump()) == expected
    _import_copy(roi_repository, copy)

    # An external bound edit must fail before Registry can append any semantics.
    stale = tmp_path / "stale.sqlite"
    _call("export_preservation", path=str(source), destination=str(stale))
    with closing(sqlite3.connect(stale)) as connection, connection:
        connection.execute(
            "UPDATE classification_annotations SET notes='external edit' WHERE item_id=?",
            (item_id,),
        )
    stale_bytes = stale.read_bytes()
    [failed] = _registry(
        {
            "method": "assign_classification",
            "params": {
                "path": str(stale),
                "label_id": label_id,
                "item_ids": [item_id],
                "actor": "registry-curator",
            },
        }
    )
    assert "error" in failed
    assert stale.read_bytes() == stale_bytes

    interrupted = tmp_path / "interrupted.sqlite"
    _call("export_preservation", path=str(source), destination=str(interrupted))
    with closing(sqlite3.connect(interrupted)) as connection, connection:
        connection.execute("""CREATE TRIGGER stop_registry_write BEFORE INSERT ON dataset_events
            WHEN new.event_type='pelagic_registry.classification_assigned'
            BEGIN SELECT raise(ABORT,'interrupted curation'); END""")
    before_interruption = interrupted.read_bytes()
    [canceled] = _registry(
        {
            "method": "assign_classification",
            "params": {
                "path": str(interrupted),
                "label_id": label_id,
                "item_ids": [item_id],
                "actor": "registry-curator",
            },
        }
    )
    assert "interrupted curation" in canceled["error"]
    assert interrupted.read_bytes() == before_interruption

    work = str(copy)
    initial = _call("inspect_dataset", path=work)["edit_fingerprint"]
    new_label = _call(
        "create_label", path=work, name="registry-corrected", actor="registry-curator"
    )
    assignment = _call(
        "assign_classification",
        path=work,
        item_ids=[item_id],
        label_id=new_label["label"]["label_id"],
        actor="registry-curator",
    )
    [current_id] = assignment["annotation_ids"]
    [stale_review] = _registry(
        {
            "method": "review_classification",
            "params": {
                "path": work,
                "annotation_ids": [current_id],
                "decision": "verified",
                "reviewer": "registry-reviewer",
                "expected_fingerprint": initial,
            },
        }
    )
    assert "refresh" in stale_review["error"].lower()
    _call(
        "review_classification",
        path=work,
        annotation_ids=[current_id],
        decision="verified",
        reviewer="registry-reviewer",
    )
    _call(
        "assign_descriptor",
        path=work,
        item_ids=[item_id],
        scope="image",
        name="registry-blur",
        actor="registry-curator",
    )
    _call(
        "assign_descriptor",
        path=work,
        item_ids=[item_id],
        scope="target",
        name="registry-adult",
        actor="registry-curator",
    )
    _call(
        "set_roi_flag",
        path=work,
        item_ids=[item_id],
        flagged=True,
        actor="registry-curator",
    )
    assert _call("item_detail", path=work, item_id=item_id)["flagged"] is True
    portable = tmp_path / "edited.sqlite"
    _call("export_preservation", path=work, destination=str(portable))
    training = _call(
        "create_training_release",
        path=work,
        destination=str(tmp_path / "training.sqlite"),
        actor="registry-curator",
    )
    assert training["lifecycle"] == "frozen" and training["training_readiness"]["ready"]
    fork = _call(
        "fork_working_copy",
        path=training["path"],
        destination=str(tmp_path / "fork.sqlite"),
        actor="registry-curator",
    )
    assert fork["editable"] and fork["parent_revision_id"] == training["revision_id"]
    imported_project = _import_copy(roi_repository, portable)
    with roi_repository.connect() as connection, connection.cursor() as cursor:
        cursor.execute(
            f"SELECT observation_id FROM {roi_repository.schema}.roi_interchange_items WHERE project_id=%s",
            (imported_project,),
        )
        [imported] = cursor.fetchall()
        cursor.execute(
            f"""SELECT label.name,ann.is_current FROM {roi_repository.schema}.roi_label_annotations ann
            JOIN {roi_repository.schema}.classification_labels label ON label.id=ann.label_id
            WHERE ann.project_id=%s""",
            (imported_project,),
        )
        assert {(row["name"], row["is_current"]) for row in cursor} >= {
            ("native-parent", False),
            ("native-child", False),
            ("registry-corrected", True),
        }
    selection = _freeze(
        roi_repository,
        project_id=imported_project,
        observation_ids=[str(imported["observation_id"])],
    )
    export_id = _export_operation(
        roi_repository, project_id=imported_project, selection_id=str(selection["id"])
    )
    reexported = tmp_path / "reexported.sqlite"
    export_training_dataset(
        roi_repository,
        reexported,
        project_id=imported_project,
        export_id=export_id,
        selection_id=str(selection["id"]),
        task="classification",
        name="registry-tested",
    )
    with closing(sqlite3.connect(reexported)) as connection:
        [(reexport_item, label)] = (
            connection.execute("""SELECT a.item_id,l.name FROM classification_annotations a
            JOIN classification_labels l ON l.label_id=a.label_id WHERE a.is_current=1""").fetchall()
        )
        assert label == "registry-corrected"
        [record] = connection.execute(
            "SELECT record_json FROM pelagia_extension_records WHERE record_type='observation'"
        ).fetchone()
        observation = json.loads(record)
        assert observation["frozen_review"]["actor_username"] == "registry-reviewer"
        assert observation["evidence_history"]
        assert {tag["concept"]["name"] for tag in observation["frozen_tags"]} >= {
            "registry-blur",
            "registry-adult",
        }
    assert (
        _call("item_detail", path=str(reexported), item_id=reexport_item)["flagged"]
        is True
    )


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
    collection = _call(
        "create_collection",
        path=str(working),
        name="Registry accession",
        metadata={"license": "CC BY"},
    )
    _call(
        "add_collection_members",
        path=str(working),
        collection_id=collection["collection_id"],
        item_ids=[item_id],
    )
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
            f"SELECT name FROM {roi_repository.schema}.review_collections WHERE project_id=%s",
            (project,),
        )
        assert "Registry accession" in {row["name"] for row in cursor}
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


def test_registry_truth_mask_release_imports_into_pelagia(roi_repository, tmp_path):
    import base64
    import io

    from oracle_data_contracts.datasets.repository import SQLiteDatasetRepository
    from oracle_data_contracts.datasets.schema import initialize_database
    from PIL import Image

    working = tmp_path / "mask-working.sqlite"
    released = tmp_path / "mask-release.sqlite"
    image = bytes([20, 90, 180, 30, 100, 200])
    candidate = bytes([0, 0, 1, 0, 1, 1])
    truth = bytes([0, 255, 255, 0, 0, 255])
    with closing(sqlite3.connect(working)) as connection, connection:
        initialize_database(connection, "mask_refinement", name="mask-round-trip")
        repo = SQLiteDatasetRepository(connection)
        raster = repo.add_asset(image, encoding="raw", shape=[2, 3], dtype="uint8")
        initial = repo.add_asset(candidate, encoding="raw", shape=[2, 3], dtype="uint8")
        item = repo.add_item(source_key="roi-01", image_shape=[2, 3])
        repo.add_mask_item(
            item_id=item,
            image_asset_id=raster.asset_id,
            candidate_mask_asset_id=initial.asset_id,
        )

    state = _call("mask_workspace", path=str(working), item_id=item)
    output = io.BytesIO()
    Image.frombytes("L", (3, 2), truth).save(output, format="PNG")
    revision = _call(
        "save_truth_mask",
        path=str(working),
        item_id=item,
        actor="mask curator",
        coordinate_grid="image_pixels",
        expected_fingerprint=state["edit_fingerprint"],
        truth_png_base64=base64.b64encode(output.getvalue()).decode(),
    )
    state = _call("inspect_dataset", path=str(working))
    release = _call(
        "create_training_release",
        path=str(working),
        destination=str(released),
        expected_fingerprint=state["edit_fingerprint"],
    )
    assert release["lifecycle"] == "frozen"
    project = _import_copy(roi_repository, released)
    with roi_repository.connect() as connection, connection.cursor() as cursor:
        cursor.execute(
            f"""SELECT source_mask_asset_id,source_candidate_mask_asset_id
            FROM {roi_repository.schema}.roi_interchange_items WHERE project_id=%s""",
            (project,),
        )
        [imported] = cursor.fetchall()
        assert imported["source_mask_asset_id"] == revision["asset_id"]
        assert imported["source_candidate_mask_asset_id"] == initial.asset_id

    with closing(sqlite3.connect(released)) as connection:
        payload = connection.execute(
            "SELECT payload FROM assets WHERE asset_id=?", (revision["asset_id"],)
        ).fetchone()[0]
        with Image.open(io.BytesIO(payload)) as mask:
            assert mask.tobytes() == truth
