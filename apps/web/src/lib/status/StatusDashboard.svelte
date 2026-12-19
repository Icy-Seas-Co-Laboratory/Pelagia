<script lang="ts">
	import { appPath } from '#lib/app-path';
	import type { Schema } from '@pelagia/api-client';
	import { onDestroy, untrack } from 'svelte';
	import { confirmAction } from '../confirmation';
	import { addSelection, selectionRange } from '../workbench/selection';
	import { getWorkspace } from '#lib/workspace.svelte';
	import WorkbenchPanes from '../workbench/WorkbenchPanes.svelte';
	import WorkspaceRail from '../workbench/WorkspaceRail.svelte';
	import TableControls from '../workbench/TableControls.svelte';
	import TableSortButton from '../workbench/TableSortButton.svelte';
	import ViewModeControl from '../workbench/ViewModeControl.svelte';
	import HelpChip from '../help/HelpChip.svelte';
	import SkerryHealth from './SkerryHealth.svelte';
	import ProcessBrowseNavigation from '../process/ProcessBrowseNavigation.svelte';
	import AssetSourceThumbnail from '../process/AssetSourceThumbnail.svelte';
	import AssetMetadataEditor, { type AssetMetadataPatch } from '../assets/AssetMetadataEditor.svelte';
	import type { TableColumn, TableSettings } from '../workbench/tablePreferences';

	type Stage = { stage: string; state: string; reason?: string | null; evidence_source?: string; latest_job?: { id: string; status: string }; coverage?: { recorded_assets: number; total_assets: number }; progress?: { percent?: number | null; completed_units?: number | null; total_units?: number | null; total_known?: boolean; reason?: string | null; unit?: string } };
	type ReadinessStage = { id: string; label: string; state: string; required: boolean };
	type TargetReadiness = { ready: boolean; missing_required: string[]; active_job_id: string | null; stages: ReadinessStage[] };
	type ProductionTarget = { preset_revision_id: string; preset_name: string; preset_revision_number: number; revision: number };
	type ProgressItem = { group_id: string; id?: string; filename?: string; collection?: string; collections?: ({ id?: string; name: string } | string)[]; metadata?: Record<string, string | number | boolean | null>; user_metadata?: Record<string, string | number | boolean | null>; source_metadata?: Record<string, string | number | boolean | null>; metadata_editable?: boolean; metadata_editability_reason?: string | null; lifecycle_state?: string | null; asset_count?: number; preferred_generation_id?: string | null; production_preset_name?: string | null; stages: Stage[]; target_readiness?: TargetReadiness | null };
	type MlStage = { state: string; handoff_id: string; producer_job_id: string; consumer_job_id?: string | null; producer_closed: boolean; completed_checkpoints: number; checkpoint_count: number; completed_observations: number; observation_count: number; inference_run_id?: string | null; error_message?: string | null };
	type Job = { id: string; summary?: string; stage?: string; status: string; job_kind?: string | null; producer_job_id?: string | null; ml_stage?: MlStage | null; asset_id?: string | null; asset_filename?: string | null; control_reason?: string | null; progress?: { percent?: number | null; stage?: string; phase?: string | null; unit?: string | null; current?: { frame_index?: number }; rate?: { available?: boolean; units_per_second?: number | null }; message?: string | null; attempt_current?: boolean; total?: number | null; completed?: number | null }; error_message?: string | null; failure_category?: string | null; attempt_count?: number; max_attempts?: number; available_at?: string | null; created_at?: string | null; started_at?: string | null; finished_at?: string | null; updated_at?: string | null; archived?: boolean; generation_id?: string | null; generation_completed_at?: string | null; processing_warnings?: string[] | null; source_frame_count_reported?: number | null; source_frame_count_decoded?: number | null };
	type ResultPage<T> = { items: T[]; next_cursor?: string | null; stage_catalog?: string[]; column_catalog?: { id: string; label: string; type: string; field?: string; editable?: boolean; sort_key?: string }[]; comparison_target?: ProductionTarget | null; target_assessment_scope?: 'loaded_assets' | 'asset_pages_only' | null };
	type Probe = { status: string; checked: boolean; configured?: boolean };
	type Overview = { as_of: string; health: { status: string; reasons: string[]; api: Probe; database: Probe }; workers: { scope: string; online: number; busy: number }; queue: { total: Record<string, number | unknown>; by_stage: { stage: string; job_count: number }[]; health: Record<string, unknown>; recent_failures: Job[]; retrying_jobs?: Job[]; dependency_waiting_jobs?: Job[] }; backlog?: Schema['DashboardOverview']['backlog']; throughput?: Schema['DashboardOverview']['throughput'] };
	type OracleRecovery = { dependency: 'oracle_builder'; processing_open?: boolean; waiting: number; manual_retry_eligible: number; total_recoverable: number; retried?: number; auto_recovery: { enabled: boolean; poll_seconds: number } };
	type Inspection = { job: Job; events: Record<string, unknown>[]; next_event_after_id: number | null };
	type Action = 'pause' | 'resume' | 'retry' | 'stop' | 'archive' | 'unarchive';
	type JobScope = 'all' | 'queued' | 'history' | 'hide-completed' | 'completed';
	let { context = 'status' }: { context?: 'status' | 'process' } = $props();
	const processContext = $derived(context === 'process');
	const workspace = getWorkspace();
	const coreStages = ['preprocessing', 'segmentation', 'roi_refinement'];
	const queueStatuses = ['queued', 'leased', 'working', 'paused'];
	const statusesByScope: Record<JobScope, string[]> = {
		all: queueStatuses,
		queued: ['queued'],
		history: [],
		'hide-completed': [...queueStatuses, 'failed', 'cancelled', 'dead_lettered'],
		completed: ['succeeded'],
	};
	const terminal = new Set(['succeeded', 'failed', 'cancelled', 'dead_lettered']);
	const jobColumns: TableColumn[] = [{ id: 'summary', label: 'Activity' }, { id: 'status', label: 'Status' }, { id: 'asset', label: 'Asset' }, { id: 'progress', label: 'Progress' }, { id: 'updated', label: 'Updated' }];
	const jobSortOptions = jobColumns.map(({ id, label }) => ({ id, label }));
	const progressSortOptions = [{ id: 'name', label: 'Entity' }, { id: 'count', label: 'Assets' }];
	let progressTable = $state<TableSettings>({ columns: ['name', 'count', 'collection', 'production', ...coreStages.map((stage) => `stage:${stage}`)], sort: 'name', direction: 'asc' });
	let jobsTable = $state<TableSettings>({ columns: ['summary', 'status', 'asset', 'progress', 'updated'], sort: 'updated', direction: 'desc' });
	let view = $state<'activity' | 'assets' | 'collections' | 'queue' | 'health'>(untrack(() => context === 'process' ? 'queue' : 'activity'));
	let jobScope = $state<JobScope>(untrack(() => context === 'process' ? 'all' : 'history'));
	const queuedOnly = $derived(jobScope === 'queued');
	let displayView = $state<'list' | 'thumbnail' | 'filmstrip'>('list');
	let search = $state('');
	let includeArchived = $state(false);
	let filtersOpen = $state(true);
	let inspectorOpen = $state(true);
	let overview = $state<Overview | null>(null);
	let storageHealth = $state<Schema['DashboardStorageHealth'] | null>(null);
	let storageLoading = $state(false);
	let storageError = $state('');
	let oracleRecovery = $state<OracleRecovery | null>(null);
	let recoveryError = $state('');
	let activities = $state<ResultPage<Job> | null>(null);
	let progress = $state<ResultPage<ProgressItem> | null>(null);
	let loadedPages = $state(1);
	let loading = $state(false);
	let error = $state('');
	let focused = $state<Job | ProgressItem | null>(null);
	let jobDetail = $state<Job | null>(null);
	let jobClock = $state(Date.now());
	let jobEvents = $state<Record<string, unknown>[]>([]);
	let nextEventAfterId = $state<number | null>(null);
	let detailError = $state('');
	let detailLoading = $state(false);
	let actionMessage = $state('');
	let actionError = $state('');
	let actionBusy = $state(false);
	let stoppedDialog = $state<HTMLDialogElement>();
	let stoppedJobs = $state<Job[]>([]);
	let stoppedSelection = $state<string[]>([]);
	let stoppedCursor = $state<string | null>(null);
	let stoppedLoading = $state(false);
	let stoppedError = $state('');
	let recoveryBusy = $state(false);
	let selectedJobIds = $state<string[]>([]);
	let jobAnchor = $state<string | null>(null);
	let selectedProgressIds = $state<string[]>([]);
	let progressAnchor = $state<string | null>(null);
	let dismissedNotices = $state<string[]>([]);
	let refreshRequest: AbortController | null = null;
	let actionRequest: AbortController | null = null;
	let stoppedRequest: AbortController | null = null;
	let searchTimer: ReturnType<typeof setTimeout> | undefined;
	const isJob = (value: Job | ProgressItem | null): value is Job => Boolean(value && 'status' in value);
	const canWrite = $derived(['editor', 'manager', 'admin'].includes(workspace.project?.role ?? ''));
	const canArchive = $derived(canWrite);
	const jobView = $derived(view === 'activity' || view === 'queue');
	const progressView = $derived(view === 'assets' || view === 'collections');
	const assetCatalog = $derived((progress?.column_catalog ?? []).filter((column) => !['asset.filename', 'collections', 'collection'].includes(column.id)));
	const progressColumns = $derived<TableColumn[]>([{ id: 'name', label: 'Entity', required: true }, { id: 'count', label: 'Assets' }, { id: 'collection', label: 'Collections' }, ...(view === 'assets' ? [{ id: 'production', label: progress?.comparison_target ? 'Target status' : 'Preferred result' }, ...assetCatalog.map((column) => ({ id: column.id, label: column.label }))] : []), ...Array.from(new Set([...coreStages, ...(overview?.queue.by_stage ?? []).map((row) => row.stage), ...(progress?.stage_catalog ?? [])])).map((stage) => ({ id: `stage:${stage}`, label: stage.replaceAll('_', ' ') })), { id: 'stages', label: 'Recorded summary' }]);
	function collectionItems(item: ProgressItem): { id?: string; name: string }[] { return (item.collections ?? []).map((value) => typeof value === 'string' ? { name: value } : value).filter((value) => value.name !== 'none'); }
	function metadataValue(item: ProgressItem, column: string) {
		if (column === 'collections') return collectionItems(item).map((value) => value.name).join(', ') || item.collection || 'Unfiled';
		const field = progress?.column_catalog?.find((entry) => entry.id === column)?.field ?? column;
		const [namespace, ...rest] = field.split('.');
		const key = rest.join('.');
		const row = item as unknown as Record<string, unknown>;
		const value = namespace === 'user_metadata'
			? item.user_metadata?.[key]
			: namespace === 'source_metadata'
				? item.source_metadata?.[key]
				: row[field] ?? row[key] ?? item.metadata?.[field] ?? item.metadata?.[key];
		if (value == null || value === '') return '—';
		if (progress?.column_catalog?.find((entry) => entry.id === column)?.type === 'bytes' && typeof value === 'number') { const units = ['B','KiB','MiB','GiB','TiB']; const index = value > 0 ? Math.min(units.length - 1, Math.floor(Math.log(value) / Math.log(1024))) : 0; return `${(value / 1024 ** index).toLocaleString(undefined,{maximumFractionDigits:1})} ${units[index]}`; }
		if (typeof value === 'boolean') return value ? 'Yes' : 'No';
		if (field.endsWith('_at')) {
			const date = new Date(String(value));
			if (!Number.isNaN(date.valueOf())) return date.toLocaleString();
		}
		return String(value);
	}
	const sortedJobs = $derived(activities?.items ?? []);
	const sortedProgress = $derived(progress?.items ?? []);
	const selectedProgressItems = $derived(sortedProgress.filter((item) => selectedProgressIds.includes(item.group_id)));
	const editingProgressItems = $derived(selectedProgressItems.length ? selectedProgressItems : (!isJob(focused) && focused ? [focused] : []));
	const commonCollections = $derived.by(() => {
		const [first, ...rest] = editingProgressItems;
		if (!first) return [];
		return collectionItems(first).filter((candidate) => rest.every((item) => collectionItems(item).some((value) => value.name === candidate.name)));
	});
	const commonMetadata = $derived.by(() => {
		const [first, ...rest] = editingProgressItems;
		if (!first) return {};
		return Object.fromEntries(Object.entries(first.user_metadata ?? first.metadata ?? {}).filter(([key, value]) => rest.every((item) => (item.user_metadata ?? item.metadata ?? {})[key] === value)));
	});
	const metadataEditingBlocked = $derived(editingProgressItems.some((item) => item.metadata_editable === false));
	const metadataEditingReason = $derived(editingProgressItems.find((item) => item.metadata_editable === false)?.metadata_editability_reason ?? 'Revert the project to Processing before changing asset metadata.');
	const focusedJob = $derived(isJob(focused) ? (jobDetail?.id === focused.id ? jobDetail : focused) : null);
	const jobFocusColumn = $derived(jobsTable.columns.includes('summary') ? 'summary' : jobsTable.columns[0]);
	const focusedJobFinished = $derived(Boolean(focusedJob && terminal.has(focusedJob.status)));
	$effect(() => {
		if (!focusedJob?.id || focusedJobFinished) return;
		jobClock = Date.now();
		const timer = window.setInterval(() => { jobClock = Date.now(); }, 1000);
		return () => window.clearInterval(timer);
	});
	const inspectionKey = $derived(isJob(focused) ? `${focused.id}:${focused.updated_at ?? ''}` : '');
	const hiddenSelectionCount = $derived(selectedJobIds.filter((id) => !sortedJobs.some((job) => job.id === id)).length);
	const workingCount = $derived(Number(overview?.queue.total.working ?? 0) + Number(overview?.queue.total.leased ?? 0));
	const waitingCount = $derived(Number(overview?.queue.total.queued ?? 0));
	const queuedJobCount = $derived(overview?.backlog?.materialized_jobs.queued ?? waitingCount);
	const rate = (value: number | null | undefined, unit: string) =>
		value == null ? 'Unavailable' : `${value.toLocaleString(undefined, { maximumFractionDigits: 1 })} ${unit}/s`;
	const queueJobCount = $derived(queuedOnly ? waitingCount : waitingCount + workingCount + Number(overview?.queue.total.paused ?? 0));
	const shownJobCount = $derived(activities?.items.length ?? 0);
	const jobCountLabel = $derived(view === 'queue' && overview && activities
		? `${shownJobCount.toLocaleString()} of ${Math.max(queueJobCount, shownJobCount).toLocaleString()} jobs shown`
		: `${shownJobCount.toLocaleString()} loaded`);
	const attentionCount = $derived(Number(overview?.queue.total.unarchived_failures ?? overview?.queue.total.recorded_failures ?? overview?.queue.total.failed ?? 0) + (overview?.queue.total.unarchived_failures === undefined && overview?.queue.total.recorded_failures === undefined ? Number(overview?.queue.total.dead_lettered ?? 0) : 0));
	const retryingCount = $derived(Number(overview?.queue.total.retrying ?? overview?.queue.health.retrying_jobs ?? 0));
	const backoffCount = $derived(Number(overview?.queue.health.retry_backoff_jobs ?? 0));
	const oracleWaitingCount = $derived(Number(overview?.queue.total.oracle_dependency_waiting ?? overview?.queue.health.oracle_dependency_waiting ?? 0));
	const latestFailure = $derived(overview?.queue.dependency_waiting_jobs?.[0] ?? overview?.queue.retrying_jobs?.[0] ?? overview?.queue.recent_failures?.[0] ?? null);
	const recoveryPath = $derived(`/v2/projects/${encodeURIComponent(workspace.project?.id ?? '')}/oracle-builder/recovery` as `/${string}`);
	function time(value?: string | null) { return value ? new Date(value).toLocaleString() : '—'; }
	function elapsed(start?: string | null, end?: string | number | null): string {
		const started = start ? Date.parse(start) : NaN;
		const ended = typeof end === 'number' ? end : end ? Date.parse(end) : NaN;
		if (!Number.isFinite(started) || !Number.isFinite(ended) || ended < started) return '—';
		const seconds = Math.floor((ended - started) / 1000);
		const parts = [
			[Math.floor(seconds / 86400), 'd'],
			[Math.floor(seconds / 3600) % 24, 'h'],
			[Math.floor(seconds / 60) % 60, 'm'],
			[seconds % 60, 's'],
		] as const;
		return parts.filter(([value]) => value > 0).map(([value, unit]) => `${value}${unit}`).join(' ') || '0s';
	}

	function percent(value?: number | null) { return typeof value === 'number' && Number.isFinite(value) ? `${Math.max(0, Math.min(100, value)).toFixed(0)}%` : 'Not reported'; }
	function healthLabel(key: string) { return ({ expired_leases: 'Expired leases', stale_active_jobs: 'Stale active jobs', pending_controls: 'Pending control requests', progress_coverage_percent: 'Jobs reporting progress', oldest_queued_age_seconds: 'Oldest queued job age', retrying_jobs: 'Retrying jobs', retry_backoff_jobs: 'Jobs waiting for retry', terminal_failures: 'Terminal failures', oracle_dependency_waiting: 'Waiting for Oracle Builder' } as Record<string, string>)[key] ?? key.replaceAll('_', ' '); }
	function healthValue(key: string, value: number) { const formatted = value.toLocaleString(undefined, { maximumFractionDigits: 1 }); return key.endsWith('_percent') ? `${formatted}%` : key.endsWith('_seconds') ? `${formatted} s` : formatted; }
	function entityName(item: ProgressItem) { return item.filename ?? item.collection ?? item.group_id; }
	function attemptLabel(job: Job) { if (!job.attempt_count && !isOracleWait(job)) return ''; return job.attempt_count != null && job.max_attempts != null ? `${isOracleWait(job) ? "Attempts used" : "Attempt"} ${job.attempt_count}/${job.max_attempts}` : ''; }
	function mlLabel(job: Job) {
		const ml = job.ml_stage;
		if (!ml) return null;
		const state = ({ complete: 'ML evidence complete', running: 'Generating ML evidence', queued: 'ML evidence queued', waiting_for_oracle: 'Waiting for Oracle Builder', waiting_for_capacity: 'Waiting for ML capacity', waiting_for_producer: 'Waiting for ROI processing', paused: 'ML evidence paused', failed: 'ML evidence failed', cancelled: 'ML evidence cancelled' } as Record<string, string>)[ml.state] ?? 'ML evidence pending';
		return `${state} · ${ml.completed_checkpoints}/${ml.checkpoint_count} checkpoints`;
	}
	function openMlJob(job: Job) {
		const childId = job.ml_stage?.consumer_job_id;
		if (!childId || !workspace.project?.id) return;
		focused = activities?.items.find((candidate) => candidate.id === childId)
			?? { id: childId, status: 'queued', job_kind: 'preset_ml_evidence' };
		inspectorOpen = true;
	}
	function isOracleWait(job: Job) { return job.control_reason === 'dependency_wait:oracle_builder'; }
	function noticeKey(job: Job) { return [job.id, job.failure_category ?? '', job.error_message ?? '', job.attempt_count ?? 0].join('|'); }
	function noticeStorageKey() { return `pelagia.status.notices.${workspace.user?.id ?? 'anonymous'}.${workspace.project?.id ?? ''}`; }
	function isFailureNotice(job: Job) { return Boolean(job.error_message && !isOracleWait(job) && (job.status === 'queued' || ['failed', 'dead_lettered', 'cancelled'].includes(job.status))); }
	function noticeDismissed(job: Job) { return dismissedNotices.includes(noticeKey(job)); }
	function dismissNotice(job: Job) { const key = noticeKey(job); dismissedNotices = addSelection(dismissedNotices, [key]); try { localStorage.setItem(noticeStorageKey(), JSON.stringify(dismissedNotices)); } catch {} }
	function restoreNotice(job: Job) { const key = noticeKey(job); dismissedNotices = dismissedNotices.filter((value) => value !== key); try { localStorage.setItem(noticeStorageKey(), JSON.stringify(dismissedNotices)); } catch {} }
	function hasCurrentProgress(job: Job) { return job.progress?.attempt_current !== false && (typeof job.progress?.percent === 'number' || Boolean(job.progress?.message)); }
	function currentActivity(job: Job): string {
		if (job.control_reason === 'capacity_wait:preset_ml') return 'Waiting for ML backlog capacity';
		if (job.status === 'succeeded' && job.ml_stage && job.ml_stage.state !== 'complete') return `ROIs complete · ${mlLabel(job)}`;
		if (isOracleWait(job)) return 'Waiting for Oracle Builder';
		if (job.status === 'queued' && job.error_message) return 'Retry scheduled';
		const progress = job.progress;
		if (!['leased', 'working'].includes(job.status) || !progress || progress.attempt_current === false) return '';
		const message = progress.message?.trim();
		if (message) return message;
		const frame = progress.current?.frame_index;
		return progress.unit === 'frames' && typeof frame === 'number' && Number.isSafeInteger(frame) && frame >= 0
			? `Frame ${(frame + 1).toLocaleString()}` : '';
	}
	function activityLabel(job: Job): string {
		return job.summary?.trim() || (job.job_kind === 'preset_ml_evidence' ? 'ML evidence' : currentActivity(job) || `Job ${job.id}`);
	}
	function activityNote(job: Job): string {
		const note = currentActivity(job);
		return note === activityLabel(job) ? '' : note;
	}
	function stateLabel(job: Job) {
		if (job.control_reason === 'capacity_wait:preset_ml') return 'Waiting for ML capacity';
		if (job.status === 'succeeded' && job.ml_stage && job.ml_stage.state !== 'complete') return 'ROIs complete';
		if (job.job_kind === 'preset_ml_evidence' && job.ml_stage?.state === 'waiting_for_producer') return 'Waiting for ROI processing';
		if (job.control_reason?.startsWith('pause_requested:')) return 'Pause requested';
		if (isOracleWait(job)) return 'Waiting for Oracle Builder';
		if (job.status === 'queued') return job.error_message ? 'Retry scheduled' : 'Waiting';
		if (job.status === 'leased') return hasCurrentProgress(job) ? 'Processing' : 'Starting';
		if (job.status === 'working') return 'Processing';
		if (job.status === 'dead_lettered') return 'Needs attention';
		if (job.status === 'succeeded' && job.processing_warnings?.length) return 'Complete · warnings';
		return job.status.replaceAll('_', ' ');
	}
	function progressLabel(job: Job) {
		if (job.control_reason === 'capacity_wait:preset_ml') return 'Checkpoint saved';
		if (job.job_kind === 'preset_ml_evidence' && job.ml_stage) return `${job.ml_stage.completed_checkpoints}/${job.ml_stage.checkpoint_count} checkpoints`;
		if (isOracleWait(job)) return 'Waiting for Oracle Builder';
		if (job.status === 'queued') return job.error_message ? 'Retry scheduled' : 'Not started';
		if (typeof job.progress?.percent === 'number') return percent(job.progress.percent);
		if (job.status === 'leased') return hasCurrentProgress(job) ? 'Processing' : 'Starting';
		if (job.status === 'working') return 'Not reported';
		return 'Not reported';
	}
	function frameRateLabel(job: Job): string | null {
		const progress = job.progress;
		const rate = progress?.rate?.units_per_second;
		if (!['leased', 'working'].includes(job.status) || progress?.unit !== 'frames' ||
			!progress.rate?.available || typeof rate !== 'number' || !Number.isFinite(rate) || rate <= 0) return null;
		return `≈\u00a0${rate.toLocaleString(undefined, { maximumSignificantDigits: 3 })}\u00a0frames/s`;
	}
	function progressLabelWithFrameRate(job: Job): string {
		const rate = frameRateLabel(job);
		const progress = progressLabel(job);
		if (!rate) return progress;
		return progress === 'Not reported' ? rate : `${progress} · ${rate}`;
	}
	const inspectedFrameRate = $derived.by(() => {
		const current = activities?.items.find((job) => job.id === focusedJob?.id);
		return current ? frameRateLabel(current) : null;
	});
	function displayJobRecord(job: Job): string {
		const { stage, progress, ...record } = job;
		if (!progress) return JSON.stringify(record, null, 2);
		const { stage: progressStage, phase, ...progressRecord } = progress;
		return JSON.stringify({ ...record, progress: progressRecord }, null, 2);
	}

	function displayError(job: Job) { return job.error_message?.replace(/^Oracle Builder ML evidence is unavailable:\s*/i, '') ?? ''; }
	function stageCell(rows: Stage[], stage: string): string {
		const matches = rows.filter((item) => item.stage === stage);
		if (!matches.length) return 'Not recorded';
		return matches.map((row) => {
			const units = row.progress?.total_known && row.progress.total_units != null ? ` · ${row.progress.completed_units ?? 0}/${row.progress.total_units} ${row.progress.unit ?? 'units'}` : '';
			const coverage = row.coverage && row.coverage.recorded_assets < row.coverage.total_assets ? ` · ${row.coverage.recorded_assets}/${row.coverage.total_assets} assets recorded` : '';
			const source = matches.length > 1 ? ` (${row.evidence_source?.replaceAll('_', ' ') ?? 'recorded'})` : '';
			const state = ({ unknown: 'No stage detail', incomplete: 'Partial', mixed: 'Mixed progress', queued: 'Queued', leased: 'Starting', working: 'Processing', paused: 'Paused', succeeded: 'Complete', failed: 'Failed', cancelled: 'Cancelled', dead_lettered: 'Needs attention' } as Record<string,string>)[row.state] ?? row.state.replaceAll('_', ' ');
			return `${state}${source}${units}${coverage}`;
		}).join('; ');
	}
	function stageText(rows: Stage[]) { return rows.length ? [...new Set(rows.map((row) => row.stage))].map((stage) => `${stage.replaceAll('_', ' ')}: ${stageCell(rows, stage)}`).join(' · ') : 'Not recorded'; }
	function targetStageCell(item: ProgressItem, stage: string): string {
		const row = item.target_readiness?.stages.find((candidate) => candidate.id === stage);
		if (!row) return 'Not required';
		const label = ({ complete: 'Complete', not_required: 'Not required', not_applicable: 'Not applicable', incompatible: 'Incompatible', missing: 'Missing', queued: 'Queued', scheduled: 'Processing', paused: 'Paused', failed: 'Failed', cancelled: 'Cancelled', no_valid_frames: 'No valid frames', unknown: 'Unknown' } as Record<string, string>)[row.state] ?? row.state.replaceAll('_', ' ');
		return !row.required && !['complete', 'not_required', 'not_applicable'].includes(row.state) ? `${label} · optional` : label;
	}
	function activityUrl(cursor: string | null): `/${string}` {
		const params = new URLSearchParams({ limit: '50', include_archived: String(view === 'activity' && includeArchived), sort: jobsTable.sort, direction: jobsTable.direction });
		if (cursor) params.set('cursor', cursor);
		for (const status of statusesByScope[jobScope]) params.append('status', status);
		return `/v2/dashboard/activities?${params}`;
	}
	function progressUrl(cursor: string | null): `/${string}` {
		const params = new URLSearchParams({ group_by: view === 'collections' ? 'collection' : 'asset', limit: '50', sort: progressTable.sort, direction: progressTable.direction });
		if (cursor) params.set('cursor', cursor);
		if (search.trim()) params.set('search', search.trim());
		return `/v2/dashboard/progress?${params}`;
	}
	async function refresh(more = false) {
		const client = workspace.client, projectId = workspace.project?.id;
		if (!client || !projectId) return;
		refreshRequest?.abort();
		const control = refreshRequest = new AbortController();
		const signal = AbortSignal.any([control.signal, workspace.signal, AbortSignal.timeout(8_000)]);
		const current = () => refreshRequest === control && workspace.client === client && workspace.project?.id === projectId && !control.signal.aborted;
		loading = true; error = '';
		if (view === 'health') {
			storageLoading = true; storageError = '';
			void client.request<Schema['DashboardStorageHealth']>('/v2/dashboard/storage-health', { signal, cache: 'no-store' })
				.then((result) => { if (current()) storageHealth = result; })
				.catch(() => { if (current()) storageError = 'SkerryKV health could not be checked.'; })
				.finally(() => { if (current()) storageLoading = false; });
		} else {
			storageLoading = false;
		}
		try {
			const [nextOverview, nextActivities, nextProgress, nextRecovery] = await Promise.all([
				client.request<Overview>('/v2/dashboard/overview', { signal, cache: 'no-store' }),
				jobView ? client.request<ResultPage<Job>>(activityUrl(more ? activities?.next_cursor ?? null : null), { signal, cache: 'no-store' }) : null,
				progressView ? client.request<ResultPage<ProgressItem>>(progressUrl(more ? progress?.next_cursor ?? null : null), { signal, cache: 'no-store' }) : null,
				client.request<OracleRecovery>(recoveryPath, { signal, cache: 'no-store' }).then((value) => ({ value, error: '' })).catch(() => ({ value: null, error: 'Oracle Builder recovery status is unavailable.' })),
			]);
			if (!current()) return;
			overview = nextOverview;
			oracleRecovery = nextRecovery.value;
			recoveryError = nextRecovery.error;
			if (nextActivities) {
				const byId = new Map((more ? activities?.items ?? [] : []).map((job) => [job.id, job]));
				for (const job of nextActivities.items) byId.set(job.id, job);
				activities = { ...nextActivities, items: [...byId.values()] };
				if (isJob(focused)) focused = activities.items.find((job) => job.id === focused?.id) ?? focused;
			}
			if (nextProgress) {
				if (!progress) {
					const observed = [...new Set(nextProgress.items.flatMap((item) => item.stages.map((stage) => stage.stage)))];
					const defaultAssetColumns = ['asset.kind', 'asset.frame_count', 'asset.size_bytes'].filter((id) => nextProgress.column_catalog?.some((column) => column.id === id));
					progressTable = { ...progressTable, columns: view === 'assets'
						? ['name', 'collection', ...defaultAssetColumns, ...(observed.length ? observed : coreStages).map((stage) => `stage:${stage}`)]
						: ['name', 'count', 'collection', ...(observed.length ? observed : coreStages).map((stage) => `stage:${stage}`)] };
				}
				const byId = new Map((more ? progress?.items ?? [] : []).map((item) => [item.group_id, item]));
				for (const item of nextProgress.items) byId.set(item.group_id, item);
				progress = { ...nextProgress, items: [...byId.values()] };
				const prior = focused;
				if (prior && !isJob(prior)) focused = progress.items.find((item) => item.group_id === prior.group_id) ?? prior;
			}
			loadedPages = more ? loadedPages + 1 : 1;
		} catch (reason) { if (current()) error = signal.aborted ? 'Status request timed out. Refresh to try again.' : reason instanceof Error ? reason.message : 'Status is unavailable.'; }
		finally { if (current()) loading = false; }
	}
	function poll() { if (!document.hidden && !loading && !storageLoading && !actionBusy && loadedPages === 1) void refresh(); }
	$effect(() => {
		const client = workspace.client, projectId = workspace.project?.id, userId = workspace.user?.id;
		untrack(() => stoppedDialog?.close());
		try { dismissedNotices = JSON.parse(localStorage.getItem(noticeStorageKey()) ?? '[]'); } catch { dismissedNotices = []; }
		untrack(() => { if (searchTimer) clearTimeout(searchTimer); search = ''; includeArchived = false; jobScope = view === 'queue' ? 'all' : 'history'; refreshRequest?.abort(); actionRequest?.abort(); overview = null; storageHealth = null; storageLoading = false; storageError = ''; oracleRecovery = null; recoveryError = ''; activities = null; progress = null; focused = null; jobDetail = null; jobEvents = []; nextEventAfterId = null; selectedJobIds = []; jobAnchor = null; selectedProgressIds = []; progressAnchor = null; error = ''; actionError = ''; actionMessage = ''; actionBusy = false; recoveryBusy = false; loading = false; loadedPages = 1; if (client && projectId) void refresh(); });
		const timer = window.setInterval(() => untrack(poll), 15_000);
		const visible = () => untrack(poll);
		document.addEventListener('visibilitychange', visible);
		void userId;
		return () => { refreshRequest?.abort(); actionRequest?.abort(); stoppedRequest?.abort(); window.clearInterval(timer); document.removeEventListener('visibilitychange', visible); };
	});
	$effect(() => {
		const key = inspectionKey, client = workspace.client, projectId = workspace.project?.id;
		const id = untrack(() => isJob(focused) ? focused.id : null);
		jobDetail = null; jobEvents = []; nextEventAfterId = null; detailError = '';
		if (!key || !id || !client || !projectId) return;
		const control = new AbortController();
		detailLoading = true;
		void client.request<Inspection>(`/v2/dashboard/jobs/${encodeURIComponent(id)}`, { signal: AbortSignal.any([control.signal, workspace.signal, AbortSignal.timeout(8_000)]) }).then((result) => {
			if (control.signal.aborted || inspectionKey !== key || workspace.client !== client || workspace.project?.id !== projectId) return;
			jobDetail = result.job; jobEvents = result.events; nextEventAfterId = result.next_event_after_id;
		}).catch((reason) => { if (!control.signal.aborted && workspace.client === client) detailError = reason instanceof Error ? reason.message : 'Job details unavailable.'; }).finally(() => { if (!control.signal.aborted && workspace.client === client) detailLoading = false; });
		return () => control.abort();
	});
	async function loadMoreEvents() {
		const client = workspace.client, job = focusedJob, after = nextEventAfterId, projectId = workspace.project?.id;
		if (!client || !job || after === null || detailLoading) return;
		detailLoading = true;
		try {
			const result = await client.request<Inspection>(`/v2/dashboard/jobs/${job.id}?event_after_id=${after}`, { signal: workspace.signal });
			if (workspace.client !== client || workspace.project?.id !== projectId || focusedJob?.id !== job.id) return;
			jobEvents = [...jobEvents, ...result.events]; nextEventAfterId = result.next_event_after_id;
		} catch (reason) { if (workspace.client === client) detailError = reason instanceof Error ? reason.message : 'Event history unavailable.'; }
		finally { if (workspace.client === client) detailLoading = false; }
	}
	async function applyAction(action: Action, ids: string[]) {
		const client = workspace.client, projectId = workspace.project?.id;
		if (!client || !projectId || !ids.length || actionBusy || !canWrite) return;
		if (action === 'stop' && !await confirmAction(`Request cancellation for ${ids.length} selected job(s)? Workers stop at a safe boundary; committed products remain.`)) return;
		if (workspace.client !== client || workspace.project?.id !== projectId || actionBusy || !canWrite) return;
		const control = actionRequest = new AbortController();
		const current = () => actionRequest === control && !control.signal.aborted && workspace.client === client && workspace.project?.id === projectId;
		const signal = AbortSignal.any([control.signal, workspace.signal]);
		actionBusy = true; actionMessage = ''; actionError = '';
		try {
			if (action === 'pause' || action === 'resume' || action === 'stop') {
				const result = await client.request<Record<string, unknown>>(action === 'stop' ? '/jobs/clear' : '/jobs/control', { method: 'POST', signal, body: JSON.stringify({ ...(action === 'stop' ? { mode: 'cancel' } : { action }), ids, reason: 'status_dashboard' }) });
				if (!current()) return;
				actionMessage = action === 'pause' ? `${result.paused_count ?? 0} paused; ${result.pause_requested_count ?? 0} worker pauses requested.` : action === 'resume' ? `${result.resumed_count ?? 0} jobs resumed.` : `${result.cancelled_count ?? 0} cancellations recorded. Workers observe cancellation at a safe boundary.`;
			} else {
				let succeeded = 0;
				const failed: string[] = [];
				// Bounded requests retain per-job transaction/audit semantics for large selections.
				for (let offset = 0; offset < ids.length && current(); offset += 4) {
					const outcomes = await Promise.allSettled(ids.slice(offset, offset + 4).map((id) => client.request(action === 'retry' ? `/jobs/${id}/retry` : `/v2/dashboard/jobs/${id}/${action}`, { method: 'POST', signal, body: JSON.stringify({ reason: 'status_dashboard' }) })));
					for (const outcome of outcomes) if (outcome.status === 'fulfilled') succeeded += 1; else failed.push(outcome.reason instanceof Error ? outcome.reason.message : 'Job action failed');
				}
				if (!current()) return;
				actionMessage = action === 'retry'
					? `${succeeded} of ${ids.length} jobs queued for retry.`
					: `${succeeded}/${ids.length} ${action} actions recorded.`;
				if (failed.length) actionError = `${failed.length} actions failed: ${[...new Set(failed)].join('; ')}`;
			}
			await refresh();
			if (current() && focusedJob && ids.includes(focusedJob.id)) {
				const result = await client.request<Inspection>(`/v2/dashboard/jobs/${focusedJob.id}`, { signal });
				if (current()) { jobDetail = result.job; jobEvents = result.events; nextEventAfterId = result.next_event_after_id; }
			}
		} catch (reason) { if (current()) actionError = reason instanceof Error ? reason.message : 'Job action failed.'; }
		finally { if (current()) actionBusy = false; }
	}
	function jobAction(action: Action) { if (focusedJob) void applyAction(action, [focusedJob.id]); }
	async function loadStoppedJobs(more = false) {
		const client = workspace.client;
		if (!client || !stoppedDialog?.open || (more && !stoppedCursor)) return;
		stoppedRequest?.abort();
		const control = stoppedRequest = new AbortController();
		const signal = AbortSignal.any([control.signal, workspace.signal]);
		const current = () => !signal.aborted && workspace.client === client;
		const params = new URLSearchParams({ limit: '50', include_archived: 'false' });
		params.append('status', 'failed');
		params.append('status', 'dead_lettered');
		if (more && stoppedCursor) params.set('cursor', stoppedCursor);
		stoppedLoading = true;
		stoppedError = '';
		try {
			const result = await client.request<ResultPage<Job>>(`/v2/dashboard/activities?${params}`, { signal, cache: 'no-store' });
			if (!current()) return;
			const jobs = new Map((more ? stoppedJobs : []).map((job) => [job.id, job]));
			for (const job of result.items) jobs.set(job.id, job);
			stoppedJobs = [...jobs.values()];
			stoppedSelection = stoppedSelection.filter((id) => jobs.has(id));
			stoppedCursor = result.next_cursor ?? null;
		} catch (reason) {
			if (current()) stoppedError = reason instanceof Error ? reason.message : 'Stopped jobs are unavailable.';
		} finally {
			if (current()) stoppedLoading = false;
		}
	}
	function openStoppedJobs() {
		if (!stoppedDialog || actionBusy) return;
		stoppedJobs = [];
		stoppedSelection = [];
		stoppedCursor = null;
		actionMessage = '';
		actionError = '';
		stoppedDialog.showModal();
		void loadStoppedJobs();
	}
	async function retryStoppedJobs() {
		const dialog = stoppedDialog;
		const client = workspace.client;
		await applyAction('retry', [...stoppedSelection]);
		if (dialog?.open && workspace.client === client) {
			stoppedSelection = [];
			await loadStoppedJobs();
		}
	}
	async function retryOracleBuilderJobs() {
		const client = workspace.client, projectId = workspace.project?.id, recovery = oracleRecovery;
		if (!client || !projectId || !recovery || !canWrite || recoveryBusy || recovery.total_recoverable <= 0 || recovery.processing_open === false) return;
		if (!await confirmAction(`Retry ${recovery.total_recoverable.toLocaleString()} Oracle Builder job${recovery.total_recoverable === 1 ? '' : 's'}? This requeues eligible jobs; it does not contact Oracle Builder.`)) return;
		if (workspace.client !== client || workspace.project?.id !== projectId || recoveryBusy || !canWrite) return;
		recoveryBusy = true; actionError = ''; actionMessage = '';
		try {
			const result = await client.request<OracleRecovery>(recoveryPath, { method: 'POST', signal: workspace.signal });
			if (workspace.client !== client || workspace.project?.id !== projectId) return;
			oracleRecovery = result;
			actionMessage = `${Number(result.retried ?? 0).toLocaleString()} Oracle Builder jobs requeued.`;
			await refresh();
		} catch (reason) { if (workspace.client === client && workspace.project?.id === projectId) actionError = reason instanceof Error ? reason.message : 'Oracle Builder jobs could not be retried.'; }
		finally { if (workspace.client === client && workspace.project?.id === projectId) recoveryBusy = false; }
	}
	function selectJob(job: Job, event: Pick<MouseEvent, 'shiftKey'>, forceToggle = false) {
		const wasFocused = focusedJob?.id === job.id;
		focused = job;
		if (event.shiftKey) selectedJobIds = addSelection(selectedJobIds, selectionRange(sortedJobs, (item) => item.id, jobAnchor, job.id).map((item) => item.id));
		else if (forceToggle || wasFocused) selectedJobIds = selectedJobIds.includes(job.id) ? selectedJobIds.filter((id) => id !== job.id) : addSelection(selectedJobIds, [job.id]);
		if (!event.shiftKey || !sortedJobs.some((item) => item.id === jobAnchor)) jobAnchor = job.id;
	}
	function jobKey(event: KeyboardEvent, job: Job) {
		if (event.key !== ' ') return;
		event.preventDefault();
		if (!event.repeat) { selectJob(job, event, true); inspectorOpen = true; }
	}
	function clearSelection() { selectedJobIds = []; jobAnchor = null; }
	function selectProgress(item: ProgressItem, event: Pick<MouseEvent, 'shiftKey'>, toggle = false) {
		const anchor = progressAnchor;
		const extendsRange = event.shiftKey;
		focused = item; inspectorOpen = true;
		if (extendsRange) selectedProgressIds = addSelection(selectedProgressIds, selectionRange(sortedProgress, (row) => row.group_id, anchor, item.group_id).map((row) => row.group_id));
		else if (toggle) selectedProgressIds = selectedProgressIds.includes(item.group_id) ? selectedProgressIds.filter((id) => id !== item.group_id) : addSelection(selectedProgressIds, [item.group_id]);
		if (!extendsRange || !sortedProgress.some((row) => row.group_id === anchor)) progressAnchor = item.group_id;
	}
	function progressKey(event: KeyboardEvent, item: ProgressItem) { if (event.key === ' ') { event.preventDefault(); if (!event.repeat) selectProgress(item, event, true); } }
	async function applyAssetMetadata(patch: AssetMetadataPatch) {
		const client = workspace.client, projectId = workspace.project?.id;
		const assetIds = selectedProgressIds.length ? selectedProgressIds : (!isJob(focused) && focused ? [focused.group_id] : []);
		if (!client || !projectId || !canWrite || !assetIds.length) return;
		if (assetIds.length > 250) { actionError = 'Metadata changes are limited to 250 assets at a time.'; return; }
		actionRequest?.abort();
		const control = actionRequest = new AbortController();
		const current = () => actionRequest === control && !control.signal.aborted && workspace.client === client && workspace.project?.id === projectId;
		actionBusy = true; actionError = '';
		try {
			await client.request('/v2/dashboard/assets/metadata', { method: 'PATCH', signal: AbortSignal.any([control.signal, workspace.signal]), body: JSON.stringify({ asset_ids: assetIds, ...patch }) });
			if (!current()) return;
			await refresh();
		} catch (reason) { if (current()) actionError = reason instanceof Error ? reason.message : 'Asset metadata could not be updated.'; }
		finally { if (current()) actionBusy = false; }
	}
	function setJobSort(column: string): void { jobsTable = { ...jobsTable, sort: column, direction: jobsTable.sort === column && jobsTable.direction === 'asc' ? 'desc' : 'asc' }; }
	function setProgressSort(column: string): void { progressTable = { ...progressTable, sort: column, direction: progressTable.sort === column && progressTable.direction === 'asc' ? 'desc' : 'asc' }; }
	function setView(next: typeof view) {
		if (searchTimer) clearTimeout(searchTimer);
		if (next !== 'assets') { selectedProgressIds = []; progressAnchor = null; }
		if (next === 'activity' || next === 'queue') {
			setJobScope(next === 'queue' ? 'all' : 'history');
			return;
		}
		view = next;
		if (next === 'assets' || next === 'collections') progress = null;
		focused = null;
		jobDetail = null;
		filterChanged();
	}
	function setJobScope(scope: JobScope): void {
		view = scope === 'all' || scope === 'queued' ? 'queue' : 'activity';
		jobScope = scope;
		activities = null;
		focused = null;
		jobDetail = null;
		jobAnchor = null;
		filterChanged();
	}
	function filterChanged() { loadedPages = 1; void refresh(); }
	function searchChanged() { if (searchTimer) clearTimeout(searchTimer); searchTimer = setTimeout(filterChanged, 300); }
	let lastJobSort = untrack(() => `${jobsTable.sort}:${jobsTable.direction}`);
	let lastProgressSort = untrack(() => `${progressTable.sort}:${progressTable.direction}`);
	$effect(() => {
		const jobSort = `${jobsTable.sort}:${jobsTable.direction}`;
		const progressSort = `${progressTable.sort}:${progressTable.direction}`;
		const changed = (jobView && jobSort !== lastJobSort) || (progressView && progressSort !== lastProgressSort);
		lastJobSort = jobSort; lastProgressSort = progressSort;
		if (changed) untrack(() => { loadedPages = 1; void refresh(); });
	});
	onDestroy(() => { refreshRequest?.abort(); actionRequest?.abort(); if (searchTimer) clearTimeout(searchTimer); });
