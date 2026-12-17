from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import uuid
from pathlib import Path

import cv2
import numpy as np
import pytest
from oracle_data_contracts.datasets import initialize_database
from oracle_data_contracts.datasets.repository import SQLiteDatasetRepository

from Pelagia.config import CoreConfig
from Pelagia.domain import PipelineStage
from Pelagia.services.context import AppContext
from Pelagia.services.roi_interchange import (
    RoiInterchangeError, _export_payload, _export_rows_with_payloads, _source_export_references,
    export_training_dataset, import_roi_dataset,
)
from Pelagia.storage.postgres import PostgresRepository
from Pelagia.storage.refinement_generations import RefinementGenerationRepository
from Pelagia.storage.roi_interchange import RoiInterchangeRepository
from Pelagia.storage.scientific_selections import ScientificSelectionRepository
from Pelagia.storage.skerrykv import SkerryKVStore
from Pelagia.workers.registry import default_handler_registry
from Pelagia.workers.worker import Worker
from Pelagia.workers.stages import registry_transfer


def test_export_prefetch_preserves_order_and_bounds_payload_groups(monkeypatch):
    store = SkerryKVStore("http://skerry.test", batch_max_items=3, batch_max_bytes=5)
    payloads = {"a": b"aa", "b": b"bb", "c": b"ccc", "d": b"unknown"}
    batches = []
    single_reads = []

    def get_many(objects):
        requests = dict(objects)
        batches.append(requests)
        return iter(payloads[key] for key in requests)

    def get_one(key):
        single_reads.append(key)
        return payloads[key]

    monkeypatch.setattr(store, "get_many", get_many)
    monkeypatch.setattr(store, "get_store", get_one)
    source = iter([
        {"payload_ref": key, "payload_bytes": size}
        for key, size in (("a", 2), ("a", 2), ("b", 2), ("c", 3), ("d", None))
    ])
    rows = _export_rows_with_payloads(source, store, _source_export_references, None)
    assert [_export_payload(store, prefetched, row["payload_ref"]) for row, prefetched in rows] == [
        b"aa", b"aa", b"bb", b"ccc", b"unknown",
    ]
    assert batches == [{"a": 2, "b": 2}, {"c": 3}]
    assert single_reads == ["d"]


class _MemoryStore:
    def __init__(self): self.payloads: dict[str,bytes]={}
    def put_store(self,payload):
        value=bytes(payload); key=hashlib.sha256(value).hexdigest(); self.payloads[key]=value; return key
    def get_store(self,key): return self.payloads[key]


@pytest.fixture()
def roi_repository(tmp_path: Path):
    config=CoreConfig(); config.database.dsn=os.getenv("PELAGIA_TEST_DATABASE_DSN","postgresql://postgres:postgres@localhost:5432/pelagia")
    config.database.schema_name=f"pelagia_roi_interchange_{uuid.uuid4().hex}"; config.logging.log_path=tmp_path/"output"
    repository=PostgresRepository(config); repository.hot_store=_MemoryStore()
    try:
        with repository.connect() as connection, connection.cursor() as cursor: cursor.execute("SELECT 1")
        repository.initialize_schema()
    except Exception as exc:
        pytest.skip(f"PostgreSQL test database unavailable: {exc}")
    try: yield repository
    finally:
        with repository.connect() as connection, connection.cursor() as cursor: cursor.execute(f"DROP SCHEMA IF EXISTS {repository.schema} CASCADE"); connection.commit()
        repository.close()


