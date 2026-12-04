import cv2
import numpy as np
import pytest

from Pelagia.processing.frame_model import FrameData
from Pelagia.processing.frame_preprocess import (
    preprocess_frame_for_segmentation,
    preprocess_frame_in_memory,
)


def _frame(data=None, *, source_path="/does/not/exist"):
    return FrameData(source_path, "frame.png", 1, data=data)


def test_in_memory_preprocessor_rejects_unloaded_frame_without_reading(monkeypatch):
    frame = _frame()

    def fail_read():
        raise AssertionError("the in-memory kernel must not load source files")

    monkeypatch.setattr(frame, "read", fail_read)
    with pytest.raises(ValueError, match="no image data"):
        preprocess_frame_in_memory(frame)


def test_legacy_preprocessor_loads_and_caches_unloaded_frame(tmp_path):
    source = np.array([[0, 10], [20, 30]], dtype=np.uint8)
    assert cv2.imwrite(str(tmp_path / "frame.png"), source)
    frame = _frame(source_path=str(tmp_path))

    result = preprocess_frame_for_segmentation(frame)

    np.testing.assert_array_equal(frame.data, source)
    np.testing.assert_array_equal(result.data, 255 - source)
    assert frame.is_loaded()


def test_segmentation_kernel_is_codec_free_and_legacy_wrapper_preserves_pixels(monkeypatch):
    from Pelagia.processing.detection_candidate import segment_frame, segment_frame_in_memory
    from Pelagia.processing.frame_codec import decode_array_payload
    import Pelagia.processing.detection_io as detection_io
    import Pelagia.processing.detection_recording as recording

    source = np.zeros((12, 16), dtype=np.uint8)
    source[3:8, 4:11] = 180
    frame = _frame(source.copy())
    frame.metadata.update(frame_id="frame-identity", run_id="run-identity")
    options = dict(threshold=100, apply_preprocessing=False, mask_augmentation_enabled=False,
                   roi_assembly_method="connected_components", min_area=0, min_perimeter=0,
                   min_width=0, min_height=0, padding=2, roi_encoding="png",
                   store_roi_payload_min_width=0, store_roi_payload_min_height=0,
                   store_roi_payload_min_width_plus_height=0)
    encoder = detection_io.encode_array_payload
    def no_codec(*_args, **_kwargs):
        raise AssertionError("scientific operation attempted serialization")
    monkeypatch.setattr(recording, "encode_array_payload", no_codec)
    monkeypatch.setattr(detection_io, "encode_array_payload", no_codec)
    transient = segment_frame_in_memory(frame, encode_payloads=True, **options)
    assert len(transient) == 1
    assert transient[0].roi_payload is None
    monkeypatch.setattr(detection_io, "encode_array_payload", encoder)
    persisted = segment_frame(frame, **options)
    assert len(persisted) == 1
    decoded = decode_array_payload(persisted[0].roi_payload, {"array_encoding": "png"})
    np.testing.assert_array_equal(decoded, transient[0].transient_roi)
    assert persisted[0].frame_id == "frame-identity"
    assert persisted[0].metadata["roi_storage_policy"]["selected_encoding"] == "png"
    np.testing.assert_array_equal(frame.data, source)


def test_segmentation_kernel_rejects_lazy_file_input_and_legacy_wrapper_loads(tmp_path):
    from Pelagia.processing.detection_candidate import segment_frame, segment_frame_in_memory

    source = np.zeros((12, 12), dtype=np.uint8)
    source[3:8, 3:8] = 180
    assert cv2.imwrite(str(tmp_path / "frame.png"), source)
    frame = _frame(source_path=str(tmp_path))
    frame.metadata.update(frame_id="legacy-frame", run_id="legacy-run")
    with pytest.raises(ValueError, match="already loaded"):
        segment_frame_in_memory(frame)
    records = segment_frame(frame, threshold=100, apply_preprocessing=False, encode_payloads=False)
    assert frame.is_loaded()
    np.testing.assert_array_equal(frame.data, source)
