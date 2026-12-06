"""Controlled Review vocabulary and frozen-selection operation coverage."""

from dataclasses import replace
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from Pelagia.api.routes.v2 import router
from Pelagia.domain import PipelineStage
from Pelagia.services.context import AppContext
from Pelagia.services.refinement_runs import RefinementRunService
from Pelagia.services.selection_operations import execute_selection_operation
from Pelagia.storage.observation_annotations import ObservationAnnotationRepository
from Pelagia.storage.observation_reviews import ObservationReviewRepository
from Pelagia.storage.review_vocabularies import (
    ReviewVocabularyRepository,
    VocabularyConflict,
)
from Pelagia.storage.scientific_selections import ScientificSelectionRepository
from Pelagia.storage.selection_operations import SelectionOperationRepository
from Pelagia.storage.refinement_generations import RefinementGenerationRepository
from test_refinement_generations import _candidate, _worker
from test_postgres import postgres_repo  # noqa: F401


def _headers_for(repository, project_id, *, username: str, role: str):
    user = repository.create_user(username, password="test-password")
    repository.add_project_member(str(user["id"]), str(project_id), role=role)
    session = repository.create_session(str(user["id"]), str(project_id))
    return user, {"Authorization": f"Bearer {session['token']}"}


def _selection(repository):
    project, asset, _, record = _candidate(repository)
    repository.replace_detections(
        record.run_id, asset, [record, replace(record, roi_index=1)]
    )
    run = RefinementRunService(repository).submit(
        project_id=project, request_id=uuid4(), asset_ids=[asset]
    )
    assert (
        _worker(repository).run_once(stages=[PipelineStage.VERSIONED_ROI_REFINEMENT])
        == 1
    )
    [generation] = RefinementGenerationRepository(repository).list_for_run(
        run, project_id=project
    )
    frozen = ScientificSelectionRepository(repository).freeze_observations(
        project_id=project,
        owner_user_id=None,
        request_id=uuid4(),
        scope={"generation_id": str(generation["id"]), "population": "retained"},
    )
    return str(project), frozen


def _selection_observations(repository):
    project, selection = _selection(repository)
    members = ScientificSelectionRepository(repository).list_items(
        selection["id"], project_id=project, owner_user_id=None,
        after_position=None, limit=10,
    )
    return project, [str(member["observation_id"]) for member in members]


def test_project_local_descriptors_are_normalized_idempotent_and_hidden_from_revisions(postgres_repo):
    project, observations = _selection_observations(postgres_repo)
    vocabularies = ReviewVocabularyRepository(postgres_repo)

    created = vocabularies.add_descriptors(
        project_id=project,
        observation_id=observations[0],
        kind="target_tag",
        names=["Café", "  cafe  "],
        actor_user_id=None,
        actor_username="editor",
        expected_current_ids=[],
    )
    assert len(created["concepts"]) == 1
    [concept] = created["concepts"]
    assert concept["name"] == "Café"
    assert concept["source"] == "local"
    assert len(created["tags"]) == 1
    assert created["tags"][0]["concept_id"] == concept["id"]
    assert vocabularies.list_revisions(project_id=project) == []

    retried = vocabularies.add_descriptors(
        project_id=project,
        observation_id=observations[0],
        kind="target_tag",
        names=[concept["stable_concept_id"]],
        actor_user_id=None,
        actor_username="editor",
        expected_current_ids=[str(created["tags"][0]["id"])],
    )
    assert len(retried["tags"]) == 1
    assert retried["tags"][0]["id"] == created["tags"][0]["id"]
    assert vocabularies.descriptor_choices(project_id=project) == created["concepts"]

    changed, removed = vocabularies.apply_tags(
        project_id=project,
        observation_id=observations[0],
        concept_ids=[str(concept["id"])],
        action="remove",
        actor_user_id=None,
        actor_username="editor",
        expected_current_ids=[str(created["tags"][0]["id"])],
    )
    assert (changed, removed) == (1, [str(concept["id"])])
    assert vocabularies.tags(project_id=project, observation_id=observations[0]) == []


