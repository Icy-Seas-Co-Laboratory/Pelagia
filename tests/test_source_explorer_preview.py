from __future__ import annotations

import base64
from types import SimpleNamespace
from uuid import uuid4

import cv2
from fastapi import FastAPI
from fastapi.testclient import TestClient
import numpy as np
import pytest

from Pelagia.api.routes import v2_explorer
from Pelagia.services.source_explorer_preview import SourceExplorerPreviewError, SourceExplorerPreviewService
from scientific_fixture_support import write_tiny_mjpeg_video


class _PreviewRepository:
    def __init__(self, *, project_id: str, asset: dict) -> None:
        self.project_id = project_id
        self.asset = asset
        self.get_calls: list[tuple[str, str | None]] = []

    def get_asset(self, asset_id: str, *, project_id: str | None = None):
        self.get_calls.append((asset_id, project_id))
        if asset_id != str(self.asset["id"]) or project_id != self.project_id:
            return None
        return dict(self.asset)


def _registered_image(tmp_path):
    image = np.array([[0, 127], [255, 64]], dtype=np.uint8)
    source = tmp_path / "source.png"
    assert cv2.imwrite(str(source), image)
    project_id, asset_id = uuid4(), uuid4()
    return project_id, asset_id, source, image


def _asset(*, asset_id, source, image, v2_registration=True, kind="image"):
    metadata = {
        "source_scan_mode": "area_scan",
        "source_foreground_polarity": "dark",
    }
    if v2_registration:
        metadata["source_registration_request_id"] = str(uuid4())
    return {
        "id": asset_id,
        "filename": source.name,
        "path": str(source.resolve()),
        "kind": kind,
        "checksum": "sha256:" + "0" * 64,
        "size_bytes": source.stat().st_size,
        "metadata": metadata,
    }


def test_registered_source_preview_decodes_exact_image_without_persisting(tmp_path):
    project_id, asset_id, source, image = _registered_image(tmp_path)
    repository = _PreviewRepository(project_id=str(project_id), asset=_asset(asset_id=asset_id, source=source, image=image))

    preview = SourceExplorerPreviewService(repository).preview(
        project_id=project_id, registered_asset_id=asset_id,
    )

    assert repository.get_calls == [(str(asset_id), str(project_id))]
    assert preview["preview_capabilities"] == {"raw": True, "advanced": True}
    assert preview["source"] == {
        "registered_asset_id": str(asset_id), "filename": "source.png", "kind": "image",
        "checksum": "sha256:" + "0" * 64, "size_bytes": source.stat().st_size,
        "frame_index": 0, "frame_count": 1, "width_px": 2, "height_px": 2,
        "channels": 1, "dtype": "uint8", "scan_mode": "area_scan",
        "line_scan_axis": None, "source_foreground_polarity": "dark",
    }
    payload = base64.b64decode(preview["data_url"].removeprefix("data:image/png;base64,"))
    decoded = cv2.imdecode(np.frombuffer(payload, dtype=np.uint8), cv2.IMREAD_UNCHANGED)
    assert np.array_equal(decoded, image)


def test_source_preview_accepts_registered_assets_without_the_v2_import_marker(tmp_path):
    project_id, asset_id, source, image = _registered_image(tmp_path)
    repository = _PreviewRepository(
        project_id=str(project_id),
        asset=_asset(asset_id=asset_id, source=source, image=image, v2_registration=False),
    )

    preview = SourceExplorerPreviewService(repository).preview(
        project_id=project_id, registered_asset_id=asset_id,
    )

    assert preview["source"]["registered_asset_id"] == str(asset_id)
    assert preview["source"]["scan_mode"] == "area_scan"


def test_source_preview_reads_an_unprocessed_registered_video_frame(tmp_path):
    project_id, asset_id = uuid4(), uuid4()
    source = write_tiny_mjpeg_video(tmp_path / "registered.avi")
    repository = _PreviewRepository(
        project_id=str(project_id),
        asset=_asset(
            asset_id=asset_id, source=source, image=None,
            v2_registration=False, kind="video",
        ),
    )

    preview = SourceExplorerPreviewService(repository).preview(
        project_id=project_id, registered_asset_id=asset_id, frame_index=1,
    )

    assert preview["source"].items() >= {
        "kind": "video", "frame_index": 1, "frame_count": 3,
        "width_px": 32, "height_px": 24,
    }.items()


