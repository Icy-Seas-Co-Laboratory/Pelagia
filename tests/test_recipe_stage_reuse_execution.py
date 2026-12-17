"""Cross-preset production reuse executes only the changed scientific suffix."""
from copy import deepcopy
from types import SimpleNamespace
from uuid import uuid4

import pytest

from Pelagia.domain import PipelineStage
from Pelagia.processing import recipe_fingerprints
from Pelagia.services.preset_recipe_execution import queue_asset
from Pelagia.services.recipe_stage_reuse import RecipeStageReuseService
from Pelagia.services.processing_populations import ProcessingPopulationService
from Pelagia.services.processing_presets import PRESET_PIPELINE_VERSION, ProcessingPresetService
from Pelagia.storage.processing_recipe_products import ProcessingRecipeProductRepository
from Pelagia.storage.refinement_generations import RefinementGenerationRepository
from Pelagia.storage.skerrykv import SkerryKVStore
from Pelagia.workers.registry import default_handler_registry
from Pelagia.workers.worker import Worker
from test_postgres import postgres_repo  # noqa: F401
from test_preset_recipe_execution import _setup


def test_retained_skerry_products_use_content_address_verification(monkeypatch):
    store = SkerryKVStore("http://skerry.test")
    context = SimpleNamespace(repository=SimpleNamespace(schema="pelagia"), hot_storage=store)
    service = RecipeStageReuseService(context)
    monkeypatch.setattr(service, "checkpoints", lambda **kwargs: iter([{
        "products": [
            {"product_key": "refined/0/image", "descriptor": {"payload_ref": "a" * 64, "payload_byte_count": 2}},
            {"product_key": "refined/0/mask", "descriptor": {"payload_ref": "b" * 64, "payload_byte_count": 1}},
            {"product_key": "source/image", "descriptor": {}},
        ],
    }]))

    def verify_objects(objects):
        assert list(objects) == [("a" * 64, 2), ("b" * 64, 1)]
        yield from (1, 2)

    monkeypatch.setattr(store, "verify_objects", verify_objects)
    assert service.validate_available_products(project_id="p", consumer_job_id="j") == {
        "product_count": 2, "payload_byte_count": 3,
    }


def _run(env, revision_id):
    repository = env.context.repository
    snapshot = ProcessingPopulationService(repository)._preset_snapshot(env.project_id, str(revision_id))
    job = queue_asset(env.context, project_id=env.project_id,
                      asset=repository.get_asset(env.asset_id, project_id=env.project_id),
                      snapshot=snapshot, request_id=str(uuid4()), actor={})
    Worker(env.context, default_handler_registry(), worker_id='stage-reuse-worker').run_once(stages=[PipelineStage.SEGMENT])
    return repository.get_job(str(job['id']), project_id=env.project_id)


def _revision(env, preset, settings):
    return ProcessingPresetService(env.context).add_revision(
        project_id=env.project_id, preset_id=str(preset['id']),
        expected_current_revision_id=str(preset['current_revision']['id']),
        pipeline_version=PRESET_PIPELINE_VERSION, settings=settings, compatibility={},
        actor_user_id=None, actor_username='reuse-test',
    )