def test_descriptor_resolution_prefers_explicit_identity_and_rejects_folded_ambiguity(postgres_repo):
    project, observations = _selection_observations(postgres_repo)
    vocabularies = ReviewVocabularyRepository(postgres_repo)
    local = vocabularies.add_descriptors(
        project_id=project,
        observation_id=observations[0],
        kind="image_tag",
        names=["Café"],
        actor_user_id=None,
        actor_username="editor",
    )["concepts"][0]
    draft = vocabularies.create_revision_with_concepts(
        project_id=project,
        name="controlled",
        source_key="test",
        manifest={},
        concepts=[{
            "stable_concept_id": "controlled-cafe",
            "kind": "image_tag",
            "name": "Cafe",
            "metadata": {"aliases": ["Coffee shop"], "mappings": {"external": "Coffeehouse"}},
        }],
        actor_user_id=None,
        actor_username="manager",
    )
    vocabularies.publish(project_id=project, vocabulary_id=str(draft["id"]))

    with __import__("pytest").raises(VocabularyConflict, match="multiple controlled terms"):
        vocabularies.add_descriptors(
            project_id=project,
            observation_id=observations[1],
            kind="image_tag",
            names=["cafe"],
            actor_user_id=None,
            actor_username="editor",
        )

    explicit_local = vocabularies.add_descriptors(
        project_id=project,
        observation_id=observations[1],
        kind="image_tag",
        names=[local["stable_concept_id"]],
        actor_user_id=None,
        actor_username="editor",
    )
    assert explicit_local["tags"][0]["concept_id"] == local["id"]
    controlled = next(
        concept for concept in explicit_local["concepts"]
        if concept["stable_concept_id"] == "controlled-cafe"
    )
    alias_result = vocabularies.add_descriptors(
        project_id=project,
        observation_id=observations[0],
        kind="image_tag",
        names=["Coffeehouse"],
        actor_user_id=None,
        actor_username="editor",
    )
    assert {tag["concept_id"] for tag in alias_result["tags"]} == {
        local["id"], controlled["id"],
    }


def test_descriptor_cas_and_project_scope_fail_before_local_term_creation(postgres_repo):
    project, observations = _selection_observations(postgres_repo)
    other_project, other_observations = _selection_observations(postgres_repo)
    vocabularies = ReviewVocabularyRepository(postgres_repo)

    with __import__("pytest").raises(VocabularyConflict, match="tags changed"):
        vocabularies.add_descriptors(
            project_id=project,
            observation_id=observations[0],
            kind="target_tag",
            names=["Must not persist"],
            actor_user_id=None,
            actor_username="editor",
            expected_current_ids=[str(uuid4())],
        )
    assert vocabularies.descriptor_choices(project_id=project) == []

    with __import__("pytest").raises(KeyError):
        vocabularies.add_descriptors(
            project_id=project,
            observation_id=other_observations[0],
            kind="target_tag",
            names=["Foreign"],
            actor_user_id=None,
            actor_username="editor",
        )
    assert vocabularies.descriptor_choices(project_id=project) == []
    assert vocabularies.descriptor_choices(project_id=other_project) == []


def test_concurrent_descriptor_creation_reuses_one_project_local_concept(postgres_repo):
    project, observations = _selection_observations(postgres_repo)
    barrier = Barrier(2)

    def add(observation_id: str, name: str):
        barrier.wait()
        return ReviewVocabularyRepository(postgres_repo).add_descriptors(
            project_id=project,
            observation_id=observation_id,
            kind="target_tag",
            names=[name],
            actor_user_id=None,
            actor_username="editor",
        )

    with ThreadPoolExecutor(max_workers=2) as executor:
        first = executor.submit(add, observations[0], "Café")
        second = executor.submit(add, observations[1], " cafe ")
        results = [first.result(timeout=10), second.result(timeout=10)]

    choices = ReviewVocabularyRepository(postgres_repo).descriptor_choices(
        project_id=project,
    )
    assert len(choices) == 1
    assert {
        result["tags"][0]["concept_id"] for result in results
    } == {choices[0]["id"]}