def _source(path: Path, *, item_count: int = 1) -> bytes:
    first_payload=b""
    with sqlite3.connect(path) as connection:
        initialize_database(connection,"classification",name="roundtrip")
        dataset=SQLiteDatasetRepository(connection)
        label=dataset.add_classification_label(class_index=0,name="copepod",metadata={"future_label_field":"kept"})
        for index in range(item_count):
            image=np.arange(42,dtype=np.uint8).reshape(6,7)+index; ok,encoded=cv2.imencode(".png",image); assert ok
            if index == 0: first_payload=encoded.tobytes()
            asset=dataset.add_asset(encoded.tobytes(),encoding="png",media_type="image/png",shape=image.shape,dtype=image.dtype.str,original_filename=f"source-roi-{index}.png",metadata={"future_image_field":{"kept":True},"item_sentinel":f"asset-{index}"})
            item=dataset.add_item(source_key=f"external-item-{index}",metadata={"future_item_field":[index]},image_shape=image.shape)
            dataset.add_classification_item(item_id=item,image_asset_id=asset.asset_id,label_id=label,annotator="scientist",metadata={"confidence_origin":"human"})
        connection.commit()
    return first_payload


def _operation(repository,project_id: str,source: Path) -> str:
    identifier=str(uuid.uuid4())
    with repository.connect() as connection, connection.cursor() as cursor:
        cursor.execute(f"""INSERT INTO {repository.schema}.roi_interchange_imports
            (id,project_id,request_id,request_digest,requested_by_username,source_path,mask_policy)
            VALUES (%s,%s,%s,%s,'tester',%s,'preserve')""",(identifier,project_id,uuid.uuid4(),hashlib.sha256(identifier.encode()).hexdigest(),str(source)))
        connection.commit()
    return identifier


