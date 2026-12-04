# Pelagia v2 UI audit and Review acceptance

The parity matrix records the source state before remediation. The normative sources are
the supplied `PELAGIA_V2_UI_STANDARD.md` (visual/interaction requirements) and
`PELAGIA_V2_IMPLEMENTATION.md` (architecture and mode contracts). The legacy
comparison is the sibling `PelagiaView` checkout at commit
`14b350734d7444150709182f9b871354b82e209e`; the v2 checkout inspected was at
`2b19c56` (the maintained v2 baseline; the pre-remediation comparison remains
`1cccfb6e95dc8afb38ab5a4aa1250f2553b95908`). The acceptance notes below cover
the subsequent Review implementation and explicitly retain open gates.

The maintained inventory uses the requirements-tracker status vocabulary:
**implemented**, **tested**, **incomplete**, **intentionally replaced**, and
**outstanding**. “Tested” names focused recorded evidence only; it is not a
feature-parity or production-readiness claim. The historical baseline table
below retains its original `present`/`partial`/`missing` labels and must not be
read as current status.

## Legacy visual baseline

`../PelagiaView/docs/assets/roi-browser.jpg` (1800×1151, illustrative cached
state) shows a compact two-tier workbench: branded header and mode/context
toolbar, telemetry/method/advanced filters on the left, dense uniformly packed
ROI cells with fit/original-pixel and scale controls in the center, and a
selected-image inspector on the right. The inspector puts the image first and
exposes a pixel scale bar, masks, telemetry, provenance and related frame/ROI
context. This is a visual-direction reference, not a performance measurement.

The legacy implementation confirms reusable interaction primitives:

- `src/lib/components/RoiBrowserPage.svelte` and `FrameBrowserPage.svelte`:
  fit/original-pixel galleries, scale handling, selection, filters, telemetry,
  downloads and provenance.
- `src/lib/components/KonvaImageCanvas.svelte` and
  `src/lib/utils/imageRenderSpec.ts`: image coordinate transforms, zoom/pan,
  measurements, composable overlays, scale bars and download variants.
- `src/lib/components/WorkspaceResizeHandle.svelte` and
  `InspectorImageControls.svelte`: pointer/keyboard pane resizing and image
  display/layer controls.
- `src/lib/stores/displayPreferences.ts` and `ExplorerPage.svelte`: persisted
  theme/inversion and experimental viewer/preview behavior.

## Baseline parity matrix (historical)

Status means `present` is materially implemented in the inspected source;
`partial` is present but materially narrower than the standard; `missing` was
not found; `broken` is reserved for an observed failure (none was established
without a running-app test).

| Area | Status | v2 evidence | Required gap / risk |
|---|---|---|---|
| Persistent four-mode shell and addressable routes | partial | `apps/web/src/routes/projects/[project]/+layout.svelte:86-126`; routes under `apps/web/src/routes/projects/[project]/` | Persistent shell exists, but mode pages remain largely independent form/table surfaces rather than shared workbench renderers. |
| Semantic design tokens and light/dark palette | partial | `apps/web/src/app.css:1-14` | Palette is largely aligned, but the body stack starts with Inter rather than the specified Avenir/Avenir Next/Helvetica/system direction; broad page/card styles remain. |
| Compact continuous workbench anatomy | partial | `apps/web/src/app.css:30-36`; review grid at `review/+page.svelte:421-488` | Header/context/footer are present; left rail and inspector are review-local, no shared lower pane or shared pane component is evident. |
| Import mode contract | partial | `import/+page.svelte` source browser and preview sections | Source discovery/registration works in code, but no shared telemetry/dataset browse or task-wizard visual treatment is evident. |
| Process mode contract and persistent basket | partial | `process/+page.svelte` basket, run preview/submit/polling | Basket and durable run flow exist; the mode is not the standard shared asset renderer with contextual lower filmstrip and compact status surfaces. |
| Review query scope / preferred generation | in progress | `review/+page.svelte:21-70, 226-301`; current query work tracked in [requirements-tracker.md](requirements-tracker.md) | Preferred generation and retained-generation label are present. Project-wide server-side search/filter/order/keyset and explicit historical generation/run/asset scopes are the active milestone; frozen selection and comparison remain acceptance gates. |
| Review gallery, fit tiles and mixed aspect handling | partial | `review/+page.svelte:349-366`; `ObservationThumbnail.svelte:62-73` | Lightweight thumbnails and bounded decode queue exist, but only one fixed thumbnail layout is exposed; no fit/original-pixel mode, continuous scale, mixed-aspect packing or gallery virtualization is present. |
| Review selection semantics | partial | `ObservationThumbnail.svelte:62`; `review/+page.svelte:139-140, 361-366` | Single focus is present; explicit multi-select, modifier/range selection, basket, hidden selected count and “all matching” frozen membership are not evident. |
| Review inspector and resizable panes | partial | `review/+page.svelte:371-390`; width range at `:373`, persistence at `:129-132` | Contextual metadata, image/mask toggle and persisted width control exist; no draggable/keyboard split handle, selected/multi-selection summary, related filmstrip, or full provenance/download action is evident. |
| Scientific image viewer | missing | Inspector uses ordinary `<img>` at `review/+page.svelte:381` | No shared interactive viewer with fit/1:1, pointer-centered zoom, pan, source-pixel readout, measurement, scale bar, comparison, focus-trapped modal or adjacent navigation was found. |
| Scientific overlays and coordinate integrity | partial | ROI/mask image toggle at `review/+page.svelte:375-381`; geometry metadata `:384-389` | Mask display and geometry metadata exist; composable boxes/labels/measurements/scale-bar layers, opacity controls and explicit source-coordinate transforms are absent from v2 review. |
| Annotation/evidence | partial | `review/+page.svelte:391-407` | Current annotation history and label save are implemented; evidence actions, bulk annotation, conflict UX and viewer-linked annotation editing are not evident. |
| Export mode contract | partial | `export/+page.svelte:17-93` | Geometry preview/download and history exist; selection → transformation → format → validation → durable export wizard is not represented. |
| Alternative renderers | partial | Review gallery/table toggle `review/+page.svelte:349-369` | Gallery/table are local toggles; filmstrip, plot, hierarchy, shared query state and linked selection are not evident. |
| Explorer workbench | missing | No v2 Explorer route/component found under `apps/web/src` | Legacy Explorer has live preview, mask/comparison layers and stale-request handling; this v2 vertical slice does not expose it. |
| Accessibility and responsive behavior | partial | Focus styles `app.css:13`; mobile shell rules `app.css:37`; review mobile rules `review/+page.svelte:479-488` | Focus and narrow layout rules exist; keyboard gallery navigation, modal focus trap/return, keyboard pane resize and desktop no-scroll acceptance remain unverified/not evident. |

## Maintained current v2 vs PelagiaView matrix

This is the current implementation view after the Review and shared-workspace
milestones. The matrix above is retained as a source-state audit and must not
be read as describing the current component tree. `present` means the v2 slice
is exercised; it does not imply completion of the broader scientific contract.

| Capability | Current v2 | PelagiaView reference | Current parity / remaining gate |
|---|---|---|---|
| Shared four-mode shell and pane ownership | Shared `WorkbenchPanes` is used by Import, Process, Review, and Export; Process exposes its lower run basket | Persistent mode/context shell with resize handles and inspector | Improved structural parity; browser keyboard/collapse and all-mode visual acceptance remain |
| Project-wide Review scope | Defaults to project-wide preferred Production observations | ROI browser begins from project-scoped records and supports method/telemetry filters | Project and asset scope verified in the browser. API tests cover exact generations and reused run mappings. Collection and alternate-profile scopes and scale tests remain. |
| Server query | Source, exact generation and mapped run-result scopes. Server search, method facet/filter, recorded/area order, cursor pages and durable frozen observation populations. | Client-backed filters and paged ROI/frame browsing | Saved live queries, collection/profile scope, richer filters and additional record types remain. |
| Gallery, Table and selection | Review gallery with Fit, Original pixels and Normalize height. Table rows contain adjustable authenticated previews. Renderers share focus/working selection; saved frozen populations have exact counts and paged previews. | Fit/original-pixel ROI gallery, scaling and dense scientific navigation | Physical scale and large-catalog renderer virtualization remain. |
| Scientific image inspection | ROI viewer includes adjacent navigation, Fit/1:1 continuity, mask and measurement interactions. Plot points can open their exact ROI, including beyond the current gallery page. | Konva viewer, overlays, scale/readout, downloads, provenance inspector | Frame sources, comparison layers and calibrated units remain open. |
| Shared lower pane / filmstrip | Process lower basket is shared-workspace aware | Frame browser filmstrip and related context | Basket parity only; real frame filmstrip and telemetry/trace plots remain |
| Processing | Explicit project preset/revision selection over a scalable asset population; Apply is integrity-gated | Processing controls with source/frame/ROI context | Immutable preset management is present, but the versioned preset executor, full stage graph and exact correction artifact bindings remain |
| Review Registry | Annotated image gallery or list, project label hierarchy, exact label filtering, revision-backed assignment, searchable label picker, 1–9 shortcuts and auto-advance | Registry taxonomy trees and assignment, model evidence, descriptors, geometry filters, similarity and dataset transfer | Standard vocabulary management and counts, verification, descriptors, model evidence, bulk review, Registry SQLite and datasets remain open. |
| Export | Exact selected geometry export and generation preview | Scientific products with configurable fields and formats | Selection/transformation/format wizard, multi-generation products and durable scalable exports remain |
| Scatter and clustering | Shared Plot view with numeric ROI axes, units, sample/missing counts, source or seeded k-means colors, point inspection and brush transfer | `ClustersPage.svelte` supports feature-space sources, PCA scatter, embedding and similarity workflows | Scalar scatter present. Embedding/PCA/UMAP, durable analysis and density views remain open. |
| Explorer and other analytical views | Manual memory preview uses production functions, coarse stage products and candidate overlays; presets are immutable | Realtime option feedback, stage-focused execution, shared viewer, ROI comparisons, artifact/model bindings and analytical views | Execution foundation is tested. Live interaction is missing; settings-null, refined-layer and zero-result semantics need correction. See the Explorer capability review. |

