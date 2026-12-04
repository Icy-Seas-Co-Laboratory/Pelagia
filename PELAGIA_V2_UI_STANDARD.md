# Pelagia v2: visual and interaction standard

**Status:** Normative companion to `PELAGIA_V2_IMPLEMENTATION.md` for frontend design and implementation. This document governs the visual language and interaction fidelity; the main implementation specification governs backend architecture, scientific integrity, security, and data lifecycle. If an existing implementation diverges, audit and correct it incrementally. Do not rebuild the backend or discard functioning UI features merely to change appearance.

## 1. Intent and reference implementation

Pelagia is a modern, desktop-first scientific imaging workbench, not a website, SaaS dashboard, or generic CRUD application. It should feel like a coherent instrument for inspecting, comparing, measuring, annotating, and processing large scientific image collections. Its aesthetic is precise, quiet, compact, and image-forward. It should feel responsive under sustained scientific work, not merely look attractive in an empty screenshot.

Preserve the visual and interaction DNA of PelagiaView v1 while adopting the v2 four-mode architecture with contextual Explorer. Use the sibling `../PelagiaView` checkout if available; otherwise inspect these references on the PelagiaView main branch and pin the inspected revision for the audit:

- [Visual baseline screenshot](https://github.com/Icy-Seas-Co-Laboratory/PelagiaView/blob/main/docs/assets/roi-browser.jpg): actual legacy ROI gallery, filters, compact toolbar, selected-image inspector and scale bar. The source documentation identifies it as an illustrative cached-state capture, not a performance benchmark.
- [workbench.css](https://github.com/Icy-Seas-Co-Laboratory/PelagiaView/blob/main/src/workbench.css): authoritative legacy design direction; continuous surfaces, restrained borders, semantic light/dark tokens, compact type and controls.
- [app.css](https://github.com/Icy-Seas-Co-Laboratory/PelagiaView/blob/main/src/app.css): legacy styles; selectively preserve behavior, not historical overrides or card-heavy layouts.
- [RoiBrowserPage.svelte](https://github.com/Icy-Seas-Co-Laboratory/PelagiaView/blob/main/src/lib/components/RoiBrowserPage.svelte), [FrameBrowserPage.svelte](https://github.com/Icy-Seas-Co-Laboratory/PelagiaView/blob/main/src/lib/components/FrameBrowserPage.svelte): fit/original-pixel gallery behavior, scaling, selection, inspectors, telemetry filters, exact record provenance and frame context.
- [KonvaImageCanvas.svelte](https://github.com/Icy-Seas-Co-Laboratory/PelagiaView/blob/main/src/lib/components/KonvaImageCanvas.svelte), [imageRenderSpec.ts](https://github.com/Icy-Seas-Co-Laboratory/PelagiaView/blob/main/src/lib/utils/imageRenderSpec.ts): shared viewer modes, image coordinate spaces, rendering layers, zoom, pan, measurement, scale bars, downloads and overlays.
- [WorkspaceResizeHandle.svelte](https://github.com/Icy-Seas-Co-Laboratory/PelagiaView/blob/main/src/lib/components/WorkspaceResizeHandle.svelte), [InspectorImageControls.svelte](https://github.com/Icy-Seas-Co-Laboratory/PelagiaView/blob/main/src/lib/components/InspectorImageControls.svelte), [ExplorerPage.svelte](https://github.com/Icy-Seas-Co-Laboratory/PelagiaView/blob/main/src/lib/components/ExplorerPage.svelte), [displayPreferences.ts](https://github.com/Icy-Seas-Co-Laboratory/PelagiaView/blob/main/src/lib/stores/displayPreferences.ts): resize interactions, view toggles, live scientific experimentation, global theme and inversion.

Do not reproduce v1 navigation or page duplication. Preserve its visual qualities and rich interactions through shared v2 components. A simple table or placeholder gallery is not a substitute for a scientific image browser.

## 2. Design tokens

Use semantic CSS custom properties; reference the effective workbench tokens, not arbitrary legacy colors. Map the existing v2 tokens onto this palette rather than introducing parallel style systems.

| Role | Light | Dark |
|---|---|---|
| Background | #f3f7f8 | #101719 |
| Surface | #ffffff | #172124 |
| Subtle surface | #f7fafb | #1c282b |
| Raised surface | #ffffff | #202d30 |
| Image stage | #101a18 | #080e0d |
| Text | #1d2b30 | #e8eff1 |
| Secondary text | #52666d | #a5b5ba |
| Muted text | #76898f | #82969c |
| Divider | #d9e3e6 | #29383c |
| Strong divider | #bdcdd1 | #3a4c51 |
| Accent | #197997 | #50bec5 |
| Accent strong | #125f77 | #80d2d7 |
| Accent soft | #e4f2f5 | #18383e |
| Success | #267a5c | #63bc94 |
| Warning | #9a681c | #ddb663 |
| Error | #a4433b | #e4847c |

These are legacy reference values, not a waiver of accessibility; adjust semantic foreground colors where needed to meet contrast requirements, especially dark-theme buttons and light-theme muted text. Keep branding assets intact. Use Avenir/Avenir Next/Helvetica Neue/system sans-serif stack, without requiring a downloaded font. Body 14px, small 13px, caption 12px, heading 16px; micro ~11px only for nonessential secondary metadata. Use tabular numerals where helpful. Controls 32px compact / 36px standard, larger touch targets when needed. Spacing 4/8/12/16/24px. Radius 4px controls, 8px overlays. Minimal shadows except floating overlays. One consistent line-icon family with text or accessible names. Focus rings visible in both themes. No decorative gradients, glass panels, nested dashboard cards, giant page titles, excessive pill badges, repeated copy, or ornamental whitespace. Avoid unnecessary animation; honor reduced-motion preference.

## 3. Workspace anatomy

One viewport-filling persistent shell, with addressable client-side mode routes. No full page reload or mode-specific independent shell. Layout: compact header (approximately 48–56px), left control rail, central result surface, right inspector, contextual lower pane beneath the central surface only. On desktop the left rail and right inspector continue beside the lower pane to the workspace bottom; the lower pane's edges align with the central surface, never extending beneath either side pane. Use continuous surfaces and 1px separators. Initial desktop pane widths around 250–280px left and 300–340px right; draggable, keyboard-adjustable, collapsible, constrained to leave a viable center, persist dimensions per mode. Lower pane resizable/collapsible; absent where not useful. At narrow widths, rails become drawers and the central view remains usable. At 1440x900 and 1280x800 the interface must work without whole-document scrolling; each pane has a deliberate scroll owner. Header and mode toolbar remain available. Preserve focus and scroll anchors when resizing or returning from an inspection modal.

Header: compact Pelagia brand, Import / Process / Review / Export mode controls, project dropdown, and user badge. The user menu contains personal Preferences (theme, display-only image inversion, and Small/Medium/Large text size), project navigation, sign-out, and Administration only for users with the corresponding server or active-project management permission. Administration is a separate account workspace, not a primary scientific mode. A small center toolbar contains entity count, renderer switcher, renderer-specific controls, selection count and context actions; don't duplicate filter controls. Left rail: mode/entity categories, search, applied filter chips, meaningful facets, sorting, collapsible advanced controls; footer pinned with compact system status. Status opens an actionable jobs/system panel. Right inspector: one focused item or explicit selection summary; image preview first, compact key/value rows and expandable scientific sections below; UUID copy, provenance, related frame/asset, exact generation, availability, evidence and annotation actions as applicable. Show clear empty state without hiding the entire shell. Distinguish focused item, multi-selection and persistent basket. No silent selection of all matching records.

Mode and contextual-tool contracts:
- Import: browse registered sources, telemetry, datasets; ingestion via task wizard; preview source discovery and context.
- Process: assets/collections/acquisition runs/processing runs; tile/table/tree as appropriate; explicit persistent asset basket in lower filmstrip; Build Run primary action; show pipeline status and run provenance without separate per-stage pages.
- Explorer: Develop and Compare share one preset list, stage/product selection and registered-asset/frame input; stage-specific parameters, automatic RAM previews, linked full-frame comparison viewports and a source filmstrip. Edit names inline and save presets from the same list. No Overview, saved-experiment workflow, separate inspector or preview-state panel. Explorer remains a contextual tool within Process/Presets, not a fifth header mode.
- Review: assets, frames, ROIs, datasets, telemetry as supported; gallery, table, filmstrip, plot, hierarchy based on entity capabilities; shared filters and selection; unified annotation and evidence; preferred profile default and explicit historical generation/run scope; comparison tool; warn against double-counting alternative generations.
- Export: browse and select scientific products, persistent selection, configure transformation then serialization, validate and preview, submit durable export, inspect artifacts/provenance.

## 4. Gallery as a first-class scientific control

Implement one shared renderer with typed item adapters. V1 parity: Fit tiles mode uniformly sized cells (contain images without cropping or distortion), Original pixels mode maintaining relative source-pixel dimensions under a common scale, plus continuous scale control. V1 reference range 0.5–3x, 1x reset, base tile ~150px; treat these as initial defaults, allow tuning with actual usage. Original-pixel mode must not quietly normalize size; distinguish source-pixel scale from physical calibration. Use sensible packing, scrolling for oversize items, and viewport-bounded rendering. Avoid overlapping or silently clipped tiles. Preserve a visible item/selection anchor during scale changes. Scale control should not trigger per-pixel API requests. Image rendering should occupy most of tile area. Compact metadata strip (frame/ROI, label/evidence as relevant); optional overlays/labels; no large padded cards. Hover, keyboard focus, selection, and focused inspection visually distinguishable; no layout shift on hover. Single-click a tile, row, or plot point to focus it for inspection. Double-click or press Space to toggle selection. Shift-click adds the inclusive range from the selection anchor in the current displayed order in every selectable list, table and gallery. Preserve sticky selections outside the range and outside the current filter/page; a missing anchor starts a new range at the clicked item. Shift with an arrow extends a range in the current order where supported. Enter opens the full image viewer where available. In Process, double-click or use Space on an asset to toggle its run-basket membership. Document conventions and make keyboard selection possible. Persistent selection independent of filters; display hidden selected count if needed. Bulk 'all matching' uses server-side frozen selection, not just visible items. Virtualize or paginate efficiently; use proxy images at appropriate dimensions, lazy decode and bounded concurrency, full-res on inspection/explicit original-pixel request. Stable keys include exact immutable generation and payload identity; stale requests must not leak across project changes. Avoid one Konva stage per tile; lightweight image elements and appropriate simple overlays for galleries. Loading placeholders maintain geometry; individual failures are retriable without blanking the entire grid.

## 5. Shared scientific image viewer and inspector

One rendering contract with thumbnail, static preview, interactive viewer and editing modes; reuse validated v1 projection logic and Konva where appropriate. Full-screen or near-full-screen inspection modal over the existing workspace: prominent image stage, compact tool strip, optional right information/tool pane, lower related-image filmstrip or context, next/previous navigation. Provide fit, 1:1, zoom in/out, pointer-centered wheel zoom, pan/drag, reset, source-pixel readout, line measurement, display inversion, optional contrast controls, raw/preprocessed/candidate/refined variants where available. Provide original/annotated/masked downloads explicitly. Full provenance should include source frame and relevant exact record IDs. Support keyboard shortcuts, Esc, focus trap/return, unsaved-edit confirmation. Preserve viewer state sensibly across adjacent items; reset on source changes where geometry differs. Do not render toolbars as oversized floating buttons.

Overlays: independent, composable layers for bounding boxes, masks (filled/outline/excluded-region where available), labels, measurements, and scale bars. User can toggle layers and adjust opacity without modifying source data. All geometry uses explicit source coordinate space with correct transforms for crop, proxy scaling, pan and zoom. Test non-square and resized sources, nested crops, and mask alignment. Inversion is display-only; masks and annotation colors are not accidentally inverted. Distinguish pixel from calibrated physical units; never claim physical dimensions absent calibration. Store manual edits as new revisions under the architecture's provenance rules, with explicit save and conflict handling. Don't present simulated controls as functional. If a tool is not yet implemented, mark it unavailable rather than silently doing nothing.

Comparison: candidate vs refined and arbitrary compatible generation comparison, side-by-side images/overlays with optional linked zoom/pan only where coordinate mapping permits; split/merge relationships and missing matches explicit. Respect independent dimensions and scale bars. No inferred scientific equivalence.

## 6. Alternative views and specialized tools

Gallery, table, filmstrip, plot and hierarchy are renderers of shared query/selection state, not separate applications. Table: dense rows, column visibility, sorting, units, stable selection, virtualize as needed. Filmstrip: large focused item with ordered thumbnails, keyboard scrubbing, visible acquisition/frame position, preserve aspect and metadata. Plot: selectable axes, units, color/group, tooltip, zoom/pan and brush selection, linked inspector, explicit aggregation/sampling indicators; handle nulls, time and depth axis conventions correctly. Server provides scalable query results; plots must not present sampled counts as authoritative totals. Hierarchy: expandable collection/acquisition/asset or taxonomy groupings as appropriate, with counts and explicit scope. Do not force every renderer on every entity.

Explorer is an addressable preset workbench launched from Process and Presets, without a top-level navigation item. Its minimal header reads **Pelagia Explorer**, with a return to presets and the user badge. Omit the normal mode navigation, project selector and bottom application status bar; keep actual sources and saved records authorized within their project. Develop and Compare share a single preset list with inline name editing and row-level save/lock/clone/remove actions. Put the asset/frame picker in one persistent, noncollapsible section; omit asset search for now and avoid repeated Source input controls inside processing stages. Remove Overview, the experiment/sample workflow, the separate inspector and preview-state sections. Source-frame filmstrip/navigation and detailed image inspection remain available. Focused-frame previews update automatically with debounce, bounded execution and latest-wins handling; no manual preview or auto-update settings. Preserve truthful queued/stale/error indicators close to results. Full frames support wheel/button zoom and drag pan. Compared frame views share the exact same source-coordinate rectangle, including after crop changes or panel resizing, using letterboxing without stretching or inventing missing pixels. ROI populations remain independent unless scientific correspondence is explicitly established. Original source frames ignore the global display-inversion preference; derived intensity views may use it, while binary/change masks keep their scientific orientation and colors. Previews stay in RAM and do not mutate preferred products. Preset revisions remain immutable scientific records; old experiment records/APIs are retained for compatibility, without exposing that duplicate workflow in Explorer. Larger evaluations and production submission remain separate explicit operations. The historical [Explorer goal](docs/v2/explorer-goal.md) and [implementation plan](docs/v2/explorer-implementation-plan.md) are superseded where they conflict with this accepted simplification.

Build Run and ingestion use task wizards; concise summaries, progressive disclosure, preview validation and durable submission. Export wizard follows selection -> transformation -> format. Dialogs should be task-sized, not generic form pages. Use compact dialogs for short confirmations.

## 7. Implementation and remediation protocol

All entity tables should use the common configurable-column controls: persisted
visibility/order, sortable headers with an accessible sort direction, and a
reset to defaults. Persist display preferences separately from scientific
queries and working selection. Every sort must state its scope; a renderer
sorting only loaded rows must say so and must not imply a complete-population
order. Sorting, reordering and hiding columns preserve exact selection/focus;
keyboard ranges follow the displayed row order. Keep the identifying/focus
column available. Small fixed scientific summaries may remain fixed tables.

Start with a read-only inventory of current v2 routes, style tokens, component library and actual interactions. Inspect v1 baseline and capture v2 screens at comparable viewport/data in both themes. Record a feature-parity matrix (present/partial/missing/broken) with source locations and evidence. Do not declare v2 visually correct based solely on compilation. First align shell/tokens and implement Review ROI gallery + inspector + full viewer as the reference vertical slice, with actual demo or sanitized representative data. Validate scaling, original-pixel mode, overlay alignment, selection and persistence; review screenshots before porting patterns into other modes. Reuse or adapt vetted v1 code rather than copying 5,000-line stylesheets or monolithic page components. Establish shared components: WorkspaceShell, SplitPane, ViewToolbar, FilterRail, EntityGallery, EntityTable, Filmstrip, ScientificPlot, EntityInspector, ScientificImageViewer, ImageLayerControls, SelectionBasket, Dialog/Workbench, SystemStatus, theme tokens. Names illustrative; fit the current codebase. Keep domain adapters separate. Consolidate shared query cache and state; don't add API calls just to make a new view. Preserve authorization, historical IDs, frozen selections, generation scopes and backend correctness. Prefer small PR-sized changes and record any parity gaps.

## 8. Acceptance and visual regression gates

Capture screenshots from the actual running UI at 1440x900 and 1280x800, light and dark, with representative ROI crops, mixed aspect ratios, labels, masks and meaningful metadata. Include narrow viewport usability, empty/loading/error states, historical generation scope, Processing with a nonempty basket, Review gallery at multiple scales, original-pixel view, full inspection and Explorer, filmstrip and plot selection. Use the v1 screenshot as a visual direction reference, not a pixel-identical layout target. Add Playwright interactions plus visual snapshots with deterministic test fixtures; inspect screenshots manually and report differences. Verify no full-page scrolling on desktop, no clipped or overlapping controls, no unnecessary cards or giant headings, images dominate gallery, rail resize/collapse works with keyboard, filters persist as appropriate, mode/renderer changes retain selection and reuse fetched data, and modal focus/return works. Test image coordinates and calibrated/un-calibrated scale bars independently. Check accessibility and contrast in both themes. Profile a realistically populated gallery, document device/dataset/network and results; report duplicate API requests and fix avoidable ones. Do not claim measured responsiveness or passed visual validation without executing it. Include screenshots, test results, known gaps and changed files in the completion report. If legacy files or representative imagery are unavailable, report the blocker, use deterministic fixtures and avoid claiming legacy visual parity until comparison is possible.

A successful redesign should look recognizably like PelagiaView's scientific workbench while making the four-mode v2 workflow with contextual Explorer noticeably simpler, richer, and more consistent. The primary measure is quality of sustained scientific interaction, not the number of screens implemented.


### Persistent left workspace rail

Each authenticated scientific mode uses the shared left rail for applicable
navigation, specialized workflows and filters. Keep the four main modes in the
header. Filters state their scope (complete server query versus loaded rows),
retain exact selected identities and do not imply hidden rows are selected.
Desktop rails remain available alongside results; support resizing/collapse and
an explicit reopen control. Narrow viewports use the shared drawer. Account
administration uses left section navigation on desktop. Sign-in is a connection
screen rather than a scientific workspace and does not need an empty rail.


### Contextual scientific query surface

The owner-provided [sidebar specification](docs/v2/sidebar-specification.md)
defines the sidebar anatomy and control ownership: Browse, scientific Scope,
contextual Filters/flexible hierarchy content, and a pinned system-status
footer. Theme, display inversion and text size belong only in account Preferences;
do not duplicate them in the sidebar. It supersedes the initial navigation-only rail milestone. Sidebar
scientific filters must query the complete applicable server population. A
loaded-row search or status filter is not a substitute; defer unsupported
scientific filters rather than presenting them as complete. Renderer controls
remain central, object editing remains in the inspector, and selection/actions
remain in the lower pane. Preserve query, selection and applicable preferences
through renderer and mode changes. Future entity/workflow categories must
activate shared workspace adapters, not duplicate pages.

### Explorer experimentation policy

Declared preset scan/polarity compatibility mismatches warn during Explorer previews; they continue to block production application. Explorer never rewrites acquisition facts to satisfy a preset. Required numerical inputs (including foreground polarity and explicitly bound correction/mask arrays) remain necessary; warn-only applicability does not authorize inventing them. Correction field guidance must distinguish valid entered limits from missing required values.


### Segmentation preview and augmentation controls

Segmentation exposes the binary threshold, a transparent red threshold mask on
the preprocessed frame, and candidate bounding boxes on the frame, alongside
augmented mask and ROI-gallery inspection. Switching these frame views is a
presentation operation over one accepted scientific result. Preserve exact crop
origins, pixel alignment and stale-result context; use the shared image viewer.
Draw detection bounds as solid red outlines and recorded crop bounds, including
padding clipped to the processed frame, as solid dark yellow outlines. Keep the
two meanings explicit in a compact legend; derive both from the accepted result,
never from newly edited settings while older pixels remain visible.

Augmentation uses a compact ordered layer stack, empty for new configurations.
Only configured layers appear. Add, remove, reorder and enable/disable layers;
click a layer to open an anchored, keyboard-accessible parameter popover specific
to its operation. Repeated operations retain independent settings. Preserve
existing saved recipes and do not inherit hidden deployment morphology into a
new preset. The reusable editor and parameter definitions serve both Presets
and Explorer.

ROI galleries use a single crop with composited overlays, rather than separate
image and mask thumbnails. Refinement defaults to a change overlay: green pixels
were added and red pixels were removed relative to the primary candidate mask;
retained pixels remain transparent. Candidate mask, refined mask and image-only
views are display choices over the same accepted result. Preserve mask alignment
when refinement expands a crop, and keep display inversion on intensity pixels
only. Expose recorded residual split and reconciliation-consumption relationships
with exact identities; label within-ROI connected-component evidence separately.
Account explicitly for candidates without a returned refinement or recorded
consumption, without inventing correspondence from list positions or proximity.

Compared configurations update automatically, including locked and non-active
configurations, when selected data, stage, product or settings change. A lock
prevents editing; it never prevents running the fixed recipe against selected
data. Do not expose manual Preview now/Preview compared controls. Debounce and
serialize outdated/missing work, reuse current results, show panel-specific
progress/errors, and allow cancellation of the actual running configuration and
remaining queue. Preserve exact source/settings identities; discard obsolete
replies and avoid automatic retry or cache-eviction recompute loops. A retry
action may appear after an error or cancellation.

### Process data browser and visual import workflow — accepted 2026-12-03

Process uses Assets and Presets as two data populations in the same center pane,
not independent tools. Both support Thumbnails, List and Filmstrip. Asset images
show the original first source frame, loaded lazily through bounded thumbnail
requests. Preset thumbnails use names; filmstrip schematics summarize major
settings. Focus uses a light surface tint, persistent processing membership a
distinct dark outline. Inspectors show the first frame, exact available media/
acquisition metadata, collections and checksum; metadata also supplies meaningful
configurable table columns. Lists retain sorting and shared Shift selection.
The lower run pane has its own scroll owner and aligns with the center pane.

Import folders expand children inline. Add and double-click add paths to sticky
selection; disclosure changes browsing only. The lower pane is a compact path/
asset selection summary and Preview action. Preview replaces the center with a
live-updating source list for verification and bulk/per-source scan type, polarity
and collection editing. Required acquisition facts gate registration.

Explorer adds an explicit model selector and Run model for Oracle Builder evidence
on exact refined ROI populations. Keep classical previews automatic; ML runs only
on user action. Show per-ROI images, class scores/decisions and embedding/evidence
details with exact model/input provenance, partial failures and truthful service
unavailability. Changing the source, recipe or model withholds obsolete evidence.
