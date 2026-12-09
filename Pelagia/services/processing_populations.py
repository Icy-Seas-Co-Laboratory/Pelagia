"""Durable frozen asset populations for scalable v2 processing actions."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Mapping, Sequence
from uuid import UUID, uuid5

from ..utils.serialization import json_ready
from .asset_preparation import AssetPreparationService
from .refinement_runs import RefinementRunService


POPULATION_PAGE_SIZE = 16
# This is an in-flight resource window, never a selection or run-size limit.
# Finished members release capacity for the next frozen-membership page.
POPULATION_ACTIVE_MEMBER_LIMIT = 32
_OPERATIONS = frozenset({"prepare", "refine", "preset"})
_POLICIES = frozenset({"complete", "refresh", "reprocess", "experiment"})


@dataclass(frozen=True, slots=True)
class _Outcome:
    asset_id: str
    state: str
    child_run_id: str | None
    child_job_id: str | None
    detail: dict[str, Any]


class ProcessingPopulationService:
    """Freeze one asset population, then plan bounded idempotent child actions.

    Matching membership is inserted with one database statement. This is
    intentionally different from seek-paging a live query: a filename,
    collection, preference, or archive edit after the statement cannot silently
    add or remove a member from the accepted scientific operation.
    """

    def __init__(self, repository: Any) -> None:
        self.repository = repository

    @staticmethod
    def normalize_request(request: Mapping[str, Any]) -> dict[str, Any]:
        operation = str(request.get("operation") or "")
        if operation not in _OPERATIONS:
            raise ValueError("operation must be 'prepare', 'refine' or 'preset'.")
        selection = dict(request.get("selection") or {})
        mode = str(selection.get("mode") or "")
        if mode not in {"explicit", "matching"}:
            raise ValueError("selection.mode must be 'explicit' or 'matching'.")

        def ids(name: str) -> list[str]:
            values = [str(UUID(str(value))) for value in selection.get(name) or ()]
            if len(values) != len(set(values)):
                raise ValueError(f"selection.{name} must not contain duplicates.")
            return values

        if mode == "explicit":
            asset_ids = ids("asset_ids")
            if not asset_ids:
                raise ValueError("selection.asset_ids must contain at least one asset.")
            normalized_selection: dict[str, Any] = {"mode": mode, "asset_ids": asset_ids}
        else:
            query = dict(selection.get("query") or {})
            search = str(query.get("search") or "").strip()
            if len(search) > 256:
                raise ValueError("selection.query.search must be at most 256 characters.")
            kind = query.get("kind")
            if kind is not None and str(kind) not in {
                "video", "image", "image_sequence", "interchange", "telemetry",
            }:
                raise ValueError("selection.query.kind is invalid.")
            normalized_selection = {
                "mode": mode,
                "query": {
                    "search": search or None,
                    "kind": None if kind is None else str(kind),
                    "preferred_only": bool(query.get("preferred_only", False)),
                },
                "include_ids": ids("include_ids"),
                "exclude_ids": ids("exclude_ids"),
            }
        policy = str(request.get("policy") or "complete")
        if operation == "refine" and policy not in _POLICIES:
            raise ValueError(f"Unsupported refinement policy: {policy}.")
        result = {
            "operation": operation,
            "selection": normalized_selection,
            "policy": policy if operation == "refine" else None,
        }
        if operation == "preset":
            result["preset_revision_id"] = str(UUID(str(request.get("preset_revision_id"))))
            overrides = {key: value for key, value in dict(request.get("storage_overrides") or {}).items() if value is not None}
            allowed = {"frame_encoding", "frame_quality", "small_roi_encoding", "large_roi_encoding", "large_roi_min_pixels", "roi_quality", "mask_encoding"}
            if overrides.keys() - allowed:
                raise ValueError("Unknown recipe storage override fields.")
            if overrides:
                result["storage_overrides"] = overrides
            if request.get("_preset_snapshot"):
                result["_preset_snapshot"] = dict(request["_preset_snapshot"])
        return result

    def preview(
        self, *, project_id: str, request: Mapping[str, Any], sample_limit: int = 20,
        after_id: str | None = None,
    ) -> dict[str, Any]:
        body = self.normalize_request(request)
        if body["operation"] == "preset":
            self._preset_snapshot(project_id, body["preset_revision_id"], body.get("storage_overrides"))
        sql, params = self._population_select(project_id=project_id, selection=body["selection"])
        limit = min(max(1, int(sample_limit)), 50)
        after = str(UUID(after_id)) if after_id is not None else None
        selection = body["selection"]
        requested_ids = (
            list(selection["asset_ids"])
            if selection["mode"] == "explicit"
            else list(selection.get("include_ids") or ())
        )
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            cursor.execute(f"SELECT COUNT(*)::bigint AS count FROM ({sql}) selected", tuple(params))
            count = int(cursor.fetchone()["count"])
            unavailable_asset_ids: list[str] = []
            if requested_ids:
                # This checks only caller-supplied identifiers and returns no
                # metadata, so an unavailable ID cannot expose another project's asset.
                cursor.execute(
                    f"""SELECT id::text AS asset_id FROM {self.repository.schema}.raw_assets
                    WHERE project_id=%s AND id = ANY(%s::uuid[])
                      AND NOT (metadata ? 'asset_archive')""",
                    (project_id, requested_ids),
                )
                available = {row["asset_id"] for row in cursor.fetchall()}
                unavailable_asset_ids = [asset_id for asset_id in requested_ids if asset_id not in available]
            cursor.execute(
                f"""SELECT asset_id, filename, asset_kind FROM ({sql}) selected
                WHERE (%s::uuid IS NULL OR asset_id > %s::uuid)
                ORDER BY asset_id LIMIT %s""",
                (*params, after, after, limit + 1),
            )
            page = cursor.fetchall()
        sample = page[:limit]
        return {
            "operation": body["operation"],
            "matching_count": count,
            "count_is_estimate": False,
            "sample": sample,
            "next_after_id": str(sample[-1]["asset_id"]) if len(page) > limit else None,
            "unavailable_asset_ids": unavailable_asset_ids,
        }

    def submit(
        self, *, project_id: str, request_id: str, request: Mapping[str, Any],
        submitted_by_user_id: str | None = None, submitted_by_username: str | None = None,
    ) -> dict[str, Any]:
        body = self.normalize_request(request)
        if body["operation"] == "preset":
            # Retry the accepted intent with its original storage snapshot,
            # even if project preferences changed after the first response.
            with self.repository.connect() as connection, connection.cursor() as cursor:
                cursor.execute(f"SELECT request FROM {self.repository.schema}.processing_submissions WHERE project_id = %s AND request_id = %s AND kind = 'versioned_population'", (project_id, str(UUID(str(request_id)))))
                existing = cursor.fetchone()
            original = (existing or {}).get("request", {}).get("_preset_snapshot")
            body["_preset_snapshot"] = original or self._preset_snapshot(project_id, body["preset_revision_id"], body.get("storage_overrides"))
        return self.repository.create_processing_submission(
            project_id=project_id, request_id=str(UUID(str(request_id))),
            kind="versioned_population", request=body,
            submitted_by_user_id=submitted_by_user_id,
            submitted_by_username=submitted_by_username,
        )[0]

    def _preset_snapshot(self, project_id: str, revision_id: str, storage_overrides: Mapping[str, Any] | None = None) -> dict[str, Any]:
        from .context import AppContext
        from .processing_presets import ProcessingPresetService
        from .preset_recipe_execution import execution_support
        from .scientific_array_io import ProjectArrayStoragePolicy
        context = AppContext(config=self.repository.config, repository=self.repository)
        service = ProcessingPresetService(context)
        revision = service.repository.get_revision(revision_id, project_id=project_id)
        if revision is None:
            raise ValueError("Preset revision is unavailable in this project.")
        unsupported = [item for item in execution_support(revision["settings"]) if not item["supported"]]
        if unsupported:
            raise ValueError("; ".join(item["reason"] for item in unsupported))
        container = service.repository.get(revision["preset_id"], project_id=project_id)
        return json_ready({"preset_revision_id": str(revision["id"]), "name": container["name"],
            "settings": revision["settings"], "compatibility": revision["compatibility"],
            "config_hash": revision["config_hash"], "pipeline_version": revision["pipeline_version"],
            "storage_policy": ProjectArrayStoragePolicy.from_context(context, project_id, overrides=storage_overrides).as_dict()})

    def dispatch_claimed(self, submission: Mapping[str, Any]) -> None:
        boundary = dict(submission.get("selection_boundary") or {})
        if not boundary.get("membership_frozen"):
            self._freeze_membership(submission)
            return
        self._plan_page(submission)

    def _freeze_membership(self, submission: Mapping[str, Any]) -> None:
        submission_id = str(submission["id"])
        project_id = str(submission["project_id"])
        claim_token = str(submission["claim_token"])
        body = self.normalize_request(dict(submission.get("request") or {}))
        sql, params = self._population_select(project_id=project_id, selection=body["selection"])
        preset = body.get("_preset_snapshot") if body["operation"] == "preset" else None
        if body["operation"] == "preset" and not preset:
            raise ValueError("Accepted preset operation has no frozen recipe snapshot.")
        with self.repository.processing_submission_transaction(
            submission_id, project_id=project_id, claim_token=claim_token,
        ) as connection:
            if connection is None:
                return
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""INSERT INTO {self.repository.schema}.processing_population_assets
                    (submission_id, project_id, position, asset_id, acquisition_run_id,
                     source_checksum, source_size_bytes, filename, asset_kind, outcome)
                    SELECT %s, %s, ROW_NUMBER() OVER (ORDER BY selected.asset_id),
                           selected.asset_id, selected.acquisition_run_id,
                           selected.source_checksum, selected.source_size_bytes,
                           selected.filename, selected.asset_kind,
                           jsonb_build_object('frozen_asset', selected.asset_snapshot)
                    FROM ({sql}) selected
                    ON CONFLICT (submission_id, asset_id) DO NOTHING""",
                    (submission_id, project_id, *params),
                )
                cursor.execute(
                    f"""SELECT COUNT(*)::bigint AS count
                    FROM {self.repository.schema}.processing_population_assets
                    WHERE submission_id = %s""",
                    (submission_id,),
                )
                member_count = int(cursor.fetchone()["count"])
                if body["selection"]["mode"] == "explicit":
                    expected = len(body["selection"]["asset_ids"])
                    if member_count != expected:
                        raise ValueError(
                            f"Only {member_count} of {expected} explicit assets are active in this project."
                        )
                else:
                    include_ids = list(body["selection"].get("include_ids") or ())
                    if include_ids:
                        cursor.execute(
                            f"""SELECT COUNT(*)::bigint AS count
                            FROM {self.repository.schema}.raw_assets asset
                            WHERE asset.project_id = %s
                              AND asset.id = ANY(%s::uuid[])
                              AND NOT (asset.metadata ? 'asset_archive')""",
                            (project_id, include_ids),
                        )
                        active_includes = int(cursor.fetchone()["count"])
                        if active_includes != len(include_ids):
                            raise ValueError(
                                f"Only {active_includes} of {len(include_ids)} included assets are active "
                                "in this project."
                            )
                boundary = {
                    "membership_frozen": True,
                    "member_count": member_count,
                    "selection_mode": body["selection"]["mode"],
                }
                if preset is not None:
                    boundary["preset"] = preset
                if member_count == 0:
                    next_status, phase, finished = "succeeded", "complete", True
                else:
                    next_status, phase, finished = "planning", "finding_eligible", False
                cursor.execute(
                    f"""UPDATE {self.repository.schema}.processing_submissions
                    SET status = %s, selection_boundary = %s::jsonb,
                        planning_cursor = '{{}}'::jsonb,
                        progress = progress || jsonb_build_object(
                            'phase', %s::text, 'member_count', %s::bigint,
                            'planned_count', 0, 'blocked_count', 0,
                            'more_jobs_being_prepared', %s::boolean),
                        last_planned_at = NOW(), next_plan_at = CASE WHEN %s THEN NULL ELSE NOW() END,
                        planning_finished_at = CASE WHEN %s THEN NOW() ELSE NULL END,
                        finished_at = CASE WHEN %s THEN NOW() ELSE NULL END,
                        claim_token = NULL, claim_expires_at = NULL
                    WHERE id = %s AND project_id = %s AND status = 'planning' AND claim_token = %s""",
                    (next_status, json.dumps(boundary), phase, member_count, not finished,
                     finished, finished, finished, submission_id, project_id, claim_token),
                )
                if cursor.rowcount != 1:
                    raise RuntimeError("Processing population claim was lost while freezing membership.")

    def _plan_page(self, submission: Mapping[str, Any]) -> None:
        submission_id = str(submission["id"])
        project_id = str(submission["project_id"])
        claim_token = str(submission["claim_token"])
        body = self.normalize_request(dict(submission.get("request") or {}))
        after = int((submission.get("planning_cursor") or {}).get("position") or 0)
        active_count = self._active_member_count(submission_id=submission_id, project_id=project_id)
        available = POPULATION_ACTIVE_MEMBER_LIMIT - active_count
        if available <= 0:
            self._defer_for_capacity(submission, active_count=active_count)
            return
        page_limit = min(POPULATION_PAGE_SIZE, available)
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"""SELECT population.position, population.asset_id, population.filename, population.outcome,
                           (asset.metadata ? 'asset_archive') AS archived,
                           (asset.run_id <> population.acquisition_run_id
                            OR asset.checksum <> population.source_checksum
                            OR asset.size_bytes <> population.source_size_bytes) AS source_changed
                    FROM {self.repository.schema}.processing_population_assets population
                    JOIN {self.repository.schema}.raw_assets asset ON asset.id = population.asset_id
                    WHERE population.submission_id = %s AND population.project_id = %s
                      AND population.state = 'pending' AND population.position > %s
                    ORDER BY population.position LIMIT %s""",
                (submission_id, project_id, after, page_limit),
            )
            members = cursor.fetchall()
        outcomes = [self._plan_member(submission, body, member) for member in members]
        self._checkpoint_page(submission, outcomes, members)

    def _active_member_count(self, *, submission_id: str, project_id: str) -> int:
        """Count population members with owned work that is still in flight.

        Preparation successors are tied to their owned extraction root rather
        than counted as independent selected assets. This prevents a large
        frozen selection from being eagerly expanded while still allowing the
        worker job system to batch a single large asset scientifically.
        """
        active = ["queued", "leased", "working", "paused"]
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"""SELECT COUNT(*)::bigint AS count
                FROM {self.repository.schema}.processing_population_assets population
                LEFT JOIN {self.repository.schema}.processing_jobs root
                  ON root.id = population.child_job_id
                WHERE population.submission_id = %s AND population.project_id = %s
                  AND population.state = 'planned'
                  AND (
                    root.status::text = ANY(%s::text[])
                    OR EXISTS (
                        SELECT 1 FROM {self.repository.schema}.processing_job_dispatches dispatch
                        LEFT JOIN {self.repository.schema}.processing_jobs child
                          ON child.id = dispatch.child_job_id
                        WHERE dispatch.parent_job_id = population.child_job_id
                          AND (
                            dispatch.status = 'pending'
                            OR child.status::text = ANY(%s::text[])
                          )
                    )
                  )""",
                (submission_id, project_id, active, active),
            )
            return int(cursor.fetchone()["count"])

    def _defer_for_capacity(self, submission: Mapping[str, Any], *, active_count: int) -> None:
        submission_id = str(submission["id"])
        project_id = str(submission["project_id"])
        claim_token = str(submission["claim_token"])
        with self.repository.processing_submission_transaction(
            submission_id, project_id=project_id, claim_token=claim_token,
        ) as connection:
            if connection is None:
                return
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""UPDATE {self.repository.schema}.processing_submissions
                    SET status = 'planning', next_plan_at = NOW() + INTERVAL '2 seconds',
                        progress = progress || jsonb_build_object(
                            'phase', 'waiting_for_capacity',
                            'capacity_limited', true,
                            'active_member_count', %s::bigint,
                            'active_member_limit', %s::bigint,
                            'more_jobs_being_prepared', true),
                        last_planned_at = NOW(), claim_token = NULL, claim_expires_at = NULL
                    WHERE id = %s AND project_id = %s
                      AND status = 'planning' AND claim_token = %s""",
                    (active_count, POPULATION_ACTIVE_MEMBER_LIMIT,
                     submission_id, project_id, claim_token),
                )
                if cursor.rowcount != 1:
                    raise RuntimeError("Processing population claim was lost while waiting for capacity.")

    def _plan_member(
        self, submission: Mapping[str, Any], body: Mapping[str, Any], member: Mapping[str, Any],
    ) -> _Outcome:
        asset_id = str(member["asset_id"])
        if bool(member.get("archived")):
            return _Outcome(
                asset_id, "blocked", None, None,
                {"reason": "Asset was archived after this population was frozen."},
            )
        if bool(member.get("source_changed")):
            return _Outcome(
                asset_id, "blocked", None, None,
                {"reason": "Asset source identity changed after this population was frozen."},
            )
        request_id = uuid5(UUID(str(submission["id"])), f"{body['operation']}:{asset_id}")
        try:
            if body["operation"] == "preset":
                from .context import AppContext
                from .preset_recipe_execution import asset_binding, queue_asset
                asset = (member.get("outcome") or {}).get("frozen_asset")
                if not asset:
                    raise ValueError("Frozen source metadata is unavailable; submit a new preset operation.")
                current = self.repository.get_asset(asset_id, project_id=str(submission["project_id"]))
                if current is None or asset_binding(current) != asset_binding(asset):
                    raise ValueError("Frozen acquisition facts changed before planning.")
                snapshot = (submission.get("selection_boundary") or {}).get("preset")
                if not snapshot:
                    raise ValueError("Frozen preset revision is unavailable.")
                job = queue_asset(AppContext(config=self.repository.config, repository=self.repository),
                    project_id=str(submission["project_id"]), asset=asset, snapshot=snapshot,
                    request_id=str(request_id), actor=submission)
                return _Outcome(asset_id, "planned", None, str(job["id"]), {
                    "preset_revision_id": snapshot["preset_revision_id"],
                    "job_id": str(job["id"]), "execution_contract": "pelagia-registered-preset-recipe-v1",
                    "reuse": (job.get("payload") or {}).get("registered_preset_recipe", {}).get("reuse"),
                })
            if body["operation"] == "prepare":
                response = AssetPreparationService(self.repository).submit(
                    project_id=str(submission["project_id"]), request_id=request_id,
                    asset_ids=[asset_id],
                    submitted_by_user_id=submission.get("submitted_by_user_id"),
                    submitted_by_username=submission.get("submitted_by_username"),
                )
                plan = dict((response.get("assets") or response.get("plans") or [])[0])
                decision = str(plan.get("decision") or "")
                job_id = plan.get("job_id")
                if decision == "blocked":
                    return _Outcome(asset_id, "blocked", None, None, plan)
                if decision == "in_progress":
                    # A crash after AssetPreparationService committed but
                    # before our checkpoint must recover the deterministic job.
                    # A foreign active preparation remains unowned so cancelling
                    # this population cannot cancel another request's work.
                    with self.repository.connect() as connection, connection.cursor() as cursor:
                        cursor.execute(
                            f"""SELECT id FROM {self.repository.schema}.processing_jobs
                            WHERE project_id = %s AND id = %s
                              AND idempotency_key = %s""",
                            (str(submission["project_id"]), job_id,
                             f"v2-asset-preparation:{request_id}:{asset_id}"),
                        )
                        owned = cursor.fetchone()
                    if owned is None:
                        plan["reason"] = "Another preparation request is already active for this asset."
                        return _Outcome(asset_id, "blocked", None, None, plan)
                return _Outcome(
                    asset_id, "planned", None, None if job_id is None else str(job_id), plan,
                )
            run_id = RefinementRunService(self.repository).submit(
                project_id=str(submission["project_id"]), request_id=request_id,
                asset_ids=[asset_id], policy=str(body.get("policy") or "complete"),
                submitted_by_user_id=submission.get("submitted_by_user_id"),
                submitted_by_username=submission.get("submitted_by_username"),
            )
            with self.repository.connect() as connection, connection.cursor() as cursor:
                cursor.execute(
                    f"""SELECT job_id FROM {self.repository.schema}.refinement_generations
                    WHERE processing_run_id = %s AND project_id = %s AND asset_id = %s""",
                    (str(run_id), str(submission["project_id"]), asset_id),
                )
                generation = cursor.fetchone()
            job_id = None if generation is None or generation.get("job_id") is None else str(generation["job_id"])
            return _Outcome(asset_id, "planned", str(run_id), job_id, {})
        except (KeyError, ValueError) as exc:
            return _Outcome(asset_id, "blocked", None, None, {"reason": str(exc)})

    def _checkpoint_page(
        self, submission: Mapping[str, Any], outcomes: Sequence[_Outcome],
        members: Sequence[Mapping[str, Any]],
    ) -> None:
        submission_id = str(submission["id"])
        project_id = str(submission["project_id"])
        claim_token = str(submission["claim_token"])
        next_position = int(members[-1]["position"]) if members else int(
            (submission.get("planning_cursor") or {}).get("position") or 0
        )
        with self.repository.processing_submission_transaction(
            submission_id, project_id=project_id, claim_token=claim_token,
        ) as connection:
            if connection is None:
                return
            with connection.cursor() as cursor:
                for outcome in outcomes:
                    cursor.execute(
                        f"""UPDATE {self.repository.schema}.processing_population_assets
                        SET state = %s, child_run_id = %s, child_job_id = %s,
                            outcome = %s::jsonb, planned_at = NOW()
                        WHERE submission_id = %s AND project_id = %s AND asset_id = %s
                          AND state = 'pending'""",
                        (outcome.state, outcome.child_run_id, outcome.child_job_id,
                         json.dumps(json_ready(outcome.detail)), submission_id, project_id, outcome.asset_id),
                    )
                    if outcome.child_job_id is not None:
                        cursor.execute(
                            f"""INSERT INTO {self.repository.schema}.processing_submission_jobs
                            (submission_id, job_id) VALUES (%s, %s)
                            ON CONFLICT (submission_id, job_id) DO NOTHING""",
                            (submission_id, outcome.child_job_id),
                        )
                cursor.execute(
                    f"""SELECT COUNT(*)::bigint AS member_count,
                               COUNT(*) FILTER (WHERE state = 'planned')::bigint AS planned_count,
                               COUNT(*) FILTER (WHERE state = 'blocked')::bigint AS blocked_count,
                               COUNT(*) FILTER (WHERE state = 'pending')::bigint AS pending_count
                    FROM {self.repository.schema}.processing_population_assets
                    WHERE submission_id = %s""",
                    (submission_id,),
                )
                counts = cursor.fetchone()
                pending = int(counts["pending_count"])
                cursor.execute(
                    f"SELECT COUNT(*)::bigint AS count FROM {self.repository.schema}.processing_submission_jobs WHERE submission_id = %s",
                    (submission_id,),
                )
                job_count = int(cursor.fetchone()["count"])
                if pending:
                    status, phase, finished = "planning", "planning_and_processing", False
                elif job_count:
                    status, phase, finished = "processing", "processing", False
                elif int(counts["blocked_count"]):
                    status, phase, finished = "failed", "failed", True
                else:
                    status, phase, finished = "succeeded", "complete", True
                error = "One or more frozen population members were blocked." if status == "failed" else None
                cursor.execute(
                    f"""UPDATE {self.repository.schema}.processing_submissions
                    SET status = %s, planning_cursor = %s::jsonb,
                        progress = progress || jsonb_build_object(
                            'phase', %s::text, 'member_count', %s::bigint,
                            'planned_count', %s::bigint, 'blocked_count', %s::bigint,
                            'more_jobs_being_prepared', %s::boolean,
                            'capacity_limited', false),
                        error = %s, last_planned_at = NOW(),
                        planning_finished_at = CASE WHEN %s THEN NULL ELSE NOW() END,
                        next_plan_at = CASE WHEN %s THEN NOW() ELSE NULL END,
                        finished_at = CASE WHEN %s THEN NOW() ELSE NULL END,
                        claim_token = NULL, claim_expires_at = NULL
                    WHERE id = %s AND project_id = %s AND status = 'planning' AND claim_token = %s""",
                    (status, json.dumps({"position": next_position}), phase,
                     int(counts["member_count"]), int(counts["planned_count"]),
                     int(counts["blocked_count"]), bool(pending), error,
                     bool(pending), bool(pending), finished,
                     submission_id, project_id, claim_token),
                )
                if cursor.rowcount != 1:
                    raise RuntimeError("Processing population claim was lost while checkpointing.")

    def status(
        self, *, project_id: str, submission_id: str, child_after: int = 0, child_limit: int = 50,
    ) -> dict[str, Any] | None:
        submission = self.repository.get_processing_submission(submission_id, project_id=project_id)
        if submission is None or submission.get("kind") != "versioned_population":
            return None
        limit = min(max(1, int(child_limit)), 100)
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"""WITH page AS (
                    SELECT population.position, population.asset_id, population.filename,
                           population.state, population.child_run_id,
                           population.child_job_id, population.outcome
                    FROM {self.repository.schema}.processing_population_assets population
                    WHERE population.submission_id = %s AND population.position > %s
                    ORDER BY population.position LIMIT %s
                )
                SELECT page.*, root.status::text AS job_status,
                       root.result->'reused_stages' AS reused_stages,
                       root.result->'executed_stages' AS executed_stages,
                       COUNT(dispatch.id)::bigint AS successor_count,
                       COALESCE(BOOL_OR(dispatch.status = 'pending'), false) AS successor_pending,
                       COALESCE(BOOL_OR(child.status::text IN ('queued','leased','working','paused')), false)
                           AS successor_active,
                       COALESCE(BOOL_OR(child.status::text IN ('failed','dead_lettered','cancelled')), false)
                           AS successor_failed
                FROM page
                LEFT JOIN {self.repository.schema}.processing_jobs root
                  ON root.id = page.child_job_id
                LEFT JOIN {self.repository.schema}.processing_job_dispatches dispatch
                  ON dispatch.parent_job_id = page.child_job_id
                LEFT JOIN {self.repository.schema}.processing_jobs child
                  ON child.id = dispatch.child_job_id
                GROUP BY page.position, page.asset_id, page.filename, page.state,
                         page.child_run_id, page.child_job_id, page.outcome, root.status,
                         root.result->'reused_stages', root.result->'executed_stages'
                ORDER BY page.position""",
                (submission_id, max(0, int(child_after)), limit + 1),
            )
            rows = cursor.fetchall()
        page = rows[:limit]
        progress = dict(submission.get("progress") or {})
        return {
            "id": submission["id"], "status": submission["status"],
            "operation": (submission.get("request") or {}).get("operation"),
            "member_count": int(progress.get("member_count") or 0),
            "planned_count": int(progress.get("planned_count") or 0),
            "blocked_count": int(progress.get("blocked_count") or 0),
            "child_runs": [{
                "id": row.get("child_run_id") or row.get("child_job_id"),
                "type": "processing_run" if row.get("child_run_id") else ("preset_job" if (submission.get("request") or {}).get("operation") == "preset" else "preparation_job") if row.get("child_job_id") else None,
                "position": int(row["position"]), "asset_id": row["asset_id"],
                "filename": row["filename"],
                "status": self._child_status(
                    row, operation=str((submission.get("request") or {}).get("operation") or ""),
                ),
                "outcome": {**(row.get("outcome") or {}), **{
                    name: row[name] for name in ("reused_stages", "executed_stages")
                    if row.get(name) is not None
                }},
            } for row in page],
            "next_child_after": int(page[-1]["position"]) if len(rows) > limit else None,
            "error": submission.get("error"), "progress": progress,
        }

    @staticmethod
    def _child_status(row: Mapping[str, Any], *, operation: str) -> str:
        if row["state"] == "blocked":
            return "blocked"
        root_status = row.get("job_status")
        if operation == "prepare":
            if root_status in {"failed", "dead_lettered", "cancelled"} or row.get("successor_failed"):
                return "failed"
            if (
                root_status in {"queued", "leased", "working", "paused"}
                or row.get("successor_pending")
                or row.get("successor_active")
            ):
                return "in_progress"
            if root_status == "succeeded":
                return "succeeded"
            return "reused" if row.get("child_job_id") is None else str(row["state"])
        return str(root_status or ("reused" if row.get("child_run_id") else row["state"]))

    def _population_select(self, *, project_id: str, selection: Mapping[str, Any]) -> tuple[str, list[Any]]:
        schema = self.repository.schema
        mode = str(selection["mode"])
        params: list[Any] = []
        if mode == "explicit":
            clauses = ["asset.project_id = %s", "asset.id = ANY(%s::uuid[])"]
            params.extend([project_id, list(selection["asset_ids"])])
        else:
            query = dict(selection.get("query") or {})
            clauses = ["asset.project_id = %s"]
            params.append(project_id)
            search = query.get("search")
            if search:
                escaped = str(search).replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
                pattern = f"%{escaped}%"
                clauses.append(
                    "(asset.filename ILIKE %s ESCAPE E'\\\\' OR asset.id::text ILIKE %s ESCAPE E'\\\\' "
                    "OR asset.run_id::text ILIKE %s ESCAPE E'\\\\' OR EXISTS "
                    "(SELECT 1 FROM unnest(asset.collections) collection(value) "
                    "WHERE collection.value ILIKE %s ESCAPE E'\\\\'))"
                )
                params.extend([pattern, pattern, pattern, pattern])
            if query.get("kind") is not None:
                clauses.append(f"asset.kind = %s::{schema}.asset_kind")
                params.append(query["kind"])
            if query.get("preferred_only"):
                clauses.append(
                    f"EXISTS (SELECT 1 FROM {schema}.preferred_refinement_revisions preferred "
                    "WHERE preferred.project_id = asset.project_id AND preferred.asset_id = asset.id)"
                )
            include_ids = list(selection.get("include_ids") or ())
            if include_ids:
                query_sql = " AND ".join(clauses)
                clauses = [f"asset.project_id = %s", f"(({query_sql}) OR asset.id = ANY(%s::uuid[]))"]
                params = [project_id, *params, include_ids]
            exclude_ids = list(selection.get("exclude_ids") or ())
            if exclude_ids:
                clauses.append("NOT (asset.id = ANY(%s::uuid[]))")
                params.append(exclude_ids)
        # Archived assets are excluded while the live selection is frozen.
        # Once inserted, membership survives a later archive and the planner
        # records a blocked outcome rather than silently dropping the member.
        clauses.append("NOT (asset.metadata ? 'asset_archive')")
        return (
            f"""SELECT asset.id AS asset_id, asset.run_id AS acquisition_run_id,
                       asset.checksum AS source_checksum, asset.size_bytes AS source_size_bytes,
                       asset.filename, asset.kind::text AS asset_kind, to_jsonb(asset) AS asset_snapshot
                FROM {schema}.raw_assets asset WHERE {' AND '.join(clauses)}""",
            params,
        )
