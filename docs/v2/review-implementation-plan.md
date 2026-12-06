# Review v2: annotation and linked exploration plan

Date: 2026-12-04. Status: implemented foundation with focused acceptance; scale and extended parity gates remain open. See the [delivery record](review-delivery-2026-12-04.md).

This plan addresses the owner's Review direction against the current working
tree, including unfinished ML and selection work. Inspected bases: Pelagia
`3f22a58` plus local changes; PelagiaView
`14b350734d7444150709182f9b871354b82e209e`. It supplements the
[UI standard](../../PELAGIA_V2_UI_STANDARD.md) and
[implementation specification](../../PELAGIA_V2_IMPLEMENTATION.md), without
changing their accepted behavior. Internal route examples use `/v2`; the usual
external proxy prefix is `/api/v2`. Route examples below retain the original design sketches; the generated OpenAPI contract and delivery record describe the implemented interfaces.

## Recommended direction

Keep Review as one scientific query and selection workspace. Registry becomes
its annotation-focused configuration; Plot becomes linked filter plots above
the same ROI gallery. All renderers use the complete server population for
filtering and ordering. Human classification, review decisions, descriptor tags,
and machine evidence retain distinct meanings and histories.

Add a project-wide **Finalize project assets** action in Review. It seals the
asset/ROI/evidence population and queues manifested postprocessing products.
Filtering then queries those stored coordinates and memberships. **Thaw project
assets** reopens processing, removes those products from active use and archives
them; re-finalizing creates a new revision rather than reviving the old products.

Design for projects exceeding 100,000,000 ROIs from the query foundation onward.
This is a design target requiring measurement, not a claim that PostgreSQL or
the existing implementation already meets it. Preserve legacy unversioned/v1
API behavior until PelagiaView retirement; v2 contracts can change.

## Pre-implementation baseline and legacy comparison

| Area | Current v2 evidence | PelagiaView reference and resulting gap |
|---|---|---|
| Dataset order | `Pelagia/api/routes/v2.py:206` and `storage/refinement_generations.py:336` implement SQL record/area order and keysets. `ObservationTable.svelte:95` separately sorts loaded rows. | Registry sends sort/seed to the server (`RegistryPage.svelte:438`). Unify all Review sort controls on the server contract. |
| Paging and counts | Review hardcodes 50 results and appends with Load more (`review/+page.svelte:123,839`); browse response has no matching total. | Registry uses fixed 500-row offset pages and displays totals (`RegistryPage.svelte:25,1407`). Adopt selectable fixed sizes with keysets rather than deep offsets. |
| ML evidence | `ModelEvidencePanel.svelte` is already in the inspector; gallery/table show machine decisions. `EvidenceSummary.svelte` is shared with Explorer. Evidence depends on selected/default inference-run context. | Registry has confidence/KNN/coverage filters and score indicators. Add an explicit classifier/prototype comparison, disagreement facets, and evidence availability independent of the loaded page. |
| Annotation | `ReviewClassificationBar.svelte` already has search, configurable 1–9 labels and auto-advance; `ReviewRegistry.svelte` reuses the shared table. Saving targets one focused ROI. | Registry supplies bulk assignment, review actions, descriptors and undo (`RegistryPage.svelte:1185,1449,1461`). Keep shared rendering and extend the target/action model. |
| Taxonomy and tags | `ReviewTaxonomy.svelte` supplies a project-label hierarchy, filter and Use action. V2 exposes label create/list and annotation notes. | Registry has V/U/ML taxonomy counts, optional standards, target/image descriptor chips and untagged facets (`RegistryPage.svelte:1365–1399`; `registry/types.ts:46`). V2 needs vocabulary lifecycle, tag assertions and authoritative facets. |
| Complete selection | `FrozenObservationSelections.svelte` can freeze all matching, including unloaded records and exclusions. It is a secondary filter-rail surface. | Legacy Select page uses loaded IDs; it is not a complete-population bulk target. Promote the existing v2 selection model rather than copying this limitation. |
| Plot | `ReviewScatterPlot.svelte:98,202` requests 1,000 display points and brushes those IDs. There is one plot, no gallery beneath it, and no transform controls. | `ClustersPage.svelte` combines PCA/UMAP, clusters, similarity and gallery inspection. Port useful workflow through durable v2 analysis products, not browser-only filtering. |
| Large operations | Freeze is synchronous with a five-second statement timeout (`scientific_selections.py:73`); frozen geometry ZIP is synchronous. | Legacy workflows and bounded v2 tests do not establish 100M scalability. Introduce durable freezing, selection consumers and export work. |

