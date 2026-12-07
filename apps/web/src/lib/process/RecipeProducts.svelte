<script lang="ts">
	import { appPath } from '#lib/app-path';
 import { getWorkspace } from '#lib/workspace.svelte';
 import ScientificImageViewer from '../imaging/ScientificImageViewer.svelte';
 import RecipeProductTile from './RecipeProductTile.svelte';
 let { jobId }: { jobId: string } = $props();
 type Frame = { id: string; frame_index: number; product_count: number; counts?: Record<string, number> };
 type Product = { id: string; product_key: string; role: string; descriptor: { shape: number[]; encoding: string }; metadata: Record<string, unknown> };
 type Reuse = { mode?: 'ml_only' | 'prefix'; producer_job_id?: string; generation_id?: string | null; through_stage?: string; reused_stages?: string[]; executed_stages?: string[]; observation_count?: number };
 const workspace = getWorkspace();
 let reviewGenerationId = $state<string | null>(null), reviewComplete = $state(false), warnings = $state<string[]>([]);
 let reuse = $state<Reuse | null>(null);
 let frames = $state<Frame[]>([]), products = $state<Product[]>([]); let frameId = $state(''), role = $state('refined_roi_image'), status = $state(''), error = $state('');
 let frameAfter = $state(-1), nextFrame = $state<number | null>(null), productAfter = $state(''), nextProduct = $state<string | null>(null), inspecting = $state<Product | null>(null);

 function stageLabel(stage: string): string { return ({ preprocessing: 'Preprocessing', segmentation: 'Segmentation', roi_refinement: 'ROI refinement', ml_evidence: 'ML evidence' } as Record<string, string>)[stage] ?? stage.replaceAll('_', ' '); }
 function reusedStages(value: Reuse): string[] {
  if (value.reused_stages?.length) return value.reused_stages;
  const stages = ['preprocessing', 'segmentation', 'roi_refinement'];
  const index = value.through_stage ? stages.indexOf(value.through_stage) : -1;
  return index < 0 ? [] : stages.slice(0, index + 1);
 }
 $effect(() => { void jobId; void workspace.client; frameAfter = -1; });
 $effect(() => { const client = workspace.client, scope = workspace.signal, id = jobId, after = frameAfter;
  frames = []; frameId = ''; products = []; status = ''; error = ''; inspecting = null; reviewGenerationId = null; reviewComplete = false; warnings = []; reuse = null;
  if (!client) return;
  const controller = new AbortController(), signal = AbortSignal.any([scope, controller.signal]); let timer: ReturnType<typeof setTimeout>;
  async function refresh() { try { const result = await client!.request<{ frames: Frame[]; status: string; error?: string; review_generation_id?: string | null; review_complete?: boolean; warnings?: string[]; reuse?: Reuse | null; reused_stages?: string[]; executed_stages?: string[]; next_after_frame: number | null }>(`/v2/recipe-products/jobs/${encodeURIComponent(id)}?after_frame=${after}`, { signal }); if (signal.aborted) return; frames = result.frames; status = result.status; nextFrame = result.next_after_frame; if (!frameId && result.frames.length) frameId = result.frames[0].id; error = result.error ?? ''; reviewGenerationId = result.review_generation_id ?? result.reuse?.generation_id ?? null; reviewComplete = result.review_complete ?? false; warnings = result.warnings ?? []; reuse = result.reuse ? { ...result.reuse, reused_stages: result.reuse.reused_stages ?? result.reused_stages, executed_stages: result.reuse.executed_stages ?? result.executed_stages } : null; if (['queued','leased','working','paused'].includes(status)) timer = setTimeout(refresh,1500); } catch (reason) { if (!signal.aborted) error = reason instanceof Error ? reason.message : 'Recorded products unavailable.'; } }
  void refresh(); return () => { controller.abort(); clearTimeout(timer); };
 });
 $effect(() => { void frameId; void role; productAfter = ''; inspecting = null; });
 $effect(() => { const client = workspace.client, scope = workspace.signal, id = frameId, selectedRole = role, after = productAfter; products = []; if (!client || !id) return;
  const controller = new AbortController(), signal = AbortSignal.any([scope, controller.signal]);
  void client.request<{ products: Product[]; next_after_key: string | null }>(`/v2/recipe-products/checkpoints/${encodeURIComponent(id)}?role=${encodeURIComponent(selectedRole)}&after_key=${encodeURIComponent(after)}`, { signal }).then((result) => { if (!signal.aborted) { products = result.products; nextProduct = result.next_after_key; } }).catch((reason) => { if (!signal.aborted) error = reason.message; }); return () => controller.abort();
 });
 function productTitle(product: Product): string {
  const ordinal = Number(product.product_key.split('/')[1]);
  if (product.role === 'refined_roi_image') return `Refined ROI ${ordinal + 1}`;
  if (product.role === 'candidate_roi_image') return `Candidate ROI ${ordinal + 1}`;
  return product.role.replaceAll('_', ' ').replace(/^./, (letter) => letter.toUpperCase());
 }
 async function loadImage(kind: 'roi' | 'mask', signal: AbortSignal): Promise<Blob> { if (!workspace.client || !inspecting) throw new Error('Select a recorded product.'); let key = inspecting.product_key; if (kind === 'mask') { if (!key.endsWith('/image')) throw new Error('This product has no separate ROI mask.'); key = key.slice(0,-5) + 'mask'; } return workspace.client.recipeProductImage(frameId,key,signal); }
