<script lang="ts">
  let { id, label, tabs, active, onselect }: {
    id: string;
    label: string;
    tabs: readonly string[];
    active: string;
    onselect: (tab: string) => void;
  } = $props();

  function navigate(event: KeyboardEvent, index: number) {
    const destination = {
      ArrowLeft: (index + tabs.length - 1) % tabs.length,
      ArrowRight: (index + 1) % tabs.length,
      Home: 0,
      End: tabs.length - 1,
    }[event.key];
    if (destination === undefined) return;
    event.preventDefault();
    const tab = tabs[destination];
    onselect(tab);
    document.getElementById(`${id}-tab-${tab.toLowerCase().replaceAll(" ", "-")}`)?.focus();
  }
</script>

<div class="workspace-tabs" role="tablist" aria-label={label}>
  {#each tabs as tab, index (tab)}
    <button type="button" role="tab" id={`${id}-tab-${tab.toLowerCase().replaceAll(" ", "-")}`} aria-controls={`${id}-panel-${tab.toLowerCase().replaceAll(" ", "-")}`}
      aria-selected={active === tab} tabindex={active === tab ? 0 : -1}
      onclick={() => onselect(tab)} onkeydown={(event) => navigate(event, index)}>
      {tab}
    </button>
  {/each}
</div>