Pointers describe the inspected working tree; line numbers will move. Existing
tests near these surfaces include `tests/test_api_v2.py`,
`tests/test_review_ui.py`, `tests/test_review_analysis_api.py`,
`tests/test_selection_products.py`, `tests/test_versioned_observation_annotations.py`,
and web evidence/Review/retained-selection Playwright scenarios. Their existence
does not mean they were rerun during this planning review.

## Workspace behavior

Recommended layout follows the current workbench standard and the legacy
Registry: taxonomy and query filters on the left, ROI annotation/evidence
inspector on the right, actions below the central result surface. The owner's
message mentions the right sidebar for both functions; sidebar placement remains
an explicit layout question until resolved. Implementation should not silently
change the standard.

| Surface | Registry / annotation configuration |
|---|---|
| Left rail | Scope; annotation/review states; searchable taxonomy; V/U/ML counts; target/image tag facets; evidence coverage/source, confidence, prototype similarity and disagreement; geometry filters; active filter chips/reset. |
| Center toolbar | Matching ROI count and exact/pending/estimated status; Images/List/Plot renderer; complete-population sort; page size 100 or 250, default 100; Previous/Next; page selection. |
| Center results | Image-first gallery or shared table, with compact class, review, tag and evidence indicators; existing fit/original/normalize modes and source dimensions retained. |
| Right inspector | Large ROI preview; current human label/review state; classifier/prototype widget; editable controlled tag chips; compact source/geometry facts; expandable history and exact provenance. Multi-selection shows mixed values and a selection summary. |
| Lower annotation pane | Explicit target and count; label search/recent labels/1–9 shortcuts; add/remove tags; verify/needs-review actions; apply; undo; batch progress/conflicts. Auto-advance applies to single-ROI work. |

Keep Space for selection and Enter for image inspection under the current v2
standard. Do not port PelagiaView's conflicting Space-to-verify binding.
Shortcuts must ignore text entry/dialogs and show their actual assignment.
After labeling an ROI out of the active filter, advance to its next neighbor in
the prior server order and refill the page without skipping records.

Preserve the current all-completed-retained default and the explicit
Production-preferred/generation/run scopes. Counts describe observation records;
alternative generations can contain repeated biological targets. Keep that
warning visible rather than implying unique-organism counts. Define taxonomy
facets against the current scientific scope, with descendant/exact-label choices
explicit. Human verified/unverified and ML counts are separate, potentially
overlapping evidence categories, not additive partitions of the total.

### Classifier and prototype evidence

Show two compact rows: **Classifier: label + confidence** and **Prototype:
label + similarity**. Indicate Agree, Disagree or Not comparable with text/icon
and accessible styling. Compare recorded class/concept identities, not display
strings. A prototype supports a secondary suggestion; it does not become a human
classification or a calibrated probability. Preserve metric/range semantics;
cosine similarity must not be formatted as probability.

Prototype classification comes from `evidence.prototype`, normalized from
Oracle `prototype_similarity` in `processing/oracle_evidence.py:69`; it is not
`clustering_evidence.decision`. Keep clustering, KNN and secondary heads distinct.
Expose raw scores, top probabilities, recorded neighbors and provenance through
expansion. Reuse existing sealed-model/run/input fingerprints and label snapshots.

Whenever the focused ROI has evidence, expose it without requiring the user to
discover a hidden run filter. With one eligible source, show its identity; with
several, honor explicit originating-run context or ask for a source through a
compact picker. Never silently merge models or select a different latest model
per ROI. Project overview may show availability until a source is chosen.

Separate evidence-source enrichment from population restriction in the query
contract: choosing a model to display should not inherently hide ROIs lacking
its evidence. With/without evidence and exact inference-cohort scope are explicit
filters. Distinguish unavailable, failed, abstained and unmapped results.

### Tags and project vocabulary

