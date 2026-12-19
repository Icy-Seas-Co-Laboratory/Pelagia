import pytest

from Pelagia.config import CoreConfig
from Pelagia.services.context import AppContext
from Pelagia.services.processing_queue import (
    PREPROCESS_FRAMES_PER_JOB,
    PREPROCESS_INPUT_BYTES_PER_JOB,
    ROI_REFINEMENT_DETECTIONS_PER_JOB,
    ROI_REFINEMENT_INPUT_BYTES_PER_JOB,
    SEGMENT_FRAMES_PER_JOB,
    SEGMENT_INPUT_BYTES_PER_JOB,
    PreprocessQueueRequest,
    ProcessingSeriesRequest,
    ProcessingSubmissionService,
    ProcessingQueueService,
    batch_processing_units_by_limit,
)
from Pelagia.storage.postgres import PostgresRepository, _initial_job_progress


def test_dispatcher_releases_due_reservations_and_drains_full_batches(monkeypatch):
    clock = [100.0]
    monkeypatch.setattr("Pelagia.services.processing_queue.monotonic", lambda: clock[0])

    class Repository:
        terminal = 0
        releases = 0
        released = 0

        def reconcile_processing_submissions(self, *, limit):
            return self.terminal

        def release_terminal_processing_submission_reservations(self, *, limit):
            self.releases += 1
            return self.released

        def claim_processing_submission(self, *, lease_seconds):
            return None

    repo = Repository()
    service = ProcessingSubmissionService(AppContext(config=CoreConfig(), repository=repo))
    service.dispatch()
    clock[0] += 59
    service.dispatch()
    assert repo.releases == 1
    clock[0] += 1
    service.dispatch()
    assert repo.releases == 2

    repo.terminal = 1
    repo.released = 50_000
    service.dispatch()
    repo.terminal = 0
    repo.released = 8
    service.dispatch()
    service.dispatch()
    assert repo.releases == 4


class QueueRepository:
    def __init__(self):
        self.created = []

    def plan_preprocess_frames(self, *, project_id, filters):
        assert project_id == "project-1"
        return [
            {"frame_id": "frame-b", "asset_id": "asset-2", "run_id": "run-2", "frame_index": 1, "payload_ref": "z-key", "payload_shape": [10, 10], "payload_dtype": "uint8"},
            {"frame_id": "frame-a", "asset_id": "asset-1", "run_id": "run-1", "frame_index": 1, "payload_ref": "a-key", "payload_shape": [10, 10], "payload_dtype": "uint8"},
            {"frame_id": "frame-c", "asset_id": "asset-1", "run_id": "run-1", "frame_index": 2, "payload_ref": "a-key", "payload_shape": [10, 10], "payload_dtype": "uint8"},
        ]

    def create_preprocess_jobs(
        self,
        *,
        project_id,
        jobs,
        eligible_statuses,
        priority,
        submitted_by_user_id=None,
        submitted_by_username=None,
    ):
        assert eligible_statuses == ["unknown", "failed", "cancelled"]
        self.created = jobs
        return [{"id": f"job-{index}"} for index, _ in enumerate(jobs, start=1)]

    def plan_segment_frames(self, *, project_id, filters, payload_kind):
        return self.plan_preprocess_frames(project_id=project_id, filters=filters)

    def plan_roi_refinement_detections(self, *, project_id, filters, frame_payload_kind="preprocessed"):
        return [
            {"detection_id": "det-2", "frame_id": "frame-b", "asset_id": "asset-2", "run_id": "run-2", "roi_index": 0, "bbox_w": 10, "bbox_h": 10, "has_roi_payload": True, "roi_shape": [10, 10], "roi_dtype": "uint8", "has_mask_payload": True, "mask_shape": [10, 10], "mask_dtype": "uint8", "frame_payload_shape": [20, 20], "frame_payload_dtype": "uint8"},
            {"detection_id": "det-1", "frame_id": "frame-a", "asset_id": "asset-1", "run_id": "run-1", "roi_index": 1, "bbox_w": 10, "bbox_h": 10, "has_roi_payload": True, "roi_shape": [10, 10], "roi_dtype": "uint8", "has_mask_payload": True, "mask_shape": [10, 10], "mask_dtype": "uint8", "frame_payload_shape": [20, 20], "frame_payload_dtype": "uint8"},
        ]

    def create_job(self, stage, **kwargs):
        self.created.append({"stage": stage, **kwargs})
        return {"id": f"job-{len(self.created)}"}