def test_oracle_export_reimports_without_fabricated_lineage_or_cross_project_ids(
    roi_repository, tmp_path: Path,
) -> None:
    source=tmp_path/"source.sqlite"; original_payload=_source(source); source_digest=hashlib.sha256(source.read_bytes()).hexdigest()
    first=roi_repository.create_project(f"roi-first-{uuid.uuid4().hex}"); first_import=_operation(roi_repository,str(first["id"]),source)
    report=import_roi_dataset(roi_repository,source,project_id=str(first["id"]),import_id=first_import,collection_name="Imported training",actor_user_id=None,actor_username="tester",duplicate_policy="reject",mask_policy="preserve",mask_preset_revision_id=None,expected_source_sha256=source_digest)
    assert report["imported_count"]==1
    with roi_repository.connect() as connection, connection.cursor() as cursor:
        cursor.execute(f"SELECT * FROM {roi_repository.schema}.versioned_refined_rois WHERE project_id=%s",(first["id"],)); observation=cursor.fetchone()
        assert observation["asset_id"] is observation["frame_id"] is observation["acquisition_run_id"] is None
        # Oracle's add_item recorded a crop-pixel extent. It is retained as
        # supplied geometry, not promoted to acquisition-frame lineage.
        assert (observation["bbox_x"],observation["bbox_y"],observation["bbox_w"],observation["bbox_h"]) == (0,0,7,6)
        assert observation["metadata"]["origin_kind"]=="imported_roi"
        assert all(observation[key] is None for key in (
            "area","perimeter","major_axis_length","minor_axis_length",
            "centroid_x","centroid_y","mean_gray_value",
        ))
        assert bytes(roi_repository.hot_store.get_store(observation["roi_payload_ref"]))==original_payload
        cursor.execute(f"SELECT * FROM {roi_repository.schema}.roi_label_annotations WHERE project_id=%s AND versioned_observation_id=%s AND is_current",(first["id"],observation["id"])); annotation=cursor.fetchone()
        cursor.execute(f"""UPDATE {roi_repository.schema}.versioned_refined_rois SET
            roi_index=17,area=19.5,perimeter=22.25,major_axis_length=8.5,minor_axis_length=3.25,
            centroid_x=3.5,centroid_y=2.75,major_axis_center_x=3.25,major_axis_center_y=2.5,
            major_axis_orientation_degrees=41.0,major_axis_direction_degrees=221.0,
            min_gray_value=3,mean_gray_value=20.5,refinement_method='source-watershed-v3'
            WHERE id=%s AND project_id=%s RETURNING *""",(observation["id"],first["id"])); observation=cursor.fetchone()
        connection.commit()
    selection=ScientificSelectionRepository(roi_repository).freeze_observations(
        project_id=str(first["id"]),owner_user_id=None,request_id=uuid.uuid4(),scope={},
        observation_ids=[str(observation["id"])],
    )
    selection_id=str(selection["id"])
    with roi_repository.connect() as connection, connection.cursor() as cursor:
        export_id=str(uuid.uuid4()); cursor.execute(f"""INSERT INTO {roi_repository.schema}.roi_interchange_exports
            (id,project_id,request_id,request_digest,selection_id,task,name)
            VALUES (%s,%s,%s,%s,%s,'classification','roundtrip')""",(export_id,first["id"],uuid.uuid4(),hashlib.sha256(export_id.encode()).hexdigest(),selection_id)); connection.commit()
    destination=tmp_path/"training-export.sqlite"
    exported=export_training_dataset(roi_repository,destination,project_id=str(first["id"]),export_id=export_id,selection_id=selection_id,task="classification",name="roundtrip",require_verified=False)
    assert exported["item_count"]==1
    with sqlite3.connect(destination) as archive:
        coordinate_space,bbox_x,bbox_y,bbox_w,bbox_h=archive.execute(
            "SELECT coordinate_space,bbox_x,bbox_y,bbox_w,bbox_h FROM item_geometry"
        ).fetchone()
        assert (coordinate_space,bbox_x,bbox_y,bbox_w,bbox_h)==("image_pixels",0,0,7,6)

    second=roi_repository.create_project(f"roi-second-{uuid.uuid4().hex}"); second_import=_operation(roi_repository,str(second["id"]),destination)
    second_report=import_roi_dataset(roi_repository,destination,project_id=str(second["id"]),import_id=second_import,collection_name="Reimported",actor_user_id=None,actor_username="tester",duplicate_policy="reject",mask_policy="preserve",mask_preset_revision_id=None,expected_source_sha256=hashlib.sha256(destination.read_bytes()).hexdigest())
    assert second_report["imported_count"]==1
    with roi_repository.connect() as connection, connection.cursor() as cursor:
        cursor.execute(f"SELECT * FROM {roi_repository.schema}.versioned_refined_rois WHERE project_id=%s",(second["id"],)); restored=cursor.fetchone()
        assert restored["id"] != observation["id"]
        assert restored["metadata"]["source_pelagia_extension"]["source_observation_id"]==str(observation["id"])
        assert bytes(roi_repository.hot_store.get_store(restored["roi_payload_ref"]))==original_payload
        assert restored["roi_index"]==17
        assert restored["area"]==19.5
        assert restored["perimeter"]==22.25
        assert restored["major_axis_length"]==8.5
        assert restored["minor_axis_length"]==3.25
        assert restored["mean_gray_value"]==20.5
        assert restored["refinement_method"]=="imported"
        assert restored["metadata"]["source_refinement_method"]=="source-watershed-v3"
        assert restored["metadata"]["coordinate_space"]=="imported_image_pixels"
        assert restored["metadata"]["oracle_image_geometry"]["coordinate_space"]=="image_pixels"
        cursor.execute(f"SELECT count(*) AS count FROM {roi_repository.schema}.versioned_refined_rois WHERE project_id=%s AND id=%s",(first["id"],restored["id"])); assert cursor.fetchone()["count"]==0
    queried=RefinementGenerationRepository(roi_repository).get_output(restored["id"],project_id=second["id"])
    assert queried is not None
    assert (queried["area"],queried["perimeter"],queried["major_axis_length"],queried["mean_gray_value"])==(19.5,22.25,8.5,20.5)
    mutated=tmp_path/"mutated.sqlite"; shutil.copyfile(destination,mutated)
    with sqlite3.connect(mutated) as connection:
        connection.execute("UPDATE classification_annotations SET notes='edited outside extension' WHERE is_current=1"); connection.commit()
    third=roi_repository.create_project(f"roi-third-{uuid.uuid4().hex}"); third_import=_operation(roi_repository,str(third["id"]),mutated)
    with pytest.raises(RoiInterchangeError,match="diverge"):
        import_roi_dataset(roi_repository,mutated,project_id=str(third["id"]),import_id=third_import,collection_name="Mutated",actor_user_id=None,actor_username="tester",duplicate_policy="reject",mask_policy="preserve",mask_preset_revision_id=None,expected_source_sha256=hashlib.sha256(mutated.read_bytes()).hexdigest())


