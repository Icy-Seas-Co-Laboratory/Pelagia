<script lang="ts" module>
  export type LabelCount = {
    label_id: string;
    name: string;
    parent_label_id: string | null;
    count: number;
    candidates: number;
  };

  export type Distribution =
    | { supported: false }
    | { supported: true; total: number; unlabeled: number; labels: LabelCount[] };
</script>

<script lang="ts">
  import { labelParts } from './classHierarchy';

  let { distribution }: { distribution: Extract<Distribution, { supported: true }> } = $props();
  const headers = [
    { key: 'label', name: 'Label' },
    { key: 'count', name: 'Count' },
    { key: 'share', name: 'Relative %' },
    { key: 'ratio', name: 'Imbalance ratio' },
  ] as const;
  type SortKey = typeof headers[number]['key'];
  let sort = $state<SortKey>('count');
  let descending = $state(true);

  const labelsById = $derived(new Map(distribution.labels.map((label) => [label.label_id, label])));
  const largest = $derived(distribution.labels.reduce((max, label) => Math.max(max, label.count), 0));
  const represented = $derived(distribution.labels.filter((label) => label.count > 0));
  const smallest = $derived(represented.reduce((min, label) => Math.min(min, label.count), largest));
  const candidateCount = $derived(distribution.labels.reduce((sum, label) => sum + label.candidates, 0));
  const ratio = new Intl.NumberFormat(undefined, { maximumFractionDigits: 0 });
  const percent = new Intl.NumberFormat(undefined, { style: 'percent', maximumFractionDigits: 2 });

  function pathFor(label: LabelCount, visited = new Set<string>()): string[] {
    const parts = labelParts(label.name);
    const parent = label.parent_label_id && labelsById.get(label.parent_label_id);
    if (!parent || visited.has(parent.label_id) || parent.label_id === label.label_id) {
      return parts.length ? parts : [label.name];
    }
    visited.add(label.label_id);
    const prefix = pathFor(parent, visited);
    const overlap = prefix.findIndex((_, start) => prefix.slice(start).every(
      (part, index) => part.toLowerCase() === parts[index]?.toLowerCase(),
    ));
    return [...(overlap < 0 ? prefix : prefix.slice(0, overlap)), ...parts];
  }

  const rows = $derived.by(() => {
    const records = distribution.labels.map((label) => {
      const path = pathFor(label);
      return { ...label, leaf: path.at(-1), ancestors: path.slice(0, -1).join(' / '), path: path.join(' / '),
        share: distribution.total ? label.count / distribution.total : 0,
        ratio: label.count ? largest / label.count : null };
    });
    return records.sort((a, b) => {
      if (sort === 'ratio' && (a.ratio === null || b.ratio === null)) {
        return Number(a.ratio === null) - Number(b.ratio === null) || a.path.localeCompare(b.path);
      }
      const order = sort === 'label' ? a.path.localeCompare(b.path) : (a[sort] ?? 0) - (b[sort] ?? 0);
      return order * (descending ? -1 : 1) || a.path.localeCompare(b.path) || a.name.localeCompare(b.name);
    });
  });

  function sortBy(key: SortKey): void {
    descending = sort === key ? !descending : key !== 'label';
    sort = key;
  }

  function shareText(share: number): string {
    return share > 0 && share < 0.0001 ? `<${percent.format(0.0001)}` : percent.format(share);
  }
</script>

<div class="distribution-summary">
  <strong>{distribution.total.toLocaleString()} ROIs</strong>
  <span>{represented.length.toLocaleString()} of {distribution.labels.length.toLocaleString()} labels present</span>
  <span>{distribution.unlabeled.toLocaleString()} unlabeled{distribution.total ? ` (${shareText(distribution.unlabeled / distribution.total)})` : ''}</span>
  {#if candidateCount}<span>{candidateCount.toLocaleString()} candidate assignments</span>{/if}
  {#if smallest}<span>Largest to smallest present class <strong>{ratio.format(largest / smallest)}:1</strong></span>{/if}
</div>
<p class="muted distribution-note" id="distribution-method">
  Counts include current accepted and candidate labels. Percentages use all ROIs in scope.
  Ratios compare the largest class with each class that has members.
</p>
<div class="distribution-scroll">
  <table class="distribution-table" aria-label="Classification label distribution" aria-describedby="distribution-method">
    <thead><tr>
      {#each headers as header (header.key)}
        <th scope="col" aria-sort={sort === header.key ? (descending ? 'descending' : 'ascending') : undefined}>
          <button onclick={() => sortBy(header.key)}>{header.name}{#if sort === header.key}<span aria-hidden="true">{descending ? ' ↓' : ' ↑'}</span>{/if}</button>
        </th>
      {/each}
    </tr></thead>
    <tbody>
      {#each rows as row (row.label_id)}
        <tr>
          <th scope="row" title={row.name}>
            {#if row.ancestors}<span class="label-ancestors">{`${row.ancestors} / `}</span>{/if}<strong>{row.leaf}</strong>
          </th>
          <td>{row.count.toLocaleString()}</td>
          <td>{distribution.total ? shareText(row.share) : '—'}</td>
          <td>{row.ratio === null ? '—' : ratio.format(row.ratio) + ':1'}</td>
        </tr>
      {:else}
        <tr><td colspan="4">No labels defined in this dataset.</td></tr>
      {/each}
    </tbody>
  </table>
</div>
