"""Opt-in visual acceptance of the Review workbench against live Pelagia services.

The fixture deliberately exercises the durable refinement path.  Its masks are
derived display-validation data, never biological annotations.  When a public
microscopy image is available it is cropped into non-square ROIs so the browser
checks source-pixel behaviour, not just thumbnail rendering.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import os
import json
from pathlib import Path
import socket
import subprocess
from threading import Event
import time
from uuid import UUID, uuid4

from fastapi import FastAPI
import numpy as np
import pytest
import uvicorn

from Pelagia.api.routes import assets, live, segmentation, roi_refinement, auth, collections, exports, health, jobs, system, processing, v2
from Pelagia.domain import AssetKind, DetectionRecord, FrameRecord, JobStatus, PipelineStage, PlannedRun, RawAssetManifest, RunManifest
from Pelagia.processing.frame_codec import encode_array_payload
from Pelagia.processing.ingest_analysis import bounded_source_identity
from Pelagia.services.context import AppContext
from Pelagia.services.refinement_runs import RefinementRunService
from Pelagia.services.processing_queue import ProcessingSubmissionService
from Pelagia.storage.refinement_generations import RefinementGenerationRepository
from Pelagia.storage.observation_annotations import ObservationAnnotationRepository
from Pelagia.storage.refinement_profile import RefinementProfileRepository
from test_postgres import postgres_repo  # noqa: F401 -- isolated PostgreSQL schema
from test_refinement_generations import _worker
from test_review_model_sources import _artifact, _evidence_run, _label
from scientific_fixture_support import worker_context_with_test_kvstore, write_tiny_mjpeg_video
from Pelagia.workers.worker import Worker
from Pelagia.workers.registry import default_handler_registry


pytestmark = pytest.mark.skipif(
    os.getenv("PELAGIA_TEST_REVIEW_UI") != "1",
    reason="Opt-in live Review browser acceptance",
)


def _microscopy_source() -> np.ndarray:
    """Use an explicitly supplied public crop, then local ignored scratch, then a deterministic fallback."""
    import cv2

    supplied = os.getenv("PELAGIA_REVIEW_IMAGE_DIR")
    candidates = ([] if not supplied else list(Path(supplied).glob("*"))) + [
        Path("tmp/review-visual/diatoms.jpg"),
    ]
    for candidate in candidates:
        image = cv2.imread(str(candidate), cv2.IMREAD_GRAYSCALE)
        if image is not None and image.shape[0] >= 300 and image.shape[1] >= 300:
            return image

    # This fallback is intentionally synthetic and is only for deterministic CI.
    y, x = np.mgrid[:840, :1280]
    image = 54 + 32 * np.sin(x / 19) + 21 * np.cos(y / 13)
    for center_x, center_y, radius in ((220, 190, 58), (580, 430, 91), (980, 600, 65)):
        image[((x - center_x) ** 2 + (y - center_y) ** 2) < radius**2] += 94
    return np.clip(image, 0, 255).astype(np.uint8)


def _seed_review_generation(
    repository, count: int = 36, *, project=None,
    filename: str = "microscopy-validation-frame.png", mirror: bool = False, annotate: bool = True,
    source_directory: Path | None = None,
) -> tuple[str, str]:
    """Create one preferred generation of source-pixel, non-square ROIs."""
    image = _microscopy_source()
    if mirror:
        image = np.ascontiguousarray(image[:, ::-1])
    height, width = image.shape
    if project is None:
        project = repository.create_project(f"review-visual-{uuid4().hex}")
    project_id = str(project["id"])
    run_id, asset_id = str(uuid4()), str(uuid4())
    source_path = f"public-microscopy-validation-source/{filename}"
    source_checksum = f"sha256:{sha256(image.tobytes()).hexdigest()}"
    source_size = int(image.nbytes)
    if source_directory is not None:
        import cv2

        source_directory.mkdir(parents=True, exist_ok=True)
        registered_source = source_directory / filename
        assert cv2.imwrite(str(registered_source), image)
        source_path = str(registered_source)
        source_checksum = f"sha256:{sha256(registered_source.read_bytes()).hexdigest()}"
        source_size = registered_source.stat().st_size
    repository.register_planned_run(PlannedRun(
        manifest=RunManifest(
            run_id=run_id, run_key=f"review-visual-{uuid4().hex}", instrument="visual-fixture",
            source_path="public-microscopy-validation-source", source_type=AssetKind.IMAGE.value,
            created_at=datetime.now(timezone.utc),
            metadata={"fixture_note": "Public microscopy or synthetic CI display-validation input; derived masks are not annotations."},
            assets=[RawAssetManifest(
                asset_id=asset_id, filename=filename, path=source_path,
                kind=AssetKind.IMAGE, size_bytes=source_size, checksum=source_checksum,
            )],
        ), jobs=[],
    ), project_id=project_id)
    repository.replace_frames(run_id, [FrameRecord(
        asset_id=asset_id, frame_index=0, width=width, height=height, preview_thumbhash=b"review-visual",
        kvstore_hash=f"review-frame-{uuid4().hex}", payload_ref=f"review-frame-{uuid4().hex}",
        payload_encoding="raw", payload_format="raw_ndarray_c_order", payload_dtype="uint8", payload_shape=[height, width],
        metadata={"fixture_note": "No inference claim. Used to validate Review presentation."},
    )])
    [frame] = repository.list_frames(asset_id)
    records: list[DetectionRecord] = []
    for index in range(count):
        crop_width = 88 + (index % 5) * 37
        crop_height = 68 + (index % 4) * 43
        x = 17 + (index * 71) % (width - crop_width - 18)
        y = 23 + (index * 47) % (height - crop_height - 24)
        roi = np.ascontiguousarray(image[y:y + crop_height, x:x + crop_width])
        # A threshold-derived mask makes layer visibility meaningful while clearly
        # remaining validation data instead of a segmentation result.
        mask = np.ascontiguousarray((roi > int(np.percentile(roi, 60))).astype(np.uint8) * 255)
        # The versioned refinement contract freezes array encodings.  The live
        # image endpoint performs the PNG rendition used by the browser.
        roi_bytes, roi_encoding, roi_format = encode_array_payload(roi, encoding="zstd")
        mask_bytes, mask_encoding, mask_format = encode_array_payload(mask, encoding="zstd")
        records.append(DetectionRecord(
            run_id=run_id, frame_id=str(frame["id"]), roi_index=index,
            bbox_x=x + 7, bbox_y=y + 5, bbox_w=max(1, crop_width - 14), bbox_h=max(1, crop_height - 10),
            crop_bbox_x=x, crop_bbox_y=y, crop_bbox_w=crop_width, crop_bbox_h=crop_height,
            area=float(mask.astype(bool).sum()), perimeter=float(2 * (crop_width + crop_height)),
            major_axis_length=float(max(crop_width, crop_height)), minor_axis_length=float(min(crop_width, crop_height)),
            min_gray_value=int(roi.min()), mean_gray_value=float(roi.mean()), roi_payload=roi_bytes, mask_payload=mask_bytes,
            roi_encoding=roi_encoding, roi_format=roi_format, roi_dtype="uint8", roi_shape=list(roi.shape),
            mask_encoding=mask_encoding, mask_format=mask_format, mask_dtype="uint8", mask_shape=list(mask.shape),
            metadata={"fixture_note": "Threshold-derived display-validation mask, not a scientific annotation."},
        ))
    repository.replace_detections(run_id, asset_id, records)
    refinement_run = RefinementRunService(repository).submit(
        project_id=UUID(project_id), request_id=uuid4(), asset_ids=[UUID(asset_id)],
    )
    assert _worker(repository).run_once(stages=[PipelineStage.VERSIONED_ROI_REFINEMENT]) == 1
    [generation] = RefinementGenerationRepository(repository).list_for_run(refinement_run, project_id=project_id)
    if not mirror and annotate:
        first_observation = RefinementGenerationRepository(repository).list_outputs(generation["id"], project_id=project_id)[0]
        parent = repository.create_curation_label(project_id=project_id, name="Microscopy fixture labels")
        label = repository.create_curation_label(
            project_id=project_id,
            name="diatom_validation_sample",
            display_name="Diatom validation sample",
            parent_label_id=str(parent["id"]),
            metadata={"fixture_note": "Meaningful display-only label for Review acceptance."},
        )
        ObservationAnnotationRepository(repository).assign(
            project_id=project_id, observation_id=str(first_observation["id"]), label_id=str(label["id"]),
            expected_current_id=None, actor_user_id=None, actor_username="visual-fixture",
            notes="Fixture annotation for Review workspace acceptance.",
        )
    RefinementProfileRepository(repository).promote(
        project_id=UUID(project_id), asset_id=UUID(asset_id), generation_id=generation["id"], expected_revision=0,
    )
    return str(project["project_key"]), str(generation["id"])


def test_review_ui_visual_acceptance(postgres_repo, tmp_path):
    """Run Playwright against an isolated API, database, worker output, and Vite app."""
    import cv2

    repository = postgres_repo
    source = tmp_path / "import" / "microscopy-sequence"
    source.mkdir(parents=True)
    image = _microscopy_source()
    assert cv2.imwrite(str(source / "frame-0001.png"), image)
    assert cv2.imwrite(str(source / "frame-0002.png"), np.ascontiguousarray(image[:, ::-1]))
    second_sequence = source.parent / "nested" / "sequence-b"
    second_sequence.mkdir(parents=True)
    assert cv2.imwrite(str(second_sequence / "frame-0001.png"), image)
    assert cv2.imwrite(str(source.parent / "standalone.png"), image[:320, :480])
    (source.parent / "notes.txt").write_text("Import browser validation fixture, not an imaging source.\n")
    write_tiny_mjpeg_video(source.parent / "preparation-video.avi")
    # Match the reported Explorer source geometry without processing a long
    # scientific movie. Five frames exercise centered and clipped windows.
    correction_video = cv2.VideoWriter(
        str(source.parent / "correction-window.avi"),
        cv2.VideoWriter_fourcc(*"MJPG"), 5, (2048, 2048),
    )
    assert correction_video.isOpened()
    try:
        correction_image = cv2.resize(image, (2048, 2048))
        for offset in range(5):
            frame = np.roll(correction_image, offset * 11, axis=1)
            correction_video.write(cv2.cvtColor(frame, cv2.COLOR_GRAY2BGR))
    finally:
        correction_video.release()
    repository.config.file_browser.root_path_import_dir = source.parent
    user = repository.create_user("review-visual-admin", password="fixture-password", is_admin=True)
    status_sources = source.parent / "status-sources" if os.getenv("PELAGIA_REVIEW_DASHBOARD") == "1" else None
    # Bind the isolated object store before deterministic ROI seeding.  The
    # image API resolves retained payload references through repository.hot_store;
    # swapping stores after seed makes every otherwise-valid fixture ROI 404.
    project = repository.create_project(f"review-visual-{uuid4().hex}")
    context = worker_context_with_test_kvstore(repository, str(project["id"]), tmp_path)
    prior_hot_store = repository.hot_store
    repository.hot_store = context.kvstore
    project_key, generation_id = _seed_review_generation(repository, project=project, source_directory=status_sources)
    # Project keys are browser route identifiers; preserve the database id for
    # membership so this fixture also exercises project-scoped authorization.
    assert repository.get_project_by_key(project_key) is not None
    _, second_generation = _seed_review_generation(
        repository, 204, project=project, filename="diatoms-mosaic-mirrored.png", mirror=True,
        source_directory=status_sources,
    )
    review_model_sources = None
    if os.getenv("PELAGIA_REVIEW_MODEL_SOURCES") == "1":
        # Keep the 240-ROI fixture population unchanged while giving Review a
        # durable multi-run model source: A overlaps ROI 0 in its later run,
        # while B supplies a separate source for the same ROI.
        observations = RefinementGenerationRepository(repository).list_outputs(
            generation_id, project_id=project["id"], limit=4,
        )
        artifact_a = _artifact(repository, project["id"], "a-model")
        artifact_b = _artifact(repository, project["id"], "b-model")
        alpha = _label(repository, project["id"], "Alpha")
        beta = _label(repository, project["id"], "Beta")
        now = datetime.now(timezone.utc)
        _evidence_run(repository, project=project["id"], artifact=artifact_a,
                      completed_at=now.replace(microsecond=0), rows=[
                          (observations[0], alpha, "Alpha", .42),
                          (observations[1], alpha, "Alpha", .61),
                      ])
        _evidence_run(repository, project=project["id"], artifact=artifact_a,
                      completed_at=now.replace(microsecond=0) + timedelta(seconds=1), prototype_label="Alpha", rows=[
                          (observations[0], beta, "Beta", .91),
                          (observations[2], beta, "Beta", .83),
                      ])
        _evidence_run(repository, project=project["id"], artifact=artifact_b,
                      completed_at=now.replace(microsecond=0) + timedelta(seconds=2), rows=[
                          (observations[0], alpha, "Alpha", .77),
                      ])
        review_model_sources = {"artifact_a": str(artifact_a), "artifact_b": str(artifact_b),
                                "roi_id": str(observations[0]["id"]), "roi_a_only": str(observations[1]["id"])}
    off_page = RefinementGenerationRepository(repository).list_outputs(
        second_generation, project_id=project["id"], limit=250,
    )[-1]["id"]
    extra_assets = int(os.getenv("PELAGIA_REVIEW_EXTRA_ASSETS", "0"))
    for index in range(extra_assets):
        _seed_review_generation(
            repository, 600, project=project,
            filename=f"microscopy-scale-{index + 1}.png", mirror=bool(index % 2), annotate=False,
            source_directory=source.parent,
        )
    repository.add_project_member(str(user["id"]), str(project["id"]), role="admin")

    # Dedicated projects keep dataset exchange independent of the native Review
    # fixture's counts and project-wide finalize/thaw acceptance.
    roi_import_project = repository.create_project(f"roi-import-browser-{uuid4().hex}")
    roi_reimport_project = repository.create_project(f"roi-reimport-browser-{uuid4().hex}")
    for roi_project in (roi_import_project, roi_reimport_project):
        repository.add_project_member(str(user["id"]), str(roi_project["id"]), role="admin")
    roi_source = source.parent / "training-rois.sqlite"
    import sqlite3
    from oracle_data_contracts.datasets import initialize_database
    from oracle_data_contracts.datasets.repository import SQLiteDatasetRepository
    with sqlite3.connect(roi_source) as connection:
        initialize_database(connection, "classification", name="Microscopy ROI exchange fixture")
        dataset = SQLiteDatasetRepository(connection)
        label = dataset.add_classification_label(class_index=0, name="Training organism")
        for roi_index, (y, x, h, w) in enumerate(((60, 90, 180, 230), (220, 400, 210, 140), (430, 740, 120, 220))):
            crop = np.ascontiguousarray(image[y:y+h, x:x+w])
            encoded, payload = cv2.imencode(".png", crop)
            assert encoded
            asset = dataset.add_asset(payload.tobytes(), encoding="png", media_type="image/png", shape=crop.shape,
                dtype=crop.dtype.str, original_filename=f"training-roi-{roi_index}.png", metadata={"future_image_quality": "retained"})
            item = dataset.add_item(source_key=f"external-roi-{roi_index}", metadata={"future_roi_metadata": {"index": roi_index}}, image_shape=crop.shape)
            dataset.add_classification_item(item_id=item, image_asset_id=asset.asset_id, label_id=label,
                annotator="external curator", metadata={"source": "browser fixture", "unknown_field": [1, 2, 3]})
        connection.commit()

    # Small registered sources specifically exercise the Process source
    # filmstrip. They remain raw inputs: no extraction, processing, or
    # derived-product submission is performed by the browser acceptance test.
    first_filmstrip_video = source.parent / "filmstrip-first.avi"
    second_filmstrip_video = source.parent / "filmstrip-second.avi"
    write_tiny_mjpeg_video(first_filmstrip_video, frame_count=3)
    write_tiny_mjpeg_video(second_filmstrip_video, frame_count=2)
    filmstrip_image = source.parent / "filmstrip-still.png"
    assert cv2.imwrite(str(filmstrip_image), image[:96, :144])
    filmstrip_project = repository.create_project(f"filmstrip-visual-{uuid4().hex}")
    repository.add_project_member(str(user["id"]), str(filmstrip_project["id"]), role="admin")
    filmstrip_run = str(uuid4())
    filmstrip_assets = [
        (first_filmstrip_video, "filmstrip-first.avi", AssetKind.VIDEO, 3),
        (second_filmstrip_video, "filmstrip-second.avi", AssetKind.VIDEO, 2),
        (filmstrip_image, "filmstrip-still.png", AssetKind.IMAGE, 1),
    ]
    repository.register_planned_run(PlannedRun(
        manifest=RunManifest(
            run_id=filmstrip_run, run_key=f"filmstrip-browser-{uuid4().hex}",
            instrument="filmstrip-browser-fixture", source_path=str(source.parent),
            source_type=AssetKind.VIDEO.value, created_at=datetime.now(timezone.utc),
            assets=[RawAssetManifest(
                asset_id=str(uuid4()), filename=filename, path=str(path), kind=kind,
                size_bytes=path.stat().st_size, checksum=f"sha256:{sha256(path.read_bytes()).hexdigest()}",
                collections=["Filmstrip acceptance"], media_count=frame_count,
                metadata={
                    "source_scan_mode": "area_scan", "source_foreground_polarity": "dark",
                    **({"duration_seconds": frame_count / 4} if kind is AssetKind.VIDEO else {}),
                },
            ) for path, filename, kind, frame_count in filmstrip_assets],
        ), jobs=[],
    ), project_id=str(filmstrip_project["id"]))

    for username, role in (("review-visual-viewer", "viewer"), ("review-visual-manager", "manager")):
        scoped_user = repository.create_user(username, password="fixture-password")
        repository.add_project_member(str(scoped_user["id"]), str(project["id"]), role=role)

    app = FastAPI()
    # ROI interchange persists its immutable payloads through the repository's
    # object store, rather than the AppContext shortcut used by the native
    # fixture stages. Bind the fixture-local store at that same boundary so the
    # browser acceptance never reaches an operator-configured remote store.
    app.state.context = context
    dashboard_jobs = None
    if os.getenv("PELAGIA_REVIEW_DASHBOARD") == "1":
        # Simulated operational records only; the fixture worker never consumes
        # these stages and no scientific results are claimed or published.
        with repository.connect() as connection:
            asset = connection.execute(
                f"SELECT id, run_id, filename FROM {repository.schema}.raw_assets WHERE project_id = %s ORDER BY id LIMIT 1",
                (project["id"],),
            ).fetchone()
            connection.execute(
                f"UPDATE {repository.schema}.raw_assets SET collections = ARRAY['dashboard-science']::text[] WHERE project_id = %s",
                (project["id"],),
            )
            connection.commit()
        shared = {"project_id": str(project["id"]), "asset_id": str(asset["id"]), "run_id": str(asset["run_id"])}
        queued = [str(repository.create_job(
            PipelineStage.PREPROCESS_FRAMES, **shared, summary=f"Dashboard queue fixture {index}",
        )["id"]) for index in range(52)]
        working = repository.create_job(
            PipelineStage.PREPROCESS_FRAMES, **shared, status=JobStatus.WORKING,
            summary="Verifying registered source for preset processing",
            payload={"registered_preset_recipe": {
                "asset": {"filename": asset["filename"]}, "preset": {"name": "Dashboard preset"},
            }},
        )
        failed = repository.create_job(
            PipelineStage.IO_EXPORT, **shared, status=JobStatus.FAILED,
            summary="Dashboard failed fixture",
        )
        warning = repository.create_job(
            PipelineStage.EXTRACT_FRAMES, **shared, status=JobStatus.SUCCEEDED,
            summary="Dashboard source-count warning fixture",
        )
        with repository.connect() as connection:
            connection.execute(
                f"UPDATE {repository.schema}.processing_jobs SET progress = %s::jsonb WHERE id = %s",
                ('{"completed":1,"total":100,"total_known":true,"unit":"frames","stage":"preprocess_frames","phase":"processing","current":{"frame_index":1},"message":"Applying preset Dashboard preset to frame 2","rate_sample":{"completed_delta":1,"elapsed_seconds":0.08}}', working["id"]),
            )
            connection.execute(
                f"""UPDATE {repository.schema}.processing_jobs
                    SET result = %s::jsonb,
                        created_at = TIMESTAMPTZ '2026-12-09 18:00:00+00',
                        started_at = TIMESTAMPTZ '2026-12-09 18:10:00+00',
                        finished_at = TIMESTAMPTZ '2026-12-09 18:20:05+00'
                    WHERE id = %s""",
                ('{"warnings":["Container reported 5 source frames, but decoding produced 3; the decoded frame population was preserved."],"source_frame_count_reported":5,"source_frame_count_decoded":3}', warning["id"]),
            )
            connection.commit()
        dashboard_jobs = {"queued": queued, "working": str(working["id"]), "failed": str(failed["id"]), "warning": str(warning["id"])}
        if os.getenv("PELAGIA_REVIEW_QUEUE_FAILURES") == "1":
            # Operational failures stay deterministic: the fixture worker does
            # not consume preprocessing or IO-export jobs.
            oracle_error = "Oracle Builder ML evidence is unavailable: Oracle Builder request failed: [Errno 61] Connection refused"
            retry = repository.create_job(
                PipelineStage.PREPROCESS_FRAMES, **shared,
                summary="Verifying registered source for preset processing",
            )
            dead = repository.create_job(
                PipelineStage.IO_EXPORT, **shared, status=JobStatus.DEAD_LETTERED,
                summary="Verifying registered source for preset processing",
            )
            with repository.connect() as connection:
                connection.execute(
                    f"UPDATE {repository.schema}.processing_jobs SET attempt_count=1, error_message=%s, failure_category='retryable_error', available_at=NOW()+INTERVAL '10 minutes', progress=%s::jsonb WHERE id=%s",
                    (oracle_error, '{"phase":"verifying","attempt_count":0,"completed":10,"total":100,"total_known":true}', retry["id"]),
                )
                connection.execute(
                    f"UPDATE {repository.schema}.processing_jobs SET attempt_count=3, error_message=%s, failure_category='retryable_error', finished_at=NOW() WHERE id=%s",
                    (oracle_error, dead["id"]),
                )
                connection.commit()
            waiting = repository.create_job(
                PipelineStage.PREPROCESS_FRAMES, **shared,
                summary="Verifying registered source for preset processing",
            )
            with repository.connect() as connection:
                connection.execute(
                    f"UPDATE {repository.schema}.processing_jobs SET control_reason='dependency_wait:oracle_builder', failure_category='dependency_unavailable:oracle_builder', error_message=%s WHERE id=%s",
                    (oracle_error, waiting["id"]),
                )
                connection.commit()
            leased_ml = repository.create_job(
                PipelineStage.SEGMENT, **shared, status=JobStatus.LEASED,
                summary="Verifying registered source for preset processing",
            )
            lease_token = str(uuid4())
            with repository.connect() as connection:
                connection.execute(
                    f"UPDATE {repository.schema}.processing_jobs SET attempt_count=1, worker_id='fixture-model-worker', lease_token=%s, lease_expires_at=NOW()+INTERVAL '30 minutes', progress=%s::jsonb WHERE id=%s",
                    (lease_token, json.dumps({"phase": "ml_evidence", "message": "Generating ML evidence", "attempt_count": 1, "attempt_id": lease_token, "completed": 35, "total": 100, "total_known": True}), leased_ml["id"]),
                )
                connection.commit()
            repository.touch_worker("dashboard-queue-busy", "working", leased_job_id=str(working["id"]), capabilities=["preprocess_frames"])
            repository.touch_worker("dashboard-queue-idle", "idle", capabilities=["segment"])
            dashboard_jobs.update({"retry": str(retry["id"]), "dead_lettered": str(dead["id"]), "waiting": str(waiting["id"]), "leased_ml": str(leased_ml["id"]), "oracle_error": oracle_error})
    oracle_asset_id = None
    if os.getenv("PELAGIA_REVIEW_ORACLE") == "1":
        # Exercise the real Pelagia Explorer routes while keeping the external
        # GPU/ML boundary deterministic and CPU-free in this isolated fixture.
        from test_explorer_oracle_evidence import FINGERPRINT, _FakeOracle

        class BrowserOracleFixture(_FakeOracle):
            unavailable = False

            def health(self):
                return {"status": "unavailable" if self.unavailable else "ready"}

            def warm_model(self, model_ref, fingerprint):
                assert model_ref == "classifier" and fingerprint == FINGERPRINT
                return {"status": "ready", "max_items": 1024}

            def list_models(self):
                return [
                    *super().list_models(),
                    {
                        "artifact_id": "bad-contract",
                        "fingerprint_sha256": FINGERPRINT,
                        "name": "Unsupported contract fixture",
                        "task": "classification",
                        "status": "complete",
                    },
                ]

            def get_model(self, model_ref):
                detail = super().get_model(model_ref)
                if model_ref == "bad-contract":
                    detail["capabilities"]["request_task"] = "mask_refinement"
                return detail

            def predict_batch(self, *args, **kwargs):
                if self.unavailable:
                    from Pelagia.processing.oracle_client import OracleUnavailableError
                    raise OracleUnavailableError("Isolated fixture: Oracle Builder offline")
                # Leave enough time for the browser to change configurations
                # and prove that a late remote reply is never committed.
                time.sleep(0.5)
                # The durable recipe boundary identifies retries explicitly; the
                # shared Explorer fake predates that optional argument.
                kwargs.pop("request_id", None)
                return super().predict_batch(*args, **kwargs)

        context.oracle = BrowserOracleFixture()
        if os.getenv("PELAGIA_REVIEW_SPLIT_ML") == "1":
            @app.post("/fixture/oracle-state")
            def set_fixture_oracle_state(payload: dict):
                context.oracle.unavailable = bool(payload.get("unavailable"))
                return context.oracle.health()
        oracle_path = source.parent / "standalone.png"
        oracle_asset_id, oracle_run_id = str(uuid4()), str(uuid4())
        repository.register_planned_run(PlannedRun(
            manifest=RunManifest(
                run_id=oracle_run_id, run_key=f"oracle-browser-{uuid4().hex}",
                instrument="oracle-browser-fixture", source_path=str(oracle_path),
                source_type=AssetKind.IMAGE.value, created_at=datetime.now(timezone.utc),
                assets=[RawAssetManifest(
                    asset_id=oracle_asset_id, filename="oracle-evidence-source.png",
                    path=str(oracle_path), kind=AssetKind.IMAGE,
                    size_bytes=oracle_path.stat().st_size,
                    checksum=f"sha256:{sha256(oracle_path.read_bytes()).hexdigest()}",
                    metadata={
                        "source_scan_mode": "area_scan",
                        "source_foreground_polarity": "bright",
                    },
                )],
            ), jobs=[],
        ), project_id=str(project["id"]))
    correction_asset_id = None
    if os.getenv("PELAGIA_REVIEW_CONTEXT_CORRECTION") == "1":
        # A real source and retained raw frame exercise correction of frozen
        # facts without manufacturing a production result or mutating a demo.
        correction_image = np.full((64, 96), 220, dtype=np.uint8)
        correction_image[20:40, 30:50] = 20
        correction_path = source.parent / "polarity-correction-light-field.png"
        assert cv2.imwrite(str(correction_path), correction_image)
        correction_asset_id, correction_run_id = str(uuid4()), str(uuid4())
        repository.register_planned_run(PlannedRun(
            manifest=RunManifest(
                run_id=correction_run_id, run_key=f"polarity-fixture-{uuid4().hex}",
                instrument="context-correction-fixture", source_path=str(correction_path),
                source_type=AssetKind.IMAGE.value, created_at=datetime.now(timezone.utc),
                assets=[RawAssetManifest(
                    asset_id=correction_asset_id, filename=correction_path.name,
                    path=str(correction_path), kind=AssetKind.IMAGE,
                    size_bytes=correction_path.stat().st_size,
                    checksum=bounded_source_identity(correction_path, AssetKind.IMAGE),
                    metadata={"source_scan_mode": "area_scan", "source_foreground_polarity": "bright"},
                )],
            ), jobs=[],
        ), project_id=str(project["id"]))
        payload, encoding, payload_format = encode_array_payload(correction_image, encoding="zstd")
        reference = context.kvstore.put_store(payload)
        repository.replace_frames(correction_run_id, [FrameRecord(
            asset_id=correction_asset_id, frame_index=0, width=96, height=64, preview_thumbhash=b"polarity-fixture",
            kvstore_hash=reference, payload_ref=reference, payload_encoding=encoding,
            payload_format=payload_format, payload_dtype="uint8", payload_shape=[64, 96],
            metadata={"source_foreground_polarity": "bright"},
        )])
    repository.config.queue.min_available_memory_fraction = 0
    preparation_worker = Worker(context, default_handler_registry(), worker_id="browser-source-preparation")
    stop_preparation_worker = Event()
    worker_stages = [
        PipelineStage.SOURCE_DISCOVERY,
        PipelineStage.EXTRACT_FRAMES,
        PipelineStage.SEGMENT,
        PipelineStage.VERSIONED_ROI_REFINEMENT,
        PipelineStage.CLASSIFY,
        PipelineStage.FEATURE_SPACE_ANALYSIS,
        PipelineStage.EXPORT_BUNDLE,
        PipelineStage.REGISTRY_LOAD,
        PipelineStage.REGISTRY_EXPORT,
    ]
    split_ml = os.getenv("PELAGIA_REVIEW_SPLIT_ML") == "1"
    if os.getenv("PELAGIA_REVIEW_QUEUE_FAILURES") == "1" or split_ml:
        worker_stages = [stage for stage in worker_stages if stage != PipelineStage.CLASSIFY]
    def drain_preparation_jobs():
        while not stop_preparation_worker.is_set():
            ProcessingSubmissionService(context).dispatch(limit=1)
            preparation_worker.run_once(stages=worker_stages)
            stop_preparation_worker.wait(0.1)

    def drain_ml_jobs():
        from Pelagia.services.oracle_job_recovery import OracleJobRecoveryWatcher
        ml_worker = Worker(context, default_handler_registry(), worker_id="browser-one-ml-worker")
        watcher = OracleJobRecoveryWatcher(repository, oracle_config=context.config.oracle, client=context.oracle)
        while not stop_preparation_worker.is_set():
            watcher.poll_once()
            ml_worker.run_once(stages=[PipelineStage.CLASSIFY])
            stop_preparation_worker.wait(0.1)

    for router in (assets.router, live.router, segmentation.router, roi_refinement.router, system.preprocessing_router, auth.router, auth.projects_router, auth.users_router, collections.router, exports.router, health.router, jobs.router, system.router, processing.router, v2.router):
        app.include_router(router)
    root = Path(os.getenv("PELAGIA_REVIEW_WEB_ROOT", Path(__file__).resolve().parents[1])).resolve()
    artifacts = Path(os.getenv("PELAGIA_REVIEW_SCREENSHOTS", str(root / "tmp/review-visual/artifacts"))).resolve()
    artifacts.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    env.update({
        "PELAGIA_BETA_RESULTS": str(tmp_path / "playwright-results"),
        "PELAGIA_WEB_STATE_DIR": str(tmp_path / "web-state"),
        "PELAGIA_DISCOVERY_URL": "",
        "PELAGIA_SERVER_DIRECTORY": "",
        "PELAGIA_REVIEW_SCREENSHOTS": str(artifacts),
        "PELAGIA_REVIEW_PROJECT_KEY": project_key,
        "PELAGIA_REVIEW_GENERATION_ID": generation_id,
        "PELAGIA_REVIEW_FILMSTRIP_PROJECT_KEY": str(filmstrip_project["project_key"]),
        "PELAGIA_REVIEW_ROI_SOURCE": str(roi_source),
        "PELAGIA_REVIEW_ROI_IMPORT_PROJECT": str(roi_import_project["project_key"]),
        "PELAGIA_REVIEW_ROI_REIMPORT_PROJECT": str(roi_reimport_project["project_key"]),
        "PELAGIA_REVIEW_OFF_PAGE_ID": str(off_page),
        "PELAGIA_REVIEW_POPULATION": str(240 + 600 * extra_assets),
    })
    if review_model_sources:
        env["PELAGIA_REVIEW_MODEL_SOURCES"] = json.dumps(review_model_sources)
    if dashboard_jobs:
        env["PELAGIA_REVIEW_DASHBOARD_JOBS"] = json.dumps(dashboard_jobs)
    if correction_asset_id:
        env["PELAGIA_REVIEW_CONTEXT_CORRECTION_ASSET"] = correction_asset_id
    if oracle_asset_id:
        env["PELAGIA_REVIEW_ORACLE_ASSET"] = oracle_asset_id
    with socket.socket() as api_socket, ThreadPoolExecutor(max_workers=3 if split_ml else 2) as executor:
        api_socket.bind(("127.0.0.1", 0))
        env["PELAGIA_BETA_API_URL"] = f"http://127.0.0.1:{api_socket.getsockname()[1]}"
        with socket.socket() as web_socket:
            web_socket.bind(("127.0.0.1", 0))
            env["PELAGIA_BETA_WEB_URL"] = f"http://127.0.0.1:{web_socket.getsockname()[1]}"
        server = uvicorn.Server(uvicorn.Config(app, log_level="warning"))
        api_task = executor.submit(server.run, sockets=[api_socket])
        preparation_task = executor.submit(drain_preparation_jobs)
        ml_task = executor.submit(drain_ml_jobs) if split_ml else None
        try:
            subprocess.run(
                ["npm", "run", "test:beta", "-w", "@pelagia/web", "--", "--workers=1", "--grep",
                 os.getenv("PELAGIA_REVIEW_TEST_GREP", "scientific Review workbench"),
                 *os.getenv("PELAGIA_REVIEW_TEST_FILES", "").split()],
                cwd=root, env=env, check=True, timeout=180,
            )
        finally:
            stop_preparation_worker.set()
            server.should_exit = True
            try:
                preparation_task.result(timeout=20)
                if ml_task is not None:
                    ml_task.result(timeout=20)
            finally:
                try:
                    api_task.result(timeout=10)
                finally:
                    repository.hot_store = prior_hot_store