@pytest.mark.parametrize('changed,expected', [('roi_refinement', 'segmentation'), ('segmentation', 'preprocessing')])
@pytest.mark.parametrize('updated_worker', [False, True])
def test_changed_suffix_reads_retained_prefix_without_decoding(
    postgres_repo, tmp_path, monkeypatch, changed, expected, updated_worker,
):
    env, preset = _setup(postgres_repo, tmp_path)
    first = _run(env, preset['current_revision']['id'])
    assert first['status'] == 'succeeded', first.get('error_message')
    settings = deepcopy(preset['current_revision']['settings'])
    if changed == 'roi_refinement':
        settings[changed]['allow_frame_expansion'] = True
    else:
        settings[changed]['manual_threshold'] = 110
    revision = _revision(env, preset, settings)

    def forbidden(*args, **kwargs):
        raise AssertionError('An unchanged upstream scientific operation was executed')
    monkeypatch.setattr('Pelagia.services.preset_recipe_execution._frames', forbidden)
    monkeypatch.setattr('Pelagia.processing.memory_recipe.preprocess_frame_in_memory', forbidden)
    if expected == 'segmentation':
        monkeypatch.setattr('Pelagia.processing.memory_recipe.segment_frame_in_memory', forbidden)
    snapshot = ProcessingPopulationService(postgres_repo)._preset_snapshot(env.project_id, str(revision['id']))
    queued = queue_asset(env.context, project_id=env.project_id,
                         asset=postgres_repo.get_asset(env.asset_id, project_id=env.project_id),
                         snapshot=snapshot, request_id=str(uuid4()), actor={})
    if updated_worker:
        monkeypatch.setattr(recipe_fingerprints, 'processing_implementation_digest', lambda: 'a' * 64)
    worker = Worker(env.context, default_handler_registry(), worker_id='suffix-worker')
    assert worker.run_once(stages=[PipelineStage.SEGMENT]) == 1
    second = postgres_repo.get_job(str(queued['id']), project_id=env.project_id)
    assert second['status'] == 'succeeded', second.get('error_message')
    assert (second['result']['stage_fingerprints'] is None) == updated_worker
    reuse = second['payload']['registered_preset_recipe']['reuse']
    assert reuse['through_stage'] == expected
    assert changed in second['result']['executed_stages']
    assert expected in second['result']['reused_stages']
    products = ProcessingRecipeProductRepository(postgres_repo)
    old = products.list_checkpoints(str(first['id']), project_id=env.project_id)
    new = products.list_checkpoints(str(second['id']), project_id=env.project_id)
    assert len(old) == len(new) == 5
    for left, right in zip(old, new, strict=True):
        old_product = products.get_product(left['id'], 'preprocessed', project_id=env.project_id)
        new_product = products.get_product(right['id'], 'preprocessed', project_id=env.project_id)
        assert old_product['descriptor'] == new_product['descriptor']
    assert len({r['generation_id'] for r in RefinementGenerationRepository(postgres_repo).query_outputs(project_id=env.project_id, population='retained', limit=250)}) == 2


def test_identical_run_reuses_population_without_new_checkpoints(postgres_repo, tmp_path, monkeypatch):
    env, preset = _setup(postgres_repo, tmp_path)
    first = _run(env, preset['current_revision']['id'])
    assert first['status'] == 'succeeded', first.get('error_message')
    original = RefinementGenerationRepository(postgres_repo).query_outputs(project_id=env.project_id, population='retained', limit=250)
    def forbidden(*args, **kwargs):
        raise AssertionError('reused analysis decoded source')
    monkeypatch.setattr('Pelagia.services.preset_recipe_execution._frames', forbidden)
    second = _run(env, preset['current_revision']['id'])
    assert second['status'] == 'succeeded', second.get('error_message')
    assert second['result']['executed_stages'] == []
    assert second['result']['executed_frame_count'] == 0
    assert not ProcessingRecipeProductRepository(postgres_repo).list_checkpoints(str(second['id']), project_id=env.project_id)
    assert RefinementGenerationRepository(postgres_repo).query_outputs(project_id=env.project_id, population='retained', limit=250) == original


