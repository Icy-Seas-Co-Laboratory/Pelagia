"""Bounded lookahead, ordered failures and prompt producer cleanup."""
from threading import Event
import pytest
from Pelagia.services.recipe_pipeline import RecipePipelineStopped, prefetch_one


def test_prefetch_overlaps_exactly_one_next_item_and_preserves_order():
    stop=Event(); next_ready=Event(); closed=Event(); produced=[]
    def source():
        try:
            for index in range(4):
                produced.append(index)
                if index==1: next_ready.set()
                yield index
        finally: closed.set()
    stream=prefetch_one(source(),stop)
    assert next(stream)==0
    assert next_ready.wait(2)
    assert produced==[0,1]
    assert list(stream)==[1,2,3]
    assert closed.is_set() and stop.is_set()


def test_producer_failure_is_delivered_after_preceding_item_and_closes():
    stop=Event();closed=Event()
    def source():
        try:
            yield 'published'
            raise ValueError('next frame failed')
        finally: closed.set()
    stream=prefetch_one(source(),stop)
    assert next(stream)=='published'
    with pytest.raises(ValueError,match='next frame failed'):next(stream)
    assert stop.is_set() and closed.is_set()


def test_consumer_cancel_signals_pending_producer_before_waiting_for_shutdown():
    stop=Event();started=Event();closed=Event()
    def source():
        try:
            yield 'published'
            started.set()
            assert stop.wait(2), 'consumer cleanup did not signal the producer'
            raise RecipePipelineStopped('abandoned before publication')
        finally:closed.set()
    stream=prefetch_one(source(),stop)
    assert next(stream)=='published'
    assert started.wait(2)
    stream.close()
    assert stop.is_set() and closed.is_set()


def test_real_recipe_releases_completed_frame_arrays_before_ml_and_overlaps_one_frame(postgres_repo,tmp_path,monkeypatch):
    import weakref
    from Pelagia.domain import PipelineStage
    from Pelagia.services import preset_recipe_execution as recipe
    from Pelagia.services.processing_populations import ProcessingPopulationService
    from Pelagia.services.processing_presets import ProcessingPresetService,PRESET_PIPELINE_VERSION
    from Pelagia.services.processing_queue import ProcessingSubmissionService
    from Pelagia.storage.processing_recipe_products import ProcessingRecipeProductRepository
    from Pelagia.workers.registry import default_handler_registry
    from Pelagia.workers.worker import Worker
    from Pelagia.services.preset_ml_evidence import PresetMlEvidenceService
    from test_preset_recipe_execution import _setup
    from test_processing_recipe_io_integration import _settings
    from test_preset_ml_evidence import FakeOracle,ARTIFACT,PIN
    from uuid import uuid4
    env,preset=_setup(postgres_repo,tmp_path)
    settings=_settings();settings['ml_evidence']={'enabled':True,'model_ref':ARTIFACT,'model_fingerprint_sha256':PIN}
    revision=ProcessingPresetService(env.context).add_revision(project_id=env.project_id,preset_id=str(preset['id']),expected_current_revision_id=str(preset['current_revision']['id']),pipeline_version=PRESET_PIPELINE_VERSION,settings=settings,compatibility={},actor_user_id=None,actor_username='memory-test')
    population=ProcessingPopulationService(postgres_repo)
    submitted=population.submit(project_id=env.project_id,request_id=str(uuid4()),request={'operation':'preset','preset_revision_id':str(revision['id']),'selection':{'mode':'explicit','asset_ids':[env.asset_id]}})
    director=ProcessingSubmissionService(env.context);director.dispatch(limit=1);director.dispatch(limit=1)
    [job]=population.status(project_id=env.project_id,submission_id=str(submitted['id']))['child_runs']
    refs={};analyzed=[];next_analysis=Event();checked=[]
    original_recipe=recipe.execute_in_memory_recipe
    def record_arrays(*args,**kwargs):
        index=kwargs['source_metadata']['frame_index'];analyzed.append(index)
        if index==1:next_analysis.set()
        result=original_recipe(*args,**kwargs)
        assert result.source is None
        refs[index]=[weakref.ref(value) for value in [result.preprocessed,result.threshold_mask,result.augmented_mask] if value is not None]
        return result
    monkeypatch.setattr(recipe,'execute_in_memory_recipe',record_arrays)
    original_ml=PresetMlEvidenceService.process_checkpoint
    def check_released(self,**kwargs):
        saved=ProcessingRecipeProductRepository(postgres_repo).get(kwargs['checkpoint_id'],project_id=env.project_id)
        index=saved['result_metadata']['execution_input']['frame_index']
        assert all(reference() is None for reference in refs[index]),'ML retained completed full-frame arrays'
        assert kwargs['in_memory_roi_payloads']
        assert sum(map(len,kwargs['in_memory_roi_payloads'].values()))<=32*1024*1024
        checked.append(index)
        return original_ml(self,**kwargs)
    monkeypatch.setattr(PresetMlEvidenceService,'process_checkpoint',check_released)
    oracle=FakeOracle();original_predict=oracle.predict_batch
    def predict(*args,**kwargs):
        if oracle.predict_calls==0:
            assert next_analysis.wait(3),'CPU producer did not overlap the pending first ML batch'
            assert analyzed==[0,1], 'producer ran more than one frame ahead'
        return original_predict(*args,**kwargs)
    oracle.predict_batch=predict;env.context.oracle=oracle
    Worker(env.context,default_handler_registry(),worker_id='memory-pipeline-test').run_once(stages=[PipelineStage.SEGMENT])
    final=postgres_repo.get_job(str(job['id']),project_id=env.project_id)
    assert final['status']=='succeeded',final.get('error_message')
    assert checked==list(range(5))


from test_postgres import postgres_repo  # noqa: E402,F401
