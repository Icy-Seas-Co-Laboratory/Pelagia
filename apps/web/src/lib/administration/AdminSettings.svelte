<script lang="ts">
	import OracleBuilderDialog from './OracleBuilderDialog.svelte';
	import HelpChip from '../help/HelpChip.svelte';
	let oracleOpen = $state(false);
</script>
<section class="admin-section" aria-label="Settings"><div class="settings-row"><div><h2>Oracle Builder <HelpChip topic="administration" label="Oracle Builder administration help" /></h2><p class="muted">Connection and request limits.</p></div><button onclick={() => oracleOpen = true}>Configure</button></div></section><OracleBuilderDialog open={oracleOpen} onclose={() => oracleOpen = false} />
<style>.settings-row{display:flex;align-items:center;justify-content:space-between;gap:1rem;border:1px solid var(--wb-divider);padding:.8rem;background:var(--wb-surface)}h2,p{margin:0}.muted{margin-top:.2rem}</style>
