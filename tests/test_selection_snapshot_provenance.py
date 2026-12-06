"""Frozen Review selections retain human-assertion provenance in exports."""

import csv
import io
import json
from uuid import uuid4
from zipfile import ZipFile

from fastapi import FastAPI
from fastapi.testclient import TestClient

from Pelagia.api.routes.v2 import router
from Pelagia.services.context import AppContext
from Pelagia.storage.observation_annotations import ObservationAnnotationRepository
from Pelagia.storage.observation_reviews import ObservationReviewRepository
from Pelagia.storage.review_vocabularies import ReviewVocabularyRepository
from test_api_v2 import _authorization
from test_postgres import postgres_repo  # noqa: F401
from test_refinement_generations import _candidate
from test_selection_products import _published


def test_geometry_export_uses_frozen_annotation_review_and_tag_snapshots(postgres_repo):
    project, asset, _, _ = _candidate(postgres_repo)
    editor = _authorization(postgres_repo, project, "manager")
    app = FastAPI()
    app.include_router(router)
    app.state.context = AppContext(config=postgres_repo.config, repository=postgres_repo)
    client = TestClient(app)
    generation = _published(client, postgres_repo, editor, asset)
    observation = client.get(
        f"/v2/generations/{generation['id']}/observations", headers=editor,
    ).json()["observations"][0]

    first_label = postgres_repo.create_curation_label(project_id=str(project), name="snapshot-first")
    second_label = postgres_repo.create_curation_label(project_id=str(project), name="snapshot-second")
    annotations = ObservationAnnotationRepository(postgres_repo)
    annotation = annotations.assign(
        project_id=str(project), observation_id=observation["id"],
        label_id=str(first_label["id"]), expected_current_id=None,
        actor_user_id=None, actor_username="editor",
    )
    assert annotation["label_snapshot"]["name"] == "snapshot-first"
    reviews = ObservationReviewRepository(postgres_repo)
    review = reviews.assign(
        project_id=str(project), observation_id=observation["id"],
        status="needs_review", expected_current_id=None,
        actor_user_id=None, actor_username="editor",
    )
    vocabularies = ReviewVocabularyRepository(postgres_repo)
    vocabulary = vocabularies.create_revision_with_concepts(
        project_id=str(project), name="snapshot-tags", source_key="test", manifest={},
        concepts=[{
            "stable_concept_id": "image:blurred", "kind": "image_tag",
            "name": "Blurred", "selectable": True,
        }], actor_user_id=None, actor_username="manager",
    )
    vocabularies.publish(project_id=str(project), vocabulary_id=str(vocabulary["id"]))
    concept = vocabularies.get_revision(
        project_id=str(project), vocabulary_id=str(vocabulary["id"]),
    )["concepts"][0]
    vocabularies.apply_tags(
        project_id=str(project), observation_id=observation["id"],
        concept_ids=[str(concept["id"])], action="add",
        actor_user_id=None, actor_username="editor", expected_current_ids=[],
    )
    original_tags = vocabularies.tags(
        project_id=str(project), observation_id=observation["id"],
    )

    frozen = client.post("/v2/selections/observations", headers=editor, json={
        "request_id": str(uuid4()), "observation_ids": [observation["id"]],
    })
    assert frozen.status_code == 200, frozen.text
    item = client.get(
        f"/v2/selections/{frozen.json()['id']}/items", headers=editor,
    ).json()["items"][0]
    assert item["review_snapshot"]["id"] == str(review["id"])
    assert item["tag_assertion_snapshots"][0]["stable_concept_id"] == "image:blurred"
    assert item["annotation_snapshot"]["label_snapshot"]["name"] == "snapshot-first"

    with postgres_repo.connect() as connection:
        connection.execute(
            f"UPDATE {postgres_repo.schema}.classification_labels SET name='snapshot-renamed' "
            "WHERE id=%s",
            (first_label["id"],),
        )
        connection.commit()
    history = client.get(
        f"/v2/observations/{observation['id']}/annotations", headers=editor,
    ).json()["annotations"]
    assert history[0]["label_snapshot"]["name"] == "snapshot-first"

    annotations.assign(
        project_id=str(project), observation_id=observation["id"],
        label_id=str(second_label["id"]), expected_current_id=str(annotation["id"]),
        actor_user_id=None, actor_username="editor",
    )
    reviews.assign(
        project_id=str(project), observation_id=observation["id"], status="verified",
        expected_current_id=str(review["id"]), actor_user_id=None, actor_username="editor",
    )
    vocabularies.apply_tags(
        project_id=str(project), observation_id=observation["id"],
        concept_ids=[str(concept["id"])], action="remove",
        actor_user_id=None, actor_username="editor",
        expected_current_ids=[str(original_tags[0]["id"])],
    )

    response = client.get(
        f"/v2/selections/{frozen.json()['id']}/geometry-export", headers=editor,
    )
    with ZipFile(io.BytesIO(response.content)) as archive:
        row = next(csv.DictReader(io.StringIO(archive.read("observations.csv").decode())))
        manifest = json.loads(archive.read("manifest.json"))
    assert json.loads(row["annotation_snapshot"])["id"] == str(annotation["id"])
    assert json.loads(row["annotation_snapshot"])["label_snapshot"]["name"] == "snapshot-first"
    assert json.loads(row["review_snapshot"])["status"] == "needs_review"
    tag_snapshots = json.loads(row["tag_assertion_snapshots"])
    assert tag_snapshots[0]["id"] == str(original_tags[0]["id"])
    assert manifest["selection_provenance_snapshot"]["schema"].endswith(".v1")

    # Pre-0064 history is deliberately represented as unknown; no current label
    # name is fabricated into the immutable assertion row.
    with postgres_repo.connect() as connection:
        connection.execute(
            f"UPDATE {postgres_repo.schema}.roi_label_annotations "
            "SET label_snapshot=NULL WHERE id=%s",
            (annotation["id"],),
        )
        connection.commit()
    history = client.get(
        f"/v2/observations/{observation['id']}/annotations", headers=editor,
    ).json()["annotations"]
    original = next(row for row in history if row["id"] == str(annotation["id"]))
    assert original["label_snapshot"] is None
