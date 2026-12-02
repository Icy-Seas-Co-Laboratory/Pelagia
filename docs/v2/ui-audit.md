# Pelagia v2 UI audit and Review acceptance

The parity matrix records the source state before remediation. The normative sources are
the supplied `PELAGIA_V2_UI_STANDARD.md` (visual/interaction requirements) and
`PELAGIA_V2_IMPLEMENTATION.md` (architecture and mode contracts). The legacy
comparison is the sibling `PelagiaView` checkout at commit
`14b350734d7444150709182f9b871354b82e209e`; the v2 checkout inspected was at
`1cccfb6e95dc8afb38ab5a4aa1250f2553b95908`. The acceptance notes below cover the
subsequent Review implementation.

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

## Parity matrix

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
| Review query scope / preferred generation | partial | `review/+page.svelte:21-70, 226-301` | Preferred generation and retained-generation label are present; only loaded observations are filtered and sorted (`:328`), with no frozen server-side selection or historical comparison workflow. |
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

## Review reference implementation

- Fit uses uniform, uncropped tiles. Original pixels uses retained crop
  dimensions at a common scale. A labelled thumbnail proxy or fit fallback
  covers unavailable original-size images or missing geometry. Keyboard and
  pointer selection share the same loaded result order across Gallery and Table.
- The filter and inspector dividers take pointer and keyboard input and save
  widths locally. The gallery and both rails have independent scroll areas. On
  narrow screens, the two rails open as drawers.
- The inspector shows the immutable crop, frame geometry, record identifiers,
  generation provenance and human annotation history. Review remains scoped to
  one preferred or explicitly retained generation at a time.
- The native dialog uses crop coordinates for zoom, pans, measurements, a pixel
  scale bar, and composable detection bounds and mask overlays. Original-size
  PNGs, masks, masked ROIs and annotated ROIs can be downloaded. Annotated and
  masked PNGs are display derivatives. The retained observations and masks are
  immutable.

## Running-app acceptance

The opt-in browser suite runs the SvelteKit app, a local FastAPI instance, an
isolated PostgreSQL project, and a real versioned refinement worker. The visual
fixture contains 36 mixed-aspect crops from a 1,280×841 copy of Gordon T.
Taylor's diatom micrograph in the NOAA Corps Collection. The masks are derived
by thresholding for display validation. The sample label is fixture data.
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

- Server-side frozen selections, whole-generation facets and query-backed
  sorting. Current search, sorting and range selection cover loaded observations.
- Frame, telemetry and Registry browsing, filmstrip and plot renderers, and
  cross-generation comparison with explicit correspondence.
- Calibrated units, source-variant switching, independent mask outline/exclusion
  layers, persistent measurement and revision-backed geometry or evidence edits.
- Shared workbench patterns for the remaining modes, Explorer, actionable system
  status, and the remaining Import, Process and Export workflows in the matrix.
- Large-catalog testing over a production-like network, calibrated-image
  fixtures, and visual coverage of error and empty states across the other modes.
