"""Project freeze requires coherent ML evidence across the Production population."""

from datetime import datetime, timedelta, timezone
from uuid import uuid4

from Pelagia.storage.project_finalization import ProjectFinalizationRepository
from test_postgres import postgres_repo  # noqa: F401
from test_project_finalization import _finalizable_client
from test_review_model_sources import _artifact, _evidence_run, _label


def _observations(repository, project, generation):
    with repository.connect() as connection:
        return connection.execute(
            f"""SELECT id FROM {repository.schema}.versioned_refined_rois
                WHERE project_id=%s AND generation_id=%s ORDER BY roi_index""",
            (project, generation["id"]),
        ).fetchall()


def test_freeze_accepts_no_evidence_or_one_common_model_across_runs(postgres_repo):
    client, project, _asset, generation, manager, _editor, _viewer = _finalizable_client(
        postgres_repo,
    )
    observations = _observations(postgres_repo, project, generation)
    none = client.get("/v2/project-finalization/preview", headers=manager)
    assert none.status_code == 200, none.text
    assert none.json()["ml_evidence_status"] == "none"
    assert none.json()["ml_evidence_ready"] is True
    assert none.json()["ml_evidence_missing_observation_count"] == 2

    artifact_a = _artifact(postgres_repo, project, "a-model")
    artifact_b = _artifact(postgres_repo, project, "b-model")
    label = _label(postgres_repo, project, "Target")
    now = datetime.now(timezone.utc)
    _evidence_run(
        postgres_repo, project=project, artifact=artifact_a,
        completed_at=now - timedelta(hours=2),
        rows=[(observations[0], label, "Target", .8)],
    )
    _evidence_run(
        postgres_repo, project=project, artifact=artifact_b,
        completed_at=now - timedelta(hours=1),
        rows=[(observations[0], label, "Target", .9)],
    )

    partial = client.get("/v2/project-finalization/preview", headers=manager).json()
    assert partial["ml_evidence_status"] == "incomplete"
    assert partial["ml_evidence_ready"] is False
    assert partial["ml_evidence_covered_observation_count"] == 1
    assert partial["ml_evidence_missing_observation_count"] == 1
    assert partial["ml_evidence_eligible_model_source_count"] == 2
    assert partial["ready_to_finalize"] is False
    blocked = client.post("/v2/project-finalizations", headers=manager, json={
        "request_id": str(uuid4()),
        "expected_lifecycle_revision": partial["lifecycle"]["revision"],
        "include_embedding_analysis": False,
    })
    assert blocked.status_code == 422, blocked.text
    assert blocked.json()["detail"] == partial["ml_evidence_reason"]

    # A second completed run of A fills its missing ROI. B remains in the audit
    # history, but A is the one common immutable source covering the population.
    _evidence_run(
        postgres_repo, project=project, artifact=artifact_a, completed_at=now,
        rows=[(observations[1], label, "Target", .95)],
    )
    complete = client.get("/v2/project-finalization/preview", headers=manager).json()
    assert complete["ml_evidence_status"] == "complete"
    assert complete["ml_evidence_ready"] is True
    assert complete["ml_evidence_model_source_id"] == str(artifact_a)
    assert complete["ml_evidence_covered_observation_count"] == 2
    assert complete["ml_evidence_missing_observation_count"] == 0
    assert complete["ready_to_finalize"] is True

    submitted = client.post("/v2/project-finalizations", headers=manager, json={
        "request_id": str(uuid4()),
        "expected_lifecycle_revision": complete["lifecycle"]["revision"],
        "include_embedding_analysis": False,
    })
    assert submitted.status_code == 202, submitted.text
    policy = submitted.json()["finalization"]["manifest"]["ml_evidence_policy"]
    assert policy["ml_evidence_status"] == "complete"
    assert policy["ml_evidence_model_source_id"] == str(artifact_a)


