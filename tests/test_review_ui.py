"""Opt-in visual acceptance of the Review workbench against live Pelagia services.

The fixture deliberately exercises the durable refinement path.  Its masks are
derived display-validation data, never biological annotations.  When a public
microscopy image is available it is cropped into non-square ROIs so the browser
checks source-pixel behaviour, not just thumbnail rendering.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from hashlib import sha256
import os
from pathlib import Path
import socket
import subprocess
from threading import Event
from uuid import UUID, uuid4

from fastapi import FastAPI
import numpy as np
import pytest
import uvicorn

from Pelagia.api.routes import auth, exports, health, jobs, v2
from Pelagia.domain import AssetKind, DetectionRecord, FrameRecord, PipelineStage, PlannedRun, RawAssetManifest, RunManifest
from Pelagia.processing.frame_codec import encode_array_payload
from Pelagia.services.context import AppContext
from Pelagia.services.refinement_runs import RefinementRunService
from Pelagia.storage.refinement_generations import RefinementGenerationRepository
from Pelagia.storage.observation_annotations import ObservationAnnotationRepository
from Pelagia.storage.refinement_profile import RefinementProfileRepository
from test_postgres import postgres_repo  # noqa: F401 -- isolated PostgreSQL schema
from test_refinement_generations import _worker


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
    filename: str = "microscopy-validation-frame.png", mirror: bool = False,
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
    repository.register_planned_run(PlannedRun(
        manifest=RunManifest(
            run_id=run_id, run_key=f"review-visual-{uuid4().hex}", instrument="visual-fixture",
            source_path="public-microscopy-validation-source", source_type=AssetKind.IMAGE.value,
            created_at=datetime.now(timezone.utc),
            metadata={"fixture_note": "Public microscopy or synthetic CI display-validation input; derived masks are not annotations."},
            assets=[RawAssetManifest(
                asset_id=asset_id, filename=filename, path=f"public-microscopy-validation-source/{filename}",
                kind=AssetKind.IMAGE, size_bytes=int(image.nbytes), checksum=f"sha256:{sha256(image.tobytes()).hexdigest()}",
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
    if not mirror:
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
    repository.config.file_browser.root_path_import_dir = source.parent
    user = repository.create_user("review-visual-admin", password="fixture-password", is_admin=True)
    project_key, generation_id = _seed_review_generation(repository)
    # Project keys are browser route identifiers; preserve the database id for
    # membership so this fixture also exercises project-scoped authorization.
    project = repository.get_project_by_key(project_key)
    assert project is not None
    _, second_generation = _seed_review_generation(
        repository, 204, project=project, filename="diatoms-mosaic-mirrored.png", mirror=True,
    )
    off_page = RefinementGenerationRepository(repository).list_outputs(
        second_generation, project_id=project["id"], limit=250,
    )[-1]["id"]
    repository.add_project_member(str(user["id"]), str(project["id"]), role="admin")

    app = FastAPI()
    app.state.context = AppContext(config=repository.config, repository=repository)
    for router in (auth.router, auth.projects_router, exports.router, health.router, jobs.router, v2.router):
        app.include_router(router)
    root = Path(os.getenv("PELAGIA_REVIEW_WEB_ROOT", Path(__file__).resolve().parents[1])).resolve()
    artifacts = Path(os.getenv("PELAGIA_REVIEW_SCREENSHOTS", str(root / "tmp/review-visual/artifacts"))).resolve()
    artifacts.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    env.update({
        "PELAGIA_BETA_RESULTS": str(tmp_path / "playwright-results"),
        "PELAGIA_WEB_STATE_DIR": str(tmp_path / "web-state"),
        "PELAGIA_REVIEW_SCREENSHOTS": str(artifacts),
        "PELAGIA_REVIEW_PROJECT_KEY": project_key,
        "PELAGIA_REVIEW_GENERATION_ID": generation_id,
        "PELAGIA_REVIEW_OFF_PAGE_ID": str(off_page),
    })
    with socket.socket() as api_socket, ThreadPoolExecutor(max_workers=1) as executor:
        api_socket.bind(("127.0.0.1", 0))
        env["PELAGIA_BETA_API_URL"] = f"http://127.0.0.1:{api_socket.getsockname()[1]}"
        with socket.socket() as web_socket:
            web_socket.bind(("127.0.0.1", 0))
            env["PELAGIA_BETA_WEB_URL"] = f"http://127.0.0.1:{web_socket.getsockname()[1]}"
        server = uvicorn.Server(uvicorn.Config(app, log_level="warning"))
        api_task = executor.submit(server.run, sockets=[api_socket])
        try:
            subprocess.run(
                ["npm", "run", "test:beta", "-w", "@pelagia/web", "--", "--grep", "scientific Review workbench"],
                cwd=root, env=env, check=True, timeout=180,
            )
        finally:
            server.should_exit = True
            api_task.result(timeout=10)