def test_processing_queue_api_request_rejects_client_batch_controls():
    from Pelagia.api.routes.processing import ProcessingQueueRequest

    with pytest.raises(ValueError, match="batch"):
        ProcessingQueueRequest(stage="preprocess_frames", batch={"max_units": 1})


def test_processing_series_api_request_rejects_nonexistent_auto_retry_policy():
    from Pelagia.api.routes.processing import ProcessingSeriesRequest

    with pytest.raises(ValueError, match="retry_failed"):
        ProcessingSeriesRequest(
            steps=[{"stage": "segment"}],
            preset_snapshot={"preset_id": "preset-1"},
            failure_policy="retry_failed",
        )


def test_processing_queue_refinement_state_filters_match_frontend_contract():
    refined = PostgresRepository._candidate_refinement_state_clause(
        schema="pelagia",
        refinement_states=["refined"],
    )
    unrefined = PostgresRepository._candidate_refinement_state_clause(
        schema="pelagia",
        refinement_states=["unrefined"],
    )
    both = PostgresRepository._candidate_refinement_state_clause(
        schema="pelagia",
        refinement_states=["refined", "unrefined"],
    )
    default = PostgresRepository._candidate_refinement_state_clause(
        schema="pelagia",
        refinement_states=None,
    )

    assert refined is not None
    assert refined.startswith("EXISTS")
    assert unrefined is not None
    assert unrefined.startswith("NOT EXISTS")
    assert both is None
    assert default == unrefined


@pytest.mark.parametrize(
    "filters, message",
    [
        ({"min_area": -1}, "greater than or equal to 0"),
        ({"min_area": 10, "max_area": 9}, "min_area must be less than or equal"),
        ({"max_area": float("inf")}, "must be finite"),
    ],
)
def test_processing_queue_request_validates_refinement_bbox_area_range(filters, message):
    from Pelagia.api.routes.processing import ProcessingQueueRequest

    with pytest.raises(ValueError, match=message):
        ProcessingQueueRequest(stage="roi_refinement", filters=filters)


def test_refinement_bbox_area_predicate_uses_inclusive_bbox_area_in_px_squared():
    clauses, params = PostgresRepository._candidate_bbox_area_clauses(
        min_area=4,
        max_area=25,
    )

    assert clauses == [
        "(detections.bbox_w::double precision * detections.bbox_h) >= %s",
        "(detections.bbox_w::double precision * detections.bbox_h) <= %s",
    ]
    assert params == [4.0, 25.0]


def test_preprocess_queue_orders_frames_by_asset_and_frame_with_backend_batch_limit():
    repository = QueueRepository()
    service = ProcessingQueueService(AppContext(config=CoreConfig(), repository=repository))

    result = service.queue_preprocess(
        PreprocessQueueRequest(filters={}, options={"flatfield_correction": True}),
        project_id="project-1",
    )

    assert result["ordering"] == "asset_frame"
    assert result["max_units_per_job"] == PREPROCESS_FRAMES_PER_JOB
    assert result["batch_sizes"] == [3]
    assert result["job_ids"] == ["job-1"]
    assert repository.created[0]["frame_ids"] == ["frame-a", "frame-c", "frame-b"]
    assert repository.created[0]["asset_id"] is None
    assert repository.created[0]["run_id"] is None


def test_preprocess_queue_dry_run_does_not_create_jobs():
    repository = QueueRepository()
    service = ProcessingQueueService(AppContext(config=CoreConfig(), repository=repository))

    result = service.queue_preprocess(
        PreprocessQueueRequest(filters={}, options={}, dry_run=True),
        project_id="project-1",
    )

    assert result["matched_count"] == 3
    assert result["job_count"] == 1
    assert "job_ids" not in result
    assert repository.created == []