def test_centered_correction_window_keeps_fixed_width_at_video_edges_and_right_biases_even_width(tmp_path):
    project_id, asset_id = uuid4(), uuid4()
    path = write_tiny_mjpeg_video(tmp_path / "window.avi", frame_count=5)
    repository = _PreviewRepository(
        project_id=str(project_id),
        asset=_asset(
            asset_id=asset_id, source=path, image=None,
            v2_registration=False, kind="video",
        ),
    )
    service = SourceExplorerPreviewService(repository)

    def indices(frame_index: int, window_size: int) -> list[int]:
        current = service.resolve(
            project_id=project_id,
            registered_asset_id=asset_id,
            frame_index=frame_index,
        )
        return [
            item.frame_index
            for item in service.centered_window(current, window_size=window_size)
        ]

    assert indices(0, 5) == [0, 1, 2, 3, 4]
    assert indices(4, 5) == [0, 1, 2, 3, 4]
    assert indices(2, 3) == [1, 2, 3]
    assert indices(2, 2) == [2, 3]
    assert indices(0, 2) == [0, 1]
    assert indices(4, 2) == [3, 4]

    current = service.resolve(
        project_id=project_id, registered_asset_id=asset_id, frame_index=0,
    )
    with pytest.raises(SourceExplorerPreviewError, match="fewer than the requested correction window"):
        service.centered_window(current, window_size=6)

    current = service.resolve(
        project_id=project_id, registered_asset_id=asset_id, frame_index=2,
    )
    neighbors = [item for item in service.centered_window(current, window_size=3) if item.frame_index != 2]
    decoded = list(service.decode_many(neighbors))
    assert [index for index, _ in decoded] == [1, 3]
    assert all(value[0].shape[:2] == (24, 32) for _, value in decoded)


def test_source_preview_reads_an_unprocessed_registered_image_sequence(tmp_path):
    project_id, asset_id = uuid4(), uuid4()
    source = tmp_path / "registered-sequence"
    source.mkdir()
    first = np.full((3, 4), 8, dtype=np.uint8)
    second = np.full((3, 4), 26, dtype=np.uint8)
    assert cv2.imwrite(str(source / "000.png"), first)
    assert cv2.imwrite(str(source / "001.png"), second)
    repository = _PreviewRepository(
        project_id=str(project_id),
        asset=_asset(
            asset_id=asset_id, source=source, image=None,
            v2_registration=False, kind="image_sequence",
        ),
    )

    preview = SourceExplorerPreviewService(repository).preview(
        project_id=project_id, registered_asset_id=asset_id, frame_index=1,
    )

    assert preview["source"].items() >= {
        "kind": "image_sequence", "frame_index": 1, "frame_count": 2,
        "width_px": 4, "height_px": 3,
    }.items()
    payload = base64.b64decode(preview["data_url"].removeprefix("data:image/png;base64,"))
    decoded = cv2.imdecode(np.frombuffer(payload, dtype=np.uint8), cv2.IMREAD_UNCHANGED)
    assert np.array_equal(decoded, second)


def test_source_preview_preserves_uint16_dtype_and_refuses_implicit_float_conversion(tmp_path):
    project_id, asset_id = uuid4(), uuid4()
    image = np.array([[0, 1024], [65535, 4096]], dtype=np.uint16)
    source = tmp_path / "source-16.png"
    assert cv2.imwrite(str(source), image)
    repository = _PreviewRepository(
        project_id=str(project_id), asset=_asset(asset_id=asset_id, source=source, image=image),
    )

    preview = SourceExplorerPreviewService(repository).preview(
        project_id=project_id, registered_asset_id=asset_id,
    )
    assert preview["source"]["dtype"] == "uint16"
    payload = base64.b64decode(preview["data_url"].removeprefix("data:image/png;base64,"))
    decoded = cv2.imdecode(np.frombuffer(payload, dtype=np.uint8), cv2.IMREAD_UNCHANGED)
    assert decoded.dtype == np.uint16
    assert np.array_equal(decoded, image)

    with pytest.raises(SourceExplorerPreviewError, match="uint8 or uint16"):
        SourceExplorerPreviewService._encode_display_png(np.ones((2, 2), dtype=np.float32))


def test_source_preview_route_is_project_scoped_and_has_no_advanced_options(tmp_path, monkeypatch):
    project_id, asset_id, source, image = _registered_image(tmp_path)
    repository = _PreviewRepository(project_id=str(project_id), asset=_asset(asset_id=asset_id, source=source, image=image))
    monkeypatch.setattr(
        v2_explorer, "require_project_read", lambda _request: SimpleNamespace(project_id=str(project_id)),
    )
    app = FastAPI()
    app.state.context = SimpleNamespace(repository=repository)
    app.include_router(v2_explorer.router, prefix="/v2")
    client = TestClient(app)

    response = client.post("/v2/explorer/source-preview", json={"registered_asset_id": str(asset_id)})
    assert response.status_code == 200, response.text
    assert response.json()["preview_capabilities"] == {"raw": True, "advanced": True}
    assert client.post("/v2/explorer/source-preview", json={
        "registered_asset_id": str(asset_id), "options": {"threshold": 12},
    }).status_code == 422
    assert client.post("/v2/explorer/source-preview", json={"registered_asset_id": str(uuid4())}).status_code == 404


