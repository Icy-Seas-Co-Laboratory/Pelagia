<script lang="ts">
  import type { TaxonomyNode } from './classHierarchy';
  let { nodes, query, selected, onselect }: {
    nodes: TaxonomyNode[];
    query: string;
    selected: string | null;
    onselect: (path: string) => void;
  } = $props();
  let expanded = $state<Record<string, boolean>>({});
  const search = $derived(query.trim().toLowerCase().replaceAll('_', ' ').replace(/\s+/g, ' '));

  function matches(node: TaxonomyNode): boolean {
    return !search || node.key.includes(search) || node.children.some(matches);
  }
</script>

{#snippet tree(children: TaxonomyNode[])}
  <ul class="class-tree">
    {#each children.filter(matches) as node (node.key)}
      <li>
        <div class="class-node">
          {#if node.children.length && !search}
            <button class="expand-class" aria-label={`${expanded[node.key] ? 'Collapse' : 'Expand'} ${node.path}`}
              aria-expanded={!!expanded[node.key]} onclick={() => expanded[node.key] = !expanded[node.key]}>{expanded[node.key] ? '▾' : '▸'}</button>
          {/if}
          <button class:active={selected === node.path} aria-pressed={selected === node.path}
            title={node.labelNames.join(', ') || node.path} onclick={() => onselect(node.path)}>{node.name}</button>
        </div>
        {#if node.children.length && (search || expanded[node.key])}{@render tree(node.children)}{/if}
      </li>
    {/each}
  </ul>
{/snippet}
{@render tree(nodes)}