def test_preprocess_queue_resolves_each_requested_asset():
    class MultiAssetRepository(QueueRepository):
        def __init__(self):
            super().__init__()
            self.asset_filters = []

        def plan_preprocess_frames(self, *, project_id, filters):
            self.asset_filters.append(filters.get("asset_id"))
            return []

    repository = MultiAssetRepository()
    service = ProcessingQueueService(AppContext(config=CoreConfig(), repository=repository))

    service.queue_preprocess(
        PreprocessQueueRequest(filters={"asset_ids": ["asset-1", "asset-2"]}, options={}, dry_run=True),
        project_id="project-1",
    )

    assert repository.asset_filters == ["asset-1", "asset-2"]


def test_segment_and_refinement_queue_apply_stage_specific_ordering():
    repository = QueueRepository()
    service = ProcessingQueueService(AppContext(config=CoreConfig(), repository=repository))

    segment = service.queue_segment(
        PreprocessQueueRequest(filters={}, options={"frame_payload_kind": "preprocessed"}),
        project_id="project-1",
    )
    refinement = service.queue_roi_refinement(
        PreprocessQueueRequest(filters={}, options={}),
        project_id="project-1",
    )

    assert segment["ordering"] == "asset_frame"
    assert segment["max_units_per_job"] == SEGMENT_FRAMES_PER_JOB
    segment_job = next(job for job in repository.created if job["stage"] == "segment")
    assert segment_job["payload"]["frame_ids"] == ["frame-a", "frame-c", "frame-b"]
    assert refinement["ordering"] == "candidate_generation"
    assert refinement["max_units_per_job"] == ROI_REFINEMENT_DETECTIONS_PER_JOB
    assert refinement["job_count"] == 1
    refinement_payloads = [job["payload"] for job in repository.created if job["stage"] == "roi_refinement"]
    assert refinement_payloads[0]["detection_ids"] == ["det-1", "det-2"]


def test_queue_stage_batch_limits_are_controlled_by_the_backend():
    class LargeQueueRepository(QueueRepository):
        def plan_preprocess_frames(self, *, project_id, filters):
            return [
                {
                    "frame_id": f"frame-{index}",
                    "asset_id": "asset-1",
                    "run_id": "run-1",
                    "frame_index": index,
                    "payload_ref": "payload-1",
                    "payload_shape": [10, 10],
                    "payload_dtype": "uint8",
                }
                for index in range(PREPROCESS_FRAMES_PER_JOB + 1)
            ]

        def plan_segment_frames(self, *, project_id, filters, payload_kind):
            return self.plan_preprocess_frames(project_id=project_id, filters=filters)

        def plan_roi_refinement_detections(self, *, project_id, filters, frame_payload_kind="preprocessed"):
            return [
                {
                    "detection_id": f"detection-{index}",
                    "frame_id": f"frame-{index}",
                    "asset_id": "asset-1",
                    "run_id": "run-1",
                    "roi_index": 0,
                    "bbox_w": 10,
                    "bbox_h": 10,
                    "has_roi_payload": True,
                    "roi_shape": [10, 10],
                    "roi_dtype": "uint8",
                    "has_mask_payload": True,
                    "mask_shape": [10, 10],
                    "mask_dtype": "uint8",
                    "frame_payload_shape": [20, 20],
                    "frame_payload_dtype": "uint8",
                }
                for index in range(ROI_REFINEMENT_DETECTIONS_PER_JOB + 1)
            ]

    service = ProcessingQueueService(AppContext(config=CoreConfig(), repository=LargeQueueRepository()))
    request = PreprocessQueueRequest(filters={}, options={}, dry_run=True)

    preprocess = service.queue_preprocess(request, project_id="project-1")
    segment = service.queue_segment(request, project_id="project-1")
    refinement = service.queue_roi_refinement(request, project_id="project-1")

    assert preprocess["batch_sizes"] == [PREPROCESS_FRAMES_PER_JOB, 1]
    assert segment["batch_sizes"] == [SEGMENT_FRAMES_PER_JOB, 1]
    assert refinement["batch_sizes"] == [ROI_REFINEMENT_DETECTIONS_PER_JOB, 1]


