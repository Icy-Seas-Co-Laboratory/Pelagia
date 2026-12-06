<script lang="ts">
	import StatusDashboard from '../../../../../lib/status/StatusDashboard.svelte';
	import FinalizedProcessingGuard from '../../../../../lib/projects/FinalizedProcessingGuard.svelte';
	import { getWorkspace } from '#lib/workspace.svelte';
	const workspace = getWorkspace();
</script>

<svelte:head><title>Job Queue · Process · Pelagia</title></svelte:head>

<FinalizedProcessingGuard client={workspace.client} signal={workspace.signal} mayManage={['manager', 'admin'].includes(workspace.project?.role ?? '')} projectName={workspace.project?.project_name ?? 'This project'}>
	<StatusDashboard context="process" />
</FinalizedProcessingGuard>
