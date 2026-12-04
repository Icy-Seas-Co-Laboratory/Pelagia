# Explorer design options — 2026-12-02

Status: historical design rationale, superseded as the product brief by the
owner-supplied [Explorer goal](explorer-goal.md). The current
[implementation roadmap](explorer-implementation-plan.md) uses one experiment
model for Develop, Compare and Overview, adds the scientific-input axis, and
introduces saved experiment definitions early. This follows the
[capability review](explorer-capability-review.md). No product behavior is
changed by these documents; unresolved options below are not current decisions.

## Shared conceptual model

The two primary axes are configuration variant and analysis step. Hold the
source/frame/channel and acquisition context as a shared comparison context.
Original input is normally shared once; it is not a separate source for A, B
and C. Each configuration can still define a different crop or processing
transform, which must report its valid coverage and source-coordinate mapping.

A result is identified by its input context, exact configuration snapshot and
operation/stage. A working variant B can have successive ephemeral snapshots
B.1, B.2 and B.3 without creating preset revisions. A pinned reference freezes
settings in sandbox memory. Save explicitly writes an immutable server-side
preset revision. Preview arrays and comparisons remain ephemeral unless a
separate future save/export operation is explicitly chosen.

Two navigation questions are particularly useful:

- Hold configuration B fixed and move through the processing steps to explain
  what each operation did.
- Hold a step fixed and compare A, B and optionally C to evaluate alternative
  configurations.

Within-config candidate-to-refinement inspection follows processing lineage.
Across-config ROI comparisons infer spatial correspondence. These are different
relations. Advanced comparisons can select different stages from different
configurations, but must label both changed axes rather than imply a single
cause for the difference.

## Three approaches

### Step-first workbench

The left rail contains source context, configuration selection, a stage
navigator and controls for the current stage. The center holds one large live
result, with an optional pinned reference strip. The right inspector owns
selected ROI evidence, measurements, stage status and comparison details.

Selecting Preprocessing shows the original as an underlay or paired reference
while its controls update the processed result. Selecting Candidates or
Refinement changes the relevant controls and evidence. Preserve the chosen
step, ROI focus, viewer transform and last valid image across edits.

Strength: closest to the explanatory step-by-step scientific workflow; keeps
images large and the active experiment clear. Tradeoff: many-configuration
comparison is less immediate and needs an expanded comparison view.

### Configuration × step matrix

Use configurations as columns and stages as rows, with the shared source above
the matrix. Each cell carries a compact preview/summary and explicit run state.
Selecting a cell opens its full inspector; selecting a row compares that step
across configurations; selecting a column follows one configuration's pipeline.

Strength: makes coverage, branching and missing/failed stages apparent across
many hypotheses. Tradeoff: full images and detailed ROI evidence become too
small if the grid is also the primary editor. Use overview cells to open shared
viewers rather than placing every full result on screen at once. Virtualize or
page larger experiments; do not evaluate invisible cells automatically.

### Comparison desk

The user selects a question, a reference A, a working configuration B and a
stage. Two large linked views support synchronized source-coordinate pan/zoom,
side-by-side, swipe, overlays and differences. A third configuration is an
explicit additional view. The inspector becomes a discrepancy/correspondence
browser with aligned ROI crops and candidate/refined masks.

Strength: best for deciding why ROI populations changed, including splits,
merges and missing regions. Tradeoff: comparison adds cognitive overhead to
simple parameter tuning, and too many simultaneous panes shrink the imagery.

## Recommendation

Build one experiment session with coordinated views: Step-first as the default,
Compare as an expanded state in the same shell, and Matrix as an overview for
larger experiments. Source context, variant snapshots, artifacts, viewport and
ROI/group focus are shared. These must not become independent applications or
duplicated gallery/list implementations.

Keep a lightweight fork/history navigator for many A/B/C variants, expandable
when needed. A full branching timeline can be considered later if experiment
histories become complex; it should not be required to adjust a threshold.

## Comparison renderers by artifact type

| Result kind | Appropriate comparison | Scientific boundary |
|---|---|---|
| Preprocessed image | Linked views, swipe/flicker, pixel probes, absolute/signed differences | Common source coordinates, channel semantics, valid coverage and display transfer function; independent display normalization must not hide differences |
| Threshold/augmented mask | Mask overlays, only-A/only-B/intersection views, foreground statistics | Distinguish binary-mask differences from image-intensity differences |
| ROI population | Whole-frame spatial overlay, correspondence groups, linked ROI gallery, descriptors/distributions | Local ROI identifiers, many-to-many relationships, unmatched and out-of-coverage results retained |
| Candidate → refined population | Provenance-linked ROI groups, aligned image/mask crops, geometry deltas | Prefer actual lineage; label spatial inference when provenance is unavailable |
| ML evidence | Target-ROI inspection, class agreement, compatible score/feature views | Bind model/version, input preprocessing, target population and ontology; probabilities/embeddings are not universally comparable |

ML evidence can appear as a step in navigation, but is attached to a declared
frame or ROI population. A model producing new masks/ROIs creates a new geometry
artifact and uses the corresponding population-comparison tools. Counts or
agreement without ground truth do not establish accuracy.

## ROI correspondence

