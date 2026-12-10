"""Processing stage coverage is scoped, recipe-specific and Production-aware."""
from copy import deepcopy
from uuid import uuid4

from Pelagia.domain import PipelineStage
from Pelagia.services.processing_readiness import ProcessingReadinessService
from Pelagia.services.recipe_observation_projection import projected_ids
from Pelagia.storage.refinement_profile import RefinementProfileRepository
from test_postgres import postgres_repo  # noqa: F401
from test_v2_dashboard import _asset, _authorization, _client
from test_recipe_observation_projection import _completed_recipe, _complete_recipe_again


def test_processing_readiness_missing_scheduled_optional_and_project_isolation(postgres_repo):
    project = postgres_repo.create_project(f"readiness-{uuid4()}")
    other = postgres_repo.create_project(f"readiness-other-{uuid4()}")
    run_id, asset_id, _ = _asset(postgres_repo, str(project["id"]))
    _, foreign_id, _ = _asset(postgres_repo, str(other["id"]))
    headers = _authorization(postgres_repo, project["id"], "viewer")
    client = _client(postgres_repo)
    url = "/v2/dashboard/processing-status"
    missing = client.post(url, headers=headers, json={"asset_ids": [asset_id]})
    assert missing.status_code == 200, missing.text
    [item] = missing.json()["items"]
    assert item["missing_required"] == ["preprocessing", "segmentation", "roi_refinement"]
    assert "ml_evidence" not in item["missing_required"]
    assert not item["ready"]
    job = postgres_repo.create_job(PipelineStage.SEGMENT, project_id=str(project["id"]),
        run_id=run_id, asset_id=asset_id, payload={"registered_preset_recipe": {"preset": {
            "stage_fingerprints": {"roi_refinement": "target-a"},
            "settings": {"preprocessing": {}, "segmentation": {}, "roi_refinement": {}, "ml_evidence": {"enabled": False}}
        }}})
    scheduled = client.post(url, headers=headers, json={"asset_ids": [asset_id]}).json()["items"][0]
    assert scheduled["active_job_id"] == str(job["id"])
    assert [stage["state"] for stage in scheduled["stages"]] == ["queued", "queued", "queued", "not_required"]
    assert scheduled["stages"][-1]["complete"] is False
    # A newer active recipe must not hide an older still-active target recipe.
    postgres_repo.create_job(PipelineStage.SEGMENT, project_id=str(project["id"]),
        run_id=run_id, asset_id=asset_id, payload={"registered_preset_recipe": {"preset": {
            "stage_fingerprints": {"roi_refinement": "target-b"}, "settings": {}
        }}})
    from Pelagia.storage.processing_readiness import ProcessingReadinessRepository
    [target] = ProcessingReadinessRepository(postgres_repo).activity(project_id=str(project["id"]),
        requests=[{"asset_id": asset_id, "keys": {"roi_refinement": "target-a"}}])
    assert str(target["job_id"]) == str(job["id"])
    assert client.post(url, headers=headers, json={"asset_ids": [foreign_id]}).status_code == 404
    assert client.post(url, headers=headers, json={"asset_ids": [asset_id, foreign_id]}).status_code == 404
    assert client.post(url, headers=headers, json={"asset_ids": []}).status_code == 422
    assert client.post(url, headers=headers, json={"asset_ids": [asset_id] * 251}).status_code == 422


