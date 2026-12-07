<script lang="ts">
	import { tick } from 'svelte';
	import { desktopDownload } from './downloads';
	let dialog = $state<HTMLDialogElement>();
	let restoreFocus: HTMLElement | null = null;
	const visible = $derived($desktopDownload !== null && $desktopDownload.phase !== 'choosing');
	$effect(() => {
		if (!dialog) return;
		if (visible && !dialog.open) {
			restoreFocus = document.activeElement instanceof HTMLElement ? document.activeElement : null;
			dialog.showModal();
		} else if (!visible && dialog.open) {
			dialog.close();
			const target = restoreFocus; restoreFocus = null;
			void tick().then(() => { if (target?.isConnected) target.focus(); });
		}
	});
	function cancel(event?: Event) {
		event?.preventDefault();
		if ($desktopDownload?.phase !== 'finishing') $desktopDownload?.cancel();
	}
	function amount(value: number) {
		const units = ['B', 'KiB', 'MiB', 'GiB', 'TiB']; let unit = 0;
		while (value >= 1024 && unit < units.length - 1) { value /= 1024; unit++; }
		return `${value.toLocaleString(undefined, { maximumFractionDigits: unit ? 1 : 0 })} ${units[unit]}`;
	}
</script>

<dialog bind:this={dialog} aria-labelledby="download-title" oncancel={cancel}>
	<h2 id="download-title">{$desktopDownload?.phase === 'cancelling' ? 'Cancelling download…' : $desktopDownload?.phase === 'finishing' ? 'Finishing download…' : 'Saving download'}</h2>
	<p class="name">{$desktopDownload?.name}</p>
	{#if $desktopDownload}
		<p role="status">{amount($desktopDownload.written)} transferred{#if $desktopDownload.total !== null}{' '}of {amount($desktopDownload.total)}{/if}</p>
		<progress aria-label="Download progress" max={$desktopDownload.total ?? 1} value={$desktopDownload.total === null ? undefined : $desktopDownload.written}></progress>
		<button type="button" class="quiet" disabled={$desktopDownload.phase === 'cancelling' || $desktopDownload.phase === 'finishing'} onclick={() => cancel()}>Cancel download</button>
	{/if}
</dialog>

<style>
	dialog { width: min(28rem, calc(100vw - 2rem)); padding: 1.25rem; border: 1px solid var(--wb-divider); border-radius: var(--wb-radius); background: var(--wb-surface); color: var(--wb-text); }
	dialog::backdrop { background: rgb(0 0 0 / .4); }
	h2 { margin: 0 0 .75rem; font-size: var(--wb-font-section); }.name { overflow-wrap: anywhere; }
	progress { display: block; width: 100%; margin: .75rem 0 1rem; accent-color: var(--wb-accent); }
</style>