def test_zero_roi_population_is_reused_with_exact_frame_coverage(postgres_repo, tmp_path, monkeypatch):
    env, preset = _setup(postgres_repo, tmp_path)
    settings = deepcopy(preset['current_revision']['settings'])
    settings['segmentation']['manual_threshold'] = 255
    revision = _revision(env, preset, settings)
    first = _run(env, revision['id'])
    assert first['status'] == 'succeeded', first.get('error_message')
    assert first['result']['frame_count'] == 5
    with postgres_repo.connect() as connection, connection.cursor() as cursor:
        cursor.execute(
            f"SELECT observation_count FROM {postgres_repo.schema}.recipe_analysis_reuse_index "
            "WHERE project_id=%s AND producer_job_id=%s",
            (env.project_id, first['id']),
        )
        indexed = cursor.fetchone()
    assert indexed is not None and indexed['observation_count'] == 0

    def forbidden(*args, **kwargs):
        raise AssertionError('zero-ROI replay decoded source')
    monkeypatch.setattr('Pelagia.services.preset_recipe_execution._frames', forbidden)
    second = _run(env, revision['id'])
    assert second['status'] == 'succeeded', second.get('error_message')
    assert second['result']['generation_id'] == second['payload']['registered_preset_recipe']['reuse']['generation_id']
    assert second['result']['executed_frame_count'] == 0


def test_reuse_index_never_crosses_project_scope(postgres_repo, tmp_path):
    env, preset = _setup(postgres_repo, tmp_path)
    first = _run(env, preset['current_revision']['id'])
    assert first['status'] == 'succeeded', first.get('error_message')
    other = postgres_repo.create_project(f"reuse-other-{uuid4().hex}")
    body = first['payload']['registered_preset_recipe']
    assert RecipeStageReuseService(env.context).plan(
        project_id=str(other['id']), asset=body['asset'], snapshot=body['preset'],
    ) is None


def test_full_reuse_refuses_missing_scientific_payload(postgres_repo, tmp_path):
    env, preset = _setup(postgres_repo, tmp_path)
    first = _run(env, preset['current_revision']['id'])
    assert first['status'] == 'succeeded', first.get('error_message')
    products = ProcessingRecipeProductRepository(postgres_repo)
    [checkpoint, *_] = products.list_checkpoints(
        str(first['id']), project_id=env.project_id,
    )
    refined = products.get_product(
        checkpoint['id'], 'refined/0/image', project_id=env.project_id,
    )
    env.output_store.payloads.pop(refined['descriptor']['payload_ref'])

    second = _run(env, preset['current_revision']['id'])
    assert second['status'] == 'queued'
    assert 'Reusable product refined/0/image is unavailable' in second['error_message']
    assert not products.list_checkpoints(str(second['id']), project_id=env.project_id)


def test_reused_warning_population_keeps_exact_coverage_notice(postgres_repo, tmp_path, monkeypatch):
    from test_video_completion_warnings import _partial_decoder

    env, preset = _setup(postgres_repo, tmp_path, correction='mean_background')
    _partial_decoder(monkeypatch, 3)
    first = _run(env, preset['current_revision']['id'])
    assert first['status'] == 'succeeded', first.get('error_message')
    assert first['result']['source_frame_count_decoded'] == 3
    assert first['result']['warnings']

    def forbidden(*args, **kwargs):
        raise AssertionError('Retained warning population was decoded again')
    monkeypatch.setattr('Pelagia.services.preset_recipe_execution._frames', forbidden)
    second = _run(env, preset['current_revision']['id'])
    assert second['status'] == 'succeeded', second.get('error_message')
    assert second['result']['source_frame_count_decoded'] == 3
    assert second['result']['source_frame_count_reported'] == 5
    assert second['result']['frame_count'] == 3
    assert second['result']['warnings'] == first['result']['warnings']
    assert second['result']['source_frame_count_evidence'] == first['result']['source_frame_count_evidence']


