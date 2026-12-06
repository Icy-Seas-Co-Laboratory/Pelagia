#!/usr/bin/env python3
"""Informal one-AVI production-preset profile in a separate PostgreSQL schema.

Uses real v2 import/processing endpoints (in-process ASGI), durable submissions,
one ordinary worker, and configured Skerry/Oracle services. Does not flush OS
caches, stop other workers, reset shared PostgreSQL statistics, or drop results.
Requires the managed dev environment's psutil. JSON/CSV output excludes secrets.
"""
from __future__ import annotations

import argparse
from collections import defaultdict
from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timezone
import functools
import hashlib
import itertools
import json
import os
from pathlib import Path
import re
import resource
import statistics
import subprocess
import sys
import threading
import time
import traceback
from uuid import uuid4

# Support invocation by path from the checkout.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import psutil
import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from Pelagia.config import CoreConfig
from Pelagia.services.context import AppContext


def dump(path: Path, value):
    # Analysis and publication overlap in the benchmark worker. Give each
    # writer its own staging name so atomic progress updates cannot steal one
    # another's temporary file.
    temporary = path.with_name(
        f'{path.name}.{os.getpid()}.{threading.get_ident()}.new'
    )
    temporary.write_text(json.dumps(value, default=str, indent=2))
    temporary.replace(path)


def clone_row(connection, schema, table, row):
    values = [Jsonb(v) if isinstance(v, (dict, list)) else v for v in row.values()]
    connection.execute(sql.SQL('INSERT INTO {}.{} ({}) VALUES ({})').format(
        sql.Identifier(schema), sql.Identifier(table),
        sql.SQL(',').join(map(sql.Identifier, row)),
        sql.SQL(',').join(sql.Placeholder() for _ in row)), values)


