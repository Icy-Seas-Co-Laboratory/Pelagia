# Explorer capability review — 2026-12-02

Historical review baseline. Subsequent implementation and acceptance are in the
[Explorer checkpoint](requirements-tracker.md#explorer-v2-foundation-and-live-develop-checkpoint--2026-12-02);
statements below about the manual prototype describe the reviewed starting point.


## Finding

The current v2 Explorer is a manual, whole-recipe preview interface over a useful
shared in-memory execution foundation. It does not yet deliver the tool's
central purpose: seeing how option changes affect the relevant analysis step
through an interactive scientific feedback loop.

This is a source review of the two working trees. Legacy controls and code paths
were inspected, not revalidated in a running PelagiaView instance. The earlier
v2 backend/browser acceptance verifies its manual-preview workflow, not live
interaction or Explorer feature parity.

## Original behavior and current v2

Legacy evidence below is in
`../PelagiaView/src/lib/components/ExplorerPage.svelte` unless otherwise noted.
V2 page evidence is in
`apps/web/src/routes/projects/[project]/explorer/+page.svelte`.

| Capability | Original implementation | Current v2 | Assessment |
|---|---|---|---|
| Automatic threshold feedback | Threshold-stage options schedule a 250 ms debounced preview while that stage is active (`1647–1678`) | Edits abort/clear the result; no replacement is scheduled (page `224–227`) | Outstanding; direct regression |
| Automatic updates for every stage | Preprocessing, detection and refinement use explicit actions (`1820–1870`, `1909–2003`) | Explicit Run memory preview for the whole configured recipe (page `162–180`) | Realtime behavior across relevant stages is a target beyond the original implementation |
| Parameter commit events | Reactive option keys invalidate relevant legacy preview state (`529`, `1620–1645`) | Shared editor uses `onchange`, including numeric inputs (`PresetSettingsEditor.svelte:21–29,63`) | Continuous input feedback is absent |
| Stage-oriented controls | Preprocessing → threshold → candidate detection → refinement, with stage-specific controls and completion gates (`1140–1156`; `ExplorerStageNavigation.svelte:25–41`) | Flat parameter groups and a result-view selector; selecting a result does not scope execution or controls | Incomplete |
| Intermediate products | Preprocessed frame, threshold/mask output, candidates and refinements (`1803–1844`) | Source, preprocessed, threshold, augmented mask, and nonempty refined-mask products (`explorer_preview_worker.py:201–223`) | Useful coarse products implemented; per-operator inspection remains incomplete |
| Keep the diagnostic view | Stage context is explicit in the legacy workflow | Edits reset to Source; success selects the deepest available result (page `175–176,224–227`) | Incomplete; interrupts experimentation |
| Preserve useful evidence while pending | Legacy keeps separate live/stage state and loading state (`270–274`, `1620–1645`) | Starting a rerun discards the previous result; errors leave source plus an error (page `166–179`) | Last-valid/stale presentation missing |
| Upstream reuse | Legacy retains server sandbox/frame and stage state; this is not a purely in-memory cache (`1682–1737`) | Every run starts a child and decodes the source again (`explorer_processing_preview.py:266–303`; worker `184–195`) | Bounded session/cache and dependency-aware recomputation are outstanding |
| Source/frame access | Compatible image/video/sequence/interchange assets; raw fallback when no stored frame exists (`558–570`, `1075–1089`, `1510–1518`) | Registered image/video/sequence source, server search/paging, explicit frame number, no processing prerequisite | Implemented foundation; navigation remains basic |
| Preprocessing controls | Mask, correction bounds and crop rectangle (`3441–3510`) | Shared validated parameter fields; correction/mask inputs are unbound in the Explorer adapter | Incomplete |
| Threshold methods | Manual, bounded Otsu/Canny, adaptive, percentile-background, hysteresis and Sobel (`3523–3658`) | Shared production definitions/functions for supported recipe settings | Numerical foundation implemented; live interaction missing |
| Morphology and assembly | Configurable dilation/erosion/open/close/hole filling/component removal/border clearing, then assembly/filtering (`3660–3760`, `3835–3965`) | Shared numerical functions and parameters; combined augmented-mask product | Numerical foundation implemented; inspection of individual operations remains limited |
| CPU refinement | Identity and heuristic v1/v2/v3 controls (`3980–4090`) | Actual production CPU backends, masks, measurements and timings | Implemented manual-preview foundation |
| Oracle refinement | Model artifact selection and direct refinement; queued fallback on connectivity loss (`1909–2003`, `3980–4090`) | Explicitly unsupported until a model/backend binding is supplied | Outstanding in Explorer; do not port implicit queued fallback into memory preview |
| Frame-expansion refinement | Explicit expansion controls (`3980–4090`) | Nonzero-origin crop plus expansion refuses execution | Incomplete, explicitly refused |
| Scientific image viewer | `KonvaImageCanvas`, calibrated scale headers, scale bar, inversion and source-coordinate overlays (`2050–2098`, `2370–2380`, `3267–3324`) | Fit-constrained image and SVG boxes; no shared scientific pan/zoom/calibrated inspection | Incomplete |
| Overlay layers | Candidate/refined toggles; threshold/refinement colors, blend modes and opacity (`3766–3810`, `3985–4010`) | Candidate rectangles on processed-stage images; no independent mask/layer controls | Incomplete |
| Candidate versus refined geometry | Separate candidate/refined masks and relationship-aware comparisons (`2429–2600`, `2708–3079`) | Refined image exists, but overlay selection always uses candidates (page `66–69,244`) | Misleading without an explicit candidate-layer label and distinct refined geometry |
| ROI inspection | Selectable ROI tiles, bounds, contour area/perimeter and method (`4100–4118`, `4155–4202`) | Text lists; returned ROI/mask PNGs are not shown (page `17–18,245`; worker `71–134`) | Outstanding object-level inspection |
| Comparison relationships | Matched/inferred/split/merge/many-to-many/missing/orphan mappings (`2708–3079`) | No linked candidate/refined selection or comparison view | Outstanding |
| Difference views | Optional client-side pixel mask differences (`2429–2600`) | No difference or before/after view | Outstanding |
| Summary analysis | Counts plus total/mean/median/range contour and bounding-box areas (`4230–4277`) | Counts, per-object text measurements and timings | Partial |
| Preset development | Reactive live settings, preset hydration, successful-action live setting commits (`355–359`, `662–854`) | Exact server revision plus editable draft, explicit immutable save; controls require a saved revision | Versioning improved; scratch experiment and revision comparison incomplete |
| Working preferences | Project-scoped source/frame, processing, overlay and refinement preferences (`278–351`, `858–933`) | Source/frame/revision URL state; parameter drafts remain component state | Incomplete |
| Modal/workbench launch | Same Explorer page in a large modal with stage navigation, focus and Escape close (`ExplorerModal.svelte:1–43`) | Dedicated route | Route is intentional; contextual launch/state restoration remains incomplete |
| Scientific persistence | Live sandbox frame copies and approximate 15-minute cleanup (`229`, `1682–1737`) | No frame/ROI/job/generation/blob publication; isolated child, resource guards and cancellation | Intentionally replaced; preserve the v2 direction |
| Stale request protection | Request serial/source guards (`1089–1136` and live handlers) | Abort signals, source/revision guards, child cancellation | Implemented; automatic scheduling and stale-result presentation remain separate gaps |

## Correctness issues to resolve before live execution

1. **Displayed settings must equal executed settings.**
   `PresetSettingsEditor.svelte:15–16` uses nullish fallback to a capability
   default. Explicit `null` can therefore display differently from the document
   submitted by `runMemoryPreview`. Distinguish absent, explicit null and a
   concrete value. Fields for an absent stage also appear with defaults without
   making that stage's execution status explicit. A pure-config check confirmed
   one concrete mismatch: the current validator accepts
   `roi_refinement.allow_frame_expansion = null`; its field default makes the
   checkbox appear checked, while the executor's `bool(null)` disables
   expansion. Non-nullable field validation also needs to reject such values
   instead of relying on the renderer to disguise them.
2. **Candidate and refined evidence must remain distinguishable.**
   The current overlay selector uses candidates for every processed view,
   including the refined mask. Show independently labeled candidate/refined
   layers and use the actual refined geometry for final-ROI inspection.
3. **Zero output is a completed scientific result.**
   The worker adds the refined-mask view only when the result list is nonempty.
   A successful refinement yielding zero ROIs must expose a completed, empty
   stage instead of falling back to an earlier mask. Distinguish disabled,
   not-run, unsupported, failed and display-budget-unavailable stages.
4. **Pending or failed updates must preserve context.**
   Keep the last valid output with its settings snapshot and a visible stale or
   pending state. Retain the selected analysis stage and viewer transform when
   it remains applicable. A newly displayed result must identify the exact
   parameters that produced it.

## Required interaction contract and acceptance

The next implementation should connect live controls to a bounded in-memory
session and stage dependency model. The existing shared numerical functions,
source scoping, explicit bindings, immutable preset saves, cancellation and
resource guards should be preserved.

| Interaction | Acceptance criterion |
|---|---|
| Adjust threshold while inspecting threshold | A short debounced, latest-wins update replaces the threshold view without pressing Run; pending/stale status is visible and the view does not jump to refinement |
| Adjust ROI size filtering | The already-valid threshold and augmented-mask arrays are reused; candidate counts/geometry update and filtering effects can be inspected |
| Adjust refinement growth | Valid candidates are reused; actual refined mask/geometry/measurements update while the candidate reference layer remains separately identifiable |
| Change an upstream option | Invalidate that operation and its dependents; evaluate only what is needed for the selected diagnostic stage, rather than always executing the most expensive configured stage |
| Burst of edits or source/frame switch | Coalesce obsolete work, reject stale responses and clean up resource ownership without publishing scientific records |
| Invalid input or resource failure | Show the error with the last valid result explicitly marked stale; do not substitute algorithms or silently alter scientific parameters |
| No candidates/refinements | Keep the completed stage visible with zero counts and an empty mask |
| Inspect an ROI | Focus its source crop, candidate mask, refined mask and production measurements with matching IDs/geometry and comparison relationships |
| Compare settings | Pin a baseline or revision and show linked before/after/difference views with exact source and parameter provenance |
| Save | Explicitly create a server-side immutable preset revision; ordinary preview adjustments do not save a preset or scientific product |

This review changes the acceptance classification. The tested memory executor
and manual preview remain improvements; they do not satisfy realtime Explorer
acceptance or the complete PelagiaView feature inventory.

The subsequent [design options](explorer-design-options.md) propose coordinated
step-first, matrix and comparison views over the same experiment session. Those
options are for discussion; they do not change the current acceptance status.