Replace the routine Notes input with controlled chip pickers. Start with the
legacy distinction between target descriptors and image descriptors; preserve
hierarchy, preferred terms, selectable concepts and mutually exclusive groups.
Define any/all/none tag filter semantics explicitly. Batch add/remove preserves
unrelated tags; replace is a separate explicit action. Validate exclusivity on
the server. Missing tags are not automatically negative assertions.

Keep historical notes readable and exportable, and retain legacy note APIs.
Do not infer controlled tags from old free text.

Reuse the full packaged vocabulary shape in `services/taxonomy.py`, including
target/image groups. The existing default taxonomy importer only imports labels;
it does not yet provide the controlled descriptor lifecycle.

Add **Project settings → Vocabulary**, reachable from the annotation tools.
Managers can start from a built-in catalog, import a project catalog, or fork an
existing catalog. Support taxonomy labels and descriptor vocabularies as distinct
concept types, with stable IDs, aliases, parent relationships and immutable
revisions. Editors assign terms; managers change the vocabulary. Provide draft,
validation, usage/conflict preview and publish; deprecate/reassign through an
audited operation rather than deleting referenced terms. Forking preserves the
upstream catalog/version and explicit mappings. Historical exports and evidence
keep the exact vocabulary/label snapshots they used.

### Selection and productive batches

Make **Select page**, **Select all matching (N)**, **Clear**, exclusions and
hidden-selected count first-order controls. The lower pane always states whether
an action targets the focused ROI, explicit selected IDs, or a frozen population.
Do not silently expand a page selection to the complete query.

Select all matching creates/reuses a server-owned frozen selection. At large
scale, show preparing/progress/cancel and enable mutation when exact membership
is ready. Display the exact final count before an extensive operation is
submitted; a cached or estimated browse total must never masquerade as that count.
Filter changes preserve the existing selection and identify its original scope.

Batch label/tag/review operations and export consume the same selection UUID.
Jobs are idempotent, resumable, cancellable between bounded transactions, and
report affected, unchanged, conflicted, failed and unprocessed members. Compare
captured annotation/tag revisions at write time; skip/report concurrent changes
by default. Never silently overwrite another annotator. Retry must not duplicate
assertions. Undo creates compensating revisions for this operation's changes,
with new conflicts reported rather than erasing intervening work. Selection
membership and pre-edit snapshots remain immutable.

## Query and storage contracts

Extend the existing observation scope compiler; HTTP parsing stays in API,
workflow ownership in services, SQL in storage. One normalized query definition
feeds gallery/table, counts/facets, plots, freeze, annotation and export consumers.
Expose allowlisted sort keys, direction and explicit null handling, with UUID
tie-breakers. Table headers update this query rather than sorting their page.

Keep display preferences (columns, scales, panes) separate from scientific query,
selection and focus. Include project/authorization epoch, scientific scope,
vocabulary/analysis/evidence identity and all filter/sort predicates in cache and
cursor validation. Cancel stale requests during project/filter changes.

| Contract | Proposed change |
|---|---|
| `POST /v2/query/observations` | Expand sort/filter support, fixed bounded page sizes and previous/next cursor navigation. Add compact tag/evidence projections; fetch detailed evidence only for inspection. |
| Query summary/facets | Add project-scoped summary resource keyed by normalized filter and data revision, with count state, exactness, as-of context and facet semantics. Expensive exact work returns a task/status rather than blocking page fetch. |
| `/v2/selections/observations` | Preserve existing explicit/matching concepts; add durable asynchronous creation/status/cancellation for expensive freezes. |
| `/v2/selection-operations` | Proposed idempotent selection-targeted label/tag/review operations, progress, conflict reports and compensating undo. |
| Vocabulary resources | Project vocabulary/revision/concept APIs; validated publish, mappings, deprecation and assignment histories. Keep single current human class separate from multi-valued descriptors and review decisions. |
| `/v2/analysis` | Typed plot descriptors, transform domains, rectangle predicates, aggregate/sample responses and durable embedding/clustering products. |
| Project finalization | Proposed project-scoped preview/submit/status/thaw resources for sealed asset revisions and their durable postprocessing DAG. Require manager authorization, idempotency and expected lifecycle revision. |
| Export | Extend the durable export pipeline to consume selection IDs and frozen revisions; the current geometry ZIP remains a bounded compatibility path. |