def test_project_vocabulary_is_draft_then_immutable_after_publish(postgres_repo):
    project, _ = _selection(postgres_repo)
    vocabularies = ReviewVocabularyRepository(postgres_repo)
    draft = vocabularies.create_revision(
        project_id=project,
        name="descriptors",
        source_key="test",
        manifest={},
        actor_user_id=None,
        actor_username="manager",
    )
    target = vocabularies.add_concept(
        project_id=project,
        vocabulary_id=str(draft["id"]),
        concept={
            "stable_concept_id": "target",
            "kind": "target_tag",
            "name": "Target",
            "selectable": True,
            "exclusive_within_parent": False,
        },
    )
    vocabularies.add_concept(
        project_id=project,
        vocabulary_id=str(draft["id"]),
        concept={
            "stable_concept_id": "image",
            "kind": "image_tag",
            "name": "Image",
            "selectable": True,
            "exclusive_within_parent": False,
        },
    )
    published = vocabularies.publish(project_id=project, vocabulary_id=str(draft["id"]))
    assert published["state"] == "published"
    with __import__("pytest").raises(VocabularyConflict):
        vocabularies.add_concept(
            project_id=project,
            vocabulary_id=str(draft["id"]),
            concept={
                "stable_concept_id": "later",
                "kind": "image_tag",
                "name": "Later",
            },
        )
    assert target["stable_concept_id"] == "target"


def test_vocabulary_import_is_atomic_and_publish_materializes_taxonomy(postgres_repo):
    project, selection = _selection(postgres_repo)
    vocabularies = ReviewVocabularyRepository(postgres_repo)
    with __import__("pytest").raises(ValueError):
        vocabularies.create_revision_with_concepts(
            project_id=project,
            name="broken import",
            source_key="test",
            manifest={},
            concepts=[
                {
                    "stable_concept_id": "orphan",
                    "kind": "taxonomy",
                    "name": "orphan",
                    "parent_stable_concept_id": "missing",
                }
            ],
            actor_user_id=None,
            actor_username="manager",
        )
    assert vocabularies.list_revisions(project_id=project) == []

    draft = vocabularies.create_revision_with_concepts(
        project_id=project,
        name="taxonomy",
        source_key="test",
        manifest={},
        concepts=[
            {"stable_concept_id": "root", "kind": "taxonomy", "name": "root"},
            {
                "stable_concept_id": "child",
                "kind": "taxonomy",
                "name": "child",
                "parent_stable_concept_id": "root",
            },
        ],
        actor_user_id=None,
        actor_username="manager",
    )
    vocabularies.publish(project_id=project, vocabulary_id=str(draft["id"]))
    labels = postgres_repo.list_curation_labels(project_id=project)
    by_stable_id = {label["stable_concept_id"]: label for label in labels}
    assert by_stable_id["child"]["parent_label_id"] == by_stable_id["root"]["id"]
    assert by_stable_id["child"]["metadata"]["vocabulary_revision_id"] == str(
        draft["id"]
    )
    member = ScientificSelectionRepository(postgres_repo).list_items(
        selection["id"], project_id=project, owner_user_id=None,
        after_position=None, limit=1,
    )[0]
    annotation = ObservationAnnotationRepository(postgres_repo).assign(
        project_id=project,
        observation_id=str(member["observation_id"]),
        label_id=str(by_stable_id["child"]["id"]),
        expected_current_id=None,
        actor_user_id=None,
        actor_username="editor",
    )
    assert annotation["label_snapshot"]["vocabulary_revision_id"] == str(draft["id"])
    assert annotation["label_snapshot"]["vocabulary_concept_id"] == (
        by_stable_id["child"]["metadata"]["vocabulary_concept_id"]
    )