def prepare(args):
    config = CoreConfig.load()
    original = AppContext.from_config(config)
    source = original.repository
    with source.connect() as cn:
        preset = cn.execute(f'''SELECT p.* FROM {source.schema}.processing_presets p
            JOIN {source.schema}.projects pr ON pr.id=p.project_id
            WHERE pr.project_key=%s AND lower(p.name)=lower(%s) AND p.archived_at IS NULL''',
            (args.project, args.preset)).fetchone()
        if preset is None:
            raise ValueError('Named active preset not found in source project')
        revision_id = args.preset_revision_id or str(preset['current_revision_id'])
        revision = cn.execute(
            f'SELECT * FROM {source.schema}.processing_preset_revisions WHERE id=%s AND preset_id=%s',
            (revision_id, preset['id']),
        ).fetchone()
        if revision is None:
            raise ValueError('Pinned preset revision was not found for the named preset')
        project = cn.execute(f'SELECT * FROM {source.schema}.projects WHERE id=%s', (preset['project_id'],)).fetchone()
        context = cn.execute(f'''SELECT id,metadata FROM {source.schema}.raw_assets
            WHERE project_id=%s AND path=%s AND NOT metadata ? 'asset_archive'
            ORDER BY created_at DESC LIMIT 1''', (preset['project_id'],str(args.input.resolve()))).fetchone()
    if context is None:
        raise ValueError('Select an already contextualized AVI; acquisition facts must not be invented')
    metadata = context['metadata']
    declaration = dict(scan_mode=metadata['source_scan_mode'],
        source_foreground_polarity=metadata['source_foreground_polarity'])
    if declaration['scan_mode'] == 'line_scan':
        declaration['line_scan_axis'] = metadata['line_scan_geometry']['scan_axis']
    schema = 'pelagia_avi_bench_' + datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S') + '_' + uuid4().hex[:4]
    isolated_config = deepcopy(config)
    isolated_config.database.schema_name = schema
    isolated = AppContext.from_config(isolated_config)
    isolated.repository.initialize_schema()
    with isolated.repository.connect() as cn:
        clone_row(cn,schema,'projects',project)
        current = revision['id']; preset['current_revision_id'] = None
        clone_row(cn,schema,'processing_presets',preset)
        clone_row(cn,schema,'processing_preset_revisions',revision)
        cn.execute(f'UPDATE {schema}.processing_presets SET current_revision_id=%s WHERE id=%s', (current,preset['id']))
    source_revision_id = str(revision['id'])
    source_config_hash = revision['config_hash']
    if args.refinement_method:
        from Pelagia.services.processing_presets import ProcessingPresetService
        variant_settings = deepcopy(revision['settings'])
        variant_settings['roi_refinement']['method'] = args.refinement_method
        revision = ProcessingPresetService(isolated).add_revision(
            project_id=str(project['id']), preset_id=str(preset['id']),
            expected_current_revision_id=source_revision_id,
            pipeline_version=revision['pipeline_version'], settings=variant_settings,
            compatibility=revision['compatibility'], actor_user_id=None,
            actor_username='isolated-performance-benchmark',
        )
    with source.connect() as cn:
        server = cn.execute('SELECT version() AS version, current_database() AS database').fetchone()
        settings = cn.execute("SELECT name,setting FROM pg_settings WHERE name IN ('shared_buffers','work_mem','track_io_timing','track_wal_io_timing','block_size','max_connections','shared_preload_libraries')").fetchall()
        backend_pid = cn.execute('SELECT pg_backend_pid() AS pid').fetchone()['pid']
    postmaster = psutil.Process(backend_pid).ppid()
    manifest = {'schema':schema,'source_schema':source.schema,'project_id':str(project['id']),
        'project_key':args.project,'preset_id':str(preset['id']),'preset_name':preset['name'],
        'preset_revision_id':str(revision['id']),'revision_number':revision['revision_number'],
        'config_hash':revision['config_hash'],'settings':revision['settings'],
        'source_preset_revision_id':source_revision_id,'source_preset_config_hash':source_config_hash,
        'refinement_method_override':args.refinement_method,
        'oracle_max_items_per_request':args.oracle_max_items,
        'oracle_base_url':args.oracle_base_url.rstrip('/'),
        'compatibility':revision['compatibility'],'source_context':declaration,
        'source_context_from_asset_id':str(context['id']),
        'input':str(args.input.resolve().relative_to(Path.cwd())), 'input_bytes':args.input.stat().st_size,
        'server':dict(server),'postgres_settings':{r['name']:r['setting'] for r in settings},
        'postmaster_pid':postmaster,'prepared_utc':datetime.now(timezone.utc).isoformat(),
        'implementation_sha256':{name:hashlib.sha256(Path(name).read_bytes()).hexdigest() for name in [
            'Pelagia/services/preset_recipe_execution.py','Pelagia/services/preset_ml_evidence.py',
            'Pelagia/storage/preset_ml_evidence.py','Pelagia/storage/recipe_observation_projection.py',
            'Pelagia/storage/processing_recipe_products.py','Pelagia/services/scientific_array_io.py',
            'Pelagia/services/processing_recipe_io.py','Pelagia/workers/progress.py',
            'Pelagia/processing/heuristic_refinement_v2.py','Pelagia/processing/heuristic_refinement_v2b.py','Pelagia/processing/oracle_client.py',
            'Pelagia/processing/memory_recipe.py','Pelagia/services/recipe_pipeline.py',
            'scripts/benchmark_preset_avi.py']},
        'oracle_implementation_sha256':{name:hashlib.sha256((Path('../oracle-builder')/name).read_bytes()).hexdigest()
            for name in ['oracle_builder/inference/bundle.py','oracle_builder/inference/resident.py',
                         'oracle_builder/classification/evidence.py']
            if (Path('../oracle-builder')/name).is_file()},
        'environment':{'platform':sys.platform,'logical_cpus':psutil.cpu_count(),
            'physical_cpus':psutil.cpu_count(logical=False),'ram_bytes':psutil.virtual_memory().total,
            'python':sys.version.split()[0],'video_ingest':str(config.processing.video_ingest)},
        'methodology':{'sample_interval_seconds':1,'baseline_seconds':5,'cache_flush':False,
            'schema_isolated':True,'shared_postgres_and_storage':True,
            'http':'real route handlers via in-process ASGI in isolated dev-auth mode; excludes login/browser/network latency',
            'worker_processes':1,'frame_limit':args.frame_limit,'sample_boundary':'producer bounded to requested frames; cancel after completed ML checkpoints; full-source correction context retained','timers':'inclusive nested spans; recipe native stage timers reported separately'}}
    dump(args.output/'manifest.json',manifest)
    isolated.close();original.close()
    return manifest