Fixed pages do not require SQL OFFSET or an arbitrary Jump to page 900,000.
Use cursor history for Previous/Next, bounded adjacent-page caching, and
within-page ordinal display; return to the first page on a changed query/order.
Live browse can change after concurrent annotation/ingestion. Define that
behavior explicitly; a keyset alone does not provide snapshot membership for
mutable labels/sort fields. Use frozen membership or a separately designed
query snapshot for strict replay. Cross-page keyboard/range behavior must have
an explicit bounded or server-owned implementation.

Random order must also be dataset-wide and reproducible. Do not use per-request
`ORDER BY random()` or `ORDER BY hash(id, seed)` over 100M matches. Prototype an
immutable indexed random key with seeded cyclic traversal and UUID tie-breaker;
include pivot, wrap phase and query identity in cursors. This changes the start
of one permutation, not a wholly new permutation. If Reshuffle promises a new
permutation, use a measured set of independently salted indexed lanes or a
durable materialized shuffle. Benchmark index/storage overhead and sparse-filter
scans; index seeking does not make every arbitrary filter cheap. Do not present
this browsing order as an unbiased scientific sample. Use the same contract in
Review renderers and other ROI browsers; extend other entity lists only through
their server-query capabilities, never through a local page shuffle.

Add compact indexed current annotation/tag/evidence projections where plans
justify them, backed by immutable history. Inspect existing writers before
introducing caches or denormalized columns; legacy writes must keep projections
correct too. Reuse existing classification/prototype columns and disagreement
logic (`postgres.py:6199,6226`) and taxonomy importer (`postgres.py:6051`). Keep
legacy Registry SQLite as interchange, not a second editing authority.
Existing prototype/disagreement SQL targets legacy refined-detection IDs; adapt
those semantics to versioned observation IDs rather than treating the old joins
as immediately compatible.

## Project finalization, postprocessing and thaw

Owner direction: project assets have an explicit finalized state in which
processing inputs and evidence are fixed. Thawing archives/removes the derived
postprocessing data. This is a planned lifecycle, not existing functionality.

1. **Preview.** A manager chooses **Finalize project assets** from Review's
   project actions. This targets the project's declared asset scope, independent
   of current gallery filters or selected page. Show all registered assets,
   completed/pending/failed processing, chosen generations, evidence sources,
   missing features and proposed analysis recipes. Default to a coherent
   preferred generation per source; mixing alternative generations requires an
   explicit scope and double-counting warning. Required unfinished work blocks
   finalization; explicitly excluded assets/missing optional evidence stay visible
   in the coverage manifest. Do not silently omit incomplete assets.
2. **Seal.** Capture exact asset membership, source/product hashes, generations,
   ROI membership, measurements, model/evidence/embedding identities, feature
   schemas and relevant vocabulary/assertion revisions. Use the same consistent
   snapshot mechanism as durable selections. Serialize submission against asset,
   processing and evidence writes; revalidate readiness at sealing, not only at
   preview. Queued/in-flight conflicting jobs must finish or be cancelled before
   sealing. Once sealed, server-side guards prevent additions, reprocessing,
   preferred-generation changes and evidence replacement in that project until
   thaw; apply guards to API v1/v2, CLI and workers through shared services.
3. **Postprocess.** Queue a durable dependency graph for feature preparation,
   recorded normalization/transforms, PCA, optional UMAP, clustering and query
   indexes/density summaries. Persist fitted transformations, exact fitting
   cohort, per-ROI coordinates and cluster/noise memberships, with checksums,
   software versions, parameters, seeds and coverage/exclusions. Separate
   incompatible model/feature spaces or require an explicit harmonization step.
   At 100M scale, record any sampled fitting, projection strategy or bounded
   cluster algorithm; finalization does not make full-scale UMAP/HDBSCAN cheap.
4. **Publish.** Validate required products and atomically mark the finalization
   ready. Review displays the finalization revision, coverage and job status;
   failed/cancelled products are not presented as a complete analysis. Retry
   reuses verified checkpoints against the same sealed inputs. Ordinary Review
   inspection/annotation remains available during postprocessing.
