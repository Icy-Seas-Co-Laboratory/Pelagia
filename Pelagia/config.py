from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from importlib.resources import files
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit
from uuid import UUID

from .processing.codec_registry import STORAGE_ENCODINGS, normalize_image_encoding

try:
    import tomllib
except ImportError:  # pragma: no cover - Python 3.10 fallback
    try:
        import tomli as tomllib
    except ImportError:
        tomllib = None


ImageDataStorageEncoding = Literal["png", "jpg", "jxl", "jxs", "raw", "zstd"]
IMAGE_DATA_STORAGE_ENCODINGS = set(STORAGE_ENCODINGS)
_TOML_NULL_SENTINEL = "__PELAGIA_TOML_NULL__"
DEFAULT_KVSTORE_DIRECTORY = Path("./data/kvstores")


def _normalize_image_data_storage_encoding(value: object) -> str:
    try:
        return normalize_image_encoding(value)
    except ValueError:
        return str(value).strip().lower().replace("-", "_")


@dataclass(slots=True)
class DatabaseConfig:
    """PostgreSQL connection settings for the catalog and queue."""

    dsn: str = "postgresql://postgres:postgres@localhost:5432/pelagia"
    schema_name: str = "pelagia"
    connect_timeout_s: int = 5
    statement_timeout_ms: int = 30_000
    pool_min_size: int = 0
    pool_max_size: int = 4
    pool_timeout_s: float = 10.0


@dataclass(slots=True)
class QueueConfig:
    """Worker queue leasing and retry settings."""

    default_priority: int = 100
    max_attempts: int = 3
    max_claim_count: int = 1
    lease_seconds: int = 300
    heartbeat_interval_seconds: int = 30
    # Workers do not claim new jobs below this available-memory fraction.
    min_available_memory_fraction: float = 0.20
    # Retry delays are calculated from the claimed-attempt number and capped.
    retry_backoff_base_seconds: int = 15
    retry_backoff_max_seconds: int = 900
    retry_backoff_jitter_seconds: int = 5
    scheduling_policy: str = "round_robin"

    def __post_init__(self) -> None:
        if self.scheduling_policy not in {"round_robin", "fifo"}:
            raise ValueError("queue.scheduling_policy must be round_robin or fifo")
        if not 0 <= self.min_available_memory_fraction < 1:
            raise ValueError("queue.min_available_memory_fraction must be between 0 and 1 (exclusive)")


@dataclass(slots=True)
class KVStoreConfig:
    """Large blob store settings."""

    backend: str = "kvstore"
    directory: Path = DEFAULT_KVSTORE_DIRECTORY
    hash_algorithm: str = "sha256"
    prefix_length: int = 3
    max_db_bytes: int = 4 * 1024 * 1024 * 1024
    max_rows: int = 1_000_000
    max_blob_bytes: int = 64 * 1024 * 1024

    def __post_init__(self) -> None:
        self.backend = str(self.backend).lower()
        aliases = {
            "legacy": "kvstore",
            "kvstore1": "kvstore",
            "v1": "kvstore",
            "v2": "kvstore2",
        }
        self.backend = aliases.get(self.backend, self.backend)
        if self.backend not in {"kvstore", "kvstore2"}:
            raise ValueError("kvstore backend must be one of: kvstore, kvstore2.")

    @property
    def root_path(self) -> Path:
        """Compatibility alias for the directory containing named KVStores."""
        return self.directory

    @root_path.setter
    def root_path(self, value: Path) -> None:
        self.directory = Path(value)


@dataclass(slots=True)
class SkerryKVConfig:
    """Connection settings for one SkerryKV object service."""

    endpoint: str = "http://127.0.0.1:7788"
    token: str | None = None
    timeout_seconds: float = 30.0

    def __post_init__(self) -> None:
        self.endpoint = str(self.endpoint).strip().rstrip("/")
        if not self.endpoint.startswith(("http://", "https://")):
            raise ValueError("SkerryKV endpoint must be an http(s) URL.")
        self.token = None if self.token in {None, ""} else str(self.token)
        self.timeout_seconds = float(self.timeout_seconds)
        if self.timeout_seconds <= 0:
            raise ValueError("SkerryKV timeout_seconds must be positive.")


@dataclass(slots=True)
class FileBrowserConfig:
    """Server-side roots exposed to the file selection API."""

    root_path_kvstore: Path = Path("./data/kvstore")
    root_path_import_dir: Path = Path("./data/import")
    allowed_root_paths: list[Path] = field(default_factory=list)
    import_io_workers: int = 4

    def __post_init__(self) -> None:
        if not 1 <= self.import_io_workers <= 32:
            raise ValueError("file_browser.import_io_workers must be between 1 and 32.")


@dataclass(slots=True)
class ImageDataStorageConfig:
    """Frame image payload storage settings."""

    encoding: ImageDataStorageEncoding = "jpg"
    quality: int = 75
    allowed_encodings: list[str] = field(
        default_factory=lambda: ["zstd", "png", "jpg", "jxl", "jxs", "raw"]
    )

    def __post_init__(self) -> None:
        self.encoding = _normalize_image_data_storage_encoding(self.encoding)
        if self.encoding not in IMAGE_DATA_STORAGE_ENCODINGS:
            raise ValueError(
                "image data storage encoding must be one of: png, jpg, jxl, jxs, raw, zstd."
            )
        self.quality = int(self.quality)
        if self.quality < 0 or self.quality > 100:
            raise ValueError("image data storage quality must be between 0 and 100.")
        self.allowed_encodings = list(
            dict.fromkeys(_normalize_image_data_storage_encoding(value) for value in self.allowed_encodings)
        )
        invalid = set(self.allowed_encodings) - IMAGE_DATA_STORAGE_ENCODINGS
        if invalid:
            raise ValueError(f"unsupported allowed image encodings: {', '.join(sorted(invalid))}.")
        if not self.allowed_encodings:
            raise ValueError("image data storage allowed_encodings cannot be empty.")
        if self.encoding not in self.allowed_encodings:
            raise ValueError("image data storage encoding must be included in allowed_encodings.")


@dataclass(slots=True)
class APIConfig:
    """HTTP API settings."""

    host: str = "127.0.0.1"
    port: int = 8000
    root_path: str = ""
    cors_allow_origin_regex: str = (
        r"https?://("
        r"localhost|127\.0\.0\.1|\[::1\]|"
        r"10(?:\.\d{1,3}){3}|"
        r"100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7])(?:\.\d{1,3}){2}|"
        r"192\.168(?:\.\d{1,3}){2}|"
        r"172\.(?:1[6-9]|2\d|3[01])(?:\.\d{1,3}){2}"
        r")(?::\d+)?"
    )

    def __post_init__(self) -> None:
        value = str(self.root_path).strip()
        self.root_path = "" if value in {"", "/"} else f"/{value.strip('/')}"


@dataclass(slots=True)
class AdministrationConfig:
    """Trusted, host-local administration state and process-start policy."""

    state_directory: Path = Path("./.pelagia/administration")
    worker_control_enabled: bool = False
    worker_limit: int = 16
    ml_worker_limit: int = 1

    def __post_init__(self) -> None:
        if not 1 <= self.worker_limit <= 256:
            raise ValueError("administration.worker_limit must be 1 through 256")
        if not 0 <= self.ml_worker_limit <= self.worker_limit:
            raise ValueError("administration.ml_worker_limit must be between 0 and worker_limit")


@dataclass(slots=True)
class OracleConfig:
    """Connection and batching policy for Oracle Builder inference."""

    enabled: bool = True
    base_url: str = "http://127.0.0.1:8110"
    default_mask_model: str = ""
    default_classification_model: str = ""
    api_token: str | None = field(default=None, repr=False)
    connect_timeout_seconds: float = 5.0
    read_timeout_seconds: float = 120.0
    max_items_per_request: int = 1024
    max_payload_bytes: int = 32 * 1024 * 1024
    # Reading and decoding ROI payloads is deliberately governed separately
    # from the wire request limit.  Small transport batches must not turn into
    # equally-small SkerryKV reads.
    storage_read_window_items: int = 1024
    storage_read_request_items: int = 256
    storage_read_request_bytes: int = 32 * 1024 * 1024
    storage_read_concurrency: int = 4
    # This caps aggregate resident credits reported by Oracle, not GPU workers.
    max_concurrent_batches: int = 8
    max_output_bytes_per_item: int = 32 * 1024 * 1024
    packed_classification_responses: bool = True
    retry_attempts: int = 2
    recovery_poll_seconds: float = 30.0
    max_pending_observations: int = 0
    max_rois_per_ml_claim: int = 8192
    max_checkpoints_per_ml_claim: int = 0

    def __post_init__(self) -> None:
        if self.max_pending_observations < 0:
            raise ValueError("oracle.max_pending_observations must be non-negative.")
        if self.max_rois_per_ml_claim < 1:
            raise ValueError("oracle.max_rois_per_ml_claim must be positive.")
        if not 0 <= self.max_checkpoints_per_ml_claim <= 256:
            raise ValueError("oracle.max_checkpoints_per_ml_claim must be 0 through 256.")
        if self.storage_read_window_items < 1:
            raise ValueError("oracle.storage_read_window_items must be positive.")
        if self.storage_read_request_items < 1:
            raise ValueError("oracle.storage_read_request_items must be positive.")
        if self.storage_read_request_bytes < 1:
            raise ValueError("oracle.storage_read_request_bytes must be positive.")
        if not 1 <= self.storage_read_concurrency <= 4:
            raise ValueError("oracle.storage_read_concurrency must be 1 through 4.")
        if self.max_concurrent_batches < 1:
            raise ValueError("oracle.max_concurrent_batches must be positive.")


@dataclass(slots=True)
class AuthConfig:
    """Authentication and dev bootstrap settings."""

    enabled: bool = True
    session_ttl_seconds: int = 7 * 24 * 60 * 60
    dev_project_key: str | None = None
    bootstrap_admin_username: str | None = None
    bootstrap_admin_password: str | None = None
    bootstrap_admin_display_name: str | None = None


@dataclass(slots=True)
class LoggingConfig:
    """Structured output rotation, compression, and retention settings."""

    log_path: Path = Path("./logs")
    file_name: str = "pelagia.jsonl"
    level: str = "INFO"
    console: bool = True
    max_bytes: int = 10 * 1024 * 1024
    backup_count: int = 10
    compression_level: int = 3
    rotation_interval_seconds: int = 86400
    max_total_bytes: int = 1024 * 1024 * 1024
    high_frequency_retention_days: int = 7
    job_event_retention_days: int = 90
    routine_log_retention_days: int = 90
    important_log_retention_days: int = 365
    cleanup_interval_seconds: int = 300
    cleanup_batch_size: int = 50000

    def __post_init__(self) -> None:
        for name in (
            "max_bytes", "backup_count", "rotation_interval_seconds", "max_total_bytes",
            "high_frequency_retention_days", "job_event_retention_days",
            "routine_log_retention_days", "important_log_retention_days",
            "cleanup_interval_seconds", "cleanup_batch_size",
        ):
            if getattr(self, name) < 1:
                raise ValueError(f"logging.{name} must be positive.")
        if not -131072 <= self.compression_level <= 22:
            raise ValueError("logging.compression_level must be between -131072 and 22.")
        if not self.file_name or Path(self.file_name).name != self.file_name or self.file_name in {".", ".."}:
            raise ValueError("logging.file_name must be a file name without directories.")


@dataclass(slots=True)
class ArtifactPluginsConfig:
    """Plugin artifact discovery settings."""

    builtin_enabled: bool = True
    local_path: Path = Path("./.pelagia/plugins")
    metadata_filename: str = "metadata.toml"