def test_changed_suffix_retry_keeps_retained_decoder_provenance(postgres_repo, tmp_path, monkeypatch):
    from Pelagia.services import preset_recipe_execution as execution

    env, preset = _setup(postgres_repo, tmp_path)
    assert _run(env, preset['current_revision']['id'])['status'] == 'succeeded'
    settings = deepcopy(preset['current_revision']['settings'])
    settings['roi_refinement']['allow_frame_expansion'] = True
    revision = _revision(env, preset, settings)
    write_products = execution._stage_products
    calls = 0

    def interrupted(*args, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise OSError('temporary suffix publication interruption')
        return write_products(*args, **kwargs)
    monkeypatch.setattr(execution, '_stage_products', interrupted)
    job = _run(env, revision['id'])
    assert job['status'] == 'queued'
    products = ProcessingRecipeProductRepository(postgres_repo)
    partial = products.list_checkpoints(str(job['id']), project_id=env.project_id)
    assert len(partial) == 1
    saved = products.get(partial[0]['id'], project_id=env.project_id)
    assert saved['result_metadata']['execution_input']['decoder']['name'] == 'Pelagia scientific-array decoder'
    assert saved['result_metadata']['execution_input']['decoder']['payload_sha256']
    with postgres_repo.connect() as connection:
        connection.execute(f'UPDATE {postgres_repo.schema}.processing_jobs SET available_at=NOW() WHERE id=%s', (job['id'],))
        connection.commit()
    Worker(env.context, default_handler_registry(), worker_id='stage-reuse-retry').run_once(stages=[PipelineStage.SEGMENT])
    done = postgres_repo.get_job(str(job['id']), project_id=env.project_id)
    assert done['status'] == 'succeeded', done.get('error_message')
    assert products.list_checkpoints(str(job['id']), project_id=env.project_id)[0]['id'] == partial[0]['id']
    assert len(products.list_checkpoints(str(job['id']), project_id=env.project_id)) == 5


@pytest.mark.parametrize('changed,expected', [('roi_refinement', 'segmentation'), ('segmentation', 'preprocessing')])
def test_prefix_with_ml_verifies_new_observations_not_producer(postgres_repo, tmp_path, changed, expected):
    from test_preset_ml_evidence import ARTIFACT, PIN, FakeOracle

    env, preset = _setup(postgres_repo, tmp_path)
    baseline = _run(env, preset['current_revision']['id'])
    assert baseline['status'] == 'succeeded'
    settings = deepcopy(preset['current_revision']['settings'])
    if changed == 'roi_refinement':
        settings[changed]['allow_frame_expansion'] = True
    else:
        settings[changed]['manual_threshold'] = 110
    settings['ml_evidence'] = {'enabled': True, 'model_ref': ARTIFACT, 'model_fingerprint_sha256': PIN}
    revision = _revision(env, preset, settings)
    env.context.oracle = FakeOracle()
    job = _run(env, revision['id'])
    assert job['status'] == 'succeeded', job.get('error_message')
    assert job['payload']['registered_preset_recipe']['reuse']['through_stage'] == expected
    assert 'ml_evidence' not in job['result']['executed_stages']
    assert job['result']['ml_evidence']['status'] == 'pending'
    consumer_id = job['result']['ml_evidence']['consumer_job_id']
    Worker(env.context, default_handler_registry(), worker_id='prefix-ml-consumer').run_once(
        stages=[PipelineStage.CLASSIFY]
    )
    consumer = postgres_repo.get_job(consumer_id, project_id=env.project_id)
    assert consumer['status'] == 'succeeded', consumer.get('error_message')
    run_id = consumer['result']['inference_run_id']
    evidence_rows = RefinementGenerationRepository(postgres_repo).query_outputs(
        project_id=env.project_id, population='retained', inference_run_id=run_id, limit=250,
    )
    assert evidence_rows
    assert all(str(row['model_evidence']['inference_run_id']) == run_id for row in evidence_rows)
    assert len({row['generation_id'] for row in evidence_rows}) == 1
    with postgres_repo.connect() as connection, connection.cursor() as cursor:
        cursor.execute(f'SELECT generation_id FROM {postgres_repo.schema}.recipe_analysis_reuse_index WHERE producer_job_id=%s', (baseline['id'],))
        old_generation = cursor.fetchone()['generation_id']
    assert all(row['generation_id'] != old_generation for row in evidence_rows)