5. **Explore and annotate.** Plot filters, taxonomy/tag filters and selections
   query stored products without refitting PCA/UMAP or reclustering. Cluster IDs
   are namespaced to the analysis/finalization revision. Human labels, review
   decisions and tags may continue to evolve as revisioned annotations over the
   sealed ROI population; they do not rewrite the evidence or original analysis
   basis. Label-dependent analyses keep their pinned assertion revision. Cheap
   axis display transforms and arbitrary filter counts may still run on demand.
6. **Thaw.** A manager chooses **Thaw project assets** after seeing affected
   analysis revisions and dependent work. Stop scheduling postprocessing, cancel
   running tasks, fence late publications and atomically remove the active
   finalization/analysis pointer as the project returns to editable processing.
   Archive every postprocessing product from that finalization and remove it
   from live plot/cluster choices and caches, even before any assets change.
   Preserve source assets, ROI products, recorded ML evidence and human annotation
   history. Archived analyses remain explicitly historical, never an implicit
   fallback for live Review. Re-finalizing captures a new revision and builds a
   new manifested analysis set.

Lifecycle: **open → sealing → postprocessing → finalized → thawing → open**.
Postprocessing failure/cancellation leaves a sealed, non-ready revision with
retry or thaw actions; it must not silently reopen input writes. Lifecycle
revisions fence job submission/publication so a late worker cannot reactivate
thawed products. Thaw/retry submissions are idempotent and recover after restart.

Default thaw behavior is archival plus immediate removal from active use.
Physical removal of heavy postprocessing payloads is reference-aware cleanup:
retain manifests and preserve payloads needed by submitted exports, saved
coordinate-based selections, dataset revisions and released products. Those
references never retarget a new finalization. Running consumers either retain
their pinned historical inputs or are explicitly cancelled; they cannot switch
to a live query. Archived products may leave hot storage, with availability
reported truthfully. Do not delete the dependency behind a saved rectangle and
then silently evaluate it against a new UMAP layout.

This is a shared operational write constraint, so legacy endpoints keep their
existing behavior for open projects and reject processing/evidence mutations
explicitly while finalized. Do not silently thaw through a v1 request. General
browsing, inspection and revisioned annotation remain compatible.

## Plot filters and feature space

Default to one compact plot above the paged gallery. Start around 260–320 px
high at desktop, resizable; several plots share a compact row or wrap while
preserving useful gallery height. Add/remove with +/−, keep at least one plot,
remove the legend and existing tool-mode controls. Use neutral/density rendering
with explicit units, coverage and sampling status rather than unlabeled
categorical colors. Clicking an axis opens a keyboard-accessible parameter and
transform popover. Provide linear, log10, square root and reciprocal (`1/x`).

Each plot has at most one inclusion rectangle: draw, resize, move, clear, or
edit its numeric bounds. Rectangles across plots combine with AND; both axis
ranges within a rectangle combine with AND. Persist axes, transform, bounds,
units and analysis-product identity. The gallery/count/freezer apply these
predicates to the full dataset, including ROIs absent from the display sample.
Brushing is a filter, separate from persistent selection.

For useful adjustment, each plot shows the base query plus the other plots'
rectangles, leaving its own rectangle as an overlay. The gallery uses every
rectangle. This self-excluding facet behavior must be explicit and tested;
changing axes clears that plot's incompatible rectangle. Removing a plot removes
its predicate without silently changing an existing frozen selection.

Bounds are defined in the selected transformed coordinate system. The server
validates and compiles them consistently: log10 requires positive inputs,
square root nonnegative, reciprocal excludes zero and may require two raw ranges
across its discontinuity. Null/nonfinite/invalid-domain values are counted and
excluded from that plot's valid population; no arbitrary epsilon or silent
clamping. Show transform/domain exclusion counts. Define boundary inclusivity,
precision and raw/transformed labels, with shared plot/export calculations.

At 100M rows, render server density aggregates or bounded deterministic samples,
not one SVG/DOM node per ROI. Aggregated bins are not individual objects; inspect
through a bounded drill-down. Sample dots never define the selection population.