def test_publish_adopts_deprecated_legacy_label_without_unique_name_failure(postgres_repo):
    project, _ = _selection(postgres_repo)
    legacy = postgres_repo.create_curation_label(project_id=project, name="legacy-name")
    with postgres_repo.connect() as connection:
        connection.execute(
            f"UPDATE {postgres_repo.schema}.classification_labels "
            "SET deprecated_at=NOW() WHERE id=%s",
            (legacy["id"],),
        )
        connection.commit()
    vocabulary = ReviewVocabularyRepository(postgres_repo)
    draft = vocabulary.create_revision_with_concepts(
        project_id=project,
        name="legacy adoption",
        source_key="test",
        manifest={},
        concepts=[{
            "stable_concept_id": "legacy-stable",
            "kind": "taxonomy",
            "name": "legacy-name",
        }],
        actor_user_id=None,
        actor_username="manager",
    )
    vocabulary.publish(project_id=project, vocabulary_id=str(draft["id"]))
    labels = postgres_repo.list_curation_labels(project_id=project, include_deprecated=True)
    [adopted] = [label for label in labels if label["name"] == "legacy-name"]
    assert str(adopted["id"]) == str(legacy["id"])
    assert adopted["stable_concept_id"] == "legacy-stable"
    assert adopted["deprecated_at"] is None


def test_publish_rejects_deprecated_name_owned_by_another_stable_concept(postgres_repo):
    project, _ = _selection(postgres_repo)
    legacy = postgres_repo.create_curation_label(project_id=project, name="claimed-name")
    with postgres_repo.connect() as connection:
        connection.execute(
            f"UPDATE {postgres_repo.schema}.classification_labels "
            "SET stable_concept_id='already-owned', deprecated_at=NOW() WHERE id=%s",
            (legacy["id"],),
        )
        connection.commit()
    vocabulary = ReviewVocabularyRepository(postgres_repo)
    draft = vocabulary.create_revision_with_concepts(
        project_id=project,
        name="collision",
        source_key="test",
        manifest={},
        concepts=[{
            "stable_concept_id": "different-concept",
            "kind": "taxonomy",
            "name": "claimed-name",
        }],
        actor_user_id=None,
        actor_username="manager",
    )
    with __import__("pytest").raises(VocabularyConflict):
        vocabulary.publish(project_id=project, vocabulary_id=str(draft["id"]))


def test_tag_exclusivity_requires_current_assertion_set(postgres_repo):
    project, selection = _selection(postgres_repo)
    observation = ScientificSelectionRepository(postgres_repo).list_items(
        selection["id"],
        project_id=project,
        owner_user_id=None,
        after_position=None,
        limit=1,
    )[0]["observation_id"]
    vocabularies = ReviewVocabularyRepository(postgres_repo)
    draft = vocabularies.create_revision_with_concepts(
        project_id=project,
        name="tags",
        source_key="test",
        manifest={},
        concepts=[
            {
                "stable_concept_id": "group",
                "kind": "image_tag",
                "name": "group",
                "selectable": False,
            },
            {
                "stable_concept_id": "one",
                "kind": "image_tag",
                "name": "one",
                "parent_stable_concept_id": "group",
                "exclusive_within_parent": True,
            },
            {
                "stable_concept_id": "two",
                "kind": "image_tag",
                "name": "two",
                "parent_stable_concept_id": "group",
                "exclusive_within_parent": True,
            },
        ],
        actor_user_id=None,
        actor_username="manager",
    )
    vocabularies.publish(project_id=project, vocabulary_id=str(draft["id"]))
    concepts = {
        concept["stable_concept_id"]: concept
        for concept in vocabularies.get_revision(
            project_id=project, vocabulary_id=str(draft["id"])
        )["concepts"]
    }
    vocabularies.apply_tags(
        project_id=project,
        observation_id=str(observation),
        concept_ids=[str(concepts["one"]["id"])],
        action="add",
        actor_user_id=None,
        actor_username="editor",
        expected_current_ids=[],
    )
    first = vocabularies.tags(project_id=project, observation_id=str(observation))
    with __import__("pytest").raises(VocabularyConflict):
        vocabularies.apply_tags(
            project_id=project,
            observation_id=str(observation),
            concept_ids=[str(concepts["two"]["id"])],
            action="add",
            actor_user_id=None,
            actor_username="editor",
            expected_current_ids=[],
        )
    vocabularies.apply_tags(
        project_id=project,
        observation_id=str(observation),
        concept_ids=[str(concepts["two"]["id"])],
        action="add",
        actor_user_id=None,
        actor_username="editor",
        expected_current_ids=[str(first[0]["id"])],
    )
    assert [
        tag["stable_concept_id"]
        for tag in vocabularies.tags(
            project_id=project, observation_id=str(observation)
        )
    ] == ["two"]