class Timings:
    def __init__(self, output):
        self.output = output
        self.start = time.perf_counter()
        self.stats = defaultdict(lambda: {'calls':0,'wall_seconds':0.0,'cpu_seconds':0.0,'max_seconds':0.0})
        self.native = defaultdict(float)
        self.counts = defaultdict(int)
        self.events = (output/'events.jsonl').open('w',buffering=64*1024)
        self.last_progress_write = 0.0
        self.phase = 'starting'
        self.sql_targets = defaultdict(lambda: {'calls':0, 'wall_seconds':0.0})
        self.frame_limit = None
        self.sample_stop_requested = False
        self.remote_phases = defaultdict(lambda: {"calls":0,"wall_seconds":0.0,"max_seconds":0.0})
        self.resident_batches = defaultdict(int)
        self.oracle_warm = {}

    def event(self, phase, **extra):
        self.phase = phase
        value = {'elapsed_seconds':time.perf_counter()-self.start,'phase':phase,**extra}
        self.events.write(json.dumps(value,default=str)+'\n')
        now=time.perf_counter()
        if now-self.last_progress_write>=.5 or phase in {'succeeded','cancelled','failed','sample_completed'}:
            dump(self.output/'progress.json',value)
            self.events.flush()
            self.last_progress_write=now

    @contextmanager
    def span(self, name):
        started,cpu = time.perf_counter(),time.process_time()
        try:
            yield
        finally:
            seconds=time.perf_counter()-started
            row=self.stats[name];row['calls']+=1;row['wall_seconds']+=seconds
            row['cpu_seconds']+=time.process_time()-cpu;row['max_seconds']=max(row['max_seconds'],seconds)

    def wrap(self, owner, attribute, name, callback=None, phase=False):
        original = getattr(owner,attribute)
        @functools.wraps(original)
        def wrapped(*a,**kw):
            if phase:self.event(name)
            with self.span(name):result=original(*a,**kw)
            if callback:callback(result,a,kw)
            return result
        setattr(owner,attribute,wrapped)