Reuse `services/feature_space.py` and existing PCA/UMAP/HDBSCAN/source/prototype
concepts after auditing bounds and semantics. Generate embeddings/projections/
clusters as durable versioned analysis jobs with exact model/feature identity,
normalization, parameters, seeds, input selection and coverage. UMAP coordinates
belong to an analysis product; independently recomputed layouts cannot share
rectangle coordinates. Expose only ROIs with stored coordinates, label uncovered
ROIs, and never imply sample-only clustering describes every project ROI.
These products normally originate from **Finalize project assets** and remain
fixed for that finalization. Applying another filter subsets their recorded
coordinates/memberships; it does not trigger another analysis fit. After thaw,
live feature-space tools wait for a new ready finalization, with archived
analyses available only through explicit historical context.
100M embedding reduction/indexing requires a separate capacity benchmark and
may require sharding or sampled fitting with a recorded projection strategy.
The current feature-space service caps exact scans at 100,000 and UMAP at 5,000
(`services/feature_space.py:12`); preserve those truthful boundaries until a
measured durable replacement exists.

## Shared components and Explorer transfer

Keep `WorkbenchPanes`, `WorkspaceRail`, `TableControls`, `ObservationGallery`,
`ObservationTable`, `ObservationThumbnail` and `ScientificImageViewer` as the
foundation. Registry remains an adapter. Incrementally split the large Review
route into query/controller, focus, annotation and selection concerns.

Move reusable evidence types/helpers and the classifier/prototype widget from
the Explorer directory into a neutral evidence module, with adapters for
temporary preview packets and persisted observation packets. Reuse the compact
summary, probability rows and provenance expansion in Explorer and Review.
Keep execution ownership distinct: Explorer RAM previews do not become stored
observation annotations.

Extract shared image-layer compositing from Explorer `RoiImage.svelte` where
useful: intensity inversion only, independent image/mask/change layers, explicit
source/crop transforms and truthful unavailable states. Production Review may
show change layers only when candidate/refined provenance and pixels exist;
never manufacture a before/after relationship. Share rendering primitives and
filmstrip/pane behavior without imposing Explorer's temporary data loading or
fixed thumbnail sizing on the paged Review gallery.

Add focused shared components for cursor paging, selection target summary,
controlled tag chips, taxonomy facets and axis editing. Generalize into other
modes after Review acceptance, using capability adapters rather than a new
universal state framework or an independent renderer for each mode.

## Scale constraints and unresolved design gates

Pages bound browser work, not database work. Benchmark count/facet joins,
current-evidence lookup, taxonomy descendants, sparse tag filters, area order,
random order and rectangle combinations with `EXPLAIN (ANALYZE, BUFFERS)`.
Choose project/generation/sort indexes, partitioning and materialized summaries
from those results. Avoid shipping full evidence JSON or embedding vectors in
every page. Account for selection-member storage, WAL, indexes, vacuum pressure,
thumbnail traffic and concurrent ingestion/annotation workers.

Exact asynchronous freezing needs an architecture decision before coding:
re-reading a live query in independent batches does not preserve one snapshot.
Choose and document consistent MVCC capture or a revision-addressable query
projection/boundary that includes mutable annotations, tags, evidence and profile
membership. A creation-time watermark alone is insufficient. Evaluate long
transaction impact, retries and recovery; publish a selection only after exact
membership is sealed. Bound cancellation, temporary storage and cleanup. Use
the frozen count for mutation/export scope and retain provenance of the query
and revision boundary. Recheck permissions at execution/resume and stop further
writes if access is revoked.

## Delivery sequence and acceptance

