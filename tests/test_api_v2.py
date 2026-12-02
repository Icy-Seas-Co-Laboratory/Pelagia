"""Exercise the v2 contract with real authorization, persistence and worker execution."""

from struct import unpack
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from Pelagia.api.routes.v2 import router
from Pelagia.domain import PipelineStage
from Pelagia.services.context import AppContext
from test_postgres import postgres_repo  # noqa: F401 -- shared isolated PostgreSQL fixture
from test_refinement_generations import _candidate, _worker


def _authorization(repository, project_id, role):
    user = repository.create_user(f"v2-{role}-{uuid4()}", password="test-password")
    repository.add_project_member(str(user["id"]), str(project_id), role=role)
    session = repository.create_session(str(user["id"]), str(project_id))
    return {"Authorization": f"Bearer {session['token']}"}


def _planning_row_counts(repository, project_id):
    with repository.connect() as connection:
        return tuple(
            connection.execute(
                f"SELECT COUNT(*) AS count FROM {repository.schema}.{table} WHERE project_id = %s",
                (project_id,),
            ).fetchone()["count"]
            for table in (
                "processing_runs",
                "processing_jobs",
                "refinement_generations",
                "refinement_run_results",
            )
        )


def test_run_preview_is_read_only_scoped_and_guards_submission_plan(postgres_repo):
    project, asset, _, _ = _candidate(postgres_repo)
    other_project, other_asset, other_candidate, _ = _candidate(postgres_repo)
    manager = _authorization(postgres_repo, project, "manager")
    viewer = _authorization(postgres_repo, project, "viewer")
    other_manager = _authorization(postgres_repo, other_project, "manager")
    app = FastAPI()
    app.include_router(router)
    app.state.context = AppContext(config=postgres_repo.config, repository=postgres_repo)
    client = TestClient(app)
    preview_path = "/v2/processing-runs/preview"

    body = {"asset_ids": [str(asset)], "policy": "experiment"}
    before_preview = _planning_row_counts(postgres_repo, project)
    assert client.post(preview_path, headers=viewer, json=body).status_code == 403
    unavailable = client.post(preview_path, headers=manager, json={**body, "asset_ids": [str(uuid4())]})
    cross_project = client.post(preview_path, headers=other_manager, json=body)
    assert unavailable.status_code == cross_project.status_code == 422
    assert unavailable.json()["detail"] == cross_project.json()["detail"]

    preview = client.post(preview_path, headers=manager, json=body)
    assert preview.status_code == 200, preview.text
    assert preview.json()["targets"] == [{
        "asset_id": str(asset),
        "decision": "queue",
        "candidate_count": 1,
        "generation_id": None,
        "reason": None,
    }]
    assert len(preview.json()["plan_digest"]) == 64
    assert _planning_row_counts(postgres_repo, project) == before_preview

    request_id = uuid4()
    accepted_body = {
        "request_id": str(request_id),
        **body,
        "expected_plan_digest": preview.json()["plan_digest"],
    }
    accepted = client.post("/v2/processing-runs", headers=manager, json=accepted_body)
    assert accepted.status_code == 202, accepted.text
    run_id = accepted.json()["id"]

    complete_body = {"asset_ids": [str(asset)], "policy": "complete"}
    stale_preview = client.post(preview_path, headers=manager, json=complete_body).json()
    assert stale_preview["targets"][0]["decision"] == "queue"
    assert _worker(postgres_repo).run_once(stages=[PipelineStage.VERSIONED_ROI_REFINEMENT]) == 1

    # An accepted request ID remains an exact replay even if the live plan later changes.
    assert client.post("/v2/processing-runs", headers=manager, json=accepted_body).json() == {"id": run_id}
    assert client.post("/v2/processing-runs", headers=manager, json={
        **accepted_body, "expected_plan_digest": "0" * 64,
    }).status_code == 409
    reusable = client.post(preview_path, headers=manager, json=complete_body).json()
    assert reusable["targets"][0]["decision"] == "reuse"
    assert reusable["targets"][0]["generation_id"] is not None
    assert reusable["plan_digest"] != stale_preview["plan_digest"]

    before_rejected_submit = _planning_row_counts(postgres_repo, project)
    stale_submit = client.post("/v2/processing-runs", headers=manager, json={
        "request_id": str(uuid4()),
        **complete_body,
        "expected_plan_digest": stale_preview["plan_digest"],
    })
    assert stale_submit.status_code == 409
    assert "request a new preview" in stale_submit.json()["detail"]
    assert _planning_row_counts(postgres_repo, project) == before_rejected_submit

    reuse_submit = client.post("/v2/processing-runs", headers=manager, json={
        "request_id": str(uuid4()),
        **complete_body,
        "expected_plan_digest": reusable["plan_digest"],
    })
    assert reuse_submit.status_code == 202, reuse_submit.text
    assert _worker(postgres_repo).run_once(stages=[PipelineStage.VERSIONED_ROI_REFINEMENT]) == 0

    blocked = client.post(
        preview_path,
        headers=other_manager,
        json={"asset_ids": [str(other_asset)], "policy": "refresh"},
    )
    assert blocked.status_code == 200
    assert blocked.json()["targets"][0]["decision"] == "blocked"
    assert blocked.json()["targets"][0]["candidate_count"] == 1
    assert blocked.json()["targets"][0]["reason"]
    assert blocked.json()["plan_digest"] is None

    eligible = client.post(
        preview_path,
        headers=other_manager,
        json={"asset_ids": [str(other_asset)], "policy": "experiment"},
    ).json()
    assert eligible["targets"][0]["decision"] == "queue"
    with postgres_repo.connect() as connection:
        connection.execute(
            f"UPDATE {postgres_repo.schema}.detection_candidate SET roi_payload_ref = %s WHERE id = %s",
            ("not-content-addressed", other_candidate),
        )
        connection.commit()
    before_blocked_submit = _planning_row_counts(postgres_repo, other_project)
    became_blocked = client.post("/v2/processing-runs", headers=other_manager, json={
        "request_id": str(uuid4()),
        "asset_ids": [str(other_asset)],
        "policy": "experiment",
        "expected_plan_digest": eligible["plan_digest"],
    })
    assert became_blocked.status_code == 409
    assert "now blocked" in became_blocked.json()["detail"]
    assert _planning_row_counts(postgres_repo, other_project) == before_blocked_submit