def instrument(t):
    from Pelagia.services import preset_recipe_execution as recipe
    from Pelagia.services.preset_ml_evidence import PresetMlEvidenceService
    from Pelagia.services.recipe_observation_projection import RecipeObservationProjectionService
    from Pelagia.storage.processing_recipe_products import ProcessingRecipeProductRepository
    from Pelagia.processing.oracle_client import OracleInferenceClient
    from Pelagia.storage.skerrykv import SkerryKVStore
    from Pelagia.storage.postgres import _OutputCursor
    original_frames = recipe._frames
    def frames(*a,**kw):
        with t.span('video_open'):count,iterator=original_frames(*a,**kw)
        def decoded():
            try:
                while True:
                    try:
                        with t.span('video_decode'):image=next(iterator)
                    except StopIteration:return
                    t.counts['decoded_frames']+=1
                    yield image
            finally:
                close=getattr(iterator,'close',None)
                if close:close()
        return count,decoded()
    recipe._frames=frames
    if t.frame_limit:
        original_centered = recipe.centered_frames
        def centered(*args, **kwargs):
            iterator = original_centered(*args, **kwargs)
            try:
                # Bound producer lookahead too, without changing original
                # source/correction pixels or claiming a shortened movie EOF.
                yield from itertools.islice(iterator, t.frame_limit)
            finally:
                iterator.close()
        recipe.centered_frames = centered
    def analyzed(result,a,kw):
        for key,value in result.stage_durations_ms.items():t.native[key]+=value/1000
        for key,value in result.stage_counts.items():t.counts['recipe_'+key]+=value
        t.counts['retained_result_array_bytes_peak']=max(t.counts['retained_result_array_bytes_peak'],result.array_bytes)
        t.counts['source_retained_in_result_frames']+=int(result.source is not None)
        t.counts['analyzed_frames']+=1
        t.counts['candidate_rois']+=len(result.candidates)
        t.counts['refined_rois']+=len(result.refinements)
        if t.counts['analyzed_frames']%5==0:t.event('frame_analysis',frame=t.counts['analyzed_frames'],refined_rois=t.counts['refined_rois'])
    def inferred(result,a,kw):
        t.counts['ml_handoff_bytes_peak']=max(t.counts['ml_handoff_bytes_peak'],sum(len(v) for v in (kw.get('in_memory_roi_payloads') or {}).values()))
        t.counts['ml_stored_reloads']+=result.get('counts',{}).get('stored_reloads',0)
        t.counts['ml_checkpoints']+=1
        t.event('ml_checkpoint_complete',frame=t.counts['ml_checkpoints'],refined_rois=t.counts['refined_rois'])
        if t.frame_limit and t.counts['ml_checkpoints'] >= t.frame_limit and not t.sample_stop_requested:
            service = a[0]
            prepared = kw.get('prepared_model')
            if prepared is None: raise RuntimeError('Bounded profiling requires the prepared job identity')
            service.context.repository.cancel_jobs(project_id=prepared.project_id,job_ids=[prepared.job_id],reason='Informal benchmark requested frame window completed')
            t.sample_stop_requested = True
            t.event('sample_window_complete',frames=t.counts['ml_checkpoints'])
    t.wrap(recipe,'execute_in_memory_recipe','frame_analysis',analyzed,True)
    t.wrap(recipe,'source_revision','source_revision_verify')
    t.wrap(recipe,'_source_frame','source_frame_store',phase=True)
    t.wrap(recipe,'_stage_products','product_encode_store',phase=True)
    t.wrap(ProcessingRecipeProductRepository,'publish','checkpoint_publish',phase=True)
    t.wrap(RecipeObservationProjectionService,'project_checkpoint','review_projection',phase=True)
    t.wrap(PresetMlEvidenceService,'prepare_job','ml_prepare_model',phase=True)
    t.wrap(PresetMlEvidenceService,'process_checkpoint','ml_checkpoint',inferred,True)
    def warmed(result, _args, _kwargs):
        if isinstance(result,dict):
            t.oracle_warm = {
                key:result.get(key) for key in ('effective_max_batch_size','runtime')
                if key in result
            }
    t.wrap(OracleInferenceClient,'warm_model','oracle_warm_model',warmed)
    def remote(result, _args, _kwargs):
        frames = {}
        for response in result or []:
            frames.setdefault(response.transport_request_id, []).append(response)
        for responses in frames.values():
            t.counts['oracle_transport_requests']+=1
            t.counts['oracle_transport_items']+=len(responses)
            parameters=getattr(responses[0],'batch_parameters',{})
            count=parameters.get('resident_batch_item_count')
            if count is not None:t.resident_batches[str(count)]+=1
            diagnostics=parameters.get('batch_diagnostics') or {}
            fallback_count=diagnostics.get('scalar_compatibility_fallback_count')
            if isinstance(fallback_count,int) and not isinstance(fallback_count,bool):
                t.counts['oracle_scalar_compatibility_fallback_items']+=fallback_count
            for phase,value in (diagnostics.get('phase_timings_ms') or {}).items():
                if phase not in {'prepare','model','evidence'}:continue
                seconds=float(value)/1000; row=t.remote_phases[phase]
                row['calls']+=1; row['wall_seconds']+=seconds; row['max_seconds']=max(row['max_seconds'],seconds)
    t.wrap(OracleInferenceClient,'predict_batch','oracle_predict_http',remote)
    def put(result,a,kw):
        payload=a[1] if len(a)>1 else kw['payload']
        t.counts['blob_put_payload_bytes']+=len(payload.encode() if isinstance(payload,str) else payload)
    def get(result,a,kw):t.counts['blob_get_payload_bytes']+=len(result)
    t.wrap(SkerryKVStore,'put_store','blob_put_http',put)
    t.wrap(SkerryKVStore,'get_store','blob_get_http',get)
    def put_batch(result,a,kw):
        payloads=a[1] if len(a)>1 else kw['payloads']
        t.counts['blob_put_batch_items']+=len(payloads)
        t.counts['blob_put_batch_payload_bytes']+=sum(len(value) for value in payloads)
    t.wrap(SkerryKVStore,'_put_batch','blob_put_batch_http',put_batch)
    # SQL durations are client round-trip spans, not pure PostgreSQL execution.
    original_execute = _OutputCursor.execute
    def counted_execute(cursor, query, *a, **kw):
        statement = str(query)
        operation = statement.lstrip().split(None,1)[0].upper() if statement.strip() else 'UNKNOWN'
        target = re.search(r'\b(?:FROM|INTO|UPDATE)\s+([a-zA-Z_][\w.]+)',statement,re.I)
        key = operation + ':' + (target.group(1).split('.')[-1] if target else 'session')
        started = time.perf_counter()
        try: return original_execute(cursor, query, *a, **kw)
        finally:
            row=t.sql_targets[key]; row['calls']+=1; row['wall_seconds']+=time.perf_counter()-started
    _OutputCursor.execute = counted_execute
    t.wrap(_OutputCursor,'execute','sql_execute_roundtrip')
    t.wrap(_OutputCursor,'executemany','sql_executemany_roundtrip')


