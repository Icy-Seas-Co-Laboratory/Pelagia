# Pelagia v2 requirements tracker

This tracker is the maintained implementation checklist for the architecture
specification and UI standard. Status is intentionally conservative: a control
or a happy-path demo is not acceptance.

Status vocabulary: **implemented** means code exists but has no recorded
acceptance evidence; **tested** means focused automated or browser evidence is
linked below; **incomplete** means a usable slice exists but one or more stated
contract gates are open; **intentionally replaced** means a legacy behavior has
an identified v2 replacement and its compatibility boundary; **outstanding**
means no v2 slice has been established. A status is never a production-readiness
claim.

Evidence reviewed: v2 baseline `2b19c56`, PelagiaView `14b350734d7444150709182f9b871354b82e209e`,
`PELAGIA_V2_IMPLEMENTATION.md` §§2–16, and `PELAGIA_V2_UI_STANDARD.md` §§2–8.

| Objective / requirement | Status | Verifiable acceptance | Dependencies / evidence |
|---|---|---|---|
| 1. Shared scientific workspace: persistent shell, resizable/collapsible panes, contextual toolbar, shared inspector across four modes and contextual Explorer | incomplete | Import, Process, Explorer, Review, and Export share shell, appropriate query/experiment state, pane resize/collapse, keyboard operation, independent scroll ownership, and deep-link restoration at 1440×900 and 390×820 | All four modes and contextual Explorer use `WorkbenchPanes`; Explorer launches from Process/Presets with scoped experiment state. Common query state and inspectors with shared scientific tools remain open (`ui-audit.md`). |
| 2. Project-wide exploration by default; generation/run/collection/profile are selectable scopes | incomplete | Opening Review returns all project observations in preferred Production scope; users can switch historical generation, run, asset, collection, and profile scopes without prerequisite selection; counts and scope are explicit | Production and asset browsing exercised in the browser. `tests/test_api_v2.py` covers exact generation and reused-run mappings. Collection and alternate-profile scopes and exact result counts remain open. |
| 3. Server-side query, filtering, sorting, pagination, selection; no arbitrary loaded-record/export limits | incomplete | Typed filters execute server-side across the project; stable keyset pages and deterministic sort survive concurrent inserts; “all matching” freezes exact membership; export uses that frozen set with no 1,000-record prototype ceiling | Observation query, source/method filtering, and paging are implemented. Frozen selections, wider entity/field coverage, scale tests, and cap removal remain open. |
| 4. Declarative pipeline from registered assets through extraction, preprocessing, segmentation, refinement, optional inference | incomplete | Registered assets expose per-stage state; configurable graph and named preset revisions produce preview, reusable/experimental generations, resumable jobs, and asset-level errors; no silent overwrite | Immutable project preset revisions now model preprocessing, segmentation and ROI refinement. The versioned executor, exact correction bindings, extraction/background/flat-field/classification schemas and scheduler integration remain. |
| 5. PelagiaView visual parity and improved scientific tools | incomplete | Fit/original-pixel gallery, mixed-aspect packing, frame filmstrip, plots, coordinate-safe overlays, comparisons, measurements, downloads, and Explorer pass light/dark visual and interaction review using real imagery | Image Table and Normalize height complement Gallery and Plot. Calibrated physical scaling, embedding/PCA/UMAP tools, frame/telemetry plots, comparison and Explorer remain open. |
| 6. Unified Review: taxonomy, model evidence, annotations/history, bulk actions, feature space, datasets | incomplete | One observation model links human/model evidence and immutable provenance; bulk label/review actions are revision-safe; feature-space and dataset membership share frozen query semantics; history is inspectable | Registry has an image-first view, project label hierarchy, searchable assignment, configurable 1–9 shortcuts, and auto-advance. Standard vocabulary management, verified/model counts, model evidence, descriptors, bulk review, datasets and SQLite migration remain open. |
| 7. General scientific Export | incomplete | Independent scope, field selection, transformation, aggregation, units, format and validation choices generate reproducible JSON/SQLite/XLSX/archives with manifest and durable status | Current geometry ZIP/preview only; shared analytical contract and formats remain |
| 8. Immutable records, UUIDs, lineage, historical generations | incomplete | Source and derived products cannot be overwritten; every output resolves permanent UUID, inputs, parameters, code/preset revision, run and generation; promotion and archive preserve history | `tests/test_v2_refinement_products.py` and generation tests cover refinement; extraction/segmentation lineage and archive round-trip remain |
| UI standard gates: tokens, dense anatomy, gallery, viewer, alternative views, accessibility | incomplete | Automated and browser checks cover both themes, representative imagery, keyboard/focus, pointer zoom/pan, overlays, pane resize, empty/error/loading states, and responsive viewports; captures are retained | Current Review acceptance and open gaps are recorded in `ui-audit.md` |
| Server directory and project entry (§8.3) | incomplete | Login lists named servers with availability, users can add a personal endpoint, and an authenticated account can choose an authorized project or create one with administrator permission | Browser tests cover healthy and unreachable endpoints, personal entry persistence, refresh, and project permissions. A multi-host HTTPS/CORS deployment check and admin directory editing remain open. |
| Scientific integrity / authorization | incomplete | Cross-project and role checks apply to query, frozen selections, payloads, jobs, exports, annotations, and archives; stale revision conflicts are explicit | Existing v2 route tests; expanded query/export/archive matrix required |
| Archive, deployment, scale and cutover | incomplete | Verified project archive restore is non-destructive; combined stack smoke, rollback/migration drill, and production-like latency/10k+ catalog benchmark meet §10/§13 targets | Payload verification exists; archive lifecycle and operational benchmarks open |

## Granular implementation inventory

This inventory is the milestone-level acceptance checklist. It expands the ten
objectives above; it does not supersede the architecture specification.