| Milestone | Deliverable | Required gate |
|---|---|---|
| R0 — query foundation | Canonical filter/sort scope; server table headers; fixed 100/250 cursor pages; count/facet contract; indexed random-order prototype; live/snapshot semantics. | Global ordering across multiple pages in every renderer, ties/nulls, sparse filters, cursor tampering/project isolation, concurrent mutation behavior, bounded browser memory and initial query plans. |
| R1 — evidence and vocabulary | Dual classifier/prototype widget; explicit evidence source/availability; controlled tag assertions; project vocabulary drafts/revisions/publishing and history-safe migration. | Agreement/unmapped/missing/failed cases; confidence versus similarity; legacy packet mapping; exclusivity; historical notes/labels preserved; editor/manager boundaries. |
| R2 — annotation workflow | Annotation-oriented inspector/rail/lower pane; Select page/all matching; async freeze and batch label/tag/review; undo/conflicts; selection-based durable export. | Exact snapshot ADR and recovery tests; filters changed mid-freeze; retry/revocation/cancellation/partial progress; same frozen IDs for mutation/export; concurrent annotators; keyboard auto-advance across pages. |
| R2F — finalize/thaw foundation | Project-wide readiness preview, sealed asset/evidence revision, durable postprocessing orchestration, atomic publication, manager thaw and analysis archival/removal. Build on the R2 snapshot/job foundation before publishing durable feature-space products. | Consistent membership despite concurrent writers; v1/v2/CLI/worker guards; incomplete/evidence coverage; idempotency; retry/cancel/crash recovery; thaw during jobs; late-result fencing; pinned-consumer/reference-safe cleanup. |
| R3 — linked plot filters | Compact multi-plot strip, axis popovers/transforms, one rectangle per plot and paged gallery beneath. | Full-scope AND semantics including off-sample ROIs; self-excluding facets; domain/null/boundary cases; gallery/count/freeze/export agreement; sampled/density disclosures. |
| R4 — durable feature space | Finalization-owned PCA/UMAP/cluster products, similarity/prototype workflows and cluster-to-gallery annotation targets; R2F supplies their lifecycle. | Input/model/seed/coordinate identity, coverage, durable recovery, exact selection transfer, filter changes without refitting, thaw archival and explicit representative/sample limitations. |
| R5 — scale and parity | Progressive 1M/10M/100M+ representative metadata/annotation/evidence workloads with concurrent production jobs. | Recorded hardware/storage/network, warm/cold p50/p95/p99, memory/WAL/disk, storage cost, operation throughput, cancel/recovery and no v1 regressions. No scale acceptance without results. |

Run the first 1M query and job baselines during R0/R2, not only at R5. Use the
implementation specification §10.4 targets as engineering goals, including
typical indexed queries below 250 ms server-side and durable acknowledgement
below 500 ms under documented conditions; expensive exact counts/analysis may
complete asynchronously. Do not promise those latencies for every 100M filter.

At each UI milestone verify actual light/dark imagery, mixed aspect ratios,
1440×900, 1280×800 and a narrow viewport; mouse/keyboard selection, resizing,
focus return, no document scrolling, error/loading/empty and historical scopes.
Keep targeted backend/project-isolation tests, regenerated v2 OpenAPI/client and
legacy v1 compatibility tests aligned. Update the tracker and parity matrix
with executed evidence, not controls merely rendered.

## External patterns worth adopting

EcoTaxa's official [taxonomy filter help](https://ecotaxa.obs-vlfr.fr/static/taxofilterhelp_20211001.html)
supports lineage-aware autocomplete and disambiguated taxon names. Its
[taxonomy server lifecycle](https://ecotaxoserver.obs-vlfr.fr/) distinguishes
reviewed, active and deprecated taxa. These support the proposed searchable
taxonomy and explicit vocabulary lifecycle; they are inspiration, not evidence
for Pelagia's performance.

The [MorphoCluster paper](https://www.mdpi.com/1424-8220/20/11/3060) describes
cluster validation, similarity-ordered candidate pages, cluster growing and
later naming/merging. Adopt representative cluster review, visible outliers and
candidate acceptance as a later R4 extension. Do not auto-verify a cluster or
generalize agreement on a sample to every member. The paper's performance
results do not establish capacity at Pelagia's target scale.

## Implementation checkpoint

R0–R3 and R2F have implemented, tested foundations: global SQL order and fixed
cursor pages, compact evidence, controlled vocabulary and tags, asynchronous
frozen selections, queued batch edits/undo/export, project sealing/thaw and
linked rectangle filters. R4 includes manifested geometry PCA and separate
UMAP/HDBSCAN products for each compatible inference-run cohort. Large embedding
cohorts are explicitly unavailable above the current 5,000-row exact-analysis
bound; there is no silent sample presented as full-project clustering.

The implementation retains the standard's left query/taxonomy rail and right
image/evidence inspector. The [delivery record](review-delivery-2026-12-04.md)
records tests, browser acceptance, architectural decisions and remaining gates.
The [1M synthetic query benchmark](benchmarks/review-query-2026-12-04.md) begins
R5; 10M/100M, concurrent workloads, full-population job throughput and production
storage acceptance remain unverified. This checkpoint does not close every
original milestone acceptance criterion or establish complete legacy parity.