def worker(args):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from Pelagia.api.routes import v2_imports,v2_processing_populations
    from Pelagia.domain import PipelineStage
    from Pelagia.services.processing_queue import ProcessingSubmissionService
    from Pelagia.services.processing_populations import ProcessingPopulationService
    from Pelagia.workers.registry import default_handler_registry
    from Pelagia.workers.worker import Worker
    import cv2
    m=json.loads((args.output/'manifest.json').read_text())
    config=CoreConfig.load();config.database.schema_name=m['schema']
    config.oracle.max_items_per_request=int(m['oracle_max_items_per_request'])
    config.oracle.base_url=str(m['oracle_base_url']).rstrip('/')
    config.database.dsn=make_conninfo(config.database.dsn,application_name=m['schema'])
    config.auth.enabled=False;config.auth.dev_project_key=m['project_key']
    config.queue.max_claim_count=1
    cv2.setNumThreads(config.processing.video_ingest.opencv_threads)
    context=AppContext.from_config(config)
    t=Timings(args.output);t.frame_limit=args.frame_limit;instrument(t)
    app=FastAPI();app.state.context=context;app.state.config=config
    app.include_router(v2_imports.router,prefix='/v2');app.include_router(v2_processing_populations.router,prefix='/v2')
    runner=Worker(context,default_handler_registry(),worker_id='avi-informal-benchmark')
    client=TestClient(app)
    (args.output/'ready').touch()
    while not (args.output/'go').exists():time.sleep(.05)
    t.start=time.perf_counter();started=datetime.now(timezone.utc)
    cpu_start=time.process_time()
    try:
        body={'source_path':str(args.input.resolve()),'kind':'video','collections':['informal-benchmark'],**m['source_context']}
        t.event('import_preview')
        with t.span('import_preview'):
            response=client.post('/v2/imports/preview',json=body)
            response.raise_for_status();preview=response.json()
        t.event('import_register')
        with t.span('import_register'):
            response=client.post('/v2/imports',json={**body,'request_id':str(uuid4()),'checksum':preview['checksum']})
            response.raise_for_status();registration=response.json()
        t.event('submit_preset')
        with t.span('submit_preset'):
            response=client.post('/v2/processing-populations',json={'operation':'preset','preset_revision_id':m['preset_revision_id'],'request_id':str(uuid4()),'selection':{'mode':'explicit','asset_ids':[registration['asset_id']]}})
            response.raise_for_status();submission=response.json()
        t.event('dispatch_submission')
        with t.span('dispatch_submission'):
            for _ in range(20):
                ProcessingSubmissionService(context).dispatch(limit=1)
                with context.repository.connect() as cn:
                    jobs=cn.execute(f'SELECT id,status,stage FROM {m["schema"]}.processing_jobs').fetchall()
                if jobs:break
            if not jobs:raise RuntimeError('No production recipe job materialized')
        t.event('worker_execute')
        with t.span('worker_execute'):
            runner.run_once(stages=[PipelineStage.SEGMENT])
        t.event('reconcile')
        with t.span('reconcile'):
            ProcessingSubmissionService(context).dispatch(limit=2)
            status=ProcessingPopulationService(context.repository).status(project_id=m['project_id'],submission_id=str(submission['id']))
        with context.repository.connect() as cn:
            jobs=cn.execute(f'SELECT id,status,stage,created_at,started_at,finished_at,result,error_message FROM {m["schema"]}.processing_jobs').fetchall()
        elapsed=time.perf_counter()-t.start
        execution_status=('succeeded' if all(j['status']=='succeeded' for j in jobs) else 'cancelled' if any(j['status']=='cancelled' for j in jobs) else 'failed')
        if t.sample_stop_requested and t.counts['analyzed_frames']==t.frame_limit and t.counts['ml_checkpoints']==t.frame_limit and execution_status=='cancelled':
            execution_status='sample_completed'
        result={'status':execution_status,'sample_frame_limit':t.frame_limit,
            'sample_stop_requested':t.sample_stop_requested,'sql_targets':dict(t.sql_targets),
            'oracle_remote_phases':dict(t.remote_phases),'oracle_resident_batch_sizes':dict(t.resident_batches),
            'oracle_warm':t.oracle_warm,
            'started_utc':started.isoformat(),'finished_utc':datetime.now(timezone.utc).isoformat(),
            'end_to_end_seconds':elapsed,'registration':registration,'submission':submission,
            'population_status':status,'jobs':jobs,'timings':dict(t.stats),'native_stage_seconds':dict(t.native),
            'counts':dict(t.counts),'worker_peak_rss_bytes':resource.getrusage(resource.RUSAGE_SELF).ru_maxrss*(1 if sys.platform=='darwin' else 1024),
            'worker_end_to_end_cpu_seconds':time.process_time()-cpu_start,
            'worker_cpu_seconds':resource.getrusage(resource.RUSAGE_SELF).ru_utime+resource.getrusage(resource.RUSAGE_SELF).ru_stime}
        dump(args.output/'result.json',result)
        t.event(result['status'],elapsed_seconds=elapsed)
    except BaseException as exc:
        dump(args.output/'result.json',{'status':'error','error':str(exc),'traceback':traceback.format_exc(),'timings':dict(t.stats),'counts':dict(t.counts),'native_stage_seconds':dict(t.native),'end_to_end_seconds':time.perf_counter()-t.start})
        raise
    finally:
        t.events.close();client.close();context.close()