@dataclass(slots=True)
class ArtifactsConfig:
    """Packaged and local non-ML artifact locations."""

    local_root: Path = Path("./.pelagia")
    project_archive_root: Path | None = None
    plugins: ArtifactPluginsConfig = field(default_factory=ArtifactPluginsConfig)


@dataclass(slots=True)
class MaskAugmentationProcessingConfig:
    """Default binary-mask augmentation parameters."""

    enabled: bool = True
    steps: list[str] = field(default_factory=lambda: ["dilate"])
    dilate_kernel_w: int = 3
    dilate_kernel_h: int = 3
    dilate_iterations: int = 1
    erode_kernel_w: int = 3
    erode_kernel_h: int = 3
    erode_iterations: int = 1
    open_kernel_w: int = 3
    open_kernel_h: int = 3
    open_iterations: int = 1
    close_kernel_w: int = 3
    close_kernel_h: int = 3
    close_iterations: int = 1
    fill_holes: bool = False
    remove_small_components: bool = False
    min_component_area: float = 1.0
    clear_border: bool = False


@dataclass(slots=True)
class RoiAssemblyProcessingConfig:
    """Default candidate ROI assembly parameters."""

    method: str = "connected_components"
    connectivity: int = 8


@dataclass(slots=True)
class RoiFilterProcessingConfig:
    """Default candidate ROI filtering parameters."""

    min_area: float | None = None
    max_area: float | None = None
    min_perimeter: float | None = None
    max_perimeter: float | None = None
    min_width: float | None = None
    max_width: float | None = None
    min_height: float | None = None
    max_height: float | None = None
    min_width_plus_height: float | None = None
    max_width_plus_height: float | None = None


@dataclass(slots=True)
class RoiRecordingProcessingConfig:
    """Default candidate ROI recording parameters."""

    padding: int = 25
    small_roi_encoding: str = "jpg"
    large_roi_encoding: str = "jpg"
    large_roi_min_pixels: int = 1_000
    roi_quality: int = 75
    mask_encoding: str = "zstd"
    always_store_mask: bool = True
    store_roi_payload_min_area: float | None = None
    store_roi_payload_min_width: float | None = None
    store_roi_payload_min_height: float | None = None
    store_roi_payload_min_width_plus_height: float | None = None

    def __post_init__(self) -> None:
        self.small_roi_encoding = _normalize_image_data_storage_encoding(self.small_roi_encoding)
        self.large_roi_encoding = _normalize_image_data_storage_encoding(self.large_roi_encoding)
        self.mask_encoding = _normalize_image_data_storage_encoding(self.mask_encoding)
        for field_name in ("small_roi_encoding", "large_roi_encoding", "mask_encoding"):
            if getattr(self, field_name) not in IMAGE_DATA_STORAGE_ENCODINGS:
                raise ValueError(f"processing.roi_recording.{field_name} is not a supported storage codec.")
        if self.mask_encoding not in {"zstd", "png", "raw"}:
            raise ValueError("processing.roi_recording.mask_encoding must be lossless: zstd, png, or raw.")
        self.large_roi_min_pixels = int(self.large_roi_min_pixels)
        if self.large_roi_min_pixels < 1:
            raise ValueError("processing.roi_recording.large_roi_min_pixels must be positive.")
        self.roi_quality = int(self.roi_quality)
        if self.roi_quality < 0 or self.roi_quality > 100:
            raise ValueError("processing.roi_recording.roi_quality must be between 0 and 100.")


@dataclass(slots=True)
class VideoIngestProcessingConfig:
    """Video-to-frame extraction settings.

    ``n_tile`` remains only so older configuration files continue to parse.
    New ingestion always stores one source frame per frame record.
    """

    n_tile: int = 1
    prefer_software_decode: bool = True
    opencv_threads: int = 1
    decoder_threads: int = 1


@dataclass(slots=True)
class FlatfieldProcessingConfig:
    """Default flatfield correction parameters."""

    flatfield_correction: bool = True
    flatfield_q: float = 0.9
    flatfield_axis: int = 0
    background_window_stride: int = 1
    background_window_width: int = 1
    flatfield_min_field_value: float = 1.0
    flatfield_max_field_value: float | None = None


@dataclass(slots=True)
class ThresholdingProcessingConfig:
    """Default thresholding parameters."""

    method: str = "otsu"
    manual_threshold: float = 100.0
    thresholding_maximum_value: float = 255.0
    bounded_otsu_min_contrast: float = 50.0
    bounded_otsu_max_foreground_fraction: float = 0.9
    canny_enabled: bool = True
    canny_low_threshold: float = 30.0
    canny_high_threshold: float = 80.0
    canny_blur_kernel: int = 5
    adaptive_block_size: int = 31
    adaptive_c: float = 5.0
    percentile_background_percentile: float = 50.0
    percentile_min_contrast: float = 50.0
    hysteresis_low_threshold: float = 30.0
    hysteresis_high_threshold: float = 80.0
    hysteresis_connectivity: int = 8
    sobel_percentile: float = 90.0
    sobel_threshold: float | None = None
    sobel_kernel_size: int = 3


@dataclass(slots=True)
class PreprocessingConfig:
    """Default frame preprocessing parameters."""

    apply_mask: bool = False
    mask_path: str | None = None
    adaptive_background_subtraction: bool = False
    adaptive_background_period: int = 50
    background_window_stride: int = 25
    background_window_width: int = 25
    background_correction: bool = False
    background_min_field_value: float = 1.0
    background_max_field_value: float | None = None
    invert_intensity: bool = True
    crop_enabled: bool = False
    crop_x: int | None = None
    crop_y: int | None = None
    crop_w: int | None = None
    crop_h: int | None = None


@dataclass(slots=True)
class FrameStorageProcessingConfig:
    """Default frame storage parameters."""

    image_encoding: ImageDataStorageEncoding = "jpg"
    image_quality: int = 75

    def __post_init__(self) -> None:
        self.image_encoding = _normalize_image_data_storage_encoding(self.image_encoding)
        if self.image_encoding not in IMAGE_DATA_STORAGE_ENCODINGS:
            raise ValueError(
                "frame storage image_encoding must be one of: png, jpg, jxl, jxs, raw, zstd."
            )
        self.image_quality = int(self.image_quality)
        if self.image_quality < 0 or self.image_quality > 100:
            raise ValueError("frame storage image_quality must be between 0 and 100.")


@dataclass(slots=True)
class ThumbhashProcessingConfig:
    """Default ThumbHash preview parameters."""

    max_dim: int = 100

    def __post_init__(self) -> None:
        self.max_dim = int(self.max_dim)
        if not 1 <= self.max_dim <= 100:
            raise ValueError("processing.thumbhash.max_dim must be between 1 and 100.")


@dataclass(slots=True)
class RoiRefinementProcessingConfig:
    """Pelagia-owned refinement workflow parameters."""

    default_method: str = "heuristic_edge_v1"
    max_iterations: int = 3
    expansion_pixels: int | None = 256
    edge_touch_margin: int = 1
    encoding: str | None = None
    overlap_reconciliation_enabled: bool = True
    overlap_iou_threshold: float = 0.5
    overlap_containment_threshold: float = 0.8
    residual_discovery_enabled: bool = False
    residual_max_iterations: int = 1
    residual_roi_assembly_method: str | None = None
    residual_roi_assembly_connectivity: int = 8
    residual_min_area: float | None = None
    residual_min_width: float | None = None
    residual_min_height: float | None = None
    residual_min_width_plus_height: float | None = None
    residual_padding: int | None = None
    heuristic_gradient_percentile: float = 90.0
    heuristic_axis_exclusion_degrees: float = 10.0
    heuristic_max_growth_pixels: int = 32
    v2_max_growth_pixels: int = 32
    v2_threshold_step: float = 4.0
    v2_minimum_foreground_intensity: float | None = None
    v2_minimum_boundary_coverage: float = 0.55
    v2_stable_area_growth_ratio: float = 0.35
    v3_max_growth_pixels: int = 32
    v3_foreground_fraction: float = 0.10
    v3_intensity_weight: float = 2.0
    v3_boundary_weight: float = 3.0
    v3_growth_penalty: float = 0.20
    v3_gradient_sigma: float | None = None
    v3_max_graph_pixels: int = 100_000


@dataclass(slots=True)
class RoiContinuityProcessingConfig:
    """Auditable line-scan assembly defaults for frame-local refined ROI segments."""

    enabled: bool = True
    require_line_scan_metadata: bool = True
    scan_axis: str = "y"
    # Legacy settings remain readable; continuity now requires exact edge contact
    # and consecutive frames regardless of these two values.
    boundary_band_pixels: int = 0
    max_frame_gap: int = 1
    min_link_score: float = 0.7


@dataclass(slots=True)
class ProcessingConfig:
    """Processing defaults shared by CLI, API, workers, and direct function calls."""

    mask_augmentation: MaskAugmentationProcessingConfig = field(default_factory=MaskAugmentationProcessingConfig)
    roi_assembly: RoiAssemblyProcessingConfig = field(default_factory=RoiAssemblyProcessingConfig)
    roi_filter: RoiFilterProcessingConfig = field(default_factory=RoiFilterProcessingConfig)
    roi_recording: RoiRecordingProcessingConfig = field(default_factory=RoiRecordingProcessingConfig)
    video_ingest: VideoIngestProcessingConfig = field(default_factory=VideoIngestProcessingConfig)
    flatfield: FlatfieldProcessingConfig = field(default_factory=FlatfieldProcessingConfig)
    thresholding: ThresholdingProcessingConfig = field(default_factory=ThresholdingProcessingConfig)
    preprocessing: PreprocessingConfig = field(default_factory=PreprocessingConfig)
    frame_storage: FrameStorageProcessingConfig = field(default_factory=FrameStorageProcessingConfig)
    thumbhash: ThumbhashProcessingConfig = field(default_factory=ThumbhashProcessingConfig)
    roi_refinement: RoiRefinementProcessingConfig = field(default_factory=RoiRefinementProcessingConfig)
    roi_continuity: RoiContinuityProcessingConfig = field(default_factory=RoiContinuityProcessingConfig)


