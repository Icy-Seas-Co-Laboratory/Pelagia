# Explorer v2 implementation plan

Accepted UI simplification, 2026-12-03: the current workbench centers on presets,
Develop/Compare, a persistent asset picker and automatic previews with linked
frame viewports. Overview, the separate inspector, preview-state sections and
the experiment/sample UI are intentionally retired. This decision supersedes
conflicting UI steps below. Existing saved experiment records/APIs remain for
compatibility; current acceptance is recorded in the tracker and parity audit.

Status: implementation roadmap for the owner-supplied
[Explorer goal](explorer-goal.md), recorded 2026-12-02. This document plans the
work; it does not claim that the planned features are implemented. Existing
acceptance remains in the [requirements tracker](requirements-tracker.md) and
[parity audit](ui-audit.md). The [capability review](explorer-capability-review.md)
records current defects; [design options](explorer-design-options.md) explains
the Develop/Compare/Overview recommendation.

Implementation has begun: the [foundation/live-Develop checkpoint](requirements-tracker.md#explorer-v2-foundation-and-live-develop-checkpoint--2026-12-02)
records shipped slices and evidence. The foundations/limits table below records
the planning baseline; it is not the current implementation census. Remaining
phase gates stay open unless that checkpoint records their acceptance.

## 1. Delivery strategy

Build eight coherent vertical slices around one experiment model and one
scientific execution engine. Keep the existing array-based numerical functions,
authorized registered-source access, immutable presets, cancellation and
resource checks. Refactor their orchestration incrementally; do not replace the
backend or duplicate algorithms for Explorer.

The first useful milestone is a persistent **Develop** workspace: select any
supported registered frame, adjust stage-specific parameters, see the relevant
result update automatically, preserve the diagnostic view while pending, and
save/reopen the experiment definition. Comparison and sample evaluation then
extend the same state/artifacts rather than introduce independent applications.

The current navigation decision keeps **Import / Process / Review / Export** as
the four primary modes. Explorer is an addressable contextual workbench launched
from Process/Presets, with preserved experiment state and a clear return path.
Automatic preview scheduling is internal rather than user-facing execution settings.
Declared preset compatibility mismatches warn in Explorer; production stays strict.
This supersedes the original fifth-mode navigation proposal in the archived goal.

### Existing foundations and limits

| Foundation to preserve | Current limit / planned change |
|---|---|
| `processing/memory_recipe.py` and production scientific functions | Whole-recipe execution, not an operation graph with reusable results across requests |
| `SegmentFrameIntermediates` | Exact one-pass capture, not independently resumable operations |
| `services/source_explorer_preview.py` | Raw image/video/sequence frame access; identity verification and large sequence/index access need further work |
| `services/explorer_processing_preview.py`, `explorer_preview_worker.py`, `api/routes/v2_explorer.py` | Disposable one-frame request; no persistent source/stage cache |
| `storage/processing_presets.py`, `services/processing_presets.py` | Immutable project presets and CAS; no named experiment/sample lifecycle |
| Shared workspace, viewer, gallery, table and plot components | Explorer currently bypasses several shared controls; filmstrip and comparison adapters are missing |
| Scientific selections and processing population/job infrastructure | Frozen observations and assets exist; raw-frame experiment samples need a distinct typed contract |
| Focused numerical/API/browser tests | Manual preview foundation only; realtime, multi-config/sample and full Explorer acceptance remain open |

Current codec defaults/legacy size-dependent ROI paths are not fully aligned
with the owner's JPG frame/ROI and zstd mask policy. Address that gap in the
publication/production track, preserving project authority and explicit API-only
overrides. It is not a reason to introduce storage codecs into the RAM engine.

## 2. One domain model, three coordinated presentations

Keep experimental state independent of Develop, Compare and Overview.

- **Develop:** active configuration and focused input; stage-scoped controls,
  input/output views, scientific overlays, ROI inspection and live feedback.
- **Compare:** selected configurations and baseline at a common stage/input;
  linked viewers, independent populations, correspondence and statistics.
- **Overview:** configuration × stage summary for a focused input or a frozen
  sample aggregate. Cells navigate to detail; displaying the matrix never
  automatically computes all combinations.

Use a compact context/configuration toolbar and pipeline navigator. Combine or
collapse controls where practical rather than adding several permanent header
bands. Preserve the shared left rail, central imagery, contextual inspector,
and center-aligned lower filmstrip with persistent pane preferences.

### Product-specific presentation inventory

These are separate acceptance items within the phases below, not one generic
image tab. The [goal's stage inventory](explorer-goal.md#7-stage-specific-scientific-visualization)
remains the detailed checklist. Disabled or unavailable products show a reason.

| Product family | Required presentation / interaction | Delivery |
|---|---|---|
| Original input | Shared source viewer, metadata/calibration, measurements and raw-frame navigation; identical source shared across configurations | Phases 1–2, shared viewer capability work |
| Background/correction | Original, bound field and corrected output; intensity distributions, correction diagnostics and method differences; visible support-input closure | Phases 2–3 |
| Preprocessing | Input/output, linked pan/zoom, swipe/flicker, histograms/statistics; difference imagery only for compatible geometry and intensity representations | Phases 2–3 |
| Threshold | Binary mask/context overlay, color/opacity, coverage; foreground union/intersection/disagreement across configurations | Phases 2–3 |
| Candidate segmentation | Source boxes/masks, candidate gallery/counts/geometry distributions and actual rejected/excluded diagnostics | Phases 2–4 |
| ROI refinement | Candidate/refined/excluded masks and paired evidence, scalable populations, measurements, accepted/rejected and residual diagnostics; recorded lineage first, inferred split/merge relationships separately | Phases 2–5 |
| ML evidence | Model/artifact selection, predictions/confidence/disagreement, applicable overlays, distributions, embedding/feature-space and neighbor/similarity browsing | Phase 7 |

### Identity and state contracts

| Object | Meaning |
|---|---|
| Experiment session | User/project-scoped working state and bounded ephemeral runtime; independent of route components |
| Saved experiment / revision | Named project container and immutable saved definition; CAS current pointer, notes and exact configuration/sample/comparison state |
| Configuration / snapshot | Stable hypothesis identity A/B/C and successive immutable normalized snapshots; optional base preset revision, baseline/lock state separate |
| Focused input | Current interactive frame, identified without requiring an extracted frame record |
| Frozen experiment sample / revision | Exact ordered visible input membership and sampling provenance |
| Dependency closure | Additional inputs, fields, calibration and model artifacts required by operations; excluded from sample statistics |
| Operation / operation result | Executable production operation, versioned parameters/dependencies and actual output artifacts |
| Scientific artifact | Image, mask, ROI population, field, or evidence with identity, geometry/coverage, provenance, content hash and residency status |
| Product view | A diagnostic rendering of an artifact; not necessarily an independently executable operation |
| Evaluation run | Explicit background evaluation intent over frozen configuration/sample revisions, with progress and result-retention policy |
| Correspondence analysis | Versioned inferred spatial relationships between populations; separate from recorded causal lineage |
| Retained experiment product | Explicit durable publication/reference with retention and provenance; never an ordinary preview cache entry |

A result's identity includes input, exact configuration snapshot and producing
operation. Its presentation also identifies the viewed product. A working B.8
result must never appear current for B.9. Locks and baselines do not mutate the
underlying preset. Loading a Production preset for replay and inspecting an
existing Production result are separate actions with distinct provenance.

Every durable object and reference is project-scoped. Reuse existing
read/write/job permissions where applicable; define sharing, retention and
archive permissions before those actions ship. Session IDs and artifact hashes
are not authorization. Opening another user's saved experiment creates an
owned working session rather than mutating the saved revision.

### Five persistence categories

1. **Temporary previews:** RAM-only arrays, transient ROI keys and bounded cache;
   eviction/expiry is allowed and visible.
2. **Saved experiment definitions:** explicit PostgreSQL writes of revisions,
   configuration snapshots, frozen sample membership, bindings, comparisons and
   notes. Saving does not imply a preset, retained arrays or a processing run.
3. **Retained experimental products:** explicit immutable scientific publication;
   referenced products cannot be collected as cache or silently deleted.
4. **Preset revisions:** the existing explicit immutable configuration save.
5. **Production runs:** explicit Process submission over a separately frozen
   target population; no implicit promotion from Explorer.

Introduce the experiment serialization/revision model in Phase 1 and minimal
Save/Reopen early. Phase 8 completes retained-product and operational lifecycle;
it must not retrofit experiment identity after all other phases.

## 3. Scientific execution and reuse

### Operations, artifacts and diagnostics

Refactor orchestration around real production boundaries. A reasonable initial
chain is source decode → preprocessing → threshold → augmentation → candidate
assembly/filter/materialization → refinement. Actual boundaries must follow
production dependencies and parity tests, not the desired number of UI tabs.
An operation may emit several inspectable products. Background/flat-field
construction and model/evidence operations declare their broader dependencies.

Use the same functions and parameter definitions in production wrappers and
Explorer. Initially keep `/processing-preview` as a compatibility adapter while
session execution reaches parity. Extract stage-specific schemas and capabilities
from the shared backend definition; do not create a second frontend parameter
schema or quietly ignore unsupported fields.

A complete configuration resolves defaults/inheritance once. Controls display
those exact values and their origins; explicit null, missing fields and disabled
stages remain distinct. Reset/revert uses a frozen base snapshot, not whatever a
mutable deployment default happens to contain later. Acquisition scan type,
polarity and source facts remain authoritative registration context.

### Bounded RAM runtime

Recommended target: a node-local session/cache coordinator with replaceable
credential-free compute workers. Cache ownership outlives individual HTTP
requests and worker cancellation. Start with session-private, project-bound
reuse; cross-session or cross-project deduplication is not an initial feature.

Before locking transport, perform a small spike comparing bounded pipe copies
with explicitly owned RAM shared buffers, including macOS/Linux crash cleanup,
source/frame costs and representative array sizes. Do not use intermediate
files, filesystem-backed memmaps or blob-store caches as a hidden substitute.
Benchmark warm-worker reuse against per-operation interpreter startup. Select
and document the simplest transport that meets the measured need.

An interim worker-owned cache is acceptable only with honest semantics: a hard
cancel/restart loses that worker's cached arrays, marks them evicted and safely
rehydrates them. The final design must not imply that killing a compute worker
preserves cache it actually owns.

Separate active compute slots from resident cache memory. Use global/session
byte ledgers, memory-pressure admission, bounded buffers, TTL/LRU eviction,
thread limits, deadlines and termination/reaping. Pinned references freeze
identity/settings, not unlimited physical RAM. Multi-API-worker deployments need
one shared node-local coordinator or explicit session routing; an ordinary
process-local dictionary must not be presented as a shared session service.
Node/session loss is explicit and never silently rebinds changed inputs.

### Cache and publication rules

A scientific operation key includes exact input/upstream identities, only its
relevant effective parameters, implementation/contract versions, calibration,
auxiliary/model bindings and applicable seed/determinism policy. Configuration
names, whole-configuration hashes, viewport, image display inversion, opacity
and gallery scaling are not scientific node keys.

Identical upstream operations in A/B/C share immutable results. Concurrent
requests for one key coalesce. Each configuration still records its own use of
that result. Cancel a subscriber first; terminate computation when no valid
subscribers remain or a resource guard requires it. An old completion may be a
valid cache entry for its exact snapshot but cannot replace a newer requested
view. Install results atomically only after successful bounded validation.

Keep rendering/thumbnail/histogram/difference caches separate from scientific
arrays. Return artifact manifests and request selected views or paged ROI
projections; do not return every full image and every ROI as base64 on each
parameter edit. Never truncate scientific membership to fit a display budget.

Support explicit states for not configured/requested, queued/running, current,
stale, reused, completed-zero, unsupported, failed, cancelled and
resident/evicted/recompute-required. Missing presentation data has a reason and
must not masquerade as a scientific failure or absence of observations.

Declare nondeterministic operations and seeds. Reusing one existing artifact is
different from promising bit-identical recomputation. Exact preservation needs
retained output; reopening a definition may instead require recomputation and
an explicit report of unavailable or changed dependencies.

## 4. Inputs, samples and broader context

Raw-frame references use registered asset identity, frame index, source revision
or fingerprint and acquisition context; materialized results also bind the exact
decoded-array hash. Existing stored-frame/generation references remain distinct.
Do not extract/register permanent frame records merely to use Explorer.

Define verification states for unverified registrations and changed/missing
files. A same-size source replacement must not be accepted as the old content
merely because the current preview checks file size. Verify selected content
when materialized/reopened without automatically hashing an entire large movie
on every slider edit. Exact reproducibility claims depend on available verified
input/model/implementation bindings.

Manual selection is the first sample UI. Later support seeded random, temporal,
depth/metadata stratification, collection/run and challenging-frame selection.
Freeze the candidate universe/order, exact selected members, exclusions, method
version, seed, strata and capture boundary. A saved query alone is insufficient.
Changed membership creates a sample revision; comparisons default to the same
revision. Missing metadata and excluded/failed inputs have explicit accounting.

Reuse scientific-selection infrastructure patterns, but introduce a typed
frame/input-sample resource. Do not put raw-frame keys into observation-only
membership tables or reinterpret existing versioned asset population payloads.

Resolve correction/support inputs independently from visible sample membership.
A few visible frames may require a larger temporal window or asset context.
Freeze the exact closure and method/window/boundary policy. Show its additional
cost and keep support-only frames outside sample denominators. Never silently
estimate a field from whichever frames happen to be visible.

## 5. Delivery phases and gates

### Phase 1 — Experimental foundation and correctness

Work packages:
- Reconcile four-mode navigation and contextual Process/Presets launches for Explorer.
- Define experiment/session/configuration/input/sample/artifact contracts and
  migrations, idempotent save intents, project isolation and CAS revisions.
- Move Explorer state out of the route component into a server/user/project-scoped
  store; restore active configuration, view, input, layout and pending identity
  across mode navigation. Explicit Save/Reopen restores named definitions.
- Integrate `WorkbenchPanes`, shared footer and resizable/collapsible center-aligned
  lower pane. Contextual launches explicitly focus/add inputs or start another
  experiment without discarding existing work.
- Fix control/request null/default fidelity, explicit stage enablement, candidate
  versus refined layer identity, completed-zero outputs and presentation reasons.
- Perform the focused runtime/transport and operation-boundary spikes; record
  decisions before freezing session APIs.

Gate: open a raw registered frame without processing or a pre-existing preset;
create a complete configuration, switch modes and return without losing it,
save/reopen its exact definition, and verify truthful controls/stage states.
Project/role, migration, concurrent save and no-implicit-publication tests pass.

### Phase 2 — Live Develop workflow

Work packages:
- Extract shared production operations behind existing wrappers with exact
  numerical parity. Implement source/upstream RAM reuse, target-product execution,
  latest-wins sequencing and cancellation without losing experiment definitions.
- Stage-specific input-driven controls with debouncing/coalescing, live/pause/manual
  policy, reset/revert and advanced groups. Cost depends on input/context/hardware;
  do not hardcode entire stage names as always cheap or always expensive.
- Preserve last-valid output, its settings snapshot, focused step, source-coordinate
  viewport and ROI region while new results are pending or fail.
- Reuse/refactor the scientific viewer for original/preprocessed/mask variants,
  source-aligned layers, pan/zoom, pixel inspection and truthful calibration.
- Implement explicit correction/mask/context bindings needed by real preprocessing;
  integrate available Oracle refinement bindings at the established service boundary
  when required. Classification/embedding analysis remains a later slice.
- Build the shared raw-frame filmstrip/navigation adapter; do not require stored
  frame UUIDs. Replace arbitrary frame-index/sequence-size prototype ceilings as
  safe indexed access becomes available; keep genuine resource refusals.

Gate: select an input, change a preprocessing/threshold parameter and see the
relevant stage update without Run. Refinement-only edits reuse upstream artifacts;
old results cannot overwrite new ones. Real CPU methods, correction context,
zero results, cancellation, failures and exact geometry are exercised in the
running application, with no scientific-record/blob writes from preview.

### Phase 3 — Configuration comparison

Work packages:
- Named configurations, create/load preset/rename/remove, explicit clone/fork,
  locked references, baseline,
  per-parameter/stage/config revert and parameter differences. No arbitrary
  configuration-count cap; display two or three detailed panes by default.
- Shared cross-configuration compute keys and operation coalescing.
- Compare mode with linked image/mask views, common coordinates/coverage,
  swipe/flicker/overlay/difference tools and consistent visual identities.
- Keep edit target distinct from displayed configurations. Preserve the selected
  step/input/viewport across forks and comparison changes.
- Save named experiment revisions and preset revisions as separate actions;
  provide revision selection and honest recompute/eviction states.

Gate: pin A, clone B, alter one downstream parameter, inspect aligned A/B outputs
and parameter deltas, and prove A and reused upstream results remain unchanged.
A crop-excluded region is not labeled as a detector miss. Incompatible geometry,
calibration or intensity differences are refused or explicitly restricted.

### Phase 4 — ROI population comparison

Work packages:
- Independent scalable candidate/refined galleries per configuration using common
  gallery/selection adapters, with exact population counts and appropriate shared
  sort/scale/display settings.
- Source-aligned candidate/refined/configuration layers with legends, mask
  opacity/colors, and only-A/only-B spatial diagnostics where meaningful.
- Focus individual ROI images, source crops, masks and production measurements.
  Use recorded candidate/refinement lineage when available.
- Shared plots for counts, geometry, intensity, accepted/rejected populations and
  computational cost; linked brushing reveals contributing observations.
- Include residual discovery and excluded/rejected diagnostics when the operation
  actually produces them. Do not invent evidence for unavailable diagnostics.

Gate: a scientist can explain a difference using full-frame overlays, independent
populations, object-level evidence and distributions without assuming matching
indices or already having a cross-configuration matcher.

### Phase 5 — Scientific ROI correspondence

Work packages:
- Separate versioned correspondence analyses from authoritative processing lineage.
- Evaluate geometry/mask overlap and other explicitly selected methods in common
  source coordinates; choose thresholds from documented scientific examples, not
  arbitrary hardcoded defaults. Mark bounding-box-only methods approximate.
- Support one-to-one, split, merge, complex/ambiguous and unmatched groups, with
  inspectable evidence and independently identified members.
- Relationship galleries/rows, linked focus and differences; A/B/C groups retain
  pairwise edges without asserting transitive or biological identity.
- Report full, matched, unmatched, failed and ambiguous denominators. Use paired
  metrics for valid one-to-one matches and explicitly labeled union/group metrics
  for splits/merges; do not hide unmatched losses.

Gate: fixtures with equal counts but changed populations, split/merge, overlap,
empty outputs, uncertain matches, crop boundaries and missing masks are correctly
interpretable. Changing correspondence thresholds changes a versioned analysis,
not the observations or their identity.

### Phase 6 — Overview and representative-sample evaluation

Work packages:
- Overview cells for configurations × stages, scoped to one focused input or one
  frozen-sample aggregate; statuses, reuse, counts, runtime and errors link to detail.
- Persistent sample builder and filmstrip: manual first, then reproducible random,
  temporal, depth, collection/run and metadata-based selection where supported.
- Explicit evaluation launch freezes configuration/sample/context revisions and
  requested products. Reuse the existing durable jobs/work-unit/lease/progress
  infrastructure under an experiment-evaluation kind, not a production-population
  shortcut. Scientific intermediates remain bounded in-memory per work unit.
- Protect foreground previews and production capacity. Stream inputs, ROI queries
  and aggregates; allow partial results, cancellation/retry/restart and outlier
  navigation. Do not send complete populations to the browser.
- Make the evaluation's metadata/metric/result-retention policy explicit at launch;
  durable coordination does not automatically retain every image or ROI product.

Gate: A/B/C evaluate the same frozen sample and support closures with truthful
per-input and aggregate denominators. A retry cannot duplicate publication or
silently select a newer sample. No edit launches the entire matrix. Interrupted
runs resume or explicitly recompute missing ephemeral outputs.

### Phase 7 — ML evidence and advanced scientific evaluation

Work packages:
- Model/artifact selection through Oracle Builder's established boundary; exact
  model, preprocessing and ontology bindings in provenance and reuse keys.
- Classification/confidence/disagreement and embedding/neighbor views using
  shared Review tools. Distinguish evidence attached to existing populations
  from models that produce new geometry artifacts.
- Separate model-only evaluation on identical observations from full-pipeline
  evaluation on different populations. Scores/vectors are compared only where
  semantics and calibration permit it.
- Reference-annotation evaluation with explicit reference revision, coverage,
  metric definitions and missing/uncertain truth. Counts or agreement alone are
  not scientific accuracy.

Gate: incompatible model/ontology/target-population comparisons are visibly
partitioned or blocked; linked evidence inspection and sample summaries retain
exact populations and do not silently pool incomparable scores.

### Phase 8 — Retention and operational integration

Work packages:
- Explicit retained-product publication with immutable identities, provenance,
  hashes, reference-safe garbage collection, retention permissions and audited
  lifecycle. Cache expiry never deletes retained scientific records.
- Reopen saved experiments with retained products or honest recompute requirements;
  verify source/model/code dependencies rather than promise unavailable replay.
- Save a selected configuration as an immutable preset, open Process Build Run
  with that exact revision, choose/freeze the production target population, review
  compatibility/cost/reuse and explicitly submit.
- Complete generalized versioned worker execution and publication before claiming
  this handoff works. No UI-only button wired to a legacy default-processing path.
- Include saved experiments/retained product references in project archive and
  portable metadata contracts, preserving the interchange package's standard-library
  runtime boundary.

Gate: complete the owner's end-to-end workflow on representative data, including
saved/reopened experiments and real Process submission. Preview/save/evaluation/
retain/production operations remain distinguishable and idempotent; preferred
Production products change only through the explicit promotion policy.

## 6. Parallel production pipeline track

Begin the operation/recipe contract alongside Phases 1–2. A separate bounded
workstream can pilot the same operations on existing durable work units with a
publication sink: read once, pass arrays downstream, write declared stage
products through project codec policy, and preserve leases/fencing/checkpoints.
Test restart/retry/cancel and stale publication before wider worker migration.

This track must resolve the current prototype refinement input/storage codec
limits and versioned preset execution gap. Respect the owner's JPG application-
equivalence assumption and PNG choice; never force lossless intermediates or
raw outputs as an undocumented requirement. Record actual codec/input hashes
and checkpoint provenance. API overrides remain explicit; Explorer has no
storage-codec override controls.

The track need not block live single-frame Develop, but it is a prerequisite
for Phase 8 production handoff. Experiment evaluation and retained generation
comparison should use shared scientific contracts, not duplicate algorithms.

## 7. Component and service boundaries

| Area | Reuse / focused refactor |
|---|---|
| Frontend experiment state | New scoped store under `apps/web/src/lib/explorer`; integrate `workspace.svelte.ts` abort/auth lifecycle, keep view state out of scientific snapshots |
| Workspace | `WorkbenchPanes`, `WorkspaceRail`, `SidebarFooter`, resize handles; contextual launch and return within Process/Presets |
| Parameters | Existing preset capability endpoint/editors; stage/method applicability, truthful values, explicit enablement and reset/revert adapters |
| Viewer/comparison | Refactor `ScientificImageViewer` image/mask/geometry input adapters for ephemeral and retained artifacts; add comparison controllers without another incompatible viewer |
| Gallery/table/plot | Extract reusable item/data adapters from ObservationGallery/Table and shared plots; retain Review behavior and scoped selection rather than fabricate stored observation IDs |
| Filmstrip | New shared source/stored-frame navigation adapter and status-aware component |
| API | Extend `v2_explorer` with session/snapshot/execution/artifact-query contracts; retain old one-shot endpoint during migration |
| Services | Experiment orchestration, input/context resolution, RAM-session scheduling/cache and explicit evaluation/publication; HTTP routes remain thin |
| Processing | Shared operation definitions/functions/results; no repository, blob client or persistence in numerical operations |
| Storage | Additive experiment/revision/sample/evaluation/retention migrations; reuse existing preset CAS/idempotency and scientific freeze patterns |
| Jobs | Existing lease/retry/fencing/progress/admission machinery, with explicit experiment-evaluation or publication intents |

Do not reintroduce automatic `Prepare source assets` or its deployment-default
algorithm choices as an Explorer or Process shortcut. Reuse job machinery,
not that superseded scientific workflow.

## 8. Contract work and review checkpoints

Before freezing new APIs, settle these scoped decisions with evidence:
- Session coordinator placement, supported deployment topology and node loss.
- RAM transport/worker warm-up, ownership, atomic result install and crash cleanup.
- Operation extraction, scientific key/version rules and determinism policy.
- Frame identity/verification and broader correction/model/calibration bindings.
- Saved-definition revisions, permissions, sample provenance and retention categories.

Proposed API resource groups are sessions, configuration/input snapshots,
executions/events, artifact/view/ROI queries, saved experiment revisions, sample
revisions/evaluations and explicit product retention. Preset save and Process
submission remain their own existing workflows. Final paths and DTOs follow the
contract review and generate the shared API client; they are not fixed by this
plan.

Use focused design/ADR review when scientific semantics, cache ownership,
source verification, permissions, retention or substantial workloads change.
Do not invent matching thresholds, field-sampling policies or model defaults
while labeling them implementation details. Routine reversible UI work proceeds
within the accepted goal without repeated permission requests.

## 9. Validation and workload ladder

Each phase updates requirements/parity inventories with implemented, tested,
incomplete, intentionally replaced and outstanding states. A build or visible
control is not a workflow gate.

1. Pure operation parity: same arrays/masks/geometry/measurements as direct
   production calls; no mutation, codec round-trip or hidden storage dependency.
2. Contract/repository tests: canonical hashes, parameter sensitivity, CAS/replay,
   project/user isolation, exact sample membership and forward-compatible migrations.
3. Runtime tests: shared-key coalescing, cancelled subscriber with another reader,
   late stale completion, timeout/RSS/byte guards, process/cache loss, cleanup,
   eviction and authorization revocation.
4. Scientific fixtures: corrections, crop origins, anisotropic calibration,
   polarity, null/missing/stage states, empty output, residual discovery,
   split/merge/ambiguity and model/ontology mismatch.
5. Browser workflows: no-Run live update, stable stage/viewport/focus, source/input
   switching, A/B editing/reference locks, zero/stale/error views, ROI evidence,
   sample evaluation, save/reopen and explicit Process transfer.
6. Representative images in light/dark at 1440×900, 1280×800 and narrow layouts;
   verify actual overlay positions, keyboard/focus, independent scrolling and
   layout persistence, not just screenshots.
7. Workload ladder: small deterministic images → representative full-resolution
   frames and dense ROI populations → increasing multi-configuration samples →
   explicit realistic evaluation workloads. Record hardware, source/sample sizes,
   concurrency, p50/p95 interaction latency, decode/operation reuse counts, bytes,
   peak memory, cancellation latency and production impact. Baseline first;
   publish measured targets/budgets rather than invent readiness claims.

First test source and a small representative set before full asset workloads.
A long movie is not an appropriate first smoke test. Large validation work
needs an inspectable scope/cost plan, especially when broader support frames or
external inference are involved.

## 10. First implementation tranche

Start with these reviewable changes rather than a monolithic Explorer rewrite:

1. Correct parameter/stage/zero-result/layer semantics with focused regressions.
2. Introduce typed experiment/configuration/input/artifact state and saved
   definition serialization; make sample identity part of the model immediately.
3. Integrate contextual Explorer launches and move route-local state to the scoped
   store; migrate its panes and preserve contextual launch/mode-return behavior.
4. Deliver minimal explicit Save/Reopen with additive project-scoped migrations,
   immutable snapshots and CAS; preserve existing preset APIs.
5. Complete the operation/runtime spikes, then refactor one production path
   (source → preprocessing → threshold) through the shared operation contracts.
6. Wire real automatic Develop updates and upstream reuse, then extend the same
   tested path through candidate segmentation and CPU refinement.

The tranche is complete when a scientist can repeatedly change an option and
observe its actual stage result, retain useful context through pending/error
states, leave and return without losing the experiment, and explicitly save it
without creating production products. Later phases extend that coherent loop.
