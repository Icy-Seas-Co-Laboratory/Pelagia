from __future__ import annotations

import asyncio
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import pytest

fastapi = pytest.importorskip("fastapi")
pytest.importorskip("httpx")
np = pytest.importorskip("numpy")
cv2 = pytest.importorskip("cv2")

from fastapi.testclient import TestClient

from Pelagia.api import create_app
from Pelagia.config import CoreConfig
from dataclasses import asdict

from Pelagia.domain import FrameRecord, PipelineStage
from Pelagia.processing import frame_store
from Pelagia.processing.frame_model import FrameData
from Pelagia.processing.detection_refinement import RoiRefinementPrediction
from Pelagia.services.context import AppContext
from Pelagia.observability import DatabaseLogger
from Pelagia.version import __version__
from pelagia_interchange import Dataset, DatasetBuilder, StorageFormat


class FakeRepository:
    schema = "pelagia"

    def __init__(self):
        self.telemetry = self
        self.telemetry_imports = []
        self.timeline_events = {}
        self.created_jobs = []
        self.export_artifacts = []
        self.registered_runs = []
        self.shutdown_requests = []
        self.priority_updates = []
        self.cancel_job_calls = []
        self.control_job_calls = []
        self.retry_job_calls = []
        self.job_event_calls = []
        self.job_events = [{"id": 1, "event_type": "job.created"}]
        self.delete_job_calls = []
        self.logs = []
        self.preprocessed_payload_ref = None
        self.flatfield_profile = []
        self.flatfield_metadata = {}
        self.sandbox_frames = {}
        self.deleted_sandbox_frames = []
        self.deleted_assets = []
        self.users = {
            "ada": {
                "id": "user-1",
                "username": "ada",
                "display_name": "Ada",
                "is_admin": False,
                "is_active": True,
                "password": "secret",
            },
            "admin": {
                "id": "user-admin",
                "username": "admin",
                "display_name": "Admin",
                "is_admin": True,
                "is_active": True,
                "password": "secret",
            },
        }
        self.projects = {
            "project-1": {
                "id": "project-1",
                "project_key": "default",
                "project_name": "Default",
                "is_active": True,
            },
            "project-2": {
                "id": "project-2",
                "project_key": "other",
                "project_name": "Other",
                "is_active": True,
            },
        }
        self.memberships = {("user-1", "project-1"): "editor"}
        self.sessions = {}
        self.processing_status_snapshots = []
        self.frame_status_filter_calls = []
        self.rebuild_frame_status_calls = []
        self.frame_stage_status_updates = []
        self.frame_status_count_refreshes = []
        self.processing_status_snapshot_touches = []
        self.candidate_seed_queries = []
        self.resource_projects = {
            "run-1": "project-1",
            "asset-1": "project-1",
            "frame-1": "project-1",
            "frame-2": "project-1",
            "det-1": "project-1",
            "refined-det-1": "project-1",
            "det-wide": "project-1",
            "det-no-roi": "project-1",
            "job-1": "project-1",
        }

    def list_telemetry_parameters(self, *, project_id):
        return [{"parameter_key": "temperature", "canonical_unit": "degC", "project_id": project_id}]

    def list_telemetry_sensors(self, *, project_id):
        return [{"sensor_key": "sbe45", "project_id": project_id}]

    def list_telemetry_sources(self, *, project_id, run_id=None):
        return [{"id": "source-1", "project_id": project_id, "run_id": run_id}]

    def list_telemetry_streams(self, *, project_id, run_id=None, parameter_keys=None):
        return []

    def list_telemetry_observations(self, **kwargs):
        return [
            {
                "stream_id": 1,
                "observed_at": "2026-08-21T00:00:00+00:00",
                "value": 1.25,
                "qc_flag": 0,
                **kwargs,
            }
        ]

    def ingest_telemetry(self, **payload):
        observations = list(payload.pop("observations", ()))
        self.telemetry_imports.append(payload)
        return {"source": {"id": "source-1", "observation_count": len(observations)}}

    def list_timeline_event_types(self, *, project_id):
        return []

    def create_timeline_event_type(self, *, project_id, event_type_key, **kwargs):
        return {"id": "event-type-1", "project_id": project_id, "event_type_key": event_type_key, **kwargs}

    def create_timeline_event(self, *, project_id, run_id, event_type_id, **kwargs):
        event_id = f"event-{len(self.timeline_events) + 1}"
        row = {
            "id": event_id,
            "project_id": project_id,
            "run_id": run_id,
            "event_type_id": event_type_id,
            **kwargs,
        }
        self.timeline_events[event_id] = row
        return dict(row)

    def get_timeline_event(self, *, project_id, run_id, event_id):
        row = self.timeline_events.get(event_id)
        if row is None or row["project_id"] != project_id or row["run_id"] != run_id:
            return None
        return dict(row)

    def list_timeline_events(self, *, project_id, run_id, start_at=None, end_at=None, event_type_id=None, source_id=None):
        rows = [
            row for row in self.timeline_events.values()
            if row["project_id"] == project_id and row["run_id"] == run_id
        ]
        if start_at is not None:
            rows = [row for row in rows if (row.get("end_at") or row["start_at"]) >= start_at]
        if end_at is not None:
            rows = [row for row in rows if row["start_at"] <= end_at]
        if event_type_id is not None:
            rows = [row for row in rows if row["event_type_id"] == event_type_id]
        if source_id is not None:
            rows = [row for row in rows if row.get("source_id") == source_id]
        return [dict(row) for row in rows]

    def update_timeline_event(self, *, project_id, run_id, event_id, updates):
        row = self.get_timeline_event(project_id=project_id, run_id=run_id, event_id=event_id)
        if row is None:
            return None
        row.update(updates)
        self.timeline_events[event_id] = row
        return dict(row)

    def delete_timeline_event(self, *, project_id, run_id, event_id):
        row = self.get_timeline_event(project_id=project_id, run_id=run_id, event_id=event_id)
        if row is not None:
            del self.timeline_events[event_id]
        return row

    def list_timeline_events_at(self, **_kwargs):
        return []

    def _visible(self, resource_id, project_id):
        return project_id is None or self.resource_projects.get(resource_id) == project_id

    def schema_status(self):
        return {
            "schema": "pelagia",
            "ready": True,
            "required_tables": [],
            "existing_tables": [],
            "missing_tables": [],
            "migrations": {
                "available_count": 1,
                "applied_count": 1,
                "pending_count": 0,
                "applied": [{"migration_id": "0001_processing_status"}],
                "pending": [],
                "checksum_mismatches": [],
                "ready": True,
            },
        }

    def list_runs(self, **kwargs):
        if not self._visible("run-1", kwargs.get("project_id")):
            return []
        return [{"id": "run-1", **kwargs}]

    def get_run(self, run_id, **kwargs):
        if run_id != "run-1" or not self._visible(run_id, kwargs.get("project_id")):
            return None
        return {"id": run_id, "status": "queued", "job_summary": [], **kwargs}

    def list_assets(self, **kwargs):
        if not self._visible("asset-1", kwargs.get("project_id")):
            return []
        return [
            {
                "id": "asset-1",
                "run_id": kwargs.get("run_id"),
                "kind": "video",
                "collections": ["skq202510S-T1", "test"],
                **kwargs,
            }
        ]

    def get_asset(self, asset_id, **kwargs):
        if asset_id != "asset-1" or not self._visible(asset_id, kwargs.get("project_id")):
            return None
        return {"id": asset_id, "run_id": "run-1", "kind": "video", "collections": ["test"], **kwargs}

    def count_frames(self, asset_id, **kwargs):
        if asset_id != "asset-1":
            return 0
        return 12

    def delete_asset(self, asset_id, *, project_id=None):
        if asset_id != "asset-1" or not self._visible(asset_id, project_id):
            return None
        self.deleted_assets.append(asset_id)
        return {
            "asset": {"id": asset_id, "run_id": "run-1", "kind": "video"},
            "frame_count": 12,
            "candidate_detection_count": 7,
            "refined_detection_count": 3,
            "generated_kvstore_keys": ["frame-key"],
            "unreferenced_kvstore_keys": ["frame-key"],
        }

    def list_frames(self, asset_id, **kwargs):
        if not self._visible(asset_id, kwargs.get("project_id")):
            return []
        return [{"id": "frame-1", "asset_id": asset_id, "frame_index": 2, "preview_thumbhash": b"abc", **kwargs}]

    def get_frame(self, frame_id, **kwargs):
        if frame_id in self.sandbox_frames:
            return dict(self.sandbox_frames[frame_id])
        if frame_id not in {"frame-1", "frame-2"} or not self._visible(frame_id, kwargs.get("project_id")):
            return None
        return {
            "id": frame_id,
            "asset_id": "asset-1",
            "frame_index": 2 if frame_id == "frame-1" else 3,
            "preview_thumbhash": b"abc",
            "preprocessed_payload_ref": self.preprocessed_payload_ref,
            "preprocessed_kvstore_hash": self.preprocessed_payload_ref,
            "preprocessed_preview_thumbhash": b"def" if self.preprocessed_payload_ref else None,
            "background_payload_ref": None,
            "background_kvstore_hash": None,
            "background_payload_encoding": None,
            "background_payload_format": None,
            "background_payload_dtype": None,
            "background_payload_shape": [],
            "background_metadata": {},
            "flatfield_profile": list(self.flatfield_profile),
            "flatfield_metadata": dict(self.flatfield_metadata),
            "width": 10,
            "height": 10,
            "metadata": {"frame_id": frame_id},
        }

    def get_frame_by_asset_index(self, asset_id, frame_index, **kwargs):
        if asset_id != "asset-1" or frame_index != 2 or not self._visible(asset_id, kwargs.get("project_id")):
            return None
        return {"id": "frame-1", "asset_id": asset_id, "frame_index": frame_index}

    def get_frame_record(self, frame_id, **kwargs):
        if frame_id in self.sandbox_frames:
            return FrameRecord.from_row(self.sandbox_frames[frame_id])
        if frame_id not in {"frame-1", "frame-2"} or not self._visible(frame_id, kwargs.get("project_id")):
            return None
        return FrameRecord(
            id=frame_id,
            run_id="run-1",
            asset_id="asset-1",
            frame_index=2 if frame_id == "frame-1" else 3,
            width=10,
            height=10,
            kvstore_hash="fake-kv-key",
            preview_thumbhash=b"abc",
            preprocessed_payload_ref=self.preprocessed_payload_ref,
            preprocessed_kvstore_hash=self.preprocessed_payload_ref,
            background_payload_ref=None,
            background_kvstore_hash=None,
            flatfield_profile=list(self.flatfield_profile),
            flatfield_metadata=dict(self.flatfield_metadata),
            metadata={"run_id": "run-1", "asset_id": "asset-1", "frame_id": frame_id},
        )

    def create_live_frame_copy(self, frame_id, *, operation, project_id=None, metadata=None):
        source = self.get_frame_record(frame_id, project_id=project_id)
        if source is None:
            raise KeyError(frame_id)
        sandbox_id = f"live-frame-{len(self.sandbox_frames) + 1}"
        live_metadata = {
            **dict(source.metadata or {}),
            "frame_id": sandbox_id,
            "live_preview": {
                "is_sandbox": True,
                "source_frame_id": frame_id,
                "operation": operation,
                **dict(metadata or {}),
            },
        }
        row = {
            "id": sandbox_id,
            "run_id": source.run_id,
            "asset_id": source.asset_id,
            "frame_index": -len(self.sandbox_frames) - 1,
            "captured_at": source.captured_at,
            "width": source.width,
            "height": source.height,
            "bbox_x": source.bbox_x,
            "bbox_y": source.bbox_y,
            "parent_frame_id": source.id,
            "source_ref": source.source_ref,
            "kvstore_hash": source.kvstore_hash,
            "preview_thumbhash": source.preview_thumbhash,
            "payload_ref": source.payload_ref or source.kvstore_hash,
            "payload_encoding": source.payload_encoding,
            "payload_format": source.payload_format,
            "payload_dtype": source.payload_dtype,
            "payload_shape": source.payload_shape,
            "metadata": live_metadata,
            "preprocessed_payload_ref": None,
            "preprocessed_kvstore_hash": None,
            "preprocessed_preview_thumbhash": None,
            "background_payload_ref": source.background_payload_ref,
            "background_kvstore_hash": source.background_kvstore_hash,
            "background_payload_encoding": source.background_payload_encoding,
            "background_payload_format": source.background_payload_format,
            "background_payload_dtype": source.background_payload_dtype,
            "background_payload_shape": list(source.background_payload_shape or []),
            "background_metadata": dict(source.background_metadata or {}),
        }
        self.sandbox_frames[sandbox_id] = row
        self.resource_projects[sandbox_id] = self.resource_projects.get(frame_id, "project-1")
        return dict(row)

    def update_frame_background_payloads(
        self,
        frame_ids,
        *,
        project_id=None,
        kvstore_hash,
        payload_ref,
        payload_encoding,
        payload_format,
        payload_dtype,
        payload_shape,
        metadata=None,
    ):
        rows = []
        for frame_id in frame_ids:
            if not self._visible(frame_id, project_id):
                raise KeyError(frame_id)
            row = self.sandbox_frames.get(frame_id)
            if row is None:
                row = self.get_frame(frame_id, project_id=project_id)
                if row is None:
                    raise KeyError(frame_id)
            row.update(
                {
                    "background_kvstore_hash": kvstore_hash,
                    "background_payload_ref": payload_ref,
                    "background_payload_encoding": payload_encoding,
                    "background_payload_format": payload_format,
                    "background_payload_dtype": payload_dtype,
                    "background_payload_shape": list(payload_shape or []),
                    "background_metadata": dict(metadata or {}),
                }
            )
            if frame_id in self.sandbox_frames:
                self.sandbox_frames[frame_id] = row
            rows.append(dict(row))
        return rows

    def count_frame_payload_references(self, payload_ref, *, exclude_frame_id=None):
        return 0

    def list_live_frame_copies(self, *, source_frame_id=None, operation=None, project_id=None, limit=100, offset=0):
        rows = []
        for row in self.sandbox_frames.values():
            if not self._visible(row["id"], project_id):
                continue
            live_preview = (row.get("metadata") or {}).get("live_preview") or {}
            if source_frame_id and live_preview.get("source_frame_id") != source_frame_id:
                continue
            if operation and live_preview.get("operation") != operation:
                continue
            rows.append(dict(row))
        return rows[max(0, int(offset)):max(0, int(offset)) + int(limit)]

    def delete_live_frame_copy(self, frame_id, *, project_id=None):
        if not self._visible(frame_id, project_id):
            return None
        row = self.sandbox_frames.pop(frame_id, None)
        if row is None:
            return None
        self.deleted_sandbox_frames.append(frame_id)
        self.resource_projects.pop(frame_id, None)
        keys = sorted(
            {
                key
                for key in (
                    row.get("preprocessed_payload_ref"),
                    row.get("preprocessed_kvstore_hash"),
                    row.get("background_payload_ref"),
                    row.get("background_kvstore_hash"),
                )
                if key
            }
        )
        return {
            "frame": row,
            "generated_kvstore_keys": keys,
            "unreferenced_kvstore_keys": keys,
        }

    def _detection_row(self, **overrides):
        row = {
            "id": "det-1",
            "run_id": "run-1",
            "asset_id": "asset-1",
            "asset_filename": "sample.mkv",
            "frame_id": "frame-1",
            "frame_index": 2,
            "captured_at": datetime(2026, 8, 21, 18, 4, 5, 125000, tzinfo=timezone.utc),
            "roi_index": 1,
            "bbox_x": 3,
            "bbox_y": 4,
            "bbox_w": 5,
            "bbox_h": 6,
            "crop_bbox_x": 1,
            "crop_bbox_y": 2,
            "crop_bbox_w": 9,
            "crop_bbox_h": 10,
            "roi_payload": np.array([[0, 128], [255, 64]], dtype=np.uint8).tobytes(order="C"),
            "mask_payload": b"mask",
            "roi_encoding": "raw",
            "roi_format": "raw_ndarray_c_order",
            "roi_dtype": "uint8",
            "roi_shape": [2, 2],
            "mask_encoding": "raw",
            "mask_format": "raw_ndarray_c_order",
            "mask_dtype": "uint8",
            "mask_shape": [2, 2],
        }
        row.update(overrides)
        return row

    def list_detections(self, asset_id=None, **kwargs):
        return [
            self._detection_row(
                asset_id=asset_id or "asset-1",
                refined_detection_id="refined-det-1",
                **kwargs,
            )
        ]

    def get_detection(self, detection_id, **kwargs):
        if not self._visible(detection_id, kwargs.get("project_id")):
            return None
        if detection_id == "det-wide":
            return self._detection_row(
                id=detection_id,
                roi_payload=np.array(
                    [[0, 10, 20], [30, 40, 50]],
                    dtype=np.uint8,
                ).tobytes(order="C"),
                roi_shape=[2, 3],
                mask_payload=np.array(
                    [[0, 255, 0], [255, 0, 255]],
                    dtype=np.uint8,
                ).tobytes(order="C"),
                mask_shape=[2, 3],
            )
        if detection_id == "det-1":
            return self._detection_row()
        if detection_id == "det-no-roi":
            return self._detection_row(
                id=detection_id,
                roi_payload=None,
                crop_bbox_x=1,
                crop_bbox_y=2,
                crop_bbox_w=2,
                crop_bbox_h=2,
            )
        return None

    def get_frame_candidate_seed_records(self, frame_ids, **kwargs):
        self.candidate_seed_queries.append((list(frame_ids), kwargs.get("project_id")))
        return [
            self.get_detection("det-1", **kwargs)
            for frame_id in frame_ids
            if frame_id == "frame-1"
        ]

    def get_refined_detection_for_candidate(self, detection_id, **kwargs):
        if detection_id != "det-1":
            return None
        return self.get_refined_detection("refined-det-1", **kwargs)

    def get_refined_detection(self, refined_detection_id, **kwargs):
        if not self._visible(refined_detection_id, kwargs.get("project_id")):
            return None
        if refined_detection_id != "refined-det-1":
            return None
        return self._detection_row(
            id=refined_detection_id,
            candidate_detection_id="det-1",
            roi_payload=np.array([[5, 6], [7, 8]], dtype=np.uint8).tobytes(order="C"),
            mask_payload=np.array([[0, 255], [255, 0]], dtype=np.uint8).tobytes(order="C"),
            metadata={"detection_stage": "refined"},
        )

    def upsert_refined_detections(self, refined_detections, *, job_id=None, project_id=None):
        rows = []
        for candidate_detection_id, detection in refined_detections:
            row = asdict(detection)
            row["id"] = f"refined-{candidate_detection_id}"
            row["candidate_detection_id"] = candidate_detection_id
            row["job_id"] = job_id
            row["asset_id"] = "asset-1"
            row["frame_index"] = 2
            row["asset_filename"] = "sample.mkv"
            rows.append(row)
        return rows

    def list_asset_detection_stats(self, **kwargs):
        return {
            "summary": {
                "total_asset_count": 2,
                "identified_asset_count": 1,
                "total_detection_count": 7,
            },
            "assets": [
                {
                    "asset_id": "asset-1",
                    "filename": "sample.mkv",
                    "detection_count": 7,
                    **kwargs,
                }
            ],
        }

    def list_asset_processing_state(self, **kwargs):
        return {
            "summary": {
                "total_asset_count": 2,
                "total_frame_count": 12,
                "total_preprocessed_frame_count": 7,
                "total_detected_frame_count": 3,
                "total_detection_count": 9,
            },
            "assets": [
                {
                    "asset_id": "asset-1",
                    "filename": "sample.mkv",
                    "run_id": "run-1",
                    "kind": kwargs.get("kind") or "video",
                    "collections": ["test"],
                    "frame_count": 12,
                    "preprocessed_frame_count": 7,
                    "detected_frame_count": 3,
                    "detection_count": 9,
                    **kwargs,
                    "preprocessing_state": "partially-preprocessed",
                    "detection_state": "partially-detected",
                }
            ],
        }

    def list_frame_processing_state(self, **kwargs):
        query_fields = {
            key: value
            for key, value in kwargs.items()
            if value is not None and key not in {"asset_id", "run_id"}
        }
        return {
            "summary": {
                "total_frame_count": 2,
                "total_preprocessed_frame_count": 1,
                "total_detected_frame_count": 1,
                "total_detection_count": 7,
                "total_refined_candidate_detection_count": 3,
                "total_unrefined_detection_count": 4,
                "total_refined_detection_count": 3,
            },
            "frames": [
                {
                    "frame_id": "frame-1",
                    "run_id": "run-1",
                    "asset_id": "asset-1",
                    "frame_index": 2,
                    "asset_filename": "sample.mkv",
                    "kind": kwargs.get("kind") or "video",
                    "collections": ["test"],
                    "has_preprocessed_payload": True,
                    "detection_count": 7,
                    "refined_candidate_detection_count": 3,
                    "unrefined_detection_count": 4,
                    "refined_detection_count": 3,
                    "preprocessing_state": "fully-preprocessed",
                    "detection_state": "fully-detected",
                    "refinement_state": "partially-refined",
                    **query_fields,
                },
                {
                    "frame_id": "frame-2",
                    "run_id": "run-1",
                    "asset_id": "asset-1",
                    "frame_index": 3,
                    "asset_filename": "sample.mkv",
                    "kind": kwargs.get("kind") or "video",
                    "collections": ["test"],
                    "has_preprocessed_payload": False,
                    "detection_count": 0,
                    "refined_candidate_detection_count": 0,
                    "unrefined_detection_count": 0,
                    "refined_detection_count": 0,
                    "preprocessing_state": "needs-preprocessed",
                    "detection_state": "needs-detections",
                    "refinement_state": "no-detections",
                    **query_fields,
                },
            ],
        }

    def _frame_status_rows(self, **kwargs):
        self.frame_status_filter_calls.append(kwargs)
        return [
            {
                "project_id": kwargs.get("project_id"),
                "frame_id": "frame-1",
                "asset_id": "asset-1",
                "run_id": "run-1",
                "frame_index": 2,
                "collections": ["test"],
                "preprocessing_status": "succeeded",
                "candidate_detection_status": "succeeded",
                "candidate_detection_count": 7,
                "roi_refinement_status": "succeeded",
                "refined_detection_count": 3,
                "unrefined_candidate_count": 4,
                "asset_filename": "sample.mkv",
                "asset_kind": "video",
            },
            {
                "project_id": kwargs.get("project_id"),
                "frame_id": "frame-2",
                "asset_id": "asset-1",
                "run_id": "run-1",
                "frame_index": 3,
                "collections": ["test"],
                "preprocessing_status": "unknown",
                "candidate_detection_status": "unknown",
                "candidate_detection_count": 0,
                "roi_refinement_status": "unknown",
                "refined_detection_count": 0,
                "unrefined_candidate_count": 0,
                "asset_filename": "sample.mkv",
                "asset_kind": "video",
            },
        ][: kwargs.get("limit", 1000)]

    def list_frame_status(self, **kwargs):
        return {"frames": self._frame_status_rows(**kwargs), "next_cursor": None}

    def list_frame_status_ids(self, **kwargs):
        rows = self._frame_status_rows(**kwargs)
        return {"frame_ids": [row["frame_id"] for row in rows], "next_cursor": None}

    def get_frame_status_summary(self, **kwargs):
        self.frame_status_filter_calls.append(kwargs)
        return {
            "total_frame_count": 2,
            "preprocessing_succeeded_count": 1,
            "candidate_detection_succeeded_count": 1,
            "roi_refinement_succeeded_count": 1,
            "frames_with_candidates_count": 1,
            "frames_with_refined_rois_count": 1,
            "candidate_detection_count": 7,
            "refined_detection_count": 3,
            "unrefined_candidate_count": 4,
            "updated_at": None,
            "by_status": {
                "preprocessing": {"succeeded": 1, "unknown": 1},
                "candidate_detection": {"succeeded": 1, "unknown": 1},
                "roi_refinement": {"succeeded": 1, "unknown": 1},
            },
        }

    def get_refinement_queue_counts(self, **kwargs):
        self.frame_status_filter_calls.append(kwargs)
        return {"candidates": 5, "refined": 2, "unrefined": 3}

    def get_frame_status_facets(self, **kwargs):
        summary = self.get_frame_status_summary(**kwargs)
        return {
            "summary": summary,
            "facets": {
                "assets": {"asset-1": 2},
                "collections": {"test": 2},
                "preprocessing_status": summary["by_status"]["preprocessing"],
                "candidate_detection_status": summary["by_status"]["candidate_detection"],
                "roi_refinement_status": summary["by_status"]["roi_refinement"],
                "refinement_state": {"refined": 3, "unrefined": 4},
            },
        }

    def get_processing_status_snapshot(self, **kwargs):
        project_id = kwargs.get("project_id")
        return next(
            (
                snapshot
                for snapshot in reversed(self.processing_status_snapshots)
                if snapshot["project_id"] == project_id and snapshot.get("session_id") is None
            ),
            None,
        )

    def get_or_create_processing_status_snapshot(self, **kwargs):
        snapshot = {
            "id": f"snapshot-{len(self.processing_status_snapshots) + 1}",
            "project_id": kwargs.get("project_id"),
            "session_id": kwargs.get("session_id"),
            "status_version": 1,
            "generated_at": "2026-01-01T00:00:00Z",
            "updated_at": "2026-01-01T00:00:00Z",
            "summary": kwargs.get("summary") or {},
        }
        self.processing_status_snapshots.append(snapshot)
        return snapshot

    def rebuild_frame_status(self, **kwargs):
        self.rebuild_frame_status_calls.append(kwargs)
        return {
            "rebuilt_frame_count": 2,
            "summary": self.get_frame_status_summary(**kwargs),
        }

    def upsert_frame_stage_status(self, **kwargs):
        self.frame_stage_status_updates.append(kwargs)
        return len(kwargs.get("frame_ids") or [])

    def refresh_frame_status_counts(self, **kwargs):
        self.frame_status_count_refreshes.append(kwargs)
        return len(kwargs.get("frame_ids") or [])

    def touch_processing_status_snapshot(self, **kwargs):
        self.processing_status_snapshot_touches.append(kwargs)
        return {"project_id": kwargs.get("project_id"), "status_version": len(self.processing_status_snapshot_touches)}

    def replace_frame_detections(self, run_id, frame_ids, detections, **kwargs):
        project_id = kwargs.get("project_id")
        if project_id is not None and (
            not self._visible(run_id, project_id)
            or any(not self._visible(frame_id, project_id) for frame_id in frame_ids)
        ):
            raise KeyError("Frame was not found in project.")
        rows = []
        for index, detection in enumerate(detections, start=1):
            frame_id = getattr(detection, "frame_id", None)
            if frame_id is None and isinstance(detection, dict):
                frame_id = detection.get("frame_id")
            rows.append(
                self._detection_row(
                    id=f"det-{index}",
                    run_id=run_id,
                    frame_id=frame_id or frame_ids[0],
                    roi_payload=b"roi",
                    mask_payload=b"mask",
                )
            )
        return rows

    def list_models(self, **kwargs):
        return [{"id": "model-1", "model_key": "demo", **kwargs}]

    def list_collections(self, **kwargs):
        return [{"collection": kwargs.get("collection") or "test", "asset_count": 1, "limit": kwargs.get("limit")}]

    def get_model(self, model_id, **kwargs):
        return {"id": model_id, "model_key": "demo", **kwargs} if model_id == "model-1" else None

    def list_jobs(self, **kwargs):
        row = {"id": "job-1", "stage": PipelineStage.EXTRACT_FRAMES.value, **kwargs}
        if kwargs.get("include_details"):
            row["payload"] = {"frame_ids": ["frame-1"]}
            row["result"] = {"detection_ids": ["det-1"]}
        else:
            row["payload_bytes"] = 1024
            row["result_bytes"] = 2048
        return [row]

    def get_job(self, job_id, **kwargs):
        return {"id": job_id, "status": "queued", **kwargs} if job_id == "job-1" and self._visible(job_id, kwargs.get("project_id")) else None

    def create_job(self, stage, **kwargs):
        project_id = kwargs.get("project_id")
        if project_id is not None:
            if kwargs.get("run_id") and not self._visible(kwargs["run_id"], project_id):
                raise KeyError("Run was not found in project.")
            if kwargs.get("asset_id") and not self._visible(kwargs["asset_id"], project_id):
                raise KeyError("Asset was not found in project.")
            payload = kwargs.get("payload") or {}
            for frame_id in payload.get("frame_ids") or []:
                if not self._visible(frame_id, project_id):
                    raise KeyError("Frame was not found in project.")
            for detection_id in payload.get("detection_ids") or []:
                if not self._visible(detection_id, project_id):
                    raise KeyError("Detection was not found in project.")
        stage_value = stage.value if hasattr(stage, "value") else stage
        job = {"id": "job-new", "stage": stage_value, **kwargs}
        self.created_jobs.append(job)
        return job

    def create_export_artifact(self, **kwargs):
        row = {"id": "export-1", "status": "queued", **kwargs}
        self.export_artifacts.append(row)
        return row

    def prepare_export_snapshot(self, **kwargs):
        request = kwargs["request"]
        return (
            {"schema_version": "1.0", "selection": {"asset_ids": request.get("asset_ids", [])}, "roi_items": [], "telemetry_items": []},
            {"schema_version": "1.0", "counts": {"asset_count": len(request.get("asset_ids", [])), "roi_count": 0, "telemetry_source_count": 0, "input_bytes": 0, "estimated_bundle_bytes": 0, "estimated_file_count": 8}, "advisory": True},
        )

    def attach_export_artifact_job(self, export_id, job_id, *, project_id):
        row = next((item for item in self.export_artifacts if item["id"] == export_id and item["project_id"] == project_id), None)
        if row is not None:
            row["job_id"] = job_id
        return row

    def get_export_artifact(self, export_id, *, project_id):
        return next((item for item in self.export_artifacts if item["id"] == export_id and item["project_id"] == project_id), None)

    def list_export_artifacts(self, *, project_id, limit=100, offset=0):
        return [item for item in self.export_artifacts if item["project_id"] == project_id][offset:offset + limit]

    def list_job_events(self, **kwargs):
        self.job_event_calls.append(kwargs)
        after_id = kwargs.get("after_id")
        rows = [
            {**event, **kwargs}
            for event in self.job_events
            if after_id is None or event["id"] > after_id
        ]
        rows.sort(key=lambda row: row["id"], reverse=not kwargs.get("ascending", False))
        offset = kwargs.get("offset", 0)
        return rows[offset:offset + kwargs.get("limit", 100)]

    def list_logs(self, **kwargs):
        return [{"id": 1, "event_type": "job.created", "level": kwargs.get("level") or "info", **kwargs}]

    def append_log(self, **kwargs):
        row = {"id": len(self.logs) + 1, **kwargs}
        self.logs.append(row)
        return row

    def pause_job(self, job_id, reason=None, **kwargs):
        if not self._visible(job_id, kwargs.get("project_id")):
            return None
        return {"id": job_id, "status": "paused", "reason": reason}

    def resume_job(self, job_id, reason=None, **kwargs):
        if not self._visible(job_id, kwargs.get("project_id")):
            return None
        return {"id": job_id, "status": "queued", "reason": reason}

    def pause_jobs(self, **kwargs):
        self.control_job_calls.append(("pause", kwargs))
        return {"matched_count": 1, "paused_count": 1, "pause_requested_count": 0, "jobs": []}

    def resume_jobs(self, **kwargs):
        self.control_job_calls.append(("resume", kwargs))
        return {"matched_count": 1, "resumed_count": 1, "jobs": []}

    def retry_job(self, job_id, **kwargs):
        self.retry_job_calls.append((job_id, kwargs))
        if not self._visible(job_id, kwargs.get("project_id")):
            return None
        return {"id": job_id, "status": "queued"}

    def set_job_priority(self, job_id, priority, reason=None, **kwargs):
        if not self._visible(job_id, kwargs.get("project_id")):
            return None
        self.priority_updates.append((job_id, priority, reason))
        return {"id": job_id, "priority": priority, "reason": reason}

    def cancel_jobs(self, **kwargs):
        self.cancel_job_calls.append(kwargs)
        if kwargs.get("project_id") == "project-2":
            return {
                "matched_count": 0,
                "cancellable_count": 0,
                "cancelled_count": 0,
                "dry_run": bool(kwargs.get("dry_run")),
                "jobs": [],
            }
        if kwargs.get("dry_run"):
            return {
                "matched_count": 1,
                "cancellable_count": 1,
                "cancelled_count": 0,
                "dry_run": True,
                "jobs": [],
            }
        return {
            "matched_count": 1,
            "cancellable_count": 1,
            "cancelled_count": 1,
            "dry_run": False,
            "jobs": [
                {
                    "id": "job-1",
                    "status": "cancelled",
                    "stage": PipelineStage.EXTRACT_FRAMES.value,
                    "project_id": kwargs.get("project_id"),
                    "control_reason": kwargs.get("reason"),
                }
            ],
        }

    def delete_jobs(self, **kwargs):
        self.delete_job_calls.append(kwargs)
        if kwargs.get("dry_run"):
            return {
                "matched_count": 1,
                "cancellable_count": 0,
                "cancelled_count": 0,
                "deleted_count": 0,
                "dry_run": True,
                "jobs": [],
            }
        return {
            "matched_count": 1,
            "cancellable_count": 0,
            "cancelled_count": 0,
            "deleted_count": 1,
            "dry_run": False,
            "jobs": [
                {
                    "id": "job-1",
                    "status": "queued",
                    "stage": PipelineStage.EXTRACT_FRAMES.value,
                    "project_id": kwargs.get("project_id"),
                }
            ],
        }

    def list_worker_sessions(self, **kwargs):
        return [{"worker_id": "extract-1", "status": kwargs.get("status") or "idle", **kwargs}]

    def get_worker_session(self, worker_id):
        return {"worker_id": worker_id, "status": "idle"} if worker_id == "extract-1" else None

    def request_worker_shutdown(self, worker_id, reason=None):
        self.shutdown_requests.append((worker_id, reason))
        return {"worker_id": worker_id, "shutdown_requested": True, "reason": reason}

    def get_status_summary(self, **kwargs):
        if kwargs.get("project_id") == "project-2":
            return {"queue": {"queued": 5}, "workers": {"total": 1, "online": 1, "busy": 0}}
        return {"queue": {"queued": 2}, "workers": {"total": 1, "online": 1, "busy": 0}}

    def register_planned_run(self, planned_run, **kwargs):
        project_id = kwargs.get("project_id")
        if project_id is not None:
            self.resource_projects[str(planned_run.manifest.run_id)] = project_id
            for asset in planned_run.manifest.assets:
                self.resource_projects[str(asset.asset_id)] = project_id
        self.registered_runs.append(planned_run)
        return {"run": {"id": planned_run.manifest.run_id}, "asset_count": 1, "job_count": 0}

    def verify_user_password(self, username, password):
        user = self.users.get(str(username).lower())
        if user and user["password"] == password and user["is_active"]:
            return dict(user)
        return None

    def get_user(self, user_id):
        for user in self.users.values():
            if user["id"] == user_id:
                return dict(user)
        return None

    def get_user_by_username(self, username):
        user = self.users.get(str(username).lower())
        return None if user is None else dict(user)

    def list_users(self, *, project_id=None, active_only=True, limit=100, offset=0):
        rows = []
        for user in self.users.values():
            if active_only and not user.get("is_active", True):
                continue
            row = dict(user)
            if project_id is not None:
                role = self.memberships.get((user["id"], project_id))
                if role is None:
                    continue
                row["project_id"] = project_id
                row["project_role"] = role
            rows.append(row)
        rows.sort(key=lambda item: item["username"])
        return rows[max(0, int(offset)):max(0, int(offset)) + int(limit)]

    def create_user(self, username, **kwargs):
        normalized = str(username).strip().lower()
        if normalized in self.users:
            raise ValueError("duplicate user")
        user = {
            "id": f"user-{len(self.users) + 1}",
            "username": normalized,
            "display_name": kwargs.get("display_name"),
            "is_admin": bool(kwargs.get("is_admin", False)),
            "is_active": bool(kwargs.get("is_active", True)),
            "password": kwargs.get("password"),
            "metadata": dict(kwargs.get("metadata") or {}),
        }
        self.users[normalized] = user
        return dict(user)

    def deactivate_user(self, user_id, *, metadata=None):
        for user in self.users.values():
            if user["id"] == user_id:
                user["is_active"] = False
                user["metadata"] = {**dict(user.get("metadata") or {}), **dict(metadata or {})}
                for session in self.sessions.values():
                    if session["user_id"] == user_id:
                        session["revoked_at"] = "now"
                return dict(user)
        return None

    def reset_user_password(self, user_id, password, *, metadata=None):
        for user in self.users.values():
            if user["id"] == user_id:
                user["password"] = password
                user["metadata"] = {**dict(user.get("metadata") or {}), **dict(metadata or {})}
                for session in self.sessions.values():
                    if session["user_id"] == user_id:
                        session["revoked_at"] = "now"
                return dict(user)
        return None

    def delete_user(self, user_id):
        for username, user in list(self.users.items()):
            if user["id"] == user_id:
                self.memberships = {
                    key: role
                    for key, role in self.memberships.items()
                    if key[0] != user_id
                }
                for session in self.sessions.values():
                    if session["user_id"] == user_id:
                        session["revoked_at"] = "now"
                return self.users.pop(username)
        return None

    def get_project(self, project_id):
        project = self.projects.get(project_id)
        return None if project is None else dict(project)

    def get_project_by_key(self, project_key):
        for project in self.projects.values():
            if project["project_key"] == str(project_key).lower():
                return dict(project)
        return None

    def create_project(self, project_key, **kwargs):
        normalized_key = str(project_key).strip().lower()
        project = {
            "id": f"project-{len(self.projects) + 1}",
            "project_key": normalized_key,
            "project_name": kwargs.get("project_name") or normalized_key,
            "description": kwargs.get("description"),
            "kvstore_root_path": kwargs.get("kvstore_root_path"),
            "is_active": bool(kwargs.get("is_active", True)),
            "metadata": dict(kwargs.get("metadata") or {}),
        }
        self.projects[project["id"]] = project
        return dict(project)

    def add_project_member(self, user_id, project_id, *, role="viewer", metadata=None):
        self.memberships[(user_id, project_id)] = role
        return {
            "user_id": user_id,
            "project_id": project_id,
            "role": role,
            "metadata": dict(metadata or {}),
        }

    def get_project_membership(self, user_id, project_id):
        role = self.memberships.get((user_id, project_id))
        if role is None:
            return None
        project = self.get_project(project_id)
        user = self.get_user(user_id)
        return {
            "user_id": user_id,
            "project_id": project_id,
            "role": role,
            "username": None if user is None else user["username"],
            "project_key": None if project is None else project["project_key"],
            "project_name": None if project is None else project["project_name"],
        }

    def list_user_project_memberships(self, user_id):
        rows = []
        for (member_user_id, project_id), role in self.memberships.items():
            if member_user_id != user_id:
                continue
            project = self.get_project(project_id)
            if project is None:
                continue
            rows.append({
                "user_id": user_id,
                "project_id": project_id,
                "role": role,
                "metadata": {},
                "project_key": project["project_key"],
                "project_name": project["project_name"],
                "project_is_active": project.get("is_active", True),
            })
        return sorted(rows, key=lambda row: row["project_key"])

    def remove_project_member(self, user_id, project_id):
        role = self.memberships.pop((user_id, project_id), None)
        if role is None:
            return None
        for session in self.sessions.values():
            if session["user_id"] == user_id and session.get("project_id") == project_id:
                session["revoked_at"] = "now"
        return {"user_id": user_id, "project_id": project_id, "role": role, "metadata": {}}

    def deactivate_project(self, project_id, *, metadata=None):
        project = self.projects.get(project_id)
        if project is None:
            return None
        project["is_active"] = False
        project["metadata"] = {**dict(project.get("metadata") or {}), **dict(metadata or {})}
        return dict(project)

    def list_user_projects(self, user_id, **kwargs):
        return [
            {**self.projects[project_id], "membership_role": role}
            for (member_user_id, project_id), role in self.memberships.items()
            if member_user_id == user_id
        ]

    def list_projects(self, **kwargs):
        active_only = kwargs.get("active_only", True)
        user_id = kwargs.get("user_id")
        if user_id is not None:
            return [
                project for project in self.list_user_projects(user_id)
                if not active_only or project.get("is_active")
            ]
        return [
            dict(project)
            for project in self.projects.values()
            if not active_only or project.get("is_active")
        ]

    def create_session(self, user_id, project_id, **kwargs):
        user = self.get_user(user_id)
        if user is None:
            raise ValueError("missing user")
        if project_id is None:
            if not kwargs.get("allow_projectless") and not user.get("is_admin"):
                raise PermissionError("Only user admins may create a session without a project.")
        elif not user.get("is_admin") and (user_id, project_id) not in self.memberships:
            raise PermissionError("User is not a member of the requested project.")
        token = f"token-{len(self.sessions) + 1}"
        session = {
            "id": f"session-{len(self.sessions) + 1}",
            "user_id": user_id,
            "project_id": project_id,
            "token_hash": f"hash-{token}",
            "user_agent": kwargs.get("user_agent"),
            "remote_addr": kwargs.get("remote_addr"),
            "ttl_seconds": kwargs.get("ttl_seconds"),
            "expires_at": "2099-01-01T00:00:00Z",
            "revoked_at": None,
        }
        self.sessions[token] = session
        return {"token": token, "session": session}

    def get_session(self, token, **kwargs):
        session = self.sessions.get(token)
        if session is None or session.get("revoked_at"):
            return None
        user = self.get_user(session["user_id"])
        project = None if session["project_id"] is None else self.get_project(session["project_id"])
        if session["project_id"] is not None and (project is None or not project.get("is_active", True)):
            return None
        role = self.memberships.get((session["user_id"], session["project_id"]))
        if session["project_id"] is not None and user and user.get("is_admin") and role is None:
            role = "admin"
        return {
            **session,
            "username": user["username"],
            "display_name": user["display_name"],
            "is_admin": user["is_admin"],
            "project_key": None if project is None else project["project_key"],
            "project_name": None if project is None else project["project_name"],
            "project_role": role,
        }

    def revoke_session(self, token):
        session = self.sessions.get(token)
        if session is None:
            return None
        session["revoked_at"] = "now"
        return dict(session)

    def connect(self):
        raise AssertionError("API unit tests should not open a database connection.")


