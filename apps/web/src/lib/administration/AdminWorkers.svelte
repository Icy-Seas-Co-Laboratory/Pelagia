<script lang="ts">
	import { newRequestId } from '@pelagia/desktop-ui/request-id';
	import { getWorkspace } from '#lib/workspace.svelte';
	import HelpChip from '../help/HelpChip.svelte';
	import TableControls from '../workbench/TableControls.svelte';
	import type { TableSettings } from '#lib/workbench/tablePreferences';
	const workspace = getWorkspace();
	type Worker = { worker_id: string; profile: string; managed: boolean; state: string; online: boolean; status?: string; pid?: number; capabilities?: string[]; leased_job_id?: string; shutdown_requested?: boolean; shutdown_reason?: string; last_heartbeat?: string; request_id?: string; error?: string };
	type Profile = { id: 'cpu' | 'ml'; label: string; description?: string; resource?: string; stages?: string[]; max_instances?: number };
	type Workers = { control_enabled: boolean; profiles: Profile[]; capacity: { worker_limit: number; ml_worker_limit: number; online: number; online_ml: number }; workers: Worker[] };
	let data = $state<Workers>({ control_enabled: false, profiles: [], capacity: { worker_limit: 0, ml_worker_limit: 0, online: 0, online_ml: 0 }, workers: [] }); let loading = $state(false); let error = $state(''); let refresh = $state(0); let busy = $state<string | null>(null); let profile = $state<'cpu'|'ml'|''>(''); let pendingRequestId = $state('');
	let settings = $state<TableSettings>({ columns: ['worker_id', 'profile', 'state', 'online', 'leased_job_id'], sort: 'profile', direction: 'asc' });
	const columns = [{ id: 'worker_id', label: 'Worker', required: true }, { id: 'profile', label: 'Profile' }, { id: 'state', label: 'State' }, { id: 'online', label: 'Online' }, { id: 'leased_job_id', label: 'Lease' }, { id: 'last_heartbeat', label: 'Heartbeat' }, { id: 'pid', label: 'PID' }];
	const ordered = $derived([...data.workers].sort((a,b) => String(a[settings.sort as keyof Worker] ?? '').localeCompare(String(b[settings.sort as keyof Worker] ?? '')) * (settings.direction === 'asc' ? 1 : -1)));
	function sort(column: string) { settings = { ...settings, sort: column, direction: settings.sort === column && settings.direction === 'asc' ? 'desc' : 'asc' }; }
	$effect(() => { const client = workspace.client, signal = workspace.signal, scope = new AbortController(); refresh; if (!client || !workspace.canAdminSystem) return; loading = true; error = ''; void client.request<Workers>('/v2/administration/workers', { signal: AbortSignal.any([signal, scope.signal]), cache: 'no-store' }).then((value) => { if (!scope.signal.aborted) data = value; }).catch((reason) => { if (!scope.signal.aborted) error = reason instanceof Error ? reason.message : 'Unable to load workers.'; }).finally(() => { if (!scope.signal.aborted) loading = false; }); const timer = window.setInterval(() => refresh++, 8000); return () => { window.clearInterval(timer); scope.abort(); }; });
	async function action(path: `/${string}`, key: string, body?: unknown) { const client = workspace.client; if (!client) return false; busy = key; error = ''; try { await client.request(path, { method: 'POST', signal: workspace.signal, body: body ? JSON.stringify(body) : undefined }); refresh++; return true; } catch (reason) { error = reason instanceof Error ? reason.message : 'Worker action was not accepted.'; return false; } finally { busy = null; } }
	async function start() { if (!profile) return; if (!pendingRequestId) pendingRequestId = newRequestId(); if (await action('/v2/administration/workers/start', `start:${profile}`, { profile, request_id: pendingRequestId })) { profile = ''; pendingRequestId = ''; } }
	function value(worker: Worker, column: string): string | number { if (column === 'online') return worker.online ? 'Yes' : 'No'; if (column === 'state') return worker.state === 'draining' ? 'Draining…' : worker.state; return worker[column as keyof Worker] as string | number ?? '—'; }
</script>

<section class="admin-section" aria-label="Workers">
	<div class="section-toolbar"><label>Start profile<select aria-label="Worker profile" bind:value={profile} disabled={!data.control_enabled || busy !== null}><option value="">Choose profile…</option>{#each data.profiles ?? [] as option}<option value={option.id}>{option.label}{option.resource ? ` · ${option.resource}` : ''}</option>{/each}</select></label><button class="primary" disabled={!data.control_enabled || !profile || busy !== null} onclick={() => void start()}>{busy?.startsWith('start:') ? 'Starting…' : 'Start worker'}</button><span class="muted">{data.capacity?.online ?? 0} online · {data.capacity?.online_ml ?? 0} ML</span><HelpChip topic="administration" label="Worker administration help" /><button class="quiet" disabled={loading} onclick={() => refresh++}>Refresh</button></div>
	<TableControls {columns} preferenceKey="admin-workers" bind:settings showSort={false} />
	{#if error}<p class="form-error" role="alert">{error}</p>{/if}
	<div class="table-scroll"><table><thead><tr>{#each settings.columns as column}<th><button class="table-head" onclick={() => sort(column)}>{columns.find((item) => item.id === column)?.label ?? column}{settings.sort === column ? settings.direction === 'asc' ? ' ↑' : ' ↓' : ''}</button></th>{/each}<th>Action</th></tr></thead><tbody>{#if loading}<tr><td colspan={settings.columns.length + 1}>Loading workers…</td></tr>{:else}{#each ordered as worker (worker.worker_id)}<tr>{#each settings.columns as column}<td>{value(worker, column)}</td>{/each}<td>{#if worker.online}<button class="quiet" disabled={busy !== null || worker.state === 'draining'} onclick={() => void action(`/v2/administration/workers/${encodeURIComponent(worker.worker_id)}/stop`, `stop:${worker.worker_id}`, { reason: 'Administrator requested graceful stop' })}>{worker.state === 'draining' ? 'Draining…' : 'Graceful stop'}</button>{/if}</td></tr>{:else}<tr><td colspan={settings.columns.length + 1}>No workers reported.</td></tr>{/each}{/if}</tbody></table></div>
</section>

<style>
	.table-head { border: 0; padding: 0; color: inherit; background: transparent; font: inherit; font-weight: 700; cursor: pointer; }
	select { width: 100%; }
</style>