def test_byte_batch_limit_splits_frames_and_keeps_unknown_or_oversized_units_alone():
    units = [
        {"id": "first", "input_bytes": 600_000_000},
        {"id": "second", "input_bytes": 600_000_000},
        {"id": "unknown", "input_bytes": None},
        {"id": "oversized", "input_bytes": 1_000_000_001},
        {"id": "final", "input_bytes": 1},
    ]

    batches = batch_processing_units_by_limit(units, 1_000, PREPROCESS_INPUT_BYTES_PER_JOB)

    assert [[unit["id"] for unit in batch] for batch in batches] == [
        ["first"], ["second"], ["unknown"], ["oversized"], ["final"],
    ]


def test_frame_queue_reports_decoded_byte_limits():
    repository = QueueRepository()
    service = ProcessingQueueService(AppContext(config=CoreConfig(), repository=repository))

    preprocess = service.queue_preprocess(
        PreprocessQueueRequest(filters={}, options={}, dry_run=True), project_id="project-1",
    )
    segment = service.queue_segment(
        PreprocessQueueRequest(filters={}, options={}, dry_run=True), project_id="project-1",
    )

    assert preprocess["max_input_bytes_per_job"] == PREPROCESS_INPUT_BYTES_PER_JOB
    assert segment["max_input_bytes_per_job"] == SEGMENT_INPUT_BYTES_PER_JOB


def test_roi_refinement_byte_budget_excludes_expansion_frames(monkeypatch):
    import Pelagia.services.processing_queue as processing_queue

    class RoiRepository(QueueRepository):
        def plan_roi_refinement_detections(self, *, project_id, filters, frame_payload_kind="preprocessed"):
            return [
                {
                    "detection_id": f"detection-{index}", "frame_id": frame_id,
                    "asset_id": "asset-1", "run_id": "run-1", "roi_index": index, "bbox_w": 10, "bbox_h": 1,
                    "has_roi_payload": True, "roi_shape": [10], "roi_dtype": "uint8",
                    "has_mask_payload": False, "frame_payload_shape": [80], "frame_payload_dtype": "uint8",
                }
                for index, frame_id in enumerate(("frame-a", "frame-a", "frame-b"))
            ]

    monkeypatch.setattr(processing_queue, "ROI_REFINEMENT_INPUT_BYTES_PER_JOB", 120)
    service = ProcessingQueueService(AppContext(config=CoreConfig(), repository=RoiRepository()))

    result = service.queue_roi_refinement(
        PreprocessQueueRequest(filters={}, options={}, dry_run=True), project_id="project-1",
    )

    # Each crop and reconstructed mask costs 20 bytes; expansion frames are excluded.
    assert result["batch_sizes"] == [3]
    assert result["max_input_bytes_per_job"] == 120
    assert ROI_REFINEMENT_INPUT_BYTES_PER_JOB == 100_000_000


def test_initial_job_progress_counts_queued_frame_and_roi_units():
    frame_progress = _initial_job_progress(
        "segment",
        "queued",
        {"frame_ids": ["frame-1", "frame-2", "frame-1"]},
    )
    roi_progress = _initial_job_progress(
        "roi_refinement",
        "queued",
        {"detection_ids": ["roi-1", "roi-2", "roi-2"]},
    )

    assert frame_progress["unit"] == "frames"
    assert frame_progress["total"] == 2
    assert frame_progress["completed"] == 0
    assert roi_progress["unit"] == "rois"
    assert roi_progress["total"] == 2
    assert roi_progress["completed"] == 0