def test_selection_operation_uses_frozen_annotation_cas_and_tag_history(postgres_repo):
    project, selection = _selection(postgres_repo)
    members = ScientificSelectionRepository(postgres_repo).list_items(
        selection["id"],
        project_id=project,
        owner_user_id=None,
        after_position=None,
        limit=10,
    )
    first_label = postgres_repo.create_curation_label(project_id=project, name="first")
    replacement = postgres_repo.create_curation_label(
        project_id=project, name="replacement"
    )
    annotations = ObservationAnnotationRepository(postgres_repo)
    initial = annotations.assign(
        project_id=project,
        observation_id=str(members[0]["observation_id"]),
        label_id=str(first_label["id"]),
        expected_current_id=None,
        actor_user_id=None,
        actor_username="a",
    )
    # Freeze again after the initial label so CAS has a known expected revision.
    selection = ScientificSelectionRepository(postgres_repo).freeze_observations(
        project_id=project,
        owner_user_id=None,
        request_id=uuid4(),
        scope={"population": "retained"},
    )
    annotations.assign(
        project_id=project,
        observation_id=str(members[0]["observation_id"]),
        label_id=str(replacement["id"]),
        expected_current_id=str(initial["id"]),
        actor_user_id=None,
        actor_username="b",
    )
    operations = SelectionOperationRepository(postgres_repo)
    operation = operations.submit(
        project_id=project,
        selection_id=str(selection["id"]),
        request_id=str(uuid4()),
        kind="assign_label",
        request={"label_id": str(first_label["id"])},
        actor_user_id=None,
        actor_username="editor",
    )
    result = execute_selection_operation(
        postgres_repo, project_id=project, operation_id=str(operation["id"])
    )
    assert result["conflict_count"] == 1
    assert result["processed_count"] == selection["member_count"]


def test_selection_operation_undo_restores_unreviewed_and_prior_review(postgres_repo):
    project, selection = _selection(postgres_repo)
    members = ScientificSelectionRepository(postgres_repo).list_items(
        selection["id"],
        project_id=project,
        owner_user_id=None,
        after_position=None,
        limit=10,
    )
    reviews = ObservationReviewRepository(postgres_repo)
    initial = reviews.assign(
        project_id=project,
        observation_id=str(members[0]["observation_id"]),
        status="needs_review",
        expected_current_id=None,
        actor_user_id=None,
        actor_username="a",
    )
    selection = ScientificSelectionRepository(postgres_repo).freeze_observations(
        project_id=project,
        owner_user_id=None,
        request_id=uuid4(),
        scope={"population": "retained"},
    )
    operations = SelectionOperationRepository(postgres_repo)
    set_review = operations.submit(
        project_id=project,
        selection_id=str(selection["id"]),
        request_id=str(uuid4()),
        kind="set_review_status",
        request={"review_status": "verified"},
        actor_user_id=None,
        actor_username="editor",
    )
    assert (
        execute_selection_operation(
            postgres_repo, project_id=project, operation_id=str(set_review["id"])
        )["status"]
        == "completed"
    )
    undo = operations.submit(
        project_id=project,
        selection_id=str(selection["id"]),
        request_id=str(uuid4()),
        kind="undo",
        request={"source_operation_id": str(set_review["id"])},
        source_operation_id=str(set_review["id"]),
        actor_user_id=None,
        actor_username="editor",
    )
    assert (
        execute_selection_operation(
            postgres_repo, project_id=project, operation_id=str(undo["id"])
        )["status"]
        == "completed"
    )
    with postgres_repo.connect() as connection, connection.cursor() as cursor:
        cursor.execute(
            f"""SELECT status FROM {postgres_repo.schema}.observation_review_assertions
            WHERE project_id=%s AND versioned_observation_id=%s AND is_current""",
            (project, str(members[0]["observation_id"])),
        )
        assert cursor.fetchone()["status"] == "needs_review"