class FakeKVStore:
    initialized = True

    def __init__(self, root_path="/tmp/pelagia-kv", total_stored_blobs=3, total_sqlite_file_bytes=4096):
        self.deleted_keys = []
        self.root_path = root_path
        self.total_stored_blobs = total_stored_blobs
        self.total_sqlite_file_bytes = total_sqlite_file_bytes

    def status(self):
        return {
            "root_path": self.root_path,
            "initialized": True,
            "total_stored_blobs": self.total_stored_blobs,
            "total_sqlite_file_bytes": self.total_sqlite_file_bytes,
        }

    def check_health(self):
        return {"healthy": True, "errors": [], "warnings": []}

    def key_delete(self, key):
        self.deleted_keys.append(key)


class FakeKVStore2Status:
    initialized = True

    def __init__(self, root_path="/tmp/pelagia-kv2"):
        self.root_path = root_path

    def status(self, *, deep=False):
        return {
            "root_path": self.root_path,
            "initialized": True,
            "layout": "sqlite-index-blob-shard",
            "total_index_file_bytes": 128,
            "total_blob_file_bytes": 2048,
            "deep": deep,
        }

    def check_health(self):
        return {"healthy": True, "errors": [], "warnings": []}


class FakeOracle:
    method_name = "oracle_builder:test-refiner"

    def get_model(self, artifact_id):
        return {"artifact_id": artifact_id, "fingerprint_sha256": "f" * 64,
                "capabilities": {"model_task": "segmentation", "request_task": "mask_refinement",
                                 "required_inputs": ["image", "candidate_mask"], "default_outputs": ["mask"]}}

    def list_models(self, *, task="segmentation"):
        return [
            {
                "artifact_id": "test-refiner",
                "fingerprint_sha256": "f" * 64,
                "name": "Test refiner",
                "status": "complete",
                "task": task,
            }
        ]

    def health(self):
        return {"enabled": True, "status": "ready"}

    def refine_batch(self, inputs):
        return [
            RoiRefinementPrediction(
                mask=np.asarray(item.candidate_mask),
                metadata={"oracle_model": {"artifact_id": "artifact-test"}},
            )
            for item in inputs
        ]


def make_client(*, auth_enabled=False):
    config = CoreConfig()
    config.auth.enabled = auth_enabled
    config.auth.dev_project_key = "default"
    config.logging.log_path = Path(tempfile.mkdtemp(prefix="pelagia-api-test-output-"))
    config.kvstore.root_path = Path(tempfile.mkdtemp(prefix="pelagia-api-test-kvstore-"))
    app = create_app(config)
    repository = FakeRepository()
    kvstore = FakeKVStore()
    app.state.config = config
    app.state.context = AppContext(
        config=config,
        repository=repository,
        kvstore=kvstore,
        oracle=FakeOracle(),
    )
    app.state.context._project_kvstores["project-1"] = kvstore
    return TestClient(app), repository, kvstore


def test_api_uses_configured_proxy_root_path():
    config = CoreConfig()
    config.api.root_path = "/pelagia-api"

    app = create_app(config)

    assert app.app.root_path == "/pelagia-api"


def auth_headers(client, *, username="ada", project_key="default"):
    response = client.post(
        "/auth/login",
        json={"username": username, "password": "secret", "project_key": project_key},
    )
    assert response.status_code == 200
    return {"Authorization": f"Bearer {response.json()['token']}"}


def test_project_datastore_update_queues_saved_policy_with_management_scope():
    client, repository, _ = make_client(auth_enabled=True)
    queued = []
    job = {"id": "storage-job-1", "project_id": "project-2", "stage": "storage_reencode", "status": "queued"}
    repository.latest_project_storage_reencode_job = lambda project_id: job if project_id == "project-2" and queued else None

    def enqueue(**kwargs):
        queued.append(kwargs)
        return job, True

    repository.enqueue_project_storage_reencode = enqueue
    repository.has_online_worker_capability = lambda capability: False
    editor_headers = auth_headers(client)
    assert client.post("/projects/other/storage-reencode", headers=editor_headers).status_code == 403

    admin_headers = auth_headers(client, username="admin")
    response = client.post("/projects/other/storage-reencode", headers=admin_headers)
    assert response.status_code == 200
    assert response.json()["job"]["stage"] == "storage_reencode"
    assert response.json()["worker_available"] is False
    assert queued[0]["project_id"] == "project-2"
    assert queued[0]["policy"] == {
        "frame_encoding": "jpg", "frame_quality": 75,
        "small_roi_encoding": "zstd", "large_roi_encoding": "zstd",
        "large_roi_min_pixels": 1000, "roi_quality": 75,
        "mask_encoding": "zstd", "packed_roi": True,
    }
    assert client.get("/projects/other/storage-reencode", headers=admin_headers).json()["job"]["id"] == "storage-job-1"
    assert client.post("/jobs", headers=editor_headers, json={
        "stage": "storage_reencode", "payload": {"policy": {}},
    }).status_code == 403


def test_project_storage_usage_is_project_scoped_and_reports_physical_store_size():
    client, repository, _ = make_client(auth_enabled=True)
    store = FakeKVStore(root_path="/tmp/other-store", total_sqlite_file_bytes=8192)
    client.app.state.context._project_kvstores["project-2"] = store
    editor_headers = auth_headers(client)
    assert client.get("/projects/other/storage-usage", headers=editor_headers).status_code == 403

    admin_headers = auth_headers(client, username="admin")
    response = client.get("/projects/other/storage-usage", headers=admin_headers)
    assert response.status_code == 200
    assert response.json() == {"project_id": "project-2", "kvstore_file_bytes": 8192}


def test_registry_open_queues_project_scoped_transfer_job(tmp_path):
    client, repository, _ = make_client()
    client.app.state.config.file_browser.root_path_import_dir = tmp_path
    source = tmp_path / "dataset.sqlite"
    source.write_bytes(b"queued-validation-happens-in-worker")

    response = client.post("/registry/dataset/open", json={"path": str(source)})

    assert response.status_code == 202
    assert response.json()["job"]["stage"] == PipelineStage.REGISTRY_LOAD.value
    queued = repository.created_jobs[-1]
    assert queued["project_id"] == "project-1"
    assert queued["payload"]["source_path"] == str(source)
    assert queued["payload"]["owner_username"] == "dev"


def test_registry_workspace_catalog_and_activation(monkeypatch):
    from Pelagia.api.routes import registry as registry_routes

    client, _, _ = make_client()
    visible = [{"workspace_id": "workspace-1", "name": "catalog", "is_active": False}]
    activated = {"workspace_id": "workspace-1", "name": "catalog", "stats": {"total": 3}}
    monkeypatch.setattr(registry_routes.RegistryWorkspaceService, "list_workspaces", lambda self: visible)
    monkeypatch.setattr(
        registry_routes.RegistryWorkspaceService,
        "activate_workspace",
        lambda self, workspace_id: activated if workspace_id == "workspace-1" else (_ for _ in ()).throw(KeyError(workspace_id)),
    )

    response = client.get("/registry/workspaces")
    assert response.status_code == 200
    assert response.json() == {"workspaces": visible}
    response = client.post("/registry/workspaces/workspace-1/activate")
    assert response.status_code == 200
    assert response.json() == activated
    assert client.post("/registry/workspaces/missing/activate").status_code == 404


def test_registry_upload_streams_sqlite_and_cleans_invalid_files(tmp_path):
    client, _, _ = make_client()
    client.app.state.config.file_browser.root_path_import_dir = tmp_path
    payload = b"SQLite format 3\x00" + bytes(100)
    response = client.post("/registry/dataset/upload?filename=rois.sqlite", content=payload)
    assert response.status_code == 201
    uploaded = Path(response.json()["path"])
    assert uploaded.is_relative_to(tmp_path)
    assert uploaded.read_bytes() == payload
    assert client.post("/registry/dataset/upload?filename=rois.txt", content=payload).status_code == 422
    assert client.post("/registry/dataset/upload", content=b"not sqlite").status_code == 400
    assert list(uploaded.parent.iterdir()) == [uploaded]


def test_registry_transfer_routes_require_project_access(tmp_path):
    client, repository, _ = make_client(auth_enabled=True)
    client.app.state.config.file_browser.root_path_import_dir = tmp_path
    for route in ("/registry/files", "/registry/dataset/download"):
        assert client.get(route).status_code == 401
    assert client.post("/registry/dataset/upload", content=b"SQLite format 3\x00").status_code == 401
    headers = auth_headers(client)
    repository.memberships[("user-1", "project-1")] = "viewer"
    assert client.post("/registry/dataset/upload", headers=headers, content=b"SQLite format 3\x00").status_code == 403
    assert not (tmp_path / "registry-uploads").exists()


def test_registry_upload_paths_are_user_and_project_scoped(tmp_path, monkeypatch):
    client, _, _ = make_client(auth_enabled=True)
    client.app.state.config.file_browser.root_path_import_dir = tmp_path
    owner = auth_headers(client, username="admin")
    other_project = auth_headers(client, username="admin", project_key="other")
    other_user = auth_headers(client, username="ada")
    response = client.post("/registry/dataset/upload", headers=owner, content=b"SQLite format 3\x00")
    assert response.status_code == 201
    path = Path(response.json()["path"])
    shared = tmp_path / "shared.sqlite"
    shared.write_bytes(b"shared")
    alias = tmp_path / "alias.sqlite"
    alias.symlink_to(path)
    escaped = path.parent / "escaped.sqlite"
    escaped.symlink_to(shared)
    preview_route = "/v2/roi-interchange/imports/preview"
    submit_route = "/v2/roi-interchange/imports"
    preview_body = {"source_path": str(path)}
    submit_body = {
        **preview_body,
        "request_id": "00000000-0000-4000-8000-000000000001",
        "source_sha256": "0" * 64,
        "collection_name": "Uploaded collection",
    }
    # The owner's upload passes admission and reaches scientific validation;
    # this tiny header-only fixture is intentionally not a complete archive.
    assert client.post(preview_route, headers=owner, json=preview_body).status_code == 422
    submitted = []

    def submit_import(_self, **options):
        submitted.append(options)
        return {"id": "import-1"}, {"id": "job-1"}, "created"

    monkeypatch.setattr(
        "Pelagia.api.routes.v2_roi_interchange.RoiInterchangeRepository.submit_import",
        submit_import,
    )
    assert client.post(submit_route, headers=owner, json=submit_body).status_code == 202
    assert submitted[0]["source_path"] == str(path.resolve())
    assert submitted[0]["project_id"] == "project-1"
    assert client.post(
        preview_route, headers=owner, json={"source_path": str(shared)}
    ).status_code == 422
    assert client.post(
        preview_route, headers=owner, json={"source_path": str(escaped)}
    ).status_code == 403
    assert client.post(
        preview_route, headers=owner, json={"source_path": str(alias)}
    ).status_code == 403
    dotted = path.parent / ".." / path.parent.name / path.name
    assert client.post(
        preview_route, headers=owner, json={"source_path": str(dotted)}
    ).status_code == 403
    for headers in (other_user, other_project):
        for stage in (PipelineStage.REGISTRY_LOAD, PipelineStage.REGISTRY_EXPORT, PipelineStage.REGISTRY_GENERATE):
            assert client.post("/jobs", headers=headers, json={"stage": stage.value,
                "payload": {"source_path": str(path), "owner_username": "admin"}}).status_code == 403
        for route in ("/registry/import/preview", "/registry/import/execute", "/registry/dataset/open"):
            assert client.post(route, headers=headers, json={"path": str(path)}).status_code == 403
        assert client.get("/registry/files", headers=headers, params={"path": str(path.parent)}).status_code == 403
        listing = client.get("/registry/files", headers=headers, params={"path": str(path.parent.parent)})
        assert listing.status_code == 200
        assert listing.json()["entries"] == []
        listing = client.get("/registry/files", headers=headers).json()
        assert "shared.sqlite" in [entry["name"] for entry in listing["entries"]]
        assert "alias.sqlite" not in [entry["name"] for entry in listing["entries"]]
        assert client.post("/registry/dataset/open", headers=headers, json={"path": str(alias)}).status_code == 403
        assert client.post(preview_route, headers=headers, json=preview_body).status_code == 403
        assert client.post(submit_route, headers=headers, json=submit_body).status_code == 403
        assert client.post(
            preview_route, headers=headers, json={"source_path": str(alias)}
        ).status_code == 403
        # Ordinary configured-root sources remain explicitly shared.
        assert client.post(
            preview_route, headers=headers, json={"source_path": str(shared)}
        ).status_code == 422
    assert len(submitted) == 1
    assert client.get("/registry/files", headers=owner, params={"path": str(path.parent)}).json()["entries"][0]["name"] == path.name


def test_registry_download_scopes_snapshot_and_removes_temporary_file(monkeypatch):
    from Pelagia.services import registry_download

    client, repository, _ = make_client()
    captured = {}

    def snapshot(repo, destination, **scope):
        assert repo is repository
        captured.update(scope, destination=destination)
        destination.write_bytes(b"portable snapshot")

    monkeypatch.setattr(registry_download, "snapshot_sqlite_workspace", snapshot)
    response = client.get("/registry/dataset/download")
    assert response.status_code == 200
    assert response.content == b"portable snapshot"
    assert 'attachment;' in response.headers['content-disposition']
    assert captured["project_id"] == "project-1"
    assert captured["owner_username"] == "dev"
    assert not captured["destination"].exists()


def test_registry_download_removes_snapshot_when_http_shutdown_cancels_send(tmp_path):
    from Pelagia.api.routes.registry import _TemporaryFileResponse

    snapshot = tmp_path / "snapshot.sqlite"
    snapshot.write_bytes(b"portable snapshot")
    response = _TemporaryFileResponse(snapshot)

    async def canceled_transfer() -> None:
        async def receive():
            return {"type": "http.disconnect"}

        async def send(message):
            if message["type"] == "http.response.body":
                raise asyncio.CancelledError

        scope = {
            "type": "http",
            "method": "GET",
            "path": "/registry/dataset/download",
            "raw_path": b"/registry/dataset/download",
            "root_path": "",
            "scheme": "http",
            "query_string": b"",
            "headers": [],
            "client": ("127.0.0.1", 1),
            "server": ("127.0.0.1", 2),
            "asgi": {"version": "3.0", "spec_version": "2.4"},
        }
        with pytest.raises(asyncio.CancelledError):
            await response(scope, receive, send)

    asyncio.run(canceled_transfer())
    assert not snapshot.exists()


def test_registry_download_cleans_failed_snapshot(monkeypatch):
    from Pelagia.services import registry_download
    from Pelagia.services.registry_transfer import RegistryTransferError

    client, _, _ = make_client()
    paths = []

    def snapshot(repo, destination, **scope):
        paths.append(destination)
        raise RegistryTransferError("No Registry dataset is loaded")

    monkeypatch.setattr(registry_download, "snapshot_sqlite_workspace", snapshot)
    assert client.get("/registry/dataset/download").status_code == 400
    assert not paths[0].exists()


def test_registry_import_routes_scope_destination_and_forward_preview_guards(tmp_path, monkeypatch):
    from Pelagia.services import registry_import

    client, repository, _ = make_client()
    client.app.state.config.file_browser.root_path_import_dir = tmp_path
    source = tmp_path / "source.sqlite"
    source.write_bytes(b"SQLite format 3\x00")
    captured = []

    def operation(repo, path, **options):
        assert repo is repository
        assert path == source
        captured.append(options)
        return {"workspace_id": "target"}

    monkeypatch.setattr(registry_import, "preview_sqlite_import", operation)
    monkeypatch.setattr(registry_import, "import_sqlite_into_workspace", operation)
    body = {"path": str(source), "workspace_id": "target"}
    assert client.post("/registry/import/preview", json=body).json() == {"workspace_id": "target"}
    assert captured[-1] == {"project_id": "project-1", "owner_username": "dev", "workspace_id": "target"}
    body.update(expected_source_sha256="expected-digest", duplicate_policy="merge", duplicate_actions={"roi": "skip"})
    assert client.post("/registry/import/execute", json=body).status_code == 200
    assert captured[-1]["expected_source_sha256"] == "expected-digest"
    assert captured[-1]["include_labels"] is True
    assert captured[-1]["include_evidence"] is True
    assert captured[-1]["workspace_id"] == "target"
    assert captured[-1]["duplicate_actions"] == {"roi": "skip"}
    assert client.post("/registry/import/execute", json={**body, "duplicate_policy": "overwrite"}).status_code == 422
    assert client.post("/registry/import/preview", json={"path": str(tmp_path.parent / "outside.sqlite")}).status_code == 403
    from oracle_data_contracts.datasets import DatasetSchemaError

    def invalid(*args, **kwargs):
        raise DatasetSchemaError("Unsupported dataset schema")

    monkeypatch.setattr(registry_import, "preview_sqlite_import", invalid)
    rejected = client.post("/registry/import/preview", json=body)
    assert rejected.status_code == 400
    assert rejected.json()["detail"] == "Unsupported dataset schema"


def test_registry_roi_geometry_and_mask_routes_use_revision_tokens(monkeypatch):
    from Pelagia.api.routes import registry as registry_routes

    client, _, _ = make_client()
    calls = []
    monkeypatch.setattr(
        registry_routes.RegistryWorkspaceService,
        "update_geometry",
        lambda self, item_id, bbox, *, expected_updated_at=None: calls.append(
            ("geometry", item_id, bbox, expected_updated_at)
        ) or {"item_id": item_id, "bbox": bbox, "updated_at": "new"},
    )
    monkeypatch.setattr(
        registry_routes.RegistryWorkspaceService,
        "mask_layers",
        lambda self, item_id: {"candidate": None, "current": None},
    )
    monkeypatch.setattr(
        registry_routes.RegistryWorkspaceService,
        "save_mask_revision",
        lambda self, item_id, payload, **values: calls.append(("mask", item_id, payload, values)) or {
            "annotation_id": "mask-annotation", "asset_id": "mask-asset", "updated_at": "new"
        },
    )

    geometry = client.patch("/registry/items/item-1/geometry", json={
        "bbox": {"x": 4, "y": 8, "w": 12, "h": 16}, "expected_updated_at": "old",
    })
    assert geometry.status_code == 200
    assert calls[0] == ("geometry", "item-1", {"x": 4, "y": 8, "w": 12, "h": 16}, "old")
    assert client.get("/registry/items/item-1/masks").json() == {"candidate": None, "current": None}

    import base64
    saved = client.post("/registry/items/item-1/masks", json={
        "mask_png_base64": base64.b64encode(b"png-bytes").decode(),
        "expected_current_annotation_id": None,
    })
    assert saved.status_code == 201
    assert calls[1][0:3] == ("mask", "item-1", b"png-bytes")
    assert calls[1][3]["expected_current_annotation_id"] is None
    assert client.post("/registry/items/item-1/masks", json={"mask_png_base64": "eA=="}).status_code == 422

    from Pelagia.services.registry_transfer import RegistryTransferError
    monkeypatch.setattr(
        registry_routes.RegistryWorkspaceService,
        "update_geometry",
        lambda *args, **kwargs: (_ for _ in ()).throw(RegistryTransferError("Item geometry changed; reload before saving")),
    )
    assert client.patch("/registry/items/item-1/geometry", json={
        "bbox": {"x": 4, "y": 8, "w": 12, "h": 16}, "expected_updated_at": "old",
    }).status_code == 409


def test_curation_registry_dataset_preview_and_generation_are_consistent(tmp_path, monkeypatch):
    from Pelagia.api.routes import curation as curation_routes

    client, repository, _ = make_client()
    client.app.state.config.file_browser.root_path_import_dir = tmp_path
    calls = []

    def preview(repository_value, **values):
        calls.append(values)
        return {
            "matching_count": 1001, "selected_count": 3, "payload_bytes": 900,
            "estimated_sqlite_bytes": 1_055_000, "subsample_ratio": 500,
        }

    monkeypatch.setattr(curation_routes, "preview_registry_dataset", preview)
    body = {
        "selection": {
            "annotation_state": "labeled", "review_state": "verified",
            "evidence_state": "available", "min_area": 20, "max_area": 200,
        },
        "subsample_ratio": 500,
    }
    response = client.post("/curation/registry-datasets/preview", json=body)
    assert response.status_code == 200
    assert response.json()["selected_count"] == 3

    destination = tmp_path / "curated.sqlite"
    response = client.post(
        "/curation/registry-datasets",
        json={**body, "name": "Curated export", "path": str(destination)},
    )
    assert response.status_code == 202
    assert response.json()["job"]["stage"] == PipelineStage.REGISTRY_GENERATE.value
    queued = repository.created_jobs[-1]
    assert queued["payload"]["selection"] == {**body["selection"], "asset_ids": []}
    assert queued["payload"]["subsample_ratio"] == 500
    assert queued["payload"]["selected_count"] == 3
    assert queued["payload"]["destination_path"] == str(destination)
    assert len(calls) == 2