def test_processing_summary_rolls_up_bounded_readiness_chunks_by_collection(postgres_repo):
    project = postgres_repo.create_project(f"readiness-summary-{uuid4()}")
    other = postgres_repo.create_project(f"readiness-summary-other-{uuid4()}")
    headers = _authorization(postgres_repo, project["id"], "viewer")
    client = _client(postgres_repo)
    _, first, _ = _asset(postgres_repo, str(project["id"]), collection="alpha")
    _, second, _ = _asset(postgres_repo, str(project["id"]), collection="beta")
    _, archived, _ = _asset(postgres_repo, str(project["id"]), collection="hidden")
    _asset(postgres_repo, str(other["id"]), collection="foreign")
    with postgres_repo.connect() as connection:
        connection.execute(
            f"UPDATE {postgres_repo.schema}.raw_assets SET collections=%s WHERE id=%s",
            (["alpha", "shared"], first),
        )
        connection.execute(
            f"UPDATE {postgres_repo.schema}.raw_assets SET collections=%s WHERE id=%s",
            (["beta", "shared"], second),
        )
        connection.execute(
            f"UPDATE {postgres_repo.schema}.raw_assets SET metadata=metadata || "
            "'{\"asset_archive\":{}}'::jsonb WHERE id=%s",
            (archived,),
        )
        connection.commit()

    first_page = client.get("/v2/dashboard/processing-summary?limit=1", headers=headers)
    assert first_page.status_code == 200, first_page.text
    first_payload = first_page.json()
    assert first_payload["project"]["asset_count"] == 1
    assert first_payload["project"]["ready_count"] == 0
    assert first_payload["project"]["stages"]["source"] == 1
    assert first_payload["project"]["stages"]["segmentation"] == 0
    assert first_payload["next_cursor"]

    second_page = client.get(
        f"/v2/dashboard/processing-summary?limit=1&cursor={first_payload['next_cursor']}",
        headers=headers,
    )
    assert second_page.status_code == 200, second_page.text
    second_payload = second_page.json()
    assert second_payload["project"]["asset_count"] == 1
    # A cursor cannot be reused with a different comparison request, which
    # prevents clients from folding target-readiness chunks together.
    changed = client.get(
        f"/v2/dashboard/processing-summary?cursor={first_payload['next_cursor']}"
        f"&preset_revision_id={uuid4()}", headers=headers,
    )
    assert changed.status_code == 422

    chunks = [first_payload, second_payload]
    project_total = sum(chunk["project"]["asset_count"] for chunk in chunks)
    collection_totals: dict[str, int] = {}
    for chunk in chunks:
        for collection in chunk["collections"]:
            collection_totals[collection["name"]] = collection_totals.get(collection["name"], 0) + collection["asset_count"]
    assert project_total == 2
    assert collection_totals == {"alpha": 1, "beta": 1, "shared": 2}


def test_processing_readiness_complete_optional_ml_and_target_prefix(postgres_repo, tmp_path, monkeypatch):
    environment, job = _completed_recipe(postgres_repo, tmp_path)
    service = ProcessingReadinessService(postgres_repo)
    arguments = {"project_id": environment.project_id, "asset_ids": [environment.asset_id]}
    [item] = service.assess(**arguments)["items"]
    assert item["ready"]
    assert [stage["state"] for stage in item["stages"][:3]] == ["complete"] * 3
    snapshot = deepcopy(job["payload"]["registered_preset_recipe"]["preset"])
    from Pelagia.services.processing_populations import ProcessingPopulationService
    monkeypatch.setattr(ProcessingPopulationService, "_preset_snapshot", lambda *_args, **_kwargs: snapshot)
    [same] = service.assess(**arguments, preset_revision_id=str(uuid4()))["items"]
    assert same["ready"]
    # A change to refinement invalidates just that stage; preprocessing and
    # segmentation from the completed producer remain available.
    snapshot["settings"]["roi_refinement"]["method"] = "heuristic_v2b"
    [changed] = service.assess(**arguments, preset_revision_id=str(uuid4()))["items"]
    assert not changed["ready"]
    assert [stage["state"] for stage in changed["stages"][:3]] == ["complete", "complete", "missing"]