def test_undo_missing_source_result_records_conflict_without_mutation(postgres_repo):
    project, selection = _selection(postgres_repo)
    label = postgres_repo.create_curation_label(project_id=project, name="source-label")
    operations = SelectionOperationRepository(postgres_repo)
    source = operations.submit(
        project_id=project,
        selection_id=str(selection["id"]),
        request_id=str(uuid4()),
        kind="assign_label",
        request={"label_id": str(label["id"])},
        actor_user_id=None,
        actor_username="editor",
    )
    execute_selection_operation(
        postgres_repo, project_id=project, operation_id=str(source["id"])
    )
    with postgres_repo.connect() as connection:
        connection.execute(
            f"DELETE FROM {postgres_repo.schema}.selection_operation_results "
            "WHERE operation_id=%s AND position=0",
            (source["id"],),
        )
        connection.commit()
    undo = operations.submit(
        project_id=project,
        selection_id=str(selection["id"]),
        request_id=str(uuid4()),
        kind="undo",
        request={"source_operation_id": str(source["id"])},
        source_operation_id=str(source["id"]),
        actor_user_id=None,
        actor_username="editor",
    )
    result = execute_selection_operation(
        postgres_repo, project_id=project, operation_id=str(undo["id"])
    )
    assert result["conflict_count"] == 1
    with postgres_repo.connect() as connection:
        row = connection.execute(
            f"SELECT status, detail FROM {postgres_repo.schema}.selection_operation_results "
            "WHERE operation_id=%s AND position=0",
            (undo["id"],),
        ).fetchone()
    assert row["status"] == "conflict"
    assert row["detail"]["message"] == "The source result is missing."


def test_selection_operation_routes_hide_another_users_selection_and_require_write(
    postgres_repo,
):
    project, selection = _selection(postgres_repo)
    owner, owner_headers = _headers_for(
        postgres_repo, project, username=f"owner-{uuid4()}", role="manager"
    )
    _, viewer_headers = _headers_for(
        postgres_repo, project, username=f"viewer-{uuid4()}", role="viewer"
    )
    # The durable selection belongs to its creator.  A same-project viewer must
    # neither submit work against nor discover an owner operation by UUID.
    with postgres_repo.connect() as connection, connection.cursor() as cursor:
        cursor.execute(
            f"UPDATE {postgres_repo.schema}.scientific_selections SET owner_user_id=%s WHERE id=%s",
            (str(owner["id"]), str(selection["id"])),
        )
        connection.commit()
    label = postgres_repo.create_curation_label(
        project_id=project, name=f"route-label-{uuid4()}"
    )
    app = FastAPI()
    app.include_router(router)
    app.state.context = AppContext(
        config=postgres_repo.config, repository=postgres_repo
    )
    client = TestClient(app)
    body = {
        "request_id": str(uuid4()),
        "selection_id": str(selection["id"]),
        "kind": "assign_label",
        "label_id": str(label["id"]),
    }
    assert (
        client.post(
            "/v2/selection-operations", headers=viewer_headers, json=body
        ).status_code
        == 403
    )
    accepted = client.post("/v2/selection-operations", headers=owner_headers, json=body)
    assert accepted.status_code == 202, accepted.text
    assert (
        client.get(
            f"/v2/selection-operations/{accepted.json()['id']}", headers=viewer_headers
        ).status_code
        == 404
    )


