<script lang="ts">
 import { getWorkspace } from '#lib/workspace.svelte';
 let { checkpointId, productKey, title, onclick }: { checkpointId: string; productKey: string; title: string; onclick: () => void } = $props();
 const workspace = getWorkspace();
 let url = $state<string | null>(null); let error = $state(''); let host = $state<HTMLElement>(); let visible = $state(false);
 $effect(() => { if (!host) return; const observer = new IntersectionObserver((entries) => visible = entries.some((entry) => entry.isIntersecting)); observer.observe(host); return () => observer.disconnect(); });
 $effect(() => { const client = workspace.client, scope = workspace.signal; const id = checkpointId, key = productKey; if (!client || !visible) return;
  const controller = new AbortController(); let owned: string | null = null;
  void client.recipeProductImage(id, key, AbortSignal.any([scope, controller.signal])).then((blob) => { if (!controller.signal.aborted) { owned = URL.createObjectURL(blob); url = owned; } }).catch((reason) => { if (!controller.signal.aborted) error = reason.message; });
  return () => { controller.abort(); if (owned) URL.revokeObjectURL(owned); url = null; };
 });
</script>
<button bind:this={host} type="button" {onclick} aria-label={`Inspect ${title}`}>
 {#if url}<img src={url} alt={title} />{:else}<span>{error || 'Loading image…'}</span>{/if}<strong>{title}</strong>
</button>
<style>button { display: grid; align-content: start; gap: .25rem; padding: .35rem; min-width: 0; text-align: left; background: var(--wb-surface); color: var(--wb-text); border: 1px solid var(--wb-divider-strong); } img { width: 100%; height: 10rem; object-fit: contain; background: var(--wb-stage); } strong, span { font-size: var(--wb-font-caption); overflow-wrap: anywhere; }</style>