def test_frozen_history_uses_database_visibility_not_scientific_time(
    roi_repository, tmp_path: Path,
) -> None:
    source=tmp_path/"history.sqlite"; _source(source)
    project=roi_repository.create_project(f"roi-history-{uuid.uuid4().hex}")
    import_id=_operation(roi_repository,str(project["id"]),source)
    import_roi_dataset(
        roi_repository,source,project_id=str(project["id"]),import_id=import_id,
        collection_name="History",actor_user_id=None,actor_username="tester",
        duplicate_policy="reject",mask_policy="preserve",mask_preset_revision_id=None,
        expected_source_sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
    )
    with roi_repository.connect() as connection, connection.cursor() as cursor:
        cursor.execute(f"""SELECT observation.id AS observation_id,annotation.*
            FROM {roi_repository.schema}.versioned_refined_rois observation
            JOIN {roi_repository.schema}.roi_label_annotations annotation
              ON annotation.versioned_observation_id=observation.id AND annotation.project_id=observation.project_id
            WHERE observation.project_id=%s AND annotation.is_current""",(project["id"],))
        original=cursor.fetchone()
        cursor.execute(f"UPDATE {roi_repository.schema}.roi_label_annotations SET created_at='2099-01-01Z' WHERE id=%s",(original["id"],))
        connection.commit()
    late_id=str(uuid.uuid4())
    late_context=roi_repository.connect()
    late_connection=late_context.__enter__()
    late_cursor=late_connection.cursor()
    late_cursor.execute(f"""INSERT INTO {roi_repository.schema}.roi_label_annotations
        (id,project_id,versioned_observation_id,label_id,actor_username,method,status,is_current,created_at)
        VALUES (%s,%s,%s,%s,'late','human','deprecated',false,'1900-01-01Z')""",
        (late_id,project["id"],original["observation_id"],original["label_id"]))
    try:
        selection=ScientificSelectionRepository(roi_repository).freeze_observations(
            project_id=str(project["id"]),owner_user_id=None,request_id=uuid.uuid4(),scope={},
            observation_ids=[str(original["observation_id"])],
            before_history_snapshot=late_connection.commit,
        )
    finally:
        late_cursor.close(); late_context.__exit__(None,None,None)
    with roi_repository.connect() as connection, connection.cursor() as cursor:
        cursor.execute(f"UPDATE {roi_repository.schema}.classification_labels SET display_name='Renamed after freeze' WHERE id=%s",(original["label_id"],))
        export_id=str(uuid.uuid4())
        cursor.execute(f"""INSERT INTO {roi_repository.schema}.roi_interchange_exports
            (id,project_id,request_id,request_digest,selection_id,task,name,require_verified)
            VALUES (%s,%s,%s,%s,%s,'classification','history',false)""",
            (export_id,project["id"],uuid.uuid4(),hashlib.sha256(export_id.encode()).hexdigest(),selection["id"]))
        connection.commit()
    destination=tmp_path/"history-export.sqlite"
    export_training_dataset(
        roi_repository,destination,project_id=str(project["id"]),export_id=export_id,
        selection_id=str(selection["id"]),task="classification",name="history",require_verified=False,
    )
    with sqlite3.connect(destination) as connection:
        record=json.loads(connection.execute("SELECT record_json FROM pelagia_extension_records WHERE record_type='observation'").fetchone()[0])
    history=record["annotation_history"]
    assert [item["id"] for item in history] == [str(original["id"])]
    assert history[0]["created_at"].startswith(("2098-12-31", "2099-01-01"))
    assert history[0]["label_snapshot"]["display_name"] != "Renamed after freeze"
    assert late_id not in json.dumps(record)