def test_processing_readiness_only_schedules_matching_target_ml_identity(
    postgres_repo, tmp_path, monkeypatch,
):
    environment, completed = _completed_recipe(postgres_repo, tmp_path)
    snapshot = deepcopy(completed["payload"]["registered_preset_recipe"]["preset"])
    snapshot["settings"]["ml_evidence"] = {
        "enabled": True,
        "model_ref": "target-model",
        "model_fingerprint_sha256": "a" * 64,
    }
    target_keys = {
        **snapshot["stage_fingerprints"],
        "ml_evidence": "target-ml-fingerprint",
    }
    monkeypatch.setattr(
        "Pelagia.services.processing_readiness.stage_operation_keys",
        lambda **_kwargs: target_keys,
    )
    from Pelagia.services.processing_populations import ProcessingPopulationService
    monkeypatch.setattr(
        ProcessingPopulationService, "_preset_snapshot",
        lambda *_args, **_kwargs: snapshot,
    )

    def queued(keys):
        return postgres_repo.create_job(
            PipelineStage.SEGMENT,
            project_id=environment.project_id,
            run_id=str(completed["run_id"]),
            asset_id=environment.asset_id,
            payload={"registered_preset_recipe": {"preset": {
                "settings": snapshot["settings"],
                "stage_fingerprints": keys,
            }}},
            idempotency_key=f"readiness-ml-identity:{uuid4()}",
        )

    wrong = queued({**target_keys, "ml_evidence": "different-model"})
    service = ProcessingReadinessService(postgres_repo)
    arguments = {
        "project_id": environment.project_id,
        "asset_ids": [environment.asset_id],
        "preset_revision_id": str(uuid4()),
    }
    [mismatch] = service.assess(**arguments)["items"]
    assert str(mismatch["active_job_id"]) == str(wrong["id"])
    ml = next(stage for stage in mismatch["stages"] if stage["id"] == "ml_evidence")
    assert ml["state"] == "missing"

    matching = queued(target_keys)
    [match] = service.assess(**arguments)["items"]
    assert str(match["active_job_id"]) == str(matching["id"])
    ml = next(stage for stage in match["stages"] if stage["id"] == "ml_evidence")
    assert ml["state"] == "queued"


def test_dashboard_progress_tracks_the_chosen_production_generation(postgres_repo, tmp_path):
    environment, old = _completed_recipe(postgres_repo, tmp_path)
    new = _complete_recipe_again(environment, old, worker_id="readiness-second")
    project = environment.project_id
    asset = environment.asset_id
    preferences = RefinementProfileRepository(postgres_repo)
    selected = preferences.preferred(project_id=project, asset_id=asset)
    old_generation = str(projected_ids(project, str(old["id"]))["generation_id"])
    new_generation = str(projected_ids(project, str(new["id"]))["generation_id"])
    assert str(selected["generation_id"]) == old_generation
    client = _client(postgres_repo)
    headers = _authorization(postgres_repo, project)
    before = client.get("/v2/dashboard/progress?group_by=asset", headers=headers)
    assert before.status_code == 200, before.text
    [item] = before.json()["items"]
    assert item["preferred_generation_id"] == old_generation
    assert all(stage["latest_job"]["id"] == str(old["id"]) for stage in item["stages"] if stage["evidence_source"] == "recipe_checkpoint")
    preferences.promote(project_id=project, asset_id=asset, generation_id=new_generation,
                        expected_revision=selected["revision"])
    [after] = client.get("/v2/dashboard/progress?group_by=asset", headers=headers).json()["items"]
    assert after["preferred_generation_id"] == new_generation
    assert all(stage["latest_job"]["id"] == str(new["id"]) for stage in after["stages"] if stage["evidence_source"] == "recipe_checkpoint")
    [readiness] = ProcessingReadinessService(postgres_repo).assess(project_id=project, asset_ids=[asset])["items"]
    assert readiness["preferred_generation_id"] == after["preferred_generation_id"] or str(readiness["preferred_generation_id"]) == after["preferred_generation_id"]


def test_processing_readiness_does_not_treat_no_valid_frames_as_ready(postgres_repo, tmp_path):
    environment, job = _completed_recipe(postgres_repo, tmp_path)
    with postgres_repo.connect() as connection:
        connection.execute(f"""UPDATE {postgres_repo.schema}.processing_jobs
            SET result=result || '{{"completion":"completed_with_warning_no_valid_outputs"}}'::jsonb WHERE id=%s""", (job["id"],))
        connection.commit()
    [item] = ProcessingReadinessService(postgres_repo).assess(
        project_id=environment.project_id, asset_ids=[environment.asset_id])["items"]
    assert not item["ready"]
    assert [stage["state"] for stage in item["stages"][:3]] == ["no_valid_frames"] * 3


