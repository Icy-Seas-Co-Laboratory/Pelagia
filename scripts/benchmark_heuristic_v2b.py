#!/usr/bin/env python3
"""Paired CPU-only v2/v2b refinement timings on identical original-source inputs.

Preprocessing/segmentation, fixture copies and parity serialization are outside
the refinement timer. No storage, inference, project or preset writes occur.
"""
from __future__ import annotations

import argparse
from copy import deepcopy
import hashlib
import itertools
import json
from pathlib import Path
import statistics
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import cv2
import numpy as np

from Pelagia.processing.detection_refinement import refinement_measurements
from Pelagia.processing.ingest_background import finalize_mean_flatfield_profile, finalize_mean_background
from Pelagia.processing.memory_recipe import InMemoryCorrectionArtifacts, _refine, execute_in_memory_recipe
from Pelagia.services.preset_recipe_execution import _frames, centered_frames


def signature(results):
    values=[]
    for result in results:
        values.append({
            'seed_roi_index':result.candidate_detection.roi_index,
            'roi_sha256':hashlib.sha256(np.ascontiguousarray(result.roi)).hexdigest(),
            'mask_sha256':hashlib.sha256(np.ascontiguousarray(result.refined_mask)).hexdigest(),
            'measurements':refinement_measurements(result),
            'audit':result.metadata.get('heuristic_v2b_audit',result.metadata.get('heuristic_v2_audit')),
        })
    return values


def compare(reference,candidate):
    if len(reference)!=len(candidate):raise AssertionError('Refinement count changed')
    differences={}
    for left,right in zip(reference,candidate,strict=True):
        if {k:v for k,v in left.items() if k!='audit'}!={k:v for k,v in right.items() if k!='audit'}:
            raise AssertionError('Refined masks, images or measurements changed')
        a,b=left['audit'] or {},right['audit'] or {}
        if a.keys()!=b.keys():raise AssertionError('Scientific audit fields changed')
        for key in a:
            if a[key]==b[key]:continue
            if not isinstance(a[key],(int,float)) or not isinstance(b[key],(int,float)):
                raise AssertionError(f'Audit field changed: {key}')
            delta=abs(a[key]-b[key]);differences[key]=max(differences.get(key,0),delta)
            if key=='selected_threshold' or delta>1e-9:
                raise AssertionError(f'Audit field changed beyond numeric tolerance: {key}: {a[key]} vs {b[key]}')
    return differences


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--manifest',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--frames',type=int,default=10)
    parser.add_argument('--repeats',type=int,default=3)
    args=parser.parse_args()
    if args.frames<1 or args.repeats<1:parser.error('Frame/repeat counts must be positive')
    if args.output.exists():raise ValueError('Choose a fresh output file')
    manifest=json.loads(args.manifest.read_text());settings=manifest['settings']
    cv2.setNumThreads(manifest['environment']['video_ingest'].get('opencv_threads',1)
        if isinstance(manifest['environment'].get('video_ingest'),dict) else 1)
    mode=settings['preprocessing']['correction_mode']
    window=settings['preprocessing']['correction_window_size']
    count,frames=_frames(Path(manifest['input']),'video');fixtures=[]
    try:
        for index,image,support,indices in itertools.islice(centered_frames(frames,count,window),args.frames):
            artifacts=InMemoryCorrectionArtifacts()
            if mode=='flatfield_profile':
                axis=0 if manifest['source_context'].get('line_scan_axis')=='y' else 1
                total=np.zeros(image.shape[1-axis],dtype=np.float64)
                for value in support:total+=value.sum(axis=axis,dtype=np.float64)
                artifacts=InMemoryCorrectionArtifacts(flatfield_profile=finalize_mean_flatfield_profile(
                    total,source_value_count=window*image.shape[axis]),flatfield_axis=axis)
            elif mode=='mean_background':
                total=np.zeros(image.shape,dtype=np.float64)
                for value in support:total+=value
                artifacts=InMemoryCorrectionArtifacts(background=finalize_mean_background(
                    total,value_count=window,source_dtype=image.dtype))
            metadata={**manifest['source_context'],'frame_index':index,
                'frame_id':f'benchmark-frame-{index}','run_id':'benchmark-run','asset_id':'benchmark-asset'}
            result=execute_in_memory_recipe(image,settings,source_metadata=metadata,
                correction_artifacts=artifacts,target_stage='segmentation',return_source=False)
            fixtures.append((index,result.candidates,result.preprocessed))
            del result
    finally:frames.close()
    if len(fixtures)!=args.frames:raise ValueError('Source has insufficient frame fixtures')
    methods=['heuristic_v2','heuristic_v2b'];trials=[];references={};max_drift={}
    # Warm native code on the first fixture, identically for both methods.
    for method in methods:
        _,candidates,processed=fixtures[0]
        options={**settings['roi_refinement'],'method':method}
        warm=_refine(deepcopy(candidates),options,processed,crop_active=False)
        del warm
    for repeat in range(args.repeats):
        for method in methods if repeat%2==0 else methods[::-1]:
            elapsed=0.0;roi_count=0
            for index,candidates,processed in fixtures:
                independent=deepcopy(candidates)
                options={**settings['roi_refinement'],'method':method}
                started=time.perf_counter()
                results=_refine(independent,options,processed,crop_active=False)
                elapsed+=time.perf_counter()-started
                candidate=signature(results);roi_count+=len(results)
                if index not in references:references[index]=candidate
                else:
                    for key,value in compare(references[index],candidate).items():
                        max_drift[key]=max(max_drift.get(key,0),value)
                del results,independent,candidate
            row={'repeat':repeat,'method':method,'refinement_seconds':elapsed,'rois':roi_count}
            trials.append(row);print(json.dumps(row),flush=True)
    medians={method:statistics.median(r['refinement_seconds'] for r in trials if r['method']==method) for method in methods}
    report={'frames':args.frames,'repeats':args.repeats,'source':manifest['input'],
        'source_preset_revision_id':manifest['preset_revision_id'],'settings':settings,
        'methodology':'CPU-only paired refinement, warmed first frame, alternating method order; preprocessing/segmentation, fixture copies and parity serialization excluded from timer; no cProfile.',
        'trials':trials,'median_refinement_seconds':medians,
        'median_speedup':medians['heuristic_v2']/medians['heuristic_v2b'],
        'parity':{'all_masks_images_measurements_exact':True,'selected_thresholds_exact':True,'audit_max_absolute_drift':max_drift},
        'implementation_sha256':{name:hashlib.sha256(Path(name).read_bytes()).hexdigest() for name in [
            'Pelagia/processing/heuristic_refinement_v2.py','Pelagia/processing/heuristic_refinement_v2b.py',
            'Pelagia/processing/detection_refinement.py','Pelagia/processing/memory_recipe.py',
            'scripts/benchmark_heuristic_v2b.py']}}
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(report,indent=2)+'\n')
    print(json.dumps({'medians':medians,'speedup':report['median_speedup'],'parity':report['parity']},indent=2))


if __name__=='__main__':main()