def test_label_action_and_operation_checkpoint_rollback_together(postgres_repo):
    project, selection = _selection(postgres_repo)
    label = postgres_repo.create_curation_label(
        project_id=project,
        name=f"atomic-{uuid4()}",
    )
    operation = SelectionOperationRepository(postgres_repo).submit(
        project_id=project,
        selection_id=str(selection["id"]),
        request_id=str(uuid4()),
        kind="assign_label",
        request={"label_id": str(label["id"])},
        actor_user_id=None,
        actor_username="editor",
    )
    with __import__("pytest").raises(RuntimeError):
        execute_selection_operation(
            postgres_repo,
            project_id=project,
            operation_id=str(operation["id"]),
            after_mutation=lambda: (_ for _ in ()).throw(
                RuntimeError("simulated crash")
            ),
        )
    with postgres_repo.connect() as connection, connection.cursor() as cursor:
        cursor.execute(
            f"SELECT count(*) AS count FROM {postgres_repo.schema}.selection_operation_results WHERE operation_id=%s",
            (str(operation["id"]),),
        )
        assert cursor.fetchone()["count"] == 0
        cursor.execute(
            f"SELECT count(*) AS count FROM {postgres_repo.schema}.roi_label_annotations WHERE project_id=%s AND is_current",
            (project,),
        )
        assert cursor.fetchone()["count"] == 0
    assert (
        execute_selection_operation(
            postgres_repo,
            project_id=project,
            operation_id=str(operation["id"]),
        )["applied_count"]
        == selection["member_count"]
    )


def test_duplicate_operation_workers_preserve_one_result_per_member(postgres_repo):
    project, selection = _selection(postgres_repo)
    label = postgres_repo.create_curation_label(
        project_id=project,
        name=f"concurrent-{uuid4()}",
    )
    operation = SelectionOperationRepository(postgres_repo).submit(
        project_id=project,
        selection_id=str(selection["id"]),
        request_id=str(uuid4()),
        kind="assign_label",
        request={"label_id": str(label["id"])},
        actor_user_id=None,
        actor_username="editor",
    )
    start = Barrier(2)

    def execute_duplicate():
        waiting = True

        def checkpoint():
            nonlocal waiting
            if waiting:
                waiting = False
                start.wait(timeout=3)

        return execute_selection_operation(
            postgres_repo,
            project_id=project,
            operation_id=str(operation["id"]),
            checkpoint=checkpoint,
        )

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(lambda _index: execute_duplicate(), range(2)))
    assert {result["status"] for result in results} == {"completed"}
    with postgres_repo.connect() as connection:
        counts = connection.execute(
            f"""SELECT count(*)::bigint AS result_count,
            count(*) FILTER (WHERE status='applied')::bigint AS applied_count
            FROM {postgres_repo.schema}.selection_operation_results
            WHERE operation_id=%s""",
            (operation["id"],),
        ).fetchone()
        annotation_count = connection.execute(
            f"SELECT count(*)::bigint AS count FROM {postgres_repo.schema}.roi_label_annotations "
            "WHERE project_id=%s AND label_id=%s AND is_current",
            (project, label["id"]),
        ).fetchone()["count"]
    assert counts == {
        "result_count": selection["member_count"],
        "applied_count": selection["member_count"],
    }
    assert annotation_count == selection["member_count"]