def test_curation_api_keeps_model_evidence_and_human_actions_explicit():
    client, repository, _ = make_client()
    def evidence_model(artifact_id):
        task = {"roi-clusters": "clustering", "roi-embeddings": "embedding"}.get(
            artifact_id, "classification"
        )
        return {"artifact_id": artifact_id, "fingerprint_sha256": "f" * 64,
                "capabilities": {"model_task": task, "request_task": "classification"}}
    client.app.state.context.oracle.get_model = evidence_model
    label = {"id": "label-1", "name": "copepod", "display_name": "Copepod"}
    roi = {
        "id": "refined-det-1",
        "predicted_label_id": "label-1",
        "predicted_label_name": "Copepod",
        "confidence": 0.91,
        "captured_at": "2026-08-21T18:04:05.125000Z",
        "total_count": 1,
    }
    actions = []
    listing_calls = []
    target_calls = []
    repository.list_curation_labels = lambda **_: [label]
    repository.list_curation_rois = lambda **values: listing_calls.append(values) or {
        "items": [dict(roi)], "total": 1, "limit": 120, "offset": 0
    }
    repository.get_curation_roi = lambda roi_id, **_: {
        **roi, "id": roi_id, "annotations": [], "reviews": [], "evidence": []
    }
    repository.assign_curation_labels = lambda **values: actions.append(("assign", values)) or [
        {"id": "annotation-1", "label_id": values["label_id"]}
    ]
    repository.review_curation_annotations = lambda **values: actions.append(("review", values)) or [
        {"id": "review-1", "decision": values["decision"]}
    ]
    repository.remove_curation_labels = lambda **values: actions.append(("remove", values)) or [
        {"id": "annotation-1", "status": "deprecated"}
    ]
    repository.count_classification_targets = lambda **values: target_calls.append(values) or 1
    repository.import_curation_label_dictionary = lambda **values: {
        "dictionary_key": values["dictionary"]["key"],
        "created_count": values["dictionary"]["selectable_count"],
        "updated_count": 0,
        "labels": [label],
    }

    options = client.get("/curation/options")
    imported = client.post("/curation/labels/import-defaults")
    listing = client.get(
        "/curation/rois?evidence_state=available&label_id=label-1&label_source=prediction"
    )
    annotation = client.post(
        "/curation/annotations",
        json={
            "roi_ids": ["refined-det-1"],
            "label_id": "label-1",
            "suggested_by_evidence_id": "evidence-1",
        },
    )
    review = client.post(
        "/curation/reviews",
        json={"roi_ids": ["refined-det-1"], "decision": "verified"},
    )
    removal = client.post(
        "/curation/annotations/remove",
        json={"roi_ids": ["refined-det-1"]},
    )
    queued = client.post(
        "/curation/classification-jobs",
        json={"roi_ids": ["refined-det-1"], "model_ref": "test-refiner"},
    )
    preview = client.post(
        "/curation/classification-targets/preview",
        json={
            "model_ref": "test-refiner",
            "selection": {
                "asset_ids": ["asset-1"],
                "evidence_state": "missing_model",
                "annotation_state": "unlabeled",
            },
        },
    )
    clustering_job = client.post(
        "/curation/clustering-jobs",
        json={"roi_ids": ["refined-det-1"], "model_ref": "roi-clusters"},
    )
    clustering_preview = client.post(
        "/curation/clustering-targets/preview",
        json={"model_ref": "roi-clusters", "roi_ids": ["refined-det-1"]},
    )
    embedding_job = client.post(
        "/curation/embedding-jobs",
        json={"roi_ids": ["refined-det-1"], "model_ref": "roi-embeddings"},
    )
    embedding_preview = client.post(
        "/curation/embedding-targets/preview",
        json={"model_ref": "roi-embeddings", "roi_ids": ["refined-det-1"]},
    )

    assert options.status_code == 200
    assert options.json()["oracle"]["available_model_count"] == 1
    assert options.json()["oracle"]["available_embedding_model_count"] == 1
    assert options.json()["models"][0]["artifact_id"] == "test-refiner"
    assert options.json()["embedding_models"][0]["task"] == "embedding"
    assert options.json()["default_label_dictionary"]["key"] == "pelagia-core@0.1.1"
    assert imported.status_code == 200
    assert imported.json()["dictionary_key"] == "pelagia-core@0.1.1"
    assert options.json()["ownership"] == {
        "human_ground_truth": "pelagia",
        "model_execution": "oracle_builder",
        "review_interface": "pelagiaview",
    }
    assert listing.json()["items"][0]["thumbnail_url"].startswith("/refined-detections/")
    assert listing.json()["items"][0]["captured_at"] == "2026-08-21T18:04:05.125000Z"
    assert listing_calls[0]["label_id"] == "label-1"
    assert listing_calls[0]["label_source"] == "prediction"
    assert annotation.status_code == review.status_code == removal.status_code == 200
    assert [action[0] for action in actions] == ["assign", "review", "remove"]
    assert actions[0][1]["suggested_by_evidence_id"] == "evidence-1"
    assert queued.status_code == 202
    assert queued.json()["job"]["stage"] == PipelineStage.CLASSIFY.value
    assert queued.json()["target_count"] == 1
    assert queued.json()["selection"]["evidence_state"] == "all"
    assert preview.status_code == 200
    assert preview.json()["target_count"] == 1
    assert target_calls[1]["selection"]["evidence_state"] == "missing_model"
    assert target_calls[1]["selection"]["asset_ids"] == ["asset-1"]
    assert clustering_job.status_code == 202
    assert clustering_job.json()["evidence_kind"] == "clustering"
    assert clustering_preview.status_code == 200
    assert clustering_preview.json()["evidence_kind"] == "clustering"
    assert embedding_job.status_code == 202
    assert embedding_job.json()["evidence_kind"] == "embedding"
    assert embedding_preview.status_code == 200
    assert embedding_preview.json()["evidence_kind"] == "embedding"
    assert target_calls[-3]["evidence_kind"] == "clustering"
    assert target_calls[-1]["evidence_kind"] == "embedding"


def test_curation_options_supports_embedding_only_oracle_catalog():
    client, repository, _ = make_client()

    class EmbeddingOnlyOracle:
        def list_models(self, *, task="segmentation"):
            return ([{"alias": "embedding-v1", "available": True, "task": task}]
                    if task == "embedding" else [])

    client.app.state.context.oracle = EmbeddingOnlyOracle()
    repository.list_curation_labels = lambda **_: []

    response = client.get("/curation/options")

    assert response.status_code == 200
    body = response.json()
    assert body["oracle"]["status"] == "ready"
    assert "error" not in body["oracle"]
    assert body["oracle"]["available_embedding_model_count"] == 1
    assert body["embedding_models"] == [{"alias": "embedding-v1", "available": True, "task": "embedding"}]


def test_curation_feature_space_api_keeps_evidence_sources_and_clusters_scoped(monkeypatch):
    from Pelagia.api.routes import curation as curation_routes

    client, _, _ = make_client()
    calls = []

    class FakeFeatureSpaceService:
        def __init__(self, context, *, project_id):
            assert project_id == "project-1"

        def sources(self):
            return [{"source_key": "classification:run-1", "source_kind": "classification"}]

        def browse_rois(self, **values):
            calls.append(("browse", values))
            return {"items": [{"id": "refined-det-1"}], **values}

        def similar_rois(self, **values):
            calls.append(("similar", values))
            return {
                "items": [{"id": "refined-det-1", "similarity": 1.0, "is_reference": True}],
                "reference_roi_id": values["roi_id"],
                "source_key": values["source_key"],
                "comparison": "cosine_similarity",
                "minimum": values["minimum"],
                "candidate_count": 1,
                "total_vector_count": 1,
                "scanned_vector_count": 1,
                "search_scope": "full_source",
                "readable_embedding_count": 1,
                "unreadable_embedding_count": 0,
                "limit": values["limit"],
            }

        def umap_rois(self, **values):
            calls.append(("umap", values))
            return {
                "items": [{"id": "refined-det-1", "umap_coordinates": [0.1] * 10}],
                "source_key": values["source_key"],
                "projection": "umap",
                "component_count": 10,
            }

        def clusters(self, **values):
            calls.append(("clusters", values))
            return {
                "items": [{"cluster_id": "cluster-a", "roi_count": 1}],
                **values,
                "organization_kind": "self_supervised_clusters",
                "group_ids": "run_local",
            }

        def cluster_members(self, **values):
            calls.append(("members", values))
            return {
                "items": [{"id": "refined-det-1", "cluster_id": values["cluster_id"]}],
                "total": 1,
                **values,
                "organization_kind": "self_supervised_clusters",
                "group_ids": "run_local",
            }

    monkeypatch.setattr(curation_routes, "FeatureSpaceService", FakeFeatureSpaceService)

    sources = client.get("/curation/feature-space/sources")
    browse = client.get("/curation/feature-space/rois?source_key=classification:run-1")
    similar = client.get(
        "/curation/feature-space/similar/refined-det-1?source_key=classification:run-1&minimum=0.5"
    )
    umap = client.get("/curation/feature-space/umap?source_key=classification:run-1&min_cluster_size=7&min_samples=3&cluster_selection_epsilon=0.15")
    clusters = client.get("/curation/feature-space/clusters?source_key=clustering:run-2")
    members = client.get(
        "/curation/feature-space/clusters/cluster-a/rois?source_key=clustering:run-2"
    )

    assert sources.json()["sources"][0]["source_key"] == "classification:run-1"
    assert browse.status_code == similar.status_code == clusters.status_code == members.status_code == 200
    assert umap.status_code == 410
    assert browse.json()["items"][0]["thumbnail_url"].startswith("/refined-detections/")
    assert similar.json()["items"][0]["thumbnail_url"].startswith("/refined-detections/")
    assert members.json()["items"][0]["roi_url"].startswith("/refined-detections/")
    assert calls == [
        ("browse", {"source_key": "classification:run-1", "limit": 120, "offset": 0, "sort_by": "original"}),
        ("similar", {"roi_id": "refined-det-1", "source_key": "classification:run-1", "limit": 80, "minimum": 0.5, "offset": 0}),
        ("clusters", {"source_key": "clustering:run-2"}),
        ("members", {"source_key": "clustering:run-2", "cluster_id": "cluster-a", "limit": 120, "offset": 0}),
    ]


def test_curation_feature_space_analysis_queues_a_stable_ephemeral_job():
    client, repository, _ = make_client()
    calls = []

    def enqueue_feature_space_analysis(**values):
        calls.append(values)
        return (
            {
                "id": "analysis-job-1",
                "project_id": values["project_id"],
                "stage": PipelineStage.FEATURE_SPACE_ANALYSIS.value,
                "status": "queued",
                "payload": values["payload"],
            },
            "queued",
        )

    repository.enqueue_feature_space_analysis = enqueue_feature_space_analysis
    payload = {
        "source_key": "classification:run-1",
        "min_cluster_size": 7,
        "min_samples": 3,
        "cluster_selection_epsilon": 0.15,
    }

    first = client.post("/curation/feature-space/umap/analysis", json=payload)
    second = client.post("/curation/feature-space/umap/analysis", json=payload)

    assert first.status_code == second.status_code == 202
    assert first.json()["ephemeral"] is True
    assert first.json()["disposition"] == "queued"
    assert first.json()["job"]["stage"] == PipelineStage.FEATURE_SPACE_ANALYSIS.value
    assert first.json()["cache_key"] == second.json()["cache_key"]
    assert len(first.json()["cache_key"]) == 64
    assert calls == [
        {
            "project_id": "project-1",
            "payload": {
                "analysis_version": 2,
                "source_key": "classification:run-1",
                "min_cluster_size": 7,
                "min_samples": 3,
                "cluster_selection_epsilon": 0.15,
                "cluster_selection_method": "eom",
                "cache_key": first.json()["cache_key"],
            },
            "submitted_by_user_id": "dev",
            "submitted_by_username": "dev",
            "force": False,
        },
        {
            "project_id": "project-1",
            "payload": {
                "analysis_version": 2,
                "source_key": "classification:run-1",
                "min_cluster_size": 7,
                "min_samples": 3,
                "cluster_selection_epsilon": 0.15,
                "cluster_selection_method": "eom",
                "cache_key": first.json()["cache_key"],
            },
            "submitted_by_user_id": "dev",
            "submitted_by_username": "dev",
            "force": False,
        },
    ]


def test_curation_feature_space_analysis_validates_source_and_queue_limit():
    client, repository, _ = make_client()

    invalid = client.post("/curation/feature-space/umap/analysis", json={"source_key": "not-a-source"})
    assert invalid.status_code == 422

    def queue_full(**_values):
        raise RuntimeError("At most two active feature-space analysis jobs are allowed per project.")

    repository.enqueue_feature_space_analysis = queue_full
    full = client.post("/curation/feature-space/umap/analysis", json={"source_key": "clustering:run-2"})
    assert full.status_code == 429
    assert "At most two" in full.json()["detail"]


def test_api_does_not_register_legacy_io_export_routes():
    client, _, _ = make_client()

    response = client.get("/io/export/options")

    assert response.status_code == 404


def test_api_queues_uuid_rooted_export_bundle():
    client, repository, _ = make_client(auth_enabled=True)
    headers = auth_headers(client, username="ada", project_key="default")

    options = client.get("/exports/options", headers=headers)
    estimate = client.post(
        "/exports/estimate",
        headers=headers,
        json={"products": ["raw_roi_statistics"], "asset_ids": ["asset-1"]},
    )
    response = client.post(
        "/exports",
        headers=headers,
        json={
            "products": ["raw_roi_statistics", "roi_evidence"],
            "formats": {"raw_roi_statistics": "sqlite"},
            "asset_ids": ["asset-1"],
            "filters": {"tag_ids": ["00000000-0000-0000-0000-000000000123"]},
            "roi_stage": "refined",
        },
    )

    assert options.status_code == 200
    assert estimate.status_code == 200
    assert estimate.json()["estimate"]["advisory"] is True
    assert "telemetry" in options.json()["products"]
    assert response.status_code == 202
    assert response.json()["job"]["stage"] == PipelineStage.EXPORT_BUNDLE.value
    assert repository.export_artifacts[0]["request"]["products"] == ["raw_roi_statistics", "roi_evidence"]
    assert repository.export_artifacts[0]["job_id"] == "job-new"
    assert repository.export_artifacts[0]["estimate"]["status"] == "pending"
    assert repository.export_artifacts[0]["request"]["filters"] == {
        "tag_ids": ["00000000-0000-0000-0000-000000000123"]
    }
    assert response.json()["estimate"]["status"] == "pending"


def test_api_lists_exports_with_lightweight_batched_job_summaries():
    client, repository, _ = make_client(auth_enabled=True)
    headers = auth_headers(client, username="ada", project_key="default")
    repository.export_artifacts = [
        {"id": "export-1", "project_id": "project-1", "job_id": "job-1", "status": "working", "request": {}},
        {"id": "export-2", "project_id": "project-1", "job_id": "job-2", "status": "queued", "request": {}},
    ]
    calls: list[dict] = []

    def list_jobs(**kwargs):
        calls.append(kwargs)
        return [
            {"id": "job-1", "status": "working", "progress": {"completed": 1, "total": 2}},
            {"id": "job-2", "status": "queued", "progress": {}},
        ]

    repository.list_jobs = list_jobs
    response = client.get("/exports", headers=headers)

    assert response.status_code == 200
    assert response.json()["exports"][0]["job"]["progress"] == {"completed": 1, "total": 2}
    assert response.json()["exports"][1]["job"]["status"] == "queued"
    assert calls == [{
        "project_id": "project-1", "job_ids": ["job-1", "job-2"], "limit": 2,
        "include_details": False, "include_progress": True,
    }]


def test_api_lists_system_status_without_live_database():
    client, repository, _ = make_client()

    response = client.get("/system/status")

    assert response.status_code == 200
    body = response.json()
    assert body["build"]["version"] == __version__
    assert "git_commit" in body["build"]
    assert body["database"]["ready"] is True
    assert body["database"]["migrations"]["pending_count"] == 0
    assert body["queue"] == {"queued": 2}
    assert body["workers"]["online"] == 1
    assert body["storage"]["cold"]["initialized"] is True
    assert body["storage"]["cold"]["total_sqlite_file_bytes"] == 4096
    assert body["storage"]["cold"]["total_file_bytes"] == 4096
    assert body["storage"]["cold"]["total_physical_file_bytes"] == 4096
    assert body["storage"]["cold"]["total_storage_file_bytes"] == 4096


def test_api_reports_system_usage_and_preserves_system_use_discovery():
    client, _, _ = make_client()

    usage_response = client.get("/system/usage")
    use_response = client.get("/system/use")

    assert usage_response.status_code == 200
    usage = usage_response.json()
    assert usage["host"]["hostname"]
    assert usage["cpu"]["logical_cpus"] is not None
    assert usage["memory"]["total_bytes"] is not None
    assert usage["storage"]["cold_storage"]["backend"] == "skerrykv"
    assert usage["storage"]["raw_assets_default"]["available"] is True
    assert "status" in usage["stress"]

    assert use_response.status_code == 200
    use = use_response.json()
    assert use["storage"].keys() == usage["storage"].keys()
    assert use["storage"]["cold_storage"]["endpoint"] == usage["storage"]["cold_storage"]["endpoint"]
    assert use["common_flows"]["system_usage"] == "GET /system/usage"


def test_api_system_usage_requires_authentication_but_not_admin():
    client, _, _ = make_client(auth_enabled=True)
    user_headers = auth_headers(client, username="ada", project_key="default")
    admin_headers = auth_headers(client, username="admin", project_key="default")

    assert client.get("/system/usage").status_code == 401
    assert client.get("/system/use").status_code == 401
    assert client.get("/system/usage", headers=user_headers).status_code == 200
    assert client.get("/system/use", headers=user_headers).status_code == 200
    assert client.get("/system/usage", headers=admin_headers).status_code == 200


def test_api_normalizes_kvstore2_system_status_size_fields():
    client, repository, _ = make_client()
    client.app.state.context.kvstore = FakeKVStore2Status()

    response = client.get("/system/status")

    assert response.status_code == 200
    kvstore = response.json()["storage"]["cold"]
    assert kvstore["layout"] == "sqlite-index-blob-shard"
    assert kvstore["total_index_file_bytes"] == 128
    assert kvstore["total_blob_file_bytes"] == 2048
    assert kvstore["total_file_bytes"] == 2176
    assert kvstore["total_physical_file_bytes"] == 2176
    assert kvstore["total_storage_file_bytes"] == 2176
    assert kvstore["total_sqlite_file_bytes"] == 2176


def test_api_lists_project_system_status_with_project_kvstore():
    client, repo, _ = make_client(auth_enabled=True)
    client.app.state.context._project_kvstores["project-2"] = FakeKVStore(
        root_path="/tmp/pelagia-kv/projects/project-2",
        total_stored_blobs=8,
    )
    repo.memberships[("user-1", "project-2")] = "viewer"
    headers = auth_headers(client, username="ada", project_key="default")

    unauthenticated = client.get("/system/status/other")
    response = client.get("/system/status/other", headers=headers)

    assert unauthenticated.status_code == 401
    assert response.status_code == 200
    body = response.json()
    assert body["project"]["project_key"] == "other"
    assert body["storage"]["cold"]["root_path"] == "/tmp/pelagia-kv/projects/project-2"
    assert body["storage"]["cold"]["total_stored_blobs"] == 8
    assert body["storage"]["cold"]["total_file_bytes"] == 4096
    assert body["queue"] == {"queued": 5}
    assert body["workers"]["online"] == 1


def test_api_project_system_status_requires_project_membership_or_admin():
    client, _, _ = make_client(auth_enabled=True)
    client.app.state.context._project_kvstores["project-2"] = FakeKVStore(
        root_path="/tmp/pelagia-kv/projects/project-2",
        total_stored_blobs=8,
    )
    user_headers = auth_headers(client, username="ada", project_key="default")
    admin_headers = auth_headers(client, username="admin", project_key="default")

    denied = client.get("/system/status/other", headers=user_headers)
    admin_response = client.get("/system/status/other", headers=admin_headers)
    missing = client.get("/system/status/missing-project", headers=admin_headers)

    assert denied.status_code == 403
    assert admin_response.status_code == 200
    assert admin_response.json()["project"]["project_key"] == "other"
    assert missing.status_code == 404


def test_api_project_system_status_does_not_initialize_missing_project_kvstore():
    client, repo, _ = make_client(auth_enabled=True)
    repo.projects["project-2"]["kvstore_root_path"] = "/storage/cruise-1"
    repo.memberships[("user-1", "project-2")] = "viewer"
    headers = auth_headers(client, username="ada", project_key="default")

    response = client.get("/system/status/other", headers=headers)

    assert response.status_code == 200
    body = response.json()
    assert body["project"]["project_key"] == "other"
    assert body["storage"]["cold"]["root_path"] == "/storage/cruise-1"
    assert body["storage"]["cold"]["initialized"] is False
    assert body["queue"] == {"queued": 5}


def test_api_exposes_system_config():
    client, repository, _ = make_client()

    response = client.get("/system/config")

    assert response.status_code == 200
    body = response.json()
    assert body["effective"]["database"]["schema_name"] == "pelagia"
    assert body["effective"]["processing"]["preprocessing"]["apply_mask"] is False
    assert "mask_augmentation" in body["effective"]["processing"]
    assert "roi_assembly" in body["effective"]["processing"]
    assert "roi_filter" in body["effective"]["processing"]
    assert "roi_recording" in body["effective"]["processing"]
    assert body["effective"]["processing"]["roi_recording"]["small_roi_encoding"] == "jpg"
    assert body["effective"]["processing"]["roi_recording"]["large_roi_encoding"] == "jpg"
    assert body["effective"]["kvstore"]["directory"]
    assert body["defaults"]["processing"]["video_ingest"]["n_tile"] == 1
    assert body["defaults"]["processing"]["preprocessing"]["mask_path"] is None


def test_api_exposes_system_capabilities():
    client, repository, _ = make_client()

    response = client.get("/system/capabilities")

    assert response.status_code == 200
    body = response.json()
    assert body["name"] == "Pelagia"
    assert body["version"] == __version__
    assert "git_commit" in body["build"]
    assert body["api"]["endpoints"]["segmentation_options"] == "/segmentation/options"
    assert body["api"]["endpoints"]["preprocessing_options"] == "/preprocessing/options"
    assert body["api"]["endpoints"]["live_threshold"] == "/live/threshold"
    assert body["api"]["endpoints"]["live_detection_candidate"] == "/live/detection-candidate"
    assert body["api"]["endpoints"]["live_sandbox"] == "/live/sandbox"
    assert body["api"]["endpoints"]["delete_live_sandbox"] == "/live/sandbox/{sandbox_frame_id}"
    assert "live_segmentation" not in body["api"]["endpoints"]
    assert "extract_frames" in body["supported"]["pipeline_stages"]
    assert "background_frames" in body["jobs"]["queueable_stages"]
    assert "preprocess_frames" in body["jobs"]["queueable_stages"]
    assert "roi_refinement" in body["jobs"]["queueable_stages"]
    assert body["api"]["endpoints"]["generate_background"] == "/frame/background"
    assert body["api"]["endpoints"]["queue_background"] == "/frame/background/jobs"
    assert "jpg" in body["supported"]["image_encodings"]
    assert "jxl" in body["supported"]["image_encodings"]
    assert "jxs" in body["supported"]["image_encodings"]
    assert "preprocessed" in body["supported"]["frame_payload_kinds"]
    assert "segmentation" in body["processing"]
    assert "preprocessing" in body["processing"]
    assert "background" in body["processing"]["groups"]
    assert "roi_refinement" in body["processing"]
    assert "mask_augmentation" in body["processing"]["groups"]
    assert "roi_refinement" in body["processing"]["groups"]
    assert body["processing"]["roi_refinement"]["supported"]["inference_backend"] == "pelagia_builtin"
    assert body["storage"]["kvstore"]["hash_algorithm_options"] == ["sha256", "blake3"]


def test_api_auth_login_me_projects_and_logout():
    client, repo, _ = make_client()

    bad = client.post("/auth/login", json={"username": "ada", "password": "wrong"})
    assert bad.status_code == 401

    login = client.post(
        "/auth/login",
        json={"username": "ada", "password": "secret", "project_key": "default"},
    )

    assert login.status_code == 200
    body = login.json()
    token = body["token"]
    assert token
    assert body["user"]["username"] == "ada"
    assert body["project"]["project_key"] == "default"
    assert body["project"]["role"] == "editor"

    headers = {"Authorization": f"Bearer {token}"}
    me = client.get("/auth/me", headers=headers)
    assert me.status_code == 200
    assert me.json()["auth"]["project_id"] == "project-1"

    projects = client.get("/projects", headers=headers)
    assert projects.status_code == 200
    assert [project["project_key"] for project in projects.json()["projects"]] == ["default"]

    project_names = client.get("/projects?include_all_names=true", headers=headers)
    assert project_names.status_code == 200
    assert [project["project_key"] for project in project_names.json()["projects"]] == ["default"]
    assert project_names.json()["all_project_names"] == ["Default", "Other"]

    runs = client.get("/runs", headers=headers)
    assert runs.status_code == 200
    assert runs.json()["runs"][0]["project_id"] == "project-1"

    assert token in repo.sessions
    logout = client.post("/auth/logout", headers=headers)
    assert logout.status_code == 200
    assert logout.json()["revoked"] is True
    assert client.get("/auth/me", headers=headers).status_code == 401


def test_api_admin_can_create_project_and_non_admin_cannot(tmp_path):
    client, repo, _ = make_client()
    user_headers = auth_headers(client, username="ada", project_key="default")
    admin_headers = auth_headers(client, username="admin", project_key="default")
    project_kvstore_root = tmp_path / "survey-kvstore"

    denied = client.post(
        "/projects",
        headers=user_headers,
        json={
            "project_key": "survey",
            "project_name": "Survey",
            "kvstore_directory": str(project_kvstore_root.parent),
            "kvstore_name": project_kvstore_root.name,
        },
    )
    created = client.post(
        "/projects",
        headers=admin_headers,
        json={
            "project_key": "survey",
            "project_name": "Survey",
            "description": "Field survey data.",
            "kvstore_directory": str(project_kvstore_root.parent),
            "kvstore_name": project_kvstore_root.name,
        },
    )
    duplicate = client.post(
        "/projects",
        headers=admin_headers,
        json={
            "project_key": "survey",
            "kvstore_directory": str(project_kvstore_root.parent),
            "kvstore_name": project_kvstore_root.name,
        },
    )

    assert denied.status_code == 403
    assert created.status_code == 200
    body = created.json()
    assert body["project"]["project_key"] == "survey"
    assert body["project"]["project_name"] == "Survey"
    assert body["project"]["kvstore_root_path"] is None
    assert body["membership"]["role"] == "admin"
    assert body["storage"] == {"cold": "skerrykv", "hot": "skerrykv"}
    assert not project_kvstore_root.exists()
    assert repo.memberships[("user-admin", body["project"]["id"])] == "admin"
    assert duplicate.status_code == 409


def test_api_project_selection_requires_a_separate_authorized_switch():
    client, _, _ = make_client(auth_enabled=True)
    credentials = {"username": "ada", "password": "secret", "project_selection": True}
    assert client.post("/auth/login", json={**credentials, "password": "wrong"}).status_code == 401
    assert client.post("/auth/login", json={**credentials, "project_key": "other"}).status_code == 422

    login = client.post("/auth/login", json=credentials)
    assert login.status_code == 200
    assert login.json()["project"] is None
    assert "project_creation_required" not in login.json()
    headers = {"Authorization": f"Bearer {login.json()['token']}"}

    me = client.get("/auth/me", headers=headers)
    assert me.status_code == 200
    assert me.json()["auth"]["project_id"] is None
    assert "password_hash" not in me.json()["user"]
    assert [project["project_key"] for project in me.json()["projects"]] == ["default"]
    assert client.get("/assets", headers=headers).status_code == 403
    assert client.post("/projects", headers=headers, json={"project_key": "new"}).status_code == 403
    assert client.post("/auth/switch-project", headers=headers, json={"project_key": "other"}).status_code == 403

    switched = client.post("/auth/switch-project", headers=headers, json={"project_key": "default"})
    assert switched.status_code == 200
    assert switched.json()["project"]["role"] == "editor"
    scoped_headers = {"Authorization": f"Bearer {switched.json()['token']}"}
    assert client.get("/assets", headers=scoped_headers).status_code == 200


def test_api_projectless_admin_login_can_create_and_switch_to_first_project(tmp_path):
    client, repository, _ = make_client(auth_enabled=True)
    repository.projects.clear()
    client.app.state.context._project_kvstores.clear()

    login = client.post(
        "/auth/login",
        json={"username": "admin", "password": "secret"},
    )
    assert login.status_code == 200
    login_body = login.json()
    assert login_body["project"] is None
    assert login_body["project_creation_required"] is True
    headers = {"Authorization": f"Bearer {login_body['token']}"}

    project_scoped = client.get("/assets", headers=headers)
    created = client.post(
        "/projects",
        headers=headers,
        json={
            "project_key": "first-project",
            "kvstore_directory": str(tmp_path / "stores"),
            "kvstore_name": "first-store",
        },
    )

    assert project_scoped.status_code == 403
    assert created.status_code == 200
    body = created.json()
    assert body["project"]["project_key"] == "first-project"
    assert body["storage"] == {"cold": "skerrykv", "hot": "skerrykv"}
    assert repository.projects[body["project"]["id"]]["kvstore_root_path"] is None

    switched = client.post(
        "/auth/switch-project",
        headers=headers,
        json={"project_key": body["project"]["project_key"]},
    )

    assert switched.status_code == 200
    assert switched.json()["project"]["id"] == body["project"]["id"]


def test_api_admin_without_membership_can_log_into_existing_project():
    client, repository, _ = make_client(auth_enabled=True)

    login = client.post("/auth/login", json={"username": "admin", "password": "secret"})

    assert login.status_code == 200
    body = login.json()
    assert body["project"]["id"] == "project-1"
    assert "project_creation_required" not in body
    assert ("user-admin", "project-1") not in repository.memberships
    headers = {"Authorization": f"Bearer {body['token']}"}
    projects = client.get("/projects", headers=headers)
    assert projects.status_code == 200
    assert [project["id"] for project in projects.json()["projects"]] == ["project-1", "project-2"]


def test_api_project_delete_is_soft_delete_and_requires_manager():
    client, repo, _ = make_client()
    repo.memberships[("user-1", "project-2")] = "editor"
    admin_headers = auth_headers(client, username="admin", project_key="default")
    editor_headers = auth_headers(client, username="ada", project_key="other")

    denied = client.delete("/projects/other", headers=editor_headers)
    assert denied.status_code == 403
    assert repo.projects["project-2"]["is_active"] is True

    repo.memberships[("user-1", "project-2")] = "manager"
    manager_headers = auth_headers(client, username="ada", project_key="other")
    deleted = client.delete("/projects/other", headers=manager_headers)
    assert deleted.status_code == 200
    assert deleted.json()["deleted"] is True
    assert deleted.json()["project"]["is_active"] is False
    assert repo.projects["project-2"]["is_active"] is False
    assert repo.projects["project-2"]["metadata"]["deleted_by_user_id"] == "user-1"

    default_delete = client.delete("/projects/default", headers=admin_headers)
    assert default_delete.status_code == 200