def test_freeze_rejects_evidence_without_completed_immutable_model(postgres_repo):
    client, project, _asset, generation, manager, _editor, _viewer = _finalizable_client(
        postgres_repo,
    )
    observations = _observations(postgres_repo, project, generation)
    observation = observations[0]
    run_id = uuid4()
    with postgres_repo.connect() as connection:
        connection.execute(
            f"""INSERT INTO {postgres_repo.schema}.classification_inference_runs
                (id,project_id,model_selector,status,evidence_kind)
                VALUES (%s,%s,'legacy-unidentified','running','classification')""",
            (run_id, project),
        )
        connection.execute(
            f"""INSERT INTO {postgres_repo.schema}.classification_evidence
                (project_id,versioned_observation_id,inference_run_id)
                VALUES (%s,%s,%s)""",
            (project, observation["id"], run_id),
        )
        connection.commit()

    # Even apparent full coverage cannot qualify when the run's Oracle
    # attestation disagrees with its linked immutable artifact fingerprint.
    drifted_artifact = _artifact(postgres_repo, project, "c-model")
    drifted_run = uuid4()
    with postgres_repo.connect() as connection:
        connection.execute(
            f"""INSERT INTO {postgres_repo.schema}.classification_inference_runs
                (id,project_id,model_artifact_id,model_selector,status,evidence_kind,
                 oracle_artifact_fingerprint_sha256,completed_at)
                VALUES (%s,%s,%s,'drifted','complete','classification',%s,NOW())""",
            (drifted_run, project, drifted_artifact, "d" * 64),
        )
        for row in observations:
            connection.execute(
                f"""INSERT INTO {postgres_repo.schema}.classification_evidence
                    (project_id,versioned_observation_id,inference_run_id)
                    VALUES (%s,%s,%s)""",
                (project, row["id"], drifted_run),
            )
        connection.commit()

    preview = ProjectFinalizationRepository(postgres_repo).preview(project_id=project)
    assert preview["evidence_count"] == 3
    assert preview["ml_evidence_status"] == "incomplete"
    assert preview["ml_evidence_eligible_model_source_count"] == 0
    assert preview["ml_evidence_covered_observation_count"] == 0
    assert preview["ml_evidence_missing_observation_count"] == 2
    assert preview["ready_to_finalize"] is False


def test_freeze_requires_each_evidence_item_to_have_succeeded(postgres_repo):
    client, project, _asset, generation, manager, _editor, _viewer = _finalizable_client(
        postgres_repo,
    )
    observations = _observations(postgres_repo, project, generation)
    artifact = _artifact(postgres_repo, project, "e-model")
    label = _label(postgres_repo, project, "Succeeded")
    run = _evidence_run(
        postgres_repo, project=project, artifact=artifact,
        completed_at=datetime.now(timezone.utc),
        rows=[
            (observations[0], label, "Succeeded", .8),
            (observations[1], label, "Succeeded", .9),
        ],
    )
    with postgres_repo.connect() as connection:
        connection.execute(
            f"""UPDATE {postgres_repo.schema}.classification_inference_batch_items
                SET status='failed'
                WHERE project_id=%s AND inference_run_id=%s
                  AND versioned_observation_id=%s""",
            (project, run, observations[1]["id"]),
        )
        connection.commit()

    preview = client.get("/v2/project-finalization/preview", headers=manager).json()
    assert preview["evidence_count"] == 2
    assert preview["ml_evidence_status"] == "incomplete"
    assert preview["ml_evidence_covered_observation_count"] == 1
    assert preview["ml_evidence_missing_observation_count"] == 1
    assert preview["ready_to_finalize"] is False


def test_freeze_rejects_total_evidence_loss_from_a_completed_run(postgres_repo):
    client, project, _asset, generation, manager, _editor, _viewer = _finalizable_client(
        postgres_repo,
    )
    observations = _observations(postgres_repo, project, generation)
    artifact = _artifact(postgres_repo, project, "lost-evidence-model")
    label = _label(postgres_repo, project, "Lost")
    run = _evidence_run(
        postgres_repo, project=project, artifact=artifact,
        completed_at=datetime.now(timezone.utc),
        rows=[
            (observations[0], label, "Lost", .8),
            (observations[1], label, "Lost", .9),
        ],
    )
    with postgres_repo.connect() as connection:
        connection.execute(
            f"""DELETE FROM {postgres_repo.schema}.classification_evidence
                WHERE project_id=%s AND inference_run_id=%s""",
            (project, run),
        )
        connection.commit()

    preview = client.get("/v2/project-finalization/preview", headers=manager).json()
    assert preview["evidence_count"] == 0
    assert preview["ml_evidence_status"] == "incomplete"
    assert preview["ml_evidence_ready"] is False
    assert preview["ml_evidence_covered_observation_count"] == 0
    assert preview["ml_evidence_missing_observation_count"] == 2
    assert preview["ready_to_finalize"] is False

    blocked = client.post("/v2/project-finalizations", headers=manager, json={
        "request_id": str(uuid4()),
        "expected_lifecycle_revision": preview["lifecycle"]["revision"],
        "include_embedding_analysis": False,
    })
    assert blocked.status_code == 422, blocked.text
    assert blocked.json()["detail"] == preview["ml_evidence_reason"]