def test_tag_apply_and_undo_checkpoint_rollback_together(postgres_repo):
    project, selection = _selection(postgres_repo)
    vocabulary = ReviewVocabularyRepository(postgres_repo)
    draft = vocabulary.create_revision_with_concepts(
        project_id=project,
        name="atomic-tags",
        source_key="test",
        manifest={},
        concepts=[{"stable_concept_id": "tag", "kind": "image_tag", "name": "tag"}],
        actor_user_id=None,
        actor_username="manager",
    )
    vocabulary.publish(project_id=project, vocabulary_id=str(draft["id"]))
    concept = vocabulary.get_revision(
        project_id=project, vocabulary_id=str(draft["id"])
    )["concepts"][0]
    operations = SelectionOperationRepository(postgres_repo)
    apply = operations.submit(
        project_id=project,
        selection_id=str(selection["id"]),
        request_id=str(uuid4()),
        kind="add_tags",
        request={"concept_ids": [str(concept["id"])]},
        actor_user_id=None,
        actor_username="editor",
    )
    with __import__("pytest").raises(RuntimeError):
        execute_selection_operation(
            postgres_repo,
            project_id=project,
            operation_id=str(apply["id"]),
            after_mutation=lambda: (_ for _ in ()).throw(
                RuntimeError("simulated crash")
            ),
        )
    with postgres_repo.connect() as connection, connection.cursor() as cursor:
        cursor.execute(
            f"SELECT count(*) AS count FROM {postgres_repo.schema}.observation_tag_assertions WHERE project_id=%s AND is_current",
            (project,),
        )
        assert cursor.fetchone()["count"] == 0
        cursor.execute(
            f"SELECT count(*) AS count FROM {postgres_repo.schema}.selection_operation_results WHERE operation_id=%s",
            (str(apply["id"]),),
        )
        assert cursor.fetchone()["count"] == 0
    execute_selection_operation(
        postgres_repo, project_id=project, operation_id=str(apply["id"])
    )
    undo = operations.submit(
        project_id=project,
        selection_id=str(selection["id"]),
        request_id=str(uuid4()),
        kind="undo",
        request={"source_operation_id": str(apply["id"])},
        source_operation_id=str(apply["id"]),
        actor_user_id=None,
        actor_username="editor",
    )
    with __import__("pytest").raises(RuntimeError):
        execute_selection_operation(
            postgres_repo,
            project_id=project,
            operation_id=str(undo["id"]),
            after_mutation=lambda: (_ for _ in ()).throw(
                RuntimeError("simulated crash")
            ),
        )
    assert (
        execute_selection_operation(
            postgres_repo, project_id=project, operation_id=str(undo["id"])
        )["applied_count"]
        == selection["member_count"]
    )


def test_concept_patch_updates_parent_and_deprecation_without_new_identity(
    postgres_repo,
):
    project, _ = _selection(postgres_repo)
    _, headers = _headers_for(
        postgres_repo, project, username=f"manager-{uuid4()}", role="manager"
    )
    vocabulary = ReviewVocabularyRepository(postgres_repo)
    draft = vocabulary.create_revision_with_concepts(
        project_id=project,
        name="patch",
        source_key="test",
        manifest={},
        concepts=[
            {"stable_concept_id": "parent", "kind": "image_tag", "name": "parent"},
            {"stable_concept_id": "child", "kind": "image_tag", "name": "child"},
        ],
        actor_user_id=None,
        actor_username="manager",
    )
    concepts = vocabulary.get_revision(
        project_id=project, vocabulary_id=str(draft["id"])
    )["concepts"]
    by_stable_id = {concept["stable_concept_id"]: concept for concept in concepts}
    parent, child = by_stable_id["parent"], by_stable_id["child"]
    app = FastAPI()
    app.include_router(router)
    app.state.context = AppContext(
        config=postgres_repo.config, repository=postgres_repo
    )
    response = TestClient(app).patch(
        f"/v2/vocabularies/{draft['id']}/concepts/{child['id']}",
        headers=headers,
        json={
            "parent_concept_id": str(parent["id"]),
            "deprecated_at": "2026-01-01T00:00:00Z",
        },
    )
    assert response.status_code == 200, response.text
    assert response.json()["id"] == str(child["id"])
    assert response.json()["stable_concept_id"] == "child"