def test_api_logged_in_users_can_list_active_project_users():
    client, repo, _ = make_client(auth_enabled=True)
    repo.users["ben"] = {
        "id": "user-ben",
        "username": "ben",
        "display_name": "Ben",
        "is_admin": False,
        "is_active": True,
        "password": "secret",
        "metadata": {"lab": "A"},
    }
    repo.users["inactive"] = {
        "id": "user-inactive",
        "username": "inactive",
        "display_name": "Inactive",
        "is_admin": False,
        "is_active": False,
        "password": "secret",
    }
    repo.users["other"] = {
        "id": "user-other",
        "username": "other",
        "display_name": "Other",
        "is_admin": False,
        "is_active": True,
        "password": "secret",
    }
    repo.memberships[("user-ben", "project-1")] = "viewer"
    repo.memberships[("user-inactive", "project-1")] = "viewer"
    repo.memberships[("user-other", "project-2")] = "editor"
    headers = auth_headers(client, username="ada", project_key="default")

    unauthenticated = client.get("/users")
    response = client.get("/users", headers=headers)
    inactive_response = client.get("/users?active_only=false", headers=headers)

    assert unauthenticated.status_code == 401
    assert response.status_code == 200
    users = response.json()["users"]
    assert [user["username"] for user in users] == ["ada", "ben"]
    assert users[0]["project_role"] == "editor"
    assert users[1]["project_role"] == "viewer"
    assert all("password" not in user and "password_hash" not in user for user in users)
    assert [user["username"] for user in inactive_response.json()["users"]] == ["ada", "ben", "inactive"]


def test_api_user_admin_can_request_global_user_list():
    client, repo, _ = make_client()
    repo.users["ben"] = {
        "id": "user-ben",
        "username": "ben",
        "display_name": "Ben",
        "is_admin": False,
        "is_active": True,
        "password": "secret",
    }
    repo.users["other"] = {
        "id": "user-other",
        "username": "other",
        "display_name": "Other",
        "is_admin": False,
        "is_active": True,
        "password": "secret",
    }
    repo.memberships[("user-ben", "project-1")] = "viewer"
    repo.memberships[("user-other", "project-2")] = "editor"
    user_headers = auth_headers(client, username="ada", project_key="default")
    admin_headers = auth_headers(client, username="admin", project_key="default")

    denied = client.get("/users?include_all_projects=true", headers=user_headers)
    global_response = client.get("/users?include_all_projects=true", headers=admin_headers)

    assert denied.status_code == 403
    assert global_response.status_code == 200
    assert [user["username"] for user in global_response.json()["users"]] == ["ada", "admin", "ben", "other"]
    assert all("project_role" not in user for user in global_response.json()["users"])


def test_api_user_admin_can_manage_a_users_project_membership_matrix():
    client, repo, _ = make_client()
    repo.users["ben"] = {
        "id": "user-ben",
        "username": "ben",
        "display_name": "Ben",
        "is_admin": False,
        "is_active": True,
        "password": "secret",
    }
    repo.memberships[("user-ben", "project-1")] = "viewer"
    admin_headers = auth_headers(client, username="admin", project_key="default")
    manager_headers = auth_headers(client, username="ada", project_key="default")

    memberships = client.get("/users/ben/project-memberships", headers=admin_headers)
    denied = client.get("/users/ben/project-memberships", headers=manager_headers)
    updated = client.put(
        "/users/ben/project-memberships/other",
        headers=admin_headers,
        json={"role": "manager"},
    )
    removed = client.delete("/users/ben/project-memberships/default", headers=admin_headers)

    assert memberships.status_code == 200
    assert memberships.json()["user"]["username"] == "ben"
    assert [(row["project_key"], row["role"]) for row in memberships.json()["memberships"]] == [("default", "viewer")]
    assert denied.status_code == 403
    assert updated.status_code == 200
    assert updated.json()["membership"]["project_id"] == "project-2"
    assert repo.memberships[("user-ben", "project-2")] == "manager"
    assert removed.status_code == 200
    assert ("user-ben", "project-1") not in repo.memberships


def test_api_project_manager_can_manage_only_their_active_project_memberships():
    client, repo, _ = make_client()
    repo.users["ben"] = {
        "id": "user-ben",
        "username": "ben",
        "display_name": "Ben",
        "is_admin": False,
        "is_active": True,
        "password": "secret",
    }
    repo.memberships[("user-1", "project-1")] = "manager"
    headers = auth_headers(client, username="ada", project_key="default")

    allowed = client.put(
        "/users/ben/project-memberships/default",
        headers=headers,
        json={"role": "editor"},
    )
    forbidden_project = client.put(
        "/users/ben/project-memberships/other",
        headers=headers,
        json={"role": "viewer"},
    )
    forbidden_role = client.put(
        "/users/ben/project-memberships/default",
        headers=headers,
        json={"role": "manager"},
    )

    assert allowed.status_code == 200
    assert repo.memberships[("user-ben", "project-1")] == "editor"
    assert forbidden_project.status_code == 403
    assert forbidden_role.status_code == 403


def test_api_admin_can_create_user_and_reset_password():
    client, repo, _ = make_client()
    admin_headers = auth_headers(client, username="admin", project_key="default")

    created = client.post(
        "/users",
        headers=admin_headers,
        json={
            "username": "Grace",
            "password": "initial",
            "display_name": "Grace Hopper",
            "project_key": "default",
            "role": "manager",
        },
    )
    duplicate = client.post(
        "/users",
        headers=admin_headers,
        json={"username": "Grace", "project_key": "default"},
    )

    assert created.status_code == 200
    body = created.json()
    assert body["user"]["username"] == "grace"
    assert "password" not in body["user"]
    assert body["membership"]["role"] == "manager"
    assert repo.memberships[(body["user"]["id"], "project-1")] == "manager"
    assert duplicate.status_code == 409

    reset = client.post(
        "/users/grace/reset-password",
        headers=admin_headers,
        json={"password": "changed"},
    )
    assert reset.status_code == 200
    assert repo.users["grace"]["password"] == "changed"
    relogin = client.post(
        "/auth/login",
        json={"username": "grace", "password": "changed", "project_key": "default"},
    )
    assert relogin.status_code == 200


def test_api_project_manager_can_manage_users_in_active_project_only():
    client, repo, _ = make_client()
    repo.memberships[("user-1", "project-1")] = "manager"
    manager_headers = auth_headers(client, username="ada", project_key="default")

    created = client.post(
        "/users",
        headers=manager_headers,
        json={
            "username": "Ben",
            "password": "secret",
            "project_key": "default",
            "role": "editor",
        },
    )
    assert created.status_code == 200
    user_id = created.json()["user"]["id"]
    assert repo.memberships[(user_id, "project-1")] == "editor"

    make_admin = client.post(
        "/users",
        headers=manager_headers,
        json={"username": "Root", "is_admin": True, "project_key": "default"},
    )
    other_project = client.post(
        "/users",
        headers=manager_headers,
        json={"username": "OtherUser", "project_key": "other"},
    )
    manager_role = client.post(
        "/users",
        headers=manager_headers,
        json={"username": "Lead", "project_key": "default", "role": "manager"},
    )
    assert make_admin.status_code == 403
    assert other_project.status_code == 403
    assert manager_role.status_code == 403

    user_headers = auth_headers(client, username="ben", project_key="default")
    reset = client.post(
        "/users/ben/reset-password",
        headers=manager_headers,
        json={"password": "changed"},
    )
    assert reset.status_code == 200
    assert client.get("/auth/me", headers=user_headers).status_code == 401
    relogin = client.post(
        "/auth/login",
        json={"username": "ben", "password": "changed", "project_key": "default"},
    )
    assert relogin.status_code == 200

    deactivate = client.post("/users/ben/deactivate", headers=manager_headers)
    assert deactivate.status_code == 200
    assert repo.users["ben"]["is_active"] is False
    assert repo.users["ben"]["metadata"]["deactivated_by_user_id"] == "user-1"
    failed_login = client.post(
        "/auth/login",
        json={"username": "ben", "password": "changed", "project_key": "default"},
    )
    assert failed_login.status_code == 401

    repo.users["ben"]["is_active"] = True
    delete = client.delete("/users/ben", headers=manager_headers)
    assert delete.status_code == 200
    assert "ben" not in repo.users


def test_api_user_management_requires_manager_and_protects_admin_accounts():
    client, repo, _ = make_client()
    repo.memberships[("user-1", "project-1")] = "editor"
    repo.users["ben"] = {
        "id": "user-ben",
        "username": "ben",
        "display_name": "Ben",
        "is_admin": False,
        "is_active": True,
        "password": "secret",
    }
    repo.memberships[("user-ben", "project-2")] = "editor"
    editor_headers = auth_headers(client, username="ada", project_key="default")

    denied_create = client.post(
        "/users",
        headers=editor_headers,
        json={"username": "Nope", "project_key": "default"},
    )
    denied_reset = client.post(
        "/users/ben/reset-password",
        headers=editor_headers,
        json={"password": "changed"},
    )
    assert denied_create.status_code == 403
    assert denied_reset.status_code == 403

    repo.memberships[("user-1", "project-1")] = "manager"
    manager_headers = auth_headers(client, username="ada", project_key="default")
    out_of_project = client.post(
        "/users/ben/reset-password",
        headers=manager_headers,
        json={"password": "changed"},
    )
    admin_reset = client.post(
        "/users/admin/reset-password",
        headers=manager_headers,
        json={"password": "changed"},
    )
    self_delete = client.delete("/users/ada", headers=manager_headers)

    assert out_of_project.status_code == 404
    assert admin_reset.status_code == 403
    assert self_delete.status_code == 422


def test_api_auth_login_clamps_requested_session_ttl():
    client, repo, _ = make_client(auth_enabled=True)

    response = client.post(
        "/auth/login",
        json={
            "username": "ada",
            "password": "secret",
            "project_key": "default",
            "ttl_seconds": 999999999,
        },
    )

    assert response.status_code == 200
    assert repo.sessions[response.json()["token"]]["ttl_seconds"] == client.app.state.config.auth.session_ttl_seconds


def test_api_roi_refinement_options_are_ui_ready():
    client, _, _ = make_client()

    response = client.get("/roi-refinement/options")

    assert response.status_code == 200
    body = response.json()
    assert body["pipeline_stage_order"] == [
        "source",
        "refinement_selection",
        "refinement",
        "expansion",
        "residual_discovery",
        "reconciliation",
        "recording",
    ]
    assert body["supported"]["inference_backend"] == "pelagia_builtin"
    assert body["supported"]["methods"] == [
        "heuristic_edge_v1",
        "heuristic_v2",
        "heuristic_v2b",
        "heuristic_v3",
        "oracle",
        "identity",
    ]
    assert "test-refiner" in body["supported"]["model_refs"]
    assert body["supported"]["oracle"]["status"] == "ready"
    reconciliation_fields = {field["key"]: field for field in body["fields"]["reconciliation"]}
    assert reconciliation_fields["overlap_iou_threshold"]["max"] == 1
    assert body["defaults"]["roi_refinement"]["overlap_reconciliation_enabled"] is True
    assert body["defaults"]["roi_refinement"]["method"] == "heuristic_edge_v1"
    residual_fields = {field["key"]: field for field in body["fields"]["residual_discovery"]}
    assert residual_fields["residual_roi_assembly_connectivity"]["options"] == [4, 8]
    assert body["defaults"]["roi_refinement"]["residual_discovery_enabled"] is False


def test_api_roi_refinement_get_describes_post_contract():
    client, _, _ = make_client()

    response = client.get("/roi-refinement")

    assert response.status_code == 200
    body = response.json()
    assert body["endpoint"] == "/roi-refinement"
    assert body["methods"]["POST"]
    assert body["options_url"] == "/roi-refinement/options"
    assert body["jobs_url"] == "/roi-refinement/jobs"
    assert "detection_ids" in body["required_payload"]


