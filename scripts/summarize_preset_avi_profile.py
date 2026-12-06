#!/usr/bin/env python3
"""Summarize benchmark_preset_avi JSONL samples without changing run data."""
from __future__ import annotations
import argparse
from collections import Counter,defaultdict
import csv
from decimal import Decimal, InvalidOperation
import json
import math
from pathlib import Path
import statistics


def percentile(values, fraction):
    values=sorted(values)
    return values[max(0,math.ceil(fraction*len(values))-1)] if values else None


def distribution(values):
    values=[v for v in values if v is not None]
    return {'mean':statistics.mean(values),'p50':statistics.median(values),'p95':percentile(values,.95),'max':max(values)} if values else {}


def numeric_delta(before,after):
    result={}
    for key,value in after.items():
        if isinstance(value,bool) or isinstance(before.get(key),bool):continue
        try:
            old,new=Decimal(str(before[key])),Decimal(str(value))
        except (KeyError,InvalidOperation,ValueError):continue
        if not old.is_finite() or not new.is_finite():continue
        delta=new-old
        result[key]=int(delta) if delta==delta.to_integral_value() else float(delta)
    return result


def summarize(folder):
    manifest=json.loads((folder/'manifest.json').read_text())
    result=json.loads((folder/'result.json').read_text())
    samples=[json.loads(line) for line in (folder/'samples.jsonl').read_text().splitlines()]
    events=[json.loads(line) for line in (folder/'events.jsonl').read_text().splitlines()]
    started=result.get('started_utc')
    from datetime import datetime
    start=datetime.fromisoformat(started).timestamp() if started else None
    end=start+result['end_to_end_seconds'] if start else None
    ready=(folder/'ready').stat().st_mtime
    rows=[]
    for previous,sample in zip(samples,samples[1:]):
        dt=sample['sample_seconds']-previous['sample_seconds']
        epoch=datetime.fromisoformat(sample['utc']).timestamp()
        row={'elapsed_seconds':epoch-start if start else sample['sample_seconds'],
            'interval_start_elapsed_seconds':datetime.fromisoformat(previous['utc']).timestamp()-start if start else previous['sample_seconds'],
            'window':('setup' if epoch<ready else 'baseline' if start is not None and epoch<start else 'run' if end is not None and epoch<=end else 'tail'),
            'host_cpu_percent':sample['host_cpu_percent'],
            'host_memory_used_gib':sample['memory']['used']/2**30,
            'host_available_gib':sample['memory']['available']/2**30,
            'host_swap_gib':sample['memory']['swap_used']/2**30,
            'disk_read_mib_s':(sample['disk']['read_bytes']-previous['disk']['read_bytes'])/dt/2**20,
            'disk_write_mib_s':(sample['disk']['write_bytes']-previous['disk']['write_bytes'])/dt/2**20,
            'disk_read_iops':(sample['disk']['read_count']-previous['disk']['read_count'])/dt,
            'disk_write_iops':(sample['disk']['write_count']-previous['disk']['write_count'])/dt,
            'phase':sample['progress'].get('phase','starting'),
            'pg_active_sessions':sum(a['sessions'] for a in sample['postgres_activity'] if a['state']=='active')}
        for group,data in sample['processes'].items():
            row[group+'_cpu_percent']=data['cpu_percent_one_core']
            row[group+'_rss_mib']=data['rss_bytes']/2**20
            row[group+'_threads']=data['threads']
        rows.append(row)
    live=[row for row in rows if row['window']=='run' and row['interval_start_elapsed_seconds']>=0 and row['elapsed_seconds']<=result['end_to_end_seconds']]
    baseline=[row for row in rows if row['window']=='baseline']
    numeric=[key for key,value in live[0].items() if isinstance(value,(int,float))] if live else []
    resources={key:distribution([row[key] for row in live]) for key in numeric if key not in {'elapsed_seconds','interval_start_elapsed_seconds'}}
    base={key:distribution([row[key] for row in baseline]) for key in numeric if key not in {'elapsed_seconds','interval_start_elapsed_seconds'}}
    before=json.loads((folder/'postgres-before.json').read_text());after=json.loads((folder/'postgres-after.json').read_text())
    dbdelta=numeric_delta(before['database'],after['database'])
    waldelta=numeric_delta(before['wal'],after['wal'])
    checkpointer_delta=numeric_delta(before.get('checkpointer',{}),after.get('checkpointer',{}))
    def lsn_bytes(value):
        high,low=value.split('/')
        return (int(high,16)<<32)+int(low,16)
    wal_lsn_bytes=(lsn_bytes(after['wal_lsn'])-lsn_bytes(before['wal_lsn'])
        if before.get('wal_lsn') and after.get('wal_lsn') else None)
    tables=[]
    prior={row['relname']:row for row in before['relations']}
    for table in after['relations']:
        delta=numeric_delta(prior.get(table['relname'],{}),table)
        if any(delta.values()):tables.append({'table':table['relname'],**delta})
    iokeys=['heap_blks_read','heap_blks_hit','idx_blks_read','idx_blks_hit','toast_blks_read','toast_blks_hit','tidx_blks_read','tidx_blks_hit']
    schema_io={key:sum(r.get(key) or 0 for r in after['schema_io'])-sum(r.get(key) or 0 for r in before['schema_io']) for key in iokeys}
    frames=[event for event in events if event['phase']=='ml_checkpoint_complete']
    frame_intervals=[b['elapsed_seconds']-a['elapsed_seconds'] for a,b in zip(frames,frames[1:])]
    active=Counter()
    for sample in samples:
        if start is not None and start<=datetime.fromisoformat(sample['utc']).timestamp()<=end:
            for activity in sample['postgres_activity']:
                active[str((activity['state'],activity['wait_event_type'],activity['wait_event']))]+=activity['sessions']
    # Use explicit wall-time boundaries; no sum of overlapping instrumentation spans.
    begins={event['phase']:event['elapsed_seconds'] for event in events if event['phase'] in ['import_preview','import_register','submit_preset','dispatch_submission','worker_execute','reconcile']}
    run_samples=[s for s in samples if s['window']=='run']
    near_before=[s for s in samples if start and datetime.fromisoformat(s['utc']).timestamp()<=start]
    near_after=[s for s in samples if end and datetime.fromisoformat(s['utc']).timestamp()>=end]
    first=near_before[-1] if near_before else run_samples[0]
    last=near_after[0] if near_after else run_samples[-1]
    diskdelta=numeric_delta(first['disk'],last['disk'])
    cpu_totals={g:last['processes'][g]['cpu_seconds']-first['processes'][g]['cpu_seconds'] for g in first['processes']}
    summary={'manifest':manifest,'status':('cancelled_by_user' if (folder/'stop-request.json').exists() else result['status']),'started_utc':result.get('started_utc'),'finished_utc':result.get('finished_utc'),
        'end_to_end_seconds':result['end_to_end_seconds'],'counts':result.get('counts'),'sample_frame_limit':result.get('sample_frame_limit'),'sql_targets':result.get('sql_targets'),'oracle_remote_phases':result.get('oracle_remote_phases'),'oracle_resident_batch_sizes':result.get('oracle_resident_batch_sizes'),'oracle_warm':result.get('oracle_warm'),
        'timings':result.get('timings'),'native_stage_seconds':result.get('native_stage_seconds'),
        'resources':resources,'baseline_resources':base,'sample_count':len(live),
        'sample_boundary_cpu_seconds':cpu_totals,'profiler_event_count':len(events),
        'worker_peak_rss_bytes':result.get('worker_peak_rss_bytes'),
        'frame_interval_seconds_excluding_first':distribution(frame_intervals),
        'postgres':{'database_delta_shared':dbdelta,'wal_delta_cluster_shared':waldelta,
            'checkpointer_delta_cluster_shared':checkpointer_delta,'wal_lsn_bytes_cluster_shared':wal_lsn_bytes,
            'schema_table_deltas':sorted(tables,key=lambda r:r.get('total_bytes',0),reverse=True),
            'schema_buffer_accesses':schema_io,'sampled_session_states':dict(active)},
        'host_disk_delta_including_boundary_samples':diskdelta,'phase_starts':begins,
        'notes':[('Requested frame window completed via controlled cancellation.' if result['status']=='sample_completed' else 'Partial run stopped by user.') + ' No cache flush or instrumentation-overhead correction. JSONL and throttled progress writes are included in E2E.',
            'CPU process-group percentages: 100% equals one fully used logical CPU; host CPU is normalized across all CPUs.',
            'Postgres CPU and database/WAL counters include other work on the same server. Monitor increments database counters. PG snapshots extend to approximately 3 seconds after worker exit.',
            'Postgres RSS is a sum with repeated shared pages, not unique physical memory.',
            'Host disk counters cover all processes/devices and OS caching; they are not attributed physical writes for this asset.',
            'Nested spans overlap. SQL execute timing includes the call round trip, excludes fetch/commit, and is not server-only execution time.',
            'CPU production and ML can overlap; remote phase timings are per resident batch, not additive to worker wall time. Array/handoff byte counters describe retained arrays/payloads, not total RSS.',
            'Per-process I/O bytes and GPU utilization were not collected by this unprivileged macOS sampler. Static service PID lists can miss subprocesses/restarts.',
            'Cold model startup inside the first inference is included; service startup and schema setup are outside E2E. CPU/RSS sample maxima may miss sub-second peaks; process-lifetime peak RSS includes setup. CPU and disk boundary totals have about one-second uncertainty.']}
    (folder/'summary.json').write_text(json.dumps(summary,indent=2,default=str))
    with (folder/'samples.csv').open('w') as f:
        writer=csv.DictWriter(f,fieldnames=list(rows[0]));writer.writeheader();writer.writerows(rows)
    return summary,rows


