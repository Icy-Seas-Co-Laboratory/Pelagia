#!/usr/bin/env python3
"""Read-only scientific parity check for two isolated AVI benchmark schemas."""
from __future__ import annotations
import argparse,json,math,sys
from copy import deepcopy
from collections import Counter
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import psycopg
from psycopg import sql
from psycopg.rows import dict_row
from Pelagia.config import CoreConfig


def snapshot(connection,manifest,limit):
    schema=sql.Identifier(manifest['schema'])
    product_source = sql.Identifier(manifest['schema'], "processing_recipe_logical_products")
    view_exists = connection.execute(
        "SELECT to_regclass(%s) IS NOT NULL AS present",
        (product_source.as_string(connection),),
    ).fetchone()["present"]
    if not view_exists:
        product_source = sql.Identifier(manifest['schema'], "processing_recipe_products")
    def read(statement):
        return connection.execute(sql.SQL(statement).format(s=schema, products=product_source),(limit,)).fetchall()
    products=read("""SELECT c.unit_key,p.product_key,p.descriptor
        FROM {products} p JOIN {s}.processing_recipe_checkpoints c ON c.id=p.checkpoint_id
        WHERE (c.result_metadata->'execution_input'->>'frame_index')::int < %s""")
    measurements=read("""SELECT c.unit_key,r.roi_index,r.bbox_x,r.bbox_y,r.bbox_w,r.bbox_h,
        r.crop_bbox_x,r.crop_bbox_y,r.crop_bbox_w,r.crop_bbox_h,r.area,r.perimeter,
        r.major_axis_length,r.minor_axis_length,r.major_axis_direction_degrees,r.mean_gray_value,r.min_gray_value,r.refinement_method
        FROM {s}.versioned_refined_rois r JOIN {s}.processing_recipe_checkpoints c
          ON c.id::text=r.metadata->>'recipe_checkpoint_id'
        WHERE (c.result_metadata->'execution_input'->>'frame_index')::int < %s""")
    evidence=read("""SELECT c.unit_key,r.roi_index,e.predicted_class_index,e.prototype_class_index,
        e.confidence,e.probabilities,e.evidence_packet,
        e.oracle_result->>'input_sha256' AS input_sha256
        FROM {s}.classification_evidence e JOIN {s}.versioned_refined_rois r ON r.id=e.versioned_observation_id
        JOIN {s}.processing_recipe_checkpoints c ON c.id::text=r.metadata->>'recipe_checkpoint_id'
        WHERE (c.result_metadata->'execution_input'->>'frame_index')::int < %s""")
    batches=connection.execute(sql.SQL("SELECT count(*) AS requests,coalesce(sum(item_count),0) AS items FROM (SELECT count(*) AS item_count FROM {s}.classification_inference_batch_items GROUP BY batch_id) counts").format(s=schema)).fetchone()
    audits=read("""SELECT c.unit_key,p.product_key,
        coalesce(p.metadata->'refinement_metadata'->'heuristic_v2b_audit',
                 p.metadata->'refinement_metadata'->'heuristic_v2_audit') AS audit
        FROM {products} p JOIN {s}.processing_recipe_checkpoints c ON c.id=p.checkpoint_id
        WHERE (c.result_metadata->'execution_input'->>'frame_index')::int < %s
          AND p.product_key LIKE 'refined/%%/image'""")
    return {'products':{(r['unit_key'],r['product_key']):r['descriptor'] for r in products},
            'measurements':{(r['unit_key'],r['roi_index']):r for r in measurements},
            'evidence':{(r['unit_key'],r['roi_index']):r for r in evidence},'batches':dict(batches),
            'audits':{(r['unit_key'],r['product_key']):r['audit'] for r in audits}}