class SeriesRepository(QueueRepository):
    def __init__(self, *, empty_first=False):
        super().__init__()
        self.empty_first = empty_first
        self.series = None
        self.steps = []
        self.attached = []
        self.claims = 0
        self.project_ids = []

    def create_processing_series(self, *, project_id, steps, **kwargs):
        self.project_ids.append(project_id)
        self.steps = [dict(step, id=f"step-{index}", series_id="series-1", status="queued") for index, step in enumerate(steps)]
        self.series = {"id": "series-1", "project_id": project_id, "status": "queued", "failure_policy": kwargs["failure_policy"]}
        return {**self.series, "steps": self.steps}

    def get_processing_series(self, series_id, *, project_id=None):
        if self.series is None or series_id != "series-1" or (project_id and project_id != self.series["project_id"]):
            return None
        return {**self.series, "steps": self.steps}

    def claim_processing_series_step(self, series_id, *, project_id):
        self.project_ids.append(project_id)
        if project_id != self.series["project_id"]:
            return None
        for step in self.steps:
            if step["status"] == "queued":
                step["status"] = "planning"
                self.claims += 1
                return step
        return None

    def attach_processing_work_units(self, *, series_id, step_id, job_ids, matched_count):
        self.attached.append((step_id, list(job_ids), matched_count))
        step = next(step for step in self.steps if step["id"] == step_id)
        step["status"] = "active" if job_ids else "skipped"

    def advance_processing_series_for_job(self, job_id):
        return {"series_id": "series-1", "step_id": "step-0", "ready": True, "failed": False}


def test_series_plans_first_step_and_preserves_project_scope():
    repository = SeriesRepository()
    service = ProcessingQueueService(AppContext(config=CoreConfig(), repository=repository))

    series = service.create_series(
        ProcessingSeriesRequest(
            steps=({"stage": "preprocess_frames", "filters": {}, "options": {}},),
            selection={"asset_ids": ["asset-1"]},
        ),
        project_id="project-1",
    )

    assert series["id"] == "series-1"
    assert repository.project_ids == ["project-1", "project-1"]
    assert repository.attached == [("step-0", ["job-1"], 3)]
    assert service.advance_series("series-1", project_id="other-project") is None


def test_series_no_candidate_step_is_skipped_and_next_step_is_planned():
    class EmptyPreprocessSeriesRepository(SeriesRepository):
        def plan_preprocess_frames(self, *, project_id, filters):
            return []

    repository = EmptyPreprocessSeriesRepository()
    service = ProcessingQueueService(AppContext(config=CoreConfig(), repository=repository))
    service.create_series(
        ProcessingSeriesRequest(steps=(
            {"stage": "preprocess_frames", "filters": {}, "options": {}},
            {"stage": "segment", "filters": {}, "options": {}},
        ), selection={"asset_ids": ["asset-1"]}), project_id="project-1",
    )

    assert repository.attached[0] == ("step-0", [], 0)
    assert repository.attached[1][0] == "step-1"
    assert repository.steps[0]["status"] == "skipped"


def test_series_rejects_noncanonical_processing_order():
    repository = SeriesRepository()
    service = ProcessingQueueService(AppContext(config=CoreConfig(), repository=repository))

    with pytest.raises(ValueError, match="canonical Pelagia order"):
        service.create_series(
            ProcessingSeriesRequest(steps=(
                {"stage": "segment", "filters": {}, "options": {}},
                {"stage": "preprocess_frames", "filters": {}, "options": {}},
            ), selection={"asset_ids": ["asset-1"]}),
            project_id="project-1",
        )


def test_completion_director_is_idempotent_after_a_series_job():
    repository = SeriesRepository()
    service = ProcessingQueueService(AppContext(config=CoreConfig(), repository=repository))
    service.create_series(
        ProcessingSeriesRequest(
            steps=({"stage": "preprocess_frames", "filters": {}, "options": {}},),
            selection={"asset_ids": ["asset-1"]},
        ),
        project_id="project-1",
    )

    service.advance_series_for_job("job-1")
    service.advance_series_for_job("job-1")

    assert repository.claims == 1