</script>
<section aria-label="Recorded recipe products" class="recipe-products">
 <header><div><h2>Recorded products</h2><p>{status} · immutable frame checkpoints</p></div><a href={appPath(`/projects/${encodeURIComponent(workspace.project?.project_key ?? '')}/process`)}>Back to assets</a></header>
 <p>These products retain this run’s exact preset, source binding, codecs and correction window. The first completed generation initializes Production; existing preferences are preserved.</p>
 {#if reviewGenerationId}<p><a href={appPath(`/projects/${encodeURIComponent(workspace.project?.project_key ?? '')}/review?generation=${encodeURIComponent(reviewGenerationId)}`)}>View in Review</a>{#if !reviewComplete} · committed frame ROIs from an incomplete generation{/if}</p>{/if}
 {#if reuse}<p role="status">Reused existing ROI analysis.{#if reusedStages(reuse).length} Reused: {reusedStages(reuse).map(stageLabel).join(', ')}.{/if}{#if reuse.executed_stages?.length} Executed: {reuse.executed_stages.map(stageLabel).join(', ')}.{/if}</p>{/if}
 {#each warnings as warning}<p role="status">{warning}</p>{/each}
 {#if error}<p role="alert" class="error">{error}</p>{/if}
 <div class="controls"><label>Recorded frame<select bind:value={frameId}><option value="">Choose a completed frame…</option>{#each frames as frame}<option value={frame.id}>Frame {frame.frame_index+1} · {frame.product_count} products</option>{/each}</select></label><label>Product<select bind:value={role}><option value="preprocessed_frame">Preprocessed frame</option><option value="threshold_mask">Threshold mask</option><option value="augmented_mask">Augmented mask</option><option value="candidate_roi_image">Candidate ROIs</option><option value="refined_roi_image">Refined ROIs</option></select></label>{#if nextFrame !== null}<button onclick={() => { frameId = ''; frameAfter = nextFrame!; }}>Next frame page</button>{/if}{#if frameAfter >= 0}<button onclick={() => { frameId = ''; frameAfter = -1; }}>First frame page</button>{/if}</div>
 {#if frameId && !products.length}<p>No {role.replaceAll('_',' ')} products in this completed frame.</p>{:else if !frameId}<p>Complete frame products appear here as the job runs.</p>{/if}
 <div class="gallery">{#each products as product (product.id)}<RecipeProductTile checkpointId={frameId} productKey={product.product_key} title={productTitle(product)} onclick={() => inspecting = product} />{/each}</div>
 {#if nextProduct}<button onclick={() => productAfter = nextProduct!}>Next product page</button>{/if}{#if productAfter}<button onclick={() => productAfter = ''}>First product page</button>{/if}
</section>
{#if inspecting}<ScientificImageViewer observationId={inspecting.id} title={productTitle(inspecting)} showInspector={false} loadImage={loadImage} onclose={() => inspecting = null} inverted={workspace.invertImages && !['threshold_mask','augmented_mask'].includes(role)} />{/if}
<style>.recipe-products { height: 100%; overflow: auto; padding: .7rem; box-sizing: border-box; } header,.controls { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: .6rem; } h2 { margin: 0; font-size: var(--wb-font-small); } p { color: var(--wb-text-secondary); font-size: var(--wb-font-caption); } .controls { justify-content: flex-start; }.gallery { display: grid; grid-template-columns: repeat(auto-fill,minmax(11rem,1fr)); gap: .4rem; margin: .6rem 0; }.error { color: var(--wb-bad); }</style>