@dataclass(slots=True)
class CoreConfig:
    """Top-level application config shared by CLI, API, services, and workers."""

    database: DatabaseConfig = field(default_factory=DatabaseConfig)
    queue: QueueConfig = field(default_factory=QueueConfig)
    kvstore: KVStoreConfig = field(default_factory=KVStoreConfig)
    cold_storage: SkerryKVConfig = field(default_factory=SkerryKVConfig)
    hot_storage: SkerryKVConfig = field(default_factory=SkerryKVConfig)
    project_storage: dict[str, SkerryKVConfig] = field(default_factory=dict)
    file_browser: FileBrowserConfig = field(default_factory=FileBrowserConfig)
    image_data_storage: ImageDataStorageConfig = field(default_factory=ImageDataStorageConfig)
    api: APIConfig = field(default_factory=APIConfig)
    administration: AdministrationConfig = field(default_factory=AdministrationConfig)
    oracle: OracleConfig = field(default_factory=OracleConfig)
    auth: AuthConfig = field(default_factory=AuthConfig)
    logging: LoggingConfig = field(default_factory=LoggingConfig)
    artifacts: ArtifactsConfig = field(default_factory=ArtifactsConfig)
    processing: ProcessingConfig = field(default_factory=ProcessingConfig)

    def __post_init__(self) -> None:
        shared = {self.cold_storage.endpoint, self.hot_storage.endpoint}
        endpoints = set(shared)
        for project_id, storage in self.project_storage.items():
            if project_id != str(UUID(project_id)):
                raise ValueError("Project storage configuration keys must be canonical project UUIDs.")
            endpoint = urlsplit(storage.endpoint)
            if not endpoint.hostname or endpoint.username or endpoint.password or endpoint.query or endpoint.fragment:
                raise ValueError("A project storage endpoint must be an HTTP(S) base URL without credentials, query, or fragment.")
            if storage.endpoint in endpoints:
                raise ValueError("Each project storage endpoint must be distinct from other projects and shared storage.")
            endpoints.add(storage.endpoint)
        allowed = set(self.image_data_storage.allowed_encodings)
        roi = self.processing.roi_recording
        configured = {roi.small_roi_encoding, roi.large_roi_encoding, roi.mask_encoding}
        disallowed = configured - allowed
        if disallowed:
            raise ValueError(
                "ROI storage codecs must be included in image_data_storage.allowed_encodings: "
                + ", ".join(sorted(disallowed))
            )

    @classmethod
    def load(
        cls,
        config_path: str | Path | None = None,
        *,
        local_config_path: str | Path | None = "config.toml",
        use_env: bool = True,
    ) -> "CoreConfig":
        """
        Load configuration from packaged defaults, optional local TOML, then env vars.

        Precedence is:
        ``default.config.toml < config.toml < environment variables``.
        """
        settings = _load_packaged_default_config()

        resolved_config_path = config_path
        if resolved_config_path is None:
            resolved_config_path = os.getenv("PELAGIA_CONFIG")
        if resolved_config_path is None:
            resolved_config_path = local_config_path

        if resolved_config_path is not None:
            path = Path(resolved_config_path)
            if path.exists():
                overrides = _load_toml_path(path)
                legacy_kvstore = overrides.get("kvstore")
                if isinstance(legacy_kvstore, dict) and "root_path" in legacy_kvstore:
                    legacy_kvstore.setdefault("directory", legacy_kvstore.pop("root_path"))
                _deep_update(settings, overrides)
            elif config_path is not None:
                raise FileNotFoundError(path)

        if use_env:
            _apply_env_overrides(settings)

        return _config_from_mapping(settings)

def _load_toml_bytes(data: bytes, source: str) -> dict[str, Any]:
    if tomllib is None:
        raise RuntimeError(
            f"Reading TOML config requires Python 3.11+ or the tomli package: {source}"
        )
    text = re.sub(
        r"(?m)(=\s*)null(\s*(?:#.*)?$)",
        rf'\1"{_TOML_NULL_SENTINEL}"\2',
        data.decode("utf-8"),
    )
    return _normalize_toml_nulls(tomllib.loads(text))


