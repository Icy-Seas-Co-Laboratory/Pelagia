# Pelagia v2 requirements tracker

This tracker is the maintained implementation checklist for the architecture
specification and UI standard. Status is intentionally conservative: a control
or a happy-path demo is not acceptance. `in progress` means an implementation
slice exists but its scale, browser, or scientific acceptance gate is open.

Evidence reviewed: v2 baseline `2b19c56`, PelagiaView `14b350734d7444150709182f9b871354b82e209e`,
`PELAGIA_V2_IMPLEMENTATION.md` §§2–16, and `PELAGIA_V2_UI_STANDARD.md` §§2–8.

| Objective / requirement | Status | Verifiable acceptance | Dependencies / evidence |
|---|---|---|---|
| 1. Shared scientific workspace: persistent shell, resizable/collapsible panes, contextual toolbar, shared inspector across all four modes | in progress | Import, Process, Review, and Export share shell, query state, pane resize/collapse, keyboard operation, independent scroll ownership, and deep-link restoration at 1440×900 and 390×820 | All four modes use `WorkbenchPanes`; common query state and inspectors with shared scientific tools remain open (`ui-audit.md`) |
| 2. Project-wide exploration by default; generation/run/collection/profile are selectable scopes | in progress | Opening Review returns all project observations in preferred Production scope; users can switch historical generation, run, asset, collection, and profile scopes without prerequisite selection; counts and scope are explicit | Production and asset browsing exercised in the browser. API covers exact generation and frozen run-result mappings, including reuse. Collection and alternate-profile scopes and exact result counts remain open. |
| 3. Server-side query, filtering, sorting, pagination, selection; no arbitrary loaded-record/export limits | in progress | Typed filters execute server-side across the project; stable keyset pages and deterministic sort survive concurrent inserts; “all matching” freezes exact membership; export uses that frozen set with no 1,000-record prototype ceiling | Observation query, source/method filtering, and paging are implemented. Frozen selections, wider entity/field coverage, scale tests, and cap removal remain open. |
| 4. Declarative pipeline from registered assets through extraction, preprocessing, segmentation, refinement, optional inference | partial | Registered assets expose per-stage state; configurable graph and named preset revisions produce preview, reusable/experimental generations, resumable jobs, and asset-level errors; no silent overwrite | Existing queue/refinement path; extraction, segmentation, inference adapters and scheduler integration remain |
| 5. PelagiaView visual parity and improved scientific tools | partial | Fit/original-pixel gallery, mixed-aspect packing, frame filmstrip, plots, coordinate-safe overlays, comparisons, measurements, downloads, and Explorer pass light/dark visual and interaction review using real imagery | Image Table and Normalize height complement Gallery and Plot. Calibrated physical scaling, embedding/PCA/UMAP tools, frame/telemetry plots, comparison and Explorer remain open. |
| 6. Unified Review: taxonomy, model evidence, annotations/history, bulk actions, feature space, datasets | partial | One observation model links human/model evidence and immutable provenance; bulk label/review actions are revision-safe; feature-space and dataset membership share frozen query semantics; history is inspectable | Registry has an image-first view, project label hierarchy, searchable assignment, configurable 1–9 shortcuts, and auto-advance. Standard vocabulary management, verified/model counts, model evidence, descriptors, bulk review, datasets and SQLite migration remain open. |
| 7. General scientific Export | partial | Independent scope, field selection, transformation, aggregation, units, format and validation choices generate reproducible JSON/SQLite/XLSX/archives with manifest and durable status | Current geometry ZIP/preview only; shared analytical contract and formats remain |
| 8. Immutable records, UUIDs, lineage, historical generations | partial | Source and derived products cannot be overwritten; every output resolves permanent UUID, inputs, parameters, code/preset revision, run and generation; promotion and archive preserve history | Generations/refinement are tested; extraction/segmentation lineage and archive round-trip remain |
| UI standard gates: tokens, dense anatomy, gallery, viewer, alternative views, accessibility | partial | Automated and browser checks cover both themes, representative imagery, keyboard/focus, pointer zoom/pan, overlays, pane resize, empty/error/loading states, and responsive viewports; captures are retained | Current Review acceptance and open gaps are recorded in `ui-audit.md` |
| Server directory and project entry (§8.3) | in progress | Login lists named servers with availability, users can add a personal endpoint, and an authenticated account can choose an authorized project or create one with administrator permission | Browser tests cover healthy and unreachable endpoints, personal entry persistence, refresh, and project permissions. A multi-host HTTPS/CORS deployment check and admin directory editing remain open. |
| Scientific integrity / authorization | partial | Cross-project and role checks apply to query, frozen selections, payloads, jobs, exports, annotations, and archives; stale revision conflicts are explicit | Existing v2 route tests; expanded query/export/archive matrix required |
| Archive, deployment, scale and cutover | partial | Verified project archive restore is non-destructive; combined stack smoke, rollback/migration drill, and production-like latency/10k+ catalog benchmark meet §10/§13 targets | Payload verification exists; archive lifecycle and operational benchmarks open |

## Current milestone

Review opens at project-wide preferred Production observations. Gallery, Table,
Plot and Registry share scope, focused ROI and UUID selection. The scatter
renderer uses a bounded server sample and reports its matching count. The
Registry uses the same versioned observation and revision-checked human
annotation records as the inspector. It opens on images and exposes its
classification tools in a resizable tray. See the browser fixture and captures in
[the parity audit](ui-audit.md#running-app-acceptance).

The next query milestone is durable frozen membership for explicit selections
and “all matching.” It supports retryable multi-generation products and larger
processing submissions, including removal of the current 16-asset processing
and 1,000-observation geometry export ceilings. Verify membership, authorization
and product agreement against a 10,000-plus observation fixture. Collection and
profile scopes, scientific tools and the full processing stages remain tracked
above.

## Definition-of-done evidence to attach

- API contract diff and focused authorization/query/selection tests.
- Browser captures and interaction results for both themes and desktop/mobile.
- Representative scientific image attribution and fixture dimensions.
- Feature-parity updates in `ui-audit.md`, including unresolved limitations.
- Performance measurements against the §10 targets; never infer readiness from
  compilation or a small end-to-end demonstration.
