import pytest

from Pelagia.config import (
    CoreConfig,
    FrameStorageProcessingConfig,
    ImageDataStorageConfig,
    LoggingConfig,
    ThumbhashProcessingConfig,
)


@pytest.mark.parametrize("max_dim", [0, -1, 101])
def test_thumbhash_processing_config_rejects_invalid_dimensions(max_dim):
    with pytest.raises(ValueError, match="thumbhash.max_dim"):
        ThumbhashProcessingConfig(max_dim=max_dim)


def test_image_data_storage_config_defaults_to_jpg_quality_75():
    config = ImageDataStorageConfig()
    assert config.encoding == "jpg"
    assert config.quality == 75


def test_frame_storage_processing_config_defaults_to_jpg_quality_75():
    config = FrameStorageProcessingConfig()
    assert config.image_encoding == "jpg"
    assert config.image_quality == 75


def test_image_data_storage_config_accepts_jpg():
    assert ImageDataStorageConfig(encoding="JPG").encoding == "jpg"
    assert ImageDataStorageConfig(encoding="jpeg").encoding == "jpg"


def test_image_data_storage_config_accepts_jxl():
    assert ImageDataStorageConfig(encoding="JXL").encoding == "jxl"
    assert ImageDataStorageConfig(encoding="jpeg-xl").encoding == "jxl"


def test_image_data_storage_config_accepts_jxs():
    assert ImageDataStorageConfig(encoding="JXS").encoding == "jxs"
    assert ImageDataStorageConfig(encoding="jpeg-xs").encoding == "jxs"


def test_image_data_storage_config_rejects_invalid_quality():
    with pytest.raises(ValueError):
        ImageDataStorageConfig(quality=101)


def test_image_data_storage_config_rejects_unknown_encoding():
    with pytest.raises(ValueError):
        ImageDataStorageConfig(encoding="tiff")


def test_core_config_load_applies_image_data_storage_encoding_env(monkeypatch):
    monkeypatch.setenv("PELAGIA_IMAGE_DATA_STORAGE_ENCODING", "ZSTD")
    monkeypatch.setenv("PELAGIA_IMAGE_DATA_STORAGE_QUALITY", "87")

    config = CoreConfig.load(local_config_path=None)

    assert config.image_data_storage.encoding == "zstd"
    assert config.image_data_storage.quality == 87


def test_core_config_load_applies_auth_env(monkeypatch):
    monkeypatch.setenv("PELAGIA_AUTH_ENABLED", "false")
    monkeypatch.setenv("PELAGIA_AUTH_SESSION_TTL_SECONDS", "3600")
    monkeypatch.setenv("PELAGIA_AUTH_DEV_PROJECT_KEY", "sandbox")

    config = CoreConfig.load(local_config_path=None)

    assert config.auth.enabled is False
    assert config.auth.session_ttl_seconds == 3600
    assert config.auth.dev_project_key == "sandbox"


def test_core_config_load_applies_queue_retry_env(monkeypatch):
    monkeypatch.setenv("PELAGIA_QUEUE_RETRY_BACKOFF_BASE_SECONDS", "7")
    monkeypatch.setenv("PELAGIA_QUEUE_RETRY_BACKOFF_MAX_SECONDS", "60")
    monkeypatch.setenv("PELAGIA_QUEUE_RETRY_BACKOFF_JITTER_SECONDS", "2")

    config = CoreConfig.load(local_config_path=None)

    assert config.queue.retry_backoff_base_seconds == 7
    assert config.queue.retry_backoff_max_seconds == 60
    assert config.queue.retry_backoff_jitter_seconds == 2


def test_queue_scheduling_policy_environment_override(monkeypatch):
    monkeypatch.setenv("PELAGIA_QUEUE_SCHEDULING_POLICY", "fifo")
    assert CoreConfig.load(local_config_path=None).queue.scheduling_policy == "fifo"
    monkeypatch.setenv("PELAGIA_QUEUE_SCHEDULING_POLICY", "unknown")
    with pytest.raises(ValueError, match="queue.scheduling_policy"):
        CoreConfig.load(local_config_path=None)


def test_core_config_load_applies_normalized_api_root_path(monkeypatch):
    monkeypatch.setenv("PELAGIA_API_ROOT_PATH", "pelagia-api/")

    config = CoreConfig.load(local_config_path=None)

    assert config.api.root_path == "/pelagia-api"


def test_core_config_load_applies_kvstore_backend_env(monkeypatch):
    monkeypatch.setenv("PELAGIA_KVSTORE_BACKEND", "kvstore2")
    monkeypatch.setenv("PELAGIA_KVSTORE_MAX_BLOB_BYTES", "123456")

    config = CoreConfig.load(local_config_path=None)

    assert config.kvstore.backend == "kvstore2"
    assert config.kvstore.max_blob_bytes == 123456