def plots(folder,rows):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    live=[r for r in rows if r['window']=='run']
    x=[r['elapsed_seconds']/60 for r in live]
    fig,axes=plt.subplots(4,1,figsize=(12,11),sharex=True,layout='constrained')
    for group,color in [('worker','#007f91'),('oracle','#b15a00'),('postgres','#6366a8'),('storage','#3a8d42')]:
        axes[0].plot(x,[r[group+'_cpu_percent'] for r in live],label=group,color=color,lw=.8)
        axes[1].plot(x,[r[group+'_rss_mib']/1024 for r in live],label=group,color=color,lw=.8)
    axes[0].set_ylabel('CPU %\n100% = one logical CPU');axes[0].legend(ncol=4,loc='upper right')
    axes[1].set_ylabel('RSS sum (GiB)\nPG shared pages repeated')
    axes[2].plot(x,[r['disk_read_mib_s'] for r in live],label='read',color='#007f91',lw=.8)
    axes[2].plot(x,[r['disk_write_mib_s'] for r in live],label='write',color='#b15a00',lw=.8)
    axes[2].set_ylabel('Whole-host disk MiB/s');axes[2].legend(loc='upper right')
    axes[3].plot(x,[r['pg_active_sessions'] for r in live],label='benchmark active PG sessions',color='#6366a8',lw=.8)
    axes[3].set_ylabel('Active PG sessions');axes[3].set_xlabel('Minutes from import preview')
    for ax in axes:ax.grid(alpha=.2);ax.set_ylim(bottom=0)
    axes[2].set_yscale('symlog',linthresh=1)
    axes[2].set_ylabel('Host disk MiB/s\nlogarithmic above 1 MiB/s')
    manifest=json.loads((folder/'manifest.json').read_text())
    fig.suptitle(f"AVI sample · {manifest['preset_name']} revision {manifest['revision_number']} · one worker\nShared PostgreSQL/storage; Oracle inference; one-second samples")
    fig.savefig(folder/'resources.png',dpi=160);fig.savefig(folder/'resources.svg');plt.close(fig)


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('folder',type=Path);parser.add_argument('--plots',action='store_true')
    args=parser.parse_args();summary,rows=summarize(args.folder)
    if args.plots:plots(args.folder,rows)
    print(json.dumps({key:summary[key] for key in ['status','end_to_end_seconds','counts','native_stage_seconds','sample_count']},indent=2))

if __name__=='__main__':main()