def test_series_request_validates_failure_policy_and_dry_run_plans_without_writes():
    repository = SeriesRepository()
    service = ProcessingQueueService(AppContext(config=CoreConfig(), repository=repository))
    result = service.create_series(
        ProcessingSeriesRequest(
            steps=({"stage": "segment", "filters": {}, "options": {}},),
            selection={"asset_ids": ["asset-1"]}, dry_run=True, failure_policy="continue",
        ),
        project_id="project-1",
    )
    assert result["dry_run"] is True
    assert repository.series is None
    with pytest.raises(ValueError, match="failure_policy"):
        service.create_series(
            ProcessingSeriesRequest(
                steps=({"stage": "segment"},), selection={"asset_ids": ["asset-1"]}, failure_policy="ignore",
            ),
            project_id="project-1",
        )


def test_series_requires_a_bounded_selection():
    repository = SeriesRepository()
    service = ProcessingQueueService(AppContext(config=CoreConfig(), repository=repository))

    with pytest.raises(ValueError, match="asset, frame, or collection target"):
        service.create_series(
            ProcessingSeriesRequest(steps=({"stage": "segment", "filters": {}, "options": {}},)),
            project_id="project-1",
        )


def test_series_resolves_recognized_preset_settings_into_stage_options():
    repository = SeriesRepository()
    service = ProcessingQueueService(AppContext(config=CoreConfig(), repository=repository))

    service.create_series(
        ProcessingSeriesRequest(
            steps=(
                {"stage": "preprocess_frames", "filters": {}, "options": {}},
                {"stage": "segment", "filters": {}, "options": {"padding": 20}},
                {"stage": "roi_refinement", "filters": {}, "options": {}},
            ),
            selection={"collections": ["tow-1"]},
            # This is the flat ProcessingSettings payload captured by PelagiaView.
            preset_snapshot={"settings": {
                "minFieldValue": 25, "cropEnabled": True,
                "framePayloadKind": "preprocessed", "applyPreprocessing": False,
                "thresholdMethod": "manual", "manualThreshold": 100,
                "maskAugmentationLayers": [{
                    "id": "grow-1", "operation": "dilate", "enabled": True,
                    "parameters": {"kernel_w": 3, "kernel_h": 3, "iterations": 1},
                }],
                "minWidth": 12, "padding": 50, "unrecognized": "ignored",
                "refinementModelKind": "identity", "refinementMaxIterations": 4, "refinementDryRun": True,
            }},
        ),
        project_id="project-1",
    )

    assert repository.steps[0]["options"] == {"min_field_value": 25, "crop_enabled": True}
    assert repository.steps[1]["options"] == {
        "min_field_value": 25, "crop_enabled": True, "threshold_method": "manual",
        "manual_threshold": 100, "frame_payload_kind": "preprocessed", "apply_preprocessing": False,
        "mask_augmentation_layers": [{
            "id": "grow-1", "operation": "dilate", "enabled": True,
            "parameters": {"kernel_w": 3, "kernel_h": 3, "iterations": 1},
        }],
        "min_width": 12, "padding": 20,
    }
    assert repository.steps[2]["options"] == {"method": "identity", "max_iterations": 4}


def test_reconcile_series_advances_terminal_ready_step_after_missed_worker_hook():
    class RecoveryRepository(SeriesRepository):
        def __init__(self):
            super().__init__()
            self.series = {"id": "series-1", "project_id": "project-1", "status": "active"}
            self.steps = [
                {"id": "step-0", "series_id": "series-1", "status": "active", "stage": "preprocess_frames", "filters": {}, "options": {}},
                {"id": "step-1", "series_id": "series-1", "status": "queued", "stage": "segment", "filters": {}, "options": {}},
            ]
            self.units = [{"step_id": "step-0", "job_id": "job-1", "job_status": "succeeded"}]
            self.hooks = []

        def list_processing_series(self, *, project_id, status, limit, offset):
            assert project_id == "project-1"
            assert status == ["queued", "active"]
            return [self.get_processing_series("series-1", project_id=project_id)]

        def list_processing_work_units(self, series_id, *, project_id):
            return self.units

        def advance_processing_series_for_job(self, job_id):
            self.hooks.append(job_id)
            self.steps[0]["status"] = "succeeded"
            return {"series_id": "series-1", "step_id": "step-0", "ready": True, "failed": False}

    repository = RecoveryRepository()
    service = ProcessingQueueService(AppContext(config=CoreConfig(), repository=repository))

    result = service.reconcile_series(project_id="project-1")

    assert result == {"examined": 1, "reclaimed_planning": 0, "advanced": 1}
    assert repository.hooks == ["job-1"]
    assert repository.attached == [("step-1", ["job-1"], 3)]