def test_video_ingest_thread_defaults_and_env_overrides(monkeypatch):
    defaults = CoreConfig.load(local_config_path=None, use_env=False)

    assert defaults.processing.video_ingest.opencv_threads == 1
    assert defaults.processing.video_ingest.decoder_threads == 1

    monkeypatch.setenv("PELAGIA_VIDEO_INGEST_OPENCV_THREADS", "2")
    monkeypatch.setenv("PELAGIA_VIDEO_INGEST_DECODER_THREADS", "3")
    overridden = CoreConfig.load(local_config_path=None)

    assert overridden.processing.video_ingest.opencv_threads == 2
    assert overridden.processing.video_ingest.decoder_threads == 3


def test_worker_memory_admission_threshold(monkeypatch):
    assert CoreConfig.load(local_config_path=None, use_env=False).queue.min_available_memory_fraction == 0.20

    monkeypatch.setenv("PELAGIA_QUEUE_MIN_AVAILABLE_MEMORY_FRACTION", "0.25")
    assert CoreConfig.load(local_config_path=None).queue.min_available_memory_fraction == 0.25

    monkeypatch.setenv("PELAGIA_QUEUE_MIN_AVAILABLE_MEMORY_FRACTION", "1")
    with pytest.raises(ValueError, match="min_available_memory_fraction"):
        CoreConfig.load(local_config_path=None)


def test_logging_config_defaults_to_core_file_logger():
    config = LoggingConfig()

    assert config.log_path.as_posix() == "logs"
    assert config.file_name == "pelagia.jsonl"
    assert config.level == "INFO"
    assert config.console is True