def _normalize_toml_nulls(value: Any) -> Any:
    if value == _TOML_NULL_SENTINEL:
        return None
    if isinstance(value, dict):
        return {key: _normalize_toml_nulls(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_normalize_toml_nulls(item) for item in value]
    return value


def _load_packaged_default_config() -> dict[str, Any]:
    data = files(__package__).joinpath("default.config.toml").read_bytes()
    return _load_toml_bytes(data, "Pelagia/default.config.toml")


def _load_toml_path(path: Path) -> dict[str, Any]:
    return _load_toml_bytes(path.read_bytes(), str(path))


def _deep_update(base: dict[str, Any], overrides: dict[str, Any]) -> dict[str, Any]:
    for key, value in overrides.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            _deep_update(base[key], value)
        else:
            base[key] = value
    return base


def _set_from_env(
    settings: dict[str, Any],
    section: str,
    key: str,
    env_name: str,
    cast: type = str,
) -> None:
    value = os.getenv(env_name)
    if value is None:
        return
    target = settings
    for part in section.split("."):
        target = target.setdefault(part, {})
    target[key] = cast(value)


def _env_path_list(value: str) -> list[Path]:
    return [Path(item.strip()) for item in value.split(",") if item.strip()]


def _env_string_list(value: str) -> list[str]:
    return [item.strip() for item in value.split(",") if item.strip()]


def _apply_env_overrides(settings: dict[str, Any]) -> None:
    _set_from_env(settings, "database", "dsn", "PELAGIA_DATABASE_DSN")
    _set_from_env(settings, "database", "schema_name", "PELAGIA_DATABASE_SCHEMA")
    _set_from_env(settings, "database", "connect_timeout_s", "PELAGIA_DB_CONNECT_TIMEOUT_S", int)
    _set_from_env(settings, "database", "statement_timeout_ms", "PELAGIA_DB_STATEMENT_TIMEOUT_MS", int)
    _set_from_env(settings, "database", "pool_min_size", "PELAGIA_DB_POOL_MIN_SIZE", int)
    _set_from_env(settings, "database", "pool_max_size", "PELAGIA_DB_POOL_MAX_SIZE", int)
    _set_from_env(settings, "database", "pool_timeout_s", "PELAGIA_DB_POOL_TIMEOUT_S", float)

    _set_from_env(settings, "queue", "default_priority", "PELAGIA_QUEUE_DEFAULT_PRIORITY", int)
    _set_from_env(settings, "queue", "max_attempts", "PELAGIA_QUEUE_MAX_ATTEMPTS", int)
    _set_from_env(settings, "queue", "max_claim_count", "PELAGIA_QUEUE_MAX_CLAIM_COUNT", int)
    _set_from_env(settings, "queue", "scheduling_policy", "PELAGIA_QUEUE_SCHEDULING_POLICY")
    _set_from_env(settings, "queue", "lease_seconds", "PELAGIA_QUEUE_LEASE_SECONDS", int)
    _set_from_env(settings, "queue", "heartbeat_interval_seconds", "PELAGIA_QUEUE_HEARTBEAT_SECONDS", int)
    _set_from_env(settings, "queue", "min_available_memory_fraction", "PELAGIA_QUEUE_MIN_AVAILABLE_MEMORY_FRACTION", float)
    _set_from_env(settings, "queue", "retry_backoff_base_seconds", "PELAGIA_QUEUE_RETRY_BACKOFF_BASE_SECONDS", int)
    _set_from_env(settings, "queue", "retry_backoff_max_seconds", "PELAGIA_QUEUE_RETRY_BACKOFF_MAX_SECONDS", int)
    _set_from_env(settings, "queue", "retry_backoff_jitter_seconds", "PELAGIA_QUEUE_RETRY_BACKOFF_JITTER_SECONDS", int)

    _set_from_env(settings, "kvstore", "backend", "PELAGIA_KVSTORE_BACKEND")
    _set_from_env(settings, "kvstore", "directory", "PELAGIA_KVSTORE_DIRECTORY", Path)
    _set_from_env(settings, "kvstore", "hash_algorithm", "PELAGIA_KVSTORE_HASH")
    _set_from_env(settings, "kvstore", "prefix_length", "PELAGIA_KVSTORE_PREFIX_LENGTH", int)
    _set_from_env(settings, "kvstore", "max_db_bytes", "PELAGIA_KVSTORE_MAX_DB_BYTES", int)
    _set_from_env(settings, "kvstore", "max_rows", "PELAGIA_KVSTORE_MAX_ROWS", int)
    _set_from_env(settings, "kvstore", "max_blob_bytes", "PELAGIA_KVSTORE_MAX_BLOB_BYTES", int)

    _set_from_env(settings, "cold_storage", "endpoint", "PELAGIA_COLD_STORAGE_ENDPOINT")
    _set_from_env(settings, "cold_storage", "token", "PELAGIA_COLD_STORAGE_TOKEN")
    _set_from_env(settings, "cold_storage", "timeout_seconds", "PELAGIA_COLD_STORAGE_TIMEOUT_SECONDS", float)
    _set_from_env(settings, "hot_storage", "endpoint", "PELAGIA_HOT_STORAGE_ENDPOINT")
    _set_from_env(settings, "hot_storage", "token", "PELAGIA_HOT_STORAGE_TOKEN")
    _set_from_env(settings, "hot_storage", "timeout_seconds", "PELAGIA_HOT_STORAGE_TIMEOUT_SECONDS", float)

    _set_from_env(settings, "file_browser", "root_path_kvstore", "PELAGIA_FILE_BROWSER_ROOT_PATH_KVSTORE", Path)
    _set_from_env(settings, "file_browser", "root_path_import_dir", "PELAGIA_FILE_BROWSER_ROOT_PATH_IMPORT_DIR", Path)
    _set_from_env(settings, "file_browser", "allowed_root_paths", "PELAGIA_FILE_BROWSER_ALLOWED_ROOT_PATHS", _env_path_list)
    _set_from_env(settings, "file_browser", "import_io_workers", "PELAGIA_FILE_BROWSER_IMPORT_IO_WORKERS", int)

    _set_from_env(settings, "image_data_storage", "encoding", "PELAGIA_IMAGE_DATA_STORAGE_ENCODING")
    _set_from_env(settings, "image_data_storage", "quality", "PELAGIA_IMAGE_DATA_STORAGE_QUALITY", int)
    _set_from_env(
        settings,
        "image_data_storage",
        "allowed_encodings",
        "PELAGIA_IMAGE_DATA_STORAGE_ALLOWED_ENCODINGS",
        _env_string_list,
    )

    _set_from_env(settings, "api", "host", "PELAGIA_API_HOST")
    _set_from_env(settings, "api", "port", "PELAGIA_API_PORT", int)
    _set_from_env(settings, "api", "root_path", "PELAGIA_API_ROOT_PATH")
    _set_from_env(settings, "api", "cors_allow_origin_regex", "PELAGIA_API_CORS_ALLOW_ORIGIN_REGEX")

    _set_from_env(settings, "oracle", "enabled", "PELAGIA_ORACLE_ENABLED", _env_bool)
    _set_from_env(settings, "oracle", "base_url", "PELAGIA_ORACLE_BASE_URL")
    _set_from_env(settings, "oracle", "default_mask_model", "PELAGIA_ORACLE_DEFAULT_MASK_MODEL")
    _set_from_env(settings, "oracle", "default_classification_model", "PELAGIA_ORACLE_DEFAULT_CLASSIFICATION_MODEL")
    _set_from_env(settings, "oracle", "api_token", "PELAGIA_ORACLE_API_TOKEN")
    _set_from_env(settings, "oracle", "connect_timeout_seconds", "PELAGIA_ORACLE_CONNECT_TIMEOUT_SECONDS", float)
    _set_from_env(settings, "oracle", "read_timeout_seconds", "PELAGIA_ORACLE_READ_TIMEOUT_SECONDS", float)
    _set_from_env(settings, "oracle", "max_items_per_request", "PELAGIA_ORACLE_MAX_ITEMS_PER_REQUEST", int)
    _set_from_env(settings, "oracle", "storage_read_window_items", "PELAGIA_ORACLE_STORAGE_READ_WINDOW_ITEMS", int)
    _set_from_env(settings, "oracle", "storage_read_request_items", "PELAGIA_ORACLE_STORAGE_READ_REQUEST_ITEMS", int)
    _set_from_env(settings, "oracle", "storage_read_request_bytes", "PELAGIA_ORACLE_STORAGE_READ_REQUEST_BYTES", int)
    _set_from_env(settings, "oracle", "storage_read_concurrency", "PELAGIA_ORACLE_STORAGE_READ_CONCURRENCY", int)
    _set_from_env(settings, "oracle", "max_concurrent_batches", "PELAGIA_ORACLE_MAX_CONCURRENT_BATCHES", int)
    _set_from_env(settings, "administration", "state_directory", "PELAGIA_ADMIN_STATE_DIRECTORY")
    _set_from_env(settings, "administration", "worker_control_enabled", "PELAGIA_ADMIN_WORKER_CONTROL_ENABLED", _env_bool)
    _set_from_env(settings, "administration", "worker_limit", "PELAGIA_ADMIN_WORKER_LIMIT", int)
    _set_from_env(settings, "administration", "ml_worker_limit", "PELAGIA_ADMIN_ML_WORKER_LIMIT", int)
    _set_from_env(settings, "oracle", "max_payload_bytes", "PELAGIA_ORACLE_MAX_PAYLOAD_BYTES", int)
    _set_from_env(settings, "oracle", "max_output_bytes_per_item", "PELAGIA_ORACLE_MAX_OUTPUT_BYTES_PER_ITEM", int)
    _set_from_env(settings, "oracle", "packed_classification_responses",
                  "PELAGIA_ORACLE_PACKED_CLASSIFICATION_RESPONSES", _env_bool)
    _set_from_env(settings, "oracle", "retry_attempts", "PELAGIA_ORACLE_RETRY_ATTEMPTS", int)
    _set_from_env(settings, "oracle", "max_pending_observations", "PELAGIA_ORACLE_MAX_PENDING_OBSERVATIONS", int)
    _set_from_env(
        settings, "oracle", "max_rois_per_ml_claim", "PELAGIA_ORACLE_MAX_ROIS_PER_ML_CLAIM", int,
    )
    _set_from_env(
        settings, "oracle", "max_checkpoints_per_ml_claim",
        "PELAGIA_ORACLE_MAX_CHECKPOINTS_PER_ML_CLAIM", int,
    )
    _set_from_env(
        settings, "oracle", "recovery_poll_seconds",
        "PELAGIA_ORACLE_RECOVERY_POLL_SECONDS", float,
    )

    _set_from_env(settings, "auth", "enabled", "PELAGIA_AUTH_ENABLED", _env_bool)
    _set_from_env(settings, "auth", "session_ttl_seconds", "PELAGIA_AUTH_SESSION_TTL_SECONDS", int)
    _set_from_env(settings, "auth", "dev_project_key", "PELAGIA_AUTH_DEV_PROJECT_KEY")
    _set_from_env(settings, "auth", "bootstrap_admin_username", "PELAGIA_AUTH_BOOTSTRAP_ADMIN_USERNAME")
    _set_from_env(settings, "auth", "bootstrap_admin_password", "PELAGIA_AUTH_BOOTSTRAP_ADMIN_PASSWORD")
    _set_from_env(settings, "auth", "bootstrap_admin_display_name", "PELAGIA_AUTH_BOOTSTRAP_ADMIN_DISPLAY_NAME")

    _set_from_env(settings, "logging", "log_path", "PELAGIA_LOG_PATH", Path)
    _set_from_env(settings, "logging", "file_name", "PELAGIA_LOG_FILE")
    _set_from_env(settings, "logging", "level", "PELAGIA_LOG_LEVEL")
    _set_from_env(settings, "logging", "console", "PELAGIA_LOG_CONSOLE", _env_bool)
    _set_from_env(settings, "logging", "max_bytes", "PELAGIA_LOG_MAX_BYTES", int)
    _set_from_env(settings, "logging", "backup_count", "PELAGIA_LOG_BACKUP_COUNT", int)
    _set_from_env(settings, "logging", "compression_level", "PELAGIA_LOG_COMPRESSION_LEVEL", int)
    _set_from_env(settings, "logging", "rotation_interval_seconds", "PELAGIA_LOG_ROTATION_INTERVAL_SECONDS", int)
    _set_from_env(settings, "logging", "max_total_bytes", "PELAGIA_LOG_MAX_TOTAL_BYTES", int)
    for key, env_name in (
        ("high_frequency_retention_days", "PELAGIA_LOG_HIGH_FREQUENCY_RETENTION_DAYS"),
        ("job_event_retention_days", "PELAGIA_LOG_JOB_EVENT_RETENTION_DAYS"),
        ("routine_log_retention_days", "PELAGIA_LOG_ROUTINE_RETENTION_DAYS"),
        ("important_log_retention_days", "PELAGIA_LOG_IMPORTANT_RETENTION_DAYS"),
        ("cleanup_interval_seconds", "PELAGIA_LOG_CLEANUP_INTERVAL_SECONDS"),
        ("cleanup_batch_size", "PELAGIA_LOG_CLEANUP_BATCH_SIZE"),
    ):
        _set_from_env(settings, "logging", key, env_name, int)

    _set_from_env(settings, "artifacts", "local_root", "PELAGIA_ARTIFACTS_LOCAL_ROOT", Path)
    _set_from_env(settings, "artifacts", "project_archive_root", "PELAGIA_PROJECT_ARCHIVE_ROOT", Path)
    _set_from_env(settings, "artifacts.plugins", "builtin_enabled", "PELAGIA_ARTIFACT_PLUGINS_BUILTIN_ENABLED", _env_bool)
    _set_from_env(settings, "artifacts.plugins", "local_path", "PELAGIA_ARTIFACT_PLUGINS_LOCAL_PATH", Path)
    _set_from_env(settings, "artifacts.plugins", "metadata_filename", "PELAGIA_ARTIFACT_PLUGINS_METADATA_FILENAME")

    _set_from_env(settings, "processing.video_ingest", "n_tile", "PELAGIA_VIDEO_INGEST_N_TILE", int)
    _set_from_env(
        settings,
        "processing.video_ingest",
        "prefer_software_decode",
        "PELAGIA_VIDEO_INGEST_PREFER_SOFTWARE_DECODE",
        _env_bool,
    )
    _set_from_env(
        settings,
        "processing.video_ingest",
        "opencv_threads",
        "PELAGIA_VIDEO_INGEST_OPENCV_THREADS",
        int,
    )
    _set_from_env(
        settings,
        "processing.video_ingest",
        "decoder_threads",
        "PELAGIA_VIDEO_INGEST_DECODER_THREADS",
        int,
    )

    _set_from_env(settings, "processing.flatfield", "flatfield_correction", "PELAGIA_FLATFIELD_CORRECTION", _env_bool)
    _set_from_env(settings, "processing.flatfield", "flatfield_q", "PELAGIA_FLATFIELD_Q", float)
    _set_from_env(settings, "processing.flatfield", "flatfield_axis", "PELAGIA_FLATFIELD_AXIS", int)
    _set_from_env(settings, "processing.flatfield", "background_window_stride", "PELAGIA_FLATFIELD_BACKGROUND_WINDOW_STRIDE", int)
    _set_from_env(settings, "processing.flatfield", "background_window_width", "PELAGIA_FLATFIELD_BACKGROUND_WINDOW_WIDTH", int)
    _set_from_env(settings, "processing.flatfield", "flatfield_min_field_value", "PELAGIA_FLATFIELD_MIN_FIELD_VALUE", float)
    _set_from_env(settings, "processing.flatfield", "flatfield_max_field_value", "PELAGIA_FLATFIELD_MAX_FIELD_VALUE", float)

    _set_from_env(settings, "processing.thresholding", "method", "PELAGIA_THRESHOLDING_METHOD")
    _set_from_env(settings, "processing.thresholding", "manual_threshold", "PELAGIA_THRESHOLDING_MANUAL_THRESHOLD", float)
    _set_from_env(settings, "processing.thresholding", "thresholding_maximum_value", "PELAGIA_THRESHOLDING_MAXIMUM_VALUE", float)
    _set_from_env(settings, "processing.thresholding", "bounded_otsu_min_contrast", "PELAGIA_THRESHOLDING_BOUNDED_OTSU_MIN_CONTRAST", float)
    _set_from_env(settings, "processing.thresholding", "bounded_otsu_max_foreground_fraction", "PELAGIA_THRESHOLDING_BOUNDED_OTSU_MAX_FOREGROUND_FRACTION", float)
    _set_from_env(settings, "processing.thresholding", "canny_enabled", "PELAGIA_THRESHOLDING_CANNY_ENABLED", _env_bool)
    _set_from_env(settings, "processing.thresholding", "canny_low_threshold", "PELAGIA_THRESHOLDING_CANNY_LOW_THRESHOLD", float)
    _set_from_env(settings, "processing.thresholding", "canny_high_threshold", "PELAGIA_THRESHOLDING_CANNY_HIGH_THRESHOLD", float)
    _set_from_env(settings, "processing.thresholding", "canny_blur_kernel", "PELAGIA_THRESHOLDING_CANNY_BLUR_KERNEL", int)
    _set_from_env(settings, "processing.thresholding", "adaptive_block_size", "PELAGIA_THRESHOLDING_ADAPTIVE_BLOCK_SIZE", int)
    _set_from_env(settings, "processing.thresholding", "adaptive_c", "PELAGIA_THRESHOLDING_ADAPTIVE_C", float)
    _set_from_env(settings, "processing.thresholding", "percentile_background_percentile", "PELAGIA_THRESHOLDING_PERCENTILE_BACKGROUND_PERCENTILE", float)
    _set_from_env(settings, "processing.thresholding", "percentile_min_contrast", "PELAGIA_THRESHOLDING_PERCENTILE_MIN_CONTRAST", float)
    _set_from_env(settings, "processing.thresholding", "hysteresis_low_threshold", "PELAGIA_THRESHOLDING_HYSTERESIS_LOW_THRESHOLD", float)
    _set_from_env(settings, "processing.thresholding", "hysteresis_high_threshold", "PELAGIA_THRESHOLDING_HYSTERESIS_HIGH_THRESHOLD", float)
    _set_from_env(settings, "processing.thresholding", "hysteresis_connectivity", "PELAGIA_THRESHOLDING_HYSTERESIS_CONNECTIVITY", int)
    _set_from_env(settings, "processing.thresholding", "sobel_percentile", "PELAGIA_THRESHOLDING_SOBEL_PERCENTILE", float)
    _set_from_env(settings, "processing.thresholding", "sobel_threshold", "PELAGIA_THRESHOLDING_SOBEL_THRESHOLD", float)
    _set_from_env(settings, "processing.thresholding", "sobel_kernel_size", "PELAGIA_THRESHOLDING_SOBEL_KERNEL_SIZE", int)

    _set_from_env(settings, "processing.mask_augmentation", "enabled", "PELAGIA_MASK_AUGMENTATION_ENABLED", _env_bool)
    _set_from_env(settings, "processing.mask_augmentation", "dilate_kernel_w", "PELAGIA_MASK_AUGMENTATION_DILATE_KERNEL_W", int)
    _set_from_env(settings, "processing.mask_augmentation", "dilate_kernel_h", "PELAGIA_MASK_AUGMENTATION_DILATE_KERNEL_H", int)
    _set_from_env(settings, "processing.mask_augmentation", "dilate_iterations", "PELAGIA_MASK_AUGMENTATION_DILATE_ITERATIONS", int)
    _set_from_env(settings, "processing.mask_augmentation", "erode_kernel_w", "PELAGIA_MASK_AUGMENTATION_ERODE_KERNEL_W", int)
    _set_from_env(settings, "processing.mask_augmentation", "erode_kernel_h", "PELAGIA_MASK_AUGMENTATION_ERODE_KERNEL_H", int)
    _set_from_env(settings, "processing.mask_augmentation", "erode_iterations", "PELAGIA_MASK_AUGMENTATION_ERODE_ITERATIONS", int)
    _set_from_env(settings, "processing.mask_augmentation", "fill_holes", "PELAGIA_MASK_AUGMENTATION_FILL_HOLES", _env_bool)
    _set_from_env(settings, "processing.mask_augmentation", "remove_small_components", "PELAGIA_MASK_AUGMENTATION_REMOVE_SMALL_COMPONENTS", _env_bool)
    _set_from_env(settings, "processing.mask_augmentation", "min_component_area", "PELAGIA_MASK_AUGMENTATION_MIN_COMPONENT_AREA", float)
    _set_from_env(settings, "processing.mask_augmentation", "clear_border", "PELAGIA_MASK_AUGMENTATION_CLEAR_BORDER", _env_bool)

    _set_from_env(settings, "processing.roi_assembly", "method", "PELAGIA_ROI_ASSEMBLY_METHOD")
    _set_from_env(settings, "processing.roi_assembly", "connectivity", "PELAGIA_ROI_ASSEMBLY_CONNECTIVITY", int)

    _set_from_env(settings, "processing.roi_filter", "min_area", "PELAGIA_ROI_FILTER_MIN_AREA", float)
    _set_from_env(settings, "processing.roi_filter", "max_area", "PELAGIA_ROI_FILTER_MAX_AREA", float)
    _set_from_env(settings, "processing.roi_filter", "min_perimeter", "PELAGIA_ROI_FILTER_MIN_PERIMETER", float)
    _set_from_env(settings, "processing.roi_filter", "max_perimeter", "PELAGIA_ROI_FILTER_MAX_PERIMETER", float)
    _set_from_env(settings, "processing.roi_filter", "min_width", "PELAGIA_ROI_FILTER_MIN_WIDTH", float)
    _set_from_env(settings, "processing.roi_filter", "max_width", "PELAGIA_ROI_FILTER_MAX_WIDTH", float)
    _set_from_env(settings, "processing.roi_filter", "min_height", "PELAGIA_ROI_FILTER_MIN_HEIGHT", float)
    _set_from_env(settings, "processing.roi_filter", "max_height", "PELAGIA_ROI_FILTER_MAX_HEIGHT", float)
    _set_from_env(settings, "processing.roi_filter", "min_width_plus_height", "PELAGIA_ROI_FILTER_MIN_WIDTH_PLUS_HEIGHT", float)
    _set_from_env(settings, "processing.roi_filter", "max_width_plus_height", "PELAGIA_ROI_FILTER_MAX_WIDTH_PLUS_HEIGHT", float)

    _set_from_env(settings, "processing.roi_recording", "padding", "PELAGIA_ROI_RECORDING_PADDING", int)
    _set_from_env(settings, "processing.roi_recording", "small_roi_encoding", "PELAGIA_ROI_RECORDING_SMALL_ENCODING")
    _set_from_env(settings, "processing.roi_recording", "large_roi_encoding", "PELAGIA_ROI_RECORDING_LARGE_ENCODING")
    _set_from_env(settings, "processing.roi_recording", "large_roi_min_pixels", "PELAGIA_ROI_RECORDING_LARGE_MIN_PIXELS", int)
    _set_from_env(settings, "processing.roi_recording", "roi_quality", "PELAGIA_ROI_RECORDING_QUALITY", int)
    _set_from_env(settings, "processing.roi_recording", "mask_encoding", "PELAGIA_ROI_RECORDING_MASK_ENCODING")
    _set_from_env(settings, "processing.roi_recording", "always_store_mask", "PELAGIA_ROI_RECORDING_ALWAYS_STORE_MASK", _env_bool)
    _set_from_env(settings, "processing.roi_recording", "store_roi_payload_min_area", "PELAGIA_ROI_RECORDING_STORE_ROI_PAYLOAD_MIN_AREA", float)
    _set_from_env(settings, "processing.roi_recording", "store_roi_payload_min_width", "PELAGIA_ROI_RECORDING_STORE_ROI_PAYLOAD_MIN_WIDTH", float)
    _set_from_env(settings, "processing.roi_recording", "store_roi_payload_min_height", "PELAGIA_ROI_RECORDING_STORE_ROI_PAYLOAD_MIN_HEIGHT", float)
    _set_from_env(settings, "processing.roi_recording", "store_roi_payload_min_width_plus_height", "PELAGIA_ROI_RECORDING_STORE_ROI_PAYLOAD_MIN_WIDTH_PLUS_HEIGHT", float)

    _set_from_env(settings, "processing.preprocessing", "apply_mask", "PELAGIA_PREPROCESSING_APPLY_MASK", _env_bool)
    _set_from_env(settings, "processing.preprocessing", "mask_path", "PELAGIA_PREPROCESSING_MASK_PATH")
    _set_from_env(settings, "processing.preprocessing", "adaptive_background_subtraction", "PELAGIA_PREPROCESSING_ADAPTIVE_BACKGROUND_SUBTRACTION", _env_bool)
    _set_from_env(settings, "processing.preprocessing", "adaptive_background_period", "PELAGIA_PREPROCESSING_ADAPTIVE_BACKGROUND_PERIOD", int)
    _set_from_env(settings, "processing.preprocessing", "background_window_stride", "PELAGIA_PREPROCESSING_BACKGROUND_WINDOW_STRIDE", int)
    _set_from_env(settings, "processing.preprocessing", "background_window_width", "PELAGIA_PREPROCESSING_BACKGROUND_WINDOW_WIDTH", int)
    _set_from_env(settings, "processing.preprocessing", "background_correction", "PELAGIA_PREPROCESSING_BACKGROUND_CORRECTION", _env_bool)
    _set_from_env(settings, "processing.preprocessing", "background_min_field_value", "PELAGIA_PREPROCESSING_BACKGROUND_MIN_FIELD_VALUE", float)
    _set_from_env(settings, "processing.preprocessing", "background_max_field_value", "PELAGIA_PREPROCESSING_BACKGROUND_MAX_FIELD_VALUE", float)
    _set_from_env(settings, "processing.preprocessing", "invert_intensity", "PELAGIA_PREPROCESSING_INVERT_INTENSITY", _env_bool)
    _set_from_env(settings, "processing.preprocessing", "crop_enabled", "PELAGIA_PREPROCESSING_CROP_ENABLED", _env_bool)
    _set_from_env(settings, "processing.preprocessing", "crop_x", "PELAGIA_PREPROCESSING_CROP_X", int)
    _set_from_env(settings, "processing.preprocessing", "crop_y", "PELAGIA_PREPROCESSING_CROP_Y", int)
    _set_from_env(settings, "processing.preprocessing", "crop_w", "PELAGIA_PREPROCESSING_CROP_W", int)
    _set_from_env(settings, "processing.preprocessing", "crop_h", "PELAGIA_PREPROCESSING_CROP_H", int)

    _set_from_env(settings, "processing.frame_storage", "image_encoding", "PELAGIA_FRAME_STORAGE_IMAGE_ENCODING")
    _set_from_env(settings, "processing.frame_storage", "image_quality", "PELAGIA_FRAME_STORAGE_IMAGE_QUALITY", int)

    _set_from_env(settings, "processing.thumbhash", "max_dim", "PELAGIA_THUMBHASH_MAX_DIM", int)

    _set_from_env(settings, "processing.roi_refinement", "max_iterations", "PELAGIA_ROI_REFINEMENT_MAX_ITERATIONS", int)
    _set_from_env(settings, "processing.roi_refinement", "expansion_pixels", "PELAGIA_ROI_REFINEMENT_EXPANSION_PIXELS", int)
    _set_from_env(settings, "processing.roi_refinement", "edge_touch_margin", "PELAGIA_ROI_REFINEMENT_EDGE_TOUCH_MARGIN", int)
    _set_from_env(settings, "processing.roi_refinement", "encoding", "PELAGIA_ROI_REFINEMENT_ENCODING")
    _set_from_env(settings, "processing.roi_refinement", "overlap_reconciliation_enabled", "PELAGIA_ROI_REFINEMENT_OVERLAP_RECONCILIATION_ENABLED", _env_bool)
    _set_from_env(settings, "processing.roi_refinement", "overlap_iou_threshold", "PELAGIA_ROI_REFINEMENT_OVERLAP_IOU_THRESHOLD", float)
    _set_from_env(settings, "processing.roi_refinement", "overlap_containment_threshold", "PELAGIA_ROI_REFINEMENT_OVERLAP_CONTAINMENT_THRESHOLD", float)
    _set_from_env(settings, "processing.roi_refinement", "residual_discovery_enabled", "PELAGIA_ROI_REFINEMENT_RESIDUAL_DISCOVERY_ENABLED", _env_bool)
    _set_from_env(settings, "processing.roi_refinement", "residual_max_iterations", "PELAGIA_ROI_REFINEMENT_RESIDUAL_MAX_ITERATIONS", int)
    _set_from_env(settings, "processing.roi_refinement", "residual_roi_assembly_method", "PELAGIA_ROI_REFINEMENT_RESIDUAL_ROI_ASSEMBLY_METHOD")
    _set_from_env(settings, "processing.roi_refinement", "residual_roi_assembly_connectivity", "PELAGIA_ROI_REFINEMENT_RESIDUAL_ROI_ASSEMBLY_CONNECTIVITY", int)
    _set_from_env(settings, "processing.roi_refinement", "residual_min_area", "PELAGIA_ROI_REFINEMENT_RESIDUAL_MIN_AREA", float)
    _set_from_env(settings, "processing.roi_refinement", "residual_min_width", "PELAGIA_ROI_REFINEMENT_RESIDUAL_MIN_WIDTH", float)
    _set_from_env(settings, "processing.roi_refinement", "residual_min_height", "PELAGIA_ROI_REFINEMENT_RESIDUAL_MIN_HEIGHT", float)
    _set_from_env(settings, "processing.roi_refinement", "residual_min_width_plus_height", "PELAGIA_ROI_REFINEMENT_RESIDUAL_MIN_WIDTH_PLUS_HEIGHT", float)
    _set_from_env(settings, "processing.roi_refinement", "residual_padding", "PELAGIA_ROI_REFINEMENT_RESIDUAL_PADDING", int)
    _set_from_env(settings, "processing.roi_refinement", "v2_max_growth_pixels", "PELAGIA_ROI_REFINEMENT_V2_MAX_GROWTH_PIXELS", int)
    _set_from_env(settings, "processing.roi_refinement", "v2_threshold_step", "PELAGIA_ROI_REFINEMENT_V2_THRESHOLD_STEP", float)
    _set_from_env(settings, "processing.roi_refinement", "v2_minimum_foreground_intensity", "PELAGIA_ROI_REFINEMENT_V2_MINIMUM_FOREGROUND_INTENSITY", float)
    _set_from_env(settings, "processing.roi_refinement", "v2_minimum_boundary_coverage", "PELAGIA_ROI_REFINEMENT_V2_MINIMUM_BOUNDARY_COVERAGE", float)
    _set_from_env(settings, "processing.roi_refinement", "v2_stable_area_growth_ratio", "PELAGIA_ROI_REFINEMENT_V2_STABLE_AREA_GROWTH_RATIO", float)
    _set_from_env(settings, "processing.roi_refinement", "v3_max_growth_pixels", "PELAGIA_ROI_REFINEMENT_V3_MAX_GROWTH_PIXELS", int)
    _set_from_env(settings, "processing.roi_refinement", "v3_foreground_fraction", "PELAGIA_ROI_REFINEMENT_V3_FOREGROUND_FRACTION", float)
    _set_from_env(settings, "processing.roi_refinement", "v3_intensity_weight", "PELAGIA_ROI_REFINEMENT_V3_INTENSITY_WEIGHT", float)
    _set_from_env(settings, "processing.roi_refinement", "v3_boundary_weight", "PELAGIA_ROI_REFINEMENT_V3_BOUNDARY_WEIGHT", float)
    _set_from_env(settings, "processing.roi_refinement", "v3_growth_penalty", "PELAGIA_ROI_REFINEMENT_V3_GROWTH_PENALTY", float)
    _set_from_env(settings, "processing.roi_refinement", "v3_gradient_sigma", "PELAGIA_ROI_REFINEMENT_V3_GRADIENT_SIGMA", float)
    _set_from_env(settings, "processing.roi_refinement", "v3_max_graph_pixels", "PELAGIA_ROI_REFINEMENT_V3_MAX_GRAPH_PIXELS", int)


def _env_bool(value: str) -> bool:
    return value.lower() in {"1", "true", "yes", "on"}


def _section(settings: dict[str, Any], name: str) -> dict[str, Any]:
    value: Any = settings
    for part in name.split("."):
        if not isinstance(value, dict):
            raise ValueError(f"Config section [{name}] must be a table.")
        value = value.get(part, {})
    if not isinstance(value, dict):
        raise ValueError(f"Config section [{name}] must be a table.")
    return value


def _config_from_mapping(settings: dict[str, Any]) -> CoreConfig:
    database = _section(settings, "database")
    queue = _section(settings, "queue")
    kvstore = _section(settings, "kvstore")
    cold_storage = _section(settings, "cold_storage")
    hot_storage = _section(settings, "hot_storage")
    project_storage = _section(settings, "project_storage")
    file_browser = _section(settings, "file_browser")
    image_data_storage = _section(settings, "image_data_storage")
    api = _section(settings, "api")
    oracle = _section(settings, "oracle")
    administration = _section(settings, "administration")
    auth = _section(settings, "auth")
    logging = _section(settings, "logging")
    artifacts = _section(settings, "artifacts")
    artifact_plugins = _section(settings, "artifacts.plugins")
    mask_augmentation = _section(settings, "processing.mask_augmentation")
    roi_assembly = _section(settings, "processing.roi_assembly")
    roi_filter = _section(settings, "processing.roi_filter")
    roi_continuity = _section(settings, "processing.roi_continuity")
    roi_recording = _section(settings, "processing.roi_recording")
    video_ingest = _section(settings, "processing.video_ingest")
    flatfield = _section(settings, "processing.flatfield")
    thresholding = _section(settings, "processing.thresholding")
    preprocessing = _section(settings, "processing.preprocessing")
    frame_storage = _section(settings, "processing.frame_storage")
    thumbhash = _section(settings, "processing.thumbhash")
    roi_refinement = _section(settings, "processing.roi_refinement")
    mask_defaults = MaskAugmentationProcessingConfig()
    assembly_defaults = RoiAssemblyProcessingConfig()
    filter_defaults = RoiFilterProcessingConfig()
    recording_defaults = RoiRecordingProcessingConfig()
    skerry_defaults = SkerryKVConfig()
    oracle_defaults = OracleConfig()

    return CoreConfig(
        database=DatabaseConfig(
            dsn=str(database.get("dsn", DatabaseConfig.dsn)),
            schema_name=str(database.get("schema_name", DatabaseConfig.schema_name)),
            connect_timeout_s=int(database.get("connect_timeout_s", DatabaseConfig.connect_timeout_s)),
            statement_timeout_ms=int(database.get("statement_timeout_ms", DatabaseConfig.statement_timeout_ms)),
            pool_min_size=int(database.get("pool_min_size", DatabaseConfig.pool_min_size)),
            pool_max_size=int(database.get("pool_max_size", DatabaseConfig.pool_max_size)),
            pool_timeout_s=float(database.get("pool_timeout_s", DatabaseConfig.pool_timeout_s)),
        ),
        queue=QueueConfig(
            default_priority=int(queue.get("default_priority", QueueConfig.default_priority)),
            max_attempts=int(queue.get("max_attempts", QueueConfig.max_attempts)),
            max_claim_count=int(queue.get("max_claim_count", QueueConfig.max_claim_count)),
            scheduling_policy=str(queue.get("scheduling_policy", QueueConfig.scheduling_policy)),
            lease_seconds=int(queue.get("lease_seconds", QueueConfig.lease_seconds)),
            heartbeat_interval_seconds=int(
                queue.get("heartbeat_interval_seconds", QueueConfig.heartbeat_interval_seconds)
            ),
            min_available_memory_fraction=float(
                queue.get("min_available_memory_fraction", QueueConfig.min_available_memory_fraction)
            ),
            retry_backoff_base_seconds=int(
                queue.get("retry_backoff_base_seconds", QueueConfig.retry_backoff_base_seconds)
            ),
            retry_backoff_max_seconds=int(
                queue.get("retry_backoff_max_seconds", QueueConfig.retry_backoff_max_seconds)
            ),
            retry_backoff_jitter_seconds=int(
                queue.get("retry_backoff_jitter_seconds", QueueConfig.retry_backoff_jitter_seconds)
            ),
        ),
        kvstore=KVStoreConfig(
            backend=str(kvstore.get("backend", KVStoreConfig.backend)),
            directory=Path(kvstore.get("directory", DEFAULT_KVSTORE_DIRECTORY)),
            hash_algorithm=str(kvstore.get("hash_algorithm", KVStoreConfig.hash_algorithm)),
            prefix_length=int(kvstore.get("prefix_length", KVStoreConfig.prefix_length)),
            max_db_bytes=int(kvstore.get("max_db_bytes", KVStoreConfig.max_db_bytes)),
            max_rows=int(kvstore.get("max_rows", KVStoreConfig.max_rows)),
            max_blob_bytes=int(kvstore.get("max_blob_bytes", KVStoreConfig.max_blob_bytes)),
        ),
        cold_storage=SkerryKVConfig(
            endpoint=str(cold_storage.get("endpoint", skerry_defaults.endpoint)),
            token=cold_storage.get("token", skerry_defaults.token),
            timeout_seconds=float(cold_storage.get("timeout_seconds", skerry_defaults.timeout_seconds)),
        ),
        hot_storage=SkerryKVConfig(
            endpoint=str(hot_storage.get("endpoint", skerry_defaults.endpoint)),
            token=hot_storage.get("token", skerry_defaults.token),
            timeout_seconds=float(hot_storage.get("timeout_seconds", skerry_defaults.timeout_seconds)),
        ),
        project_storage={
            project_id: SkerryKVConfig(
                endpoint=str(values["endpoint"]),
                token=values.get("token"),
                timeout_seconds=float(values.get("timeout_seconds", skerry_defaults.timeout_seconds)),
            )
            for project_id, values in project_storage.items()
        },
        file_browser=FileBrowserConfig(
            import_io_workers=int(file_browser.get("import_io_workers", FileBrowserConfig().import_io_workers)),
            root_path_kvstore=Path(
                file_browser.get(
                    "root_path_kvstore",
                    kvstore.get("directory", FileBrowserConfig.root_path_kvstore),
                )
            ),
            root_path_import_dir=Path(
                file_browser.get("root_path_import_dir", FileBrowserConfig.root_path_import_dir)
            ),
            allowed_root_paths=[
                Path(path)
                for path in file_browser.get(
                    "allowed_root_paths",
                    FileBrowserConfig.allowed_root_paths,
                )
            ],
        ),
        image_data_storage=ImageDataStorageConfig(
            encoding=image_data_storage.get("encoding", ImageDataStorageConfig.encoding),
            quality=int(image_data_storage.get("quality", ImageDataStorageConfig.quality)),
            allowed_encodings=_string_list(
                image_data_storage.get(
                    "allowed_encodings",
                    ImageDataStorageConfig().allowed_encodings,
                )
            ),
        ),
        api=APIConfig(
            host=str(api.get("host", APIConfig.host)),
            port=int(api.get("port", APIConfig.port)),
            root_path=str(api.get("root_path", APIConfig.root_path)),
            cors_allow_origin_regex=str(
                api.get("cors_allow_origin_regex", APIConfig.cors_allow_origin_regex)
            ),
        ),
        administration=AdministrationConfig(
            state_directory=Path(administration.get("state_directory", AdministrationConfig.state_directory)),
            worker_control_enabled=bool(administration.get("worker_control_enabled", AdministrationConfig.worker_control_enabled)),
            worker_limit=int(administration.get("worker_limit", AdministrationConfig.worker_limit)),
            ml_worker_limit=int(administration.get("ml_worker_limit", AdministrationConfig.ml_worker_limit)),
        ),
        oracle=OracleConfig(
            enabled=bool(oracle.get("enabled", OracleConfig.enabled)),
            base_url=str(oracle.get("base_url", OracleConfig.base_url)).rstrip("/"),
            default_mask_model=str(oracle.get("default_mask_model", OracleConfig.default_mask_model)),
            default_classification_model=str(
                oracle.get(
                    "default_classification_model",
                    OracleConfig.default_classification_model,
                )
            ),
            api_token=None if oracle.get("api_token") in {None, ""} else str(oracle["api_token"]),
            connect_timeout_seconds=float(oracle.get("connect_timeout_seconds", OracleConfig.connect_timeout_seconds)),
            read_timeout_seconds=float(oracle.get("read_timeout_seconds", OracleConfig.read_timeout_seconds)),
            max_items_per_request=int(oracle.get("max_items_per_request", OracleConfig.max_items_per_request)),
            max_payload_bytes=int(oracle.get("max_payload_bytes", OracleConfig.max_payload_bytes)),
            storage_read_window_items=int(oracle.get(
                "storage_read_window_items", oracle_defaults.storage_read_window_items,
            )),
            storage_read_request_items=int(oracle.get(
                "storage_read_request_items", oracle_defaults.storage_read_request_items,
            )),
            storage_read_request_bytes=int(oracle.get(
                "storage_read_request_bytes", oracle_defaults.storage_read_request_bytes,
            )),
            storage_read_concurrency=int(oracle.get(
                "storage_read_concurrency", oracle_defaults.storage_read_concurrency,
            )),
            max_concurrent_batches=int(oracle.get(
                "max_concurrent_batches", oracle_defaults.max_concurrent_batches,
            )),
            max_output_bytes_per_item=int(oracle.get("max_output_bytes_per_item", OracleConfig.max_output_bytes_per_item)),
            packed_classification_responses=bool(oracle.get(
                "packed_classification_responses", OracleConfig.packed_classification_responses,
            )),
            retry_attempts=int(oracle.get("retry_attempts", OracleConfig.retry_attempts)),
            max_pending_observations=int(oracle.get("max_pending_observations", OracleConfig.max_pending_observations)),
            max_rois_per_ml_claim=int(oracle.get("max_rois_per_ml_claim", OracleConfig.max_rois_per_ml_claim)),
            max_checkpoints_per_ml_claim=int(
                oracle.get("max_checkpoints_per_ml_claim", OracleConfig.max_checkpoints_per_ml_claim)
            ),
            recovery_poll_seconds=float(
                oracle.get("recovery_poll_seconds", OracleConfig.recovery_poll_seconds)
            ),
        ),
        auth=AuthConfig(
            enabled=bool(auth.get("enabled", AuthConfig.enabled)),
            session_ttl_seconds=int(
                auth.get("session_ttl_seconds", AuthConfig.session_ttl_seconds)
            ),
            dev_project_key=(
                None
                if auth.get("dev_project_key", AuthConfig.dev_project_key) is None
                else str(auth.get("dev_project_key", AuthConfig.dev_project_key))
            ),
            bootstrap_admin_username=auth.get(
                "bootstrap_admin_username",
                AuthConfig.bootstrap_admin_username,
            ),
            bootstrap_admin_password=auth.get(
                "bootstrap_admin_password",
                AuthConfig.bootstrap_admin_password,
            ),
            bootstrap_admin_display_name=auth.get(
                "bootstrap_admin_display_name",
                AuthConfig.bootstrap_admin_display_name,
            ),
        ),
        logging=LoggingConfig(
            log_path=Path(logging.get("log_path", LoggingConfig.log_path)),
            file_name=str(logging.get("file_name", LoggingConfig.file_name)),
            level=str(logging.get("level", LoggingConfig.level)).upper(),
            console=bool(logging.get("console", LoggingConfig.console)),
            max_bytes=int(logging.get("max_bytes", LoggingConfig.max_bytes)),
            backup_count=int(logging.get("backup_count", LoggingConfig.backup_count)),
            compression_level=int(logging.get("compression_level", LoggingConfig.compression_level)),
            rotation_interval_seconds=int(logging.get("rotation_interval_seconds", LoggingConfig.rotation_interval_seconds)),
            max_total_bytes=int(logging.get("max_total_bytes", LoggingConfig.max_total_bytes)),
            high_frequency_retention_days=int(logging.get("high_frequency_retention_days", LoggingConfig.high_frequency_retention_days)),
            job_event_retention_days=int(logging.get("job_event_retention_days", LoggingConfig.job_event_retention_days)),
            routine_log_retention_days=int(logging.get("routine_log_retention_days", LoggingConfig.routine_log_retention_days)),
            important_log_retention_days=int(logging.get("important_log_retention_days", LoggingConfig.important_log_retention_days)),
            cleanup_interval_seconds=int(logging.get("cleanup_interval_seconds", LoggingConfig.cleanup_interval_seconds)),
            cleanup_batch_size=int(logging.get("cleanup_batch_size", LoggingConfig.cleanup_batch_size)),
        ),
        artifacts=ArtifactsConfig(
            local_root=Path(artifacts.get("local_root", ArtifactsConfig.local_root)),
            project_archive_root=(
                Path(artifacts["project_archive_root"]) if artifacts.get("project_archive_root") else None
            ),
            plugins=ArtifactPluginsConfig(
                builtin_enabled=bool(
                    artifact_plugins.get(
                        "builtin_enabled",
                        ArtifactPluginsConfig.builtin_enabled,
                    )
                ),
                local_path=Path(
                    artifact_plugins.get("local_path", ArtifactPluginsConfig.local_path)
                ),
                metadata_filename=str(
                    artifact_plugins.get(
                        "metadata_filename",
                        ArtifactPluginsConfig.metadata_filename,
                    )
                ),
            ),
        ),
        processing=ProcessingConfig(
            mask_augmentation=MaskAugmentationProcessingConfig(
                enabled=bool(mask_augmentation.get("enabled", mask_defaults.enabled)),
                steps=_string_list(
                    mask_augmentation.get("steps", mask_defaults.steps)
                ),
                dilate_kernel_w=int(
                    mask_augmentation.get(
                        "dilate_kernel_w",
                        mask_defaults.dilate_kernel_w,
                    )
                ),
                dilate_kernel_h=int(
                    mask_augmentation.get(
                        "dilate_kernel_h",
                        mask_defaults.dilate_kernel_h,
                    )
                ),
                dilate_iterations=int(
                    mask_augmentation.get(
                        "dilate_iterations",
                        mask_defaults.dilate_iterations,
                    )
                ),
                erode_kernel_w=int(
                    mask_augmentation.get(
                        "erode_kernel_w",
                        mask_defaults.erode_kernel_w,
                    )
                ),
                erode_kernel_h=int(
                    mask_augmentation.get(
                        "erode_kernel_h",
                        mask_defaults.erode_kernel_h,
                    )
                ),
                erode_iterations=int(
                    mask_augmentation.get(
                        "erode_iterations",
                        mask_defaults.erode_iterations,
                    )
                ),
                open_kernel_w=int(
                    mask_augmentation.get(
                        "open_kernel_w",
                        mask_defaults.open_kernel_w,
                    )
                ),
                open_kernel_h=int(
                    mask_augmentation.get(
                        "open_kernel_h",
                        mask_defaults.open_kernel_h,
                    )
                ),
                open_iterations=int(
                    mask_augmentation.get(
                        "open_iterations",
                        mask_defaults.open_iterations,
                    )
                ),
                close_kernel_w=int(
                    mask_augmentation.get(
                        "close_kernel_w",
                        mask_defaults.close_kernel_w,
                    )
                ),
                close_kernel_h=int(
                    mask_augmentation.get(
                        "close_kernel_h",
                        mask_defaults.close_kernel_h,
                    )
                ),
                close_iterations=int(
                    mask_augmentation.get(
                        "close_iterations",
                        mask_defaults.close_iterations,
                    )
                ),
                fill_holes=bool(
                    mask_augmentation.get("fill_holes", mask_defaults.fill_holes)
                ),
                remove_small_components=bool(
                    mask_augmentation.get(
                        "remove_small_components",
                        mask_defaults.remove_small_components,
                    )
                ),
                min_component_area=float(
                    mask_augmentation.get(
                        "min_component_area",
                        mask_defaults.min_component_area,
                    )
                ),
                clear_border=bool(
                    mask_augmentation.get("clear_border", mask_defaults.clear_border)
                ),
            ),
            roi_assembly=RoiAssemblyProcessingConfig(
                method=str(roi_assembly.get("method", assembly_defaults.method)),
                connectivity=int(
                    roi_assembly.get("connectivity", assembly_defaults.connectivity)
                ),
            ),
            roi_filter=RoiFilterProcessingConfig(
                min_area=_optional_float(roi_filter.get("min_area", filter_defaults.min_area)),
                max_area=_optional_float(roi_filter.get("max_area", filter_defaults.max_area)),
                min_perimeter=_optional_float(
                    roi_filter.get("min_perimeter", filter_defaults.min_perimeter)
                ),
                max_perimeter=_optional_float(
                    roi_filter.get("max_perimeter", filter_defaults.max_perimeter)
                ),
                min_width=_optional_float(roi_filter.get("min_width", filter_defaults.min_width)),
                max_width=_optional_float(roi_filter.get("max_width", filter_defaults.max_width)),
                min_height=_optional_float(roi_filter.get("min_height", filter_defaults.min_height)),
                max_height=_optional_float(roi_filter.get("max_height", filter_defaults.max_height)),
                min_width_plus_height=_optional_float(
                    roi_filter.get(
                        "min_width_plus_height",
                        filter_defaults.min_width_plus_height,
                    )
                ),
                max_width_plus_height=_optional_float(
                    roi_filter.get(
                        "max_width_plus_height",
                        filter_defaults.max_width_plus_height,
                    )
                ),
            ),
            roi_recording=RoiRecordingProcessingConfig(
                padding=int(
                    roi_recording.get("padding", recording_defaults.padding)
                ),
                small_roi_encoding=str(
                    roi_recording.get("small_roi_encoding", recording_defaults.small_roi_encoding)
                ),
                large_roi_encoding=str(
                    roi_recording.get("large_roi_encoding", recording_defaults.large_roi_encoding)
                ),
                large_roi_min_pixels=int(
                    roi_recording.get("large_roi_min_pixels", recording_defaults.large_roi_min_pixels)
                ),
                roi_quality=int(
                    roi_recording.get("roi_quality", recording_defaults.roi_quality)
                ),
                mask_encoding=str(
                    roi_recording.get("mask_encoding", recording_defaults.mask_encoding)
                ),
                always_store_mask=bool(
                    roi_recording.get(
                        "always_store_mask",
                        recording_defaults.always_store_mask,
                    )
                ),
                store_roi_payload_min_area=_optional_float(
                    roi_recording.get(
                        "store_roi_payload_min_area",
                        recording_defaults.store_roi_payload_min_area,
                    )
                ),
                store_roi_payload_min_width=_optional_float(
                    roi_recording.get(
                        "store_roi_payload_min_width",
                        recording_defaults.store_roi_payload_min_width,
                    )
                ),
                store_roi_payload_min_height=_optional_float(
                    roi_recording.get(
                        "store_roi_payload_min_height",
                        recording_defaults.store_roi_payload_min_height,
                    )
                ),
                store_roi_payload_min_width_plus_height=_optional_float(
                    roi_recording.get(
                        "store_roi_payload_min_width_plus_height",
                        recording_defaults.store_roi_payload_min_width_plus_height,
                    )
                ),
            ),
            video_ingest=VideoIngestProcessingConfig(
                n_tile=int(video_ingest.get("n_tile", VideoIngestProcessingConfig.n_tile)),
                prefer_software_decode=bool(
                    video_ingest.get(
                        "prefer_software_decode",
                        VideoIngestProcessingConfig.prefer_software_decode,
                    )
                ),
                opencv_threads=max(
                    1,
                    int(
                        video_ingest.get(
                            "opencv_threads",
                            VideoIngestProcessingConfig.opencv_threads,
                        )
                    ),
                ),
                decoder_threads=max(
                    1,
                    int(
                        video_ingest.get(
                            "decoder_threads",
                            VideoIngestProcessingConfig.decoder_threads,
                        )
                    ),
                ),
            ),
            flatfield=FlatfieldProcessingConfig(
                flatfield_correction=bool(
                    flatfield.get("flatfield_correction", FlatfieldProcessingConfig.flatfield_correction)
                ),
                flatfield_q=float(flatfield.get("flatfield_q", FlatfieldProcessingConfig.flatfield_q)),
                flatfield_axis=int(flatfield.get("flatfield_axis", FlatfieldProcessingConfig.flatfield_axis)),
                background_window_stride=int(
                    flatfield.get(
                        "background_window_stride",
                        FlatfieldProcessingConfig.background_window_stride,
                    )
                ),
                background_window_width=int(
                    flatfield.get(
                        "background_window_width",
                        FlatfieldProcessingConfig.background_window_width,
                    )
                ),
                flatfield_min_field_value=float(
                    flatfield.get(
                        "flatfield_min_field_value",
                        FlatfieldProcessingConfig.flatfield_min_field_value,
                    )
                ),
                flatfield_max_field_value=_optional_float(
                    flatfield.get(
                        "flatfield_max_field_value",
                        FlatfieldProcessingConfig.flatfield_max_field_value,
                    )
                ),
            ),
            thresholding=ThresholdingProcessingConfig(
                method=str(thresholding.get("method", ThresholdingProcessingConfig.method)),
                manual_threshold=float(
                    thresholding.get("manual_threshold", ThresholdingProcessingConfig.manual_threshold)
                ),
                thresholding_maximum_value=float(
                    thresholding.get(
                        "thresholding_maximum_value",
                        ThresholdingProcessingConfig.thresholding_maximum_value,
                    )
                ),
                bounded_otsu_min_contrast=float(
                    thresholding.get(
                        "bounded_otsu_min_contrast",
                        ThresholdingProcessingConfig.bounded_otsu_min_contrast,
                    )
                ),
                bounded_otsu_max_foreground_fraction=float(
                    thresholding.get(
                        "bounded_otsu_max_foreground_fraction",
                        ThresholdingProcessingConfig.bounded_otsu_max_foreground_fraction,
                    )
                ),
                canny_enabled=bool(thresholding.get("canny_enabled", ThresholdingProcessingConfig.canny_enabled)),
                canny_low_threshold=float(
                    thresholding.get("canny_low_threshold", ThresholdingProcessingConfig.canny_low_threshold)
                ),
                canny_high_threshold=float(
                    thresholding.get("canny_high_threshold", ThresholdingProcessingConfig.canny_high_threshold)
                ),
                canny_blur_kernel=int(
                    thresholding.get("canny_blur_kernel", ThresholdingProcessingConfig.canny_blur_kernel)
                ),
                adaptive_block_size=int(
                    thresholding.get("adaptive_block_size", ThresholdingProcessingConfig.adaptive_block_size)
                ),
                adaptive_c=float(thresholding.get("adaptive_c", ThresholdingProcessingConfig.adaptive_c)),
                percentile_background_percentile=float(
                    thresholding.get(
                        "percentile_background_percentile",
                        ThresholdingProcessingConfig.percentile_background_percentile,
                    )
                ),
                percentile_min_contrast=float(
                    thresholding.get(
                        "percentile_min_contrast",
                        ThresholdingProcessingConfig.percentile_min_contrast,
                    )
                ),
                hysteresis_low_threshold=float(
                    thresholding.get(
                        "hysteresis_low_threshold",
                        ThresholdingProcessingConfig.hysteresis_low_threshold,
                    )
                ),
                hysteresis_high_threshold=float(
                    thresholding.get(
                        "hysteresis_high_threshold",
                        ThresholdingProcessingConfig.hysteresis_high_threshold,
                    )
                ),
                hysteresis_connectivity=int(
                    thresholding.get(
                        "hysteresis_connectivity",
                        ThresholdingProcessingConfig.hysteresis_connectivity,
                    )
                ),
                sobel_percentile=float(
                    thresholding.get("sobel_percentile", ThresholdingProcessingConfig.sobel_percentile)
                ),
                sobel_threshold=(
                    None
                    if thresholding.get("sobel_threshold", ThresholdingProcessingConfig.sobel_threshold) is None
                    else float(thresholding["sobel_threshold"])
                ),
                sobel_kernel_size=int(
                    thresholding.get("sobel_kernel_size", ThresholdingProcessingConfig.sobel_kernel_size)
                ),
            ),
            preprocessing=PreprocessingConfig(
                apply_mask=bool(preprocessing.get("apply_mask", PreprocessingConfig.apply_mask)),
                mask_path=preprocessing.get("mask_path", PreprocessingConfig.mask_path),
                adaptive_background_subtraction=bool(
                    preprocessing.get(
                        "adaptive_background_subtraction",
                        PreprocessingConfig.adaptive_background_subtraction,
                    )
                ),
                adaptive_background_period=int(
                    preprocessing.get(
                        "adaptive_background_period",
                        PreprocessingConfig.adaptive_background_period,
                    )
                ),
                background_window_stride=int(
                    preprocessing.get(
                        "background_window_stride",
                        PreprocessingConfig().background_window_stride,
                    )
                ),
                background_window_width=int(
                    preprocessing.get(
                        "background_window_width",
                        PreprocessingConfig().background_window_width,
                    )
                ),
                background_correction=bool(
                    preprocessing.get("background_correction", PreprocessingConfig.background_correction)
                ),
                background_min_field_value=float(
                    preprocessing.get(
                        "background_min_field_value",
                        PreprocessingConfig.background_min_field_value,
                    )
                ),
                background_max_field_value=_optional_float(
                    preprocessing.get(
                        "background_max_field_value",
                        PreprocessingConfig.background_max_field_value,
                    )
                ),
                invert_intensity=bool(
                    preprocessing.get("invert_intensity", PreprocessingConfig.invert_intensity)
                ),
                crop_enabled=bool(preprocessing.get("crop_enabled", PreprocessingConfig.crop_enabled)),
                crop_x=_optional_int(preprocessing.get("crop_x", PreprocessingConfig.crop_x)),
                crop_y=_optional_int(preprocessing.get("crop_y", PreprocessingConfig.crop_y)),
                crop_w=_optional_int(preprocessing.get("crop_w", PreprocessingConfig.crop_w)),
                crop_h=_optional_int(preprocessing.get("crop_h", PreprocessingConfig.crop_h)),
            ),
            frame_storage=FrameStorageProcessingConfig(
                image_encoding=frame_storage.get(
                    "image_encoding",
                    image_data_storage.get("encoding", FrameStorageProcessingConfig.image_encoding),
                ),
                image_quality=int(
                    frame_storage.get(
                        "image_quality",
                        image_data_storage.get("quality", FrameStorageProcessingConfig.image_quality),
                    )
                ),
            ),
            thumbhash=ThumbhashProcessingConfig(
                max_dim=int(thumbhash.get("max_dim", ThumbhashProcessingConfig.max_dim)),
            ),
            roi_refinement=RoiRefinementProcessingConfig(
                default_method=str(
                    roi_refinement.get(
                        "default_method", RoiRefinementProcessingConfig.default_method
                    )
                ),
                max_iterations=int(
                    roi_refinement.get(
                        "max_iterations",
                        RoiRefinementProcessingConfig.max_iterations,
                    )
                ),
                expansion_pixels=_optional_int(
                    roi_refinement.get(
                        "expansion_pixels",
                        RoiRefinementProcessingConfig.expansion_pixels,
                    )
                ),
                edge_touch_margin=int(
                    roi_refinement.get(
                        "edge_touch_margin",
                        RoiRefinementProcessingConfig.edge_touch_margin,
                    )
                ),
                encoding=roi_refinement.get("encoding", RoiRefinementProcessingConfig.encoding),
                overlap_reconciliation_enabled=bool(
                    roi_refinement.get(
                        "overlap_reconciliation_enabled",
                        RoiRefinementProcessingConfig.overlap_reconciliation_enabled,
                    )
                ),
                overlap_iou_threshold=float(
                    roi_refinement.get(
                        "overlap_iou_threshold",
                        RoiRefinementProcessingConfig.overlap_iou_threshold,
                    )
                ),
                overlap_containment_threshold=float(
                    roi_refinement.get(
                        "overlap_containment_threshold",
                        RoiRefinementProcessingConfig.overlap_containment_threshold,
                    )
                ),
                residual_discovery_enabled=bool(
                    roi_refinement.get(
                        "residual_discovery_enabled",
                        RoiRefinementProcessingConfig.residual_discovery_enabled,
                    )
                ),
                residual_max_iterations=int(
                    roi_refinement.get(
                        "residual_max_iterations",
                        RoiRefinementProcessingConfig.residual_max_iterations,
                    )
                ),
                residual_roi_assembly_method=roi_refinement.get(
                    "residual_roi_assembly_method",
                    RoiRefinementProcessingConfig.residual_roi_assembly_method,
                ),
                residual_roi_assembly_connectivity=int(
                    roi_refinement.get(
                        "residual_roi_assembly_connectivity",
                        RoiRefinementProcessingConfig.residual_roi_assembly_connectivity,
                    )
                ),
                residual_min_area=_optional_float(
                    roi_refinement.get(
                        "residual_min_area",
                        RoiRefinementProcessingConfig.residual_min_area,
                    )
                ),
                residual_min_width=_optional_float(
                    roi_refinement.get(
                        "residual_min_width",
                        RoiRefinementProcessingConfig.residual_min_width,
                    )
                ),
                residual_min_height=_optional_float(
                    roi_refinement.get(
                        "residual_min_height",
                        RoiRefinementProcessingConfig.residual_min_height,
                    )
                ),
                residual_min_width_plus_height=_optional_float(
                    roi_refinement.get(
                        "residual_min_width_plus_height",
                        RoiRefinementProcessingConfig.residual_min_width_plus_height,
                    )
                ),
                residual_padding=_optional_int(
                    roi_refinement.get(
                        "residual_padding",
                        RoiRefinementProcessingConfig.residual_padding,
                    )
                ),
                heuristic_gradient_percentile=float(
                    roi_refinement.get(
                        "heuristic_gradient_percentile",
                        RoiRefinementProcessingConfig.heuristic_gradient_percentile,
                    )
                ),
                heuristic_axis_exclusion_degrees=float(
                    roi_refinement.get(
                        "heuristic_axis_exclusion_degrees",
                        RoiRefinementProcessingConfig.heuristic_axis_exclusion_degrees,
                    )
                ),
                heuristic_max_growth_pixels=int(
                    roi_refinement.get(
                        "heuristic_max_growth_pixels",
                        RoiRefinementProcessingConfig.heuristic_max_growth_pixels,
                    )
                ),
                v2_max_growth_pixels=int(
                    roi_refinement.get(
                        "v2_max_growth_pixels",
                        RoiRefinementProcessingConfig.v2_max_growth_pixels,
                    )
                ),
                v2_threshold_step=float(
                    roi_refinement.get(
                        "v2_threshold_step",
                        RoiRefinementProcessingConfig.v2_threshold_step,
                    )
                ),
                v2_minimum_foreground_intensity=_optional_float(
                    roi_refinement.get(
                        "v2_minimum_foreground_intensity",
                        RoiRefinementProcessingConfig.v2_minimum_foreground_intensity,
                    )
                ),
                v2_minimum_boundary_coverage=float(
                    roi_refinement.get(
                        "v2_minimum_boundary_coverage",
                        RoiRefinementProcessingConfig.v2_minimum_boundary_coverage,
                    )
                ),
                v2_stable_area_growth_ratio=float(
                    roi_refinement.get(
                        "v2_stable_area_growth_ratio",
                        RoiRefinementProcessingConfig.v2_stable_area_growth_ratio,
                    )
                ),
                v3_max_growth_pixels=int(roi_refinement.get("v3_max_growth_pixels", RoiRefinementProcessingConfig.v3_max_growth_pixels)),
                v3_foreground_fraction=float(roi_refinement.get("v3_foreground_fraction", RoiRefinementProcessingConfig.v3_foreground_fraction)),
                v3_intensity_weight=float(roi_refinement.get("v3_intensity_weight", RoiRefinementProcessingConfig.v3_intensity_weight)),
                v3_boundary_weight=float(roi_refinement.get("v3_boundary_weight", RoiRefinementProcessingConfig.v3_boundary_weight)),
                v3_growth_penalty=float(roi_refinement.get("v3_growth_penalty", RoiRefinementProcessingConfig.v3_growth_penalty)),
                v3_gradient_sigma=_optional_float(roi_refinement.get("v3_gradient_sigma", RoiRefinementProcessingConfig.v3_gradient_sigma)),
                v3_max_graph_pixels=int(roi_refinement.get("v3_max_graph_pixels", RoiRefinementProcessingConfig.v3_max_graph_pixels)),
            ),
            roi_continuity=RoiContinuityProcessingConfig(
                enabled=bool(
                    roi_continuity.get("enabled", RoiContinuityProcessingConfig.enabled)
                ),
                require_line_scan_metadata=bool(
                    roi_continuity.get(
                        "require_line_scan_metadata",
                        RoiContinuityProcessingConfig.require_line_scan_metadata,
                    )
                ),
                scan_axis=str(
                    roi_continuity.get("scan_axis", RoiContinuityProcessingConfig.scan_axis)
                ),
                boundary_band_pixels=int(
                    roi_continuity.get(
                        "boundary_band_pixels",
                        RoiContinuityProcessingConfig.boundary_band_pixels,
                    )
                ),
                max_frame_gap=int(
                    roi_continuity.get(
                        "max_frame_gap", RoiContinuityProcessingConfig.max_frame_gap
                    )
                ),
                min_link_score=float(
                    roi_continuity.get(
                        "min_link_score", RoiContinuityProcessingConfig.min_link_score
                    )
                ),
            ),
        ),
    )


def _optional_int(value: Any) -> int | None:
    return None if value is None else int(value)


def _optional_float(value: Any) -> float | None:
    return None if value is None else float(value)


def _string_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        return [str(item) for item in value]
    if isinstance(value, tuple):
        return [str(item) for item in value]
    raise ValueError("Config list value must be a string, list, or tuple.")