## Granular current-workbench inventory

The rows below record the visual and interaction state. Backend-only work is
listed where it changes the user workflow. Legacy pointers refer to the sibling
PelagiaView checkout; current source pointers refer to `apps/web`.

| Workflow capability | Status | Current / legacy source | Focused evidence or remaining acceptance gate |
|---|---|---|---|
| Persistent shell, project context and mode routing | tested | `routes/projects/[project]/+layout.svelte`; legacy `AppHeader.svelte` | `tests/test_review_ui.py`; all-mode keyboard/collapse/deep-link coverage remains |
| Shared pane resizing and scroll ownership | tested | `workbench/WorkbenchPanes.svelte`, `review/PaneResizeHandle.svelte`; legacy `WorkspaceResizeHandle.svelte` | Review browser acceptance; Import/Process/Export interaction coverage remains |
| Project-wide preferred-production ROI Review | tested | `routes/projects/[project]/review/+page.svelte`; legacy `RoiBrowserPage.svelte` | `tests/test_review_ui.py`; collection/profile and 10k+ catalog gates remain |
| Exact generation, run and asset scope | tested | Review scope controls | Existing v2 route/UI coverage; downstream durable-selection agreement remains |
| Collection and processing-profile scope | outstanding | Implementation §6.1 | Query contract, scope controls, counts and project/role checks |
| Scientific query facets beyond search/method/area | incomplete | Review route; legacy `registry/RegistryPage.svelte` | Telemetry, descriptor, evidence, confidence, similarity and date/unit filters |
| Frozen explicit observation membership | tested | `tests/test_api_v2.py`, `tests/test_selection_products.py`; Review frozen-population controls | Extend to assets, bulk operations and datasets; existing working UUID selection remains session-local |
| Frozen all-matching observations with exclusions | tested | `freezes complete populations` Chrome scenario at 240 and 10,440 ROIs; shared scope SQL | Concurrent-write stress, quotas and asynchronous materialization remain open |
| Gallery fit/original/normalized packing and scale | tested | `review/ObservationGallery.svelte`; legacy Registry/RoiBrowser galleries | `tests/test_review_ui.py`; large-catalog virtualization and calibrated display remain |
| Gallery/table linked focus, range selection and UUID inspection | tested | `review/ObservationGallery.svelte`, `ObservationTable.svelte` | `tests/test_review_ui.py`; durable selection reload/deep-link behavior remains |
| Scalar scatter, brush selection and off-page inspection | tested | `review/ReviewScatterPlot.svelte`; legacy `ClustersPage.svelte` | `tests/test_review_ui.py`; embeddings/PCA/UMAP/density remain |
| Asset renderer | incomplete | Asset scope only; implementation §7.3 | Asset gallery/table/inspection with linked selection |
| Frame renderer and filmstrip | outstanding | Legacy `FrameBrowserPage.svelte` | Frame source context, time order and keyboard navigation |
| Dataset renderer | outstanding | Implementation §7.3 | Dataset hierarchy/table/inspection and provenance |
| Telemetry renderer and plots | outstanding | Legacy `TelemetrySummary.svelte` | Time/depth/population plots bound to shared query and focus |
| Taxonomy, shortcut annotation and revision history | tested | `ReviewTaxonomy.svelte`, `ReviewClassificationBar.svelte`, Review inspector | `tests/test_review_ui.py`; standard vocabulary/counts/bulk conflict UX remain |
| Registry as contextual common-workspace tool | incomplete | `ReviewRegistry.svelte` forwards to `ObservationTable`; images use `ObservationGallery` | Shared renderers/query/selection preserve annotation deep links; richer evidence and bulk workflows remain |
| Entity-table column visibility/order and sorting | tested | `workbench/TableControls.svelte`, `tablePreferences.ts`; Import/Process/Review/Registry/history adapters | Browser checks cover preference reload, visible order, nulls, sorting scope, linked selection and keyboard ranges; production-scale query sorting remains separate |
| Standard taxonomy, descriptors and model evidence | outstanding | Legacy `registry/types.ts`, `RegistryPage.svelte` | Source selection, facets, recorded evidence and audit display |
| Confidence/similarity/neighbors/embedding exploration | outstanding | Legacy `ClustersPage.svelte` | Exact/indexed search scope, neighbor provenance and accessible renderers |
| Bulk review and dataset assembly | incomplete | Single annotation revision is present | Frozen bulk targets, conflict resolution, immutable dataset revisions and progress |
| SQLite Registry exchange | outstanding | Legacy `RegistryDatasetExportModal.svelte` | Export/import workflow, manifest, duplicate policy and round-trip validation |
| Viewer fit/1:1, pan/zoom and pixel readout | tested | `imaging/ScientificImageViewer.svelte`; legacy `KonvaImageCanvas.svelte` | `tests/test_review_ui.py`; representative frame/source imagery remains |
| Viewer layers, pixel measurement and PNG downloads | tested | `ScientificImageViewer.svelte` | `tests/test_review_ui.py`; calibrated scale and provenance layers remain |
| Polygon, bounding-box and mask editing | outstanding | Legacy `RegistryRoiModal.svelte` | Coordinate-safe edits, explicit revisions, conflict/audit tests |
| Frame context and generation comparisons | outstanding | UI standard §5; legacy Explorer/viewer | Correspondence, layer alignment and comparison provenance |
| Explorer preview and experiment workbench | incomplete | `routes/projects/[project]/explorer`; `processing/memory_recipe.py`; legacy `ExplorerPage.svelte`, `ExplorerModal.svelte` | Manual execution foundation only. Live scheduling, upstream reuse, retained diagnostic context, truthful stage/settings states, ROI evidence and candidate/refinement comparisons remain; see `explorer-capability-review.md` |
| Process stage state, presets and experiment visibility | incomplete | Explicit preset/revision selector; project preset library; legacy preset controls | Apply remains disabled until the versioned executor, configured graph, correction bindings, Oracle evidence and realistic workload status exist |
| Import bulk/scientific-context workflow | incomplete | `import/+page.svelte`; legacy `IngestionPage.svelte` | Batch discovery, imagery, telemetry/dataset links and partial failure state |
| Export scope/product/transform/format workflow | incomplete | `export/+page.svelte`; legacy export dialogs | Selection visibility, fields, units, transforms/formats and validation |
| Durable large exports | outstanding | Existing geometry export is bounded | Frozen membership, job progress, retry/cancel, manifest and scale result |
| Prototype limits replaced by batching/streaming | outstanding | 16-asset and 1,000-geometry limits are known | Measured batch, backpressure and cancellation behavior before cap removal |
| Theme, responsive, loading/error/empty accessibility | incomplete | `app.css`, Review components | All modes/themes, keyboard/focus and screen-reader checks at required viewports |
| Large-workload visual performance | outstanding | 240-ROI local fixture only | 10k+ production-like catalog/network benchmark and decoded-image memory result |

## Review reference implementation

- Fit uses uniform, uncropped tiles. Original pixels uses retained crop
  dimensions at a common scale. A labelled thumbnail proxy or fit fallback
  covers unavailable original-size images or missing geometry. Keyboard and
  pointer selection share the same loaded result order across Gallery and Table.
- The filter and inspector dividers take pointer and keyboard input and save
  widths locally. The gallery and both rails have independent scroll areas. On
  narrow screens, the two rails open as drawers.
- The inspector shows the immutable crop, frame geometry, record identifiers,
  generation lineage and human annotation history. Review opens across the
  project's preferred generations and can pivot to an exact generation or run.
- The native dialog uses crop coordinates for zoom, pans, measurements, a pixel
  scale bar, and composable detection bounds and mask overlays. Original-size
  PNGs, masks, masked ROIs and annotated ROIs can be downloaded. Annotated and
  masked PNGs are display derivatives. The retained observations and masks are
  immutable.

## Running-app acceptance