def test_core_config_loads_packaged_defaults_without_local_config():
    config = CoreConfig.load(local_config_path=None, use_env=False)

    assert config.database.schema_name == "pelagia"
    assert config.kvstore.backend == "kvstore2"
    assert config.kvstore.directory.as_posix() == "data/kvstores"
    assert config.kvstore.max_blob_bytes == 68_719_476_736
    assert config.file_browser.root_path_kvstore.as_posix() == "data/kvstores"
    assert config.file_browser.root_path_import_dir.as_posix() == "data/import"
    assert config.file_browser.allowed_root_paths == []
    assert config.file_browser.import_io_workers == 4
    assert config.image_data_storage.encoding == "jpg"
    assert config.image_data_storage.quality == 75
    assert config.auth.enabled is True
    assert config.auth.session_ttl_seconds == 604800
    assert config.auth.dev_project_key is None
    assert config.auth.bootstrap_admin_username is None
    assert config.auth.bootstrap_admin_password is None
    assert config.oracle.enabled is True
    assert config.oracle.base_url == "http://127.0.0.1:8110"
    assert config.oracle.default_mask_model == ""
    assert config.oracle.max_items_per_request == 1024
    assert config.oracle.max_payload_bytes == 32 * 1024 * 1024
    assert config.oracle.storage_read_window_items == 1024
    assert config.oracle.storage_read_request_items == 256
    assert config.oracle.storage_read_request_bytes == 32 * 1024 * 1024
    assert config.oracle.storage_read_concurrency == 4
    assert config.oracle.max_concurrent_batches == 8
    assert config.oracle.max_output_bytes_per_item == 32 * 1024 * 1024
    assert config.oracle.retry_attempts == 2
    assert config.artifacts.local_root.as_posix() == ".pelagia"
    assert config.artifacts.plugins.builtin_enabled is True
    assert config.artifacts.plugins.local_path.as_posix() == ".pelagia/plugins"
    assert config.artifacts.plugins.metadata_filename == "metadata.toml"
    assert config.processing.video_ingest.n_tile == 1
    assert config.processing.video_ingest.prefer_software_decode is True
    assert config.processing.video_ingest.opencv_threads == 1
    assert config.processing.video_ingest.decoder_threads == 1
    assert config.processing.flatfield.flatfield_correction is True
    assert config.processing.flatfield.flatfield_q == 0.5
    assert config.processing.flatfield.flatfield_axis == 0
    assert config.processing.flatfield.background_window_stride == 1
    assert config.processing.flatfield.background_window_width == 1
    assert config.processing.flatfield.flatfield_min_field_value == 25.0
    assert config.processing.flatfield.flatfield_max_field_value == 255.0
    assert config.processing.thresholding.method == "manual"
    assert config.processing.thresholding.thresholding_maximum_value == 100.0
    assert config.processing.thresholding.bounded_otsu_min_contrast == 50.0
    assert config.processing.thresholding.canny_low_threshold == 60.0
    assert config.processing.thresholding.adaptive_block_size == 31
    assert config.processing.mask_augmentation.enabled is False
    assert config.processing.mask_augmentation.steps == ["dilate"]
    assert config.processing.roi_assembly.method == "connected_components"
    assert config.processing.roi_assembly.connectivity == 8
    assert config.processing.roi_filter.min_perimeter is None
    assert config.processing.roi_filter.min_area is None
    assert config.processing.roi_recording.padding == 25
    assert config.processing.roi_recording.small_roi_encoding == "jpg"
    assert config.processing.roi_recording.large_roi_encoding == "jpg"
    assert config.processing.roi_recording.large_roi_min_pixels == 1_000
    assert config.processing.roi_recording.roi_quality == 75
    assert config.processing.roi_recording.mask_encoding == "zstd"
    assert config.processing.roi_recording.always_store_mask is True
    assert config.processing.preprocessing.apply_mask is False
    assert config.processing.preprocessing.mask_path is None
    assert config.processing.preprocessing.adaptive_background_subtraction is False
    assert config.processing.preprocessing.adaptive_background_period == 50
    assert config.processing.preprocessing.background_window_stride == 25
    assert config.processing.preprocessing.background_window_width == 25
    assert config.processing.preprocessing.background_correction is False
    assert config.processing.preprocessing.background_min_field_value == 50.0
    assert config.processing.preprocessing.background_max_field_value == 255.0
    assert config.processing.preprocessing.invert_intensity is True
    assert config.processing.preprocessing.crop_enabled is False
    assert config.processing.preprocessing.crop_x is None
    assert config.processing.preprocessing.crop_y is None
    assert config.processing.preprocessing.crop_w is None
    assert config.processing.preprocessing.crop_h is None
    assert config.processing.frame_storage.image_encoding == "jpg"
    assert config.processing.frame_storage.image_quality == 75
    assert config.processing.thumbhash.max_dim == 100
    assert config.processing.roi_refinement.max_iterations == 5
    assert config.processing.roi_refinement.expansion_pixels == 256
    assert config.processing.roi_refinement.edge_touch_margin == 2
    assert config.processing.roi_refinement.encoding is None
    assert config.processing.roi_refinement.overlap_reconciliation_enabled is True
    assert config.processing.roi_refinement.overlap_iou_threshold == 0.5
    assert config.processing.roi_refinement.overlap_containment_threshold == 0.8
    assert config.processing.roi_refinement.residual_discovery_enabled is True
    assert config.processing.roi_refinement.residual_max_iterations == 1
    assert config.processing.roi_refinement.residual_roi_assembly_method is None
    assert config.processing.roi_refinement.residual_roi_assembly_connectivity == 8
    assert config.processing.roi_refinement.residual_min_area is None
    assert config.processing.roi_refinement.residual_padding is None
    assert config.processing.roi_refinement.v2_max_growth_pixels == 32
    assert config.processing.roi_refinement.v2_threshold_step == 4
    assert config.processing.roi_refinement.v2_minimum_foreground_intensity is None
    assert config.processing.roi_refinement.v2_minimum_boundary_coverage == 0.55
    assert config.processing.roi_refinement.v2_stable_area_growth_ratio == 0.35
    assert config.processing.roi_refinement.v3_max_growth_pixels == 32
    assert config.processing.roi_refinement.v3_growth_penalty == 0.2
    assert config.processing.roi_refinement.v3_gradient_sigma is None
    assert config.logging.log_path.as_posix() == "logs"
    assert config.logging.file_name == "pelagia.jsonl"
    assert config.logging.level == "INFO"


