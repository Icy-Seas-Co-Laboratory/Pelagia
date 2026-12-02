# Pelagia v2 UI audit and Review acceptance

The parity matrix records the source state before remediation. The normative sources are
the supplied `PELAGIA_V2_UI_STANDARD.md` (visual/interaction requirements) and
`PELAGIA_V2_IMPLEMENTATION.md` (architecture and mode contracts). The legacy
comparison is the sibling `PelagiaView` checkout at commit
`14b350734d7444150709182f9b871354b82e209e`; the v2 checkout inspected was at
`2b19c56` (the maintained v2 baseline; the pre-remediation comparison remains
`1cccfb6e95dc8afb38ab5a4aa1250f2553b95908`). The acceptance notes below cover
the subsequent Review implementation and explicitly retain open gates.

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
| Server query | Source, exact generation and mapped run-result scopes. Server search, method facet and filter, recorded/area order, and cursor for immutable versioned ROIs. | Client-backed filters and paged ROI/frame browsing | Frozen all-matching selections, richer scientific filters and facets across additional record types remain. |
| Gallery, Table and selection | Review gallery with Fit, Original pixels and Normalize height. Table rows contain adjustable authenticated previews. Both share focus, UUID selection and range navigation. | Fit/original-pixel ROI gallery, scaling and dense scientific navigation | Physical scale, frozen membership and large-catalog virtualization remain. |
| Scientific image inspection | ROI viewer includes adjacent navigation, Fit/1:1 continuity, mask and measurement interactions. Plot points can open their exact ROI, including beyond the current gallery page. | Konva viewer, overlays, scale/readout, downloads, provenance inspector | Frame sources, comparison layers and calibrated units remain open. |
| Shared lower pane / filmstrip | Process lower basket is shared-workspace aware | Frame browser filmstrip and related context | Basket parity only; real frame filmstrip and telemetry/trace plots remain |
| Processing | Run preview/submit/polling and reusable refinement generations | Processing controls with source/frame/ROI context | Upstream extraction, preprocessing, segmentation, optional inference and preset revisions remain |
| Review Registry | Annotated image gallery or list, project label hierarchy, exact label filtering, revision-backed assignment, searchable label picker, 1–9 shortcuts and auto-advance | Registry taxonomy trees and assignment, model evidence, descriptors, geometry filters, similarity and dataset transfer | Standard vocabulary management and counts, verification, descriptors, model evidence, bulk review, Registry SQLite and datasets remain open. |
| Export | Exact selected geometry export and generation preview | Scientific products with configurable fields and formats | Selection/transformation/format wizard, multi-generation products and durable scalable exports remain |
| Scatter and clustering | Shared Plot view with numeric ROI axes, units, sample/missing counts, source or seeded k-means colors, point inspection and brush transfer | `ClustersPage.svelte` supports feature-space sources, PCA scatter, embedding and similarity workflows | Scalar scatter present. Embedding/PCA/UMAP, durable analysis and density views remain open. |
| Explorer and other analytical views | ROI scatter and geometry export summary | Explorer live preview, overlays, comparisons and frame/telemetry plots | Explorer, generation comparisons and frame/telemetry analytical views remain open. |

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

- Frozen all-matching selections and queries and facets across additional
  scientific record types.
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