def test_partial_import_selection_does_not_export_other_item_payload_or_metadata(
    roi_repository, tmp_path: Path,
) -> None:
    source=tmp_path/"two.sqlite"; selected_payload=_source(source,item_count=2)
    with sqlite3.connect(source) as source_db:
        other_payload=bytes(source_db.execute("""SELECT asset.payload FROM dataset_items item
            JOIN classification_items task ON task.item_id=item.item_id
            JOIN assets asset ON asset.asset_id=task.image_asset_id
            WHERE item.source_key='external-item-1'""").fetchone()[0])
    project=roi_repository.create_project(f"roi-subset-{uuid.uuid4().hex}")
    import_id=_operation(roi_repository,str(project["id"]),source)
    import_roi_dataset(roi_repository,source,project_id=str(project["id"]),import_id=import_id,
        collection_name="Subset",actor_user_id=None,actor_username="tester",duplicate_policy="reject",
        mask_policy="preserve",mask_preset_revision_id=None,
        expected_source_sha256=hashlib.sha256(source.read_bytes()).hexdigest())
    with roi_repository.connect() as connection, connection.cursor() as cursor:
        cursor.execute(f"""SELECT map.observation_id FROM {roi_repository.schema}.roi_interchange_items map
            JOIN {roi_repository.schema}.roi_interchange_payloads payload
              ON payload.import_id=map.import_id AND payload.source_asset_id=map.source_image_asset_id
            WHERE map.import_id=%s AND payload.payload_sha256=%s""",(import_id,hashlib.sha256(selected_payload).hexdigest()))
        observation_id=cursor.fetchone()["observation_id"]
    selection=ScientificSelectionRepository(roi_repository).freeze_observations(
        project_id=str(project["id"]),owner_user_id=None,request_id=uuid.uuid4(),scope={},observation_ids=[str(observation_id)])
    export_id=str(uuid.uuid4())
    with roi_repository.connect() as connection, connection.cursor() as cursor:
        cursor.execute(f"""INSERT INTO {roi_repository.schema}.roi_interchange_exports
            (id,project_id,request_id,request_digest,selection_id,task,name,require_verified)
            VALUES (%s,%s,%s,%s,%s,'classification','subset',false)""",
            (export_id,project["id"],uuid.uuid4(),hashlib.sha256(export_id.encode()).hexdigest(),selection["id"])); connection.commit()
    destination=tmp_path/"subset.sqlite"
    export_training_dataset(roi_repository,destination,project_id=str(project["id"]),export_id=export_id,
        selection_id=str(selection["id"]),task="classification",name="subset",require_verified=False)
    blobs=[]; text=[]
    with sqlite3.connect(destination) as connection:
        for table_row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'"):
            table=str(table_row[0]).replace('"','""')
            for row in connection.execute(f'SELECT * FROM "{table}"'):
                blobs.extend(value for value in row if isinstance(value,bytes)); text.extend(str(value) for value in row if not isinstance(value,bytes))
    assert hashlib.sha256(selected_payload).hexdigest() in {hashlib.sha256(value).hexdigest() for value in blobs}
    assert hashlib.sha256(other_payload).hexdigest() not in {hashlib.sha256(value).hexdigest() for value in blobs}
    assert "external-item-1" not in "\n".join(text)