def pg_snapshot(cn,schema):
    cn.execute('SELECT pg_stat_clear_snapshot()')
    db=cn.execute('SELECT * FROM pg_stat_database WHERE datname=current_database()').fetchone()
    wal=cn.execute('SELECT * FROM pg_stat_wal').fetchone()
    relations=cn.execute('''SELECT relname,n_tup_ins,n_tup_upd,n_tup_del,n_dead_tup,seq_scan,seq_tup_read,idx_scan,
        pg_total_relation_size(relid) AS total_bytes FROM pg_stat_user_tables WHERE schemaname=%s''',(schema,)).fetchall()
    io=cn.execute('SELECT * FROM pg_statio_user_tables WHERE schemaname=%s',(schema,)).fetchall()
    cluster_io=cn.execute('SELECT * FROM pg_stat_io').fetchall()
    checkpoint=cn.execute('SELECT * FROM pg_stat_checkpointer').fetchone()
    wal_lsn=cn.execute('SELECT pg_current_wal_lsn()::text AS lsn').fetchone()['lsn']
    return {'database':db,'wal':wal,'relations':relations,'schema_io':io,'cluster_io':cluster_io,'checkpointer':checkpoint,'wal_lsn':wal_lsn}


def process_group(pids, seen):
    total={'cpu_seconds':0.0,'rss_bytes':0,'threads':0,'processes':0}
    for pid in set(pids):
        try:
            p=psutil.Process(pid);key=(pid,p.create_time());cpu=p.cpu_times()
            seen[key]=cpu.user+cpu.system
            total['rss_bytes']+=p.memory_info().rss;total['threads']+=p.num_threads();total['processes']+=1
        except (psutil.Error,OSError):continue
    total['cpu_seconds']=sum(seen.values())
    return total


