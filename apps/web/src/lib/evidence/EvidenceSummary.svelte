<script lang="ts">
	import { classLabel, clusterSimilarity, confidence, decisionLabel, percent, probability, prototypeDecision, prototypeLabel, prototypeSimilarity, evidenceAgreement, type EvidenceItem } from './evidence';

	let { item, compact = false }: { item: EvidenceItem; compact?: boolean } = $props();
	const agreement = $derived(evidenceAgreement(item));
</script>

<div class:compact class="evidence-summary">
	{#if item.decision?.class_index != null || item.decision?.label_id != null}<small>Classifier</small>{/if}
	<div class="decision"><strong>{decisionLabel(item)}</strong>{#if confidence(item) !== null}<b>{percent(confidence(item))}</b>{:else if clusterSimilarity(item) !== null}<span>Similarity {clusterSimilarity(item)!.toFixed(3)}</span>{/if}</div>
	{#if prototypeDecision(item)}
		<div class="prototype" class:disagree={agreement === 'disagree'} aria-label="Prototype comparison">
			<small>Prototype</small><strong>{prototypeLabel(item)}</strong>
			{#if prototypeSimilarity(item) !== null}<span title="Recorded prototype similarity, not a probability">Similarity {prototypeSimilarity(item)!.toFixed(3)}</span>{/if}
			<span class="agreement">{agreement === 'agree' ? '✓ Agree' : agreement === 'disagree' ? '⚠ Disagree' : 'Not comparable'}</span>
		</div>
	{/if}
	{#if item.status === 'ok' && !compact && item.probabilities?.length}<div class="probabilities" aria-label="Class probabilities">
		{#each item.probabilities.slice(0, 5) as value}<div><span title={classLabel(value)}>{classLabel(value)}</span><meter min="0" max="1" value={probability(value) ?? 0} aria-label={`${classLabel(value)} probability`}></meter><b>{percent(probability(value))}</b></div>{/each}
	</div>{/if}
</div>

<style>
	.prototype { display: grid; grid-template-columns: minmax(0, 1fr) auto; align-items: baseline; gap: .15rem .4rem; padding: .35rem .4rem; border-left: 2px solid var(--wb-divider-strong); background: var(--wb-surface-subtle); font-size: var(--wb-font-caption); }
	.prototype small { grid-column: 1 / -1; color: var(--wb-text-secondary); }.prototype strong { overflow-wrap: anywhere; }.prototype.disagree { border-color: var(--wb-warning, #9a681c); }.agreement { grid-column: 1 / -1; font-weight: 700; }.evidence-summary > small { color: var(--wb-text-secondary); }
	.evidence-summary { display: grid; gap: .4rem; min-width: 0; }.decision { display: flex; align-items: start; justify-content: space-between; gap: .5rem; color: var(--wb-accent-strong); }.decision strong { min-width: 0; overflow-wrap: anywhere; font-size: var(--wb-font-small); }.decision b { flex-shrink: 0; font-variant-numeric: tabular-nums; }.decision span { color: var(--wb-text-secondary); font-size: var(--wb-font-caption); }.probabilities { display: grid; gap: .15rem; }.probabilities > div { display: grid; grid-template-columns: minmax(0, 1fr) minmax(2rem, 4rem) 3.2rem; align-items: center; gap: .3rem; font-size: var(--wb-font-caption); }.probabilities span { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }.probabilities meter { width: 100%; }.probabilities b { text-align: right; font-variant-numeric: tabular-nums; }.compact .decision strong { font-size: var(--wb-font-caption); }
</style>