def test_core_config_loads_explicit_toml_overrides(tmp_path):
    config_path = tmp_path / "pelagia.config.toml"
    config_path.write_text(
        """
        [database]
        schema_name = "pelagia_custom"

        [queue]
        lease_seconds = 42
        scheduling_policy = "fifo"

        [kvstore]
        backend = "kvstore2"
        root_path = "/tmp/pelagia-kv"
        max_blob_bytes = 12345

        [file_browser]
        root_path_kvstore = "/tmp/browser-kv"
        root_path_import_dir = "/tmp/raw-assets"
        allowed_root_paths = ["/tmp/shared", "/mnt/cruise"]
        import_io_workers = 6

        [image_data_storage]
        encoding = "raw"

        [artifacts]
        local_root = "/tmp/pelagia-artifacts"

        [artifacts.plugins]
        builtin_enabled = false
        local_path = "/tmp/pelagia-artifacts/plugins"
        metadata_filename = "plugin.toml"

        [processing.video_ingest]
        n_tile = 4
        prefer_software_decode = false
        opencv_threads = 2
        decoder_threads = 3

        [processing.flatfield]
        flatfield_correction = false
        flatfield_q = 0.8
        flatfield_axis = 1
        background_window_stride = 3
        background_window_width = 5
        flatfield_min_field_value = 2
        flatfield_max_field_value = 200

        [processing.thresholding]
        method = "bounded_otsu_canny"
        thresholding_maximum_value = 180
        bounded_otsu_min_contrast = 22
        canny_low_threshold = 12
        adaptive_block_size = 17

        [processing.mask_augmentation]
        steps = ["open", "fill_holes"]
        open_kernel_w = 5
        open_kernel_h = 5

        [processing.roi_assembly]
        method = "contours"
        connectivity = 4

        [processing.roi_filter]
        min_area = 5
        min_perimeter = 12.5
        min_width_plus_height = 9

        [processing.roi_recording]
        padding = 8
        small_roi_encoding = "png"
        large_roi_encoding = "jxl"
        large_roi_min_pixels = 12000
        roi_quality = 82
        store_roi_payload_min_area = 25

        [processing.preprocessing]
        apply_mask = false
        mask_path = "/tmp/mask.png"
        adaptive_background_subtraction = true
        adaptive_background_period = 12
        background_correction = true
        background_min_field_value = 3
        background_max_field_value = 220
        invert_intensity = true
        crop_enabled = true
        crop_x = 10
        crop_y = 20
        crop_w = 300
        crop_h = 400

        [processing.frame_storage]
        image_encoding = "png"

        [processing.thumbhash]
        max_dim = 64

        [processing.roi_refinement]
        max_iterations = 4
        expansion_pixels = 32
        edge_touch_margin = 2
        encoding = "png"
        overlap_reconciliation_enabled = false
        overlap_iou_threshold = 0.3
        overlap_containment_threshold = 0.7
        residual_discovery_enabled = true
        residual_max_iterations = 2
        residual_roi_assembly_method = "contours"
        residual_roi_assembly_connectivity = 4
        residual_min_area = 3
        residual_min_width = 2
        residual_min_height = 2
        residual_min_width_plus_height = 5
        residual_padding = 1
        v2_max_growth_pixels = 40
        v2_threshold_step = 3
        v2_minimum_foreground_intensity = 9.5
        v2_minimum_boundary_coverage = 0.75
        v2_stable_area_growth_ratio = 1.5
        v3_max_growth_pixels = 24
        v3_foreground_fraction = 0.3
        v3_intensity_weight = 2.5
        v3_boundary_weight = 4.0
        v3_growth_penalty = 0.1
        v3_gradient_sigma = 9.0
        v3_max_graph_pixels = 50000
        """,
        encoding="utf-8",
    )

    config = CoreConfig.load(config_path=config_path, use_env=False)

    assert config.database.schema_name == "pelagia_custom"
    assert config.database.dsn == "postgresql://postgres:postgres@localhost:5432/pelagia"
    assert config.queue.lease_seconds == 42
    assert config.queue.scheduling_policy == "fifo"
    assert config.kvstore.backend == "kvstore2"
    assert config.kvstore.root_path.as_posix() == "/tmp/pelagia-kv"
    assert config.kvstore.max_blob_bytes == 12345
    assert config.file_browser.root_path_kvstore.as_posix() == "/tmp/browser-kv"
    assert config.file_browser.root_path_import_dir.as_posix() == "/tmp/raw-assets"
    assert config.file_browser.import_io_workers == 6
    assert [path.as_posix() for path in config.file_browser.allowed_root_paths] == [
        "/tmp/shared",
        "/mnt/cruise",
    ]
    assert config.image_data_storage.encoding == "raw"
    assert config.artifacts.local_root.as_posix() == "/tmp/pelagia-artifacts"
    assert config.artifacts.plugins.builtin_enabled is False
    assert config.artifacts.plugins.local_path.as_posix() == "/tmp/pelagia-artifacts/plugins"
    assert config.artifacts.plugins.metadata_filename == "plugin.toml"
    assert config.processing.video_ingest.n_tile == 4
    assert config.processing.video_ingest.prefer_software_decode is False
    assert config.processing.video_ingest.opencv_threads == 2
    assert config.processing.video_ingest.decoder_threads == 3
    assert config.processing.flatfield.flatfield_correction is False
    assert config.processing.flatfield.flatfield_q == 0.8
    assert config.processing.flatfield.flatfield_axis == 1
    assert config.processing.flatfield.background_window_stride == 3
    assert config.processing.flatfield.background_window_width == 5
    assert config.processing.flatfield.flatfield_min_field_value == 2.0
    assert config.processing.flatfield.flatfield_max_field_value == 200.0
    assert config.processing.thresholding.method == "bounded_otsu_canny"
    assert config.processing.thresholding.thresholding_maximum_value == 180.0
    assert config.processing.thresholding.bounded_otsu_min_contrast == 22.0
    assert config.processing.thresholding.canny_low_threshold == 12.0
    assert config.processing.thresholding.adaptive_block_size == 17
    assert config.processing.mask_augmentation.steps == ["open", "fill_holes"]
    assert config.processing.mask_augmentation.open_kernel_w == 5
    assert config.processing.mask_augmentation.open_kernel_h == 5
    assert config.processing.roi_assembly.method == "contours"
    assert config.processing.roi_assembly.connectivity == 4
    assert config.processing.roi_filter.min_area == 5.0
    assert config.processing.roi_filter.min_width_plus_height == 9.0
    assert config.processing.roi_filter.min_perimeter == 12.5
    assert config.processing.roi_recording.padding == 8
    assert config.processing.roi_recording.small_roi_encoding == "png"
    assert config.processing.roi_recording.large_roi_encoding == "jxl"
    assert config.processing.roi_recording.large_roi_min_pixels == 12000
    assert config.processing.roi_recording.roi_quality == 82
    assert config.processing.roi_recording.store_roi_payload_min_area == 25.0
    assert config.processing.preprocessing.apply_mask is False
    assert config.processing.preprocessing.mask_path == "/tmp/mask.png"
    assert config.processing.preprocessing.adaptive_background_subtraction is True
    assert config.processing.preprocessing.adaptive_background_period == 12
    assert config.processing.preprocessing.background_correction is True
    assert config.processing.preprocessing.background_min_field_value == 3.0
    assert config.processing.preprocessing.background_max_field_value == 220.0
    assert config.processing.preprocessing.invert_intensity is True
    assert config.processing.preprocessing.crop_enabled is True
    assert config.processing.preprocessing.crop_x == 10
    assert config.processing.preprocessing.crop_y == 20
    assert config.processing.preprocessing.crop_w == 300
    assert config.processing.preprocessing.crop_h == 400
    assert config.processing.frame_storage.image_encoding == "png"
    assert config.processing.thumbhash.max_dim == 64
    assert config.processing.roi_refinement.max_iterations == 4
    assert config.processing.roi_refinement.expansion_pixels == 32
    assert config.processing.roi_refinement.edge_touch_margin == 2
    assert config.processing.roi_refinement.encoding == "png"
    assert config.processing.roi_refinement.overlap_reconciliation_enabled is False
    assert config.processing.roi_refinement.overlap_iou_threshold == 0.3
    assert config.processing.roi_refinement.overlap_containment_threshold == 0.7
    assert config.processing.roi_refinement.residual_discovery_enabled is True
    assert config.processing.roi_refinement.residual_max_iterations == 2
    assert config.processing.roi_refinement.residual_roi_assembly_method == "contours"
    assert config.processing.roi_refinement.residual_roi_assembly_connectivity == 4
    assert config.processing.roi_refinement.residual_min_area == 3.0
    assert config.processing.roi_refinement.residual_min_width == 2.0
    assert config.processing.roi_refinement.residual_min_height == 2.0
    assert config.processing.roi_refinement.residual_min_width_plus_height == 5.0
    assert config.processing.roi_refinement.residual_padding == 1
    assert config.processing.roi_refinement.v2_max_growth_pixels == 40
    assert config.processing.roi_refinement.v2_threshold_step == 3
    assert config.processing.roi_refinement.v2_minimum_foreground_intensity == 9.5
    assert config.processing.roi_refinement.v2_minimum_boundary_coverage == 0.75
    assert config.processing.roi_refinement.v2_stable_area_growth_ratio == 1.5
    assert config.processing.roi_refinement.v3_max_growth_pixels == 24
    assert config.processing.roi_refinement.v3_foreground_fraction == 0.3
    assert config.processing.roi_refinement.v3_intensity_weight == 2.5
    assert config.processing.roi_refinement.v3_boundary_weight == 4.0
    assert config.processing.roi_refinement.v3_growth_penalty == 0.1
    assert config.processing.roi_refinement.v3_gradient_sigma == 9.0
    assert config.processing.roi_refinement.v3_max_graph_pixels == 50000