def test_versioned_api_runs_real_pipeline_and_scopes_history(postgres_repo):
    project, asset, _, _ = _candidate(postgres_repo)
    other_project = postgres_repo.create_project("v2-other-project")["id"]
    manager = _authorization(postgres_repo, project, "manager")
    viewer = _authorization(postgres_repo, project, "viewer")
    other = _authorization(postgres_repo, other_project, "manager")
    app = FastAPI()
    app.include_router(router)
    app.state.context = AppContext(config=postgres_repo.config, repository=postgres_repo)
    client = TestClient(app)

    assert client.get("/v2/projects/current").status_code == 401
    assert client.get("/v2/projects/current", headers=viewer).json()["id"] == str(project)
    asset_page = client.get("/v2/assets?limit=1", headers=viewer).json()
    assert [item["id"] for item in asset_page["assets"]] == [str(asset)]
    assert asset_page["next_after_id"] is None
    assert client.get("/v2/assets", headers=other).json()["assets"] == []
    assert client.get("/v2/assets?preferred_only=true", headers=viewer).json()["assets"] == []

    request = {"request_id": str(uuid4()), "asset_ids": [str(asset)], "policy": "experiment"}
    assert client.post("/v2/processing-runs", headers=viewer, json=request).status_code == 403
    selected_elsewhere = client.post("/v2/processing-runs", headers=other, json=request)
    assert selected_elsewhere.status_code == 422
    accepted = client.post("/v2/processing-runs", headers=manager, json=request)
    assert accepted.status_code == 202, accepted.text
    assert client.post("/v2/processing-runs", headers=manager, json=request).json() == accepted.json()
    assert client.post(
        "/v2/processing-runs", headers=manager, json={**request, "policy": "refresh"},
    ).status_code == 409

    run_id = accepted.json()["id"]
    run_path = f"/v2/processing-runs/{run_id}"
    assert client.get(run_path, headers=other).status_code == 404
    [created] = client.get(run_path, headers=viewer).json()["generations"]
    assert created["completed_at"] is None
    assert created["job_status"] == "queued"
    assert client.post(f"{run_path}/actions/pause", headers=viewer).status_code == 403
    assert client.post(f"{run_path}/actions/pause", headers=manager).json()["affected_jobs"] == 1
    assert client.post(f"{run_path}/actions/resume", headers=manager).json()["affected_jobs"] == 1
    assert _worker(postgres_repo).run_once(stages=[PipelineStage.VERSIONED_ROI_REFINEMENT]) == 1

    [completed] = client.get(run_path, headers=viewer).json()["generations"]
    assert completed["id"] == created["id"]
    assert completed["job_status"] == "succeeded"
    assert completed["completed_at"] is not None
    observations = f"/v2/generations/{completed['id']}/observations"
    assert client.get(observations, headers=other).status_code == 404
    [output] = client.get(observations, headers=viewer).json()["observations"]
    assert output["roi_index"] == 0
    assert (output["image_width"], output["image_height"]) == (2, 2)
    assert output["bbox_in_crop"] == {"x": 0, "y": 0, "width": 2, "height": 2}
    identity = client.get(f"/v2/resolve/{output['id']}", headers=viewer).json()
    assert identity["kind"] == "observation"
    assert client.get(identity["path"], headers=viewer).json() == output
    image_path = f"{identity['path']}/image"
    assert client.get(image_path, headers=other).status_code == 404
    for kind in ("roi", "mask"):
        image = client.get(image_path, headers=viewer, params={"kind": kind})
        assert image.status_code == 200
        assert image.content.startswith(b"\x89PNG\r\n\x1a\n")
        assert image.headers["cache-control"] == "no-store"
    thumbnail = client.get(image_path, headers=viewer, params={"max_edge": 1})
    assert thumbnail.status_code == 200
    assert unpack(">II", thumbnail.content[16:24]) == (1, 1)
    assert thumbnail.headers["X-Pelagia-Source-Width"] == "2"
    assert thumbnail.headers["X-Pelagia-Image-Width"] == "1"
    for kind in ("roi", "mask"):
        original = client.get(image_path, headers=viewer, params={"kind": kind, "original": True, "max_edge": 1})
        assert original.status_code == 200
        assert unpack(">II", original.content[16:24]) == (2, 2)
        for dimension in ("Width", "Height"):
            assert original.headers[f"X-Pelagia-Source-{dimension}"] == original.headers[f"X-Pelagia-Image-{dimension}"] == "2"
    assert client.get(image_path, headers=other, params={"original": True}).status_code == 404
    assert client.get(image_path, headers=other, params={"max_edge": 1}).status_code == 404
    assert client.get(image_path, headers=viewer, params={"max_edge": 513}).status_code == 422

    preference = f"/v2/profiles/production/assets/{asset}"
    assert client.get(preference, headers=viewer).json()["revision"] == 0
    promotion = {"generation_id": completed["id"], "expected_revision": 0}
    assert client.put(preference, headers=viewer, json=promotion).status_code == 403
    assert client.put(preference, headers=manager, json=promotion).json()["revision"] == 1
    [preferred_asset] = client.get("/v2/assets?preferred_only=true", headers=viewer).json()["assets"]
    assert preferred_asset["preferred_generation_id"] == completed["id"]
    assert client.get("/v2/assets?preferred_only=true", headers=other).json()["assets"] == []

    # The project-wide endpoint reads only the live preferred profile. Historical
    # generations remain available only when deliberately named.
    production_query = client.post("/v2/query/observations", headers=viewer, json={})
    assert production_query.status_code == 200, production_query.text
    production_page = production_query.json()
    assert production_page["next_cursor"] is None
    assert production_page["methods"] == [output["refinement_method"]]
    assert production_page["observations"] == [{**output, "asset_id": str(asset), "asset_filename": "incremental.avi", "current_annotation": None}]
    historical_query = client.post("/v2/query/observations", headers=viewer, json={
        "generation_id": completed["id"], "asset_id": str(asset), "sort": "area",
    })
    assert historical_query.status_code == 200
    assert historical_query.json()["observations"] == production_page["observations"]
    reused = client.post("/v2/processing-runs", headers=manager, json={
        "request_id": str(uuid4()), "asset_ids": [str(asset)], "policy": "refresh",
    })
    assert reused.status_code == 202
    reused_run = reused.json()["id"]
    run_query = client.post("/v2/query/observations", headers=viewer, json={
        "run_id": reused_run, "search": output["id"],
    })
    assert run_query.status_code == 200, run_query.text
    assert run_query.json()["observations"] == production_page["observations"]
    assert client.post("/v2/query/observations", headers=other, json={"run_id": reused_run}).status_code == 404
    assert client.post("/v2/query/observations", headers=other, json={
        "generation_id": completed["id"],
    }).status_code == 404
    assert client.post("/v2/query/observations", headers=viewer, json={
        "asset_id": str(uuid4()),
    }).status_code == 404
    assert client.post("/v2/query/observations", headers=viewer, json={
        "cursor": "not-a-query-cursor",
    }).status_code == 422

    assert client.post("/v2/labels", headers=viewer, json={"name": "versioned-api-label"}).status_code == 403
    assert client.post("/v2/labels", headers=manager, json={"name": " "}).status_code == 422
    created_label = client.post("/v2/labels", headers=manager, json={"name": " versioned-api-label "})
    assert created_label.status_code == 201, created_label.text
    label = created_label.json()
    assert label["name"] == "versioned-api-label"
    assert client.post("/v2/labels", headers=manager, json={"name": label["name"]}).status_code == 409
    annotations_path = f"{identity['path']}/annotations"
    proposal = {"label_id": str(label["id"]), "expected_current_id": None}
    assert client.get(annotations_path, headers=other).status_code == 404
    assert client.post(annotations_path, headers=viewer, json=proposal).status_code == 403
    written = client.post(annotations_path, headers=manager, json=proposal)
    assert written.status_code == 201, written.text
    assert written.json()["actor_user_id"] is not None
    assert written.json()["observation_id"] == output["id"]
    assert client.post(annotations_path, headers=manager, json=proposal).status_code == 409
    assert client.get(annotations_path, headers=viewer).json()["annotations"] == [written.json()]

    context_path = f"{identity['path']}/context"
    assert client.get(context_path, headers=other).status_code == 404
    context = client.get(context_path, headers=viewer).json()
    assert context["asset_filename"] == "incremental.avi"
    assert context["current_annotation"]["id"] == written.json()["id"]
    assert context["current_annotation"]["label_name"] == "versioned-api-label"
    assert context["current_annotation"]["actor_username"] == written.json()["actor_username"]
    child = postgres_repo.create_curation_label(project_id=str(project), name="child-label", parent_label_id=label["id"])
    choices = client.get("/v2/labels", headers=viewer).json()["labels"]
    assert next(choice for choice in choices if choice["id"] == str(child["id"]))["parent_label_id"] == label["id"]
    assert client.post("/v2/query/observations", headers=viewer, json={
        "annotation_state": "annotated", "label_id": str(label["id"]),
    }).json()["observations"] == [context]
    assert client.post("/v2/query/observations", headers=viewer, json={
        "annotation_state": "unannotated",
    }).json()["observations"] == []
    assert client.post("/v2/query/observations", headers=viewer, json={
        "annotation_state": "unannotated", "label_id": str(label["id"]),
    }).status_code == 422
    assert client.post("/v2/query/observations", headers=other, json={
        "annotation_state": "annotated", "label_id": str(label["id"]),
    }).json()["observations"] == []

    verify_path = f"/v2/generations/{completed['id']}/verify-payloads"
    assert client.post(verify_path, headers=viewer).status_code == 403
    assert client.post(verify_path, headers=other).status_code == 404
    integrity = client.post(verify_path, headers=manager)
    assert integrity.status_code == 200, integrity.text
    assert integrity.json()["missing_count"] == integrity.json()["size_conflict_count"] == 0
    assert integrity.json()["present_count"] > 0