def test_ml_completion_measures_common_model_coverage_across_runs(postgres_repo, tmp_path, monkeypatch):
    from datetime import datetime, timedelta, timezone
    from test_review_model_sources import _artifact, _label, _evidence_run

    environment, job = _completed_recipe(postgres_repo, tmp_path)
    project = environment.project_id
    service = ProcessingReadinessService(postgres_repo)
    arguments = {"project_id": project, "asset_ids": [environment.asset_id]}
    generation = projected_ids(project, str(job["id"]))["generation_id"]
    with postgres_repo.connect() as connection:
        observations = connection.execute(f"SELECT id FROM {postgres_repo.schema}.versioned_refined_rois WHERE generation_id=%s AND project_id=%s ORDER BY id", (generation, project)).fetchall()
    assert len(observations) > 2
    label = _label(postgres_repo, project, "Target")
    model_a = _artifact(postgres_repo, project, "a-readiness-model")
    model_b = _artifact(postgres_repo, project, "b-readiness-model")
    now = datetime.now(timezone.utc)

    def ml():
        [item] = service.assess(**arguments)["items"]
        return item["stages"][-1]

    # A disabled/omitted preset stage and even a stale success marker do not
    # establish scientific evidence coverage.
    with postgres_repo.connect() as connection:
        connection.execute(f"""UPDATE {postgres_repo.schema}.processing_jobs
            SET result=result || '{{"ml_evidence":{{"status":"complete"}}}}'::jsonb WHERE id=%s""", (job["id"],))
        connection.commit()
    absent = ml()
    assert absent["complete"] is False and absent["observation_count"] == len(observations)
    assert absent["completed_observation_count"] == 0
    _evidence_run(postgres_repo, project=project, artifact=model_a, completed_at=now,
                  rows=[(observations[0], label, "Target", .9)])
    _evidence_run(postgres_repo, project=project, artifact=model_b, completed_at=now,
                  rows=[(row, label, "Target", .9) for row in observations[1:]])
    mixed = ml()
    assert mixed["complete"] is False
    assert mixed["completed_observation_count"] == len(observations) - 1
    remainder = _evidence_run(postgres_repo, project=project, artifact=model_a,
        completed_at=now + timedelta(seconds=1),
        rows=[(row, label, "Target", .9) for row in observations[1:]])
    complete = ml()
    assert complete["complete"] is True and complete["state"] == "complete"
    assert complete["completed_observation_count"] == len(observations)
    assert str(complete["model_source_id"]) == str(model_a)

    # Selected-preset comparison must assess its exact model, not another
    # fully covered artifact or a success marker on the producing recipe.
    snapshot = deepcopy(job["payload"]["registered_preset_recipe"]["preset"])
    snapshot["settings"]["ml_evidence"] = {"enabled": True,
        "model_ref": "b-readiness-model", "model_fingerprint_sha256": "b" * 64}
    from Pelagia.services.processing_populations import ProcessingPopulationService
    monkeypatch.setattr(ProcessingPopulationService, "_preset_snapshot", lambda *_args, **_kwargs: snapshot)
    [target] = service.assess(**arguments, preset_revision_id=str(uuid4()))["items"]
    assert target["stages"][-1]["complete"] is False

    # Successful items in a nonterminal run are visible during Review but
    # cannot count as completed ML processing for readiness.
    with postgres_repo.connect() as connection:
        connection.execute(f"UPDATE {postgres_repo.schema}.classification_inference_runs SET status='running', completed_at=NULL WHERE id=%s", (remainder,))
        connection.commit()
    assert ml()["complete"] is False

    # A jobless legacy Production generation must not borrow evidence or
    # recipe status from a newer experimental generation of the same asset.
    with postgres_repo.connect() as connection:
        connection.execute(f"UPDATE {postgres_repo.schema}.classification_inference_runs SET status='complete', completed_at=%s WHERE id=%s", (now, remainder))
        connection.execute(f"UPDATE {postgres_repo.schema}.refinement_generations SET job_id=NULL WHERE id=%s AND project_id=%s", (generation, project))
        connection.commit()
    _complete_recipe_again(environment, job, worker_id="readiness-nonproduction")
    assert ml()["complete"] is True