def test_core_config_env_overrides_toml(monkeypatch, tmp_path):
    config_path = tmp_path / "pelagia.config.toml"
    config_path.write_text(
        """
        [database]
        schema_name = "pelagia_from_toml"

        [image_data_storage]
        encoding = "png"
        """,
        encoding="utf-8",
    )
    monkeypatch.setenv("PELAGIA_DATABASE_SCHEMA", "pelagia_from_env")
    monkeypatch.setenv("PELAGIA_IMAGE_DATA_STORAGE_ENCODING", "zstd")
    monkeypatch.setenv("PELAGIA_FILE_BROWSER_ROOT_PATH_KVSTORE", "/tmp/env-browser-kv")
    monkeypatch.setenv("PELAGIA_FILE_BROWSER_ROOT_PATH_IMPORT_DIR", "/tmp/env-import")
    monkeypatch.setenv("PELAGIA_FILE_BROWSER_IMPORT_IO_WORKERS", "2")
    monkeypatch.setenv("PELAGIA_FILE_BROWSER_ALLOWED_ROOT_PATHS", "/tmp/env-raw,/mnt/env-cruise")
    monkeypatch.setenv("PELAGIA_ARTIFACTS_LOCAL_ROOT", "/tmp/env-pelagia-artifacts")
    monkeypatch.setenv("PELAGIA_ARTIFACT_PLUGINS_BUILTIN_ENABLED", "false")
    monkeypatch.setenv("PELAGIA_ARTIFACT_PLUGINS_LOCAL_PATH", "/tmp/env-pelagia-artifacts/plugins")
    monkeypatch.setenv("PELAGIA_ROI_FILTER_MIN_PERIMETER", "9")
    monkeypatch.setenv("PELAGIA_VIDEO_INGEST_N_TILE", "5")
    monkeypatch.setenv("PELAGIA_VIDEO_INGEST_PREFER_SOFTWARE_DECODE", "false")
    monkeypatch.setenv("PELAGIA_VIDEO_INGEST_OPENCV_THREADS", "6")
    monkeypatch.setenv("PELAGIA_VIDEO_INGEST_DECODER_THREADS", "7")
    monkeypatch.setenv("PELAGIA_FLATFIELD_CORRECTION", "false")
    monkeypatch.setenv("PELAGIA_FLATFIELD_Q", "0.7")
    monkeypatch.setenv("PELAGIA_FLATFIELD_AXIS", "1")
    monkeypatch.setenv("PELAGIA_FLATFIELD_BACKGROUND_WINDOW_STRIDE", "7")
    monkeypatch.setenv("PELAGIA_FLATFIELD_BACKGROUND_WINDOW_WIDTH", "9")
    monkeypatch.setenv("PELAGIA_FLATFIELD_MIN_FIELD_VALUE", "4")
    monkeypatch.setenv("PELAGIA_FLATFIELD_MAX_FIELD_VALUE", "210")
    monkeypatch.setenv("PELAGIA_THRESHOLDING_METHOD", "adaptive_mean")
    monkeypatch.setenv("PELAGIA_THRESHOLDING_MAXIMUM_VALUE", "170")
    monkeypatch.setenv("PELAGIA_THRESHOLDING_CANNY_LOW_THRESHOLD", "9")
    monkeypatch.setenv("PELAGIA_THRESHOLDING_ADAPTIVE_BLOCK_SIZE", "19")
    monkeypatch.setenv("PELAGIA_PREPROCESSING_APPLY_MASK", "false")
    monkeypatch.setenv("PELAGIA_PREPROCESSING_MASK_PATH", "/tmp/env-mask.png")
    monkeypatch.setenv("PELAGIA_PREPROCESSING_ADAPTIVE_BACKGROUND_SUBTRACTION", "true")
    monkeypatch.setenv("PELAGIA_PREPROCESSING_ADAPTIVE_BACKGROUND_PERIOD", "20")
    monkeypatch.setenv("PELAGIA_PREPROCESSING_BACKGROUND_CORRECTION", "true")
    monkeypatch.setenv("PELAGIA_PREPROCESSING_BACKGROUND_MIN_FIELD_VALUE", "5")
    monkeypatch.setenv("PELAGIA_PREPROCESSING_BACKGROUND_MAX_FIELD_VALUE", "230")
    monkeypatch.setenv("PELAGIA_PREPROCESSING_INVERT_INTENSITY", "true")
    monkeypatch.setenv("PELAGIA_PREPROCESSING_CROP_ENABLED", "true")
    monkeypatch.setenv("PELAGIA_PREPROCESSING_CROP_X", "1")
    monkeypatch.setenv("PELAGIA_PREPROCESSING_CROP_Y", "2")
    monkeypatch.setenv("PELAGIA_PREPROCESSING_CROP_W", "3")
    monkeypatch.setenv("PELAGIA_PREPROCESSING_CROP_H", "4")
    monkeypatch.setenv("PELAGIA_FRAME_STORAGE_IMAGE_ENCODING", "raw")
    monkeypatch.setenv("PELAGIA_LOG_PATH", "/tmp/env-pelagia-logs")
    monkeypatch.setenv("PELAGIA_LOG_LEVEL", "warning")
    monkeypatch.setenv("PELAGIA_LOG_CONSOLE", "false")
    monkeypatch.setenv("PELAGIA_ORACLE_BASE_URL", "http://oracle.internal:8100/")
    monkeypatch.setenv("PELAGIA_ORACLE_DEFAULT_MASK_MODEL", "refiner-production")

    config = CoreConfig.load(config_path=config_path)

    assert config.database.schema_name == "pelagia_from_env"
    assert config.image_data_storage.encoding == "zstd"
    assert config.file_browser.root_path_kvstore.as_posix() == "/tmp/env-browser-kv"
    assert config.file_browser.root_path_import_dir.as_posix() == "/tmp/env-import"
    assert config.file_browser.import_io_workers == 2
    assert [path.as_posix() for path in config.file_browser.allowed_root_paths] == [
        "/tmp/env-raw",
        "/mnt/env-cruise",
    ]
    assert config.artifacts.local_root.as_posix() == "/tmp/env-pelagia-artifacts"
    assert config.artifacts.plugins.builtin_enabled is False
    assert config.artifacts.plugins.local_path.as_posix() == "/tmp/env-pelagia-artifacts/plugins"
    assert config.processing.roi_filter.min_perimeter == 9.0
    assert config.processing.video_ingest.n_tile == 5
    assert config.processing.video_ingest.prefer_software_decode is False
    assert config.processing.video_ingest.opencv_threads == 6
    assert config.processing.video_ingest.decoder_threads == 7
    assert config.processing.flatfield.flatfield_correction is False
    assert config.processing.flatfield.flatfield_q == 0.7
    assert config.processing.flatfield.flatfield_axis == 1
    assert config.processing.flatfield.background_window_stride == 7
    assert config.processing.flatfield.background_window_width == 9
    assert config.processing.flatfield.flatfield_min_field_value == 4.0
    assert config.processing.flatfield.flatfield_max_field_value == 210.0
    assert config.processing.thresholding.method == "adaptive_mean"
    assert config.processing.thresholding.thresholding_maximum_value == 170.0
    assert config.processing.thresholding.canny_low_threshold == 9.0
    assert config.processing.thresholding.adaptive_block_size == 19
    assert config.processing.preprocessing.apply_mask is False
    assert config.processing.preprocessing.mask_path == "/tmp/env-mask.png"
    assert config.processing.preprocessing.adaptive_background_subtraction is True
    assert config.processing.preprocessing.adaptive_background_period == 20
    assert config.processing.preprocessing.background_correction is True
    assert config.processing.preprocessing.background_min_field_value == 5.0
    assert config.processing.preprocessing.background_max_field_value == 230.0
    assert config.processing.preprocessing.invert_intensity is True
    assert config.processing.preprocessing.crop_enabled is True
    assert config.processing.preprocessing.crop_x == 1
    assert config.processing.preprocessing.crop_y == 2
    assert config.processing.preprocessing.crop_w == 3
    assert config.processing.preprocessing.crop_h == 4
    assert config.processing.frame_storage.image_encoding == "raw"
    assert config.logging.log_path.as_posix() == "/tmp/env-pelagia-logs"
    assert config.logging.level == "WARNING"
    assert config.logging.console is False
    assert config.oracle.base_url == "http://oracle.internal:8100"
    assert config.oracle.default_mask_model == "refiner-production"