def supervise(args,m):
    config=CoreConfig.load()
    cn=psycopg.connect(make_conninfo(config.database.dsn,application_name='avi_profile_monitor'),autocommit=True,row_factory=dict_row)
    worker_log=(args.output/'worker.log').open('w')
    worker_command=[sys.executable,str(Path(__file__).resolve()),'--worker','--input',str(args.input),'--output',str(args.output)]
    if args.frame_limit: worker_command.extend(['--frame-limit',str(args.frame_limit)])
    child=subprocess.Popen(worker_command,stdout=worker_log,stderr=subprocess.STDOUT)
    groups={'worker':[child.pid],'postgres':[],'oracle':[],'storage':[]}
    oracle_pids=args.oracle_pids.split(',') if args.oracle_pids else []
    groups['oracle']=[int(x) for x in oracle_pids if x]
    groups['storage']=[p.pid for p in psutil.process_iter(['name']) if p.info['name']=='skerry']
    seen={key:{} for key in groups};previous={}
    raw=(args.output/'samples.jsonl').open('w',buffering=1)
    start=time.monotonic();psutil.cpu_percent()
    baseline_start=None;go_at=None;after=None;before=None
    while True:
        iteration=time.monotonic();now=iteration-start
        try:
            pgparent=psutil.Process(m['postmaster_pid']);groups['postgres']=[pgparent.pid,*[p.pid for p in pgparent.children(recursive=True)]]
        except psutil.Error:pass
        try:groups['worker']=[child.pid,*[p.pid for p in psutil.Process(child.pid).children(recursive=True)]]
        except psutil.Error:groups['worker']=[]
        processes={name:process_group(pids,seen[name]) for name,pids in groups.items()}
        for name,value in processes.items():
            old=previous.get(name)
            value['cpu_percent_one_core']=100*(value['cpu_seconds']-old[1])/(now-old[0]) if old and now>old[0] else None
            previous[name]=(now,value['cpu_seconds'])
        virtual=psutil.virtual_memory();swap=psutil.swap_memory()
        disk=psutil.disk_io_counters()._asdict()
        cn.execute('SELECT pg_stat_clear_snapshot()')
        activity=cn.execute('''SELECT state,wait_event_type,wait_event,count(*) AS sessions
            FROM pg_stat_activity WHERE application_name=%s GROUP BY 1,2,3''',(m['schema'],)).fetchall()
        try:progress=json.loads((args.output/'progress.json').read_text())
        except (OSError,ValueError):progress={}
        row={'sample_seconds':now,'utc':datetime.now(timezone.utc).isoformat(),
            'window':'run' if go_at is not None and after is None else ('tail' if after is not None else 'baseline'),
            'host_cpu_percent':psutil.cpu_percent(),'load_average':os.getloadavg(),
            'memory':{'available':virtual.available,'used':virtual.used,'percent':virtual.percent,'swap_used':swap.used},
            'disk':disk,'processes':processes,'postgres_activity':activity,'progress':progress}
        raw.write(json.dumps(row,default=str)+'\n')
        if (args.output/'ready').exists() and baseline_start is None:baseline_start=iteration
        if baseline_start is not None and go_at is None and iteration-baseline_start>=5:
            before=pg_snapshot(cn,m['schema']);dump(args.output/'postgres-before.json',before)
            go_at=time.monotonic();(args.output/'go').touch()
        if child.poll() is not None and after is None:
            after=iteration
        if after is not None and iteration-after>=3:
            dump(args.output/'postgres-after.json',pg_snapshot(cn,m['schema']))
            break
        if go_at is None and now>120:
            child.terminate();raise RuntimeError('Worker did not become ready; inspect worker.log')
        time.sleep(max(.01,1-(time.monotonic()-iteration)))
    raw.close();cn.close();worker_log.close()
    print(json.dumps({'output':str(args.output),'worker_exit_code':child.returncode,'schema':m['schema']}),flush=True)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input',type=Path,required=True)
    parser.add_argument('--project',default='test1');parser.add_argument('--preset',default='Preset1')
    parser.add_argument('--preset-revision-id',help='Pin both paired trials to one immutable preset revision.')
    parser.add_argument('--output',type=Path,required=True);parser.add_argument('--oracle-pids',default='')
    parser.add_argument('--oracle-max-items',type=int,choices=range(1,1025),default=1024,
        metavar='1..1024',help='In-memory Pelagia request ceiling for this isolated trial.')
    parser.add_argument('--oracle-base-url',default='http://127.0.0.1:8110',
        help='Benchmark-owned Oracle orchestrator origin recorded in the manifest.')
    parser.add_argument('--worker',action='store_true')
    parser.add_argument('--refinement-method',choices=['heuristic_v2','heuristic_v2b'],
        help='Create a method-only preset revision in the isolated benchmark schema; leaves the source preset untouched.')
    parser.add_argument('--frame-limit',type=int,help='Cancel after this many fully ML-completed source frames, retaining original correction support.')
    args=parser.parse_args()
    if args.frame_limit is not None and args.frame_limit < 1: parser.error('--frame-limit must be positive')
    args.output.mkdir(parents=True,exist_ok=True)
    if args.worker:worker(args)
    else:
        if (args.output/'manifest.json').exists():raise ValueError('Output already contains a run; choose a fresh directory')
        m=prepare(args);print(json.dumps({k:m[k] for k in ['schema','revision_number','preset_revision_id','input','input_bytes']}),flush=True)
        supervise(args,m)

if __name__=='__main__':main()