The opt-in browser suite runs the SvelteKit app, a local FastAPI instance, an
isolated PostgreSQL project, and a real versioned refinement worker. The main
gallery fixture contains 36 mixed-aspect crops from a 1,280×841 copy of Gordon
T. Taylor's diatom micrograph in the NOAA Corps Collection. A second source,
mirrored for validation, adds 204 crops to exercise project-wide browsing and
paging. The masks are derived by thresholding for display validation. The sample
label is fixture data.
[NOAA image attribution and source](https://commons.wikimedia.org/wiki/File:Diatoms_through_the_microscope.jpg)

Run from the repository root. Set `PELAGIA_REVIEW_IMAGE_DIR` to a directory
containing the micrograph, or put a local copy at `tmp/review-visual/diatoms.jpg`.
The fixture uses synthetic input when neither path provides a usable image.
`PELAGIA_BETA_CHROMIUM` can point to an installed Chrome executable.

```sh
PELAGIA_TEST_REVIEW_UI=1 ./scripts/test_with_postgres.sh -q tests/test_review_ui.py
```

Browser captures are written to `tmp/review-visual/artifacts/` by default.
The checked views include 1440×900 and 1280×800 in both themes, 150% original
pixels, the viewer with the mask on in both themes, and the narrow inspector at
390×820. Browser interactions exercise keyboard navigation, independent
selection and focus, actual-size display, measurement, panning, overlay
visibility, downloads, both dividers, focus return and desktop scroll ownership.
The project check exercises an off-page UUID search, source filtering, two pages
of results and area ordering. Captures also cover the Process run basket, Import
source verification and the selected-ROI geometry preview in Export.

Plot and Registry were checked with the same two-source fixture in both themes
and at 1440×900, 1280×800 and 390×820. The browser opens a point outside the
loaded gallery page, changes axes and cluster colors, brushes 240 displayed
points, and retains their selection when switching to Gallery. Returning to the
same plot with unchanged settings reuses the prior response. Registry acceptance
creates a label, records a revision, filters to annotated observations, and
checks that Plot receives the same filtered scope. The capture file names start
with `review-plot-` and `review-registry-`.

Table and the Registry image view were also checked on the two-source fixture.
Table scaling grew the visible preview from 56 to 84 px and retained the same
decoded image URL. The test reopens Table to check that its scale persisted.
It verifies shift-arrow selection, exact ROI inspection, equal-height packing
with mixed aspect ratios, hierarchical label staging, shortcut assignment
and focus advance while the current selection is retained. Captures in both
themes include `review-table-` and `review-registry-images-`.

Registry List shows authenticated ROI previews beside each observation. Browser
checks cover single-click inspection and double-click selection in Gallery,
Table, Registry List and Plot, including selection carried into Export. The
Process smoke test exercises the same interaction with the run basket.

In the 240-ROI loopback run at 1440×900, Chrome decoded the first project crop
127 ms after opening Review and rendered an off-page UUID search in 313 ms,
including the search debounce. These measurements characterize this fixture
on the local development stack.

The before-change v2 captures are in `tmp/review-visual/baseline-artifacts/`.
They use the detached v2 revision above and the same microscopy source. The
baseline shows mixed stage heights in Fit, a width slider in the inspector,
and an extra heading above the workbench. The updated captures show equal
Fit stages, image-first inspection, and a thinner header and pane dividers.
They retain the legacy three-pane layout, dark image stages, compact controls,
and wide center gallery.

The gallery bounds concurrent fetches to four and caches compressed responses
within the authenticated browser session, capped at 96 images or 12 MiB. The
inspector fetches the label list once per Review session and fetches annotation
history on focus. The viewer reuses the already loaded ROI and mask for downloads.

A separate 240-ROI run profiled Chrome 158 on a Mac15,8 at 1440×900, with
100 ms of emulated latency and 10 Mbit/s throughput to the local development
stack. The first tile decoded 1.84 seconds after opening Review. Loading all
five metadata pages at the top of the gallery fetched 20 unique thumbnails
with four requests in flight at peak. Gallery → Table → Gallery fetched zero
additional thumbnails for the unchanged viewport. The label palette fetched
once. These timings cover one local run against the fixture.

## Remaining parity and validation

- Saved live queries, collection/profile scopes, additional scientific record
  types and downstream consumers of frozen observation selections.
- Frame and telemetry browsing, filmstrip, embedding/PCA/UMAP, other plot
  renderers and cross-generation comparison with explicit correspondence.
- Legacy Registry evidence, taxonomy and descriptors, migrations, dataset
  revisions and bulk review.
- Calibrated units, source-variant switching, independent mask outline/exclusion
  layers, persistent measurement and revision-backed geometry or evidence edits.
- Shared mode state and inspector tools, Explorer, actionable system status, and
  the remaining Import, Process and Export workflows in the matrix.
- Large-catalog testing over a production-like network, calibrated-image
  fixtures, and visual coverage of error and empty states across the other modes.

## Browser review against the proposed workbench

On December 1, 2026, the computer-use plugin opened the local v2 preview in
Vivaldi and exercised all four modes against the 36-ROI microscopy fixture.
Review was inspected in light and dark themes. This pass covered desktop
interaction and previews. The previous Chrome acceptance above covers narrow
layout and the automated write and download flows.

### Observations from the running app

- **Import.** Opening a configured root and choosing a test image sequence
  produced a verified source preview with a SHA-256 checksum. The page is a
  centered form with two cards. An image preview would make the result easier
  to recognize before registration.
- **Processing.** The asset checkbox populated the run basket. Build Run
  correctly previewed one reused generation with 36 candidate inputs and no
  new jobs. The basket survived navigation away and back. It occupies a
  full-width text panel below the table and separate from the image workspace.
- **Review.** Fit tiles showed consistent stages. Original pixels switched the
  packing, and the scale moved to 110%. A checked ROI stayed selected when
  switching to Table. Dragging the inspector divider changed its width from
  320 to 387 CSS pixels. The viewer drew a 31.0 px measurement, toggled the
  mask, displayed 1:1, navigated to another ROI, and returned focus to the
  opener on Escape. Human annotation and preferred generation context were
  visible in the inspector and toolbar.
- **Export.** The Review action carried the generation into Export. Its preview
  returned an observation count and fixed area bins, and offered a geometry
  ZIP. Selection, transformation, and format were a single fixed flow.
- **Login and shell.** Sign-in and the default instance health check worked.
  Mode changes kept the session. The active project, theme, inversion, and
  logout use the header. Connection status and queue counts are separate
  indicators, and the latter sits in a window-wide footer.

### Workflow gaps to address first

The first two findings below were addressed in the subsequent handoff fixes.
Export shows both scopes with counts and uses the same exact selection for
preview and download. The viewer preserves the last explicit Fit or 1:1 choice
along its sequence. See [Available workflows](workspace.md#available-workflows).

1. **Make Export scope visible before preview.** With one ROI checked, the
   Review action still previewed all 36 observations. The link passes the
   generation ID, so the result is valid for that generation. Make the full
   generation and checked selection explicit choices with counts. Use a
   project-scoped frozen selection for reproducible partial exports. Offer
   product-appropriate transformations and compatible outputs such as SQLite,
   XLSX, JSON, and archives as independent decisions.
2. **Carry inspection intent between ROIs.** The viewer went from 100% on one
   crop to 1,230% Fit on the next. Keep the chosen Fit or 1:1 mode when stepping
   through a sequence. Preserve manual zoom only where meaningful. In Original
   pixels, retain a compact ROI identifier alongside each image. Fit already
   shows a caption. Use the same human-readable ROI index in Gallery, Table,
   and the inspector, with the UUID available as provenance.
3. **Give all modes the same workbench structure.** Keep the center surface for
   scientific entities, reuse the category rail and context inspector, and
   anchor the lower pane to the workspace. Processing can use that pane for a
   thumbnail basket and Import for a source preview. Put system status, theme,
   and inversion in the rail footer, and use the header for mode, project, and
   account controls. The current palette carries across modes. The layout still
   changes from an image-led workspace in Review to form or table pages in the
   other modes.
4. **Give Review and Export one scientific scope.** Add frame and asset browsing,
   a time-ordered filmstrip, and telemetry, depth, and population plots that
   follow the same scope, selection, and focused item. Extend the server query
   contract for filters, units, timestamps, and stable ordering so the backend
   defines the full dataset. Unify human labels, taxonomy, and model evidence
   while keeping production outputs identifiable.

### Architecture and acceptance boundaries

| Criterion | Current evidence and remaining work |
| --- | --- |
| Pipeline and reprocessing | The browser preview confirmed reuse of compatible results. The v2 backend can freeze an identity-refinement run and retain experimental generations. Building from extraction or segmentation, named presets, stage choices, and run priorities are still needed for the proposed workflow. [Processing lifecycle](processing-lifecycle.md) |
| Specialized workbenches | Image inspection and run preview have dedicated dialogs. Import preview is inline. Ingestion, Explorer, and preset and pipeline configuration need focused workspaces. Persistent geometry edits and calibrated measurements remain open. |
| Annotation, storage, and provenance | The PostgreSQL-backed v2 flow exposes preferred and retained generation UUIDs, run lineage, and human annotations. Registry migration, unified evidence and taxonomy, and explicit SQLite interchange from the workspace remain open. [Implementation status](implementation-status.md) |
| Multi-instance connectivity | The login form exposes a URL field and the default instance reported available. The server supplies configured URLs, and the browser keeps manually entered addresses. Named, centrally managed entries and a clear connection-management flow remain open. |
| Compatibility and modularity | The modular monorepo has an optional web app and a generated `/v2` client alongside legacy endpoints. This browser pass used one local v2 instance. Legacy and multi-instance compatibility require separate verification. [API contract](api-contract.md) |
| Archival | Review exposes retained payload verification. Complete project manifests, verified isolated restoration, and cold-storage detachment still require implementation and validation. [Storage and archives](storage-and-archives.md) |
| Responsiveness | The local fixture was responsive in the browser, and the earlier 240-ROI measurement is documented above. Large operational catalogs still need server-side query and selection tests with production-like storage and network conditions. |

## Account, administration, and project creation milestone — 2026-12-02

The shared user badge opens Preferences and permission-aware Administration in
the project shell, chooser and administration workspace. Preferences retain
local theme/inversion with native modal keyboard/focus behavior. Global admins
see system health, all projects (including inactive records) and people;
active-project admins/managers see only scoped management. Viewers cannot enter
administration. Backend authorization independently protects the new global
reads; menu visibility is not the security boundary.

Administration uses bounded project/people pages, shared table controls,
project name/description editing, project-account creation, memberships and
password reset. Existing higher roles remain visible to managers; a lower role
must be chosen explicitly. Membership controls wait for authoritative data.
The collapsed new-project options support description, scientific JSON metadata
and available deployment-allowed frame/ROI/mask codec policies. Validated
storage settings are part of the initial project INSERT. Legacy arbitrary
per-project KV roots are intentionally replaced by shared SkerryKV storage.

Two new PostgreSQL tests cover initial storage validation/persistence,
unauthenticated/non-admin rejection, inactive project pagination and sanitized
bounded operational responses. Three browser scenarios cover account menus,
preference persistence/Escape/focus, global/manager/viewer permissions,
projectless administration, error/refresh recovery, persistent project edits,
account creation, password-reset sign-in, memberships and advanced creation.
Manually inspected screenshots include light/dark administration at 1440×900,
dark People at 1280×800 and 390×820, and advanced project options in both themes
under `tmp/administration-visual/`. Narrow controls remain within the viewport;
administration can scroll vertically to reach contextual forms.

Storage-policy editing/usage/re-encoding, account and project activation,
deactivation/deletion, global-admin promotion, audit/resource charts, worker
lifecycle controls and deployed store-failure behavior remain parity gaps.
These administrative fixtures do not establish realistic-scale processing,
codec performance, full workbench parity or production readiness.


Final combined validation enabled both browser fixture families:
`PELAGIA_TEST_REVIEW_UI=1 PELAGIA_TEST_WEB_BETA=1
./scripts/test_with_postgres.sh -q -ra` passed **1,064 tests**, with one JPEG XS
codec skip in 105.02 seconds. Ten current Review/Import/administration browser
scenarios and both onboarding/refinement cases passed; historical baseline
capture remains intentionally skipped. Contract verification, client/web
checks, production build and whitespace checks passed. A delayed native
Preferences close event was corrected so it cannot steal resumed image focus.
The local stack was restarted with existing PostgreSQL/SkerryKV data. Its
OpenAPI advertises the new routes/storage options, anonymous administration
reads return 401, and the web proxy and administration route respond on port
5173. No database reset or scientific-record mutation was performed.

## Frozen observation selection milestone

On 2026-12-01, the real SvelteKit/FastAPI/worker acceptance ran with isolated
PostgreSQL 18.4, the test payload adapter, Chrome 158.0.8127.91 and a Mac15,8.
The 240-ROI fixture passed all five current Review browser scenarios (the
historical baseline capture is intentionally skipped). This retains existing
gallery, viewer, table, scatter, Registry, annotation and mode interactions.

An additional run seeded 17 sources of 600 ROIs each, for **10,440 observations
across 19 preferred source generations**. These are mixed-aspect crops of the
same attributed diatom image above, with display-validation masks; they are
not 10,440 independent biological specimens. Only 50 gallery observations and
20 frozen-member previews were loaded at a time. The new scenario passed:

- Freeze all matching beyond loaded pages, plus explicit working-selection
  capture and matching-population exclusions.
- Page member previews and focus a member in the common inspector.
- Reopen a saved population and preserve it when opening the narrow filter
  drawer; clear project/client state when authorization context changes.
- Navigate to Export by selection UUID, reload the page, preview the exact
  count and download a mixed-generation ZIP.
- Retain desktop scroll ownership and usable 390×820 filter controls.

The logged freeze-through-member-paging interval was 331 ms in one loopback
run, including the first member inspection. This is an interaction smoke
measurement, not a query latency benchmark or a performance guarantee. It
does not measure peak browser/server memory, slow storage, concurrency,
large binary products, cancellation, or process restart.

```sh
PELAGIA_TEST_REVIEW_UI=1 ./scripts/test_with_postgres.sh -q tests/test_review_ui.py
PELAGIA_TEST_REVIEW_UI=1 PELAGIA_REVIEW_EXTRA_ASSETS=17 \
  PELAGIA_REVIEW_TEST_GREP='freezes complete populations' \
  ./scripts/test_with_postgres.sh -q -s tests/test_review_ui.py
```

Set `PELAGIA_BETA_CHROMIUM` when using an installed browser rather than the
Playwright bundle. Captures were inspected manually in light and dark at
1440×900, Export at 1280×800, and the filter drawer at 390×820. The image-forward
gallery remains the dominant center surface; frozen members are compact text
previews rather than another gallery. Local artifacts are retained in
`tmp/review-visual/frozen-artifacts/` and
`tmp/review-visual/frozen-scale-artifacts/`.

This milestone does not validate general workbench parity. Explorer, calibrated
geometry editing, richer taxonomy/evidence workflows, additional entity
renderers, collections/profiles, dataset assembly, SQLite round trips and
durable asynchronous export jobs remain open. Working UUID selections remain
session-local until explicitly frozen. The frontend buffers ZIP downloads as a
Blob; server spooling alone does not establish browser memory safety for large
artifacts. Quotas, cleanup, timeout/load tests and interruption/recovery remain
acceptance gates.

Final combined validation enabled the live Review suite:
`PELAGIA_TEST_REVIEW_UI=1 ./scripts/test_with_postgres.sh -q -ra` passed **1,053
tests**, with three skips (JPEG XS codec support and two separately opt-in beta
browser cases). The existing TestClient/fork deprecation warnings remain.
The generated contract check, client/web typechecks and production web build
passed. Representative deployed SkerryKV/Oracle Builder and production network
performance were not exercised by this milestone.

## Import selection and common table milestone — 2026-12-02

Import now uses a dense source table with configurable Name, Type, Size,
Modified and Path columns. Column visibility/order and sort preferences use the
same controls as Process, Review, Registry list and export history. The column
menu uses a viewport-bounded native popover, supports Escape, and keeps its
identifying/focus column available. Fixed scientific bin summaries remain fixed
tables. Import sorts the server's authorized directory scan before applying
its listing limit. Process/Review/history sorts state when they affect only
loaded rows; Review's server-side query order remains distinct.

Sticky path selection distinguishes focus from membership: focus first, repeat
click/double-click or Space toggles, and Shift-click/arrow extends the displayed
range. Open/Enter navigates folders independently. Selection and recursive
settings survive folder and mode changes within the same authenticated client;
new login/project sessions cannot inherit them. The lower pane retains exact
per-source request IDs and outcomes even after removing and re-adding a path.

Selected folders discover nested supported sources, with a visible overlap
policy and warnings for skipped/covered inputs. Standalone image selections
remain individual assets; selected image folders retain the legacy sequence
definition, including direct hidden image frames with explicit warnings.
Unreadable traversal fails discovery and escaped frame symlinks are rejected.
The browser verifies and registers sources sequentially, showing partial
failures. Re-preview detects changed source checksums; a new source revision
gets a new request/asset identity, while unchanged retries resolve the original.

The isolated microscopy scenario checks mixed folders/files across directories,
keyboard range/toggle, column persistence/reordering/header sort, source
preview, per-source results, an intentionally lost post-commit response,
removal/re-addition, changed-source registration, mode retention, recursive
settings, logout isolation and narrow-popover bounds. Common-table checks
retain selection through local sorting and column order changes without new
observation queries. The legacy onboarding/refinement browser cases also run.

Captured and manually inspected light/dark Import at 1440×900, dark at 1280×800
and 390×820, plus the shared Registry list with scientific crop imagery.
Local screenshots are retained under `tmp/import-visual/`, including
`import-multiselect-light-1440x900.png`,
`import-multiselect-dark-1440x900.png` and
`review-registry-thumbnail-list-dark-1280x800.png`.

Limits remain explicit: source discovery is synchronous and bounded; working
selection/preview history is in authenticated-client memory rather than a
durable ingestion job; bulk registration is sequential and not atomic; source
registration does not schedule extraction. No representative large-ingestion
performance or restart/recovery guarantee is established by this fixture.

Final validation enabled both live Review and legacy beta cases:
`PELAGIA_TEST_REVIEW_UI=1 PELAGIA_TEST_WEB_BETA=1
./scripts/test_with_postgres.sh -q -ra` passed **1,062 tests**, with one JPEG XS
codec skip in 101.53 seconds. Existing TestClient/fork warnings remain. Contract
verification, both typechecks, production web build and whitespace checks
passed. The local development stack was restarted with its database/KV records
preserved; the active API advertises discovery/image support and the web proxy
responds successfully at port 5173.

## Import source context milestone — 2026-12-02

Single and recursive batch registration share collections, scan type, line-scan
geometry axis and source polarity controls. UI Unspecified is API null; the
application does not infer area/line type or polarity from image appearance.
Line scans require an explicit x/y geometry axis. This is separate from the
flatfield algorithm's axis/window parameters. Existing project collection names
are suggested through the scoped collection API; new tags reuse the existing
manifest/asset collection records.

Canonical asset metadata stores `collections`, `source_scan_mode`,
`source_foreground_polarity` and compatible `line_scan_geometry`. Frozen request
identity includes context. Old default-context registrations replay compatibly;
changed context requires fresh preview and registration intent. Existing
path/checksum registrations cannot be silently relabeled. A recursive batch uses
one explicit context; mixed populations require separate batches until
per-source overrides exist.

The browser workflow passed collection deduplication/catalog suggestions,
recursive line-scan registration, mode retention, a deliberately lost committed
response and exact retry after restoring context, area-scan single registration,
stale-preview invalidation, duplicate protection and independence from display
inversion. Manually inspected light at 1440×900, dark at 1280×800 and the 390×820
registration drawer under `tmp/import-context-visual/`. Existing source and
worker/preprocessing tests cover persistence, isolation and metadata use.

Registration schedules no image corrections. Generalized v2 extraction,
background/flatfield controls, Explorer parameter parity, post-registration
source-context revisions, per-source batch overrides and durable ingestion
recovery remain incomplete. No representative large-ingestion or full scientific
processing readiness claim follows from these tests.


Validation enabled the live Review and beta browser fixtures:
`PELAGIA_TEST_REVIEW_UI=1 PELAGIA_TEST_WEB_BETA=1
./scripts/test_with_postgres.sh -q -ra` passed **1,067 tests**, one JPEG XS codec
skip, in 139.20 seconds. All eleven current Review/Import/administration browser
scenarios and both beta cases passed; historical baseline capture remains
intentionally skipped. The focused source-registration suite passed sixteen
PostgreSQL cases. Contract verification, client/web checks, production build and
whitespace checks passed. These are workflow/regression results, not a
large-ingestion or processing-performance benchmark.

The local dev stack was restarted with its existing PostgreSQL/SkerryKV data.
The active API advertises all source-context fields, rejects anonymous preview
requests, and the port-5173 web proxy responds successfully.

## Shared workspace rail milestone — 2026-12-02

The shared left rail preserves the four-mode header while reusing existing
`WorkbenchPanes` resize/collapse/mobile behavior. Import has scoped roots,
navigation, and source filters; Process has loaded-asset search and kind
filters; Review keeps its existing authoritative filter rail; Export has
product/history navigation and loaded-history status; Administration has
desktop section navigation. Browser interaction checks remain pending, and no
Explorer or unsupported alternate-view parity is implied.

## Sidebar query-surface alignment — 2026-12-02

`docs/v2/sidebar-specification.md` supersedes the earlier navigation-only rail
description. The intended sidebar separates Browse (entity), Scope (population),
and Filters (server-side scientific query), with adaptable content and a
persistent footer for health/jobs/theme/inversion. Current Import/Process
controls are transitional, not complete population filtering. Frames, datasets,
telemetry, acquisition/processing runs, presets, collections/profiles,
taxonomy, descriptors, verified/model counts, and broad facets remain explicit
parity gaps. Export history status is currently scoped to loaded results.


### Sidebar query-surface implementation update

The [owner specification](sidebar-specification.md) is authoritative. All four
scientific modes share the rail structure and pinned system/preferences footer,
with independent scrolling, resize/collapse and narrow drawers. Queue state
reuses the existing layout poll rather than adding a request per rail.

Process now queries the entire project or Production-preferred asset population
with server search/kind filters, exact matching counts and kind facets. Page,
count and facets use one repeatable-read snapshot. Selection and focused metadata
remain separate from the visible page; filters are restored per authenticated
client. The first loaded-row filter implementation was replaced. Export's local
history status filter was removed until a complete server query exists; its
fifty-record history boundary remains explicit. Import uses filesystem source
navigation/scope and retains source editing in the inspector and selection in
the tray. Review retains its existing server-side scientific query and tools.
Administration uses desktop left section navigation.

The broader entity, scope, taxonomy/evidence/hierarchy and all-mode restoration
inventory remains incomplete. This update does not claim full acceptance of the
owner's sidebar specification. Browser captures under `tmp/left-rail-visual/`
cover light/dark desktop rails, narrow drawers and selection preservation during
server filtering.


Sidebar validation: the combined isolated PostgreSQL run with both browser
fixture families enabled passed **1,069 tests**, one JPEG XS codec skip, in
145.97 seconds. It includes twelve current Review/Import/administration/sidebar
browser scenarios and both beta cases; historical baseline capture is skipped.
A subsequent focused sidebar browser check passed in 8.25 seconds after adding
a clear error for older servers without complete-population query responses;
they cannot silently substitute loaded rows. Final client/web checks, contract
verification, production build and whitespace checks passed. Desktop light/dark
and mobile drawer screenshots were inspected under `tmp/left-rail-visual/`.
The development stack was updated with existing database/KV data, and the live
asset-query contract and web proxy were verified. These are regression/workflow
checks, not broad entity/filter parity or realistic-scale performance acceptance.

## Full-frame ingestion and fresh-video preparation — 2026-12-02

New v2 registration requires explicit scan mode and polarity without inferring
facts; inspection preview and exact legacy-default replays remain compatible. New inputs use full-frame ingestion
(`n_tile=1`); tiling requests and legacy queued jobs with `n_tile>1` fail
clearly, while historical tiled payloads remain viewable. Fresh-video workflows
require operator-visible extraction, background/preprocess, and segmentation
before refreshing refinement. No automatic refinement or promotion is implied.
The candidate-count prototype cap is replaced by explicit per-input byte and manifest budgets with bounded decoded batches. Full preset/Explorer/pipeline parity remains outstanding.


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

## Preset, Explorer and shell milestone — 2026-12-02

Process now asks for an explicit named preset and immutable revision. It no
longer presents automatic source preparation or the identity-refinement Build
flow as though those actions were a complete configurable pipeline. The Apply
control remains disabled and explains the missing versioned executor or
compatibility blockers. This is an intentional scientific-integrity gate: the
legacy mutable processing-series and identity executor do not consume the new
revision snapshot.

The Presets workspace and Explorer share the server-authoritative
`/v2/preset-options` field definitions. They can create named project presets
and append revisions with explicit correction intent and optional hard scan-mode
and polarity constraints. Source facts remain in Import. Project storage codecs
are shown as read-only resolution context, not editable preset parameters.
Only preprocessing, segmentation and ROI refinement are modeled; extraction,
background/flat-field generation, classification and exact correction/mask
artifact selection are labeled unavailable.

Explorer reads a selected frame directly from any active registered image, image
sequence or video, including assets with no processed frames, without
extraction, jobs, products or database frame records. It can
edit and save revisions, but the algorithm preview is disabled because the
legacy threshold endpoint cannot apply the complete preset snapshot. No overlay,
comparison or preset-to-production parity claim is made.

The shell rails now continue to the bottom frame. Process keeps its selection
basket under the center asset pane instead of spanning the filter and inspector
rails. The account control displays initials without a repeated username; the
duplicated source-files navigation and redundant context/status strips were
removed. Three focused browser scenarios re-passed in **8.92 seconds**, covering
preset selection/editing, raw Explorer preview and the cleaned shell in
representative light/dark layouts.
Raw source preview left the source asset at zero persisted frames.

The broad isolated run passed **1,109 tests** with one unavailable JPEG XS skip
in **158.68 seconds**, including enabled Review/browser beta coverage. Contracts,
web/client type checks and the production build passed. These checks establish
a bounded management/preview slice, not complete PelagiaView parity, production
processing or realistic-scale performance.

## Registered-source Explorer interaction — 2026-12-02

Explorer's Source pane now queries active registered image, video and image
sequence assets directly. It supports filename/collection/UUID search, cursor
loading and an explicit one-based source-frame control; a selected source stays
available when filtering removes it from the displayed page. The image stage
always renders the original-source endpoint, including for assets that have
derived frames, and source changes preserve unsaved recipe fields.

Focused acceptance used the real 480×320 microscopy source in light 1440, dark
1280 and narrow 390 captures. The direct-source browser flow passed in **8.02
seconds**; six backend source-preview cases passed. A mocked paging/filtering
interaction also passed, exercising UI selection and request behavior only.
Algorithm previews, overlays, comparison layers and production application
remain unavailable.

## Explorer shared-memory execution checkpoint — 2026-12-02

Explorer now runs modeled CPU stages through the production functions, using
exact normalized revision or unsaved draft settings. Stage selection includes
source, preprocessing, threshold, augmented mask and actual refined mask.
The inspector exposes candidate/refinement measurements, effective processing
polarity/inversion, counts and timings. Overlay geometry uses stage dimensions
and source crop origins. Source facts, stored revisions and preview results
remain distinct.

The focused real-browser workflow executes heuristic-v2 refinement over both a
registered microscopy still and an unprocessed video frame, preserves edited
parameters while changing sources, checks stage results, cancels an intercepted
replacement request without accepting its stale response, and saves the draft
as a new revision. Light/dark and narrow views remain part of running-app
acceptance. Raw source selection, search and pagination are preserved.

The view remains incomplete against full PelagiaView Explorer: artifact/model
binding tools, temporal processing, calibrated inspection, before/after and
historical-generation comparison, experiment publication and realistic-scale
acceptance are outstanding. The legacy `/live` storage-copy path is not used.

Validation for the memory-preview checkpoint: the broad isolated run passed
1,132 checks and skipped one unavailable JPEG XS codec test. Its shared-fixture
browser setup failure was corrected by copying the existing still to a separate
fixture source; the complete combined Review browser acceptance then passed in
49.03 seconds. Real PostgreSQL/API guards and scientific-record/blob nonmutation
passed focused tests. Contracts, client/web checks and build passed; actual
microscopy stage overlays were reviewed in light/dark layouts, with narrow
viewport coverage. This remains a bounded CPU-preview acceptance, not full
Explorer parity or production-worker readiness.

## Explorer realtime-capability review — 2026-12-02

[The detailed review](explorer-capability-review.md) records the source evidence,
legacy behavior, v2 gaps and interaction acceptance criteria. Original Explorer
has 250 ms threshold-stage auto-preview, richer Konva/layer/ROI comparison tools,
and project working preferences; its other major stages use explicit actions.
The v2 manual Run path does not restore even that threshold feedback loop.

The review also identified misleading candidate-only overlays on refined views,
nullable control/request mismatches, absent-stage ambiguity and a missing
completed-empty refinement view. These are scientific interpretation and
interaction gaps, not failures of the shared numerical algorithms. Preserve the
in-memory executor, read-only lifecycle, exact settings/provenance, authorization
and cancellation boundaries while completing the interactive workbench. Source
review did not revalidate the legacy application at runtime.

## Explorer v2 target and delivery plan — 2026-12-02

The owner-supplied [Explorer goal](explorer-goal.md) supersedes the earlier
[design options](explorer-design-options.md) as the product brief. The
[implementation plan](explorer-implementation-plan.md) sequences Develop,
configuration comparison, independent ROI populations, inferred correspondence,
Overview/sample evaluation, ML evidence and explicit operational integration
around one experiment state. It defines exact saved definitions early and
keeps temporary RAM products distinct from retained scientific records.

The target UI/architecture specifications now include Explorer as the fifth
primary mode. At this planning baseline implementation remained a manual-preview route under
the four-mode header; the implementation checkpoint below records the subsequent
shared-pane/state migration. Existing viewer/gallery/plot tools are reuse
candidates, not evidence that Explorer already supports their interactions.
See EXP-1–EXP-8 and EXP-P in the [requirements tracker](requirements-tracker.md)
for incomplete/outstanding gates. Historical four-mode acceptance notes above
remain historical evidence. This milestone updates documentation only; no new
runtime, visual, interaction or scale acceptance is claimed.

## Explorer v2 implementation checkpoint — 2026-12-02

Explorer is now the fifth primary mode and uses shared workbench panes,
rail/footer and the shared image viewer. Develop, independent configuration
comparison and a cached focused-input Overview share configuration/input state.
Named experiment definitions have immutable server revisions and explicit saves;
preview products remain temporary RAM artifacts. See the granular checkpoint in
[the tracker](requirements-tracker.md) and [ADR 0006](decisions/0006-explorer-session-runtime.md).

The source-only session path inspects registered video/still/sequence frames
without extracting permanent records and seeds reusable source arrays. Numeric
input events drive bounded previews. Exact source/configuration/product
identities keep last-good evidence honest through edits, cancellation and
failures. Inferred ROI correspondence, sample evaluation, advanced statistical
comparison, ML bindings, retained products and real Process handoff remain open.

The old manual-Explorer browser scenario is intentionally replaced by
`e2e/explorer-workbench.spec.ts`; source-search/cursor-paging coverage remains in
`review-visual.spec.ts`. Shared-viewer regression tests exercise a failed same-ID
refresh with changed origin/calibration, source-relative overlays and accepted
metadata/measurement reset. API tests separately verify authorization and the
absence of preview scientific writes.

The real-browser acceptance uses a tiny registered video and a unique 480×320
microscopy still, including threshold edits, candidate/refined image/mask
inspection, configuration locks/differences, ordered sample references,
Save/Reopen/CAS, mode return and explicit preset revision save. It verifies that
Compare/Overview do not launch the entire matrix. Source/preset compatibility
and complete numerical parity are tested separately; count or mask appearance
in these fixtures is not biological accuracy evidence.

Visual review found and corrected the oversized duplicate title, primary-style
secondary controls, clipped stage status, oversized checkbox and narrow lower
pane layout. Images remain central; left/right panes continue beside the
center-aligned lower pane. Physical calibration requires an explicit source
binding; uncalibrated data remains in pixels. The source/frame strip is still a
compact navigation/sample control, not the complete thumbnail-based temporal
filmstrip required by the goal.

Current captures are retained locally under `tmp/review-visual/artifacts/` as
`explorer-v2-light-1440.png`, `explorer-v2-dark-1280.png` and
`explorer-v2-dark-390.png`. The bounded
[synthetic benchmark](benchmarks/explorer-session-reuse-2026-12-02.md) supports
upstream reuse at 512²/16, 1024²/64 and 2048²/256 synthetic objects only. It does
not validate full-resolution real workloads, many configurations/samples,
external inference, multi-process cache routing or production concurrency.

Final checkpoint validation: the combined real-API browser run passed **25
scenarios**, with the historical detached-baseline capture intentionally skipped,
in **40.0 seconds** (42.20 seconds including the isolated fixture). This includes
Review gallery/plots/Registry/selection, Import/administration regressions,
Explorer source paging and the new workbench/viewer/state cases. Captures at
1440×900 light, 1280×800 dark and 390×820 dark were inspected after compactness
and contrast corrections. The isolated backend broad check passed **1,153
tests**, with four skips; subsequent focused parameter/capability checks passed
15 tests. API contract generation/check, client/web type checks and the final
web production build passed.
The test browser used installed Chrome because the matching bundled Playwright
headless executable was unavailable. These are scoped acceptance results,
not full-roadmap completion or realistic-scale validation.

## Contextual Explorer simplification — 2026-12-02

The owner superseded the fifth-header-mode proposal. The header again contains
Import, Process, Review and Export; Explorer remains addressable but launches
from Process/Presets and marks Process active. A Back to Process link preserves
its place in that workflow. The original goal is retained unchanged as a source
record; the UI/implementation standards and delivery plan reflect this decision.

Configuration actions and selected-stage parameters now occupy the shared left
rail. Source search/frame controls are collapsible, while the stage/view/product
controls sit above the central image rather than extending across both rails.
The inspector defaults closed. Automatic debounce/latest-wins behavior is
internal: live-update, timing and pause preferences are absent from the workbench.
Explicit retry and cancellation remain available. Pending/stale warnings and
images keep the same accepted scientific snapshot.

Explorer returns and displays structured warnings for declared preset scan-mode
or polarity mismatches. It does not rewrite acquisition facts. Production
compatibility remains strict; missing numerical polarity and missing auxiliary
correction/mask/model bindings remain explicit errors. The yellow minimum-field
message was unconditional guidance, not a failed validation of 20/255. It is now
neutral help, and switching to No correction clears incompatible inactive
bounds. Full-snapshot numeric validation uses the shared capability metadata so
hiding an invalid parameter in another stage cannot authorize a preview.

Review also corrected manual/automatic debounce races, disabled-stage execution
and uncomputed-stage status labels. These are interaction fixes, not additional
scientific algorithms or generalized production-worker integration. The shared
array recipe remains reusable by a future generalized worker, but Explorer is
currently its only executor adapter.


Validation for this follow-up: 26 combined real-API browser scenarios passed,
with one historical baseline capture skipped, in 39.8 seconds (fixture total
41.93 seconds). Targeted post-layout checks passed three scenarios in 13.9
seconds; the final Explorer viewport/rail-bounds recheck passed in 13.6 seconds.
The light 1440×900, dark 1280×800 and dark 390×820 screenshots above were
regenerated and inspected. The final mobile check verifies the product selector
and inspector button are within the viewport; desktop configuration buttons are
within their rail. The screenshots predate only a neutral help-text clarification.
The memory/runtime suite passed 26 tests; parameter fidelity passed nine;
preset/API PostgreSQL checks passed, including warning-only mismatches, missing
scan context, required polarity and zero durable preview writes. Client/web
checks and generated contracts passed. These scoped results do not establish
large-data performance or production-pipeline integration.

The final web production build passed after the help-text clarification.

## Shared numerical execution and durable I/O — 2026-12-02

This backend checkpoint replaces mixed segmentation/encoding execution with one
loaded-array operation and a compatibility serializer. Explorer and production
callers share the same numerical path. Preprocessing's legacy loading entry point
and refinement's decoder/result methods are also compatibility adapters. Existing
frozen identity generations keep their recorded storage format.

The new internal frozen frame-recipe contract runs through the existing worker
queue and registers immutable, fenced array products/checkpoints. It supports
project JPG/PNG image policy and lossless masks, source and selected correction
bindings, exact retry, scoped product reads and explicit typed legacy migration.
The [runtime decision](decisions/0007-durable-array-io-and-compatibility.md)
distinguishes these tested backend contracts from UI and production-workflow gaps.
No new controls or feature-parity claim accompany this checkpoint. Generic
products still require preset-driven Build Run, observation/profile/Review and
archive integration; large real scientific workloads remain unvalidated.

Validation for durable I/O: **1,205 backend tests passed**, four skipped, in
104.02 seconds; final focused durability checks passed **49**, followed by
**19** overlapping retained-job/worker checks. The focused real-API browser smoke
passed **four** Explorer, Review, shared-viewer and source-paging scenarios in
17.7 seconds. No UI layout changed in this checkpoint. Contract and whitespace
checks passed. Correction persistence was compared with direct numerical output
using PNG for mean backgrounds, area/line flatfield profiles and nominal
background fitting. The test sizes do not establish real-workload throughput,
external Oracle availability, or complete production-workflow migration.


## Explorer corrections and isolated presentation — 2026-12-03

The former flatfield artifact error exposed a real GUI gap: prior no-correction
acceptance did not establish a complete flatfield workflow. The new
`CorrectionInputs` tool supplies explicit support frames and direction. It
never derives a scientific support population from acquisition type or an
unreviewed temporal-window default. Duplicate sample frame identities require
resolution rather than silently weighting a frame twice.

| Interaction | State | Evidence |
|---|---|---|
| Registered image to corrected preview | implemented, tested | Real API, GUI registration and configuration; flatfield columns and rows, explicit current-frame/sample support |
| Corrected segmentation/refinement and saving | implemented, tested | Manual threshold and identity refinement; Save Experiment, Save Preset, reopen exact support direction; switch to mean background and None, save new experiment revision |
| Minimal Explorer viewport | implemented, tested | Pelagia Explorer header and back-to-presets link; omitted mode navigation/project selector/application footer, account menu retained |
| Shared rail and Preferences | intentionally replaced, tested | Footer theme/inversion controls removed from every mode via shared component; Preferences owns theme, inversion and text size |
| Text scale persistence | implemented, tested | Small/Medium/Large measured root size; dark/large survives reload and Review navigation; no full-page horizontal overflow at desktop |
| Real workload / complete legacy feature parity | unverified, outstanding | Small microscopy still/video fixtures establish interaction correctness only; full Explorer goal remains tracked separately |

The GUI correction test uses UI actions for registration, recipe editing,
correction binding and saving; no hidden API write supplies the correction.
Scientific previews remain RAM-only; saved definitions store references, not
preview products. The backend suite passed **1,217** tests (four skips), with
focused production-finalizer and correction-contract checks also passing.

Browser evidence and inspected captures are under
`tmp/review-visual/artifacts/explorer-corrections-{light-1440,dark-1280,dark-390}.png`.
The light/dark desktop captures use a microscopy profile correction; the narrow
viewport uses the shared controls drawer and horizontal stage strip. A background
made from the same single frame intentionally subtracts the specimen too; this
is an explicit experimental choice, not an automatic or recommended calibration.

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


## Centered correction-window acceptance — 2026-12-03

The prior GUI correction-support design did not match the intended workflow.
It has been replaced with one **Correction window** input. The comparison
sample no longer determines calibration support; a window follows the focused
frame automatically. Width 1 uses that frame, width 3 uses its immediate
neighbors, and source boundaries clip without shifting. Flatfield direction
comes from the production configuration. Presets retain the window setting.

The live dev API was also stale: read-only `/openapi.json` inspection showed an
`extra=forbid` preview request with no `correction_input` property, explaining
the screenshot's 422. Its original process/environment was preserved while
refreshing only the API; the updated schema now accepts windows. No source,
database, blob store or worker reset was performed. The client now exposes
FastAPI validation details and the error appears above the scientific image.

| Interaction | State | Evidence |
|---|---|---|
| 2048×2048 video preprocessing | tested | GUI registers a five-frame MJPEG fixture; mean background width3 at first frame records indices [0,1], next frame records [0,1,2]; flatfield uses the same window |
| Window 1 and invalid input | tested | Flatfield width1 records only the focused frame; width0 disables Preview now and presents a validation message; restoring width3 succeeds |
| Save/reopen and preset | tested | Experiment restores `{method,window_size:3}`; preset response contains `correction_window_size:3` |
| Correction controls | intentionally replaced, tested | Single numeric window; no current-frame/sample/direction controls; legacy explicit definitions remain readable |
| Applicability warning | tested | Warn-only type mismatch remains experimental; one warning per asset rather than a repeated warning for every support frame |
| Scientific workload completeness | incomplete / unverified | Five full-size frames establish this interaction path; full scientific movie throughput, broad Explorer parity and production preset execution remain separate gates |

Focused backend acceptance: **77 passed**, one existing deprecation warning.
Inspected actual microscopy captures at 1440×900 light, 1280×800 dark and
390×820 dark in `tmp/review-visual/artifacts/explorer-window-*.png`. The source
resolution is 2048×2048 throughout; display fitting changes only presentation.

Final browser acceptance passed **six Playwright checks** in 23.1 seconds
(26.56 seconds with isolated API/database setup): the 2048 video/window GUI
workflow, existing Explorer save/reopen/stale/cancellation workflow, shared image
coordinate test, display-preference persistence and two API-error checks. Final
web diagnostics report zero errors/warnings; client type and generated-contract
checks passed. The dev API has been refreshed to serve the current code.


## Segmentation presentations and augmentation stack — 2026-12-03

The fixed-size correction window now shifts to fit source boundaries (width 5
at frame 1 uses frames 1–5). Insufficient sources fail explicitly; the previous
clipped policy is intentionally replaced. Source and API tests cover interior,
first/last, even and insufficient-window cases, with a 2048×2048 GUI movie fixture.

| Interaction | State | Executed evidence |
|---|---|---|
| Binary threshold | tested | Dropdown renders the threshold image without geometry/red overlay |
| Red threshold overlay | tested | Preprocessed frame retained; canvas checks verify every opaque mask pixel is red, background is transparent, display opacity 0.42 |
| Segmentation bounding boxes | tested | Candidate count matches drawn rectangles; x/y account for crop origin 12/8 on a 420×280 processed frame |
| Display-only switching | tested | No processing requests after acceptance; held-request test confirms a pending canonical request is neither aborted nor duplicated by view changes |
| Augmentation stack | tested | New stack empty; duplicate dilates added, selected layer iterations changed, disabled, reordered and removed; independent parameter definitions are preserved |
| Persistence | tested | Save/reopen experiment retains stack; Save Preset matches its ordered definition; legacy pixel parity covered by backend tests |
| Parameter validation | tested | Hidden/saved/disabled layers validated; empty numeric entry remains invalid; operation-specific popover replaces the full morphology form |
| Keyboard/narrow/theme behavior | tested | Escape dismisses parameter popover; light 1440×900, dark 1280×800 and 390×820 captures inspected; no full-page horizontal overflow |
| Full parity and realistic workloads | incomplete | These interactions are validated on fixtures; complete comparison/correspondence, ML bindings and long-running production integration remain tracked separately |

The UI uses shared `ScientificImageViewer` for frame views and the reusable
`AugmentationStack` inside `PresetSettingsEditor` in both Presets and Explorer.
A bounded segmentation frame response supplies preprocessed/threshold/augmented
images plus geometry without generating crop renditions; ROI gallery remains
explicit. Candidate coordinate origins and accepted-image stale identity are
preserved. Independent review found one pending-request duplication issue;
its canonical in-flight guard was re-reviewed clean and both affected Explorer
scenarios passed after the fix.

Validation: **1,227 backend tests passed**, four skipped, in 178.84 seconds, with
two existing deprecation warnings. The broader browser/helper set passed
**14 Playwright checks** in 32.5 seconds before the reviewed scheduler improvement;
its focused regression repeat passed two scenarios afterward. Production build,
Svelte diagnostics, client types, contracts and whitespace checks passed.
Captures: `tmp/review-visual/artifacts/explorer-segmentation-{binary-light-1440,
overlay-light-1440,boxes-dark-1280,dark-390}.png` and
`explorer-augmentation-layer-dark-1280.png`. These results establish this scoped
workflow, not feature parity or real-dataset throughput.

The final GUI persistence repeat also passed after adding an explicit Save Preset
round-trip assertion and explicit operation choice before Add: one
segmentation-stack scenario in 12.0 seconds (15.43 seconds including the
isolated fixture). This includes the held-request
guard, pixel checks, crop alignment, duplicate-layer editing and both save
paths. Final dev API readiness verified the new segmentation frame contract.


## Polarity, history-safe correction and actual AVI validation — 2026-12-03

The earlier uncorrected-frame diagnostic did not reproduce PelagiaView's workflow.
The correct comparison includes background/flatfield correction before inversion
and thresholding. Code/history inspection confirms inversion gating changed to
use registered foreground facts; its position after correction did not move.
The camera's mistaken `bright` fact skipped inversion. Active AVI metadata is
now corrected from the user's explicit acquisition confirmation.

| Interaction / verification | State | Executed evidence |
|---|---|---|
| Source labels | tested | Acquisition controls/preset compatibility/summaries distinguish light-field→invert from dark-field→keep without redefining stored enum values |
| Mask display preference | tested | Toggling account image inversion leaves augmented/threshold mask pixels and CSS orientation unchanged; photo display still inverts |
| Frozen-context GUI correction | tested | Disabled direct fields → explicit Correct acquisition facts → reason → checksum-verified successor → sticky selection/new Explorer source; old history shown as superseded with no restore action |
| Normal archive/restore | tested | Ordinary archives still restore through inspected detail; superseded archives remain protected |
| Raw and processed source lifecycles | tested | Original source checksum/path retained; old processed frames remain attached to predecessor; new registration has no derived products/jobs |
| Legacy scientific order | tested | Production flatfield helper and stored-profile preprocessing match new RAM contract; exactly one inversion before threshold; paired acquisition masks agree |
| Actual camera frame | inspected | 2048×2048, flatfield window 1/min 25/max 255, manual 100 and active 3×3 dilation yield sparse foreground targets and larger augmented regions |
| Exhaustive scientific acceptance | unverified | No whole-AVI run, detector recall, ML evidence or realistic-scale throughput claim follows from these checks |

Actual diagnostics: `tmp/review-visual/artifacts/camera1-101-legacy-order-`
`{preprocessed,threshold_mask,augmented_mask}.png`. The threshold contains 30,430
foreground pixels; augmentation contains 71,929. These are actual source pixels,
not fixture imagery. Registration-correction UI capture:
`tmp/review-visual/artifacts/import-acquisition-correction-light-1440.png`.

Broad backend validation: **1,238 tests passed**, four skipped, in 125.68 seconds;
two existing deprecation warnings. Five affected GUI flows passed in 25.4 seconds
(27.88 seconds including fixture setup), including the real-API correction path
and display-polarity assertions. Final Svelte/build/contract checks and repeated
normalization-guidance evidence accompany this checkpoint. Source data repair
updated 25 pristine registrations and verified all 26 active AVIs as line_scan/y
and light-field, preserving original files and the first AVI's 1,013 old frames.

Final affected-GUI acceptance passed **five scenarios** in 25.2 seconds
(28.24 seconds including isolated setup), including read-only normalization
guidance, binary-mask display inversion, context correction and ordinary
archive/restore. Final build, Svelte diagnostics (zero errors/warnings), client
types, generated contracts and whitespace checks passed. The running dev API
was refreshed with the audited correction/history guards; all 26 active AVI
contexts were rechecked after the data repair.

### Explorer error recovery and outline semantics — 2026-12-03

| Capability / interaction | Status | Evidence |
|---|---|---|
| Detection and padded crop rectangles | implemented, tested | Red solid detections; dark yellow solid crops, with source-origin projection and recorded clipping. Compared v1 `frameCanvasOverlays`; shared v2 viewer supports explicit solid styling while retaining existing defaults |
| Outline legend / light-dark-narrow layouts | visually inspected | `explorer-segmentation-outlines-light-1440.png`, `explorer-segmentation-boxes-dark-1280.png`, `explorer-segmentation-dark-390.png` in `tmp/review-visual/artifacts/` |
| Restored mixed augmentation draft | corrected, tested | Browser session seeded with all retired controls plus an explicit stack; reload retains stack, sends no retired controls and receives successful segmentation preview |
| Legacy augmentation recipes | intentionally migrated in editable drafts | Complete legacy-only snapshots translate to ordered layers; explicit empty stack remains authoritative; malformed/incomplete input stays invalid. Historical server revisions are preserved |
| Source revision warning | implemented, tested | Actionable inline Refresh input binding, independent of collapsed Source input; screenshot `explorer-source-binding-recovery-light-1440.png` |
| Retry / source provenance | tested | Failed explicit source refresh preserves old focused identity; successful retry updates it and resumes preview. Sample references remain untouched |
| Broader Explorer parity | incomplete | These bounded checks do not establish correspondence tools, ML evidence, complete workflow parity or realistic-scale performance |

Validation: two Explorer GUI scenarios passed (26.3 s), nine client unit cases,
ten backend preset cases and one shared-viewer browser regression. The GUI test
uses real API processing of a representative microscopy fixture, not the full
camera AVI population. Screenshots were inspected in light/dark and narrow
layouts; no full-dataset processing or scientific recall claim is made.

### Single-image ROI refinement gallery — 2026-12-03

| Capability | Status | Evidence / limitation |
|---|---|---|
| Previous image/mask pair tiles | intentionally replaced | One image-forward crop with overlay; optional raw candidate/refined mask views remain available |
| Refinement change overlay | implemented, tested | Exact crop-aligned foreground differences: green additions, red removals, transparent retained/background. Primary candidate baseline is explicit, including merge keepers |
| Refinement inspection | implemented, tested | Shared viewer retains RGBA bytes and displays exact seed identity/change/relationship context; a change PNG cannot be downloaded as a binary masked ROI |
| Split / merge visibility | implemented, tested | Tiles show recorded split parents/children and reconciliation-consumption counts; inspector exposes exact IDs. Connected-component counts are explicitly separate evidence |
| Population completeness | implemented, tested | Original/returned/synthetic/consumed totals and unresolved candidate IDs; no position-based correspondence |
| Render refusal | implemented, tested | Base image prioritized; missing optional overlays are explicit, measurements remain available |
| Light / dark / narrow | visually inspected | Real heuristic microscopy galleries at 1440×900, 1280×800 and 390×820; `explorer-roi-refinement-real-{light-1440,dark-1280,dark-390}.png` under `tmp/review-visual/artifacts/` |
| Remaining scientific workbench parity | incomplete | Full configuration correspondence, interactive lineage navigation and full-movie-scale validation remain outstanding |

Backend validation includes actual production residual-discovery and overlap
reconciliation outputs, exact change colors/counts, expanded crop alignment,
dropout accounting and render budgets. Public HTTP acceptance verifies the new
typed fields are not stripped by response serialization. GUI acceptance covers
real heuristic masks and, separately, explicitly synthetic recorded relationship
labels. This does not establish biological detection accuracy or production
readiness.

Final ROI milestone checks: three Explorer GUI scenarios passed in 31.0 seconds,
the shared-viewer browser regression passed, Svelte reported zero errors/warnings,
and build/client types/generated contracts passed. The running dev API was
refreshed with the typed ROI change/relationship response fields. Full-AVI
performance and interactive lineage navigation remain unverified/outstanding.

### Explorer preset naming and locking — 2026-12-03

The configuration rail now exposes **Save preset…**. Its dialog names a new
server preset and defaults **Lock configuration after saving** on. Success
renames/binds/locks the matching draft; cancel or failure leaves it unchanged.
Saved scientific revisions remain immutable, while Clone starts an editable
configuration. Appending a revision remains a separate explicit inspector action.

Implemented and browser-tested: cancel without writes, failed save without lock,
successful named server save, disabled locked controls, session reload, clone
with original lock preserved, and preset-library availability. Screenshots
`explorer-save-preset-light-1440.png`, `explorer-save-preset-dark-390.png` and
`explorer-preset-locked-light-1440.png` are under `tmp/review-visual/artifacts/`.
The dialog's light/dark contrast and narrow layout were visually inspected.

Acceptance: four affected Explorer scenarios passed (38.8 s), including the
existing correction-window and augmentation preset-save workflows. A final
naming/lock repeat also verified initial keyboard focus/selection (6.8 s).
Final build and Svelte diagnostics passed with zero errors/warnings.

### Independent comparison previews — 2026-12-03

| Interaction | Status | Evidence / limit |
|---|---|---|
| Locked non-active baseline preview | implemented, tested | Each Compare panel has Preview now; baseline executes with its own recipe, preserving lock and active copy |
| Whole checked comparison refresh | implemented, tested | Preview compared runs configurations sequentially against current data in the bounded RAM session |
| Pending/error/retry display | implemented, tested | Per-panel progress and error, plus explicit retry; global/cell cancel addresses actual request and queue |
| Stale scientific identities | preserved, tested | Source switch requires fresh results; obsolete results remain withheld, latest identity guards reject late writes |
| Failure/cancellation scheduling | corrected, tested | Neither causes automatic retries or continuation of cancelled queued work |
| Light/dark/narrow layout | visually inspected | `explorer-compare-locked-light-1440.png`, `explorer-compare-locked-dark-1280.png`, `explorer-compare-locked-dark-390.png` under `tmp/review-visual/artifacts/` |
| Comparison parity | incomplete | First three checked configurations remain the visible comparison subset; correspondence/matrix evaluation and full-scale experiments remain outstanding |

Focused browser acceptance uses a real microscopy source and distinct thresholds
103/113, including a locked baseline that remains non-active. Simulated request
failure/cancellation cases verify error ownership and queue retirement. This is
preview execution through the existing RAM worker, not production job submission.

Final acceptance: five Explorer GUI scenarios passed (39.6 s), including prior
ROI changes, preset naming/locking, augmentation view switching and saved exact
input experiments. Build and Svelte checks passed with zero errors/warnings.

### Automatic comparison previews — 2026-12-03

Preview now and Preview compared are intentionally replaced by automatic
focused-frame updates. Compare schedules checked configurations sequentially,
including locked references, and retains current results instead of rerunning
them. Panels show queued, updating, current and error states; Retry appears only
for failed/cancelled work. Normal mode changes and display-only mask variants
must not produce redundant scientific requests.

Acceptance covers automatic source refresh for both compared configurations,
editing B without recomputing A, preserved baseline lock/active selection,
isolated failed requests without a retry loop, cancellation of the remaining
queue, and resuming cancelled work through Retry. Existing ROI, correction-window,
augmentation, naming/locking and saved-experiment flows are also exercised.
Large sample matrices and realistic full-movie throughput remain outstanding.

Final automatic-update acceptance: six GUI scenarios passed (53.6 s), including
the real 2048-pixel correction-window workflow and real heuristic ROI overlays.
Build and Svelte checks passed with zero errors/warnings. Updated
`explorer-compare-locked-{light-1440,dark-1280,dark-390}.png` screenshots were
inspected and contain no manual preview controls. Cancel/Retry recovery is
covered separately from normal automatic updates.

### Explorer navigation simplification and linked frames — 2026-12-03

| Original / requested interaction | State | v2 behavior and limits |
|---|---|---|
| Frame zoom and pan | implemented, viewer tested | Shared scientific viewer in both full-frame modes; no image stretching |
| Matched comparison viewport | implemented, viewer tested | One exact source-pixel rectangle, including unequal crops and pane sizes; missing crop coverage remains blank |
| Source-frame display preference | intentionally replaced, tested | Original pixels are never display-inverted by account preference; derived intensity products still honor it |
| Preset selection/naming/actions | implemented | One inline list with name/select field and contextual save/lock/clone/remove; saved presets use a named picker |
| Source selection | implemented | Expanded asset/frame picker persists across stages, no search or repeated Source input sections |
| Overview / inspector / experiment UI | intentionally replaced | Develop and Compare remain; backend definitions/history are retained for compatibility |
| Preview state / manual preview controls | intentionally removed | Automatic updates, scoped failure/cancel and retry remain in the image workspace |
| ROI populations | preserved | Independent paged populations with candidate-relative added/removed pixels and recorded split/merge evidence; no false index correspondence |
| Full scientific parity | outstanding | Multi-frame evaluation, cross-configuration object correspondence, advanced evidence and realistic workload validation remain open |

This milestone changes the current interface contract; preceding historical
screenshots and dialog descriptions do not describe the new navigation.

Acceptance: eight distinct integrated GUI workflows passed across focused runs,
including named save/copy/revision behavior, persistent source pagination,
source comparison with inversion enabled, linked wheel/drag interaction and
locked-reference automatic recomputation. Seven passed in the main run; the
extended save and corrected comparison tests passed together, followed by a
successful 2048-pixel correction-window repeat. These overlapping runs are not
additive coverage. Three dedicated viewer tests cover metadata/pixel coherence,
exact linked rectangles across unequal crops/pane sizes and standalone behavior.

Inspected current light 1440×900, dark 1280×800 and narrow 390×820 screenshots
under `tmp/review-visual/artifacts/`: `explorer-v2-light-1440.png`,
`explorer-compare-locked-{light-1440,dark-1280,dark-390}.png`, and
`explorer-window-dark-390.png`. Screenshot capture waits for resize paints;
the narrow browser checks confirm one header and no document overflow. Svelte
check has zero errors/warnings; the production web build passed. Realistic
full-movie performance and the outstanding scientific comparisons above remain
unverified.

Legacy reference checked: `../PelagiaView/src/lib/components/ExplorerPage.svelte`
uses `KonvaImageCanvas.svelte` for scientific images, draggable content and zoom
controls. V2 retains those basic image interactions through its shared viewer
and adds exact linked source extents; this does not establish complete Konva
feature parity. Final dedicated viewer rerun: three tests passed (2.4 s).

### Process/Import data populations and Oracle evidence — 2026-12-03

Current interaction changes supersede the independent Preset Library and the
old Import Open/Use actions.

| Feature | Status | Evidence / remaining scope |
|---|---|---|
| Process Assets/Presets data switch | implemented | Same center pane and inspector; three renderers each; old route redirects |
| First source imagery | implemented | Bounded raw thumbnail renditions, lazy shared cache and inspector preview |
| Selection appearance/behavior | implemented | Focus tint, sticky processing outline, Shift/click-again/Space behavior |
| Metadata/columns | implemented | Whitelisted recorded facts drive inspectable media values and configurable lists |
| Scrollable run basket | implemented | Overflow owned by lower pane rather than document |
| Import nested tree | implemented, browser tested | Disclosure, Add/double-click, sticky visible-range selection |
| Import preview context | implemented, browser tested | Main-pane live verification, bulk/per-source required facts, real isolated registration |
| Explorer Oracle evidence | implemented, browser tested with fake remote | Manual sealed-model Run, per-ROI images/scores/evidence, stale-response withholding, unavailable/errors |
| Supported preset application | implemented, backend tested | Frozen registered-source CPU recipes, immutable per-frame checkpoints and product browser |
| Full original Registry/Review production parity | outstanding | New recipe checkpoint products are not yet Review preferred-generation observations |
| Full-scale inference/production | outstanding | Live Oracle service unavailable; huge evidence galleries and movie throughput not validated |

Original PelagiaView import/context and Oracle Explorer were checked as workflow
references. Current tests do not establish complete legacy scientific parity.

Final acceptance: 12 distinct current GUI workflows passed across focused runs,
including the existing seven Explorer workflows and the actual preset-run →
recorded-products → image-inspection flow. The Oracle test used real Pelagia
routes and a deterministic remote fake. Final sidebar/view navigation no longer
tracks request progress as a reactive dependency, and late project/thumbnail
replies are discarded. Original import form-based visual scenarios still need
migration in the historical test inventory; current tree/context registration
has replacement coverage and no full-suite claim is made.

Inspected current screenshots in light, dark and narrow layouts, including
`process-presets-filmstrip-light.png`, `process-presets-thumbnail-light.png`,
`process-products-dark.png`, `import-tree-dark-390x820.png`, and
`explorer-oracle-evidence-light-1440x900.png` under `tmp/review-visual/artifacts/`.
The compact Import tray respects a 112 px maximum while retaining shared pane
resizing. Twelve GUI scenarios are not evidence of full scientific parity or
realistic-scale throughput. Backend regression suite: 104 passed, plus an
additional overlapping API-override/population run (21 passed); shared viewer:
3 passed. Svelte/build/contracts/whitespace checks passed.