def test_api_roi_refinement_dry_run_resolves_oracle_model_ref():
    client, _, _ = make_client()

    response = client.post(
        "/roi-refinement",
        json={
            "detection_ids": ["det-1"],
            "method": "oracle",
            "model_ref": "test-refiner",
            "dry_run": True,
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert body["dry_run"] is True
    assert body["candidate_count"] == 1
    assert body["inference_backend"] == "oracle_builder"
    assert body["model_ref"] == "test-refiner"


def test_api_roi_refinement_oracle_stores_refined_detection():
    client, repository, _ = make_client()

    response = client.post(
        "/roi-refinement",
        json={
            "detection_ids": ["det-1"],
            "method": "oracle",
            "model_ref": "test-refiner",
            "allow_frame_expansion": False,
            "store": True,
            "encoding": "raw",
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert body["stored"] is True
    assert body["refined_count"] == 1
    assert body["stored_count"] == 1
    refined = body["refined_detections"][0]
    assert refined["candidate_detection_id"] == "det-1"
    assert refined["primary_candidate_detection_id"] == "det-1"
    assert refined["candidate_detection_ids"] == ["det-1"]
    assert refined["refinement_relationship"] == "one_to_one"
    assert refined["refined_roi_url"] == "/refined-detections/refined-det-1/roi"
    assert refined["refined_mask_url"] == "/refined-detections/refined-det-1/mask"
    assert refined["metadata"]["detection_stage"] == "refined"
    assert refined["metadata"]["refinement_method"] == "oracle_builder:test-refiner"
    assert refined["metadata"]["oracle_model"]["artifact_id"] == "artifact-test"
    assert repository.frame_stage_status_updates == [
        {
            "project_id": "project-1",
            "frame_ids": ["frame-1"],
            "stage": PipelineStage.ROI_REFINEMENT.value,
            "status": "succeeded",
            "job_id": None,
        }
    ]
    assert repository.frame_status_count_refreshes == [
        {"project_id": "project-1", "frame_ids": ["frame-1"], "asset_id": None}
    ]
    assert repository.processing_status_snapshot_touches == [{"project_id": "project-1"}]


def test_api_identity_refinement_promotes_candidate_without_oracle():
    client, _, _ = make_client()

    class FailingOracle:
        @property
        def method_name(self):
            raise AssertionError("Identity refinement must not resolve an Oracle backend")

        def refine_batch(self, _inputs):
            raise AssertionError("Identity refinement must not call Oracle")

    client.app.state.context.oracle = FailingOracle()
    response = client.post(
        "/roi-refinement",
        json={
            "detection_ids": ["det-1"],
            "method": "identity",
            "allow_frame_expansion": False,
            "store": True,
            "encoding": "raw",
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert body["inference_backend"] == "none"
    assert body["model_ref"] is None
    assert body["refinement_method"] == "identity"
    refined = body["refined_detections"][0]
    assert refined["candidate_detection_id"] == "det-1"
    assert refined["metadata"]["refinement_method"] == "identity"
    assert refined["metadata"]["identity_promotion"] is True
    assert refined["metadata"]["refinement_bypassed"] is True
    assert "oracle_model" not in refined["metadata"]


def test_api_reports_continuity_failure_after_refinement_is_durably_stored(monkeypatch):
    from Pelagia.api.routes import roi_refinement as roi_refinement_route

    monkeypatch.setattr(
        roi_refinement_route,
        "assess_refined_roi_connections",
        lambda **_kwargs: (_ for _ in ()).throw(RuntimeError("continuity unavailable")),
    )
    client, repository, _ = make_client()

    response = client.post(
        "/roi-refinement",
        json={
            "detection_ids": ["det-1"],
            "method": "identity",
            "allow_frame_expansion": False,
            "store": True,
            "encoding": "raw",
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert body["stored_count"] == 1
    assert body["connection_assessment"] == {
        "status": "failed",
        "error": "continuity unavailable",
        "retryable": True,
        "retry_operation": "roi_continuity",
        "retry_endpoint": "/roi-refinement/continuity/jobs",
        "asset_ids": ["asset-1"],
    }
    assert body["status_publication"] == {"status": "succeeded"}
    assert body["refined_detections"][0]["candidate_detection_id"] == "det-1"


def test_api_reports_status_projection_failure_after_refinement_is_stored(monkeypatch):
    from Pelagia.api.routes import roi_refinement as roi_refinement_route

    monkeypatch.setattr(
        roi_refinement_route,
        "mark_frame_stage_status",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("status unavailable")),
    )
    client, _, _ = make_client()

    response = client.post(
        "/roi-refinement",
        json={
            "detection_ids": ["det-1"],
            "method": "identity",
            "allow_frame_expansion": False,
            "store": True,
            "encoding": "raw",
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert body["stored_count"] == 1
    assert body["status_publication"] == {
        "status": "failed",
        "error": "status unavailable",
        "retry_operation": "processing_status_refresh",
    }


@pytest.mark.parametrize("method,growth_field", [
    ("heuristic_v2", "v2_max_growth_pixels"),
    ("heuristic_v2b", "v2_max_growth_pixels"),
    ("heuristic_v3", "v3_max_growth_pixels"),
])
def test_api_roi_refinement_seeded_heuristics_assess_connections(monkeypatch, method, growth_field):
    from Pelagia.api.routes import roi_refinement as roi_refinement_route

    assessments = []
    monkeypatch.setattr(
        roi_refinement_route,
        "assess_refined_roi_connections",
        lambda **kwargs: assessments.append(kwargs) or {"assessed_asset_count": 0, "runs": []},
    )
    client, repository, _ = make_client()
    original_get_detection = repository.get_detection

    def consistent_detection(detection_id, **kwargs):
        row = original_get_detection(detection_id, **kwargs)
        if row is not None:
            row.update(
                {
                    "bbox_x": 0,
                    "bbox_y": 0,
                    "bbox_w": 2,
                    "bbox_h": 2,
                    "crop_bbox_x": 0,
                    "crop_bbox_y": 0,
                    "crop_bbox_w": 2,
                    "crop_bbox_h": 2,
                }
            )
        return row

    repository.get_detection = consistent_detection

    response = client.post(
        "/roi-refinement",
        json={
            "detection_ids": ["det-1"],
            "method": method,
            growth_field: 0,
            "allow_frame_expansion": False,
            "encoding": "raw",
            "store": True,
        },
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["method"] == method
    assert body["inference_backend"] == "pelagia_builtin"
    assert body["refined_detections"][0]["metadata"]["refinement_algorithm"] == method
    assert repository.candidate_seed_queries == [(["frame-1"], "project-1")]
    assert assessments and assessments[0]["asset_ids"] == {"asset-1"}
    assert body["connection_assessment"] == {"assessed_asset_count": 0, "runs": []}


def test_api_roi_refinement_rejects_missing_roi_payload():
    client, repository, _ = make_client()

    response = client.post(
        "/roi-refinement",
        json={
            "detection_ids": ["det-no-roi"],
            "model_ref": "test-refiner",
            "allow_frame_expansion": False,
        },
    )

    assert response.status_code == 422
    assert "without stored ROI crops" in response.json()["detail"]


def test_api_roi_refinement_rejects_missing_crop_even_with_expansion(monkeypatch):
    from Pelagia.api.routes import roi_refinement as roi_refinement_route

    loaded = []

    def fake_retrieve_frame(frame_id, *, context, payload_kind):
        loaded.append((frame_id, payload_kind))
        return FrameData(
            sourcePath="/tmp",
            filename="frame.png",
            frameNumber=1,
            data=np.arange(100, dtype=np.uint8).reshape(10, 10),
        )

    monkeypatch.setattr(roi_refinement_route, "retrieve_frame", fake_retrieve_frame)
    client, _, _ = make_client()

    response = client.post(
        "/roi-refinement",
        json={
            "detection_ids": ["det-no-roi"],
            "method": "oracle",
            "model_ref": "test-refiner",
            "store": True,
            "encoding": "raw",
        },
    )

    assert response.status_code == 422
    assert "without stored ROI crops" in response.json()["detail"]
    assert loaded == []


def test_api_roi_refinement_stores_packed_image_and_mask():
    client, _, _ = make_client()

    response = client.post(
        "/roi-refinement",
        json={
            "detection_ids": ["det-1"],
            "model_ref": "test-refiner",
            "allow_frame_expansion": False,
            "store": True,
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert body["stored_count"] == 1
    assert body["resolved_options"]["encoding"] is None
    [refined] = body["refined_detections"]
    assert refined["roi_encoding"] == refined["mask_encoding"] == "zstd"
    assert refined["roi_format"] == "zstd_roi_image_v1"
    assert refined["mask_format"] == "zstd_roi_mask_v1"


def test_api_queue_roi_refinement_job():
    client, repo, _ = make_client()
    headers = auth_headers(client)

    response = client.post(
        "/roi-refinement/jobs",
        headers=headers,
        json={
            "detection_ids": ["det-1"],
            "method": "oracle",
            "model_ref": "test-refiner",
            "allow_frame_expansion": False,
            "residual_discovery_enabled": True,
            "residual_min_area": 4,
            "residual_roi_assembly_connectivity": 4,
            "priority": 7,
            "depends_on": ["job-1"],
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert body["job"]["stage"] == PipelineStage.ROI_REFINEMENT.value
    assert body["job"]["project_id"] == "project-1"
    assert body["job"]["run_id"] == "run-1"
    assert body["job"]["asset_id"] == "asset-1"
    assert body["job"]["priority"] == 7
    assert body["job"]["depends_on"] == ["job-1"]
    assert body["job"]["payload"]["detection_ids"] == ["det-1"]
    assert body["job"]["payload"]["model_ref"] == "test-refiner"
    assert body["job"]["payload"]["model_fingerprint"] == "f" * 64
    assert body["job"]["payload"]["residual_discovery_enabled"] is True
    assert body["job"]["payload"]["residual_min_area"] == 4
    assert body["job"]["payload"]["residual_roi_assembly_connectivity"] == 4
    assert body["job"]["payload"]["allow_frame_expansion"] is False
    assert repo.created_jobs[-1]["stage"] == PipelineStage.ROI_REFINEMENT.value


def test_api_queue_roi_refinement_job_dry_run():
    client, _, _ = make_client()
    headers = auth_headers(client)

    response = client.post(
        "/roi-refinement/jobs",
        headers=headers,
        json={
            "detection_ids": ["det-1"],
            "method": "oracle",
            "model_ref": "test-refiner",
            "dry_run": True,
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert body["dry_run"] is True
    assert body["payload"]["detection_ids"] == ["det-1"]
    assert body["model_ref"] == "test-refiner"


def test_api_queue_roi_refinement_v2_job_carries_v2_parameters_without_oracle_model():
    client, repo, _ = make_client()
    headers = auth_headers(client)

    response = client.post(
        "/roi-refinement/jobs",
        headers=headers,
        json={
            "detection_ids": ["det-1"],
            "method": "heuristic_v2",
            "v2_max_growth_pixels": 12,
            "v2_threshold_step": 3,
            "v2_minimum_boundary_coverage": 0.7,
            "allow_frame_expansion": False,
        },
    )

    assert response.status_code == 200
    payload = response.json()["job"]["payload"]
    assert payload["method"] == "heuristic_v2"
    assert payload["v2_max_growth_pixels"] == 12
    assert payload["v2_threshold_step"] == 3
    assert payload["v2_minimum_boundary_coverage"] == 0.7
    assert payload["allow_frame_expansion"] is False
    assert "model_ref" not in payload
    assert repo.created_jobs[-1]["payload"] == payload


def test_api_queue_roi_refinement_v3_job_carries_graph_parameters():
    client, repo, _ = make_client()
    response = client.post(
        "/roi-refinement/jobs",
        headers=auth_headers(client),
        json={
            "detection_ids": ["det-1"],
            "method": "heuristic_v3",
            "v3_max_growth_pixels": 20,
            "v3_boundary_weight": 4.5,
            "v3_growth_penalty": 0.1,
            "allow_frame_expansion": False,
        },
    )

    assert response.status_code == 200, response.text
    payload = response.json()["job"]["payload"]
    assert payload["method"] == "heuristic_v3"
    assert payload["v3_max_growth_pixels"] == 20
    assert payload["v3_boundary_weight"] == 4.5
    assert payload["v3_growth_penalty"] == 0.1
    assert "model_ref" not in payload
    assert repo.created_jobs[-1]["payload"] == payload


def test_api_preprocessing_options_are_ui_ready():
    client, _, _ = make_client()

    response = client.get("/preprocessing/options")

    assert response.status_code == 200
    body = response.json()
    assert body["pipeline_stage_order"] == [
        "source",
        "crop",
        "mask",
        "stored_field_correction",
        "inversion",
        "recording",
    ]
    assert "jpg" in body["supported"]["image_encodings"]
    assert "jxl" in body["supported"]["image_encodings"]
    assert "jxs" in body["supported"]["image_encodings"]
    assert body["defaults"]["preprocessing"]["invert_intensity"] is True
    correction_fields = {
        field["key"]: field for field in body["fields"]["stored_field_correction"]
    }
    assert correction_fields["min_field_value"]["min"] == 0
    assert correction_fields["max_field_value"]["type"] == "nullable-number"
    recording_fields = {field["key"]: field for field in body["fields"]["recording"]}
    assert recording_fields["encoding"]["options"] == ["jpg", "jxl", "jxs", "png", "raw", "zstd"]


def test_api_kvstore_includes_status_and_health():
    client, _, _ = make_client()

    response = client.get("/kvstore")

    assert response.status_code == 200
    body = response.json()
    assert body["status"]["initialized"] is True
    assert body["status"]["total_stored_blobs"] == 3
    assert body["health"]["healthy"] is True


def test_api_live_files_indexes_server_directory(tmp_path):
    visible_dir = tmp_path / "frames"
    visible_dir.mkdir()
    visible_file = visible_dir / "sample.mkv"
    visible_file.write_bytes(b"video")
    hidden_file = visible_dir / ".hidden"
    hidden_file.write_text("secret", encoding="utf-8")
    client, _, _ = make_client()
    client.app.state.context.config.file_browser.root_path_import_dir = tmp_path
    client.app.state.context.config.file_browser.root_path_kvstore = tmp_path / "kvstore"

    roots_response = client.get("/live/files")

    assert roots_response.status_code == 200
    roots_body = roots_response.json()
    assert roots_body["directory"] is None
    assert {root["key"] for root in roots_body["roots"]} == {"import", "kvstore"}

    response = client.get("/live/files", params={"directory": str(tmp_path)})

    assert response.status_code == 200
    body = response.json()
    assert body["directory"] == str(tmp_path.resolve())
    assert body["root"]["key"] == "import"
    assert body["count"] == 1
    assert body["entries"][0]["name"] == "frames"
    assert body["entries"][0]["is_dir"] is True

    recursive = client.get(
        "/live/files",
        params={"directory": str(tmp_path), "recursive": True, "include_hidden": True},
    )
    names = {entry["name"] for entry in recursive.json()["entries"]}
    assert {"frames", "sample.mkv", ".hidden"}.issubset(names)


def test_api_live_files_rejects_paths_outside_allowed_roots(tmp_path):
    allowed_dir = tmp_path / "allowed"
    blocked_dir = tmp_path / "blocked"
    allowed_dir.mkdir()
    blocked_dir.mkdir()
    client, _, _ = make_client()
    client.app.state.context.config.file_browser.root_path_import_dir = allowed_dir
    client.app.state.context.config.file_browser.root_path_kvstore = tmp_path / "kvstore"

    response = client.get("/live/files", params={"directory": str(blocked_dir)})

    assert response.status_code == 403


def test_api_live_files_skips_symlink_escape(tmp_path):
    allowed_dir = tmp_path / "allowed"
    blocked_dir = tmp_path / "blocked"
    allowed_dir.mkdir()
    blocked_dir.mkdir()
    (blocked_dir / "secret.mkv").write_bytes(b"video")
    escape = allowed_dir / "escape"
    try:
        escape.symlink_to(blocked_dir, target_is_directory=True)
    except OSError:
        pytest.skip("symlinks are not available on this filesystem")
    client, _, _ = make_client()
    client.app.state.context.config.file_browser.root_path_import_dir = allowed_dir
    client.app.state.context.config.file_browser.root_path_kvstore = tmp_path / "kvstore"

    response = client.get("/live/files", params={"directory": str(allowed_dir)})

    assert response.status_code == 200
    assert "escape" not in {entry["name"] for entry in response.json()["entries"]}


def test_api_live_threshold_and_detection_candidate_are_separate(monkeypatch):
    data = np.zeros((10, 10), dtype=np.uint8)
    data[2:5, 3:7] = 50
    frame = FrameData(
        sourcePath="/tmp/",
        filename="frame.png",
        frameNumber=7,
        data=data,
        metadata={"run_id": "run-1", "asset_id": "asset-1", "frame_id": "frame-1"},
    )
    monkeypatch.setattr(frame_store, "retrieve_frame", lambda frame_id, context, payload_kind="original": frame)
    monkeypatch.setattr("Pelagia.api.routes.live.retrieve_frame", lambda frame_id, context, payload_kind="original": frame)
    client, _, _ = make_client()

    threshold_response = client.get(
        "/live/threshold",
        params={
            "frame_id": "frame-1",
            "threshold": 1,
            "apply_preprocessing": False,
            "include_mask_payload": True,
        },
    )

    assert threshold_response.status_code == 200
    threshold_body = threshold_response.json()
    assert threshold_body["saved"] is False
    assert threshold_body["sandboxed"] is True
    assert threshold_body["source_frame_id"] == "frame-1"
    assert threshold_body["sandbox_frame_id"] == "live-frame-1"
    assert threshold_body["mask"]["shape"] == [10, 10]
    assert threshold_body["mask"]["foreground_pixels"] == 12
    assert threshold_body["mask"]["mask_encoding"] == "png"
    assert threshold_body["resolved_options"]["thresholding"]["threshold_method"] == "manual"
    assert threshold_body["resolved_options"]["mask_augmentation"]["mask_augmentation_steps"] == []

    augmented_threshold_response = client.get(
        "/live/threshold",
        params={
            "frame_id": "frame-1",
            "threshold": 1,
            "apply_preprocessing": False,
            "mask_augmentation_steps": "dilate",
            "dilate_iterations": 1,
        },
    )

    assert augmented_threshold_response.status_code == 200
    augmented_threshold_body = augmented_threshold_response.json()
    assert augmented_threshold_body["sandbox_frame_id"] == "live-frame-2"
    assert augmented_threshold_body["mask"]["kind"] == "augmented"
    assert augmented_threshold_body["mask"]["threshold_foreground_pixels"] == 12
    assert augmented_threshold_body["mask"]["foreground_pixels"] == 30
    assert augmented_threshold_body["stage_counts"]["threshold_foreground_pixels"] == 12
    assert augmented_threshold_body["stage_counts"]["augmented_foreground_pixels"] == 30
    assert augmented_threshold_body["resolved_options"]["mask_augmentation"]["mask_augmentation_enabled"] is True
    assert augmented_threshold_body["resolved_options"]["mask_augmentation"]["mask_augmentation_steps"] == ["dilate"]

    bracketed_threshold_response = client.get(
        "/live/threshold",
        params={
            "frame_id": "frame-1",
            "threshold": 1,
            "apply_preprocessing": False,
            "mask_augmentation_steps[]": "dilate",
            "dilate_kernel_size": 20,
            "dilate_iterations": 1,
        },
    )

    assert bracketed_threshold_response.status_code == 200
    bracketed_threshold_body = bracketed_threshold_response.json()
    assert bracketed_threshold_body["sandbox_frame_id"] == "live-frame-3"
    assert bracketed_threshold_body["mask"]["threshold_foreground_pixels"] == 12
    assert bracketed_threshold_body["mask"]["foreground_pixels"] == 100
    assert bracketed_threshold_body["resolved_options"]["mask_augmentation"]["mask_augmentation_steps"] == ["dilate"]
    assert bracketed_threshold_body["resolved_options"]["mask_augmentation"]["dilate_kernel_w"] == 20
    assert bracketed_threshold_body["resolved_options"]["mask_augmentation"]["dilate_kernel_h"] == 20

    response = client.get(
        "/live/detection-candidate",
        params={
            "frame_id": "frame-1",
            "threshold": 1,
            "apply_preprocessing": False,
            "min_perimeter": 0,
            "padding": 0,
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert body["saved"] is False
    assert body["sandboxed"] is True
    assert body["source_frame_id"] == "frame-1"
    assert body["sandbox_frame_id"] == "live-frame-4"
    assert body["candidate_detection_count"] == 1
    assert body["detection_count"] == 1
    detection = body["candidate_detections"][0]
    assert detection["frame_id"] == "frame-1"
    assert detection["bbox_x"] == 3
    assert detection["bbox_y"] == 2
    assert "roi_payload" not in detection
    assert "roi_payload_bytes" not in detection
    assert "mask_payload_bytes" not in detection
    assert detection["roi_encoding"] is None
    assert body["payloads_encoded"] is False
    assert body["resolved_options"]["thresholding"]["threshold_method"] == "manual"
    assert body["resolved_options"]["mask_augmentation"]["mask_augmentation_steps"] == []
    assert body["stage_counts"]["recorded_detection_count"] == 1
    assert "roi_assembly" in body["stage_durations_ms"]

    augmented_response = client.get(
        "/live/detection-candidate",
        params={
            "frame_id": "frame-1",
            "threshold": 1,
            "apply_preprocessing": False,
            "mask_augmentation_steps": "dilate,fill_holes",
            "dilate_iterations": 1,
            "min_perimeter": 0,
            "padding": 0,
        },
    )

    assert augmented_response.status_code == 200
    augmented_body = augmented_response.json()
    assert augmented_body["sandbox_frame_id"] == "live-frame-5"
    assert augmented_body["stage_counts"]["threshold_foreground_pixels"] == 12
    assert augmented_body["stage_counts"]["augmented_foreground_pixels"] == 30
    assert augmented_body["resolved_options"]["mask_augmentation"]["mask_augmentation_steps"] == ["dilate", "fill_holes"]
    augmented_detection = augmented_body["candidate_detections"][0]
    assert augmented_detection["bbox_x"] == 2
    assert augmented_detection["bbox_y"] == 1
    assert augmented_detection["bbox_w"] == 6
    assert augmented_detection["bbox_h"] == 5

    removed = client.get("/live/segmentation", params={"frame_id": "frame-1"})
    assert removed.status_code == 404


def test_api_live_candidate_logging_uses_request_project(monkeypatch):
    data = np.zeros((10, 10), dtype=np.uint8)
    data[2:5, 3:7] = 50
    frame = FrameData(
        sourcePath="/tmp/",
        filename="frame.png",
        frameNumber=7,
        data=data,
        metadata={"run_id": "run-1", "asset_id": "asset-1", "frame_id": "frame-1"},
    )
    monkeypatch.setattr(frame_store, "retrieve_frame", lambda frame_id, context, payload_kind="original": frame)
    client, repository, _ = make_client()
    client.app.state.context.logger = DatabaseLogger(repository)

    response = client.get(
        "/live/detection-candidate",
        params={
            "frame_id": "frame-1",
            "threshold": 1,
            "apply_preprocessing": False,
            "min_perimeter": 0,
            "padding": 0,
        },
    )

    assert response.status_code == 200
    events = {
        row["event_type"]: row
        for row in repository.logs
        if row["event_type"].startswith("detection_candidate.live_")
    }
    assert events["detection_candidate.live_started"]["project_id"] == "project-1"
    assert events["detection_candidate.live_completed"]["project_id"] == "project-1"


def test_api_live_threshold_requires_preprocessed_payload_before_preprocessed_source():
    client, _, _ = make_client()

    response = client.get(
        "/live/threshold",
        params={
            "frame_id": "frame-1",
            "frame_payload_kind": "preprocessed",
            "apply_preprocessing": False,
        },
    )

    assert response.status_code == 422
    assert "Run /live/preprocess first" in response.json()["detail"]


def test_api_live_detection_candidate_requires_preprocessed_payload_before_preprocessed_source():
    client, _, _ = make_client()

    response = client.get(
        "/live/detection-candidate",
        params={
            "frame_id": "frame-1",
            "frame_payload_kind": "preprocessed",
            "apply_preprocessing": False,
        },
    )

    assert response.status_code == 422
    assert "Run /live/preprocess first" in response.json()["detail"]


def test_api_segmentation_options_are_ui_ready():
    client, _, _ = make_client()

    response = client.get("/segmentation/options")

    assert response.status_code == 200
    body = response.json()
    assert body["pipeline_stage_order"] == [
        "source",
        "preprocessing",
        "thresholding",
        "mask_augmentation",
        "roi_assembly",
        "roi_filter",
        "roi_recording",
    ]
    assert "bounded_otsu_canny" in body["supported"]["threshold_methods"]
    assert "erode" in body["supported"]["mask_augmentation_steps"]
    assert "connected_components" in body["supported"]["roi_assembly_methods"]
    assert body["defaults"]["roi_filter"]["min_perimeter"] is None
    assert body["defaults"]["roi_recording"]["small_roi_encoding"] == "jpg"
    assert body["defaults"]["roi_recording"]["large_roi_encoding"] == "jpg"
    assert body["defaults"]["roi_recording"]["large_roi_min_pixels"] == 1_000
    assert body["defaults"]["preprocessing"]["min_field_value"] is None
    assert body["defaults"]["preprocessing"]["max_field_value"] is None
    preprocessing_fields = {field["key"]: field for field in body["fields"]["preprocessing"]}
    assert preprocessing_fields["min_field_value"]["type"] == "nullable-number"
    assert preprocessing_fields["max_field_value"]["type"] == "nullable-number"
    threshold_fields = {field["key"]: field for field in body["fields"]["thresholding"]}
    assert threshold_fields["canny_low_threshold"]["threshold_methods"] == [
        "canny",
        "bounded_otsu_canny",
    ]
    assert body["fields"]["mask_augmentation"][1]["type"] == "multi-enum"


def test_api_can_create_queue_job():
    client, repository, _ = make_client()
    headers = auth_headers(client)

    response = client.post(
        "/jobs",
        headers=headers,
        json={
            "stage": "extract_frames",
            "run_id": "run-1",
            "asset_id": "asset-1",
            "payload": {"source_path": "/tmp/source.avi"},
        },
    )

    assert response.status_code == 200
    assert response.json()["job"]["stage"] == "extract_frames"
    assert response.json()["job"]["project_id"] == "project-1"
    assert repository.created_jobs[0]["run_id"] == "run-1"
    assert repository.created_jobs[0]["project_id"] == "project-1"
    assert repository.created_jobs[0]["submitted_by_user_id"] == "user-1"
    assert repository.created_jobs[0]["submitted_by_username"] == "ada"


@pytest.mark.parametrize(
    ("source_key", "selection"),
    [
        ("targets", {"asset_ids": ["asset-1"]}),
        ("selection", {"frame_ids": ["frame-1"]}),
        ("targets", {"collections": ["tow-1"]}),
        ("selection", {"collection": ["tow-1"]}),
    ],
)
def test_api_forwards_bounded_processing_series_targets_without_preset_snapshot(monkeypatch, source_key, selection):
    client, _, _ = make_client(auth_enabled=True)
    headers = auth_headers(client)
    captured = {}

    class FakeProcessingQueueService:
        def __init__(self, context):
            captured["context"] = context

        def create_series(self, request, *, project_id):
            captured["request"] = request
            captured["project_id"] = project_id
            return {"id": "series-1", "project_id": project_id}

    monkeypatch.setattr("Pelagia.api.routes.processing.ProcessingQueueService", FakeProcessingQueueService)

    response = client.post(
        "/processing/series",
        headers=headers,
        json={
            source_key: selection,
            "steps": [{"stage": "segment"}],
        },
    )

    assert response.status_code == 200
    assert response.json()["series"]["id"] == "series-1"
    assert captured["project_id"] == "project-1"
    assert captured["request"].preset_snapshot == {}
    assert captured["request"].selection == selection
    assert captured["request"].steps[0]["filters"]["asset_ids"] == selection.get("asset_ids", [])
    assert captured["request"].steps[0]["filters"]["frame_ids"] == selection.get("frame_ids", [])
    expected_collections = selection.get("collections") or selection.get("collection", [])
    assert captured["request"].steps[0]["filters"]["collection"] == expected_collections


def test_api_rejects_processing_series_without_a_bounded_target():
    client, _, _ = make_client(auth_enabled=True)
    headers = auth_headers(client)

    response = client.post(
        "/processing/series",
        headers=headers,
        json={"targets": {}, "steps": [{"stage": "segment"}]},
    )

    assert response.status_code == 422
    assert response.json()["detail"] == "A processing series requires at least one asset, frame, or collection target."


def test_api_processing_series_retry_reports_archived_child_conflict(monkeypatch):
    client, repository, _ = make_client(auth_enabled=True)
    headers = auth_headers(client)

    def reject_retry(*_args, **_kwargs):
        raise ValueError("Archived processing jobs must be restored before retrying this series: job-1")

    monkeypatch.setattr(repository, "retry_processing_series", reject_retry, raising=False)
    response = client.post(
        "/processing/series/series-1/retry",
        headers=headers,
        json={"reason": "try again"},
    )

    assert response.status_code == 409
    assert response.json()["detail"] == (
        "Archived processing jobs must be restored before retrying this series: job-1"
    )


@pytest.mark.parametrize("kind", ["queue", "series"])
def test_api_accepts_durable_processing_criteria_without_planning(monkeypatch, kind):
    client, repository, _ = make_client(auth_enabled=True)
    headers = auth_headers(client)
    calls = []

    class FakeSubmissionService:
        def __init__(self, context):
            assert context.repository is repository

        def submit(self, **kwargs):
            calls.append(kwargs)
            return {"id": "submission-1", "status": "accepted", "result": None, **kwargs}

    def forbidden_planning(*args, **kwargs):
        pytest.fail("Acceptance must not enumerate frames or create processing jobs")

    monkeypatch.setattr("Pelagia.api.routes.processing.ProcessingSubmissionService", FakeSubmissionService)
    monkeypatch.setattr(repository, "create_job", forbidden_planning)
    monkeypatch.setattr(repository, "plan_preprocess_frames", forbidden_planning, raising=False)
    request = {
        "stage": "preprocess_frames",
        "filters": {"collection": ["tow-1"], "preprocessing_status": ["unknown", "failed"]},
        "options": {"apply_mask": True},
    } if kind == "queue" else {
        "selection": {"collections": ["tow-1"]},
        "steps": [{"stage": "preprocess_frames", "options": {"apply_mask": True}}],
    }
    response = client.post("/processing/submissions", headers=headers, json={
        "request_id": "ac7abebf-7521-4426-9753-b58fa00e8f7c", "kind": kind, "request": request,
    })

    assert response.status_code == 202, response.text
    assert response.json()["submission"]["status"] == "accepted"
    assert response.json()["submission"]["result"] is None
    assert len(calls) == 1
    assert calls[0]["project_id"] == "project-1"
    assert calls[0]["submitted_by_user_id"] == "user-1"
    assert calls[0]["submitted_by_username"] == "ada"
    assert calls[0]["kind"] == kind
    saved = calls[0]["request"]
    if kind == "queue":
        assert saved["filters"]["collection"] == ["tow-1"]
        assert saved["filters"]["preprocessing_status"] == ["unknown", "failed"]
        assert not saved["filters"].get("frame_ids")
    else:
        assert saved["selection"]["collections"] == ["tow-1"]


@pytest.mark.parametrize("invalid", [
    {"request_id": "not-a-uuid"},
    {"request": {"stage": "nonexistent", "filters": {}}},
    {"request": {"stage": "segment", "filters": {"misspelled_gate": ["succeeded"]}}},
    {"request": {"stage": "segment", "dry_run": True}},
    {"project_id": "another-project"},
])
def test_api_rejects_invalid_durable_processing_submission(monkeypatch, invalid):
    client, _, _ = make_client()

    class ForbiddenSubmissionService:
        def __init__(self, context):
            pass

        def submit(self, **kwargs):
            pytest.fail("Invalid submissions must not be persisted")

    monkeypatch.setattr("Pelagia.api.routes.processing.ProcessingSubmissionService", ForbiddenSubmissionService)
    response = client.post("/processing/submissions", json={
        "request_id": "ac7abebf-7521-4426-9753-b58fa00e8f7c", "kind": "queue",
        "request": {"stage": "segment", "filters": {"collection": ["tow-1"]}},
        **invalid,
    })
    assert response.status_code == 422, response.text


def test_api_processing_submission_reads_are_project_scoped(monkeypatch):
    client, repository, _ = make_client(auth_enabled=True)
    headers = auth_headers(client)
    reads = []

    def list_submissions(*, project_id, limit=50, **kwargs):
        reads.append(("list", project_id))
        return [{"id": "submission-1", "project_id": project_id, "status": "planning"}]

    def get_submission(submission_id, *, project_id):
        reads.append(("get", project_id))
        return None

    monkeypatch.setattr(repository, "list_processing_submissions", list_submissions, raising=False)
    monkeypatch.setattr(repository, "get_processing_submission", get_submission, raising=False)
    listed = client.get("/processing/submissions", headers=headers)
    missing = client.get("/processing/submissions/42803b26-35a9-46a4-ad1f-5d28e5b4daa5", headers=headers)
    assert listed.status_code == 200, listed.text
    assert listed.json()["submissions"][0]["status"] == "planning"
    assert missing.status_code == 404
    assert reads == [("list", "project-1"), ("get", "project-1")]


def test_api_processing_submission_requires_authentication():
    client, _, _ = make_client(auth_enabled=True)
    response = client.post("/processing/submissions", json={
        "request_id": "ac7abebf-7521-4426-9753-b58fa00e8f7c", "kind": "queue",
        "request": {"stage": "segment", "filters": {"collection": ["tow-1"]}},
    })
    assert response.status_code == 401


def test_api_processing_submission_requires_project_write_access():
    client, repository, _ = make_client(auth_enabled=True)
    repository.memberships[("user-1", "project-1")] = "viewer"
    headers = auth_headers(client)
    response = client.post("/processing/submissions", headers=headers, json={
        "request_id": "ac7abebf-7521-4426-9753-b58fa00e8f7c", "kind": "queue",
        "request": {"stage": "segment", "filters": {"collection": ["tow-1"]}},
    })
    assert response.status_code == 403


def test_api_processing_submission_cancel_requires_authentication(monkeypatch):
    client, repository, _ = make_client(auth_enabled=True)
    monkeypatch.setattr(
        repository,
        "cancel_processing_submission",
        lambda *args, **kwargs: pytest.fail("Unauthenticated cancellation reached storage"),
        raising=False,
    )

    response = client.post(
        "/processing/submissions/42803b26-35a9-46a4-ad1f-5d28e5b4daa5/cancel",
        json={"reason": "operator request"},
    )

    assert response.status_code == 401


def test_api_processing_submission_cancel_requires_project_write_access(monkeypatch):
    client, repository, _ = make_client(auth_enabled=True)
    repository.memberships[("user-1", "project-1")] = "viewer"
    headers = auth_headers(client)
    monkeypatch.setattr(
        repository,
        "cancel_processing_submission",
        lambda *args, **kwargs: pytest.fail("Read-only cancellation reached storage"),
        raising=False,
    )

    response = client.post(
        "/processing/submissions/42803b26-35a9-46a4-ad1f-5d28e5b4daa5/cancel",
        headers=headers,
        json={"reason": "operator request"},
    )

    assert response.status_code == 403


def test_api_processing_submission_cancel_is_project_scoped(monkeypatch):
    client, repository, _ = make_client(auth_enabled=True)
    default_headers = auth_headers(client)
    other_headers = auth_headers(client, username="admin", project_key="other")
    calls = []

    def cancel_submission(submission_id, *, project_id, reason=None):
        calls.append((submission_id, project_id, reason))
        if project_id != "project-1":
            return None
        return {
            "id": submission_id,
            "project_id": project_id,
            "status": "cancelled",
            "cancellation_reason": reason,
        }

    monkeypatch.setattr(
        repository, "cancel_processing_submission", cancel_submission, raising=False,
    )
    path = "/processing/submissions/42803b26-35a9-46a4-ad1f-5d28e5b4daa5/cancel"

    missing = client.post(path, headers=other_headers, json={"reason": "operator request"})
    cancelled = client.post(path, headers=default_headers, json={"reason": "operator request"})

    assert missing.status_code == 404
    assert cancelled.status_code == 200
    assert cancelled.json()["submission"]["status"] == "cancelled"
    assert calls == [
        ("42803b26-35a9-46a4-ad1f-5d28e5b4daa5", "project-2", "operator request"),
        ("42803b26-35a9-46a4-ad1f-5d28e5b4daa5", "project-1", "operator request"),
    ]


def test_api_processing_submission_conflicting_retry_returns_409(monkeypatch):
    from Pelagia.services.processing_queue import ProcessingSubmissionConflict

    client, _, _ = make_client()

    class ConflictingSubmissionService:
        def __init__(self, context):
            pass

        def submit(self, **kwargs):
            raise ProcessingSubmissionConflict("request_id was already used for a different request")

    monkeypatch.setattr("Pelagia.api.routes.processing.ProcessingSubmissionService", ConflictingSubmissionService)
    response = client.post("/processing/submissions", json={
        "request_id": "ac7abebf-7521-4426-9753-b58fa00e8f7c", "kind": "queue",
        "request": {"stage": "segment", "filters": {"collection": ["tow-1"]}},
    })
    assert response.status_code == 409


def test_api_lifespan_dispatches_submissions_without_browser_polling(monkeypatch):
    from threading import Event
    from types import SimpleNamespace

    dispatched = Event()
    closed = Event()
    context = SimpleNamespace(
        repository=SimpleNamespace(claim_processing_submission=lambda **kwargs: None),
        close=closed.set,
    )

    class FakeSubmissionService:
        def __init__(self, supplied_context):
            assert supplied_context is context

        def dispatch(self, *, limit):
            assert not closed.is_set()
            dispatched.set()
            return 0

    monkeypatch.setattr(AppContext, "from_config", classmethod(lambda cls, config: context))
    monkeypatch.setattr("Pelagia.services.processing_queue.ProcessingSubmissionService", FakeSubmissionService)
    with TestClient(create_app(CoreConfig())):
        assert dispatched.wait(timeout=3), "Durable planning must run without a browser request"
        assert not closed.is_set()
    assert closed.is_set()


def test_api_lifespan_closes_context_before_waiting_for_blocked_dispatch(monkeypatch):
    from threading import Event
    from types import SimpleNamespace

    entered = Event()
    closed = Event()
    released_by_close = Event()
    context = SimpleNamespace(
        repository=SimpleNamespace(claim_processing_submission=lambda **kwargs: None),
        close=closed.set,
    )

    class BlockingSubmissionService:
        def __init__(self, supplied_context):
            assert supplied_context is context

        def dispatch(self, *, limit):
            assert limit == 4
            entered.set()
            if closed.wait(timeout=2):
                released_by_close.set()
            return 0

    monkeypatch.setattr(AppContext, "from_config", classmethod(lambda cls, config: context))
    monkeypatch.setattr("Pelagia.services.processing_queue.ProcessingSubmissionService", BlockingSubmissionService)
    with TestClient(create_app(CoreConfig())):
        assert entered.wait(timeout=1)

    assert closed.is_set()
    assert released_by_close.is_set()


def test_api_create_queue_job_rejects_cross_project_asset():
    client, repository, _ = make_client()
    headers = auth_headers(client, username="admin", project_key="other")

    response = client.post(
        "/jobs",
        headers=headers,
        json={
            "stage": "extract_frames",
            "run_id": "run-1",
            "asset_id": "asset-1",
            "payload": {"source_path": "/tmp/source.avi"},
        },
    )

    assert response.status_code == 404
    assert repository.created_jobs == []


def test_api_lists_jobs_without_details_by_default():
    client, _, _ = make_client()

    response = client.get("/jobs")

    assert response.status_code == 200
    job = response.json()["jobs"][0]
    assert job["include_details"] is False
    assert job["payload_bytes"] == 1024
    assert job["result_bytes"] == 2048
    assert "payload" not in job
    assert "result" not in job


def test_api_lists_jobs_with_details_when_requested():
    client, _, _ = make_client()

    response = client.get("/jobs?include_details=true")

    assert response.status_code == 200
    job = response.json()["jobs"][0]
    assert job["include_details"] is True
    assert job["payload"]["frame_ids"] == ["frame-1"]
    assert job["result"]["detection_ids"] == ["det-1"]


def test_api_queue_status_is_project_scoped_and_forwards_filters():
    client, repository, _ = make_client(auth_enabled=True)
    captured = {}

    def get_queue_status_snapshot(**kwargs):
        captured.update(kwargs)
        return {
            "as_of": datetime.now(timezone.utc),
            "total": {"job_count": 0},
            "by_stage": [],
            "work_groups": [],
            "jobs": [],
            "recent_failures": [],
        }

    repository.get_queue_status_snapshot = get_queue_status_snapshot
    response = client.get(
        "/jobs/status?stage=segment&status=queued&job_limit=12",
        headers=auth_headers(client, username="admin", project_key="other"),
    )

    assert response.status_code == 200
    assert response.json()["scope"]["project_id"] == "project-2"
    assert captured["project_id"] == "project-2"
    assert captured["stages"] == ["segment"]
    assert captured["statuses"] == ["queued"]
    assert captured["job_limit"] == 12


def test_api_queue_status_rejects_oversized_limits_before_storage_access():
    client, _, _ = make_client(auth_enabled=True)

    response = client.get("/jobs/status?job_limit=251", headers=auth_headers(client))

    assert response.status_code == 422


def test_api_streams_project_scoped_job_event_replay():
    client, repository, _ = make_client(auth_enabled=True)
    repository.job_events = [
        {"id": 3, "event_type": "job.completed", "payload": {"job_id": "job-1"}},
        {"id": 4, "event_type": "job.created", "payload": {"job_id": "job-2"}},
    ]

    response = client.get(
        "/jobs/stream?after_id=0&wait_seconds=0",
        headers={**auth_headers(client), "Last-Event-ID": "2"},
    )

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert response.headers["cache-control"] == "no-cache"
    assert response.text.startswith('id: 3\nevent: job.completed\ndata: {"id":3')
    assert 'id: 4\nevent: job.created\ndata: {"id":4' in response.text
    assert repository.job_event_calls[-1]["project_id"] == "project-1"
    # The standard SSE replay cursor wins over the query fallback.
    assert repository.job_event_calls[-1]["after_id"] == 2


def test_api_job_stream_replays_backlog_without_skipping_pages():
    client, repository, _ = make_client(auth_enabled=True)
    repository.job_events = [
        {"id": event_id, "event_type": "job.progress_updated"}
        for event_id in range(1, 8)
    ]
    headers = auth_headers(client)
    cursor = 0
    received = []
    for _ in range(4):
        response = client.get(
            f"/jobs/stream?after_id={cursor}&limit=2&wait_seconds=0",
            headers=headers,
        )
        assert response.status_code == 200
        ids = [int(line.removeprefix("id: ")) for line in response.text.splitlines() if line.startswith("id: ")]
        received.extend(ids)
        cursor = ids[-1]
    assert received == list(range(1, 8))
    assert repository.job_event_calls[-1]["ascending"] is True


def test_api_job_stream_requires_auth_and_emits_heartbeat_when_idle():
    client, repository, _ = make_client(auth_enabled=True)

    unauthenticated = client.get("/jobs/stream?wait_seconds=0")
    assert unauthenticated.status_code == 401

    response = client.get(
        "/jobs/stream?after_id=1&wait_seconds=0",
        headers=auth_headers(client, username="admin", project_key="other"),
    )

    assert response.status_code == 200
    assert response.text == ": heartbeat\n\n"
    assert repository.job_event_calls[-1]["project_id"] == "project-2"


def test_api_job_stream_rejects_invalid_last_event_id():
    client, _, _ = make_client(auth_enabled=True)

    response = client.get(
        "/jobs/stream",
        headers={**auth_headers(client), "Last-Event-ID": "not-an-event-id"},
    )

    assert response.status_code == 422
    assert "Last-Event-ID" in response.json()["detail"]


def test_api_job_retry_records_operator_reason():
    client, repository, _ = make_client()

    response = client.post(
        "/jobs/job-1/retry",
        headers=auth_headers(client),
        json={"reason": "resolved transient storage outage"},
    )

    assert response.status_code == 200
    assert repository.retry_job_calls == [
        ("job-1", {"project_id": "project-1", "reason": "resolved transient storage outage"})
    ]


def test_api_can_clear_jobs():
    client, repository, _ = make_client()
    headers = auth_headers(client)

    response = client.post(
        "/jobs/clear",
        headers=headers,
        json={
            "stage": ["extract_frames"],
            "status": ["queued", "leased"],
            "reason": "reset queue",
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert body["matched_count"] == 1
    assert body["cancellable_count"] == 1
    assert body["cancelled_count"] == 1
    assert body["jobs"][0]["status"] == "cancelled"
    assert repository.cancel_job_calls[-1]["project_id"] == "project-1"
    assert repository.cancel_job_calls[-1]["stages"] == ["extract_frames"]
    assert repository.cancel_job_calls[-1]["statuses"] == ["queued", "leased"]
    assert repository.cancel_job_calls[-1]["reason"] == "reset queue"


def test_api_can_pause_and_resume_a_stage_queue():
    client, repository, _ = make_client()
    headers = auth_headers(client)

    paused = client.post(
        "/jobs/control",
        headers=headers,
        json={"action": "pause", "stage": ["classify"], "reason": "hold ML work"},
    )
    resumed = client.post(
        "/jobs/control",
        headers=headers,
        json={"action": "resume", "stage": ["classify"]},
    )

    assert paused.status_code == 200
    assert paused.json()["paused_count"] == 1
    assert resumed.status_code == 200
    assert resumed.json()["resumed_count"] == 1
    assert repository.control_job_calls[0] == (
        "pause",
        {
            "project_id": "project-1",
            "run_id": None,
            "asset_id": None,
            "stages": ["classify"],
            "job_ids": [],
            "worker_id": None,
            "reason": "hold ML work",
        },
    )


def test_api_clear_jobs_supports_dry_run():
    client, repository, _ = make_client()
    headers = auth_headers(client)

    response = client.post(
        "/jobs/clear",
        headers=headers,
        json={"dry_run": True, "worker_id": "worker-1"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["dry_run"] is True
    assert body["matched_count"] == 1
    assert body["cancelled_count"] == 0
    assert body["jobs"] == []
    assert repository.cancel_job_calls[-1]["worker_id"] == "worker-1"
    assert repository.cancel_job_calls[-1]["dry_run"] is True


def test_api_clear_jobs_accepts_empty_body():
    client, repository, _ = make_client()
    headers = auth_headers(client)

    response = client.post("/jobs/clear", headers=headers)

    assert response.status_code == 200
    assert response.json()["cancelled_count"] == 1
    assert repository.cancel_job_calls[-1]["project_id"] == "project-1"


def test_api_clear_jobs_delete_mode_dispatches_to_delete_jobs():
    client, repository, _ = make_client()
    headers = auth_headers(client)

    response = client.post(
        "/jobs/clear",
        headers=headers,
        json={"mode": "delete", "status": ["cancelled"], "stage": ["extract_frames"]},
    )

    assert response.status_code == 200
    assert response.json()["deleted_count"] == 1
    assert repository.delete_job_calls[-1]["project_id"] == "project-1"
    assert repository.delete_job_calls[-1]["statuses"] == ["cancelled"]
    assert repository.delete_job_calls[-1]["stages"] == ["extract_frames"]
    assert repository.cancel_job_calls == []


def test_api_clear_jobs_uses_active_project_scope():
    client, repository, _ = make_client()
    headers = auth_headers(client, username="admin", project_key="other")

    response = client.post("/jobs/clear", headers=headers, json={})

    assert response.status_code == 200
    assert response.json()["matched_count"] == 0
    assert repository.cancel_job_calls[-1]["project_id"] == "project-2"


def test_api_clear_jobs_rejects_invalid_filters():
    client, _, _ = make_client()
    headers = auth_headers(client)

    response = client.post(
        "/jobs/clear",
        headers=headers,
        json={"status": ["not-a-status"]},
    )

    assert response.status_code == 422


def test_api_can_create_and_list_structured_logs():
    client, repository, _ = make_client()

    create_response = client.post(
        "/logs",
        json={
            "event_type": "ui.status_loaded",
            "message": "Status page loaded",
            "level": "info",
            "duration_ms": 12.5,
            "payload": {"route": "/status"},
        },
    )
    list_response = client.get("/logs?level=warning&limit=5&offset=10")

    assert create_response.status_code == 200
    assert create_response.json()["log"]["event_type"] == "ui.status_loaded"
    assert repository.logs[0]["duration_ms"] == 12.5
    assert list_response.status_code == 200
    assert list_response.json()["logs"][0]["level"] == "warning"
    assert list_response.json()["logs"][0]["limit"] == 5
    assert list_response.json()["logs"][0]["offset"] == 10


def test_api_can_list_and_read_physical_log_files(tmp_path):
    client, _, _ = make_client()
    log_dir = tmp_path / "logs"
    log_dir.mkdir()
    log_path = log_dir / "worker-special.log"
    log_path.write_text("first\nsecond\nthird\n", encoding="utf-8")
    client.app.state.context.config.logging.log_path = log_dir

    list_response = client.get("/logs/files?root=configured")
    read_response = client.get("/logs/files/worker-special.log?root=configured&tail_lines=2")
    traversal_response = client.get("/logs/files/%2E%2E/secret.log?root=configured")

    assert list_response.status_code == 200
    listed = list_response.json()["files"]
    assert listed[0]["root"] == "configured"
    assert listed[0]["relative_path"] == "worker-special.log"
    assert listed[0]["size_bytes"] == log_path.stat().st_size
    assert read_response.status_code == 200
    body = read_response.json()
    assert body["file"]["relative_path"] == "worker-special.log"
    assert body["lines"] == ["second", "third"]
    assert body["text"] == "second\nthird"
    assert traversal_response.status_code == 422


def test_api_physical_logs_require_admin_and_support_zstd(tmp_path):
    import zstandard

    client, _, _ = make_client(auth_enabled=True)
    client.app.state.context.config.logging.log_path = tmp_path
    path = tmp_path / "output.1.jsonl.zst"
    path.write_bytes(zstandard.ZstdCompressor().compress(b'{"message":"first"}\n{"message":"second"}\n'))
    (tmp_path / ".sequence").write_text("123")
    editor_headers = auth_headers(client)
    assert client.get("/logs/files?root=configured", headers=editor_headers).status_code == 403
    assert client.get(f"/logs/files/{path.name}?root=configured", headers=editor_headers).status_code == 403
    admin_headers = auth_headers(client, username="admin")
    listing = client.get("/logs/files?root=configured", headers=admin_headers)
    assert [entry["name"] for entry in listing.json()["files"]] == [path.name]
    response = client.get(f"/logs/files/{path.name}?root=configured&tail_lines=1", headers=admin_headers)
    assert response.status_code == 200
    assert response.json()["lines"] == ['{"message":"second"}']
    assert client.get("/logs/files/.sequence?root=configured", headers=admin_headers).status_code == 422


def test_api_file_output_preserves_project_scope_and_replay_after_rotation(tmp_path):
    from Pelagia.storage.output import OutputStore

    client, repository, _ = make_client(auth_enabled=True)
    config = client.app.state.context.config.logging
    config.log_path = tmp_path
    config.max_bytes = 200
    store = OutputStore(config)
    repository.append_log = lambda **record: store.append(record)
    repository.list_logs = store.list_logs
    repository.list_job_events = store.list_job_events
    headers = auth_headers(client)
    assert client.post("/logs", headers=headers, json={"event_type": "ui.output"}).status_code == 200
    first = store.append({"event_type": "job.created", "project_id": "project-1"}, stream="events")
    store.append({"event_type": "job.created", "project_id": "project-2"}, stream="events")
    second = store.append({"event_type": "job.completed", "project_id": "project-1"}, stream="events")
    store.prune()

    logs = client.get("/logs", headers=headers).json()["logs"]
    assert logs and all(row["project_id"] == "project-1" for row in logs)
    response = client.get("/jobs/stream?after_id=0&limit=1&wait_seconds=0", headers=headers)
    assert f'id: {first["id"]}\n' in response.text
    response = client.get(f'/jobs/stream?after_id={first["id"]}&limit=1&wait_seconds=0', headers=headers)
    assert f'id: {second["id"]}\n' in response.text
    assert "project-2" not in response.text


def test_api_physical_logs_reject_escaping_symlinks(tmp_path):
    client, _, _ = make_client()
    log_dir = tmp_path / "logs"
    log_dir.mkdir()
    secret = tmp_path / "secret.jsonl"
    secret.write_text("secret")
    (log_dir / "escape.jsonl").symlink_to(secret)
    client.app.state.context.config.logging.log_path = log_dir
    assert client.get("/logs/files/escape.jsonl?root=configured").status_code == 404
    assert client.get("/logs/files?root=configured").json()["files"] == []


@pytest.mark.parametrize("query", [
    "/logs?offset=10001", "/jobs/events?offset=10001", "/jobs/events?limit=1001",
])
def test_api_output_history_bounds_query_memory(query):
    client, _, _ = make_client()
    assert client.get(query).status_code == 422


def test_api_output_rejects_resource_ids_outside_selected_project():
    client, repository, _ = make_client(auth_enabled=True)
    headers = auth_headers(client)
    response = client.post("/logs", headers=headers, json={
        "event_type": "ui.output", "job_id": "00000000-0000-0000-0000-000000000099",
    })
    assert response.status_code == 404
    assert repository.logs == []
    response = client.post("/logs", headers=headers, json={"event_type": "ui.output", "job_id": "invalid"})
    assert response.status_code == 422


def test_api_can_queue_segmentation_job():
    client, repository, _ = make_client()
    headers = auth_headers(client)

    response = client.post(
        "/segmentation/jobs",
        headers=headers,
        json={
            "run_id": "run-1",
            "asset_id": "asset-1",
            "frame_ids": ["frame-1"],
            "padding": 4,
            "roi_encoding": "raw",
            "mask_augmentation_steps": ["erode"],
            "erode_kernel_w": 5,
            "erode_kernel_h": 3,
            "erode_iterations": 2,
            "roi_assembly_method": "contours",
            "min_area": 7,
            "min_width": 2,
            "store_roi_payload_min_area": 20,
            "always_store_mask": False,
            "min_field_value": 2,
            "max_field_value": 200,
        },
    )

    assert response.status_code == 200
    assert response.json()["job"]["stage"] == "segment"
    assert response.json()["job"]["project_id"] == "project-1"
    assert repository.created_jobs[-1]["run_id"] == "run-1"
    assert repository.created_jobs[-1]["asset_id"] == "asset-1"
    assert repository.created_jobs[-1]["payload"]["frame_ids"] == ["frame-1"]
    assert repository.created_jobs[-1]["payload"]["padding"] == 4
    assert repository.created_jobs[-1]["payload"]["roi_encoding"] == "raw"
    assert repository.created_jobs[-1]["payload"]["mask_augmentation_steps"] == ["erode"]
    assert repository.created_jobs[-1]["payload"]["erode_kernel_w"] == 5
    assert repository.created_jobs[-1]["payload"]["erode_iterations"] == 2
    assert repository.created_jobs[-1]["payload"]["roi_assembly_method"] == "contours"
    assert repository.created_jobs[-1]["payload"]["min_area"] == 7
    assert repository.created_jobs[-1]["payload"]["min_width"] == 2
    assert repository.created_jobs[-1]["payload"]["store_roi_payload_min_area"] == 20
    assert repository.created_jobs[-1]["payload"]["always_store_mask"] is False
    assert repository.created_jobs[-1]["payload"]["min_field_value"] == 2
    assert repository.created_jobs[-1]["payload"]["max_field_value"] == 200


def test_api_rejects_preprocessed_segmentation_job_for_unprocessed_frames():
    client, repository, _ = make_client()
    headers = auth_headers(client)

    response = client.post(
        "/segmentation/jobs",
        headers=headers,
        json={
            "run_id": "run-1",
            "asset_id": "asset-1",
            "frame_ids": ["frame-1"],
            "frame_payload_kind": "preprocessed",
        },
    )

    assert response.status_code == 422
    assert "lack preprocessed payloads" in response.json()["detail"]
    assert repository.created_jobs == []


def test_api_validate_segmentation_resolves_without_queueing():
    client, repository, _ = make_client()

    response = client.post(
        "/segmentation/validate",
        json={
            "asset_id": "asset-1",
            "frame_ids": ["frame-1"],
            "threshold_method": "adaptive_mean",
            "mask_augmentation_steps": ["open", "fill_holes"],
            "open_iterations": 2,
            "dry_run": True,
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert body["valid"] is True
    assert body["payload"]["threshold_method"] == "adaptive_mean"
    assert body["payload"]["mask_augmentation_steps"] == ["open", "fill_holes"]
    assert body["resolved_options"]["mask_augmentation"]["mask_augmentation_enabled"] is True
    assert body["resolved_options"]["mask_augmentation"]["open_iterations"] == 2
    assert repository.created_jobs == []


def test_api_validate_segmentation_accepts_ordered_mask_layers_and_rejects_mixed_legacy_fields():
    client, repository, _ = make_client()
    layers = [{
        "id": "grow-a", "operation": "dilate", "enabled": True,
        "parameters": {"kernel_w": 5, "kernel_h": 3, "iterations": 2},
    }, {
        "id": "grow-b", "operation": "dilate", "enabled": False,
        "parameters": {"kernel_w": 3, "kernel_h": 3, "iterations": 1},
    }]

    response = client.post(
        "/segmentation/validate",
        json={"asset_id": "asset-1", "frame_ids": ["frame-1"],
              "mask_augmentation_layers": layers},
    )

    assert response.status_code == 200
    assert response.json()["payload"]["mask_augmentation_layers"] == layers
    assert repository.created_jobs == []

    mixed = client.post(
        "/segmentation/validate",
        json={"asset_id": "asset-1", "mask_augmentation_layers": layers,
              "mask_augmentation_steps": ["dilate"]},
    )
    assert mixed.status_code == 422
    assert "cannot be combined with legacy" in mixed.json()["detail"]


def test_api_queue_segmentation_dry_run_does_not_create_job():
    client, repository, _ = make_client()
    headers = auth_headers(client)

    response = client.post(
        "/segmentation/jobs",
        headers=headers,
        json={"asset_id": "asset-1", "frame_ids": ["frame-1"], "dry_run": True},
    )

    assert response.status_code == 200
    assert response.json()["dry_run"] is True
    assert response.json()["payload"]["frame_ids"] == ["frame-1"]
    assert repository.created_jobs == []


def test_api_segmentation_rejects_invalid_enum_values():
    client, _, _ = make_client()
    headers = auth_headers(client)

    response = client.post(
        "/segmentation/jobs",
        headers=headers,
        json={"asset_id": "asset-1", "threshold_method": "definitely-not-real"},
    )

    assert response.status_code == 422


def test_api_can_queue_frame_preprocess_job():
    client, repository, _ = make_client()
    headers = auth_headers(client)

    response = client.post(
        "/frame/preprocess/jobs",
        headers=headers,
        json={
            "frame_ids": ["frame-1"],
            "min_field_value": 2,
            "max_field_value": 200,
            "encoding": "jpg",
        },
    )

    assert response.status_code == 200
    assert response.json()["job"]["stage"] == "preprocess_frames"
    assert response.json()["job"]["project_id"] == "project-1"
    assert repository.created_jobs[-1]["run_id"] == "run-1"
    assert repository.created_jobs[-1]["asset_id"] == "asset-1"
    assert repository.created_jobs[-1]["payload"]["frame_ids"] == ["frame-1"]
    assert repository.created_jobs[-1]["payload"]["min_field_value"] == 2
    assert repository.created_jobs[-1]["payload"]["max_field_value"] == 200
    assert repository.created_jobs[-1]["payload"]["encoding"] == "jpg"


def test_api_rejects_removed_preprocessing_field_parameters():
    client, repository, _ = make_client()
    headers = auth_headers(client)

    preprocess_response = client.post(
        "/frame/preprocess/jobs",
        headers=headers,
        json={"frame_ids": ["frame-1"], "flatfield_q": 0.5},
    )
    segmentation_response = client.post(
        "/segmentation/jobs",
        headers=headers,
        json={"frame_ids": ["frame-1"], "background_correction": True},
    )

    assert preprocess_response.status_code == 422
    assert segmentation_response.status_code == 422
    assert repository.created_jobs == []


def test_api_can_generate_frame_background(monkeypatch):
    from Pelagia.services.pipeline import PipelineService

    calls = []

    def fake_generate_background_for_frames(self, frame_ids, **kwargs):
        calls.append((frame_ids, kwargs))
        return {
            "background_payload_ref": "background-key",
            "frame_ids": frame_ids,
            "frame_count": len(frame_ids),
            "updated_frame_count": len(frame_ids),
        }

    monkeypatch.setattr(PipelineService, "generate_background", fake_generate_background_for_frames)
    client, _, _ = make_client()

    response = client.post(
        "/frame/background",
        json={
            "frame_ids": ["frame-1"],
            "payload_kind": "original",
            "encoding": "raw",
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert body["stage"] == PipelineStage.BACKGROUND_FRAMES.value
    assert body["run_id"] == "run-1"
    assert body["asset_id"] == "asset-1"
    assert body["background_payload_ref"] == "background-key"
    assert calls[0][0] == ["frame-1"]
    assert calls[0][1]["payload_kind"] == "original"
    assert calls[0][1]["encoding"] == "raw"


def test_api_can_queue_frame_background_job():
    client, repository, _ = make_client()
    headers = auth_headers(client)

    response = client.post(
        "/frame/background/jobs",
        headers=headers,
        json={
            "frame_ids": ["frame-1"],
            "payload_kind": "original",
            "encoding": "zstd",
            "window_stride": 25,
            "window_width": 125,
            "priority": 7,
            "depends_on": ["job-1"],
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert body["job"]["stage"] == PipelineStage.BACKGROUND_FRAMES.value
    assert body["job"]["run_id"] == "run-1"
    assert body["job"]["asset_id"] == "asset-1"
    assert body["job"]["priority"] == 7
    assert body["job"]["depends_on"] == ["job-1"]
    assert repository.created_jobs[-1]["stage"] == PipelineStage.BACKGROUND_FRAMES.value
    assert repository.created_jobs[-1]["payload"]["frame_ids"] == ["frame-1"]
    assert repository.created_jobs[-1]["payload"]["payload_kind"] == "original"
    assert repository.created_jobs[-1]["payload"]["encoding"] == "zstd"
    assert repository.created_jobs[-1]["payload"]["window_stride"] == 25
    assert repository.created_jobs[-1]["payload"]["window_width"] == 125


def test_api_returns_stored_flatfield_profile():
    client, repository, _ = make_client()
    repository.flatfield_profile = [10.0, 20.0, 30.0]
    repository.flatfield_metadata = {"flatfield_method": "column_mean", "window_center": 25}

    response = client.get("/frames/frame-1/flatfield-profile")

    assert response.status_code == 200
    assert response.json() == {
        "frame_id": "frame-1",
        "profile": [10.0, 20.0, 30.0],
        "metadata": {"flatfield_method": "column_mean", "window_center": 25},
    }


def test_api_queue_frame_background_job_dry_run_does_not_create_job():
    client, repository, _ = make_client()
    headers = auth_headers(client)

    response = client.post(
        "/frame/background/jobs",
        headers=headers,
        json={"asset_id": "asset-1", "start_frame": 2, "end_frame": 4, "dry_run": True},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["dry_run"] is True
    assert body["asset_id"] == "asset-1"
    assert body["payload"]["frame_ids"] == ["frame-1"]
    assert body["payload"]["start_frame"] == 2
    assert repository.created_jobs == []


def test_api_frame_endpoints_accept_dimension_resize(monkeypatch):
    from Pelagia.api.routes import frame

    calls = []

    def fake_retrieve_frame(frame_id, context=None, payload_kind="original"):
        calls.append((frame_id, payload_kind))
        return FrameData(
            sourcePath="/tmp",
            filename="frame.png",
            frameNumber=2,
            data=np.arange(10 * 20, dtype=np.uint8).reshape((10, 20)),
            metadata={"frame_id": frame_id, "run_id": "run-1", "asset_id": "asset-1"},
        )

    monkeypatch.setattr(frame, "retrieve_frame", fake_retrieve_frame)
    client, _, _ = make_client()

    original = client.get("/frames/original?frame_id=frame-1&format=matrix&width=5")
    preprocessed = client.get("/frames/preprocess?frame_id=frame-1&format=png&height=4")

    assert original.status_code == 200
    assert original.json()["shape"] == [2, 5]
    assert original.json()["requested_width"] == 5
    assert preprocessed.status_code == 200
    decoded = cv2.imdecode(np.frombuffer(preprocessed.content, dtype=np.uint8), cv2.IMREAD_UNCHANGED)
    assert decoded.shape == (4, 8)
    assert preprocessed.headers["x-pelagia-height"] == "4"
    assert preprocessed.headers["x-pelagia-source-width"] == "20"
    assert preprocessed.headers["x-pelagia-source-height"] == "10"
    assert preprocessed.headers["x-pelagia-image-width"] == "8"
    assert preprocessed.headers["x-pelagia-image-height"] == "4"
    assert preprocessed.headers["x-pelagia-scale-x"] == "0.4"
    assert preprocessed.headers["x-pelagia-scale-y"] == "0.4"
    assert calls == [("frame-1", "original"), ("frame-1", "preprocessed")]


def test_api_frame_original_uuid_asset_query_requires_auth_with_cors(monkeypatch):
    import uuid

    asset_id = str(uuid.uuid4())
    client, _, _ = make_client(auth_enabled=True)

    response = client.get(
        f"/frame/original?format=matrix&asset_id={asset_id}&frame_num=1&width=1100"
        f"&token_id={asset_id}&session_id={asset_id}",
        headers={"Origin": "http://127.0.0.1:5173"},
    )

    assert response.status_code == 401
    assert response.headers["access-control-allow-origin"] == "http://127.0.0.1:5173"


def test_api_frame_image_endpoints_accept_head_for_scale_headers(monkeypatch):
    from Pelagia.api.routes import frame

    def fake_retrieve_frame(frame_id, context=None, payload_kind="original"):
        return FrameData(
            sourcePath="/tmp",
            filename="frame.png",
            frameNumber=2,
            data=np.arange(10 * 20, dtype=np.uint8).reshape((10, 20)),
            metadata={"frame_id": frame_id, "run_id": "run-1", "asset_id": "asset-1"},
        )

    monkeypatch.setattr(frame, "retrieve_frame", fake_retrieve_frame)
    client, _, _ = make_client()

    original = client.head("/frame/original?frame_id=frame-1&format=jpg&width=5")
    preprocessed = client.head("/frames/preprocess?frame_id=frame-1&format=jpg&height=4")

    assert original.status_code == 200
    assert original.headers["x-pelagia-source-width"] == "20"
    assert original.headers["x-pelagia-source-height"] == "10"
    assert original.headers["x-pelagia-image-width"] == "5"
    assert original.headers["x-pelagia-image-height"] == "2"
    assert original.headers["x-pelagia-scale-x"] == "0.25"
    assert original.headers["x-pelagia-scale-y"] == "0.2"
    assert original.content == b""
    assert preprocessed.status_code == 200
    assert preprocessed.headers["x-pelagia-source-width"] == "20"
    assert preprocessed.headers["x-pelagia-source-height"] == "10"
    assert preprocessed.headers["x-pelagia-image-width"] == "8"
    assert preprocessed.headers["x-pelagia-image-height"] == "4"
    assert preprocessed.headers["x-pelagia-scale-x"] == "0.4"
    assert preprocessed.headers["x-pelagia-scale-y"] == "0.4"
    assert preprocessed.content == b""


def test_api_frame_image_endpoints_encode_float_preprocessed_frames(monkeypatch):
    from Pelagia.api.routes import frame

    def fake_retrieve_frame(frame_id, context=None, payload_kind="original"):
        if payload_kind == "preprocessed":
            data = np.linspace(-2.0, 7.0, 10 * 20, dtype=np.float32).reshape((10, 20))
        else:
            data = np.arange(10 * 20, dtype=np.uint8).reshape((10, 20))
        return FrameData(
            sourcePath="/tmp",
            filename="frame.png",
            frameNumber=2,
            data=data,
            metadata={"frame_id": frame_id, "run_id": "run-1", "asset_id": "asset-1"},
        )

    monkeypatch.setattr(frame, "retrieve_frame", fake_retrieve_frame)
    client, _, _ = make_client()

    response = client.get("/frame/preprocessed?frame_id=frame-1&format=jpg&width=5")

    assert response.status_code == 200
    assert response.headers["content-type"] == "image/jpeg"
    decoded = cv2.imdecode(np.frombuffer(response.content, dtype=np.uint8), cv2.IMREAD_UNCHANGED)
    assert decoded.shape == (2, 5)
    assert decoded.dtype == np.uint8


def test_api_frame_context_returns_ui_ready_contract():
    client, repository, _ = make_client()
    repository.preprocessed_payload_ref = "preprocessed-key"

    response = client.get(
        "/frames/frame-1/context?width=320&detection_limit=1&detection_offset=4"
    )

    assert response.status_code == 200
    body = response.json()
    assert body["frame"]["id"] == "frame-1"
    assert body["frame"]["has_preprocessed_payload"] is True
    assert body["asset"]["id"] == "asset-1"
    assert body["image_urls"]["original"] == "/frame/original?frame_id=frame-1&format=jpg&width=320"
    assert body["image_urls"]["preprocessed"] == "/frame/preprocessed?frame_id=frame-1&format=jpg&width=320"
    assert body["detection_count"] == 1
    assert body["detections"][0]["bbox"] == {"x": 3, "y": 4, "w": 5, "h": 6}
    assert body["detections"][0]["crop_bbox"] == {"x": 1, "y": 2, "w": 9, "h": 10}
    assert body["page"] == {"limit": 1, "offset": 4, "count": 1, "next_offset": 5}


def test_api_frame_context_handles_missing_frame_and_missing_preprocessed_image():
    client, repository, _ = make_client()

    missing = client.get("/frames/missing/context")
    no_preprocessed = client.get("/frames/frame-1/context?include_detections=false")

    assert missing.status_code == 404
    assert no_preprocessed.status_code == 200
    body = no_preprocessed.json()
    assert body["image_urls"]["original"].startswith("/frame/original?")
    assert body["image_urls"]["preprocessed"] is None
    assert body["detections"] == []
    assert body["detection_count"] == 0
    assert body["page"] == {"limit": 500, "offset": 0, "count": 0, "next_offset": None}


def test_api_frame_context_reports_missing_timestamp_for_requested_telemetry():
    client, _, _ = make_client()

    response = client.get(
        "/frames/frame-1/context?include_detections=false&include_telemetry=true&telemetry_parameters=temperature"
    )

    assert response.status_code == 200
    assert response.json()["telemetry"]["temperature"]["missing_reason"] == "frame_timestamp_missing"


def test_api_telemetry_catalog_and_import(tmp_path):
    source = tmp_path / "telemetry.csv"
    source.write_text(
        "time,temp\n2026-08-21T00:00:00Z,1.25\n",
        encoding="utf-8",
    )
    client, repository, _ = make_client()
    client.app.state.config.file_browser.allowed_root_paths = [tmp_path]

    parameters = client.get("/telemetry/parameters")
    imported = client.post(
        "/runs/run-1/telemetry/import",
        json={
            "path": str(source),
            "timestamp_column": "time",
            "parser_name": "shipboard.logger",
            "parser_version": "2.4",
            "streams": [
                {
                    "column": "temp",
                    "stream_key": "sbe45.temperature",
                    "sensor_key": "sbe45",
                    "parameter_key": "temperature",
                    "native_unit": "degC",
                    "canonical_unit": "degC",
                    "interpolation": "linear",
                    "max_gap_seconds": 5,
                }
            ],
        },
    )

    assert parameters.status_code == 200
    assert parameters.json()["parameters"][0]["parameter_key"] == "temperature"
    assert imported.status_code == 202
    assert imported.json()["job"]["stage"] == PipelineStage.TELEMETRY_IMPORT.value
    queued = repository.created_jobs[-1]
    assert queued["project_id"] == "project-1"
    assert queued["payload"]["parser_name"] == "shipboard.logger"
    assert queued["payload"]["parser_version"] == "2.4"


def test_api_can_create_project_scoped_telemetry_run():
    client, repository, _ = make_client()

    response = client.post(
        "/runs",
        json={"run_key": "telemetry-only-2026", "instrument": "SBE45"},
    )

    assert response.status_code == 201
    assert response.json()["run"]["id"]
    assert repository.registered_runs[-1].manifest.source_type == "telemetry"


def test_api_telemetry_catalog_and_analyze(tmp_path):
    source = tmp_path / "sensor.csv"
    source.write_text(
        "Time,Temperature,Pressure\n"
        "3741300934.0,12.2,2.8\n"
        "3741300934.5,12.3,2.9\n",
        encoding="utf-8",
    )
    client, _, _ = make_client()
    client.app.state.config.file_browser.allowed_root_paths = [tmp_path]

    catalog = client.get("/telemetry/catalog")
    analyzed = client.post(
        "/telemetry/analyze",
        json={"path": str(source), "timestamp_format": "auto", "sample_limit": 20},
    )

    assert catalog.status_code == 200
    assert catalog.json()["unit_registry"]["version"] == "1"
    assert any(unit["canonical_unit"] == "degC" for unit in catalog.json()["unit_registry"]["units"])
    assert analyzed.status_code == 200
    body = analyzed.json()
    assert body["timestamp_column"] == "Time"
    assert body["timestamp_format"] == "unix_seconds"
    assert body["row_count"] == 2
    assert body["timestamp_diagnostics"]["valid"] is True
    assert body["preview_rows"][0]["timestamp"].endswith("+00:00")


def test_api_telemetry_analyze_counts_all_invalid_timestamps(tmp_path):
    source = tmp_path / "invalid.csv"
    source.write_text(
        "time,temp\n" + "".join(f"not-a-time-{index},1\n" for index in range(25)),
        encoding="utf-8",
    )
    client, _, _ = make_client()
    client.app.state.config.file_browser.allowed_root_paths = [tmp_path]

    response = client.post("/telemetry/analyze", json={"path": str(source), "sample_limit": 20})

    assert response.status_code == 200
    diagnostics = response.json()["timestamp_diagnostics"]
    assert diagnostics["invalid_count"] == 25
    assert len(diagnostics["invalid_examples"]) == 20
    assert diagnostics["valid"] is False


def test_api_telemetry_import_rejects_paths_outside_allowed_roots(tmp_path):
    source = tmp_path / "private.csv"
    source.write_text("time,temp\n2026-08-21T00:00:00Z,1.25\n", encoding="utf-8")
    client, _, _ = make_client()

    response = client.post(
        "/runs/run-1/telemetry/import",
        json={
            "path": str(source),
            "timestamp_column": "time",
            "streams": [
                {
                    "column": "temp", "stream_key": "temperature", "sensor_key": "sensor",
                    "parameter_key": "temperature", "native_unit": "degC", "canonical_unit": "degC",
                }
            ],
        },
    )

    assert response.status_code == 403


def test_api_telemetry_observations_are_paginated_and_timestamp_scoped():
    client, _, _ = make_client()

    response = client.get(
        "/runs/run-1/telemetry/observations?stream_id=1"
        "&start_at=2026-08-21T00%3A00%3A00Z&limit=1"
    )

    assert response.status_code == 200
    body = response.json()
    assert body["stream_id"] == "1"
    assert body["limit"] == 1
    assert body["next_offset"] == 1
    assert body["observations"][0]["value"] == 1.25


def test_api_telemetry_lookup_and_timeline_event_surfaces():
    client, _, _ = make_client()

    lookup = client.get(
        "/runs/run-1/telemetry/lookup?observed_at=2026-08-21T00%3A00%3A00Z&parameters=temperature"
    )
    event_type = client.post(
        "/timeline-event-types", json={"event_type_key": "station"},
    )
    event = client.post(
        "/runs/run-1/events",
        json={
            "event_type_id": "event-type-1",
            "start_at": "2026-08-21T00:00:00Z",
            "end_at": "2026-08-21T00:10:00Z",
            "value": "DBO3.4",
        },
    )

    assert lookup.status_code == 200
    assert lookup.json()["telemetry"]["temperature"]["missing_reason"] == "stream_not_found"
    assert event_type.status_code == 200
    assert event_type.json()["event_type"]["event_type_key"] == "station"
    assert event.status_code == 200
    assert event.json()["event"]["value"] == "DBO3.4"

    naive_event = client.post(
        "/runs/run-1/events",
        json={"event_type_id": "event-type-1", "start_at": "2026-08-21T00:00:00"},
    )
    assert naive_event.status_code == 422


def test_api_timeline_events_preserve_authenticated_provenance_and_support_crud():
    client, repository, _ = make_client(auth_enabled=True)
    headers = auth_headers(client)

    created = client.post(
        "/runs/run-1/events",
        headers=headers,
        json={
            "event_type_id": "event-type-1",
            "source_id": "source-1",
            "start_at": "2026-08-21T00:00:00-08:00",
            "end_at": "2026-08-21T00:10:00-08:00",
            "value": "before",
        },
    )

    assert created.status_code == 200
    event = created.json()["event"]
    assert event["source_id"] == "source-1"
    assert event["created_by"] == "user-1"
    assert event["start_at"] == "2026-08-21T08:00:00+00:00"

    listed = client.get(
        "/runs/run-1/events?start_at=2026-08-21T08%3A05%3A00Z&end_at=2026-08-21T08%3A15%3A00Z",
        headers=headers,
    )
    fetched = client.get("/runs/run-1/events/event-1", headers=headers)
    updated = client.patch(
        "/runs/run-1/events/event-1",
        headers=headers,
        json={"value": "after", "end_at": "2026-08-21T08:20:00Z"},
    )
    deleted = client.delete("/runs/run-1/events/event-1", headers=headers)

    assert listed.status_code == 200
    assert listed.json()["events"][0]["id"] == "event-1"
    assert fetched.status_code == 200
    assert updated.status_code == 200
    assert updated.json()["event"]["value"] == "after"
    assert deleted.status_code == 200
    assert deleted.json()["status"] == "deleted"
    assert repository.timeline_events == {}

    naive_range = client.get("/runs/run-1/events?start_at=2026-08-21T08%3A00%3A00", headers=headers)
    assert naive_range.status_code == 422


def test_api_detection_context_inherits_parent_frame_time_context():
    client, _, _ = make_client()

    response = client.get("/detections/det-1/context?parameters=temperature")

    assert response.status_code == 200
    body = response.json()
    assert body["detection"]["id"] == "det-1"
    assert body["frame"]["id"] == "frame-1"
    assert body["telemetry"]["temperature"]["missing_reason"] == "frame_timestamp_missing"


def test_api_direct_preprocess_accepts_frame_ids(monkeypatch):
    from Pelagia.api.routes import frame

    stored = []

    def fake_retrieve_frame(frame_id, context=None, payload_kind="original"):
        return FrameData(
            sourcePath="/tmp",
            filename=f"{frame_id}.png",
            frameNumber=2,
            data=np.zeros((2, 2), dtype=np.uint8),
            metadata={"frame_id": frame_id, "run_id": "run-1", "asset_id": "asset-1"},
        )

    def fake_preprocess_frame(source_frame, **kwargs):
        array = np.asarray(source_frame.read()) + 1
        return FrameData(
            sourcePath=source_frame.sourcePath,
            filename=source_frame.filename,
            frameNumber=source_frame.frameNumber,
            data=array,
            metadata={"preprocessed": True},
        )

    def fake_store_preprocessed_frame(frame_id, processed, **kwargs):
        stored.append((frame_id, kwargs.get("encoding")))
        return {
            "id": frame_id,
            "asset_id": "asset-1",
            "frame_index": 2,
            "preprocessed_payload_ref": f"{frame_id}-preprocessed",
        }

    monkeypatch.setattr(frame, "retrieve_frame", fake_retrieve_frame)
    monkeypatch.setattr(frame, "preprocess_frame_for_segmentation", fake_preprocess_frame)
    monkeypatch.setattr(frame, "store_preprocessed_frame", fake_store_preprocessed_frame)
    client, repository, _ = make_client()

    response = client.post(
        "/frame/preprocess",
        json={"frame_ids": ["frame-1", "frame-2"], "encoding": "png"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["frame_count"] == 2
    assert body["frame_ids"] == ["frame-1", "frame-2"]
    assert [frame["stored"] for frame in body["frames"]] == [True, True]
    assert stored == [("frame-1", "png"), ("frame-2", "png")]
    assert repository.frame_stage_status_updates == [
        {
            "project_id": "project-1",
            "frame_ids": ["frame-1"],
            "stage": PipelineStage.PREPROCESS_FRAMES.value,
            "status": "succeeded",
            "job_id": None,
        },
        {
            "project_id": "project-1",
            "frame_ids": ["frame-2"],
            "stage": PipelineStage.PREPROCESS_FRAMES.value,
            "status": "succeeded",
            "job_id": None,
        },
    ]
    assert repository.processing_status_snapshot_touches == [
        {"project_id": "project-1"},
        {"project_id": "project-1"},
    ]

    asset_response = client.post(
        "/frame/preprocess",
        json={"asset_id": "asset-1", "start_frame": 2, "limit": 1, "store": False},
    )
    assert asset_response.status_code == 200
    assert asset_response.json()["asset_id"] == "asset-1"
    assert asset_response.json()["frame_count"] == 1
    assert asset_response.json()["frames"][0]["stored"] is False
    assert len(repository.frame_stage_status_updates) == 2


def test_api_direct_segmentation_accepts_frame_ids(monkeypatch):
    from Pelagia.api.routes import segmentation

    segmented = []

    def fake_retrieve_frame(frame_id, context=None, payload_kind="original"):
        return FrameData(
            sourcePath="/tmp",
            filename=f"{frame_id}.png",
            frameNumber=2,
            data=np.zeros((2, 2), dtype=np.uint8),
            metadata={"frame_id": frame_id, "run_id": "run-1", "asset_id": "asset-1"},
        )

    def fake_segment_frame(source_frame, *, frame_record, **kwargs):
        segmented.append((frame_record.id, kwargs.get("padding")))
        return [{"frame_id": frame_record.id, "roi_payload": b"roi", "mask_payload": b"mask"}]

    monkeypatch.setattr(segmentation, "retrieve_frame", fake_retrieve_frame)
    monkeypatch.setattr(segmentation, "segment_frame", fake_segment_frame)
    client, repository, _ = make_client()

    response = client.post(
        "/segmentation/frames",
        json={"frame_ids": ["frame-1", "frame-2"], "padding": 4},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["frame_count"] == 2
    assert body["detection_count"] == 2
    assert body["frame_ids"] == ["frame-1", "frame-2"]
    assert body["frames"][0]["resolved_options"]["roi_recording"]["padding"] == 4
    assert body["frames"][0]["stage_counts"]["recorded_detection_count"] == 1
    assert segmented == [("frame-1", 4), ("frame-2", 4)]
    assert repository.frame_stage_status_updates == [
        {
            "project_id": "project-1",
            "frame_ids": ["frame-1"],
            "stage": PipelineStage.SEGMENT.value,
            "status": "succeeded",
            "job_id": None,
        },
        {
            "project_id": "project-1",
            "frame_ids": ["frame-2"],
            "stage": PipelineStage.SEGMENT.value,
            "status": "succeeded",
            "job_id": None,
        },
    ]
    assert repository.frame_status_count_refreshes == [
        {"project_id": "project-1", "frame_ids": ["frame-1"], "asset_id": "asset-1"},
        {"project_id": "project-1", "frame_ids": ["frame-2"], "asset_id": "asset-1"},
    ]
    assert repository.processing_status_snapshot_touches == [
        {"project_id": "project-1"},
        {"project_id": "project-1"},
    ]


def test_api_can_request_worker_shutdown():
    client, repository, _ = make_client()

    response = client.post("/workers/extract-1/shutdown", json={"reason": "maintenance"})

    assert response.status_code == 200
    assert response.json()["worker"]["shutdown_requested"] is True
    assert repository.shutdown_requests == [("extract-1", "maintenance")]


def test_api_asset_views_summarize_payload_bytes():
    client, _, _ = make_client()

    frame_response = client.get("/assets/asset-1/frames")
    detection_response = client.get("/assets/asset-1/detections")

    assert frame_response.json()["frames"][0]["preview_thumbhash_bytes"] == 3
    assert frame_response.json()["frames"][0]["preview_thumbhash_base64"] == "YWJj"
    assert "preview_thumbhash" not in frame_response.json()["frames"][0]
    assert detection_response.json()["detections"][0]["roi_payload_bytes"] == 4
    assert detection_response.json()["detections"][0]["mask_payload_bytes"] == 4
    assert detection_response.json()["detections"][0]["captured_at"] == "2026-08-21T18:04:05.125000Z"


def test_api_asset_detail_includes_frame_count():
    client, _, _ = make_client()

    response = client.get("/assets/asset-1")

    assert response.status_code == 200
    assert response.json()["asset"]["id"] == "asset-1"
    assert response.json()["asset"]["frame_count"] == 12


def test_api_asset_delete_reports_candidate_and_refined_detection_counts():
    client, repository, kvstore = make_client()

    response = client.delete("/assets/asset-1")

    assert response.status_code == 200
    assert response.json()["candidate_detection_count"] == 7
    assert response.json()["refined_detection_count"] == 3
    assert repository.deleted_assets == ["asset-1"]
    assert kvstore.deleted_keys == ["frame-key"]


def test_api_filters_asset_detections():
    client, _, _ = make_client()

    response = client.get(
        "/assets/asset-1/detections"
        "?frame_id=frame-1&start_frame=2&end_frame=5&roi_index=1"
        "&min_bbox_x=1&max_bbox_x=10&min_bbox_y=2&max_bbox_y=11"
        "&min_bbox_w=3&max_bbox_w=12&min_bbox_h=4&max_bbox_h=13"
        "&min_area=5.5&max_area=100.5&min_perimeter=6.5&max_perimeter=80.5"
        "&roi_encoding=raw&roi_format=raw_ndarray_c_order"
        "&mask_encoding=raw&mask_format=raw_ndarray_c_order&limit=7&offset=3"
    )

    assert response.status_code == 200
    detection = response.json()["detections"][0]
    assert detection["frame_id"] == "frame-1"
    assert detection["start_frame"] == 2
    assert detection["end_frame"] == 5
    assert detection["roi_index"] == 1
    assert detection["min_bbox_x"] == 1
    assert detection["max_bbox_h"] == 13
    assert detection["min_area"] == 5.5
    assert detection["max_perimeter"] == 80.5
    assert detection["roi_encoding"] == "raw"
    assert detection["mask_format"] == "raw_ndarray_c_order"
    assert detection["limit"] == 7
    assert detection["offset"] == 3
    assert detection["bbox"] == {"x": 3, "y": 4, "w": 5, "h": 6}
    assert detection["crop_bbox"] == {"x": 1, "y": 2, "w": 9, "h": 10}
    assert response.json()["page"] == {"limit": 7, "offset": 3, "count": 1, "next_offset": None}


def test_api_lists_global_detections_without_image_payloads():
    client, _, _ = make_client()

    response = client.get(
        "/detections?asset_id=asset-1&collection=test&has_roi_payload=true"
        "&sort_by=random&limit=100&offset=400"
    )

    assert response.status_code == 200
    detection = response.json()["detections"][0]
    assert detection["asset_id"] == "asset-1"
    assert detection["collection"] == "test"
    assert detection["has_roi_payload"] is True
    assert detection["sort_by"] == "random"
    assert detection["limit"] == 100
    assert detection["offset"] == 400
    assert "roi_payload" not in detection
    assert detection["roi_payload_bytes"] == 4
    assert detection["mask_payload_bytes"] == 4
    assert response.json()["page"] == {"limit": 100, "offset": 400, "count": 1, "next_offset": None}


def test_api_rejects_invalid_telemetry_filter_ranges():
    client, _, _ = make_client()

    response = client.get(
        "/detections?telemetry_filter=%7B%22parameter_key%22%3A%22temperature%22%2C%22min_value%22%3A5%2C%22max_value%22%3A2%7D"
    )

    assert response.status_code == 422
    assert "minimum above its maximum" in response.json()["detail"]


def test_api_get_detection_includes_payload_data():
    client, _, _ = make_client()

    response = client.get("/detections/det-1")

    assert response.status_code == 200
    detection = response.json()["detection"]
    assert detection["id"] == "det-1"
    assert detection["captured_at"] == "2026-08-21T18:04:05.125000Z"
    assert detection["roi_payload"] == "0080ff40"
    assert detection["mask_payload"] == "6d61736b"


def test_api_detection_framedata_returns_matrix_and_png():
    client, _, _ = make_client()

    matrix_response = client.get("/detections/det-1/framedata?format=matrix")
    png_response = client.get("/detections/det-1/framedata?format=png")

    assert matrix_response.status_code == 200
    assert matrix_response.json()["shape"] == [2, 2]
    assert matrix_response.json()["data"] == [[0, 128], [255, 64]]
    assert png_response.status_code == 200
    assert png_response.headers["content-type"] == "image/png"
    assert png_response.content.startswith(b"\x89PNG")


def test_api_detection_roi_endpoint_returns_matrix_and_images():
    client, _, _ = make_client()

    matrix_response = client.get("/detections/det-1/roi?format=matrix")
    png_response = client.get("/detections/det-1/roi?format=png")
    jpg_response = client.get("/detections/det-1/roi?format=jpg&width=1")

    assert matrix_response.status_code == 200
    assert matrix_response.json()["payload_kind"] == "roi"
    assert matrix_response.json()["shape"] == [2, 2]
    assert matrix_response.json()["data"] == [[0, 128], [255, 64]]
    assert png_response.status_code == 200
    assert png_response.headers["content-type"] == "image/png"
    assert png_response.headers["x-pelagia-payload-kind"] == "roi"
    assert png_response.headers["x-pelagia-source-width"] == "2"
    assert png_response.headers["x-pelagia-image-width"] == "2"
    assert png_response.content.startswith(b"\x89PNG")
    assert jpg_response.status_code == 200
    assert jpg_response.headers["content-type"] == "image/jpeg"
    assert jpg_response.headers["x-pelagia-image-width"] == "1"


def test_api_detection_refined_roi_endpoint_returns_matrix_and_png():
    client, _, _ = make_client()

    matrix_response = client.get("/detections/det-1/refined-roi?format=matrix")
    png_response = client.get("/detections/det-1/refined-roi?format=png")

    assert matrix_response.status_code == 200
    assert matrix_response.json()["payload_kind"] == "roi"
    assert matrix_response.json()["shape"] == [2, 2]
    assert matrix_response.json()["data"] == [[5, 6], [7, 8]]
    assert png_response.status_code == 200
    assert png_response.headers["content-type"] == "image/png"
    assert png_response.headers["x-pelagia-payload-kind"] == "roi"
    assert png_response.headers["x-pelagia-source-width"] == "2"
    assert png_response.content.startswith(b"\x89PNG")


def test_api_refined_detection_id_endpoints_return_contract_and_payloads():
    client, _, _ = make_client()

    detail_response = client.get("/refined-detections/refined-det-1")
    matrix_response = client.get("/refined-detections/refined-det-1/roi?format=matrix")
    mask_response = client.get("/refined-detections/refined-det-1/mask?format=matrix")

    assert detail_response.status_code == 200
    refined = detail_response.json()["detection"]
    assert refined["id"] == "refined-det-1"
    assert refined["captured_at"] == "2026-08-21T18:04:05.125000Z"
    assert refined["candidate_detection_id"] == "det-1"
    assert refined["primary_candidate_detection_id"] == "det-1"
    assert refined["candidate_detection_ids"] == ["det-1"]
    assert refined["refinement_relationship"] == "one_to_one"
    assert refined["refined_roi_url"] == "/refined-detections/refined-det-1/roi"
    assert refined["refined_mask_url"] == "/refined-detections/refined-det-1/mask"
    assert refined["roi_payload_bytes"] == 4
    assert refined["mask_payload_bytes"] == 4
    assert matrix_response.status_code == 200
    assert matrix_response.json()["detection_id"] == "refined-det-1"
    assert matrix_response.json()["payload_kind"] == "roi"
    assert matrix_response.json()["data"] == [[5, 6], [7, 8]]
    assert mask_response.status_code == 200
    assert mask_response.json()["payload_kind"] == "mask"
    assert mask_response.json()["data"] == [[0, 255], [255, 0]]


def test_api_detection_roi_can_apply_mask():
    client, _, _ = make_client()

    response = client.get("/detections/det-wide/framedata?format=matrix&apply_mask=true")

    assert response.status_code == 200
    body = response.json()
    assert body["payload_kind"] == "roi"
    assert body["mask_applied"] is True
    assert body["data"] == [[0, 10, 0], [30, 0, 50]]


def test_api_detection_refined_roi_can_apply_mask():
    client, _, _ = make_client()

    response = client.get("/detections/det-1/refined-roi?format=matrix&apply_mask=true")

    assert response.status_code == 200
    body = response.json()
    assert body["payload_kind"] == "roi"
    assert body["mask_applied"] is True
    assert body["data"] == [[0, 6], [7, 0]]


def test_api_detection_roi_mask_and_framedata_support_head():
    client, _, _ = make_client()

    for path, payload_kind in [
        ("/detections/det-1/framedata", "roi"),
        ("/detections/det-1/roi", "roi"),
        ("/detections/det-1/mask", "mask"),
        ("/detections/det-1/refined-roi", "roi"),
        ("/detections/det-1/refined-mask", "mask"),
        ("/refined-detections/refined-det-1/roi", "roi"),
        ("/refined-detections/refined-det-1/mask", "mask"),
    ]:
        response = client.head(f"{path}?format=png")

        assert response.status_code == 200
        assert response.content == b""
        assert response.headers["content-type"] == "image/png"
        assert response.headers["x-pelagia-payload-kind"] == payload_kind
        assert response.headers["x-pelagia-source-width"] == "2"
        assert response.headers["x-pelagia-image-width"] == "2"


def test_api_detection_mask_endpoint_returns_matrix_and_png():
    client, _, _ = make_client()

    matrix_response = client.get("/detections/det-1/mask?format=matrix")
    png_response = client.get("/detections/det-1/mask?format=png&height=1")

    assert matrix_response.status_code == 200
    assert matrix_response.json()["payload_kind"] == "mask"
    assert matrix_response.json()["shape"] == [2, 2]
    assert matrix_response.json()["data"] == [[109, 97], [115, 107]]
    assert png_response.status_code == 200
    assert png_response.headers["content-type"] == "image/png"
    assert png_response.headers["x-pelagia-payload-kind"] == "mask"
    assert png_response.headers["x-pelagia-image-height"] == "1"
    assert png_response.content.startswith(b"\x89PNG")


def test_api_detection_roi_can_pad_square_then_invert():
    client, _, _ = make_client()

    response = client.get(
        "/detections/det-wide/roi?format=matrix&pad_square=true&invert=true"
    )

    assert response.status_code == 200
    body = response.json()
    assert body["payload_kind"] == "roi"
    assert body["shape"] == [3, 3]
    assert body["pad_square"] is True
    assert body["inverted"] is True
    assert body["data"] == [
        [255, 245, 235],
        [225, 215, 205],
        [255, 255, 255],
    ]


def test_api_detection_roi_can_add_scale_bar_after_padding_and_inversion():
    client, _, _ = make_client()

    matrix_response = client.get(
        "/detections/det-wide/roi"
        "?format=matrix&square=true&invert=true"
        "&scale_bar=true&scale_bar_length_px=2&scale_bar_height_px=1"
        "&scale_bar_margin_px=0&scale_bar_color=black"
    )
    png_response = client.get(
        "/detections/det-wide/roi"
        "?format=png&square=true&invert=true&scale_bar=true"
        "&scale_bar_length_px=2&scale_bar_height_px=1"
        "&scale_bar_margin_px=0&scale_bar_color=black"
    )

    assert matrix_response.status_code == 200
    body = matrix_response.json()
    assert body["shape"] == [3, 3]
    assert body["scale_bar"] is True
    assert body["data"] == [
        [255, 245, 235],
        [225, 215, 205],
        [0, 0, 255],
    ]
    assert png_response.status_code == 200
    assert png_response.headers["x-pelagia-pad-square"] == "true"
    assert png_response.headers["x-pelagia-inverted"] == "true"
    assert png_response.headers["x-pelagia-scale-bar"] == "true"
    assert png_response.headers["x-pelagia-image-width"] == "3"
    assert png_response.headers["x-pelagia-image-height"] == "3"


def test_api_detection_framedata_accepts_scale():
    client, _, _ = make_client()

    matrix_response = client.get("/detections/det-1/framedata?format=matrix&scale=0.5")
    png_response = client.get("/detections/det-1/framedata?format=png&scale=0.5")

    assert matrix_response.status_code == 200
    assert matrix_response.json()["shape"] == [1, 1]
    assert matrix_response.json()["scale"] == 0.5
    assert png_response.status_code == 200
    assert png_response.headers["x-pelagia-scale"] == "0.5"
    decoded = cv2.imdecode(np.frombuffer(png_response.content, dtype=np.uint8), cv2.IMREAD_UNCHANGED)
    assert decoded.shape == (1, 1)


def test_openapi_documents_core_response_schemas_and_head_routes():
    client, _, _ = make_client()

    response = client.get("/openapi.json")

    assert response.status_code == 200
    spec = response.json()
    assert "DetectionsListResponse" in spec["components"]["schemas"]
    assert "DetectionSummary" in spec["components"]["schemas"]
    assert "FrameContextResponse" in spec["components"]["schemas"]
    frame_context_schema = spec["components"]["schemas"]["FrameContextResponse"]
    telemetry_schema = frame_context_schema["properties"]["telemetry"]
    assert telemetry_schema["type"] == "object"
    assert telemetry_schema["additionalProperties"] is True
    events_schema = frame_context_schema["properties"]["events"]
    assert events_schema["type"] == "array"
    assert events_schema["items"] == {"additionalProperties": True, "type": "object"}
    assert "SystemCapabilitiesResponse" in spec["components"]["schemas"]
    assert "head" in spec["paths"]["/detections/{detection_id}/roi"]
    assert "head" in spec["paths"]["/detections/{detection_id}/mask"]
    assert "head" in spec["paths"]["/detections/{detection_id}/framedata"]
    assert "head" in spec["paths"]["/assets/{asset_id}/framedata/{frame_num}"]


def test_api_reports_asset_detection_stats():
    client, _, _ = make_client()

    response = client.get(
        "/assets/detections?collection=test&kind=video&filename=sample&min_detection_count=1&limit=5"
    )

    assert response.status_code == 200
    body = response.json()
    assert body["summary"]["total_asset_count"] == 2
    assert body["summary"]["identified_asset_count"] == 1
    assert body["summary"]["total_detection_count"] == 7
    assert body["assets"][0]["asset_id"] == "asset-1"
    assert body["assets"][0]["detection_count"] == 7
    assert body["assets"][0]["collection"] == "test"
    assert body["assets"][0]["kind"] == "video"
    assert body["assets"][0]["filename"] == "sample"
    assert body["assets"][0]["min_detection_count"] == 1
    assert body["assets"][0]["limit"] == 5


def test_api_reports_asset_processing_state():
    client, _, _ = make_client()

    response = client.get(
        "/assets/processing-state?collection=test&kind=video&filename=sample&preprocessing_state=has-preprocessed&detection_state=has-detections&limit=5"
    )

    assert response.status_code == 200
    body = response.json()
    assert body["summary"]["total_asset_count"] == 2
    assert body["summary"]["total_frame_count"] == 12
    assert body["summary"]["total_preprocessed_frame_count"] == 7
    assert body["summary"]["total_detected_frame_count"] == 3
    assert body["summary"]["total_detection_count"] == 9
    assert body["assets"][0]["asset_id"] == "asset-1"
    assert body["assets"][0]["filename"] == "sample"
    assert body["assets"][0]["kind"] == "video"
    assert body["assets"][0]["collection"] == "test"
    assert body["assets"][0]["preprocessing_state"] == "partially-preprocessed"
    assert body["assets"][0]["detection_state"] == "partially-detected"
    assert body["assets"][0]["frame_count"] == 12
    assert body["assets"][0]["preprocessed_frame_count"] == 7
    assert body["assets"][0]["detected_frame_count"] == 3
    assert body["assets"][0]["detection_count"] == 9
    assert body["page"] == {"limit": 5, "offset": 0, "count": 1, "next_offset": None}


def test_api_reports_frame_processing_state():
    client, _, _ = make_client()

    response = client.get(
        "/frames/processing-state?collection=test&kind=video&preprocessing_state=fully-preprocessed&detection_state=fully-detected&start_frame=2&end_frame=5&limit=5"
    )

    assert response.status_code == 200
    body = response.json()
    assert body["summary"]["total_frame_count"] == 2
    assert body["summary"]["total_preprocessed_frame_count"] == 1
    assert body["summary"]["total_detected_frame_count"] == 1
    assert body["summary"]["total_detection_count"] == 7
    assert body["summary"]["total_refined_detection_count"] == 3
    assert body["summary"]["total_unrefined_detection_count"] == 4
    assert body["frames"][0]["frame_id"] == "frame-1"
    assert body["frames"][0]["asset_id"] == "asset-1"
    assert body["frames"][0]["asset_filename"] == "sample.mkv"
    assert body["frames"][0]["frame_index"] == 2
    assert body["frames"][0]["preprocessing_state"] == "fully-preprocessed"
    assert body["frames"][0]["detection_state"] == "fully-detected"
    assert body["frames"][0]["refinement_state"] == "partially-refined"
    assert body["frames"][0]["refined_candidate_detection_count"] == 3
    assert body["frames"][0]["start_frame"] == 2
    assert body["frames"][0]["end_frame"] == 5
    assert body["page"] == {"limit": 5, "offset": 0, "count": 2, "next_offset": None}


def test_api_filtered_processing_status_summary_does_not_rebuild_snapshot():
    client, repo, _ = make_client()

    response = client.get(
        "/processing/status/summary"
        "?collection=test&preprocessing_status=succeeded"
        "&candidate_detection_status=succeeded&roi_refinement_status=succeeded"
        "&has_candidates=true&has_refined_rois=true"
    )

    assert response.status_code == 200
    body = response.json()
    assert body["summary"]["total_frame_count"] == 2
    assert body["summary"]["candidate_detection_count"] == 7
    assert body["snapshot"]["project_id"] == "project-1"
    assert body["snapshot"]["status_version"] == 0
    assert body["snapshot"]["summary"] == {}
    assert len(repo.frame_status_filter_calls) == 1
    assert repo.processing_status_snapshots == []
    call = repo.frame_status_filter_calls[0]
    assert call["project_id"] == "project-1"
    assert call["collection"] == "test"
    assert call["preprocessing_status"] == ["succeeded"]
    assert call["candidate_detection_status"] == ["succeeded"]
    assert call["roi_refinement_status"] == ["succeeded"]
    assert call["has_candidates"] is True
    assert call["has_refined_rois"] is True


def test_api_processing_status_snapshot_is_project_scoped():
    client, repo, _ = make_client(auth_enabled=True)
    headers = auth_headers(client)

    response = client.get("/processing/status/summary", headers=headers)
    cached_response = client.get("/processing/status/summary", headers=headers)

    assert response.status_code == 200
    assert cached_response.status_code == 200
    body = response.json()
    assert body["snapshot"]["project_id"] == "project-1"
    assert body["snapshot"]["session_id"] is None
    assert len(repo.frame_status_filter_calls) == 1


def test_api_refinement_queue_counts_are_project_scoped():
    client, repo, _ = make_client()
    response = client.get("/processing/status/refinement-counts?asset_id=asset-1&collection=test")
    assert response.status_code == 200
    assert response.json() == {"candidates": 5, "refined": 2, "unrefined": 3}
    assert repo.frame_status_filter_calls[-1]["project_id"]
    assert repo.frame_status_filter_calls[-1]["asset_ids"] == ["asset-1"]
    assert repo.frame_status_filter_calls[-1]["collections"] == ["test"]
    assert repo.frame_status_filter_calls[-1]["min_area"] is None
    assert repo.frame_status_filter_calls[-1]["max_area"] is None


def test_api_refinement_queue_counts_accepts_bbox_area_range():
    client, repo, _ = make_client()

    response = client.get("/processing/status/refinement-counts?min_area=4&max_area=25")

    assert response.status_code == 200
    assert repo.frame_status_filter_calls[-1]["min_area"] == 4
    assert repo.frame_status_filter_calls[-1]["max_area"] == 25


def test_api_refinement_queue_counts_rejects_invalid_bbox_area_range():
    client, _, _ = make_client()

    response = client.get("/processing/status/refinement-counts?min_area=25&max_area=4")

    assert response.status_code == 422
    assert "min_area" in response.text


def test_api_processing_status_facets_group_counts_in_one_request():
    client, repo, _ = make_client()

    response = client.get(
        "/processing/status/facets?asset_id=asset-1&collection=test"
        "&preprocessing_status=succeeded"
    )

    assert response.status_code == 200
    body = response.json()
    assert body["summary"]["total_frame_count"] == 2
    assert body["facets"]["assets"] == {"asset-1": 2}
    assert body["facets"]["collections"] == {"test": 2}
    assert body["facets"]["refinement_state"] == {"refined": 3, "unrefined": 4}
    assert len(repo.frame_status_filter_calls) == 1
    assert repo.frame_status_filter_calls[0]["asset_ids"] == ["asset-1"]
    assert repo.frame_status_filter_calls[0]["collections"] == ["test"]


def test_api_auto_counts_forward_mode_and_do_not_cache_estimates_in_snapshot():
    client, repo, _ = make_client()
    calls = []
    original = repo.get_frame_status_facets

    def sampled_facets(**kwargs):
        calls.append(kwargs)
        return {**original(**kwargs), "counts": {
            "exact": False, "method": "block_sample", "sample_fraction": 0.1,
            "matching_sample_rows": 2,
        }}

    repo.get_frame_status_facets = sampled_facets
    response = client.get("/processing/status/facets?count_mode=auto")
    assert response.status_code == 200
    assert response.json()["counts"]["exact"] is False
    assert calls[0]["count_mode"] == "auto"
    assert repo.processing_status_snapshots == []

    repo.get_refinement_queue_counts = lambda **kwargs: calls.append(kwargs) or {
        "candidates": 10, "refined": 3, "unrefined": 7,
        "counts": {"exact": False, "method": "block_sample", "sample_fraction": 0.1,
                   "matching_sample_rows": 1},
    }
    response = client.get("/processing/status/refinement-counts?min_area=10&count_mode=auto")
    assert response.status_code == 200
    assert response.json()["counts"]["exact"] is False
    assert calls[-1]["min_area"] == 10
    assert calls[-1]["count_mode"] == "auto"
    assert client.get("/processing/status/facets?count_mode=invalid").status_code == 422
    assert client.get("/processing/status/refinement-counts?count_mode=invalid").status_code == 422


def test_api_processing_status_frames_and_ids_are_filterable():
    client, repo, _ = make_client()

    frames_response = client.get(
        "/processing/status/frames"
        "?asset_id=asset-1&collection=test&candidate_detection_status=succeeded"
        "&start_frame=2&end_frame=5&limit=1"
    )
    ids_response = client.get(
        "/processing/status/frames/ids"
        "?asset_id=asset-1&collection=test&candidate_detection_status=succeeded"
        "&start_frame=2&end_frame=5&limit=2"
    )

    assert frames_response.status_code == 200
    frames_body = frames_response.json()
    assert frames_body["frames"][0]["frame_id"] == "frame-1"
    assert frames_body["frames"][0]["candidate_detection_status"] == "succeeded"
    assert frames_body["page"] == {"limit": 1, "offset": 0, "count": 1, "next_offset": 1}
    assert ids_response.status_code == 200
    ids_body = ids_response.json()
    assert ids_body["frame_ids"] == ["frame-1", "frame-2"]
    call = repo.frame_status_filter_calls[-1]
    assert call["asset_id"] == "asset-1"
    assert call["collection"] == "test"
    assert call["candidate_detection_status"] == ["succeeded"]
    assert call["start_frame"] == 2
    assert call["end_frame"] == 5


def test_api_processing_status_rebuild_is_project_scoped():
    client, repo, _ = make_client()

    response = client.post("/processing/status/rebuild?asset_id=asset-1")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "rebuilt"
    assert body["rebuilt_frame_count"] == 2
    assert body["snapshot"]["project_id"] == "project-1"
    assert repo.rebuild_frame_status_calls == [{"project_id": "project-1", "asset_id": "asset-1"}]


def test_api_asset_frames_accepts_range_filters():
    client, _, _ = make_client()

    response = client.get("/assets/asset-1/frames?start_frame=2&end_frame=5&limit=10")

    assert response.status_code == 200
    frame = response.json()["frames"][0]
    assert frame["start_frame"] == 2
    assert frame["end_frame"] == 5
    assert frame["limit"] == 10


def test_api_framedata_returns_matrix_and_png(monkeypatch):
    from Pelagia.api.routes import assets

    class FakeFrame:
        def read(self):
            return np.array([[0, 128], [255, 64]], dtype=np.uint8)

    monkeypatch.setattr(assets, "retrieve_frame", lambda frame_id, context: FakeFrame())
    client, _, _ = make_client()

    matrix_response = client.get("/assets/asset-1/framedata/2?format=matrix")
    png_response = client.get("/assets/asset-1/framedata/2?format=png")

    assert matrix_response.status_code == 200
    assert matrix_response.json()["shape"] == [2, 2]
    assert matrix_response.json()["data"] == [[0, 128], [255, 64]]
    assert png_response.status_code == 200
    assert png_response.headers["content-type"] == "image/png"
    assert png_response.content.startswith(b"\x89PNG")


def test_api_framedata_returns_jpeg_xs(monkeypatch):
    from Pelagia.api.routes import assets

    class FakeFrame:
        def read(self):
            return np.array([[0, 128], [255, 64]], dtype=np.uint8)

    monkeypatch.setattr(assets, "retrieve_frame", lambda frame_id, context: FakeFrame())
    monkeypatch.setattr(assets, "encode_image", lambda array, fmt: (b"jxs", "image/jxs"))
    client, _, _ = make_client()

    response = client.get("/assets/asset-1/framedata/2?format=jpeg-xs")

    assert response.status_code == 200
    assert response.content == b"jxs"
    assert response.headers["content-type"] == "image/jxs"
    assert response.headers["content-disposition"].endswith(".jxs\"")


def test_api_asset_framedata_supports_head(monkeypatch):
    from Pelagia.api.routes import assets

    class FakeFrame:
        def read(self):
            return np.array([[0, 255], [128, 64]], dtype=np.uint8)

    monkeypatch.setattr(assets, "retrieve_frame", lambda frame_id, context: FakeFrame())
    client, _, _ = make_client()

    response = client.head("/assets/asset-1/framedata/2?format=png")

    assert response.status_code == 200
    assert response.content == b""
    assert response.headers["content-type"] == "image/png"
    assert response.headers["x-pelagia-scale"] == "1.0"


def test_api_framedata_accepts_scale(monkeypatch):
    from Pelagia.api.routes import assets

    class FakeFrame:
        def read(self):
            return np.arange(40 * 80, dtype=np.uint8).reshape((40, 80))

    monkeypatch.setattr(assets, "retrieve_frame", lambda frame_id, context: FakeFrame())
    client, _, _ = make_client()

    matrix_response = client.get("/assets/asset-1/framedata/2?format=matrix&scale=0.25")
    png_response = client.get("/assets/asset-1/framedata/2?format=png&scale=0.25")

    assert matrix_response.status_code == 200
    assert matrix_response.json()["shape"] == [10, 20]
    assert matrix_response.json()["scale"] == 0.25
    assert png_response.status_code == 200
    assert png_response.headers["x-pelagia-scale"] == "0.25"
    decoded = cv2.imdecode(np.frombuffer(png_response.content, dtype=np.uint8), cv2.IMREAD_UNCHANGED)
    assert decoded.shape == (10, 20)


def test_api_framedata_accepts_flatfield_options(monkeypatch):
    from Pelagia.api.routes import assets
    from Pelagia.processing.frame_correction import flatfield_correction

    data = np.array([[10, 20], [30, 40]], dtype=np.uint8)

    class FakeFrame:
        bkg = None

        def read(self):
            return data

    monkeypatch.setattr(assets, "retrieve_frame", lambda frame_id, context: FakeFrame())
    client, _, _ = make_client()

    matrix_response = client.get(
        "/assets/asset-1/framedata/2"
        "?format=matrix&flatfield_correction=true&flatfield_q=0.5&flatfield_axis=0"
        "&flatfield_min_field_value=2&flatfield_max_field_value=100"
    )
    png_response = client.get(
        "/assets/asset-1/framedata/2"
        "?format=png&flatfield_correction=true&flatfield_q=0.5&flatfield_axis=0"
        "&flatfield_min_field_value=2&flatfield_max_field_value=100"
    )

    expected = flatfield_correction(
        data,
        q=0.5,
        axis=0,
        min_field_value=2,
        max_field_value=100,
    )
    assert matrix_response.status_code == 200
    assert matrix_response.json()["flatfield_correction"] is True
    assert matrix_response.json()["flatfield_q"] == 0.5
    assert matrix_response.json()["flatfield_axis"] == 0
    assert matrix_response.json()["flatfield_min_field_value"] == 2.0
    assert matrix_response.json()["flatfield_max_field_value"] == 100.0
    assert matrix_response.json()["background_correction"] is False
    assert matrix_response.json()["data"] == expected.tolist()
    assert png_response.status_code == 200
    assert png_response.headers["x-pelagia-flatfield-correction"] == "true"
    assert png_response.headers["x-pelagia-flatfield-q"] == "0.5"
    assert png_response.headers["x-pelagia-flatfield-axis"] == "0"
    assert png_response.headers["x-pelagia-flatfield-min-field-value"] == "2.0"
    assert png_response.headers["x-pelagia-flatfield-max-field-value"] == "100.0"
    assert png_response.headers["x-pelagia-background-correction"] == "false"


def test_api_framedata_accepts_background_correction_options(monkeypatch):
    from Pelagia.api.routes import assets
    from Pelagia.processing.frame_correction import divide_background

    class FakeFrame:
        bkg = np.array([[10, 20], [10, 20]], dtype=np.uint8)

        def read(self):
            return np.array([[10, 40], [30, 80]], dtype=np.uint8)

    monkeypatch.setattr(assets, "retrieve_frame", lambda frame_id, context: FakeFrame())
    client, _, _ = make_client()

    response = client.get(
        "/assets/asset-1/framedata/2"
        "?format=matrix&background_correction=true"
        "&background_min_field_value=2&background_max_field_value=100"
    )

    expected = divide_background(
        FakeFrame().read(),
        background=FakeFrame.bkg,
        min_field_value=2,
        max_field_value=100,
    )
    assert response.status_code == 200
    assert response.json()["background_correction"] is True
    assert response.json()["background_method"] == "divide"
    assert response.json()["background_min_field_value"] == 2.0
    assert response.json()["background_max_field_value"] == 100.0
    assert response.json()["data"] == expected.tolist()


def test_api_framedata_returns_small_preview(monkeypatch):
    from Pelagia.api.routes import assets

    class FakeFrame:
        def read(self):
            return np.arange(50 * 100, dtype=np.uint8).reshape((50, 100))

    monkeypatch.setattr(assets, "retrieve_frame", lambda frame_id, context: FakeFrame())
    client, _, _ = make_client()

    response = client.get("/assets/asset-1/framedata/2?format=preview&preview_max_dim=16")

    assert response.status_code == 200
    assert response.headers["content-type"] == "image/png"
    assert response.headers["x-pelagia-preview"] == "true"
    decoded = cv2.imdecode(np.frombuffer(response.content, dtype=np.uint8), cv2.IMREAD_UNCHANGED)
    assert decoded.shape == (8, 16)


def test_api_queues_video_ingestion(tmp_path, monkeypatch):
    from Pelagia.api.routes import ingestion as ingestion_route

    def fail_if_called(path):
        raise AssertionError("queueing should not compute a full-file checksum by default")

    monkeypatch.setattr(ingestion_route, "_sha256_file", fail_if_called)
    client, repository, _ = make_client()
    headers = auth_headers(client)
    video_path = tmp_path / "sample.avi"
    video_path.write_bytes(b"not-a-real-video")

    response = client.post(
        "/ingestion/videos",
        headers=headers,
        json={
            "source_path": str(video_path),
            "n_tile": 1,
            "source_foreground_polarity": "dark",
            "enqueue_segment": True,
            "roi_padding": 4,
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert body["asset_id"]
    assert body["run_id"]
    assert body["checksum_status"] == "deferred"
    assert body["job"]["stage"] == "extract_frames"
    assert repository.registered_runs[0].manifest.assets[0].path == str(video_path.resolve())
    assert repository.registered_runs[0].manifest.assets[0].collections == ["none"]
    assert repository.registered_runs[0].manifest.assets[0].metadata["source_foreground_polarity"] == "dark"
    assert repository.registered_runs[0].manifest.assets[0].metadata["checksum_status"] == "deferred"
    assert repository.created_jobs[0]["payload"]["checksum_status"] == "deferred"
    assert repository.created_jobs[0]["payload"]["enqueue_segment"] is True
    assert "flatfield_correction" not in repository.created_jobs[0]["payload"]
    assert "flatfield_q" not in repository.created_jobs[0]["payload"]
    assert repository.created_jobs[0]["payload"]["flatfield_axis"] == 0
    assert repository.created_jobs[0]["payload"]["background_window_stride"] == 25
    assert repository.created_jobs[0]["payload"]["background_window_width"] == 25
    assert repository.created_jobs[0]["payload"]["flatfield_window_stride"] == 1
    assert repository.created_jobs[0]["payload"]["flatfield_window_width"] == 1
    assert "flatfield_maximum_value" not in repository.created_jobs[0]["payload"]
    assert repository.created_jobs[0]["payload"]["adaptive_background_subtraction"] is False
    assert repository.created_jobs[0]["payload"]["adaptive_background_period"] == 50
    assert repository.created_jobs[0]["payload"]["apply_mask"] is False
    assert repository.created_jobs[0]["payload"].get("mask_path") is None
    assert repository.created_jobs[0]["payload"]["metadata"]["kvstore_encoding"] == "jpg"
    assert repository.created_jobs[0]["payload"]["metadata"]["kvstore_quality"] == 75
    assert repository.created_jobs[0]["project_id"] == "project-1"


def test_api_queues_video_ingestion_can_compute_checksum(tmp_path, monkeypatch):
    from Pelagia.api.routes import ingestion as ingestion_route

    calls = []

    def fake_sha256(path):
        calls.append(path)
        return "digest"

    monkeypatch.setattr(ingestion_route, "_sha256_file", fake_sha256)
    client, repository, _ = make_client()
    headers = auth_headers(client)
    video_path = tmp_path / "sample.avi"
    video_path.write_bytes(b"not-a-real-video")

    response = client.post(
        "/ingestion/videos",
        headers=headers,
        json={
            "source_path": str(video_path),
            "compute_checksum": True,
        },
    )

    assert response.status_code == 200
    assert calls == [video_path.resolve()]
    assert response.json()["checksum_status"] == "computed"
    asset = repository.registered_runs[0].manifest.assets[0]
    assert asset.checksum == "sha256:digest"
    assert asset.metadata["checksum_status"] == "computed"
    assert repository.created_jobs[0]["payload"]["checksum_status"] == "computed"


def test_api_queues_video_ingestion_with_collections(tmp_path):
    client, repository, _ = make_client()
    headers = auth_headers(client)
    video_path = tmp_path / "sample.avi"
    video_path.write_bytes(b"not-a-real-video")

    response = client.post(
        "/ingestion/videos",
        headers=headers,
        json={
            "source_path": str(video_path),
            "collections": "skq202510S-T1, test, transect1",
        },
    )

    assert response.status_code == 200
    assert response.json()["collections"] == ["skq202510S-T1", "test", "transect1"]
    assert repository.registered_runs[0].manifest.assets[0].collections == [
        "skq202510S-T1",
        "test",
        "transect1",
    ]
    assert repository.created_jobs[0]["payload"]["collections"] == [
        "skq202510S-T1",
        "test",
        "transect1",
    ]


def test_api_analyzes_image_sequence_before_ingestion(tmp_path):
    client, _, _ = make_client()
    headers = auth_headers(client)
    import_root = tmp_path / "import"
    sequence = import_root / "sequence-a"
    sequence.mkdir(parents=True)
    cv2.imwrite(str(sequence / "frame_001.png"), np.zeros((3, 4), dtype=np.uint8))
    cv2.imwrite(str(sequence / "frame_002.jpg"), np.ones((3, 4), dtype=np.uint8))
    client.app.state.context.config.file_browser.root_path_import_dir = import_root

    response = client.post(
        "/ingestion/analyze",
        headers=headers,
        json={
            "source_path": str(sequence),
            "kind": "image_sequence",
            "collections": ["survey-a"],
            "metadata": {"operator": "ada"},
            "generate_backgrounds": True,
            "flatfield_axis": 1,
            "background_window_stride": 25,
            "background_window_width": 125,
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert body["asset_count"] == 1
    asset = body["assets"][0]
    assert asset["kind"] == "image_sequence"
    assert asset["path"] == str(sequence.resolve())
    assert asset["media_count"] == 2
    assert asset["collections"] == ["survey-a"]
    assert asset["metadata"]["operator"] == "ada"
    assert asset["metadata"]["source_frame_count"] == 2
    assert asset["metadata"]["width"] == 4
    assert asset["metadata"]["height"] == 3
    assert body["suggested_ingestion_request"]["assets"][0]["asset_id"] == asset["asset_id"]
    assert body["suggested_ingestion_request"]["generate_backgrounds"] is True
    assert body["suggested_ingestion_request"]["generate_flatfield_profiles"] is False
    assert body["suggested_ingestion_request"]["flatfield_axis"] == 1
    assert body["suggested_ingestion_request"]["background_window_stride"] == 25
    assert body["suggested_ingestion_request"]["background_window_width"] == 125
    assert body["suggested_ingestion_request"]["flatfield_window_stride"] == 1
    assert body["suggested_ingestion_request"]["flatfield_window_width"] == 1


def test_api_analyzes_and_queues_interchange_as_one_collection(tmp_path, monkeypatch):
    client, repository, _ = make_client()
    headers = auth_headers(client)
    package = tmp_path / "import" / "deployment-42"
    package.parent.mkdir()
    ok, encoded = cv2.imencode(".png", np.zeros((3, 4), dtype=np.uint8))
    assert ok
    with DatasetBuilder(package, title="Deployment 42") as builder:
        source = builder.register_source_file(
            original_filename="camera-2024-05-15 19-27-32.849.avi",
            frame_count=1,
        )
        builder.add_frame(
            stream="camera", source_file=source, frame_id=0,
            source_frame_number=0, encoded_bytes=encoded.tobytes(),
            storage_format=StorageFormat("png"), width=4, height=3,
        )
    client.app.state.context.config.file_browser.root_path_import_dir = package.parent

    with monkeypatch.context() as patch:
        def unexpected_scan(*_args, **_kwargs):
            raise AssertionError("interchange assessment must not scan the package")

        patch.setattr(Dataset, "summary", unexpected_scan)
        patch.setattr(Path, "rglob", unexpected_scan)
        analyzed_response = client.post(
            "/ingestion/analyze",
            headers=headers,
            json={"source_path": str(package), "kind": "auto"},
        )

    assert analyzed_response.status_code == 200
    asset = analyzed_response.json()["assets"][0]
    assert asset["kind"] == "interchange"
    assert asset["collections"] == ["Deployment 42"]
    assert asset["media_count"] == 1
    assert asset["size_bytes"] == sum(path.stat().st_size for path in package.rglob("*") if path.is_file())
    assert asset["metadata"]["pelagia_interchange"]["dataset_uuid"]
    assert asset["metadata"]["pelagia_interchange"]["summary"]["package_size_source"] == "manifest"
    assert analyzed_response.json()["suggested_ingestion_request"]["generate_backgrounds"] is False
    assert analyzed_response.json()["suggested_ingestion_request"]["generate_flatfield_profiles"] is False

    queued_response = client.post(
        "/ingestion/assets",
        headers=headers,
        json={
            "assets": [{**asset, "source_foreground_polarity": "bright"}],
        },
    )

    assert queued_response.status_code == 200
    registered = repository.registered_runs[0].manifest.assets[0]
    assert registered.kind.value == "interchange"
    assert registered.collections == ["Deployment 42"]
    assert registered.metadata["source_foreground_polarity"] == "bright"
    assert repository.created_jobs[0]["payload"]["kind"] == "interchange"
    assert repository.created_jobs[0]["payload"]["generate_backgrounds"] is False


def test_api_queues_one_interchange_job_per_shard_without_scanning(tmp_path, monkeypatch):
    client, repository, _ = make_client()
    headers = auth_headers(client)
    package = tmp_path / "interchange"
    ok, encoded = cv2.imencode(".png", np.zeros((3, 4), dtype=np.uint8))
    assert ok
    with DatasetBuilder(package, title="Two shards", maximum_frame_count=1) as builder:
        source = builder.register_source_file(original_filename="camera.avi", frame_count=2)
        for number in range(2):
            builder.add_frame(
                stream="camera", source_file=source, frame_id=number,
                source_frame_number=number, encoded_bytes=encoded.tobytes(),
                storage_format=StorageFormat("png"), width=4, height=3,
            )
    shard_ids = [shard["shard_uuid"] for shard in Dataset.open(package).manifest.shards]
    assert len(shard_ids) == 2
    client.app.state.context.config.file_browser.root_path_import_dir = tmp_path

    with monkeypatch.context() as patch:
        patch.setattr(Path, "rglob", lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("unexpected scan")))
        response = client.post(
            "/ingestion/assets", headers=headers,
            json={"assets": [{"path": str(package), "kind": "interchange"}]},
        )

    assert response.status_code == 200
    assert response.json()["asset_count"] == 1
    assert len(response.json()["jobs"]) == 2
    assert [job["payload"]["interchange_shard_uuid"] for job in repository.created_jobs] == shard_ids
    assert {job["payload"]["interchange_dataset_uuid"] for job in repository.created_jobs} == {
        Dataset.open(package).manifest.dataset_uuid
    }

    tiled = client.post(
        "/ingestion/assets", headers=headers,
        json={"assets": [{
            "path": str(package), "kind": "interchange", "n_tile": 2,
            "generate_backgrounds": True,
            "background_window_width": 3,
            "background_window_stride": 1,
        }]},
    )
    assert tiled.status_code == 422
    assert tiled.json()["detail"] == "n_tile must be 1; input-frame tiling has been retired."

    line_scan = client.post(
        "/ingestion/assets", headers=headers,
        json={"assets": [{
            "path": str(package), "kind": "interchange",
            "generate_backgrounds": False,
            "generate_flatfield_profiles": True,
            "flatfield_axis": 0,
            "flatfield_window_width": 4,
            "flatfield_window_stride": 4,
        }]},
    )
    assert line_scan.status_code == 200
    assert len(line_scan.json()["jobs"]) == 2
    line_scan_payloads = [job["payload"] for job in repository.created_jobs[-2:]]
    assert [payload["interchange_shard_uuid"] for payload in line_scan_payloads] == shard_ids
    assert all(
        (payload["flatfield_axis"], payload["flatfield_window_width"], payload["flatfield_window_stride"]) == (0, 4, 4)
        for payload in line_scan_payloads
    )


def test_api_analyze_rejects_paths_outside_import_roots(tmp_path):
    client, _, _ = make_client()
    headers = auth_headers(client)
    allowed = tmp_path / "allowed"
    blocked = tmp_path / "blocked"
    allowed.mkdir()
    blocked.mkdir()
    video_path = blocked / "sample.mkv"
    video_path.write_bytes(b"not-a-real-video")
    client.app.state.context.config.file_browser.root_path_import_dir = allowed

    response = client.post(
        "/ingestion/analyze",
        headers=headers,
        json={"source_path": str(video_path), "kind": "video"},
    )

    assert response.status_code == 403


def test_api_queues_analyzed_assets_with_edited_metadata(tmp_path):
    client, repository, _ = make_client()
    headers = auth_headers(client)
    sequence = tmp_path / "sequence-b"
    sequence.mkdir()
    cv2.imwrite(str(sequence / "frame_001.png"), np.zeros((2, 5), dtype=np.uint8))
    client.app.state.context.config.file_browser.root_path_import_dir = tmp_path

    response = client.post(
        "/ingestion/assets",
        headers=headers,
        json={
            "run_key": "edited-run",
            "assets": [
                {
                    "asset_id": "asset-edited",
                    "path": str(sequence),
                    "kind": "image_sequence",
                    "collections": ["edited"],
                    "media_count": 1,
                    "metadata": {
                        "operator": "ben",
                        "source_frame_count": 1,
                        "camera": "cam-1",
                    },
                    "recursive": False,
                    "enqueue_segment": True,
                }
            ],
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert body["run_key"] == "edited-run"
    assert body["asset_count"] == 1
    manifest = repository.registered_runs[0].manifest
    asset = manifest.assets[0]
    assert asset.asset_id == "asset-edited"
    assert asset.kind.value == "image_sequence"
    assert asset.collections == ["edited"]
    assert asset.metadata["operator"] == "ben"
    assert asset.metadata["camera"] == "cam-1"
    assert asset.metadata["api_endpoint"] == "POST /ingestion/assets"
    assert repository.created_jobs[0]["stage"] == "extract_frames"
    assert repository.created_jobs[0]["asset_id"] == "asset-edited"
    assert repository.created_jobs[0]["payload"]["kind"] == "image_sequence"
    assert repository.created_jobs[0]["payload"]["recursive"] is False
    assert repository.created_jobs[0]["payload"]["enqueue_segment"] is True
    assert repository.created_jobs[0]["payload"]["metadata"]["kvstore_encoding"] == "jpg"
    assert repository.created_jobs[0]["payload"]["metadata"]["kvstore_quality"] == 75


def test_api_queues_line_scan_asset_with_canonical_continuity_geometry(tmp_path):
    client, repository, _ = make_client()
    sequence = tmp_path / "line-scan-sequence"
    sequence.mkdir()
    cv2.imwrite(str(sequence / "frame_001.png"), np.zeros((2, 5), dtype=np.uint8))
    client.app.state.context.config.file_browser.root_path_import_dir = tmp_path

    response = client.post(
        "/ingestion/assets",
        headers=auth_headers(client),
        json={
            "assets": [{
                "path": str(sequence),
                "kind": "image_sequence",
                "metadata": {"line_scan_geometry": {"scan_axis": "Y"}},
            }],
        },
    )

    assert response.status_code == 200
    expected = {"scan_axis": "y"}
    asset = repository.registered_runs[0].manifest.assets[0]
    assert asset.metadata["line_scan_geometry"] == expected
    assert repository.created_jobs[0]["payload"]["metadata"]["line_scan_geometry"] == expected


def test_api_rejects_invalid_line_scan_continuity_geometry():
    client, _, _ = make_client()

    response = client.post(
        "/ingestion/assets",
        headers=auth_headers(client),
        json={
            "assets": [{
                "path": "/unused",
                "kind": "image_sequence",
                "metadata": {"line_scan_geometry": {"scan_axis": "diagonal"}},
            }],
        },
    )

    assert response.status_code == 422
    assert "line_scan_geometry.scan_axis" in response.text


def test_live_preprocess_writes_to_sandbox_frame(monkeypatch):
    client, repository, kvstore = make_client()
    repository.preprocessed_payload_ref = "old-preprocessed-key"
    calls = []

    def fake_retrieve_frame(frame_id, context=None, payload_kind="original"):
        calls.append(("retrieve", frame_id, payload_kind))
        return FrameData(
            sourcePath="/tmp",
            filename="frame.png",
            frameNumber=2,
            data=np.zeros((2, 2), dtype=np.uint8),
            metadata={"frame_id": frame_id, "run_id": "run-1", "asset_id": "asset-1"},
        )

    def fake_preprocess_frame(frame, **kwargs):
        calls.append(("preprocess", kwargs.get("context")))
        return frame

    def fake_store_preprocessed_frame(frame_id, frame, **kwargs):
        calls.append(("store", frame_id, kwargs.get("encoding")))
        repository.sandbox_frames[frame_id]["preprocessed_payload_ref"] = "new-preprocessed-key"
        repository.sandbox_frames[frame_id]["preprocessed_kvstore_hash"] = "new-preprocessed-key"
        repository.sandbox_frames[frame_id]["preprocessed_preview_thumbhash"] = b"def"
        return {
            "id": frame_id,
            "asset_id": "asset-1",
            "frame_index": -1,
            "preprocessed_payload_ref": "new-preprocessed-key",
            "preprocessed_kvstore_hash": "new-preprocessed-key",
            "preprocessed_preview_thumbhash": b"def",
        }

    monkeypatch.setattr("Pelagia.api.routes.live.retrieve_frame", fake_retrieve_frame)
    monkeypatch.setattr("Pelagia.api.routes.live.preprocess_frame_for_segmentation", fake_preprocess_frame)
    monkeypatch.setattr("Pelagia.api.routes.live.store_preprocessed_frame", fake_store_preprocessed_frame)

    response = client.post("/live/preprocess?frame_id=frame-1&encoding=png")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "stored"
    assert body["saved"] is True
    assert body["sandboxed"] is True
    assert body["sandbox_created"] is True
    assert body["source_frame_id"] == "frame-1"
    assert body["sandbox_frame_id"] == "live-frame-1"
    assert body["frame_id"] == "live-frame-1"
    assert body["old_preprocessed_key"] is None
    assert body["new_preprocessed_key"] == "new-preprocessed-key"
    assert body["old_preprocessed_deleted"] is False
    assert body["old_preprocessed_missing"] is False
    assert kvstore.deleted_keys == []
    assert calls[0] == ("retrieve", "live-frame-1", "original")
    assert calls[2] == ("store", "live-frame-1", "png")

    list_response = client.get("/live/sandbox", params={"source_frame_id": "frame-1"})

    assert list_response.status_code == 200
    assert list_response.json()["count"] == 1
    assert list_response.json()["sandbox_frames"][0]["id"] == "live-frame-1"
    assert list_response.json()["sandbox_frames"][0]["metadata"]["live_preview"]["operation"] == "preprocess"

    delete_response = client.delete("/live/sandbox/live-frame-1")

    assert delete_response.status_code == 200
    assert delete_response.json()["status"] == "deleted"
    assert delete_response.json()["deleted_kvstore_keys"][0]["key"] == "new-preprocessed-key"
    assert kvstore.deleted_keys == ["new-preprocessed-key"]
    assert repository.deleted_sandbox_frames == ["live-frame-1"]


def test_live_preprocess_uses_stored_field_without_generating_background(monkeypatch):
    client, repository, _ = make_client()
    calls = []

    def fake_retrieve_frame(frame_id, context=None, payload_kind="original"):
        calls.append(("retrieve", frame_id, payload_kind))
        return FrameData(
            sourcePath="/tmp",
            filename="frame.png",
            frameNumber=2,
            data=np.full((2, 2), 10, dtype=np.uint8),
            metadata={"frame_id": frame_id, "run_id": "run-1", "asset_id": "asset-1"},
        )

    def fake_preprocess_frame(frame, **kwargs):
        calls.append(("preprocess", kwargs.get("min_field_value"), kwargs.get("max_field_value")))
        return frame

    def fake_store_preprocessed_frame(frame_id, frame, **kwargs):
        calls.append(("store", frame_id, kwargs.get("encoding")))
        repository.sandbox_frames[frame_id]["preprocessed_payload_ref"] = "new-preprocessed-key"
        repository.sandbox_frames[frame_id]["preprocessed_kvstore_hash"] = "new-preprocessed-key"
        return {
            "id": frame_id,
            "asset_id": "asset-1",
            "frame_index": -1,
            "preprocessed_payload_ref": "new-preprocessed-key",
            "preprocessed_kvstore_hash": "new-preprocessed-key",
        }

    monkeypatch.setattr("Pelagia.api.routes.live.retrieve_frame", fake_retrieve_frame)
    monkeypatch.setattr("Pelagia.api.routes.live.preprocess_frame_for_segmentation", fake_preprocess_frame)
    monkeypatch.setattr("Pelagia.api.routes.live.store_preprocessed_frame", fake_store_preprocessed_frame)

    response = client.post(
        "/live/preprocess"
        "?frame_id=frame-1&min_field_value=2&max_field_value=200"
    )

    assert response.status_code == 200
    body = response.json()
    assert "background_generation" not in body
    assert calls[1] == ("preprocess", 2.0, 200.0)


def test_live_preprocess_uuid_frame_requires_auth_with_cors(monkeypatch):
    import uuid

    client, _, _ = make_client(auth_enabled=True)
    frame_id = str(uuid.uuid4())

    response = client.post(
        f"/live/preprocess?frame_id={frame_id}&encoding=png"
        "&min_field_value=1&max_field_value=255"
        "&apply_mask=false&crop_enabled=false",
        headers={"Origin": "http://127.0.0.1:5173"},
    )

    assert response.status_code == 401
    assert response.headers["access-control-allow-origin"] == "http://127.0.0.1:5173"


def test_api_lists_collections_and_filters_assets():
    client, _, _ = make_client()

    collections_response = client.get("/collections")
    assets_response = client.get("/assets?collection=test")

    assert collections_response.status_code == 200
    assert collections_response.json()["collections"] == [{"collection": "test", "asset_count": 1, "limit": 100}]
    assert assets_response.json()["assets"][0]["collection"] == "test"


def test_api_search_endpoints_forward_optional_filters():
    client, _, _ = make_client()

    assets_response = client.get(
        "/assets?collection=test&kind=video&filename=sample&limit=5&offset=2"
    )
    runs_response = client.get(
        "/runs?collection=test&instrument=api&source_type=video&status=registered&limit=7&offset=14"
    )
    models_response = client.get("/models?task=classification&model_key=demo&limit=3&offset=9")
    workers_response = client.get("/workers?status=idle&capability=extract_frames&limit=4&offset=8")

    asset = assets_response.json()["assets"][0]
    assert asset["collection"] == "test"
    assert asset["kind"] == "video"
    assert asset["filename"] == "sample"
    assert asset["limit"] == 5
    assert asset["offset"] == 2
    run = runs_response.json()["runs"][0]
    assert run["collection"] == "test"
    assert run["instrument"] == "api"
    assert run["source_type"] == "video"
    assert run["status"] == "registered"
    assert run["limit"] == 7
    assert run["offset"] == 14
    model = models_response.json()["models"][0]
    assert model["task"] == "classification"
    assert model["model_key"] == "demo"
    assert model["limit"] == 3
    assert model["offset"] == 9
    worker = workers_response.json()["workers"][0]
    assert worker["status"] == "idle"
    assert worker["capability"] == "extract_frames"
    assert worker["limit"] == 4
    assert worker["offset"] == 8


def test_api_refined_frame_listing_keeps_split_records_and_project_scope(monkeypatch):
    client, repository, _ = make_client()
    calls = []

    def listing(frame_id, **kwargs):
        calls.append((frame_id, kwargs))
        rows = [repository._detection_row(
            id=f"refined-split-{index}", candidate_detection_id="det-1",
            area=12, bbox_w=4, bbox_h=3,
            mask_payload=np.full((3, 4), 255, dtype=np.uint8).tobytes(),
            mask_shape=[3, 4],
        ) for index in range(2)]
        if not kwargs.get("include_payload", True):
            for row in rows:
                row.pop("mask_payload", None)
                row.pop("roi_payload", None)
        return rows

    monkeypatch.setattr(repository, "list_refined_detections", listing, raising=False)
    response = client.get("/refined-detections?frame_id=frame-1&limit=2&offset=2")
    assert response.status_code == 200
    result = response.json()
    assert calls == [("frame-1", {"project_id": "project-1", "limit": 2, "offset": 2, "include_payload": False})]
    assert [row["id"] for row in result["detections"]] == ["refined-split-0", "refined-split-1"]
    assert all(row["contour_area"] is None and row["bbox_area"] == 12 for row in result["detections"])
    assert all("mask_payload" not in row for row in result["detections"])
    assert result["page"]["next_offset"] == 4
    assert client.get("/refined-detections?frame_id=frame-1&limit=0").status_code == 422


@pytest.mark.parametrize("url", [
    "/detections?frame_id=frame-1",
    "/assets/asset-1/detections?frame_id=frame-1",
    "/frames/frame-1/context?include_detections=true",
])
def test_detection_summary_endpoints_request_metadata_only(monkeypatch, url):
    client, repository, _ = make_client()
    original = repository.list_detections
    calls = []

    def listing(*args, **kwargs):
        calls.append(kwargs)
        return original(*args, **kwargs)

    monkeypatch.setattr(repository, "list_detections", listing)
    response = client.get(url)
    assert response.status_code == 200
    assert len(calls) == 1
    assert calls[0]["include_payload"] is False


def test_api_queues_interchange_creation_and_rejects_existing_output(tmp_path):
    client, repository, _ = make_client()
    headers = auth_headers(client)
    client.app.state.context.config.file_browser.root_path_import_dir = tmp_path
    source = tmp_path / 'videos'
    source.mkdir()
    output = tmp_path / 'archive'
    response = client.post('/ingestion/interchange', headers=headers, json={
        'source_path': str(source), 'output_path': str(output), 'jpeg_quality': 85,
    })
    assert response.status_code == 200
    job = repository.created_jobs[-1]
    assert job['payload']['jpeg_quality'] == 85
    assert job['payload']['source_path'] == str(source)
    output.mkdir()
    response = client.post('/ingestion/interchange', headers=headers, json={
        'source_path': str(source), 'output_path': str(output),
    })
    assert response.status_code == 400
    assert len(repository.created_jobs) == 1


def test_api_rejects_interchange_paths_outside_import_roots(tmp_path):
    client, repository, _ = make_client()
    headers = auth_headers(client)
    allowed = tmp_path / 'allowed'
    allowed.mkdir()
    client.app.state.context.config.file_browser.root_path_import_dir = allowed
    response = client.post('/ingestion/interchange', headers=headers, json={
        'source_path': str(tmp_path), 'output_path': str(allowed / 'archive'),
    })
    assert response.status_code == 403
    assert not repository.created_jobs


def test_registry_filter_routes_forward_plural_states_and_geometry(monkeypatch):
    from Pelagia.api.routes import registry as registry_routes

    client, _, _ = make_client()
    seen = {}

    def list_items(self, **kwargs):
        seen.update(kwargs)
        return {"items": [], "total": 0}

    monkeypatch.setattr(registry_routes.RegistryWorkspaceService, "list_items", list_items)
    monkeypatch.setattr(registry_routes.RegistryWorkspaceService, "filter_facets",
                        lambda self, **kwargs: {"bbox_area": {"min": 4, "max": 100}})
    response = client.get("/registry/items", params=[
        ("annotation_states", "__none__"), ("review_states", "verified"),
        ("review_states", "no_annotation"), ("target_tag_id", "tag-1"),
        ("bbox_area_min", "4"), ("bbox_area_max", "100"),
        ("image_tags_untagged", "true"),
    ])
    assert response.status_code == 200
    assert seen["annotation_states"] == []
    assert seen["review_states"] == ["verified", "no_annotation"]
    assert seen["target_tag_ids"] == ["tag-1"]
    assert seen["image_tags_untagged"] is True
    assert seen["bbox_area_min"] == 4
    assert client.get("/registry/items/facets").json()["bbox_area"]["max"] == 100
    assert client.get("/registry/items?bbox_area_min=-1").status_code == 422


def test_registry_blank_workspace_and_transfer_routes_freeze_selection(monkeypatch):
    from Pelagia.api.routes import registry as registry_routes
    from Pelagia.services import registry_workspace_transfer

    client, repository, _ = make_client()
    calls = []
    monkeypatch.setattr(registry_workspace_transfer, "create_blank_workspace",
                        lambda repo, **kwargs: calls.append(kwargs) or {"workspace_id": "destination"})
    monkeypatch.setattr(registry_routes.RegistryWorkspaceService, "matching_item_ids",
                        lambda self, workspace_id, **filters: ["roi-1", "roi-2"])

    def preview(repo, **kwargs):
        calls.append(kwargs)
        return {"preview_token": "guard", "total_items": len(kwargs["item_ids"]), "duplicates": []}

    monkeypatch.setattr(registry_workspace_transfer, "preview_workspace_transfer", preview)
    response = client.post("/registry/workspaces", json={"name": "Blank", "activate": False})
    assert response.status_code == 201
    assert calls[-1]["project_id"] == "project-1"
    assert calls[-1]["owner_username"] == "dev"
    assert calls[-1]["activate"] is False
    body = {"source_workspace_id": "source", "destination_workspace_id": "destination", "mode": "move"}
    response = client.post("/registry/transfers/preview", json={**body, "filters": {"annotation_states": []}})
    assert response.status_code == 200
    assert response.json()["item_ids"] == ["roi-1", "roi-2"]
    execution = {**body, "item_ids": response.json()["item_ids"], "expected_preview_token": "guard"}
    response = client.post("/registry/transfers/execute", json=execution)
    assert response.status_code == 202
    queued = repository.created_jobs[-1]
    assert queued["stage"] == PipelineStage.REGISTRY_WORKSPACE_TRANSFER
    assert queued["payload"]["item_ids"] == ["roi-1", "roi-2"]
    assert queued["payload"]["owner_username"] == "dev"
    assert client.post("/registry/transfers/execute", json={**execution, "expected_preview_token": "stale"}).status_code == 409
    assert client.post("/registry/transfers/execute", json={**execution, "mode": "copy", "duplicate_policy": "keep_destination_remove_source"}).status_code == 422
    assert client.post("/jobs", json={"stage": "registry_workspace_transfer"}).status_code == 403