def test_source_thumbnail_is_resampled_in_bounded_child_and_revision_cached(tmp_path, monkeypatch):
    image = np.arange(80 * 120, dtype=np.uint16).reshape(80, 120)
    source = tmp_path / "large-source.png"
    assert cv2.imwrite(str(source), image)
    project_id, asset_id = uuid4(), uuid4()
    repository = _PreviewRepository(
        project_id=str(project_id),
        asset=_asset(asset_id=asset_id, source=source, image=image),
    )
    monkeypatch.setattr(
        v2_explorer, "require_project_read", lambda _request: SimpleNamespace(project_id=str(project_id)),
    )
    starts = []
    original_start = v2_explorer.ExplorerProcessingPreviewService.start

    def tracked_start(self, *args, **kwargs):
        starts.append(kwargs)
        return original_start(self, *args, **kwargs)

    monkeypatch.setattr(v2_explorer.ExplorerProcessingPreviewService, "start", tracked_start)
    app = FastAPI()
    app.state.context = SimpleNamespace(repository=repository)
    app.include_router(v2_explorer.router, prefix="/v2")
    client = TestClient(app)
    body = {"registered_asset_id": str(asset_id), "frame_index": 0, "max_edge": 48}

    first = client.post("/v2/explorer/source-preview", json=body)
    second = client.post("/v2/explorer/source-preview", json=body)

    assert first.status_code == 200, first.text
    assert second.status_code == 200, second.text
    payload = first.json()
    assert payload["source"].items() >= {"width_px": 120, "height_px": 80, "dtype": "uint16"}.items()
    assert payload["preview_capabilities"].items() >= {
        "display_resampled": True, "display_max_edge": 48,
        "rendered_width_px": 48, "rendered_height_px": 32,
    }.items()
    rendered = cv2.imdecode(
        np.frombuffer(base64.b64decode(payload["data_url"].split(",", 1)[1]), dtype=np.uint8),
        cv2.IMREAD_UNCHANGED,
    )
    assert rendered is not None and rendered.shape == (32, 48) and rendered.dtype == np.uint16
    assert len(payload["source_array_hash"]) == 64
    assert payload["source_revision"]["registered_asset_id"] == str(asset_id)
    assert len(starts) == 1
    assert starts[0]["render_max_edge"] == 48


def test_source_snapshot_detects_same_size_replacement_and_acquisition_changes(tmp_path):
    project_id, asset_id, path, image = _registered_image(tmp_path)
    repository = _PreviewRepository(
        project_id=str(project_id), asset=_asset(asset_id=asset_id, source=path, image=image),
    )
    service = SourceExplorerPreviewService(repository)
    source = service.resolve(project_id=project_id, registered_asset_id=asset_id)
    before = service.source_snapshot(source)
    # Bytes need not be decodable to demonstrate that size is not identity.
    replacement = path.with_suffix('.replacement')
    replacement.write_bytes(bytes([0]) * path.stat().st_size)
    replacement.replace(path)
    after = service.source_snapshot(source)
    assert before['stat']['size'] == after['stat']['size']
    assert before['stat'] != after['stat']
    assert before['registered_checksum'] == after['registered_checksum']
    repository.asset['metadata']['source_foreground_polarity'] = 'bright'
    reauthorized = service.resolve(project_id=project_id, registered_asset_id=asset_id)
    assert service.source_snapshot(reauthorized)['source_foreground_polarity'] == 'bright'


def test_source_snapshot_identifies_exact_sequence_member_and_changed_order(tmp_path):
    from Pelagia.services.source_explorer_preview import ResolvedExplorerSource
    root = tmp_path / 'sequence'
    root.mkdir()
    assert cv2.imwrite(str(root / 'b.png'), np.zeros((2, 3), dtype=np.uint8))
    assert cv2.imwrite(str(root / 'c.png'), np.ones((2, 3), dtype=np.uint8))
    source = ResolvedExplorerSource(
        path=root,
        asset={'id': uuid4(), 'kind': 'image_sequence', 'checksum': 'sequence-v1',
               'size_bytes': 0, 'metadata': {}},
        frame_index=1,
    )
    before = SourceExplorerPreviewService.source_snapshot(source)
    assert before['selected_member'] == 'c.png'
    assert cv2.imwrite(str(root / 'a.png'), np.full((2, 3), 2, dtype=np.uint8))
    after = SourceExplorerPreviewService.source_snapshot(source)
    assert after['selected_member'] == 'b.png'
    assert after != before
