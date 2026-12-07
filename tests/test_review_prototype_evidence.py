"""Versioned production packets feed the same compact Review/filter evidence."""

from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from Pelagia.api.routes.v2 import router
from Pelagia.domain import PipelineStage
from Pelagia.services.preset_recipe_execution import queue_asset
from Pelagia.services.processing_populations import ProcessingPopulationService
from Pelagia.services.processing_presets import PRESET_PIPELINE_VERSION, ProcessingPresetService
from Pelagia.workers.registry import default_handler_registry
from Pelagia.workers.worker import Worker
from test_api_v2 import _authorization
from test_postgres import postgres_repo  # noqa: F401
from test_preset_ml_evidence import ARTIFACT, PIN, FakeOracle
from test_preset_recipe_execution import _setup
from test_processing_recipe_io_integration import _settings


class PrototypeOracle(FakeOracle):
    def get_model(self, artifact_id):
        detail = super().get_model(artifact_id)
        detail["capabilities"]["labels"] = [
            {"class_index": index, "label_id": f"taxon-{index}", "name": f"Taxon {index}"}
            for index in range(8)
        ]
        return detail

    def predict_batch(self, *args, **kwargs):
        results = super().predict_batch(*args, **kwargs)
        for result in results:
            output = result.result["output"]
            output["class_probabilities"]["classes"] = [
                {"class_index": index, "label_name": f"Taxon {index}", "probability": probability}
                for index, probability in enumerate((.4, .2, .15, .1, .06, .04, .03, .02))
            ]
            output["primary_decision"] = {
                "class_index": 0, "label_id": "taxon-0",
                "label_name": "Taxon 0", "abstained": False,
            }
            output["prototype_similarity"] = {
                "predicted_class": 7, "nearest_similarity": -.2,
                "similarity_margin": .12, "metric": "cosine_similarity",
            }
            output["knn"] = {"neighbors": [{"uuid": "recorded-neighbor", "similarity": .15}]}
        return results


def test_production_prototype_is_filterable_and_rank_eight_label_survives_summary(postgres_repo, tmp_path):
    env, preset = _setup(postgres_repo, tmp_path)
    settings = _settings()
    settings["ml_evidence"] = {"enabled": True, "model_ref": ARTIFACT, "model_fingerprint_sha256": PIN}
    revision = ProcessingPresetService(env.context).add_revision(
        project_id=env.project_id, preset_id=str(preset["id"]),
        expected_current_revision_id=str(preset["current_revision"]["id"]),
        pipeline_version=PRESET_PIPELINE_VERSION, settings=settings, compatibility={},
        actor_user_id=None, actor_username="prototype-fixture",
    )
    env.context.oracle = PrototypeOracle()
    job = queue_asset(
        env.context, project_id=env.project_id,
        asset=postgres_repo.get_asset(env.asset_id, project_id=env.project_id),
        snapshot=ProcessingPopulationService(postgres_repo)._preset_snapshot(env.project_id, str(revision["id"])),
        request_id=str(uuid4()), actor={},
    )
    assert Worker(env.context, default_handler_registry(), worker_id="prototype-fixture").run_once(stages=[PipelineStage.SEGMENT]) == 1
    completed = postgres_repo.get_job(str(job["id"]), project_id=env.project_id)
    assert completed["status"] == "succeeded", completed.get("error_message")
    assert completed["result"]["ml_evidence"]["status"] == "pending"
    consumer_id = completed["result"]["ml_evidence"]["consumer_job_id"]
    assert Worker(env.context, default_handler_registry(), worker_id="prototype-ml-fixture").run_once(stages=[PipelineStage.CLASSIFY]) == 1
    consumer = postgres_repo.get_job(consumer_id, project_id=env.project_id)
    assert consumer["status"] == "succeeded", consumer.get("error_message")
    inference_run = consumer["result"]["inference_run_id"]
    app = FastAPI()
    app.include_router(router)
    app.state.context = env.context
    client = TestClient(app)
    headers = _authorization(postgres_repo, env.project_id, "editor")
    response = client.post("/v2/query/observations", headers=headers, json={
        "population": "retained", "evidence_source_run_id": inference_run,
        "evidence_disagreement": True, "prototype_similarity_min": -.3,
        "prototype_similarity_max": -.1, "sort": "prototype_similarity", "limit": 100,
    })
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["matching_count"] == len(body["observations"]) > 0
    observation = body["observations"][0]
    packet = observation["model_evidence"]
    assert {row["class_index"] for row in packet["probabilities"]} == {0, 1, 2, 3, 4, 7}
    assert not (packet["evidence"].get("knn") or {}).get("neighbors")
    context = client.get(f"/v2/observations/{observation['id']}/context", params={"inference_run_id": inference_run}, headers=headers)
    assert context.status_code == 200, context.text
    detail = context.json()["model_evidence"]
    assert len(detail["probabilities"]) == 8
    assert detail["evidence"]["knn"]["neighbors"][0]["uuid"] == "recorded-neighbor"