def test_reconcile_series_reclaims_only_stale_planning_steps_when_repository_supports_it():
    class PlanningRecoveryRepository(SeriesRepository):
        def __init__(self):
            super().__init__()
            self.series = {"id": "series-1", "project_id": "project-1", "status": "active"}
            self.steps = [{"id": "step-0", "series_id": "series-1", "status": "planning", "stage": "segment", "filters": {}, "options": {}}]
            self.reclaim_arguments = None

        def reclaim_stale_processing_series_planning_steps(self, *, project_id, older_than_seconds, limit):
            self.reclaim_arguments = (project_id, older_than_seconds, limit)
            self.steps[0]["status"] = "queued"
            return [{"series_id": "series-1", "step_id": "step-0"}]

        def list_processing_series(self, *, project_id, status, limit, offset):
            return [self.get_processing_series("series-1", project_id=project_id)]

        def list_processing_work_units(self, series_id, *, project_id):
            return []

    repository = PlanningRecoveryRepository()
    service = ProcessingQueueService(AppContext(config=CoreConfig(), repository=repository))

    result = service.reconcile_series(project_id="project-1", planning_timeout_seconds=60)

    assert repository.reclaim_arguments == ("project-1", 60, 100)
    assert result["reclaimed_planning"] == 1
    assert repository.attached == [("step-0", ["job-1"], 3)]


def test_resume_series_dispatches_the_next_step_when_a_pause_stranded_it():
    class ResumeRepository(SeriesRepository):
        def __init__(self):
            super().__init__()
            self.series = {"id": "series-1", "project_id": "project-1", "status": "paused"}
            self.steps = [{"id": "step-0", "series_id": "series-1", "status": "queued", "stage": "segment", "filters": {}, "options": {}}]
            self.resume_arguments = None

        def resume_processing_series(self, series_id, *, project_id, reason):
            self.resume_arguments = (series_id, project_id, reason)
            self.series["status"] = "active"
            return dict(self.series)

    repository = ResumeRepository()
    service = ProcessingQueueService(AppContext(config=CoreConfig(), repository=repository))

    series = service.resume_series("series-1", project_id="project-1", reason="operator approved")

    assert repository.resume_arguments == ("series-1", "project-1", "operator approved")
    assert series["status"] == "active"
    assert repository.attached == [("step-0", ["job-1"], 3)]


@pytest.mark.parametrize("allow_expansion", [True, False])
def test_durable_refinement_batch_uses_only_roi_and_mask_bytes(monkeypatch, allow_expansion):
    import Pelagia.services.processing_queue as processing_queue

    monkeypatch.setattr(processing_queue, "ROI_REFINEMENT_INPUT_BYTES_PER_JOB", 50)
    rows = [
        {"frame_id": f"frame-{index}", "has_roi_payload": True, "roi_shape": [10],
         "roi_dtype": "uint8", "has_mask_payload": False, "bbox_w": 10, "bbox_h": 1,
         "frame_payload_shape": None, "frame_payload_dtype": None}
        for index in range(3)
    ]
    batch = processing_queue._submission_page_batch(
        rows, stage="roi_refinement", options={"allow_frame_expansion": allow_expansion}, max_units=100,
    )
    assert len(batch) == 2
    assert [row["input_bytes"] for row in batch] == [20, 20]