def compare(connection,baseline,candidate,frames):
    left=snapshot(connection,baseline,frames);right=snapshot(connection,candidate,frames)
    report={'frames':frames,'same_preset_hash':baseline['config_hash']==candidate['config_hash'],
        'same_preset_revision':baseline['preset_revision_id']==candidate['preset_revision_id'],
        'baseline_counts':{k:len(left[k]) for k in ('products','measurements','evidence')},
        'candidate_counts':{k:len(right[k]) for k in ('products','measurements','evidence')},
        'candidate_batches':right['batches']}
    for kind in ('products','measurements'):
        common=left[kind].keys() & right[kind].keys()
        report[kind]={'missing':len(left[kind].keys()-right[kind].keys()),'extra':len(right[kind].keys()-left[kind].keys()),
            'different':sum(left[kind][key]!=right[kind][key] for key in common),'compared':len(common)}
    a_settings,b_settings=deepcopy(baseline['settings']),deepcopy(candidate['settings'])
    report['refinement_methods']=[value.get('roi_refinement',{}).pop('method',None) for value in (a_settings,b_settings)]
    report['same_settings_except_refinement_method']=a_settings==b_settings
    common_measurements=left['measurements'].keys() & right['measurements'].keys()
    report['measurement_values']={'compared':len(common_measurements),'different':sum(
        {k:v for k,v in left['measurements'][key].items() if k!='refinement_method'} !=
        {k:v for k,v in right['measurements'][key].items() if k!='refinement_method'}
        for key in common_measurements)}
    report['measurement_method_transitions']=dict(Counter(
        str(left['measurements'][key]['refinement_method'])+' -> '+str(right['measurements'][key]['refinement_method'])
        for key in common_measurements))
    common_audits=left['audits'].keys() & right['audits'].keys()
    audit_fields={}
    for key in common_audits:
        a,b=left['audits'][key] or {},right['audits'][key] or {}
        for field in a.keys() | b.keys():
            if a.get(field)==b.get(field):continue
            row=audit_fields.setdefault(field,{'different':0,'max_absolute_difference':0.0})
            row['different']+=1
            if isinstance(a.get(field),(int,float)) and isinstance(b.get(field),(int,float)):
                row['max_absolute_difference']=max(row['max_absolute_difference'],abs(a[field]-b[field]))
    report['refinement_audits']={'compared':len(common_audits),
        'missing':len(left['audits'].keys()-right['audits'].keys()),
        'extra':len(right['audits'].keys()-left['audits'].keys()),'field_differences':audit_fields}
    common=left['evidence'].keys() & right['evidence'].keys()
    numeric_differences=[]
    probability_class_sets_different=0
    prototype_similarity_differences=[]
    knn_order_differences=0
    knn_label_summary_differences=0
    knn_similarity_differences=[]
    knn_weighted_support_differences=[]
    knn_margin_differences=[]
    for key in common:
        a,b=left['evidence'][key],right['evidence'][key]
        pa={str(v.get('class_index')):v.get('probability',v.get('score')) for v in a['probabilities']}
        pb={str(v.get('class_index')):v.get('probability',v.get('score')) for v in b['probabilities']}
        probability_class_sets_different += pa.keys()!=pb.keys()
        prototype_a=((a['evidence_packet'].get('evidence') or {}).get('prototype') or {}).get('nearest_similarity')
        prototype_b=((b['evidence_packet'].get('evidence') or {}).get('prototype') or {}).get('nearest_similarity')
        if isinstance(prototype_a,(int,float)) and isinstance(prototype_b,(int,float)):
            prototype_similarity_differences.append(abs(prototype_a-prototype_b))
        ka=(a['evidence_packet'].get('evidence') or {}).get('knn') or {}
        kb=(b['evidence_packet'].get('evidence') or {}).get('knn') or {}
        na,nb=ka.get('neighbors',[]),kb.get('neighbors',[])
        knn_order_differences += [(v.get('uuid'),v.get('label')) for v in na] != [(v.get('uuid'),v.get('label')) for v in nb]
        knn_label_summary_differences += any(ka.get(field)!=kb.get(field) for field in
            ('k_used','k_requested','metric','nearest_neighbor_uuid','label_counts','strongest_label','label_agreement'))
        sa={v.get('uuid'):v.get('similarity') for v in na}
        sb={v.get('uuid'):v.get('similarity') for v in nb}
        for neighbor in sa.keys() & sb.keys():
            if isinstance(sa[neighbor],(int,float)) and isinstance(sb[neighbor],(int,float)):
                knn_similarity_differences.append(abs(sa[neighbor]-sb[neighbor]))
        wa,wb=ka.get('weighted_label_support') or {},kb.get('weighted_label_support') or {}
        for label in wa.keys() | wb.keys():
            knn_weighted_support_differences.append(abs(float(wa.get(label,0))-float(wb.get(label,0))))
        ma,mb=ka.get('label_support_margin'),kb.get('label_support_margin')
        if isinstance(ma,(int,float)) and isinstance(mb,(int,float)):
            knn_margin_differences.append(abs(ma-mb))
        for label in pa.keys() & pb.keys():
            if isinstance(pa[label],(int,float)) and isinstance(pb[label],(int,float)):
                numeric_differences.append(abs(pa[label]-pb[label]))
    report['evidence']={'compared':len(common),'baseline_missing':len(right['evidence'].keys()-left['evidence'].keys()),
        'candidate_missing':len(left['evidence'].keys()-right['evidence'].keys()),
        **{field+'_different':sum(left['evidence'][key][field]!=right['evidence'][key][field] for key in common)
           for field in ('input_sha256','predicted_class_index','prototype_class_index')},
        'class_probability_sets_different':probability_class_sets_different,
        'knn_ordered_neighbors_different':knn_order_differences,
        'knn_label_summary_different':knn_label_summary_differences,
        'max_knn_similarity_absolute_difference':max(knn_similarity_differences,default=0.0),
        'max_knn_weighted_support_absolute_difference':max(knn_weighted_support_differences,default=0.0),
        'max_knn_label_support_margin_absolute_difference':max(knn_margin_differences,default=0.0),
        'max_probability_absolute_difference':max(numeric_differences,default=0.0),
        'max_prototype_similarity_absolute_difference':max(prototype_similarity_differences,default=0.0)}
    return report


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('baseline',type=Path);parser.add_argument('candidate',type=Path)
    parser.add_argument('--frames',type=int,required=True);parser.add_argument('--output',type=Path)
    args=parser.parse_args()
    baseline=json.loads((args.baseline/'manifest.json').read_text());candidate=json.loads((args.candidate/'manifest.json').read_text())
    with psycopg.connect(CoreConfig.load().database.dsn,autocommit=True,row_factory=dict_row) as connection:
        connection.execute('SET default_transaction_read_only=on')
        report=compare(connection,baseline,candidate,args.frames)
    encoded=json.dumps(report,indent=2,default=str)
    if args.output:args.output.write_text(encoded+'\n')
    print(encoded)

if __name__=='__main__':main()