Never align populations by row number, UUID resemblance or total count. Use
source-coordinate masks where available; approximate geometry must be visibly
identified as such. Pairwise inferred relations carry method/version, relevant
scores, thresholds and ambiguity rather than a claim of biological identity.

Present useful groups: one-to-one, possible segmentation split, possible merge,
many-to-many/ambiguous, only A, only B, filtered/removed with known provenance,
and outside the other configuration's valid coverage. Absence caused by a crop
must not appear as a failed detector. Selecting a group highlights every member
and opens its aligned source/candidate/refined evidence.

For A/B/C, use a baseline with pairwise relations and linked small multiples.
A–B and B–C correspondence does not prove A–C identity. Multi-configuration
groups retain their constituent edges; they do not collapse to one canonical
organism. Match across frames only when an explicit tracking/registration model
is part of the comparison.

Always report all-result and matched/unmatched denominators. Default paired
descriptor deltas use one-to-one pairs. Split/merge group measurements may use
union geometry when explicitly requested and labeled. Keep ambiguous and
unmatched objects visible; matched-only views can conceal important losses.

## Live interaction and memory execution

Only the active working variant updates by default; pinned references remain
unchanged. Controls identify the configuration being edited. Forking creates
a new draft rather than overwriting another hypothesis.

Use input events with a short debounce/coalescing policy, monotonically
versioned draft requests and latest-wins publication. Keep the last valid
artifact visible with its snapshot and a pending/stale indicator. A zero-result
stage is completed with zero objects, not absent. Explicitly distinguish
not-configured, not-run, pending, stale, complete, empty, unsupported, failed and
display-budget-unavailable states.

Retain the decoded source and reusable upstream arrays in a bounded memory
session. Stage cache keys include operation version, exact relevant parameters,
input artifact identities and auxiliary/model bindings. Refinement-only edits
reuse candidates; candidate-filter edits reuse threshold/morphology products.
Evaluate through the selected diagnostic step and only necessary dependencies.
Expose early results as each step completes rather than waiting for the entire
configured pipeline. An expensive evidence stage may remain pending while
earlier image/mask views are already useful.

Preserve resource admission, cancellation, deadlines and scientific read-only
boundaries from the current executor. Pinned configuration snapshots need not
pin unlimited arrays in RAM: if an artifact is evicted, mark it as requiring
recomputation. A changed source/acquisition revision or engine binding cannot
silently replace a frozen comparison input.

Use the shared scientific viewer and gallery item adapters. Display adjustments
are separate from scientific preprocessing and preset parameters. Changing a
configuration should preserve the source-coordinate focus where possible. If a
selected ROI loses correspondence, retain its region as unmatched/ambiguous
rather than silently selecting another ROI.

## Implementation sequence

1. **Truthful controls and artifacts.** Fix null/default and stage-presence
   ambiguity, candidate/refined layers, completed-zero views and presentation
   failure reasons. Define source context, configuration snapshot, artifact
   identity/status and explicit lineage/correspondence contracts.
2. **Live single-variant step workflow.** Stage-focused controls, bounded source
   and intermediate reuse, dependency-aware execution through the selected
   step, last-valid/stale handling, viewer state and automatic latest-wins
   updates. Keep manual refresh/pause/cancel as operational controls.
3. **Pinned variants and image/mask comparison.** RAM references, explicit forks,
   server-side preset save, A/B linked views, common-coordinate differences and
   parameter deltas. A basic matrix can reuse these artifact/status models.
4. **ROI population comparison.** Pairwise/group relations, split/merge and
   unmatched states, individual source/ROI/mask inspection, matched metrics and
   filters for disagreements. Extend to three or more variants through linked
   groups rather than a permanent wall of images.
5. **Evidence and representative-set assessment.** Explicit model/artifact
   bindings, target populations, ontology compatibility and evidence renderers;
   broader matrix/history tools and comparison across a selected test set.
   Launch test-set evaluation explicitly rather than automatically processing
   all project assets. Durable production application remains a separate action.

## Acceptance scenarios

- Threshold changes update the inspected threshold view without pressing Run,
  without jumping to another step or accepting an older request.
- Refinement-only edits leave source/threshold/candidate execution counts and
  artifact signatures unchanged while actual refined geometry changes.
- Pin A, fork B, edit B and save: A remains unchanged; only explicit save writes
  a preset. Closing an unsaved memory session has an understandable loss state.
- Original → preprocessing and A-preprocessing ↔ B-preprocessing retain aligned
  viewport/pixel probes and truthful coverage.
- Equal ROI counts can still reveal a split balanced by an unmatched region.
- One-to-many, many-to-one, ambiguous, empty, filtered and crop-excluded results
  remain inspectable, with no invented biological identity or transitive match.
- Different model/ontology versions are never subtracted or pooled solely
  because their output vectors have the same shape.
- Compare one frame, then explicitly assess representative frames: summaries
  preserve frame scope, denominators, units and unmatched populations.
- Resource refusals, eviction, cancellation and failed stages preserve clear
  last-valid evidence and never publish scientific products implicitly.

Open choices for discussion: how prominent Matrix should be initially; how many
simultaneous comparison panes are useful; and whether a future explicit Save
Experiment should persist variant/decision metadata alongside saved presets.
