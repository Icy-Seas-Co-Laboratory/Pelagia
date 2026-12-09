<script lang="ts">
	import type { Schema } from '@pelagia/api-client';

	let { health, loading, error }: {
		health: Schema['DashboardStorageHealth'] | null;
		loading: boolean;
		error: string;
	} = $props();

	const labels = {
		available: 'Available',
		degraded: 'Degraded',
		unavailable: 'Unavailable',
		unknown: 'Reachable · health unreported',
		starting: 'Starting',
		restricted: 'Status access denied by SkerryKV',
		not_configured: 'Not configured',
		unsupported: 'Metrics unavailable for this storage backend',
	};

	function bytes(value: number | null | undefined): string {
		if (value == null) return '—';
		const units = ['B', 'KiB', 'MiB', 'GiB', 'TiB', 'PiB'];
		const index = value === 0 ? 0 : Math.min(units.length - 1, Math.floor(Math.log2(value) / 10));
		return `${(value / 1024 ** index).toLocaleString(undefined, { maximumFractionDigits: 1 })} ${units[index]}`;
	}

	function budget(used: number | null | undefined, limit: number | null | undefined): string {
		return limit == null ? bytes(used) : `${bytes(used)} / ${bytes(limit)}`;
	}

	function hits(cache: Schema['DashboardStorageCache']): string {
		const { hits, misses } = cache;
		if (hits == null || misses == null) return '—';
		const lookups = hits + misses;
		return lookups === 0 ? 'No lookups yet' : (hits / lookups).toLocaleString(undefined, { style: 'percent', maximumFractionDigits: 1 });
	}

	function roleName(roles: string[]): string {
		return roles.length === 2 ? 'Cold and hot storage' : roles[0] === 'cold' ? 'Cold storage' : 'Hot storage';
	}
</script>

<section class="storage-health" aria-label="SkerryKV health">
	<h3>SkerryKV</h3>
	{#if error}<p role="alert">{error}{health ? ' Showing the previous check.' : ''}</p>{/if}
	{#if health}
		{#if health.metrics_visible}
			<p class="total"><strong>Total reported disk use</strong> <span>{health.total_disk_used_bytes == null ? 'Incomplete' : bytes(health.total_disk_used_bytes)}</span></p>
			<p>Server-wide segment and index sizes. Shared instances count once.</p>
		{:else}
			<p>Server admins can view instance-wide disk and cache metrics.</p>
		{/if}
		{#each health.instances as instance (instance.roles.join(','))}
			<div class="instance">
				<h4>{roleName(instance.roles)}</h4>
				<p class:good={instance.status === 'available'} class:warn={['degraded', 'unavailable', 'restricted'].includes(instance.status)}>{labels[instance.status]}</p>
				{#if health.metrics_visible && instance.stats_stale}<p class="warn">Disk statistics are stale.</p>{/if}
				{#if health.metrics_visible && (instance.disk || instance.cache)}
					<table aria-label={`Metrics for ${roleName(instance.roles).toLowerCase()}`}>
						<tbody>
							{#if instance.disk}
								<tr><th scope="row">Disk use</th><td>{bytes(instance.disk.used_bytes)}</td></tr>
								<tr><th scope="row">Segment files</th><td>{bytes(instance.disk.segment_bytes)}</td></tr>
								<tr><th scope="row">Index</th><td>{bytes(instance.disk.index_bytes)}</td></tr>
								<tr><th scope="row">Live payload</th><td>{bytes(instance.disk.live_payload_bytes)}</td></tr>
							{/if}
							{#if instance.cache}
								<tr><th scope="row">Payload cache memory</th><td>{budget(instance.cache.retained_bytes ?? instance.cache.bytes, instance.cache.payload_budget_bytes)}</td></tr>
								<tr><th scope="row">Cache metadata memory</th><td>{budget(instance.cache.metadata_bytes, instance.cache.metadata_budget_bytes)}</td></tr>
								<tr><th scope="row">Cached entries</th><td>{instance.cache.entries?.toLocaleString() ?? '—'}</td></tr>
								<tr><th scope="row">Cache hit rate</th><td>{hits(instance.cache)}</td></tr>
								<tr><th scope="row">Cache hits / misses</th><td>{instance.cache.hits?.toLocaleString() ?? '—'} / {instance.cache.misses?.toLocaleString() ?? '—'}</td></tr>
								<tr><th scope="row">Cache evictions</th><td>{instance.cache.evictions?.toLocaleString() ?? '—'}</td></tr>
							{:else}
								<tr><th scope="row">Cache metrics</th><td>Not reported</td></tr>
							{/if}
						</tbody>
					</table>
				{/if}
			</div>
		{/each}
	{:else if loading}
		<p role="status">Checking storage…</p>
	{/if}
</section>

<style>
	.storage-health { margin-bottom: .8rem; }
	h3, h4 { font-size: var(--wb-font-body); margin: 0; }
	h4 { margin-bottom: .25rem; }
	p { margin: .25rem 0; color: var(--wb-text-secondary); font-size: var(--wb-font-small); }
	.total { display: flex; gap: .35rem 1rem; flex-wrap: wrap; color: var(--wb-text); }
	.instance { margin-top: .7rem; padding-top: .55rem; border-top: 1px solid var(--wb-divider); }
	table { width: 100%; border-collapse: collapse; font-size: var(--wb-font-small); }
	th, td { padding: .3rem .45rem; border-bottom: 1px solid var(--wb-divider); text-align: left; vertical-align: top; }
	th { width: 45%; }
	td { font-variant-numeric: tabular-nums; }
	.good { color: var(--wb-good); }
	.warn, [role='alert'] { color: var(--wb-warn); }
</style>