</script>
<section class="status-workbench" aria-labelledby="status-heading">
	{#snippet jobValue(column: string, job: Job)}
		{#if column === 'status'}
			<span title={job.error_message ? displayError(job) : undefined}>{stateLabel(job)}{attemptLabel(job) ? ` · ${attemptLabel(job)}` : ''}{job.archived ? ' · archived' : ''}</span>
		{:else if column === 'asset'}{job.asset_filename ?? job.asset_id ?? 'Not attributed'}
		{:else if column === 'progress'}{progressLabelWithFrameRate(job)}
		{:else}{time(job.updated_at)}{/if}
	{/snippet}
	{#snippet filters()}
		<WorkspaceRail title={processContext ? 'Process workspace' : 'Status workspace'} onclose={() => filtersOpen = false}>
			<h3 class="rail-label">Browse</h3>
			{#if processContext && workspace.project}
				<ProcessBrowseNavigation projectKey={workspace.project.project_key} active="queue" />
			{:else}
			<nav class="rail-nav" aria-label="Status views">
				{#each [['activity', 'Activity'], ['assets', 'Assets'], ['collections', 'Collections'], ['queue', 'Queue'], ['health', 'Health']] as item}
					<button type="button" aria-pressed={view === item[0]} class:active={view === item[0]} onclick={() => setView(item[0] as typeof view)}>{item[1]}</button>
				{/each}
			</nav>
			{/if}
			{#if jobView}{#if processContext || view === 'activity'}<h3 class="rail-label">Job filters</h3>{/if}
				{#if processContext}<label class="check"><input type="checkbox" checked={view === 'activity'} onchange={(event) => setView(event.currentTarget.checked ? 'activity' : 'queue')} /> Include finished jobs</label>{/if}
				{#if view === 'activity'}<label class="check"><input type="checkbox" bind:checked={includeArchived} onchange={filterChanged} /> Include archived jobs</label>{/if}
			{:else if progressView}<h3 class="rail-label">Scope</h3><label>Search {view}<input type="search" bind:value={search} oninput={searchChanged} placeholder={view === 'assets' ? 'Asset filename' : 'Collection name'} /></label>{/if}
			<p class="boundary" title="Worker counts cover the whole server.">Project records only</p>
		</WorkspaceRail>
	{/snippet}
	{#snippet inspector()}
		<section class="status-inspector" aria-labelledby="status-inspector-heading">
			<header><h2 id="status-inspector-heading">{processContext ? 'Job inspector' : 'Status inspector'}</h2><button class="quiet" type="button" aria-label="Close inspector" onclick={() => inspectorOpen = false}>×</button></header>
			{#if !focused}<p>Choose an activity, asset, collection, or queue item to inspect.</p>
			{:else if focusedJob}
				<h3>{activityLabel(focusedJob)}</h3>
				{#if activityNote(focusedJob)}<p class="activity-note">{activityNote(focusedJob)}</p>{/if}
				{#if focusedJob.generation_id}<p><a href={appPath(`/projects/${encodeURIComponent(workspace.project?.project_key ?? '')}/review?generation=${encodeURIComponent(focusedJob.generation_id)}`)}>View in Review</a></p>{#if !focusedJob.generation_completed_at}<p class="boundary">Committed frame ROIs are retained here. This processing generation is incomplete.</p>{/if}{/if}
				{#if focusedJob.processing_warnings?.length}<div class="processing-warnings" role="status"><strong>Processing notices</strong>{#each focusedJob.processing_warnings as warning}<p>{warning}</p>{/each}{#if focusedJob.source_frame_count_decoded != null}<p>{focusedJob.source_frame_count_decoded.toLocaleString()} decoded frames · {focusedJob.source_frame_count_reported?.toLocaleString() ?? 'unknown'} reported by container</p>{/if}</div>{/if}
				<dl><div><dt>State</dt><dd>{stateLabel(focusedJob)}{focusedJob.archived ? ' · archived' : ''}</dd></div>{#if attemptLabel(focusedJob)}<div><dt>Attempt</dt><dd>{attemptLabel(focusedJob)}</dd></div>{/if}<div><dt>Job</dt><dd><code>{focusedJob.id}</code></dd></div><div><dt>Asset</dt><dd>{focusedJob.asset_filename ?? focusedJob.asset_id ?? 'Not attributed to one asset'}</dd></div><div><dt>Progress</dt><dd>{progressLabel(focusedJob)}</dd></div>{#if inspectedFrameRate}<div><dt>Processing rate</dt><dd>{inspectedFrameRate}</dd></div>{/if}{#if focusedJob.ml_stage}<div><dt>ML evidence</dt><dd>{mlLabel(focusedJob)}{#if focusedJob.ml_stage.consumer_job_id && focusedJob.ml_stage.consumer_job_id !== focusedJob.id} · <button class="inline-link" type="button" onclick={() => openMlJob(focusedJob)}>Open ML job</button>{/if}</dd></div>{/if}<div><dt>Created</dt><dd>{time(focusedJob.created_at)}</dd></div>
					<div><dt>First claimed</dt><dd>{focusedJob.started_at ? time(focusedJob.started_at) : 'Not claimed'}</dd></div>
					<div><dt title="Elapsed time from the first worker claim to the recorded finish, including any retries and pauses.">Time to finish</dt><dd>{elapsed(focusedJob.started_at, focusedJob.finished_at)}</dd></div>
					<div><dt title="Elapsed time from creation to completion for finished jobs, or to now while the job is active.">Total age</dt><dd>{elapsed(focusedJob.created_at, focusedJobFinished ? focusedJob.finished_at : jobClock)}</dd></div>
					<div><dt>Updated</dt><dd>{time(focusedJob.updated_at)}</dd></div>{#if focusedJob.error_message}<div><dt>Last recorded error</dt><dd>{displayError(focusedJob)}</dd></div>{/if}</dl>
				{#if isFailureNotice(focusedJob)}<button class="quiet" type="button" onclick={() => noticeDismissed(focusedJob) ? restoreNotice(focusedJob) : dismissNotice(focusedJob)}>{noticeDismissed(focusedJob) ? 'Show job notice' : 'Dismiss job notice'}</button>{/if}
				{#if canWrite}<div class="job-actions" aria-label="Focused job actions">
					<button type="button" disabled={actionBusy || terminal.has(focusedJob.status) || focusedJob.status === 'paused' || focusedJob.control_reason?.startsWith('pause_requested:')} onclick={() => jobAction('pause')}>Pause</button>
					<button type="button" disabled={actionBusy || focusedJob.status !== 'paused'} onclick={() => jobAction('resume')}>Resume</button>
					<button type="button" disabled={actionBusy || focusedJob.archived || !['failed', 'cancelled', 'dead_lettered'].includes(focusedJob.status)} onclick={() => jobAction('retry')}>Retry</button>
					<button type="button" disabled={actionBusy || terminal.has(focusedJob.status)} onclick={() => jobAction('stop')}>Request stop</button>
					{#if canArchive}<button type="button" disabled={actionBusy || !terminal.has(focusedJob.status)} onclick={() => jobAction(focusedJob?.archived ? 'unarchive' : 'archive')}>{focusedJob.archived ? 'Restore' : 'Archive'}</button>{/if}
				</div><p class="boundary">Pause and cancellation are observed at worker safe boundaries. Committed products and history remain. Restore archived jobs before retrying.</p>
				{:else}<p>Job controls require project write permission.</p>{/if}
				{#if detailError}<p role="alert">{detailError}</p>{/if}
				{#if jobDetail}<details><summary>Durable job record</summary><pre>{displayJobRecord(jobDetail)}</pre></details>{/if}
				<h3>Event history</h3>{#if detailLoading}<p>Loading events…</p>{/if}
				<ol class="events">{#each jobEvents as event}<li><strong>{String(event.event_type ?? 'Event')}</strong><time>{time(String(event.created_at ?? ''))}</time>{#if event.message}<span>{String(event.message)}</span>{/if}{#if event.payload}<details><summary>Event details</summary><pre>{JSON.stringify(event.payload, null, 2)}</pre></details>{/if}</li>{/each}</ol>
				{#if nextEventAfterId !== null}<button class="quiet" type="button" disabled={detailLoading} onclick={() => void loadMoreEvents()}>Load more events</button>{:else if !detailLoading && !jobEvents.length}<p>No events recorded.</p>{/if}
			{:else if !isJob(focused)}
                <h3>{entityName(focused)}</h3>
                <dl><div><dt>Assets</dt><dd>{focused.asset_count?.toLocaleString() ?? '1'}</dd></div>
                    {#if focused.target_readiness}<div><dt>Production target</dt><dd>{focused.target_readiness.ready ? 'Complete' : `Missing ${focused.target_readiness.missing_required.map((stage) => stage.replaceAll('_', ' ')).join(', ')}`}</dd></div>{/if}
                    <div><dt>Recorded work</dt><dd>{stageText(focused.stages)}</dd></div>
                </dl>
                {#if view === 'assets' && editingProgressItems.length}
                    <AssetMetadataEditor count={selectedProgressIds.length || 1} scopeLabel={selectedProgressIds.length ? `${selectedProgressIds.length} selected` : 'Focused asset'} collections={commonCollections} emptyCollectionsLabel={selectedProgressIds.length > 1 && editingProgressItems.some((item)=>collectionItems(item).length) ? 'Mixed collections' : 'Unfiled'} metadata={commonMetadata} disabled={!canWrite || actionBusy || selectedProgressIds.length > 250 || metadataEditingBlocked} disabledReason={metadataEditingBlocked ? metadataEditingReason : !canWrite ? 'Asset metadata changes require project write permission.' : ''} onapply={applyAssetMetadata} />
                    {#if metadataEditingBlocked}<p class="boundary">{metadataEditingReason}</p>
                    {:else if selectedProgressIds.length > 250}<p class="boundary">Edit up to 250 selected assets at a time.</p>{/if}
                {/if}
                {#if focused.target_readiness}<details><summary>Exact target comparison</summary><pre>{JSON.stringify(focused.target_readiness, null, 2)}</pre></details>{/if}
                <details><summary>Operational stage history</summary><pre>{JSON.stringify(focused.stages, null, 2)}</pre></details>
            {/if}
		</section>
	{/snippet}
	<WorkbenchPanes mode={processContext ? 'process' : 'status'} bind:filtersOpen bind:inspectorOpen {filters} {inspector}>
		<section class="status-center">
			<header><div><div class="title-row"><h1 id="status-heading">{processContext ? 'Job Queue' : 'Status'}</h1><HelpChip topic="processing" label="Help with processing status" /></div><p>{overview?.as_of ? `As of ${time(overview.as_of)}` : 'Project activity and recorded processing progress'}</p></div><div class="pane-actions">{#if !filtersOpen}<button class="quiet" type="button" onclick={() => filtersOpen = true}>Open sidebar</button>{/if}{#if !inspectorOpen}<button class="quiet" type="button" onclick={() => inspectorOpen = true}>Show inspector</button>{/if}<button type="button" onclick={() => void refresh()} disabled={loading || storageLoading}>{loading || storageLoading ? 'Refreshing…' : 'Refresh'}</button></div></header>
			{#if overview}
				<dl class="indices" aria-label="Current project queue">
					<div><dt>Working</dt><dd>{workingCount.toLocaleString()}</dd></div>
					<div><dt>Queued jobs</dt><dd>{queuedJobCount.toLocaleString()}</dd></div>
					{#if overview.backlog}
						<div title="Asset entries awaiting planning across submitted runs"><dt>Assets awaiting planning</dt><dd>{overview.backlog.assets_awaiting_planning.toLocaleString()}</dd></div>
						{#if overview.backlog.planning_submissions}<div><dt>Runs being planned</dt><dd>{overview.backlog.planning_submissions.toLocaleString()}</dd></div>{/if}
						{#if overview.backlog.deferred_successor_dispatches}<div><dt>Deferred follow-up jobs</dt><dd>{overview.backlog.deferred_successor_dispatches.toLocaleString()}</dd></div>{/if}
					{/if}
					{#if oracleWaitingCount}<div><dt>Waiting for Oracle Builder</dt><dd>{oracleWaitingCount.toLocaleString()}</dd></div>{/if}
					{#if retryingCount}<div><dt>Retrying</dt><dd>{retryingCount.toLocaleString()}</dd></div>{/if}
					<div><dt>Paused</dt><dd>{Number(overview.queue.total.paused ?? 0).toLocaleString()}</dd></div>
					<div class="attention-summary" class:attention={attentionCount > 0}>
						<dt><button class="link-button" type="button" aria-haspopup="dialog" aria-describedby="needs-attention-count" disabled={actionBusy} onclick={openStoppedJobs}>Needs attention</button></dt>
						<dd id="needs-attention-count">{attentionCount.toLocaleString()}</dd>
					</div>
					<div><dt>API</dt><dd>{overview.health.api.status === 'available' ? 'Connected' : overview.health.api.status}</dd></div>
					<div class="workers"><dt>Workers</dt><dd>{overview.workers.online.toLocaleString()} online · {overview.workers.busy.toLocaleString()} active <small title="Worker activity covers the server; job counts above are limited to this project.">(server)</small></dd></div>
				</dl>
				{#if overview.throughput}
					<dl class="indices throughput" aria-label="Recent project throughput">
						<div title={overview.throughput.processing.window_seconds ? 'Estimated from recently committed processing frames' : 'Estimated from recent progress reported by active processing jobs'}><dt>Processing</dt><dd>{rate(overview.throughput.processing.units_per_second, 'frames')}</dd></div>
						<div title="ROIs with evidence committed during the measurement window"><dt>ML classification</dt><dd>{rate(overview.throughput.ml.units_per_second, 'ROIs')}</dd></div>
						{#if overview.throughput.ml.window_seconds}<div><dt>ML measurement window</dt><dd>{(overview.throughput.ml.window_seconds / 60).toLocaleString(undefined, { maximumFractionDigits: 1 })} min</dd></div>{/if}
					</dl>
				{/if}
				{#if oracleRecovery && oracleRecovery.total_recoverable > 0}
					<section class="oracle-recovery" aria-label="Oracle Builder recovery">
						<div><strong>Oracle Builder jobs</strong><span>{oracleRecovery.waiting.toLocaleString()} waiting for Oracle Builder · {oracleRecovery.manual_retry_eligible.toLocaleString()} eligible to retry</span><HelpChip topic="oracle-recovery" label="Help with Oracle Builder recovery" /></div>
						{#if oracleRecovery.auto_recovery.enabled}<small title="Only jobs waiting on this dependency resume automatically. Paused, cancelled and exhausted jobs remain under your control.">Auto-recovery · every {oracleRecovery.auto_recovery.poll_seconds} seconds</small>{/if}
						{#if canWrite}<button type="button" disabled={recoveryBusy || oracleRecovery.processing_open === false} title={oracleRecovery.processing_open === false ? "Revert to Processing to retry jobs." : undefined} onclick={() => void retryOracleBuilderJobs()}>{recoveryBusy ? 'Retrying Oracle Builder jobs…' : 'Retry Oracle Builder jobs'}</button>{/if}
					</section>
				{:else if recoveryError}<p class="recovery-error" role="status">{recoveryError}</p>
				{/if}
			{/if}
			{#if view === 'activity' && includeArchived || (progressView && search.trim())}<div class="view-filter-chips" aria-label="Active view filters">
				{#if progressView && search.trim()}<button type="button" onclick={() => { search = ''; filterChanged(); }}>Search: {search} ×</button>{/if}
				{#if view === 'activity' && includeArchived}<button type="button" onclick={() => { includeArchived = false; filterChanged(); }}>Archived included ×</button>{/if}
			</div>{/if}
			{#if error}<p class="error" role="alert">{error}{overview ? ' The displayed snapshot may be stale.' : ''}</p>{/if}
			{#if actionMessage}<p class="success" role="status">{actionMessage}</p>{/if}{#if actionError}<p class="error" role="alert">{actionError}</p>{/if}
			{#if loadedPages > 1}<p class="boundary">Automatic refresh is held while additional pages are open. Refresh returns to the first page; sticky selections remain.</p>{/if}
			{#if view === 'health'}
				<section class="health" aria-label="End-user health">
					<h2>End-user health</h2>
					<SkerryHealth health={storageHealth} loading={storageLoading} error={storageError} />
					<table aria-label="API and queue health"><tbody>
						<tr><th scope="row">API, database and queue</th><td>{overview?.health.status ?? (loading ? 'Checking…' : 'Unavailable')}{overview?.health.reasons.length ? ` · ${overview.health.reasons.map(healthLabel).join(', ')}` : ''}</td></tr>
						<tr><th scope="row">Server workers</th><td>{overview?.workers.online ?? '—'} online · {overview?.workers.busy ?? '—'} busy <small>(server-wide)</small></td></tr>
						<tr><th scope="row">Project job records</th><td>{String(overview?.queue.total.job_count ?? '—')} total</td></tr>
						{#each Object.entries(overview?.queue.health ?? {}) as [name, value]}{#if typeof value === 'number'}<tr><th scope="row">{healthLabel(name)}</th><td>{healthValue(name, value)}</td></tr>{/if}{/each}
					</tbody></table>
				</section>
			{:else if progressView}
				<section><h2>{view === 'assets' ? 'Asset stage progress' : 'Collection stage progress'} <small class="loaded">{progress?.items.length ?? 0} loaded</small></h2>{#if progress?.comparison_target && view === 'assets'}<p class="boundary" title="Only the bounded loaded asset page is assessed. Completion requires exact immutable stage fingerprints.">Compared with Production target · {progress.comparison_target.preset_name} v{progress.comparison_target.preset_revision_number}</p>{:else if progress?.comparison_target && view === 'collections'}<p class="boundary">Collection rows show recorded operational history. <button class="link-button" type="button" onclick={() => setView('assets')}>Open Assets</button> for bounded exact comparison with {progress.comparison_target.preset_name} v{progress.comparison_target.preset_revision_number}.</p>{:else}<p class="boundary">No project Production target is set; recorded operational history is shown.</p>{/if}
					<div class="browser-controls"><ViewModeControl label="Progress view" bind:value={displayView} />{#if progress}{#key view}<TableControls columns={progressColumns} preferenceKey={`status.${view}`} bind:settings={progressTable} sortOptions={progressSortOptions} showColumns={displayView === 'list'} showSort={displayView !== 'list'} />{/key}{/if}</div>
                    {#if selectedProgressIds.length}<div class="selection-actions" aria-label="Selected asset actions"><span>{selectedProgressIds.length} selected</span><button class="quiet" type="button" onclick={()=>{selectedProgressIds=[];progressAnchor=null;}}>Clear selection</button><button class="quiet" type="button" onclick={()=>inspectorOpen=true}>{view === 'assets' && canWrite ? 'Edit metadata' : 'Show inspector'}</button></div>{/if}
					{#if displayView === 'list'}
					<div class="table-scroll"><table aria-label={view === 'assets' ? 'Asset stage progress' : 'Collection stage progress'}><thead><tr>{#each progressTable.columns as column}<th scope="col" aria-sort={progressSortOptions.some((option) => option.id === column) ? (progressTable.sort === column ? (progressTable.direction === 'asc' ? 'ascending' : 'descending') : 'none') : undefined}>{#if progressSortOptions.some((option) => option.id === column)}<TableSortButton label={progressColumns.find((item) => item.id === column)?.label ?? column} {column} sort={progressTable.sort} direction={progressTable.direction} onsort={setProgressSort} />{:else}{progressColumns.find((item) => item.id === column)?.label}{/if}</th>{/each}</tr></thead><tbody>
						{#each sortedProgress as item (item.group_id)}<!-- svelte-ignore a11y_click_events_have_key_events a11y_no_noninteractive_element_interactions -->
							<tr data-focusable-row data-asset-id={item.group_id} class:focused={!isJob(focused) && focused?.group_id === item.group_id} class:selected={selectedProgressIds.includes(item.group_id)} onclick={(event) => selectProgress(item, event)} ondblclick={(event) => { event.preventDefault(); selectProgress(item, event, true); }} onkeydown={(event) => progressKey(event, item)} tabindex="0">{#each progressTable.columns as column}<td title={column.startsWith('stage:') && !item.target_readiness ? item.stages.filter((row) => row.stage === column.slice(6)).map((row) => `${row.evidence_source ?? 'Recorded stage'}${row.latest_job ? `; latest job ${row.latest_job.status}` : ''}${!row.progress?.total_known ? '; total not recorded' : ''}`).join(', ') || 'No stage-level completion record is available.' : undefined}>{#if column === 'name'}<button class="row-name" type="button" aria-pressed={selectedProgressIds.includes(item.group_id)} onclick={(event) => { event.stopPropagation(); selectProgress(item, event); }}>{entityName(item)}</button>{:else if column === 'count'}{item.asset_count?.toLocaleString() ?? '1'}{:else if column === 'collection'}{metadataValue(item, 'collections')}{:else if column === 'production'}{item.target_readiness ? item.target_readiness.ready ? 'Complete' : 'Incomplete' : item.production_preset_name ?? (item.preferred_generation_id ? 'Selected generation' : 'Not selected')}{:else if column.startsWith('stage:')}{item.target_readiness ? targetStageCell(item, column.slice(6)) : stageCell(item.stages, column.slice(6))}{:else if progress?.column_catalog?.some((entry) => entry.id === column)}{metadataValue(item, column)}{:else}{stageText(item.stages)}{/if}</td>{/each}</tr>
						{:else}<tr><td colspan={progressTable.columns.length}>{loading ? 'Loading recorded progress…' : error && !progress ? 'Recorded progress is unavailable.' : 'No matching active assets or collections.'}</td></tr>{/each}
					</tbody></table></div>
					{:else}
						<div class="card-browser" class:filmstrip={displayView === 'filmstrip'} role="group" aria-label={view === 'assets' ? 'Asset progress cards' : 'Collection progress cards'}>
							{#each sortedProgress as item (item.group_id)}
								<button type="button" class="status-card" class:focused={!isJob(focused) && focused?.group_id === item.group_id} class:selected={selectedProgressIds.includes(item.group_id)} aria-pressed={selectedProgressIds.includes(item.group_id)} onkeydown={(event) => progressKey(event, item)} onclick={(event) => selectProgress(item, event)} ondblclick={(event) => { event.preventDefault(); selectProgress(item, event, true); }}>
									{#if view === 'assets'}<AssetSourceThumbnail assetId={item.group_id} client={workspace.client} signal={workspace.signal} alt={`First frame of ${entityName(item)}`} size={displayView === 'filmstrip' ? 116 : 172} />{:else}<span class="schematic"><strong>{item.asset_count?.toLocaleString() ?? 'Unknown'}</strong><span>assets in collection</span></span>{/if}
									<strong class="card-name">{entityName(item)}</strong>
									{#if item.target_readiness}{#each item.target_readiness.stages.filter((stage) => stage.required) as stage}<span class="stage-summary"><b>{stage.label}</b><span>{targetStageCell(item, stage.id)}</span></span>{/each}{:else}{#each [...new Set(item.stages.map((stage) => stage.stage))] as stage}<span class="stage-summary"><b>{stage.replaceAll('_', ' ')}</b><span>{stageCell(item.stages, stage)}</span></span>{:else}<span>Unknown · no recorded work</span>{/each}{/if}
								</button>
							{:else}<p>{loading ? 'Loading recorded progress…' : error && !progress ? 'Recorded progress is unavailable.' : 'No matching active assets or collections.'}</p>{/each}
						</div>
					{/if}
					{#if progress?.next_cursor}<button type="button" onclick={() => void refresh(true)} disabled={loading}>Load next progress page</button>{/if}
				</section>
			{:else}
				<section><h2>{view === 'queue' ? queuedOnly ? 'Queued jobs' : 'Queue' : 'Recent activity'} <small class="loaded">{jobCountLabel}</small></h2>
					{#if selectedJobIds.length}<div class="selection-actions" aria-label="Selected job actions"><span>{selectedJobIds.length} selected{hiddenSelectionCount ? ` · ${hiddenSelectionCount} outside this result page` : ''}</span><button class="quiet" type="button" onclick={clearSelection}>Clear selection</button>{#if canWrite}{#each [['pause', 'Pause selected'], ['resume', 'Resume selected'], ['stop', 'Stop selected'], ['archive', 'Archive selected']] as action}<button type="button" disabled={actionBusy} onclick={() => void applyAction(action[0] as Action, [...selectedJobIds])}>{action[1]}</button>{/each}{/if}</div>{/if}
					<div class="browser-controls">
						<label class="queue-scope">Show <select value={jobScope} onchange={(event) => setJobScope(event.currentTarget.value as JobScope)}>
							<option value="all">All queue jobs</option>
							<option value="queued">Queued only</option>
							<option value="hide-completed">Hide completed jobs</option>
							<option value="completed">Completed jobs only</option>
							<option value="history">All jobs</option>
						</select></label>
						<ViewModeControl label="Job view" bind:value={displayView} /><TableControls columns={jobColumns} preferenceKey="status.activities" bind:settings={jobsTable} sortOptions={jobSortOptions} showColumns={displayView === 'list'} showSort={displayView !== 'list'} /></div>
					<p class="boundary" title="Click to inspect. Click again or press Space to add or remove it from selection. Shift selects the displayed range.">Selection: Space · Shift range</p>
					{#if displayView === 'list'}
					<div class="table-scroll"><table aria-label="Queue activity"><thead><tr>{#each jobsTable.columns as column}<th scope="col" aria-sort={jobSortOptions.some((option) => option.id === column) ? (jobsTable.sort === column ? (jobsTable.direction === 'asc' ? 'ascending' : 'descending') : 'none') : undefined}>{#if jobSortOptions.some((option) => option.id === column)}<TableSortButton label={jobColumns.find((item) => item.id === column)?.label ?? column} {column} sort={jobsTable.sort} direction={jobsTable.direction} onsort={setJobSort} />{:else}{jobColumns.find((item) => item.id === column)?.label}{/if}</th>{/each}</tr></thead><tbody>
						{#each sortedJobs as job (job.id)}<!-- svelte-ignore a11y_click_events_have_key_events a11y_no_noninteractive_element_interactions -->
							<tr data-focusable-row data-job-id={job.id} class:focused={focusedJob?.id === job.id} class:selected={selectedJobIds.includes(job.id)} class:retrying={job.status === 'queued' && Boolean(job.error_message)} class:attention={['failed', 'dead_lettered'].includes(job.status)} onclick={(event) => { selectJob(job, event); inspectorOpen = true; }}>{#each jobsTable.columns as column}<td>{#if column === 'summary'}<div class="activity-cell"><button class="row-name" type="button" title={activityLabel(job)} aria-pressed={selectedJobIds.includes(job.id)} onkeydown={(event) => jobKey(event, job)} onclick={(event) => { event.stopPropagation(); selectJob(job, event); inspectorOpen = true; }}>{activityLabel(job)}</button>{#if activityNote(job)}<small class="activity-note">{activityNote(job)}</small>{/if}{#if isFailureNotice(job) && !noticeDismissed(job)}<div class="job-notice"><small class="job-error" title={displayError(job)}>{displayError(job)}</small><button class="notice-close" type="button" aria-label="Dismiss this notice" onclick={(event) => { event.stopPropagation(); dismissNotice(job); }}>×</button></div>{/if}</div>{:else if column === jobFocusColumn}
								<button class="row-name" type="button" aria-label={`Inspect job ${activityLabel(job)}`} aria-pressed={selectedJobIds.includes(job.id)} onkeydown={(event) => jobKey(event, job)} onclick={(event) => { event.stopPropagation(); selectJob(job, event); inspectorOpen = true; }}>
									{@render jobValue(column, job)}
								</button>
							{:else}{@render jobValue(column, job)}{/if}</td>{/each}</tr>
						{:else}<tr><td colspan={jobsTable.columns.length}>{loading ? 'Loading jobs…' : error && !activities ? 'Job activity is unavailable.' : view === 'queue' ? queuedOnly ? 'No queued jobs.' : 'No queued, active or paused jobs.' : 'No matching job activity.'}</td></tr>{/each}
					</tbody></table></div>
					{:else}
						<div class="card-browser" class:filmstrip={displayView === 'filmstrip'} role="group" aria-label="Job cards">
							{#each sortedJobs as job (job.id)}
								<button type="button" class="status-card" data-job-id={job.id} class:focused={focusedJob?.id === job.id} class:selected={selectedJobIds.includes(job.id)} aria-pressed={selectedJobIds.includes(job.id)} onkeydown={(event) => jobKey(event, job)} onclick={(event) => { selectJob(job, event); inspectorOpen = true; }}>
									{#if job.asset_id}<AssetSourceThumbnail assetId={job.asset_id} client={workspace.client} signal={workspace.signal} alt={`First frame of ${job.asset_filename ?? 'job source'}`} size={displayView === 'filmstrip' ? 116 : 172} />{:else}<span class="schematic"><strong>{percent(job.progress?.percent)}</strong></span>{/if}
									<strong class="card-name">{activityLabel(job)}</strong>
									{#if activityNote(job)}<small class="activity-note">{activityNote(job)}</small>{/if}
									<span class="job-state" title={job.error_message ? displayError(job) : undefined}>{stateLabel(job)}{attemptLabel(job) ? ` · ${attemptLabel(job)}` : ''}{job.archived ? ' · archived' : ''}</span>
									<span>{job.asset_filename ?? (job.asset_id ? 'Registered source' : 'No single source asset')}</span>
									<span>{progressLabelWithFrameRate(job)}</span>
									<small>Updated {time(job.updated_at)}</small>
								</button>
							{:else}<p>{loading ? 'Loading jobs…' : error && !activities ? 'Job activity is unavailable.' : view === 'queue' ? queuedOnly ? 'No queued jobs.' : 'No queued, active or paused jobs.' : 'No matching job activity.'}</p>{/each}
						</div>
					{/if}
					{#if activities?.next_cursor}<button type="button" onclick={() => void refresh(true)} disabled={loading}>{view === 'queue' ? 'Load more jobs' : 'Load next activity page'}</button>{/if}
				</section>
			{/if}
		</section>
	</WorkbenchPanes>
	<dialog class="stopped-dialog" bind:this={stoppedDialog} aria-labelledby="stopped-jobs-title"
		onclose={() => stoppedRequest?.abort()} oncancel={(event) => { if (actionBusy) event.preventDefault(); }}>
		<header>
			<h2 id="stopped-jobs-title">Jobs needing attention</h2>
			<button class="quiet" type="button" disabled={actionBusy} onclick={() => stoppedDialog?.close()}>Close</button>
		</header>
		<p>Failed jobs and jobs that exhausted their retries in this project.</p>
		{#if !canWrite}<p>Retrying jobs requires project write permission.</p>{/if}
		{#if stoppedError}<p class="error" role="alert">{stoppedError} <button class="quiet" type="button" onclick={() => void loadStoppedJobs()}>Reload jobs</button></p>{/if}
		{#if stoppedLoading}<p role="status">Loading stopped jobs…</p>
		{:else if !stoppedError && !stoppedJobs.length}<p>No jobs need attention.</p>{/if}
		{#if stoppedJobs.length}
			<ul class="stopped-list" aria-label="Stopped jobs">
				{#each stoppedJobs as job (job.id)}
					<li data-job-id={job.id}>
						{#if canWrite}<input type="checkbox" aria-label={`Select ${activityLabel(job)}${job.asset_filename ? ` for ${job.asset_filename}` : ''}`}
							disabled={actionBusy || stoppedLoading} checked={stoppedSelection.includes(job.id)}
							onchange={(event) => stoppedSelection = event.currentTarget.checked ? [...stoppedSelection, job.id] : stoppedSelection.filter((id) => id !== job.id)} />{/if}
						<div>
							<strong>{activityLabel(job)}</strong>
							<small>{job.status === 'dead_lettered' ? 'Retries exhausted' : 'Failed'}{job.asset_filename ? ` · ${job.asset_filename}` : ''}{attemptLabel(job) ? ` · ${attemptLabel(job)}` : ''}</small>
							{#if job.error_message}<small>{displayError(job)}</small>{/if}
						</div>
					</li>
				{/each}
			</ul>
			{#if stoppedCursor}<button class="quiet" type="button" disabled={stoppedLoading || actionBusy} onclick={() => void loadStoppedJobs(true)}>Load more stopped jobs</button>{/if}
		{/if}
		{#if actionMessage}<p role="status">{actionMessage}</p>{/if}
		{#if actionError}<p class="error" role="alert">{actionError}</p>{/if}
		{#if canWrite}
			<footer>
				<button class="quiet" type="button" disabled={!stoppedJobs.length || actionBusy || stoppedLoading}
					onclick={() => stoppedSelection = stoppedSelection.length === stoppedJobs.length ? [] : stoppedJobs.map((job) => job.id)}>{stoppedSelection.length && stoppedSelection.length === stoppedJobs.length ? 'Clear selection' : 'Select loaded jobs'}</button>
				<button type="button" disabled={!stoppedSelection.length || actionBusy || stoppedLoading}
					onclick={() => void retryStoppedJobs()}>{actionBusy ? 'Retrying…' : 'Retry stopped jobs'}{!actionBusy && stoppedSelection.length ? ` (${stoppedSelection.length})` : ''}</button>
			</footer>
		{/if}
	</dialog>
</section>

<style>
	.attention-summary { position: relative; }
	.attention-summary button::after { content: ''; position: absolute; inset: 0; }
	.indices .attention button { color: var(--wb-bad); }
	.stopped-dialog { width: min(36rem, calc(100vw - 2rem)); max-height: calc(100dvh - 2rem); padding: 1rem; border: 1px solid var(--wb-divider-strong); border-radius: .4rem; background: var(--wb-surface); color: var(--wb-text); }
	.stopped-dialog::backdrop { background: rgb(15 30 34 / .5); }
	.stopped-dialog header, .stopped-dialog footer { display: flex; align-items: center; justify-content: space-between; gap: .5rem; flex-wrap: wrap; }
	.stopped-dialog h2 { margin: 0; font-size: var(--wb-font-title); }
	.stopped-dialog .error { color: var(--wb-bad); }
	.stopped-dialog footer { margin-top: .75rem; }
	.stopped-list { list-style: none; margin: .5rem 0; padding: 0; max-height: 45dvh; overflow: auto; }
	.stopped-list li { display: flex; gap: .5rem; align-items: flex-start; padding: .45rem .2rem; border-top: 1px solid var(--wb-divider); overflow-wrap: anywhere; }
	.stopped-list input { flex: none; }
	.stopped-list small { display: block; color: var(--wb-text-secondary); }
	.job-notice{display:flex;align-items:start;gap:.3rem;min-width:0}.job-notice .job-error{flex:1;min-width:0}.notice-close{flex:0 0 auto;min-height:1.25rem;line-height:1;padding:0 .25rem;background:transparent;border:0;color:var(--wb-text-secondary)}
	.view-filter-chips{display:flex;gap:.3rem;flex-wrap:wrap;padding:.4rem 0}.view-filter-chips button{font-size:var(--wb-font-caption)}
	.status-workbench { height: 100%; min-height: 0; }.status-center { height: 100%; min-height: 0; display: flex; flex-direction: column; overflow: hidden; padding: .7rem; }
	.status-center > header, .status-center > p, .indices { flex-shrink: 0; }.status-center > section { flex: 1; min-height: 0; display: flex; flex-direction: column; }.status-center > section > :not(.table-scroll):not(.card-browser) { flex-shrink: 0; }.status-center > .health { overflow: auto; }
	.status-center > .oracle-recovery { flex: 0 0 auto; }
	.browser-controls { display: flex; flex-wrap: wrap; gap: .4rem .7rem; align-items: center; }
	.processing-warnings { margin-block: .5rem; padding: .5rem; border-left: 3px solid var(--wb-warn); background: color-mix(in srgb, var(--wb-warn) 12%, var(--wb-surface)); font-size: var(--wb-font-caption); }.processing-warnings p { margin: .3rem 0; }
	.card-browser { flex: 1; min-height: 0; overflow: auto; display: grid; grid-template-columns: repeat(auto-fill, minmax(min(100%, 13rem), 1fr)); grid-auto-rows: max-content; align-content: start; align-items: start; gap: .6rem; padding: .35rem; }
	.card-browser.filmstrip { display: flex; align-items: start; }.card-browser.filmstrip > .status-card { flex: 0 0 min(14rem, 100%); }
	.status-card { display: flex; flex-direction: column; align-items: center; gap: .4rem; min-width: 0; height: max-content; padding: .55rem; text-align: left; font-weight: 400; color: var(--wb-text); border: 1px solid var(--wb-divider); background: var(--wb-surface); }
	.status-card > :global(*) { flex-shrink: 0; }
	.status-card > strong, .status-card > span, .status-card > small { width: 100%; overflow-wrap: anywhere; }.status-card .card-name { font-size: var(--wb-font-small); }.status-card small, .stage-summary { color: var(--wb-text-secondary); font-size: var(--wb-font-caption); }.status-card .job-state { color: var(--wb-accent-strong); font-weight: 700; }
	.status-card:hover, .status-card.focused { background: var(--wb-focused-bg); }.status-card.selected { background: var(--wb-selection-bg); }.schematic { display: grid; place-content: center; gap: .4rem; min-height: 7.25rem; padding: .5rem; text-align: center; background: var(--wb-surface-subtle); }.schematic strong { font-size: var(--wb-font-heading); }.stage-summary { display: grid; gap: .15rem; }
	.status-center > header, .status-inspector > header { display: flex; justify-content: space-between; align-items: start; gap: .75rem; border-bottom: 1px solid var(--wb-divider); padding-bottom: .55rem; }.title-row { display:flex; align-items:center; gap:.35rem; }
	h1, h2, h3 { margin: 0; font-size: var(--wb-font-heading); }.loaded { color: var(--wb-text-secondary); font-size: var(--wb-font-caption); font-weight: 500; }h2, h3 { margin-block: .6rem .3rem; }.status-center p { color: var(--wb-text-secondary); margin: .35rem 0; }
	.pane-actions, .job-actions, .selection-actions { display: flex; flex-wrap: wrap; align-items: center; gap: .35rem; }button { min-height: var(--wb-control-compact); padding: .25rem .45rem; }.quiet { color: var(--wb-accent-strong); background: transparent; border-color: var(--wb-divider-strong); }
	.rail-label { margin: .65rem 0 .35rem; color: var(--wb-text-secondary); font-size: var(--wb-font-caption); text-transform: uppercase; letter-spacing: .04em; }.rail-nav { display: grid; gap: .15rem; }.rail-nav button { text-align: left; color: var(--wb-text); background: transparent; border-color: transparent; }.rail-nav button.active { color: var(--wb-accent-strong); background: var(--wb-focused-bg); }
	:global(.workspace-rail) label { display: grid; gap: .25rem; margin: .5rem 0; font-size: var(--wb-font-small); font-weight: 700; }:global(.workspace-rail) .check { display: flex; align-items: center; }.check input { min-height: auto; }
	.boundary { font-size: var(--wb-font-caption); color: var(--wb-text-secondary); }.indices { display: flex; flex-wrap: wrap; gap: .45rem 1.25rem; padding: .45rem 0; margin: .15rem 0; border-bottom: 1px solid var(--wb-divider); }.indices div { display: flex; gap: .4rem; align-items: baseline; }.indices dt { color: var(--wb-text-secondary); text-transform: none; }.indices dd { margin: 0; font-weight: 700; font-variant-numeric: tabular-nums; }.indices .workers { font-size: var(--wb-font-caption); }.indices .workers dd { font-weight: 500; }.indices .attention dt, .indices .attention dd { color: var(--wb-bad); }
	.oracle-recovery { display: grid; gap: .35rem; padding: .55rem .65rem; margin: .35rem 0; border-left: 3px solid var(--wb-warn); background: color-mix(in srgb, var(--wb-warn) 10%, var(--wb-surface)); }.oracle-recovery > div { display: flex; align-items: baseline; justify-content: space-between; gap: .5rem; flex-wrap: wrap; }.oracle-recovery strong { color: var(--wb-text); }.oracle-recovery span, .oracle-recovery small { font-size: var(--wb-font-caption); }.oracle-recovery button { align-self: flex-start; }.recovery-error { font-size: var(--wb-font-caption); }
	.link-button { min-height: 0; padding: 0; border: 0; background: transparent; color: var(--wb-accent-strong); text-decoration: underline; }
	.table-scroll { flex: 1; min-height: 0; overflow: auto; border-top: 1px solid var(--wb-divider); }.table-scroll table, .health table { width: 100%; border-collapse: collapse; font-size: var(--wb-font-small); }th, td { padding: .45rem; text-align: left; vertical-align: top; border-bottom: 1px solid var(--wb-divider); }.table-scroll th { position: sticky; top: 0; z-index: 1; background: var(--wb-surface-subtle); white-space: nowrap; color: var(--wb-text-secondary); }.table-scroll td { min-width: 7rem; }.table-scroll tbody tr { cursor: pointer; background: var(--wb-surface); }.table-scroll th:first-child { left: 0; z-index: 2; }.table-scroll td:first-child { position: sticky; left: 0; background: inherit; min-width: 11rem; }.table-scroll tbody tr:hover, .table-scroll tbody tr.focused { background: var(--wb-focused-bg); }.table-scroll tbody tr.selected { background: var(--wb-selection-bg); }.table-scroll tbody tr.retrying td:first-child { box-shadow: inset 2px 0 0 var(--wb-warn); }.table-scroll tbody tr.attention td:first-child { box-shadow: inset 2px 0 0 var(--wb-bad); }.activity-cell { display: grid; gap: .15rem; }.activity-note { color: var(--wb-text-secondary); font-size: var(--wb-font-caption); overflow-wrap: anywhere; }.job-error { display: block; max-width: 26rem; overflow: hidden; color: var(--wb-bad); font-size: var(--wb-font-caption); text-overflow: ellipsis; white-space: nowrap; }.row-name { padding: 0; border: 0; background: transparent; color: var(--wb-accent-strong); font: inherit; text-align: left; }.health th { width: 45%; }
	.queue-scope { display: flex; align-items: center; gap: .3rem; font-size: var(--wb-font-caption); font-weight: 700; }
	.status-inspector { min-width: 0; padding: .65rem; overflow: auto; }.status-inspector dl { display: grid; gap: .45rem; }.status-inspector dt { font-size: var(--wb-font-caption); color: var(--wb-text-secondary); }.status-inspector dd { margin: .1rem 0 0; overflow-wrap: anywhere; }.status-inspector pre { max-height: 18rem; overflow: auto; white-space: pre-wrap; overflow-wrap: anywhere; font-size: var(--wb-font-caption); }.events { padding-left: 1.2rem; font-size: var(--wb-font-caption); }.events li { margin-block: .45rem; }.events time, .events span { display: block; color: var(--wb-text-secondary); }.status-center .success { color: var(--wb-good); }.status-center .error { color: var(--wb-bad); }
	@media (max-width: 700px) {
		.status-center { overflow-y: auto; }
		.status-center > section:last-child { flex: 0 0 auto; min-height: 22rem; }
		.table-scroll { min-height: 16rem; max-height: 65vh; }
	}
</style>