def test_core_config_uses_pelagia_config_env(monkeypatch, tmp_path):
    config_path = tmp_path / "config.toml"
    config_path.write_text(
        """
        [api]
        port = 9001

        [logging]
        log_path = "/tmp/pelagia-logs"
        level = "debug"
        console = false
        """,
        encoding="utf-8",
    )
    monkeypatch.setenv("PELAGIA_CONFIG", str(config_path))

    config = CoreConfig.load(use_env=False)

    assert config.api.port == 9001
    assert config.logging.log_path.as_posix() == "/tmp/pelagia-logs"
    assert config.logging.level == "DEBUG"
    assert config.logging.console is False


def test_core_config_rejects_roi_codec_outside_deployment_allowlist(tmp_path):
    config_path = tmp_path / "config.toml"
    config_path.write_text(
        """
        [image_data_storage]
        encoding = "zstd"
        allowed_encodings = ["zstd"]
        """,
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="ROI storage codecs must be included"):
        CoreConfig.load(config_path=config_path, use_env=False)


def test_logging_retention_settings_and_positive_bounds(tmp_path, monkeypatch):
    config_path = tmp_path / "config.toml"
    config_path.write_text(
        "[logging]\nhigh_frequency_retention_days = 5\ncleanup_batch_size = 25\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("PELAGIA_LOG_IMPORTANT_RETENTION_DAYS", "730")
    config = CoreConfig.load(config_path=config_path)
    assert config.logging.high_frequency_retention_days == 5
    assert config.logging.cleanup_batch_size == 25
    assert config.logging.important_log_retention_days == 730

    config_path.write_text("[logging]\ncleanup_interval_seconds = 0\n", encoding="utf-8")
    with pytest.raises(ValueError, match="logging.cleanup_interval_seconds must be positive"):
        CoreConfig.load(config_path=config_path, use_env=False)


def test_logging_rotation_settings_load_from_toml_and_env(tmp_path, monkeypatch):
    config_path = tmp_path / "config.toml"
    config_path.write_text(
        "[logging]\ncompression_level = 5\nrotation_interval_seconds = 3600\nmax_total_bytes = 99999\n",
        encoding="utf-8",
    )
    config = CoreConfig.load(config_path=config_path, use_env=False)
    assert config.logging.compression_level == 5
    assert config.logging.rotation_interval_seconds == 3600
    assert config.logging.max_total_bytes == 99999
    monkeypatch.setenv("PELAGIA_LOG_COMPRESSION_LEVEL", "1")
    monkeypatch.setenv("PELAGIA_LOG_ROTATION_INTERVAL_SECONDS", "600")
    monkeypatch.setenv("PELAGIA_LOG_MAX_TOTAL_BYTES", "100000")
    config = CoreConfig.load(config_path=config_path)
    assert config.logging.compression_level == 1
    assert config.logging.rotation_interval_seconds == 600
    assert config.logging.max_total_bytes == 100000


@pytest.mark.parametrize("kwargs", [
    {"max_bytes": 0}, {"backup_count": 0}, {"rotation_interval_seconds": 0},
    {"max_total_bytes": 0}, {"compression_level": 23}, {"file_name": "../output.jsonl"},
])
def test_logging_rejects_unsafe_rotation_configuration(kwargs):
    with pytest.raises(ValueError, match="logging\\."):
        LoggingConfig(**kwargs)


def test_optional_ml_backlog_capacity_configuration(monkeypatch, tmp_path):
    assert CoreConfig.load(local_config_path=None, use_env=False).oracle.max_pending_observations == 0
    local = tmp_path / 'ml-capacity.toml'
    local.write_text('[oracle]\nmax_pending_observations = 12000\n')
    assert CoreConfig.load(local_config_path=local, use_env=False).oracle.max_pending_observations == 12000
    monkeypatch.setenv('PELAGIA_ORACLE_MAX_PENDING_OBSERVATIONS', '25000')
    assert CoreConfig.load(local_config_path=local).oracle.max_pending_observations == 25000
    monkeypatch.setenv('PELAGIA_ORACLE_MAX_PENDING_OBSERVATIONS', '-1')
    with pytest.raises(ValueError, match='max_pending_observations'):
        CoreConfig.load(local_config_path=None)


def test_ml_checkpoint_claim_configuration(monkeypatch):
    config = CoreConfig.load(local_config_path=None, use_env=False).oracle
    assert config.max_checkpoints_per_ml_claim == 0
    assert config.max_rois_per_ml_claim == 8192
    monkeypatch.setenv("PELAGIA_ORACLE_MAX_ROIS_PER_ML_CLAIM", "4096")
    assert CoreConfig.load(local_config_path=None).oracle.max_rois_per_ml_claim == 4096
    monkeypatch.setenv("PELAGIA_ORACLE_MAX_CHECKPOINTS_PER_ML_CLAIM", "128")
    assert CoreConfig.load(local_config_path=None).oracle.max_checkpoints_per_ml_claim == 128
    monkeypatch.setenv("PELAGIA_ORACLE_MAX_CHECKPOINTS_PER_ML_CLAIM", "257")
    with pytest.raises(ValueError, match="max_checkpoints_per_ml_claim"):
        CoreConfig.load(local_config_path=None)
    monkeypatch.setenv("PELAGIA_ORACLE_MAX_CHECKPOINTS_PER_ML_CLAIM", "0")
    monkeypatch.setenv("PELAGIA_ORACLE_MAX_ROIS_PER_ML_CLAIM", "0")
    with pytest.raises(ValueError, match="max_rois_per_ml_claim"):
        CoreConfig.load(local_config_path=None)


def test_oracle_packed_classification_responses_configuration(monkeypatch, tmp_path):
    assert CoreConfig.load(local_config_path=None, use_env=False).oracle.packed_classification_responses
    config_path = tmp_path / "oracle.toml"
    config_path.write_text("[oracle]\npacked_classification_responses = false\n", encoding="utf-8")
    assert not CoreConfig.load(local_config_path=config_path, use_env=False).oracle.packed_classification_responses
    monkeypatch.setenv("PELAGIA_ORACLE_PACKED_CLASSIFICATION_RESPONSES", "true")
    assert CoreConfig.load(local_config_path=config_path).oracle.packed_classification_responses


def test_core_config_reads_dedicated_project_storage(tmp_path):
    project_id = "a1234567-89ab-4cde-8f01-23456789abcd"
    config_path = tmp_path / "pelagia.toml"
    content = f'[project_storage."{project_id}"]\nendpoint = "http://127.0.0.1:7791"\n'
    config_path.write_text(content, encoding="utf-8")
    config = CoreConfig.load(config_path=config_path, use_env=False)
    assert config.project_storage[project_id].endpoint == "http://127.0.0.1:7791"
    config_path.write_text(content.replace(":7791", ":7788"), encoding="utf-8")
    with pytest.raises(ValueError, match="distinct"):
        CoreConfig.load(config_path=config_path, use_env=False)