def test_durable_worker_accepts_leased_roi_import_claim(roi_repository, tmp_path: Path) -> None:
    source=tmp_path/"worker.sqlite"; _source(source)
    project=roi_repository.create_project(f"roi-worker-{uuid.uuid4().hex}")
    operation,job,_=RoiInterchangeRepository(roi_repository).submit_import(
        project_id=str(project["id"]),request_id=str(uuid.uuid4()),source_path=str(source),
        expected_source_sha256=hashlib.sha256(source.read_bytes()).hexdigest(),collection_name="Worker",
        duplicate_policy="reject",mask_policy="preserve",mask_preset_revision_id=None,
        requested_by_user_id=None,requested_by_username="tester")
    worker=Worker(AppContext(config=roi_repository.config,repository=roi_repository),default_handler_registry(),worker_id="roi-import-test")
    assert worker.run_once(stages=[PipelineStage.REGISTRY_LOAD]) == 1
    assert RoiInterchangeRepository(roi_repository).get_import(str(operation["id"]),project_id=str(project["id"]))["status"] == "completed"


def test_durable_worker_records_roi_import_preflight_failure(
    roi_repository, tmp_path: Path, monkeypatch,
) -> None:
    source=tmp_path/"invalid-after-admission.sqlite"; _source(source)
    project=roi_repository.create_project(f"roi-preflight-{uuid.uuid4().hex}")
    operation,job,_=RoiInterchangeRepository(roi_repository).submit_import(
        project_id=str(project["id"]),request_id=str(uuid.uuid4()),source_path=str(source),
        expected_source_sha256=hashlib.sha256(source.read_bytes()).hexdigest(),collection_name="Preflight",
        duplicate_policy="reject",mask_policy="preserve",mask_preset_revision_id=None,
        requested_by_user_id=None,requested_by_username="tester")
    monkeypatch.setattr(
        "Pelagia.services.roi_interchange.preview_roi_source",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("preflight unavailable")),
    )
    worker=Worker(AppContext(config=roi_repository.config,repository=roi_repository),default_handler_registry(),worker_id="roi-preflight-test")
    assert worker.run_once(stages=[PipelineStage.REGISTRY_LOAD]) == 1
    failed=RoiInterchangeRepository(roi_repository).get_import(
        str(operation["id"]),project_id=str(project["id"]),
    )
    assert failed["status"] == "failed"
    assert failed["error"] == "preflight unavailable"
    failed_job=roi_repository.get_job(str(job["id"]))
    # Worker-level failures retain the queue's normal bounded retry policy;
    # the durable import operation must nevertheless stop reporting queued.
    assert failed_job["status"] == "queued"
    assert failed_job["error_message"] == "preflight unavailable"


def test_stale_roi_worker_cannot_publish_failed_operation(roi_repository, tmp_path: Path, monkeypatch) -> None:
    source=tmp_path/"stale.sqlite"; _source(source)
    project=roi_repository.create_project(f"roi-stale-{uuid.uuid4().hex}")
    operation,_,_=RoiInterchangeRepository(roi_repository).submit_import(
        project_id=str(project["id"]),request_id=str(uuid.uuid4()),source_path=str(source),
        expected_source_sha256=hashlib.sha256(source.read_bytes()).hexdigest(),collection_name="Stale",
        duplicate_policy="reject",mask_policy="preserve",mask_preset_revision_id=None,
        requested_by_user_id=None,requested_by_username="tester")
    [claimed]=roi_repository.claim_jobs("old-worker",stages=[PipelineStage.REGISTRY_LOAD],limit=1)
    old_token=str(claimed["lease_token"]); claimed["_worker_id"]="old-worker"; claimed["_lease_token"]=old_token
    def lose_lease(*args,**kwargs):
        with roi_repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(f"UPDATE {roi_repository.schema}.processing_jobs SET worker_id='new-worker',lease_token=gen_random_uuid() WHERE id=%s",(claimed["id"],)); connection.commit()
        raise RuntimeError("late stale failure")
    monkeypatch.setattr("Pelagia.services.roi_interchange.import_roi_dataset",lose_lease)
    with pytest.raises(RuntimeError,match="late stale"):
        registry_transfer._handle_roi_interchange_import(claimed,AppContext(config=roi_repository.config,repository=roi_repository),claimed["payload"])
    assert RoiInterchangeRepository(roi_repository).get_import(str(operation["id"]),project_id=str(project["id"]))["status"] == "queued"
