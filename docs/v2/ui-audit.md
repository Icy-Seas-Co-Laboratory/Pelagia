# Pelagia v2 UI baseline audit

This is a read-only baseline, recorded before any remediation. It distinguishes
normative requirements from observed implementation. The normative sources are
the supplied `PELAGIA_V2_UI_STANDARD.md` (visual/interaction requirements) and
`PELAGIA_V2_IMPLEMENTATION.md` (architecture and mode contracts). The legacy
comparison is the sibling `PelagiaView` checkout at commit
`14b350734d7444150709182f9b871354b82e209e`; the v2 checkout inspected was at
`1cccfb6e95dc8afb38ab5a4aa1250f2553b95908`. No running-app screenshot or
interactive browser test is claimed by this document.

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

## Release-gate checklist still outstanding

The source standard requires evidence, not compilation alone. Before calling the
Review vertical slice beta-ready, capture the real app at 1440×900 and
1280×800 in light and dark themes using representative mixed-aspect ROI data,
labels, masks and metadata; exercise fit and original-pixel scaling, pane
resize/collapse, selection persistence, full inspection, image coordinate
alignment, loading/error/empty states and narrow layout. Add deterministic
Playwright interactions and visual snapshots, inspect them manually, and report
device/dataset/network plus duplicate-request findings. The current source
inventory does not establish those gates.

## Representative fixture note

The repository contains the legacy visual capture above but no claim is made
that it is a suitable scientific-data fixture. For deterministic automated
coverage, use sanitized mixed-aspect ROI crops with explicit source dimensions,
bounding boxes, masks, calibration-present and calibration-absent records, and
immutable generation IDs. Keep the fixture separate from runtime data and
include provenance needed to distinguish source pixels from derived products.