| Priority and feature | Status | Current evidence / legacy reference | Required acceptance evidence |
|---|---|---|---|
| 1. Typed observation query, project scope, keyset order | tested | `tests/test_api_v2.py`, `tests/test_review_ui.py`; `review/+page.svelte` | API tests for deterministic cursors under inserts, authorization, and project isolation |
| 1. Exact generation, run-result, and asset scopes | tested | `tests/test_api_v2.py`; Review scope controls | API tests prove exact membership and reuse mappings |
| 1. Collection and processing-profile scopes | outstanding | Required by implementation §6.1 | Query contract, UI scope picker, counts, project/role tests |
| 1. Frozen explicit observation membership | tested | Migration `0046`, `ScientificSelectionRepository`; `tests/test_api_v2.py`, `tests/test_selection_products.py` | Exact project/owner membership, replay/conflict, missing IDs, annotation snapshots and multi-generation products covered; asset selections remain outstanding |
| 1. Frozen “all matching” observations and exclusions | tested | Shared Review scope; API tests and `freezes complete populations` Playwright scenario | Single-statement membership capture; requested exclusions remain distinguishable from applied membership; query search and label drift covered |
| 1. Shared selection consumption | incomplete | Review saves/reopens durable populations; geometry summary/ZIP uses selection UUID | Processing, bulk annotation and dataset revision consumers remain outstanding |
| 1. Resource-aware selection scale | incomplete | 10,440-ROI loopback browser workflow; named server cursors, paged previews, spooled ZIP | Production-like storage/network, memory profiles, cancellation, quotas, cleanup and asynchronous freezing remain open |
| 2. Registered-asset stage state | incomplete | Existing refinement/run path | Authoritative state per extraction, preprocessing, segmentation, refinement and inference stage; retry/error tests |
| 2. Configurable pipeline graph and parameter schema | incomplete | `/v2/preset-options` is the authoritative filtered schema for preprocessing, segmentation and ROI refinement | Extraction/background/flat-field/classification and exact artifact bindings; the same complete schema must drive Explorer preview and production execution |
| 2. Preset revisions and promotion | tested foundation | Migration `0049`, immutable project revisions, stable hashes, CAS current pointer, project authorization and hard declared source-compatibility checks | Bind exact revision and resolved artifact identities to a versioned production run; promotion/audit and migration acceptance |
| 2. Multiple generations and experiments | incomplete | Versioned refinement generations | Multi-stage lineage, experimental/production visibility, retry and no-overwrite tests |
| 2. Oracle Builder inference boundary | outstanding | Architectural boundary in `AGENTS.md` and implementation §4 | Adapter contract, queued workload, evidence provenance and failure isolation tests |
| 2. Realistic workload scheduling | outstanding | Current small-workload limits are known | Batched submission, priorities, resumability, cancellation and queue-pressure tests |
| 3. Review entity types: assets, frames, ROIs | incomplete | ROI renderer is tested; asset/frame are scope metadata | Each entity opens in shared workspace with linked focus/selection |
| 3. Review entity types: datasets and telemetry | outstanding | Legacy telemetry/frame browser reference | Project-scoped renderers and provenance-aware filters |
| 3. Shared renderers: gallery, table, plot | tested | `tests/test_review_ui.py`; `ObservationGallery`, `ObservationTable`, `ReviewScatterPlot` | Retain linked scope/focus/selection through renderer changes |
| 3. Configurable entity-table columns and sorting | tested | Shared `TableControls`/`tablePreferences`; Import, Process, Review, Registry list and export history | Persisted visibility/order, keyboard/popover/viewport bounds, sort direction/nulls, range selection and explicit sort scope verified in browser scenarios |
| 3. Filmstrip and hierarchy renderers | outstanding | Legacy frame browser and Registry taxonomy reference | Frame context, time order, keyboard navigation and hierarchy selection tests |
| 3. Contextual inspection, comparison and analysis | incomplete | Interactive ROI inspection is tested | Frame sources, generation comparison and analysis provenance remain |
| 4. Registry uses common Review query, selection and tools | incomplete | `ReviewRegistry.svelte` uses loaded Review observations | Registry bulk/data workflows must consume durable rather than session selection |
| 4. Registry application replacement | incomplete | Registry images use `ObservationGallery`; its list is a thin annotation adapter over `ObservationTable` | Remaining taxonomy/evidence/bulk workflows must continue to share Review data and scientific selection |
| 4. Independent Registry list renderer | intentionally replaced | `ReviewRegistry.svelte` forwards annotation columns/actions to the shared Review table | Retain row anchors, assertions, inspection, range selection and action behavior |
| 5. Standard vocabulary and taxonomy lifecycle | outstanding | PelagiaView `src/lib/registry/types.ts` and `RegistryPage.svelte` | Versioned vocabulary import, mappings, deprecation/reassignment, count facets |
| 5. Verified/unverified/model counts and decisions | outstanding | Legacy Registry labels expose these counts | Provenance-scoped counts and revision-safe decision changes |
| 5. Target/image descriptors and evidence-source selection | outstanding | Legacy Registry descriptor/evidence controls | Query facets, stored source identity and UI inspection tests |
| 5. Confidence, similarity, recorded neighbors and embeddings | outstanding | Legacy `ClustersPage.svelte` | Full-source search or explicit indexed scope, recorded-neighbor provenance, threshold tests |
| 5. Bulk annotation and dataset assembly | incomplete | Single annotation revision is tested | Frozen selection mutation, conflicts, review actions, dataset revision membership |
| 5. SQLite interoperability | outstanding | Legacy Registry dataset export/import | Portable schema, manifest, conflict policy and round-trip validation |
| 5. SQLite as live editing authority | intentionally replaced | Versioned PostgreSQL observations and assertion history; `tests/test_versioned_observation_annotations.py` | SQLite remains a portable interchange product; no second mutable editing authority |
| 6. Explorer manual memory preview and cancellation | tested foundation | Shared production array functions, isolated RAM worker, explicit Run/Cancel and stale-response rejection | External algorithm bindings and realistic workload acceptance remain open |
| 6. Explorer realtime parameter feedback | tested foundation | Debounced input events, live/pause/manual modes, stage-focused requests and latest-wins guards; real API/browser flow | Adaptive execution policy and realistic interaction latency remain unverified |
| 6. Explorer upstream array reuse | tested foundation | Dependency-keyed source/preprocessing/segmentation/refinement reuse, bounded worker lifetime and mutation isolation | Cross-process routing, concurrent-key coalescing and realistic concurrency remain open |
| 6. Explorer last-valid result and diagnostic context | tested foundation | Stage/product focus retained; pending/failed edits preserve coherent accepted pixels, source coordinates and exact settings with stale evidence | Broader navigation-during-flight browser acceptance remains open |
| 6. Explorer settings-to-execution fidelity | tested foundation | Explicit null/type validation, stage enablement and algorithm applicability; exact resolved settings recorded; focused capability tests | Oracle/correction/mask artifact bindings remain unavailable and explicitly rejected |
| 6. Explorer zero-result and unavailable-stage semantics | tested foundation | Completed-zero and distinct layer/rendition status with explicit display refusal reasons | Full diagnostic vocabulary and external-stage acceptance remain open |
| 6. Explorer ROI evidence and refinement layers | incomplete | Complete populations, paged ROI image/mask inspection, source-coordinate overlays and distinct candidate/refined products tested | Versioned correspondence and linked population distributions remain outstanding |
| 6. Overlay, algorithm and generation comparison | incomplete | Coarse masks and source-origin candidate boxes are present | Independent candidate/refined layers, blend/opacity, linked before/after/difference inspection and historical-generation comparison remain |
| 6. Preset development and promotion | incomplete | Explorer and Presets edit/save immutable revisions from `/v2/preset-options` | Exercise the same revision through full algorithm preview, versioned submitted run and promotion lineage |
| 7. Shared viewer navigation, zoom, pixels and downloads | tested | `tests/test_review_ui.py`; `ScientificImageViewer.svelte` | Light/dark, keyboard, focus return, pan/zoom, mask/download checks retained |
| 7. Calibrated physical scaling and measurements | outstanding | Viewer explicitly reports pixel-only measurements | Calibration source, unit conversion, uncertainty/display and polygon measurement tests |
| 7. Revisioned bounding-box, polygon and mask editing | outstanding | Legacy Registry ROI editor reference | Coordinate transforms, revision conflict, audit and image-variant tests |
| 7. Frame context and generation comparison | outstanding | Required by UI standard §5 | Source/crop relationship and cross-generation correspondence tests |
| 8. Import visual workflow and scientific context | incomplete | Import source verification browser smoke | Bulk source discovery, context/telemetry/dataset associations and validation states |
| 8. Sticky multi-path Import selection | tested | `import/+page.svelte`, `ImportSelectionBasket.svelte`; microscopy browser scenario | Separate focus/selection, files/folders, range, directory/mode retention, authentication isolation and hidden-selection counts |
| 8. Mixed-source discovery and registration | tested | `tests/test_v2_source_registration.py`; response-loss and changed-source browser cases | Overlap/whole-directory sequence policy explicit; root/symlink/traversal safety, partial results and idempotent retry covered; durable jobs remain outstanding |
| 8. Export product configuration and transformations | incomplete | Geometry ZIP preview/download | Independent scope, fields, units, aggregation, format and validation choices |
| 8. Durable large exports | incomplete | Frozen mixed-generation geometry streams from spooled output; 10,440-ROI download passed | Durable artifact job, retry/cancel/restart, independent transformations/formats and browser memory acceptance remain |
| 9. Prototype limits replaced by batching/streaming | incomplete | Process browser selection cap is removed; durable population submissions page and apply backpressure; geometry selection products stream/spool | Generalized recipe execution, durable export jobs and measured million-asset/large-product recovery remain |
| 9. Large catalog/browser performance | outstanding | 240-ROI local fixture is characterization only | 10k+ fixture, production-like network/storage, memory and latency results against §10 targets |
| 10. Requirements tracker granularity | implemented | This table | Every feature has status, source, acceptance and scale gate |
| 10. PelagiaView parity matrix granularity | implemented | `docs/v2/ui-audit.md` inventory | Each legacy capability distinguishes replacement from outstanding work |

## Current milestone

Review opens at project-wide preferred Production observations. Gallery, Table,
Plot and Registry share scope, focused ROI and UUID selection. The scatter
renderer uses a bounded server sample and reports its matching count. The
Registry uses the same versioned observation and revision-checked human
annotation records as the inspector. It opens on images and exposes its
classification tools in a resizable tray. See the browser fixture and captures in
[the parity audit](ui-audit.md#running-app-acceptance).

The observation-selection milestone now has durable owner/project-scoped
membership, explicit sets, query-wide matching with requested exclusions,
annotation snapshots, paged reads and mixed-generation geometry products.
Review saves and reopens these populations across refresh. API tests cover
isolation, replay/conflict, label-predicate drift, pagination and development
authentication. The Chrome workflow passed at 240 and 10,440 ROIs while loading
only 50 gallery results. See [acceptance evidence](ui-audit.md#frozen-observation-selection-milestone).

Next: extend typed scopes to collections and processing profiles, add saved live
queries and asset selections, then connect processing, bulk annotation and
dataset revisions. These consumers must retain exact upstream identities and
their own durable execution semantics. The 16-asset processing limit and legacy
1,000-observation generation-product limit remain. The new frozen geometry path
uses bounded server reads and spooled output, but preparation is synchronous;
durable asynchronous exports, quotas, cleanup and failure/restart acceptance
remain required.

## Definition-of-done evidence to attach

- API contract diff and focused authorization/query/selection tests.
- Browser captures and interaction results for both themes and desktop/mobile.
- Representative scientific image attribution and fixture dimensions.
- Feature-parity updates in `ui-audit.md`, including unresolved limitations.
- Performance measurements against the §10 targets; never infer readiness from
  compilation or a small end-to-end demonstration.

## Account, administration, and project creation milestone — 2026-12-02

| Feature | Status | Evidence / contract | Remaining acceptance gate |
|---|---|---|---|
| Shared user badge and navigation | tested | Account menu in project shell, chooser and administration; Projects and New project preserve active scope until selection | Further account preferences |
| Display preferences | tested | Theme/inversion persist locally; modal Escape and focus return; source records unchanged | Additional display settings |
| Permission-aware administration entry | tested | Global admin, manager and viewer browser matrix; direct-route rejection; projectless administrator | Permission changes during a long-running session require identity refresh |
| System health snapshot | tested | Admin-only bounded/sanitized API; database, payload-store and worker/queue summaries; browser error/refresh recovery | Deployed payload-store failures and resource charts |
| Project listing and basic details | tested | Bounded active/inactive API pagination; browser description persistence; shared configurable tables | Activation/deactivation, storage usage/policy editing and re-encoding |
| People listing and project-account creation | tested | Scoped/global listing; new account creation and sign-in with reset password in browser | Inactive-account workflows, large-catalog paging characterization |
| Membership and password management | tested | Viewer/editor limits for managers, global-admin protection, explicit current higher roles, membership persistence and password reset | Account deactivation/deletion, global-admin promotion and audit UI |
| Advanced project creation | tested | Collapsed description/scientific JSON metadata and available deployment-allowed codecs, qualities, ROI threshold; invalid metadata rejection and atomic initial storage validation | Realistic scientific processing under each selected codec policy |

| Legacy custom per-project KV path | intentionally replaced | Shared SkerryKV service with project-scoped identities; no arbitrary local path form | Archive/restore and storage administration remain separate lifecycle work |

Focused evidence: `tests/test_administration_api.py` and the account,
administration, permissions and projectless scenarios in
`apps/web/e2e/review-visual.spec.ts`. Screenshots are retained locally in
`tmp/administration-visual/`; this milestone does not establish full legacy
administration parity or production readiness.

## Import source context milestone — 2026-12-02

| Feature | Status | Evidence / contract | Remaining acceptance gate |
|---|---|---|---|
| Shared single/batch source context | tested | Browser confirms collections, scan mode/geometry and polarity in both flows | Per-source overrides in mixed batches |
| Scientific context defaults | tested | UI Unspecified / API null; scan type and polarity are not inferred | Instrument-specific acquisition templates |
| Durable source context | tested | Dedicated asset collections and canonical metadata; frozen registration reply; no migration | Context revision/editing workflow after registration |
| Context-aware replay identity | tested | Backend legacy-default compatibility; browser response loss, changed context, restored exact retry and duplicate protection | Browser reload/restart recovery of working drafts |
| Recursive batch context | tested | One explicit context for all recursively discovered sources; sticky selection/context across modes | Large-ingestion jobs and per-source overrides |
| Display/source polarity independence | tested | Browser display inversion does not change registration polarity | Richer calibrated source inspection |
| Processing use of source metadata | tested | Extraction worker preserves metadata; preprocessing polarity regression tests | Full v2 extraction/background/flatfield parameter workflow remains incomplete |
| Generalized processing controls | incomplete | Registration records facts and schedules no corrections; correction parameters belong to Processing | Full production pipeline and Explorer parameter parity |

Evidence: `tests/test_v2_source_registration.py`, extraction metadata coverage in
`tests/test_workers.py`, polarity behavior in `tests/test_frames.py`, and the
source-context workflow in `apps/web/e2e/review-visual.spec.ts`. Light/dark and
narrow screenshots are retained under `tmp/import-context-visual/`. These checks
do not establish full ingestion/processing parity or realistic-scale readiness.

## Contextual scientific sidebar — 2026-12-02

The owner-provided [sidebar specification](sidebar-specification.md) governs
Browse → Scope → Filters/flexible content → persistent system/preferences footer.
The initial navigation-only and loaded-result-filter prototype is superseded.

| Feature | Status | Evidence / remaining gate |
|---|---|---|
| Shared resizable/collapsible rails | tested | All four scientific modes use WorkbenchPanes; desktop and mobile drawer interaction checks |
| Pinned shared footer | tested | One SidebarFooter; reuses layout queue polling; shared theme/inversion state; API status is not a deep storage-health claim |
| Process complete-population asset query | tested | Cursor pages, exact count and kind facets share a repeatable-read snapshot; off-page search and project isolation tests |
| Process population/production scope | tested | Server-backed project or Production-preferred subset; independent selection/focused metadata and client-scoped filters |
| Import source navigation/scope | tested | Configured filesystem roots and folder scope; source context editing remains in inspector, selection in tray |
| Review scientific query controls | tested | Existing server query, annotation filters, taxonomy and frozen scopes retained in shared structure |
| Export population scope | incomplete | Geometry/frozen-selection context shown; history explicitly bounded to fifty records; complete history filtering deferred |
| Administration section rail | tested | Desktop section navigation; authorization unchanged |
| Detailed project-wide job/status panels | incomplete | Footer has scoped queue totals and authorized status/workspace links; full project job inspection remains open |
| Additional entity adapters and hierarchies | outstanding | Frames, datasets, telemetry and further workflow adapters must activate shared query/renderers |
| Rich scientific scope/facets | incomplete | Collections/profiles, environmental/descriptive fields, standardized taxonomy counts and verified/model evidence remain open |
| All-mode scope/disclosure restoration | incomplete | Process filters, sticky source selection and existing renderer preferences persist; generalized mode/query/disclosure restoration still needs acceptance |

Evidence: `tests/test_v2_asset_query.py` and shared-rail browser coverage in
`apps/web/e2e/review-visual.spec.ts`; local screenshots in
`tmp/left-rail-visual/`. This milestone is a tested foundation, not acceptance of
the complete sidebar/entity/filter specification.

## Full-frame ingestion and source preparation — 2026-12-02

| Feature | Status | Contract / remaining gate |
|---|---|---|
| Required new v2 scan mode and polarity | tested | Preview permissive; new registration rejects missing scan mode/polarity and line-scan axis; exact legacy-default replay remains compatible |
| Tiling retirement for new inputs | tested | New defaults use full frames (`n_tile=1`); legacy config 4 is ignored for new defaults; explicit requests/stored jobs with `n_tile>1` reject clearly; historical tiled records remain readable |
| Fresh-video source preparation | tested | Hash guard/frozen options queue full-frame extract → resource-batched segment with preprocessing; durable retries, child-state aggregation and explicit refinement preview refresh; no automatic refinement/promotion |
| Complete-population refinement admission | tested | More than 1,000 candidates snapshot and publish atomically; per-input byte/manifest budgets and bounded decoded batches replace row cap; larger resource classes remain incomplete |
| Complete configurable processing | outstanding | Preset/schema revisions, Explorer parity, generalized pipeline versioning and promotion remain open |


### Refinement input codec boundary

Source preparation creates lossless Zstandard ROI/mask intermediates for the
versioned refinement input contract, retaining payloads for every candidate
regardless of the configured small/large ROI codec and payload-retention policy. Each candidate and segmentation result records
the intermediate policy version and the configured policy in provenance. Project
settings and historical candidates are not rewritten. Deployments that disable
Zstandard reject new preparation before queuing. This does not add arbitrary
codec support to refinement or establish full pipeline/preset parity.


### Full-frame preparation validation — 2026-12-02

The isolated PostgreSQL repository suite after bounded refinement execution,
including both live-browser fixture families, passed 1,088 tests with one
unavailable JPEG XS codec skip in 155.60 seconds. The final preparation-readiness
gate passed 26 focused refinement/API/preparation cases, and the preparation
browser flow passed again in 12.02 seconds. Earlier preparation/refinement/worker
regressions passed 68 tests; typed-payload verification passed two cases. The browser uses real extraction, segmentation
and refinement workers with an isolated three-frame AVI, and explicitly injects
only a labeled count-warning fixture to verify acknowledgement. Light/dark
screens and the 390-pixel drawer were inspected under `tmp/full-frame-visual/`.
Client/web checks, OpenAPI contract checks and the production build passed.
These results do not establish full scientific feature parity or production
readiness. Large exports, broader entity workspaces, Explorer and generalized
processing preset/stage versioning remain outstanding.


### Bounded refinement execution

The current independent identity algorithm processes normal batches of at most
128 candidates and a 16 MiB decoded-input target; a larger admissible input runs
alone, up to 64 MiB per ROI/mask pair. Encoded input admission is also per input,
not per generation. Frozen metadata remains bounded by the 16 MiB manifest
budget. Raw v1 output bytes are verified and staged per batch, retaining only
payload references, byte counts and scientific records before final publication.
The final lease-fenced transaction requires exactly one matching output for
every frozen input. Late staging failures, omitted outputs and stale leases
cannot expose a partial generation. Unreferenced staged-blob cleanup remains
outstanding. This batching relies on the frozen independent identity algorithm;
future algorithms with cross-candidate dependencies need separate validation.


V2-prepared assets cannot freeze a refinement generation while preparation
has active/pending work or a current-root failure. The readiness decision uses
the existing preparation planner in the same repeatable-read snapshot; completed
work unlocks refinement. Legacy candidate-only workflows remain compatible.


## Owner direction: recipe workers and uniform codec policies

[ADR 0003](decisions/0003-generalized-worker-and-codec-policy.md) records the
approved direction: generalized recipe workers reuse existing durable work-unit
machinery, retain bounded intermediates in memory between operations, and keep
stage provenance/persistence independent of worker boundaries. Default frames
and ROIs to JPG, binary masks to Zstandard; PNG image storage is a user choice.
JPG processing equivalence is an explicit application assumption. Retiring
size-dependent codecs, shared-format refinement, removal of forced lossless/raw
image policies, and the worker migration are **outstanding**, not implemented or
tested by this decision. Earlier prototype behavior above is superseded as a
design direction. Small codec/workflow checks precede further large-file runs;
scientific/storage policy changes require discussion with the owner.


## Shift-click range selection

Implemented and browser-tested single Shift-click additive range selection in
Import sources, Process assets, Review gallery/table and the shared Registry
list. Plain focus establishes the anchor; ranges follow displayed/sorted loaded
rows, include both endpoints, and preserve selections outside the range and
across mode changes. Missing/filtered anchors start at the target without
removing an existing selection. Existing Space/double-click and keyboard range
controls remain supported. Process retains its existing sixteen-asset basket
budget and rejects an over-capacity range explicitly without partial additions.

The live Review browser suite passed in 46.71 seconds, including the new
cross-workspace range scenario and prior sorting/keyboard/selection checks.
Web type checks and production build passed. Light Process and dark sorted
Review table captures were inspected under `tmp/shift-click-visual/`. These
checks cover existing selectable renderers; future entity/filmstrip/hierarchy
renderers must follow the same UI-standard rule. Nonselectable administrative
and export-history records gain no bulk actions from this change. Cross-page
ranges beyond loaded results remain distinct from server-side all-matching
scientific selections.


## Registered assets and scalable Process selection

| Capability | Status | Acceptance / remaining gate |
|---|---|---|
| Shared selection/table controls | implemented, tested | SelectionActions, range helpers and existing TableControls reused by scientific lists |
| Import registered-assets landing | implemented, tested | Server-paged search, configurable table, sticky Shift ranges, source-browse subview retained |
| Registration edits | implemented, tested | Collections editable, including legacy missing facts; complete source facts editable only before scientific work |
| Remove/archive/restore | implemented, tested | Pristine standalone registrations removed; historical/processed/referenced assets archived; audit/history retained; source files untouched |
| Archive scope | implemented, tested | Active/archived asset queries plus default Review/analysis scope; exact and frozen historical references remain readable |
| Process selection cardinality | implemented, tested | Removed browser 16-asset cap and persistence truncation; large explicit and matching scopes use durable population submissions |
| Frozen population planning | implemented, tested | Existing submission director freezes DB membership, pages child preparation/versioned runs, records blockers and supports cancellation/recovery |
| Population scale acceptance | incomplete | 33 explicit and 1,000 matching members tested; million-count UI uses a mock to check bounded request format, not throughput |
| Million-asset workload benchmark | outstanding | Requires resource measurements, storage/time estimates and owner check-in before a large run |

Internal page/job budgets remain resource controls, not user selection limits.
Compatibility small-run endpoints retain their bounded request contract. This
milestone does not complete codec-policy correction, generalized recipe workers,
Explorer, full entity parity, or large-export lifecycle work. Screenshots for
registered-asset light/dark/narrow views are retained in
`tmp/asset-management-visual/`; browser tests exercise isolated scientific data.


Final acceptance evidence: the broad isolated PostgreSQL run passed 1,100 tests
with one unavailable JPEG XS skip; its two Import navigation failures were
corrected and the complete Review browser fixture then passed in 52.94 seconds.
The final registered-asset Shift/sticky/edit/archive/restore and narrow-dialog
check passed again in 7.19 seconds. The population and existing incremental
submission suites passed 32 focused cases after adding backpressure: 80 frozen
members generated only 32 active jobs while workers were paused, then resumed
as capacity became available. Normal planning pages are at most 16 assets;
the 32-member in-flight window is independent of selection cardinality. Typed
web/client, contract and production-build checks passed. No million-asset
execution benchmark or generalized recipe-worker migration is claimed.

## Preset foundation and bounded Explorer — 2026-12-02

| Capability | Status | Acceptance / remaining gate |
|---|---|---|
| Project preset persistence | tested foundation | Named project containers, immutable numbered revisions, stable configuration hash, author/time and archive without history deletion |
| Concurrent preset editing | tested | Current revision advances under a row lock and compare-and-swap; one of two concurrent stale writers conflicts |
| Preset authorization and isolation | tested | Project readers can list/resolve; writers create/revise/archive; cross-project IDs are unavailable |
| Scientific parameter authority | tested | `/v2/preset-options` filters shared definitions to preprocessing, segmentation and ROI refinement; normalized stored revisions round-trip unchanged |
| Source compatibility | tested | Optional scan-mode/polarity constraints default to any; declared mismatches block production application. Explorer warns and preserves acquisition facts |
| Source/storage separation | tested | Scan mode, polarity, paths and collections remain source facts; project codecs are resolve-time read-only context and cannot be edited in the web preset |
| Versioned preset execution | outstanding | Apply is disabled; no legacy series or identity-refinement work is queued from a preset |
| Complete stage model | incomplete | Extraction, background generation, flat-field generation, classification and immutable correction/mask artifact binding remain explicitly unmodeled |
| Explorer source preview | implemented, focused tested | Any active registered image, sequence or video can supply a selected source frame directly, whether or not it has processed frames; preview writes no persisted frame records |
| Explorer preset editing | implemented, focused tested | Preset/revision selection and revision save use the authoritative schema with stale-request guards |
| Explorer algorithm preview | outstanding, intentionally disabled | The legacy threshold-only endpoint does not consume the complete preset snapshot; enable only with the production-equivalent parameter/execution path |
| Workbench shell cleanup | focused browser tested | Rails reach the bottom frame, the Process basket aligns with the center asset pane, account control uses initials, and duplicate source navigation/status strips are removed |

The Process automatic **Prepare source assets** and old identity **Build run**
controls are intentionally replaced by explicit preset and revision selection.
The disabled Apply state is an integrity boundary, not an incomplete button
wiring issue. See [ADR 0004](decisions/0004-processing-preset-revisions.md).

Current broad validation passed **1,109 tests** with one unavailable JPEG XS
skip in **158.68 seconds**, including the enabled Review/browser beta. API
contracts, client/web type checks and the production build passed. Three focused
browser scenarios exercised preset creation/revision selection, raw Explorer
preview and the shell cleanup and re-passed in **8.92 seconds** after the final
correction-control fix. These results do not establish a versioned production
executor, complete Explorer parity, realistic processing performance or
production readiness.

## Registered-source Explorer checkpoint — 2026-12-02

Explorer now selects an original frame from any active registered image, image
sequence or video without requiring processed frames or a preset. Source-frame
numbers are explicit and one-based in the UI; the request retains the exact
zero-based source index. Registered-asset search and cursor paging keep the
selected source available even when a later filter excludes it. Changing a
source or frame preserves unsaved preset parameter edits.

Focused source-preview tests passed **6 cases**. The real 480×320 microscopy
fixture browser flow passed in **8.02 seconds**, including an unprocessed video
frame, a registered still image, source-frame selection, zero derived-frame
writes, no browser frame-record fetch, persisted revision edits and actual
light 1440, dark 1280 and narrow 390 captures. The separate mocked
search/paging interaction passed in the same isolated fixture; it verifies UI
request/state handling, not image decoding. This focused evidence does not
extend the prior 1,109-test checkpoint or establish algorithm-preview or
production-execution readiness.

## Shared in-memory scientific execution — 2026-12-02

| Capability | Status | Evidence / remaining boundary |
|---|---|---|
| Scientific array contract | tested | `processing/memory_recipe.py` calls production functions; direct array/mask/measurement parity, source nonmutation and exact normalized settings are covered |
| Single-pass segmentation intermediates | tested | `SegmentFrameIntermediates` captures the exact threshold/augmented masks and candidates from production `segment_frame`; no threshold recomputation or intermediate codec round-trip |
| CPU ROI refinement | tested | Identity and heuristic v1/v2/v3 use production backends; array-backed residual candidates and production-identical storage-free measurements are covered |
| Auxiliary correction/model contract | tested core, incomplete Explorer | Core accepts explicit correction arrays, masks and backend inputs; current HTTP adapter rejects missing bindings before child execution |
| Registered-source preview adapter | tested | One authorized original image/video/sequence frame is decoded inside the child; source facts remain separate from processing settings |
| Process isolation and resource controls | tested foundation | Credential allowlist, bounded input/output, concurrency/admission, retained-array/candidate limits, wall/RSS guards and child cleanup; this is trusted-code isolation, not an OS security sandbox |
| Read-only scientific lifecycle | tested | PostgreSQL API snapshots cover frames, candidates, refinements, jobs and generations; injected blob clients fail on access and remain unused |
| Drafts and input identity | tested | Base revision and normalized draft hashes plus exact decoded-array hash; preview does not save a preset or publish products |
| Explorer stage inspection | focused browser tested | Actual heuristic-v2 results, stage views, ROI overlays using source origins, effective polarity, measurements, timings and draft preservation |
| Explicit and obsolete cancellation | tested | Cancel control, settings/source invalidation, aborted stale response protection and child capacity recovery |
| Cropped-frame refinement expansion | explicitly unsupported | Nonzero-origin crop plus frame expansion refuses execution; no silent change to requested refinement settings |
| Generalized durable worker adapter | outstanding | Memory execution is reusable; leases, fencing, checkpoint sinks, restart/recovery, queue migration and production preset application remain separate work |

[ADR 0005](decisions/0005-in-memory-scientific-execution.md) supersedes the
previous modeled-stage preview-disabled checkpoint. It does not establish full
Explorer parity or durable production readiness. A
[synthetic scaling check](benchmarks/in-memory-preview-2026-12-02.md) exercised
512²/1024²/2048² inputs with 16/64/256 actual heuristic-v2 refinements; dense
scientific workloads and full movies remain unmeasured.

Final validation for this checkpoint: the broad isolated run passed **1,132
checks** with one JPEG XS skip and one shared-fixture browser setup failure.
The Explorer test had tried to register a still already registered by an
Import scenario. Giving it a separate physical fixture source preserved the
same pixels and registration invariants; the complete combined Review browser
acceptance then passed in **49.03 seconds**. No production-code change was
needed for that fixture fix. Contracts, client/web type checks and build passed;
light/dark microscopy overlays and narrow layouts were inspected. The new real
PostgreSQL/API isolation and no-write tests also passed independently (2 tests).

## Explorer interaction review — 2026-12-02

The [capability review](explorer-capability-review.md) compares the original
Explorer with v2 and corrects the realtime acceptance classification. The
original automatically debounced threshold previews while other major actions
were explicit. V2 currently provides no automatic replacement preview after an
edit. Shared production functions and process isolation are valuable tested
foundations; they do not satisfy live option evaluation, ROI inspection or the
full original Explorer inventory. This review changed documentation only; no
processing behavior or scientific records were changed.

The earlier [design proposal](explorer-design-options.md) records alternatives
over configuration × analysis step. The owner-supplied
[Explorer goal](explorer-goal.md) and its
[implementation roadmap](explorer-implementation-plan.md) now define the target
and delivery gates, including the scientific-input axis; the later contextual navigation decision below supersedes the fifth-mode proposal.

## Explorer v2 roadmap inventory — 2026-12-02

This records the planning baseline. Existing manual preview tests remain valid
only for their recorded scope. At that baseline the application still had four
primary header modes and a manual Explorer route; the implementation checkpoint
below supersedes that runtime description. The phase gates below do not claim implementation.
Each work package in the linked roadmap must be tracked separately as it ships.

| ID / delivery slice | Status | Testable completion gate |
|---|---|---|
| EXP-1. Experiment foundation and truthful state | incomplete | Registered raw input, scoped state across mode changes, contextual Process/Presets launch/shared panes, exact Save/Reopen with CAS and project authorization; controls match execution, completed-zero and layer identities are correct |
| EXP-2. Live Develop and dependency reuse | incomplete | Automatic parameter feedback with real production functions, stable diagnostic context, source/upstream RAM reuse, latest-wins/cancellation and no preview scientific writes; manual preview is the tested foundation only |
| EXP-3. Configuration comparison | outstanding | Clone/lock/baseline and exact differences; A/B changes reuse unchanged operations without mutating A; linked views honor coordinates and coverage |
| EXP-4. ROI population comparison | outstanding | Independent complete population counts, paged galleries, source overlays, ROI image/mask inspection and linked distributions explain differences without index-based matching |
| EXP-5. Versioned correspondence | outstanding | One-to-one, split, merge, complex/ambiguous/unmatched fixtures; evidence and explicit denominators; inferred relationships never overwrite lineage or biological identity |
| EXP-6. Overview and frozen-sample evaluation | outstanding | Same frozen input membership/support closure across configurations, explicit resource-aware jobs, truthful aggregates, partial failure/retry/restart, and no automatic whole-matrix execution |
| EXP-7. ML scientific evaluation | outstanding | Exact Oracle/model/ontology bindings; model-only versus full-pipeline comparison, linked evidence and revisioned reference metrics with coverage and uncertainty |
| EXP-8. Retention and Process integration | outstanding | Explicit retained products survive cache expiry/archive lifecycle; exact saved preset reaches a real versioned Build Run over frozen targets; no implicit production publication/promotion |
| EXP-P. Shared production operation/worker track | incomplete | Existing leased/fenced work units execute the same array functions with read-once downstream flow and project-authoritative codecs; retry/cancel/checkpoint/publication preserve records |

The [roadmap](explorer-implementation-plan.md) contains granular work packages,
dependencies, component ownership boundaries, API decision checkpoints and the
validation ladder. Minimal saved definitions belong in EXP-1; EXP-8 completes
retained scientific products and operational integration. No new app behavior
or runtime performance was validated at this planning milestone.

## Explorer v2 foundation and live Develop checkpoint — 2026-12-02

This delivers the first implementation tranche of the
[roadmap](explorer-implementation-plan.md), with partial configuration and
population comparison. It does **not** complete EXP-1–EXP-8 or establish feature
parity. [ADR 0006](decisions/0006-explorer-session-runtime.md) documents the
worker-owned interim runtime and the separate persistence categories.

| Granular feature | Status | Evidence and remaining gate |
|---|---|---|
| Fifth primary mode and shared panes | tested foundation | Explorer uses `WorkbenchPanes`, shared rail/footer, center-aligned lower pane and embedded shared viewer; real-browser microscopy/video flow and light/dark/narrow captures. Advanced presentation completeness remains open. |
| Durable experiment definitions | tested | Migration `0050`, typed API/client, immutable revisions, actor-scoped replay, concurrent CAS and separate view state; exact presets may remain provenance after parameter edits. Full retention/archive lifecycle is outstanding. |
| Raw frame identity and explicit replay expectations | tested | Registered UUID/frame/checksum plus observed filesystem revision and decoded-array hash; same-size mutation, sequence reordering and expected-input mismatch tests. Decimal stat strings preserve >2^53 timestamps. Stat snapshots do not verify the registered whole-file checksum. |
| Authority-scoped working state | tested foundation | Captured authority/client/signal guards, latest-wins reopening and intent-bound retries; unit tests plus real mode return. During-flight project switching and adversarial browser timing require wider acceptance. |
| Manual exact sample membership | tested foundation | Video frame and microscopy still saved/reopened as ordered distinct references; explicit add/focus/move/remove. Seeded/stratified samplers and dedicated scalable sample resources remain outstanding. |
| Explicit stage enablement and parameter fidelity | tested foundation | Nullable/false/missing validation, stage applicability and method-specific controls; inactive settings remain preserved. Complete correction/model/extraction schema and bindings remain open. |
| Live input feedback and last-good evidence | tested foundation | Input-driven debounce, source/upstream reuse, stable diagnostic stage, cancel/error stale evidence, exact recorded settings/compatibility; real API/browser flow. Cost-adaptive execution policy and full scientific diagnostics remain incomplete. |
| RAM operation reuse | tested | Source/preprocessing/segmentation/refinement keys, mutable-array isolation, deepest-chain retention during upstream views, hard-cancel/error rehydration. Only one coherent chain per worker; cross-process reuse and concurrent-key coalescing remain outstanding. |
| Resource safeguards and candidate cap removal | tested foundation | No 500-candidate truncation; complete population or explicit byte/deadline/RSS refusal; bounded resident sessions and cache bookkeeping. Synthetic 512²/16 → 2048²/256 characterization is linked below; realistic dense/concurrent workloads remain unverified. |
| Configuration baseline, clone, lock and differences | tested foundation | Independent configuration snapshots and explicit edit target; browser locks A, edits B and inspects deltas. Parameter/stage revert, richer management and revision-history UI remain incomplete. |
| Develop / Compare / Overview shared state | incomplete | Independent comparison panes and focused-input cached status overview are implemented; changing presentation does not launch a matrix. Linked comparison viewports, swipe/flicker/difference products and sample aggregates remain outstanding. |
| Candidate/refined ROI image and mask inspection | tested foundation | Paged DOM over complete response populations and shared modal viewer with source-relative bounds, mask, navigation and focus return. Server-paged artifacts, rich selection, populations/plots and cross-configuration relationships remain incomplete. |
| Viewer accepted pixel/metadata coherence | tested | Same-token display controls remain independent; pending/failed new artifacts retain old pixel origin/calibration/geometry; source-relative SVG/export bounds share origin conversion. Focused viewer browser regression retained. |
| Preview, Save Experiment and Save Preset separation | tested | Browser creates/appends/reopens an experiment and separately saves a preset revision; preview API tests assert zero frame/detection/generation/job/blob writes. Save-as-new preset and wider library workflows require further acceptance. |
| Scientific ROI correspondence | outstanding | No index-based identity inference. One-to-one/split/merge/ambiguous/unmatched analyses and versioned comparison metrics remain EXP-5. |
| Durable sample evaluation and aggregate Overview | outstanding | No evaluation job is launched by the matrix. Frozen evaluation intents, resource-aware batches, cancellation/restart/partial results remain EXP-6. |
| Correction/mask artifact and Oracle bindings | outstanding in HTTP adapter | Numerical array contract supports explicitly supplied dependencies; current Explorer HTTP adapter refuses missing bindings. No deployment-default substitution or GPU dependency was introduced. |
| Retained products / archive / real Process handoff | outstanding | Saving a definition does not retain arrays or queue production. EXP-8 and generalized production execution remain required before enabling an operational handoff. |

Focused evidence is in `tests/test_explorer_experiments.py`,
`test_memory_recipe.py`, `test_explorer_processing_preview.py`,
`test_explorer_processing_preview_api.py`, `test_source_explorer_preview.py`,
`test_preset_parameter_fidelity.py`, `test_processing_presets.py`, and the
Explorer/session/intent/viewer Playwright scenarios. The
[synthetic session characterization](benchmarks/explorer-session-reuse-2026-12-02.md)
records exact dimensions, populations, timings, response bytes, RSS and limits.
Current validation results and visual observations are recorded in
[the parity audit](ui-audit.md). These tests do not imply scientific accuracy,
realistic-scale performance or production readiness.


## Contextual Explorer simplification — 2026-12-02

The owner superseded the initial fifth-mode navigation proposal: Explorer is a
contextual workbench within Process/Presets, retaining its addressable route and
saved experiment state. The archived goal remains unchanged as a source record.

| Feature | State | Acceptance boundary |
|---|---|---|
| Four primary modes with contextual Explorer | tested foundation | No header Explorer item; launch from Process/Presets and return without losing experiment state |
| Automatic preview scheduling | tested foundation | No live-update/timing/pause controls; debounced latest-wins preview remains internal; explicit retry and cancellation retained |
| Compact configuration/stage/source layout | tested foundation | Reduce full-width toolbar bands and keep image visible; shared parameter editor retained rather than redesigned |
| Explorer applicability warnings | tested backend | Declared scan/polarity mismatches and missing scan context warn; actual source facts, project authorization and required numerical inputs remain authoritative; production stays strict |
| Correction min/max guidance | tested foundation | Valid entered limits do not display a missing-value warning; true invalid limits remain errors |
| Reusable memory recipe | tested core, incomplete production adoption | Array-to-array preprocessing, segmentation and CPU refinement support upstream reuse; durable workers still need recipe/artifact adapters, leases/checkpoints/retries and publication |

The HTTP adapter still cannot bind correction/mask/Oracle artifacts. Warn-only
compatibility does not supply those missing numerical inputs or create an
implicit scientific support population.


Contextual checkpoint acceptance: the combined isolated real-API browser suite
passed 26 scenarios with one historical baseline capture skipped (39.8 seconds;
41.93 seconds including the fixture). After rail/viewport corrections, targeted
Explorer/source-paging/validation acceptance passed three scenarios (13.9
seconds); the final 390-pixel product/inspector bounds and rail-button bounds
recheck passed the complete Explorer scenario (13.6 seconds). Light 1440×900,
dark 1280×800 and dark 390×820 captures were inspected. These checks exercise
microscopy stills and a tiny video, not realistic production-scale workloads.
The focused backend preset/API, memory/runtime and parameter-fidelity tests
passed; shared client contract/type checks and web checks passed. Full generalized
worker adoption, correction-artifact binding and the remaining Explorer roadmap
are still open.

The final web production build passed after the help-text clarification.

## Durable array I/O and compatibility migration — 2026-12-02

[ADR 0007](decisions/0007-durable-array-io-and-compatibility.md) records the
implemented boundary and its remaining integration gates. No existing project
or scientific payload was rewritten during development.

| Granular feature | State | Acceptance evidence / remaining boundary |
|---|---|---|
| Shared preprocessing operation | tested | Loaded-array kernel; old lazy-file entry point delegates; original inputs are preserved |
| Shared segmentation operation | tested | Codec-free array candidates/intermediates; API/CLI/worker compatibility wrapper delegates to the same kernel then serializes |
| Refinement I/O retirement | tested foundation | Legacy decoder/result-serialization names delegate to `detection_io`; numerical algorithms remain shared; frozen identity inputs use bounded common array reads |
| Typed array descriptors and codec boundary | tested | Encoded hash, dtype/shape/size validation, zstd and PNG/JPEG admission, failed-write/readback verification and lossless masks. JXL/JXS require installed codecs and trusted owned metadata |
| Frozen project storage policy | tested | JPG frame/ROI defaults and zstd masks; explicit project/API policy frozen at planning; later setting edits do not change execution or retry; existing custom tiers remain compatible |
| Owned source and correction bindings | tested foundation | Frame/run/project IDs, exact bytes and context, explicit selected background/profile; inactive artifacts do not affect No correction; mask/Oracle binding schemas remain open |
| Durable scientific frame work units | tested | Migration 0051; immutable checkpoint and complete product set, deterministic UUIDs, lease/control fencing, source revalidation and exact-replay conflicts |
| Actual queue execution | tested foundation | Existing Worker/SEGMENT registration consumes frozen `memory_recipe_units`; one source read during execution and no codec-mediated transitions; no second job system |
| Retry, failure and cancellation | tested | Completed units skip source/CPU/blob work; failed writes publish nothing; cancellation after blob staging cannot publish a partial checkpoint. Resume within an individual scientific stage remains open |
| Scientific product metadata | tested foundation | Full frozen manifest, source/correction provenance, crop origins including zero, measurements and refinement metadata; separate output/seed identities. Full observation/profile publication remains open |
| Legacy input migration | tested foundation | Explicit scoped typed backfill, bounded decode, source CAS and conflict refusal; source bytes unchanged; ambiguous metadata and missing acquisition facts are not inferred |
| Retained blob reference protection | tested | Product/checkpoint source and selected correction references survive live-frame pointer replacement/exclusion in cleanup reference counts |
| Complete production replacement | incomplete | Shared numerical code and a real fused durable frame path exist; preset-driven Build Run, extraction/background/classification recipes, full observation promotion, archive packaging and realistic-scale operation still require integration |

The old public names remain compatibility adapters for existing callers and
historical jobs. Their continued availability does not indicate a separate
numerical implementation. The new generic product records do not silently
replace preferred generations or human annotation history.

Durable-I/O validation: the isolated broad backend check passed **1,205 tests**
with four skips and two existing deprecation warnings in **104.02 seconds**.
Subsequent final durability/geometry/correction and worker cancellation checks
passed **49 tests**; the additional retained-job lifecycle matrix passed **19**
(overlapping focused sets, not additive counts). Lossless PNG comparisons cover
owned mean backgrounds, flatfield profiles on area/line scans and nominal
background fitting for a partial source. The real-API Explorer/Review/shared
viewer/source-paging smoke passed **four browser scenarios** in **17.7 seconds**
(20.15 seconds including its fixture). Generated API contracts and whitespace
checks passed. These checks use small scientific fixtures; no large source movie
or production-scale workload was launched.


## Explorer correction workflow and display preferences — 2026-12-03

This checkpoint supersedes the earlier HTTP correction-binding gap. The old
message about an explicitly bound artifact meant that selecting an operation
and its numeric limits did not supply the actual scientific correction array.

| Granular feature | State | Acceptance / remaining boundary |
|---|---|---|
| Explicit correction support selection | implemented, tested | GUI chooses current registered frame or ordered manual sample; flatfield direction must be chosen explicitly; no implicit calibration population |
| Shared correction generation | implemented, tested | Streaming RAM arithmetic mean background/profile uses ingestion finalizers; geometry/dtype, source expectations and project access checked |
| Correction provenance and reuse | implemented, tested | Exact support identities and artifact hash; target dtype/geometry in cache key; correction arrays and accumulators included in resource accounting |
| Save/reopen corrected experiment | implemented, tested | Same preview DTO round-trips through durable experiment definition; correction mode change invalidates old binding; None remains saveable |
| Preset correction binding lifecycle | incomplete | Save Preset stores processing settings; experiment support references are separate; production calibration recipes and durable artifact selection remain open |
| Independent Explorer presentation | implemented, tested | Pelagia Explorer branding, back to presets, account menu; no project selector, mode navigation or bottom application status bar; actual project authorization preserved |
| Sidebar display settings | intentionally replaced, tested | Theme and display inversion appear only in account Preferences; pinned scientific status remains |
| Text size | implemented, tested | Small/Medium/Large local preference, 14/16/18px root scale, reload and mode persistence; scientific coordinates remain pixel based |
| Full Explorer goal and workload acceptance | outstanding | Linked comparison/correspondence, sample evaluation, ML/Oracle bindings, retained products and complete Process handoff; realistic large-source throughput is not established by these fixtures |

Scientific regression validation: **1,217 backend tests passed**, four skipped,
with two existing deprecation warnings, in 170.12 seconds. The targeted ingestion,
segmentation, memory-recipe and preview set passed **72** tests; isolated
correction API/experiment checks passed **11** (overlapping sets). Client types,
generated contracts and Svelte diagnostics passed. Browser and visual evidence
for this checkpoint is recorded in the matching UI audit entry.

Final acceptance: **11 Playwright checks passed** in 21.8 seconds (25.15
seconds including the isolated fixture): five browser scenarios covering
correction/save/reopen, no-correction Explorer, shared viewer coordinates, shared
rails and display preferences, plus six experiment/session helper checks.
Inspected the microscopy captures at 1440×900 light, 1280×800 dark and 390×820
dark; image content remains central, the header omits project/global status,
and the narrow layout has no full-page horizontal overflow. A prior repeat
was interrupted by local PostgreSQL entering recovery; the fresh isolated
rerun passed after the server accepted connections again. Final web build,
Svelte diagnostics (zero errors/warnings), API client types, generated contracts
and whitespace checks passed. These are fixture-scale acceptance results.


## Centered Explorer correction windows — 2026-12-03

This checkpoint replaces the preceding manual correction-support prototype
following owner clarification. Correction support is a window around the
focused frame, independent of the comparison sample.

| Feature | State | Acceptance / boundary |
|---|---|---|
| Single correction-window control | implemented, tested | Positive integer; 1=current; 3=previous/current/next; invalid edits block preview without mutating the last valid setting |
| Frame-relative correction population | implemented, tested | Focus changes recalculate the window on the same registered source; boundaries clip without shifting; even widths use ingestion's right bias |
| Pixel background and line intensity | implemented, tested | Same ingestion mean finalizers and production flatfield axis; actual member hashes/bounds recorded; one video capture streams neighbors |
| Preset and experiment persistence | implemented, tested | `preprocessing.correction_window_size` survives Save Preset; experiments save `{method, window_size}` without stale expanded refs |
| Manual correction-source controls | intentionally replaced | No current-frame/sample buttons or axis selector in new GUI; old explicit definitions remain readable for compatibility until explicitly replaced |
| Actionable validation failures | implemented, tested | Shared client renders FastAPI field paths/messages; Develop shows the error above the image rather than only below the parameter rail |
| Running dev API | refreshed, verified | The reported 422 came from an older live API whose request schema forbade `correction_input`; API-only refresh preserves its environment, stores, workers and database, and the live schema now advertises windows |
| Representative frame size | tested at 2048×2048 | Five-frame MJPEG fixture; background and flatfield windows, frame navigation, save/reopen and preset persistence. A full 1,014-frame scientific source and large correction windows remain unbenchmarked |

Focused integrated backend acceptance passed **77 tests** with one existing
Starlette/httpx warning. The scientific checks include direct numerical 2048
flatfield comparison, video-edge membership, source decode/window tests, preset
normalization/validation, experiment replay and legacy compatibility. See the
UI audit for browser evidence. The broad backend count from the preceding
checkpoint is historical evidence, not a claim that it was rerun here.

Final browser acceptance passed **six Playwright checks** in 23.1 seconds
(26.56 seconds with isolated API/database setup): the 2048 video/window GUI
workflow, existing Explorer save/reopen/stale/cancellation workflow, shared image
coordinate test, display-preference persistence and two API-error checks. Final
web diagnostics report zero errors/warnings; client type and generated-contract
checks passed. The dev API has been refreshed to serve the current code.


## Fixed-width windows and segmentation layer workbench — 2026-12-03

This milestone supersedes the clipped-window policy above. Window width now
stays constant by shifting at source edges. Its interior retains the recorded
centering convention. A source shorter than the requested width returns an
explicit error instead of repeating frames or silently shortening the window.

| Feature | State | Acceptance / remaining boundary |
|---|---|---|
| Constant-count correction support | implemented, tested | Width5 at first/last source edges uses first/last five frames; interior stays centered; insufficient source count is rejected |
| Binary threshold display | implemented, tested | Exact threshold mask, no bounding boxes or colored mask on this view |
| Transparent red threshold overlay | implemented, tested | Accepted preprocessed pixels plus threshold mask; actual overlay foreground is RGB 255/0/0 with transparent background and display opacity 0.42; scientific arrays unchanged |
| Frame segmentation with boxes | implemented, tested | Complete candidate geometry on the preprocessed frame; crop origin offsets tested independently of display scale |
| Shared frame presentation bundle | implemented, tested | Three scientific stage images plus geometry, without per-ROI crop PNG work; display switching sends no processing request, including while a matching request is pending |
| Empty default augmentation stack | implemented, tested | New presets/configurations contain no inherited deployment morphology |
| Ordered augmentation editor | implemented, tested | Add/remove/move/enable/disable; duplicate operations retain independent stable IDs/settings; only selected operation parameters appear in its popover |
| Shared preset and Explorer settings | implemented, tested | Capability-driven reusable editor; nested invalid/hidden/disabled layer parameters block preview/save; presets and experiments preserve the exact ordered recipe |
| Shared numerical augmentation | implemented, tested | Production segmentation and in-memory execution call the same implementation; direct API/queue accept layers and reject mixed legacy/layer inputs |
| Legacy compatibility | implemented, tested | Deterministic layer translation preserves legacy order/duplicates/parameters/flags and pixel results; no historical revision rewrites |
| Full source/workbench acceptance | outstanding | Fixture coverage includes a five-frame 2048×2048 movie and cropped microscopy; long-movie/large-stack performance and complete Explorer/production handoff remain separate gates |

The broad backend suite passed **1,227 tests**, four skipped, with two existing
deprecation warnings, in 178.84 seconds. Focused direct API, segmentation/memory/
preset and queue suites also passed (overlapping, not additive). **14 Playwright
checks** passed in 32.5 seconds; review then identified and fixed duplicate work
when changing a display mode while a request was pending. The two affected
Explorer browser scenarios passed again after that guard. UI audit records the
final stack-save and screenshot evidence. Build, Svelte, client and generated
contract checks passed. The dev API was refreshed with its original environment;
the database, stores and workers were preserved.

The final GUI persistence repeat also passed after adding an explicit Save Preset
round-trip assertion and explicit operation choice before Add: one
segmentation-stack scenario in 12.0 seconds (15.43 seconds including the
isolated fixture). This includes the held-request
guard, pixel checks, crop alignment, duplicate-layer editing and both save
paths. Final dev API readiness verified the new segmentation frame contract.


## Acquisition-polarity correction and legacy pipeline verification — 2026-12-03

This supersedes the earlier no-correction diagnostic interpretation. A manual
threshold around 100 must be evaluated after the intended field correction and
inversion. Raising a threshold ceiling is not a substitute for those stages.

| Feature / finding | State | Evidence / limit |
|---|---|---|
| Legacy processing order | verified, unchanged | Ingestion → background/flatfield correction → conditional inversion → threshold → augmentation → ROI assembly; parity test checks stored-profile vs RAM artifact path |
| Root cause of AVI divergence | identified, corrected in active data | Registered foreground `bright` disabled the inversion historically enabled by configuration; known light-field must be foreground `dark` |
| Active AVI acquisition facts | corrected, verified | User confirmed all are light-field, line_scan/y. 25 pristine registrations updated with revision/audit; 26 active AVIs verified correct; no source bytes or jobs changed |
| Processed registration correction | implemented, tested | Atomic checksum/stat-verified successor plus predecessor archive, bidirectional lineage and idempotency. The first AVI's 1,013 historical frames remain under the old UUID |
| Scientific history lifecycle | implemented, tested | Superseded predecessors cannot Restore; successor lineage cannot hard-delete; archived table opens inspection so available actions reflect detail permissions |
| Polarity terminology | intentionally clarified, tested | Light-field/light background/invert and dark-field/dark background/keep labels; persisted foreground enum remains compatible |
| Explorer normalization guidance | implemented, tested | Known acquisition facts determine inversion; a read-only normalization statement replaces the ineffective fallback checkbox for the focused source |
| Binary mask display | corrected, tested | Account inversion changes intensity display only; binary threshold, augmented and refined masks retain white foreground |
| Scientific augmentation parity | tested | Complementary light/dark acquisition fixtures produce identical normalized arrays/masks/candidates; active dilation expands foreground, empty/disabled layers are inert |
| Real camera acceptance | tested on one 2048×2048 frame | Flatfield window 1, min 25/max 255, inversion then manual 100: 30,430 threshold foreground pixels; 3×3 dilation gives 71,929. No durable processing products/jobs were created |
| Otsu default policy | implemented, tested, separate from polarity | Approved new-v2-preset omitted ceiling 255; manual threshold remains 100. Explicit old ceilings, saved settings and deployment defaults remain unchanged |
| Full dataset/biological validation | outstanding | One real frame and bounded window diagnostics are not a full-AVI throughput, detection-recall or production-readiness claim |

The original and new raw-frame flatfield profiles were numerically identical.
Stored-JPG versus raw-source decoded pixels introduced 0.1472% threshold-mask
disagreement in the comparison; this was not a changed processing order.
Validation: broad backend **1,238 passed**, four skipped, two existing warnings
in 125.68 seconds; focused preset/memory/segmentation checks passed after restoring
the separately approved new-preset ceiling. Five real-API GUI scenarios passed
in 25.4 seconds for correction, mask display, archive/restore, prior Explorer and
Preferences; a final repeat additionally checks the normalization statement.
These focused sets overlap and are not additive.

Final affected-GUI acceptance passed **five scenarios** in 25.2 seconds
(28.24 seconds including isolated setup), including read-only normalization
guidance, binary-mask display inversion, context correction and ordinary
archive/restore. Final build, Svelte diagnostics (zero errors/warnings), client
types, generated contracts and whitespace checks passed. The running dev API
was refreshed with the audited correction/history guards; all 26 active AVI
contexts were rechecked after the data repair.

### Explorer draft recovery and dual outlines — 2026-12-03

| Feature | State | Acceptance evidence / limit |
|---|---|---|
| Detection versus padded crop outlines | implemented, tested | Solid red detection and solid dark yellow recorded crop rectangles; both respect crop origin, sizes and edge clipping. Detection layer draws above crop layer; compact legend |
| Stale mixed-schema browser drafts | corrected, tested | Restore-boundary migration strips obsolete flat fields when an explicit layer array exists; empty arrays stay empty. Reload GUI regression submits the exact explicit stack successfully |
| Complete legacy-only augmentation snapshots | implemented, unit tested | Deterministic ordered conversion preserves duplicates, enabled state and parameters; no mutation of original data. Incomplete/malformed recipes remain subject to validation |
| Backend mixed-schema guard | preserved, tested | Canonical normalized settings round-trip; new ambiguous API submissions remain rejected |
| Source-binding mismatch recovery | implemented, tested | Inline refresh action, preview disabled until source verified; explicit read replaces focused binding only on success |
| Refresh failure and scientific records | tested | Simulated failed source read retains prior binding; retry resumes segmentation; saved sample identity remains unchanged |
| Full legacy record inventory / scale | outstanding | This milestone tests targeted session and source cases, not every historical experiment or long-movie throughput |

Acceptance: two live-API Explorer GUI scenarios passed in 26.3 seconds, plus the
shared viewer accepted-pixel/overlay regression. Screenshots inspected at
1440×900 light, 1280×800 dark and 390×820 narrow with representative microscopy.
Nine client unit cases and ten backend preset tests passed. No algorithm order,
threshold, acquisition fact, source file or stored experiment revision changed
in this milestone.

### ROI refinement change overlays and lineage — 2026-12-03

| Feature | State | Acceptance / limit |
|---|---|---|
| Single-image ROI gallery | implemented, browser tested | Candidate/refined crops use one composited image, replacing image-plus-mask pairs. Refinement defaults to its ROI gallery |
| Added/removed pixels | implemented, API and browser tested | Crop-aligned primary candidate versus refined mask; added green, removed red, retained/background transparent. Exact pixel counts and baseline kind accompany the PNG |
| Display-only ROI modes | implemented, browser tested | Changes, candidate mask, refined mask, image only; switching reuses accepted data without a processing POST |
| Shared detailed viewer | implemented, browser tested | Preserves exact RGBA overlay bytes, source coordinates and change context; intensity inversion does not recolor the overlay. RGBA overlay download is distinct from binary masking |
| Recorded splits | implemented, production-function tested | Residual discovery emits parent/child identities that survive preview serialization and appear on tiles/in inspection |
| Recorded merge reconciliation | implemented, production-function tested | Overlap reconciliation emits exact consumed candidate IDs; UI distinguishes consumption from an inferred mask union |
| Component evidence | implemented, tested | Within-ROI counts are labeled separately from lineage; unchanged single-component counts are omitted from compact tiles |
| Missing/synthetic/consumed accounting | implemented, tested | Original candidates are accounted for as returned or recorded consumed, with unresolved IDs exposed explicitly; duplicate identity or invalid crop support raises |
| Bounded rendition fallback | implemented, tested | Base ROI receives response budget first; unavailable optional overlays keep explicit reasons and do not discard geometry/lineage |
| Public API / client contract | implemented, tested | Typed response models preserve new fields across HTTP; regenerated OpenAPI and TypeScript contracts |
| Cross-configuration ROI correspondence / full movie scale | outstanding | This milestone compares refinement against its own primary candidate. It does not establish correspondence between unrelated configurations, biological recall or full-AVI throughput |

Scientific validation: 42 processing/preview tests and seven HTTP API tests
passed. Production-generated residual splits and overlap consumption are tested
with small deterministic masks. Browser acceptance uses real heuristic output
from representative microscopy imagery; synthetic relationship metadata is
injected separately to exercise every visible lineage label. No acquisition
facts, source files or stored scientific revisions were rewritten.

Final acceptance: three Explorer GUI scenarios passed in 31.0 seconds (34.47
seconds including isolated setup), plus the shared viewer refresh/coordinate
browser regression. Light/dark/narrow screenshots were inspected. Svelte check
reported zero errors/warnings; web build, API-client types, generated-contract
verification and whitespace checks passed. The dev API was refreshed and its
public response schema verified to include the new overlay/relationship fields.

### Name and lock finished Explorer presets — 2026-12-03

| Capability | State | Evidence / scope |
|---|---|---|
| Visible preset completion action | implemented, browser tested | Save preset… below configurations opens a named-preset dialog without requiring the inspector |
| Named server recipe | implemented, browser tested | Creates a new named immutable preset revision from the captured settings/compatibility; available in the Process preset library |
| Lock after successful save | implemented, browser tested | Default checked; locks and renames the matching configuration only after HTTP success. Cancel/failure preserve draft and lock state |
| Editable continuation | implemented, browser tested | Clone preserves the locked reference and opens an editable copy; existing explicit unlock remains available |
| Revision history | preserved | Existing Save preset revision action appends to the original preset; new named save makes an explicit copy |
| Lock scope | intentionally defined | Configuration lock is stored in session / saved experiment definitions; server preset revisions are independently immutable. No new permission or global preset-lock schema was introduced |
| Save races | guarded | Duplicate submits blocked, pending dialog cannot dismiss, captured configuration checked before applying a returned revision |

Light desktop and dark narrow dialog screenshots inspected. No scientific
algorithm or acquisition/storage setting changed in this milestone.

Validation: four affected Explorer GUI scenarios passed in 38.8 seconds; the
final naming/locking scenario passed again in 6.8 seconds with keyboard focus
and preselected name checks. Final Svelte diagnostics reported zero errors and
warnings; production build and whitespace checks passed. These overlapping GUI
runs are not additive feature coverage.

### Rerun non-active and locked Explorer comparisons — 2026-12-03

| Feature | State | Acceptance / scope |
|---|---|---|
| Per-panel preview / retry | implemented, browser tested | Runs locked/non-active baseline using its own settings without changing active configuration or lock |
| Preview compared | implemented, browser tested | Explicit sequential execution over checked configurations using the existing single RAM worker/session |
| Target-specific validation | corrected, reviewed | Stage/correction/settings checks use the requested configuration; incomplete active numeric controls do not block a different valid configuration |
| Current-data comparison | tested | Changing registered source then previewing compared recipes produces both exact-source results with distinct manual thresholds |
| Scoped errors / cancellation | tested | Failure appears only on requested panel; cancel addresses actual running baseline and prevents the queued copy from starting |
| Auto scheduling / late replies | guarded, reviewed and regression tested | Pending/result/failure/cancel lifecycle is not an automatic scheduling dependency; exact current identities/version retire obsolete replies |
| Responsive comparison viewport | visually inspected | Light 1440×900, dark 1280×800 and narrow 390×820; narrow panels stack within a scrolling comparison region |
| Broader comparison workbench | incomplete | Cross-configuration ROI correspondence, a full sample-by-stage matrix, linked transforms and realistic large comparison experiments remain outstanding |

The focused real-API comparison scenario passed in 9.1 seconds. It verifies
per-configuration thresholds, source switching, retained locks/active choice,
sequential refresh, isolated failures, cancellation and absence of auto retry.
No backend processing algorithm, source record or saved preset was changed.

Final regression acceptance: five affected Explorer GUI scenarios passed in
39.6 seconds (43.19 seconds including isolated setup). Svelte diagnostics had
zero errors/warnings; production build and whitespace checks passed. Screenshots
were inspected in light/dark and narrow layouts.

### Automatic Explorer comparison updates — 2026-12-03

| Feature | State | Acceptance / scope |
|---|---|---|
| Manual preview controls | intentionally replaced | Preview now and Preview compared removed in every Explorer view; Retry appears only after failure/cancellation |
| Automatic compared recipes | implemented, browser acceptance below | All checked configurations, including locked/non-active references, update for current source/stage/product/settings |
| Incremental bounded execution | implemented, reviewed | Debounced sequential queue reuses current results; changing only B does not recompute current A |
| Scientific identity reconciliation | preserved | Queue rereads exact latest desired identities, aborts obsolete work and rejects stale replies |
| Failure / eviction loops | guarded | Failed/cancelled identities stay suppressed until Retry or changed context; completed-but-evicted results do not endlessly cycle through the same view |
| Cancellation recovery | implemented | Cancel retires current and queued work with scoped notices; Retry resumes still-needed cancelled configurations; single request failures retry independently |
| Source bindings / saved records | preserved | Changed saved source bindings still require explicit refresh; automatic previews do not alter preset settings, locks or scientific records |
| Full sample matrix / scale | outstanding | Focused-frame automatic updates do not establish complete matrix evaluation, correspondence or full-movie performance |

The current automatic-update milestone supersedes the manual preview actions
documented in the preceding comparison milestone. This changes preview
orchestration and presentation, not the scientific processing algorithms.

Final acceptance: six affected Explorer GUI scenarios passed in 53.6 seconds
(58.17 seconds including isolated setup). This includes automatic locked
comparison refresh, unchanged-A reuse after editing B, failure isolation, cancelled
queue recovery via Retry, and the prior scientific workflows with no manual start
buttons. Svelte check reported zero errors/warnings; web build and whitespace
checks passed. Updated light/dark/narrow screenshots were visually inspected.

### Explorer preset navigation and linked frame viewports — 2026-12-03

This milestone supersedes the Overview, Inspector, experiment/sample controls,
rename dialogs and separate save dialog in preceding Explorer checkpoints.
Existing backend scientific records and compatibility APIs remain intact.

| Feature | State | Acceptance / scope |
|---|---|---|
| Full-frame scientific navigation | implemented, tested | Shared viewer supports wheel zoom, drag pan, Fit and 1:1 in Develop and Compare |
| Linked comparison viewport | implemented, tested | Exact source-coordinate rectangle shared between full-frame panes; unequal crop origins/aspects and resize preserve alignment with uniform scaling/letterboxing |
| Original frame appearance | implemented, tested | Source frames ignore account inversion in both Develop and Compare; derived intensity display retains preference, masks retain scientific color semantics |
| Unified preset interaction | implemented, browser tested | Inline name/select field; active-row Save preset, Lock/Unlock, Clone and Remove; named server preset picker replaces ID entry |
| Immutable server save binding | implemented, reviewed, browser tested | New name creates a copy; unchanged name appends with expected-revision concurrency guard; successful response binds exact normalized settings/revision before locking |
| Source picker | implemented, browser tested | Always expanded in the control rail, with asset pagination and frame navigation; search intentionally removed |
| Duplicated controls | intentionally replaced | Develop/Compare remain; Overview, separate Inspector, experiment/sample UI and Preview state panels removed; source picker appears only once |
| Scientific records | preserved | No source bytes, processing algorithms, stored experiments, existing preset revisions or production jobs rewritten |
| Broader scientific comparison | outstanding | ROI correspondence across configurations, multi-frame evaluation and realistic full-movie throughput are not established by this focused-frame work |

Dedicated viewer acceptance: three browser tests passed, covering accepted
pixel/metadata stability, exact linked bounds for unequal crops/panes and resize,
and standalone Review-style viewer behavior. Integrated workflow and final
visual acceptance are recorded below after completion.

Final acceptance: eight distinct integrated browser workflows passed across
focused runs. Seven passed in the main run (53.5 s); the corrected Source
Compare test and the extended preset-save test passed together (13.4 s), and
the 2048-pixel video/window workflow passed again (8.9 s) after screenshot
paint settling. Overlapping repeats are not additional feature coverage.
Coverage includes original-frame inversion exclusion, linked pointer zoom/pan,
locked-reference automatic updates, cancellation/retry, source pagination,
inline naming, failed saves, same-name immutable revision append, renamed-copy
save, ROI change overlays and augmentation. No test source registrations or
products were written to the user's development project.

Light 1440×900, dark 1280×800 and narrow 390×820 screenshots were inspected;
narrow checks also assert one header and no document overflow. Screenshots
include `explorer-v2-light-1440.png`,
`explorer-compare-locked-{light-1440,dark-1280,dark-390}.png`, and
`explorer-window-dark-390.png` under `tmp/review-visual/artifacts/`.
Svelte diagnostics reported zero errors/warnings and the web production build
passed. These checks do not establish full scientific parity or workload scale.

### Scientific workbench browser, import tree and Oracle evidence — 2026-12-03

| Granular requirement | State | Acceptance / limit |
|---|---|---|
| Assets/Presets within one Process center pane | implemented | Presets is a data population; historical `/presets` redirects to Process |
| Asset list/thumbnail/filmstrip | implemented | Lazy first-source-frame display, shared sticky selection, focus tint distinct from processing outline |
| Preset list/thumbnail/filmstrip | implemented | Name-based thumbnails, major-setting schematics, sortable/configurable list columns |
| First-frame inspector and media columns | implemented | Recorded dimensions/rates/color/duration/checksum/collections; unavailable values remain null, original display stays uninverted |
| Thumbnail resource/lifecycle control | implemented, reviewed | Sandbox thumbnail rendering, bounded client/server caches, two client requests, cancellation and late-result guards |
| Run basket scrolling | implemented | Lower pane scroll owner preserves alignment with the central result pane |
| Folder children inline | implemented, browser tested | Disclosure expands/collapses nested children without replacing the context; Add/double-click/Shift selection |
| Compact import summary and center preview | implemented, browser tested | Path/asset counts below, live verification/registration list in center |
| Required bulk/per-source context | implemented, browser tested | Scan type, polarity, scan axis where needed, collections, invalidation and explicit re-verification |
| Manual Explorer Oracle model Run | implemented, backend and browser tested with remote fake | No automatic ML invocation; real classical ROI path, per-ROI evidence and provenance, stale replies withheld |
| Live Oracle Builder inference | outstanding external acceptance | Configured loopback service `127.0.0.1:8110` refused connection; no real model/GPU inference validated |
| Registered-source preset execution | implemented, backend tested | Existing leased worker streams fixed correction windows and publishes immutable per-frame products |
| Frozen population/revision/storage policy | implemented, backend tested | No small selection cap; source/fact changes become blockers; idempotent retries retain snapshots |
| Source and history preservation | tested | Original source frame rows remain identical; new inserts never overwrite prior frames; cancellation fences publication |
| Recorded-products browser | implemented | Paged frames/products, shared image inspection, explicit separation from Review's preferred population |
| Source-change/decoder/resume safety | implemented, reviewed | Checksum verification bracketed by source revisions; decoded hashes/decoder/settings/storage compared on resume |
| Realistic production workload scale | incomplete | Window/result admission exists; candidate-dependent peak allocation and full-movie throughput still require measurement |
| Recipe products in unified Review/datasets/export | outstanding | New immutable checkpoints are inspectable but not projected into preferred ROI generations; this is not feature parity |
| Very large Oracle evidence populations | incomplete | Transport batches inputs; current result/gallery population is retained together, requiring future pagination/streaming |

The preceding hard-disabled preset foundation is superseded for supported CPU
recipes. This milestone does not enable unsupported Oracle refinement or mask
artifact recipes and does not silently fall back to the legacy prepare pipeline.
Cancellation can preserve complete checkpoints/materialized source frames and
leave unreferenced staged blobs; cleanup must remain reference-aware.

Final focused acceptance for this milestone:

- 104 backend tests passed in the combined scientific-workflow regression suite
  (30.73 s). Additional API-only codec-override and population checks passed
  (21 tests, 8.45 s, overlapping coverage).
- Twelve distinct current GUI workflows passed across focused runs: the seven
  Explorer regression scenarios, tree import, Process browser, preset application
  through recorded-product inspection, explicit-preset gating, and Oracle
  evidence. Overlapping retries/repeats are not additional feature coverage.
- Three shared-viewer tests passed (2.8 s), including exact linked source extents.
- Final Svelte check: zero errors/warnings. Web production build, generated
  contract check and whitespace check passed.
- Light/dark/narrow screenshots were inspected. Current artifacts include
  `process-presets-{thumbnail,filmstrip}-light.png`, `process-products-{light,dark}.png`,
  `import-tree-{light-1440x900,dark-390x820}.png`, and
  `explorer-oracle-evidence-{light-1440x900,dark-1280x800,dark-390x820}.png`.

Final review corrected a preset-view reactive reload loop, stale project replies,
thumbnail retain/queue/abort races, and source-browser return navigation. The
Import summary now defaults to 88 px and clamps old oversized pane preferences.
Storage defaults remain project-authoritative. Explicit `storage_overrides` are
available on the preset-population API only, are validated/frozen, and never
change project settings; no web codec override controls were introduced.

Runtime: dev API refreshed; recipe checkpoint tables verified present; the
segment worker is idle/available. No user asset population was submitted by this
acceptance work. Real Oracle inference still needs its configured service.
Full historical visual-test migration (including the old single-source Import
forms) and full-repository acceptance were not claimed; current replacement
workflows have focused coverage above.
