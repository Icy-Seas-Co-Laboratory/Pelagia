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

Header: compact Pelagia brand, a Status landing link, Import / Process / Review / Export mode controls, project dropdown, and user badge. The user menu contains personal Preferences (theme, display-only image inversion, and Small/Medium/Large text size), project navigation, sign-out, and Administration only for users with the corresponding server or active-project management permission. Administration is a separate account workspace, not a primary scientific mode. A small center toolbar contains entity count, renderer switcher, renderer-specific controls, selection count and context actions; don't duplicate filter controls. Review keeps a flat persistent task sidebar with tabs rather than nested filter accordions. Applied filter chips appear above the central results. Table headers own server-backed ascending/descending sort and a persistent gear owns column visibility/order; non-table renderers use a compact Order control with Random/Shuffle where supported. Footer pinned with compact system status. Status opens an actionable jobs/system panel. Right inspector: one focused item or explicit selection summary; image preview first, compact key/value rows and expandable scientific sections below; UUID copy, provenance, related frame/asset, exact generation, availability, evidence and annotation actions as applicable. Show clear empty state without hiding the entire shell. Distinguish focused item, multi-selection and persistent basket. No silent selection of all matching records.

Mode and contextual-tool contracts:
- Import: browse registered sources, telemetry, datasets; ingestion via task wizard; preview source discovery and context.
- Process: assets/collections/acquisition runs/processing runs; tile/table/tree as appropriate; persistent asset basket in a compact status bar with a Preview Run action; show pipeline status and run provenance without separate per-stage pages.
- Explorer: Develop and Compare share one preset list, stage/product selection and registered-asset/frame input; stage-specific parameters, automatic RAM previews, linked full-frame comparison viewports and a source filmstrip. Edit names inline and save presets from the same list. No Overview, saved-experiment workflow, separate inspector or preview-state panel. Explorer remains a contextual tool within Process/Presets, not a fifth header mode.
- Review: assets, frames, ROIs, datasets, telemetry as supported; gallery, table, filmstrip, plot, hierarchy based on entity capabilities; shared filters and selection; unified annotation and evidence; all completed retained results by default, explicit Production-preferred and historical generation/run scopes; comparison tool; warn against double-counting alternative generations.
- Export: browse and select scientific products, persistent selection, configure transformation then serialization, validate and preview, submit durable export, inspect artifacts/provenance.

## 4. Gallery as a first-class scientific control

Implement one shared renderer with typed item adapters. V1 parity: Fit tiles mode uniformly sized cells (contain images without cropping or distortion), Original pixels mode maintaining relative source-pixel dimensions under a common scale, plus continuous scale control. Annotate is the annotation image tile view; use the separate Review Table renderer for tabular data. Put removable applied-filter chips above results. Fit tiles, 1:1 pixels and scale live in the bottom image-view footer and persist across paging and view changes; omit Normalize height. ROI tiles and inspector previews show a source-pixel scale bar when geometry is known; do not invent physical calibration. V1 reference range 0.5–3x, 1x reset, base tile ~150px; treat these as initial defaults, allow tuning with actual usage. Original-pixel mode must not quietly normalize size; distinguish source-pixel scale from physical calibration. Use sensible packing, scrolling for oversize items, and viewport-bounded rendering. Avoid overlapping or silently clipped tiles. Preserve a visible item/selection anchor during scale changes. Scale control should not trigger per-pixel API requests. Image rendering should occupy most of tile area. Compact metadata strip (frame/ROI, label/evidence as relevant); optional overlays/labels; no large padded cards. Hover, keyboard focus, selection, and focused inspection visually distinguishable; no layout shift on hover. Single-click a tile, row, or plot point to focus it for inspection. Double-click or press Space to toggle selection. Shift-click adds the inclusive range from the selection anchor in the current displayed order in every selectable list, table and gallery. Preserve sticky selections outside the range and outside the current filter/page; a missing anchor starts a new range at the clicked item. Shift with an arrow extends a range in the current order where supported. Enter opens the full image viewer where available. In Process, double-click or use Space on an asset to toggle its run-basket membership. Document conventions and make keyboard selection possible. Persistent selection independent of filters; display hidden selected count if needed. Bulk 'all matching' uses server-side frozen selection, not just visible items. Virtualize or paginate efficiently; use proxy images at appropriate dimensions, lazy decode and bounded concurrency, full-res on inspection/explicit original-pixel request. Stable keys include exact immutable generation and payload identity; stale requests must not leak across project changes. Avoid one Konva stage per tile; lightweight image elements and appropriate simple overlays for galleries. Loading placeholders maintain geometry; individual failures are retriable without blanking the entire grid.

Keep the gallery display controls and ROI pagination in one compact footer.
Let the controls wrap within the results pane on narrow screens. Review's ROI
image size sorts by raster width × height across all matching pages. Mask area
is a separate sort. Show the corresponding image size on gallery tiles when
image-size ordering is selected.

## 5. Shared scientific image viewer and inspector

One rendering contract with thumbnail, static preview, interactive viewer and editing modes; reuse validated v1 projection logic and Konva where appropriate. Full-screen or near-full-screen inspection modal over the existing workspace: prominent image stage, compact tool strip, optional right information/tool pane, lower related-image filmstrip or context, next/previous navigation. Provide fit, 1:1, zoom in/out, pointer-centered wheel zoom, pan/drag, reset, source-pixel readout, line measurement, display inversion, optional contrast controls, raw/preprocessed/candidate/refined variants where available. Provide original/annotated/masked downloads explicitly. Full provenance should include source frame and relevant exact record IDs. Support keyboard shortcuts, Esc, focus trap/return, unsaved-edit confirmation. Preserve viewer state sensibly across adjacent items; reset on source changes where geometry differs. Do not render toolbars as oversized floating buttons.

Overlays: independent, composable layers for bounding boxes, masks (filled/outline/excluded-region where available), labels, measurements, and scale bars. User can toggle layers and adjust opacity without modifying source data. All geometry uses explicit source coordinate space with correct transforms for crop, proxy scaling, pan and zoom. Test non-square and resized sources, nested crops, and mask alignment. Inversion is display-only; masks and annotation colors are not accidentally inverted. Distinguish pixel from calibrated physical units; never claim physical dimensions absent calibration. Store manual edits as new revisions under the architecture's provenance rules, with explicit save and conflict handling. Don't present simulated controls as functional. If a tool is not yet implemented, mark it unavailable rather than silently doing nothing.

Comparison: candidate vs refined and arbitrary compatible generation comparison, side-by-side images/overlays with optional linked zoom/pan only where coordinate mapping permits; split/merge relationships and missing matches explicit. Respect independent dimensions and scale bars. No inferred scientific equivalence.

## 6. Alternative views and specialized tools

Record tables use whole-row focus by default: clicking cell text or empty row space focuses the entry through the same inspector/detail behavior as its name or preview. Keep an accessible keyboard activation control. Embedded buttons, links, inputs and disclosures retain their own actions without a second row action; preserve existing range/bulk selection gestures. Focusing a record does not submit edits or invoke destructive actions. Static measurement/summary tables do not invent record actions. Use the shared row interaction guard and focus/hover styling for new record tables.

Gallery, table, filmstrip, plot and hierarchy are renderers of shared query/selection state, not separate applications. Table: dense rows, sortable headers whose order is applied server-side before pagination, persistent column visibility/order gear, units, stable selection, virtualize as needed. Filmstrip: dominant focused preview above ordered asset thumbnails, one thumbnail per source asset. An explicit frame slider, frame number and previous/next controls scrub within the focused asset; changing assets resets to its first frame. Show the asset/collection and original frame position, preserve aspect and metadata, and fit the preview to available pane height. Collection filmstrips page through member assets rather than expanding frames into thumbnails; ROI-only collections do not imply source frames. Plot: selectable axes, units, color/group, tooltip, zoom/pan and brush selection, linked inspector, explicit aggregation/sampling indicators; handle nulls, time and depth axis conventions correctly. Server provides scalable query results; plots must not present sampled counts as authoritative totals. Non-table renderers expose a compact Order control and retain Random/Shuffle where supported. Hierarchy: expandable collection/acquisition/asset or taxonomy groupings as appropriate, with counts and explicit scope. Do not force every renderer on every entity.

Explorer is an addressable preset workbench launched from Process and Presets, without a top-level navigation item. Its minimal header reads **Pelagia Explorer**, with a return to presets and the user badge. Omit the normal mode navigation, project selector and bottom application status bar; keep actual sources and saved records authorized within their project. Develop and Compare share a single preset list with inline name editing and row-level save/lock/clone/remove actions. Keep asset and frame selection, including the filmstrip, in Source. Later stages keep the chosen frame and expose their own settings. Remove Overview, the experiment/sample workflow, the separate inspector and preview-state sections. Detailed image inspection remains available. Focused-frame previews update automatically with debounce, bounded execution and latest-wins handling; no manual preview or auto-update settings. Preserve queued, stale, and error indicators close to results. A later-stage edit preserves earlier previews. A failed preview provides an actionable retry or source-binding recovery. Full frames support wheel/button zoom and drag pan. Compared frame views share the exact same source-coordinate rectangle, including after crop changes or panel resizing, using letterboxing without stretching or inventing missing pixels. ROI populations remain independent unless scientific correspondence is explicitly established. Original source frames ignore the global display-inversion preference; derived intensity views may use it, while binary/change masks keep their scientific orientation and colors. Previews stay in RAM and do not mutate preferred products. Preset revisions remain immutable scientific records; old experiment records/APIs are retained for compatibility, without exposing that duplicate workflow in Explorer. Larger evaluations and production submission remain separate explicit operations. The historical [Explorer goal](docs/v2/explorer-goal.md) and [implementation plan](docs/v2/explorer-implementation-plan.md) are superseded where they conflict with this accepted simplification.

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
Only configured layers appear. Add, remove, and enable or disable layers.
Drag layers to reorder them, with a keyboard equivalent. The edit icon opens
a parameter dialog for the layer’s operation. Repeated operations retain independent settings. Preserve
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

Process uses Assets, Collections and Presets as data populations in the same
center pane. Assets and collections support Gallery, List and
Filmstrip; each collection is one virtual asset with asset and total frame counts.
Its scrubber concatenates member assets in stable filename/UUID order, while
preview captions retain the actual source asset and source-frame identity; presets retain their list, name thumbnails and setting schematics. Asset images
show the original first source frame, loaded lazily through bounded thumbnail
requests. Preset thumbnails use names; filmstrip schematics summarize major
settings. Focus uses a light background tint; persistent processing membership
uses a stronger background fill, shared across lists, galleries and filmstrips.
Selection does not add outlines or inset selection borders. Keep keyboard
focus-visible rings as a separate accessibility cue and never tint image pixels. Inspectors show the first frame, exact available media/
acquisition metadata, collections and checksum; metadata also supplies meaningful
configurable table columns. Lists retain sorting and shared Shift selection.
The center header is compact and contains the Gallery/List/Filmstrip selector. Results and inspector content have their own vertical scroll owners. The Run basket is a single status bar aligned to the bottom of the center pane. Show the selected asset count and **Preview run**. The dialog lists selected assets, allows individual removal or clearing the basket, and contains the preset and revision selectors and **Queue run**.

Process **Processing steps** offers Assets, Collections, and Project views.
Collection and project summaries show completed asset counts for each step
against the complete registered population. Use the same preset comparison as
the asset rows and identify the comparison in the summary.
Lead the Project view with the total registered source frames and Production
ROIs. Count the same unfiltered ROI population as Review's Production view.

Process also includes **Job Queue** beside Assets and Presets in the Browse rail.
It uses the shared operational queue, job inspector, event history and controls
from Status. Keep Process navigation visible; finished and archived jobs are
optional history filters. Show queued jobs before any worker claims them. The
queue defaults to all queued, active and paused jobs and shows the number of jobs
on screen out of the matching total. The Show filter offers Queued only,
Hide completed jobs, Completed jobs only, and All jobs. Hide completed jobs
retains failures and cancellations. Apply the filter before sorting and paging. Show the
activity summary and current worker message when available. Activity and
Asset are independently configurable columns. Keep the preset in Activity,
the source name in Asset, and the current one-based frame number in the worker
message. The inspector shows creation time, first claim, elapsed time from
claim to finish, and total age from creation to finish or the current time.
Omit internal worker
stage codes and stage filters. Progress is
sortable across the queue, with unreported percentages after measured values.
Show estimated frames per second for current frame-based worker samples.
Entity populations in the main pane should offer List,
Thumbnails and Filmstrip where meaningful. All renderers share the same records,
sorting, focus, sticky selection and inspector. Job cards show source previews
when attributable, otherwise a stage/progress schematic; collection cards show
coverage and stage summaries. Changing renderer must never submit processing.

Import folders expand children inline. Use **Add** to open a path settings
dialog for acquisition polarity, area or line scan, the line-scan axis, and
optional collections. The import queue keeps each path's settings. New Add
dialogs default to the last confirmed image settings and start with empty
collections. The lower pane summarizes the queue, and **Review import queue**
opens the center preview. Source discovery runs in a durable server worker.
The preview reports discovery, verification, duplicates, and registration
outcomes.

Explorer presents **ML evidence** as a distinct step after **ROI refinement**,
with its own full results pane, model selector and Run model action on exact
refined ROI populations. Show running status and elapsed time until results return. Keep model controls and evidence results out of the ROI
refinement step. Keep classical previews automatic; ML runs only
on user action. Resolve displayed class names from Oracle’s label fields without
guessing missing taxonomy names. Lead result tiles with the image and predicted
label; keep ordinals, hashes and embedding diagnostics in expandable details.
Offer thumbnail, configurable list and filmstrip views over one result population,
with label/confidence/top-two-gap/area/source-order sorting and no inference on
presentation changes. Show class scores/decisions and embedding/evidence
details with exact model/input provenance, partial failures and truthful service
unavailability. Changing the source, recipe or model withholds obsolete evidence.

### Status landing workspace — accepted 2026-12-03

Project root and the brand return to Status. Keep explicit scientific deep links.
Use the shared workbench shell: persistent left navigation/filters, compact
activity indices, central tables, focused inspector and status footer. Activity,
Assets, Collections, Queue and Health are views inside this workspace. Avoid a
separate decorative dashboard-card system. Tables use shared sorting/column
controls; state clearly when sorting applies to loaded result pages.

Processing progress is a stage matrix over recorded work. Show units, unknown
totals, evidence sources and collection coverage. Recipe stages count committed
checkpoints; batched submissions aggregate the attributable submission/step,
including unfinished planning. Never infer complete assets from a successful
batch or mix incompatible units/generations. Legacy or shared-batch attribution
can remain unknown. Inspect job records and event history within project scope.

Sticky selection uses background fills and supports Shift ranges and keyboard
selection. Pause/resume and cancellation reuse durable job controls; running
pause is a cooperative request, not an immediate process kill. Only terminal
jobs can be archived. Archive/restore is reversible visibility with audit events,
not scientific deletion; require restore before retry. Viewer roles can inspect
status but cannot control jobs. Keep server-wide worker aggregates distinct from
project queue data. Health probes SkerryKV independently and groups shared hot
and cold roles. Server admins see disk and cache totals with instance-wide
scope, and missing or stale figures remain explicit.

### Project configuration and project finalization terminology — accepted 2026-12-05

Place a Project configuration icon beside the active project name in the shared
header. Open an accessible, project-scoped modal with Vocabulary, Collections
and Storage codecs sections. Show current/effective codec policy and where
values originate; edit frame codec settings only with project-management permission.
Show the server-managed packed ROI and mask policy as read-only. Vocabulary
revision tools use the same permission boundary. The collection catalog supports
viewing and creating empty project-local collections for authorized editors;
contextual membership/copy/move tools remain beside Review batch actions.
Configuration must remain addressable without discarding Review focus, filters
or selection, and reset scoped requests/drafts when the project changes.

Use **Finalize project** and **Revert to Processing** for the whole-project scientific
asset lifecycle after initial imagery processing. The confirmation names the
project and explains its independence from current Review filters. Call durable
ROI population captures **selection snapshots** internally. Do not expose manual
selection saving/freezing or a saved-selection list. Select all matching,
batch actions and exports prepare exact membership and captured revisions
automatically, without locking project processing.

### Annotate workflow — accepted 2026-12-05

Descriptor entry is an always-visible text field with removable chips. Comma,
Enter and pasted lists commit terms without an Add button. Suggest published
controlled terms and allow project-specific terms in a separate project bank;
do not silently edit a published vocabulary. Gallery images show compact ML
classifier confidence badges and classifier/prototype disagreement indicators.
Stored successful ROI results remain visible when a parent run is incomplete;
show that run status separately. Missing evidence is a concise explicit state.

Keep interface copy concise across the webapp. Prefer clear labels and task
controls; place infrequent technical detail in disclosures or tooltips.
Annotate prioritizes annotation/review state and a searchable taxonomy with
verified, unverified and ML counts. Use a persistent annotation/search/collection area and flat Labels, Filters, ML
and Source tabs; omit collapsible filter sections. Use human-label-first image
tiles; tabular data belongs to the separate Table view.
Filters includes two-ended sliders for bounding-box area, aspect ratio and
contour area. Space the area sliders by square root and the ratio slider
linearly. Show editable bounds in original units and apply them to the full
server-side scope.
The inspector automatically shows available classifier and prototype evidence,
including disagreement, followed by focused review actions. Annotate keeps
classification and batch controls in a fixed footer. Batch acts on the current
selection. Show all ten taxonomy shortcut keys and let users click a key to edit
its assignment.
Choose an immutable model source, rather than an inference execution; preserve
execution provenance in details. Select all matching prepares a server-side
selection snapshot internally and activates the selected population for batch
actions and export.

Project postprocessing produces a 32-D PCA projection and an ID-only nearest-
neighbor graph per immutable model source. Prefer the model's bundled Oracle
PCA basis; otherwise fit a seeded sample of project embeddings. Project
configuration sets the sample count (default 10,000) and neighbors (default 15).
Neighbors use Euclidean distance in the projection; disclose approximation for
large cohorts. See [postprocessing](docs/v2/project-postprocessing.md).

### Contextual help and new-user language — accepted 2026-12-05

Use **Annotate** for the image annotation workspace; preserve internal registry
identifiers and historical links. New v2 presets default to **Heuristic v2b**;
explicit methods, saved revisions and legacy defaults remain unchanged. Keep
common actions and concise consequences visible; offer short tooltips and
contextual Help buttons for algorithms, storage and lifecycle decisions.

Help opens an accessible dialog without discarding the current work. Bundle
authored repository Markdown with the app, offer related topics, full guide
pages and source Markdown, and allow guide pages without sign-in. Render only
escaped Markdown with safe links. Keep sidebar summaries compact; distinguish
unrecorded processing detail from a confirmed missing or completed step. Export
without an input population should direct the user to select ROIs in Review;
exact processing-result identifiers are secondary controls.

### Import browsing and desired Production recipe — accepted 2026-12-05

Import separates **Browser: Assets / Collections** from adding tasks **Add Raw
Sources / Import Image Archive**. Assets and Collections share list, gallery and
filmstrip conventions with Process, retain query/focus/selection, and provide
context-specific inspectors. The Collection inspector shows total registered
source size and recorded duration, with coverage when only some assets have
duration metadata. Writers can edit the name inline (Enter or blur commits,
Escape cancels) and delete the tag after confirming its name. Deleting a tag
clears its membership while retaining source assets and ROI records. Asset
filenames remain read-only. Browsing existing data remains
available when the project is finalized; new ingestion respects the lifecycle
guard. SQLite ROI archives import as explicitly named collections.

Raw-source ingestion proceeds from browsing to **Add**, then **Review import
queue** and registration. Source rows and folder disclosure support navigation.
The queue can mix paths with different acquisition facts and collections.
Report queued and active discovery close to the preview. Require an explicit scan
type and acquisition polarity, plus an axis for line scan, before adding a path.
Never invent missing historical facts in imported ROI metadata.

Process Tools sit at the bottom of the left task sidebar. Job Queue transitions
use client navigation and preserve the shared project shell. The Collection
inspector can add the focused collection’s active source assets to the Run basket.
Overlapping selections count each asset once. Preview run pages through the basket
independently of the current browser view and opens run status after queueing.

A project can choose a **Production preset target** from the preset workspace.
Pin an immutable revision; when a newer revision of the same preset is saved,
ask whether to update the target or retain the pin. Changing the comparison
target neither queues processing nor changes existing per-asset preferred
results. Status/readiness compare against the target; run preview captures the
explicit selected revision. Keep explicit comparison revisions supported for
future exploratory/intercomparison work. Queueing remains a separate confirmed
action, and finalized projects remain protected from new processing.

### Collections as virtual assets — accepted 2026-12-05

Collections use the same flat browser as Assets: one collection per row, gallery
item or filmstrip thumbnail. Omit the nested member browser and duplicate view
selector. Lead metadata with asset count and total source-frame count; keep ROI
membership in the contextual inspector. The enlarged preview scrubs one logical
collection timeline, with original asset filename and local frame number visible.
Resolve only the requested frame window; do not download or enumerate all members
or frames to construct a scrubber. Empty and ROI-only collections retain their
identity and honest no-source-imagery state. This is a presentation projection,
not a merged source file or fabricated acquisition lineage. Standalone Assets
continue to scrub within the focused source asset.

### Queue attention and dependency recovery — accepted 2026-12-05

A reachable API is **API connected**, not a claim that processing is healthy.
Show server-wide online/active worker counts separately from project-wide job
counts. Working includes leased/starting jobs. Needs attention includes failed
and exhausted jobs, independent of result paging and finished-job visibility.
Open the Needs attention dialog to review those jobs and their recorded errors.
Project editors can select jobs and use **Retry stopped jobs** to requeue them.
Queued retries show their error, attempt count and scheduled retry rather than a
stale progress phase or an unexplained Unknown. Surface a concise current-project
error summary with inspection/history actions.

Oracle Builder outages release work into a clearly named dependency wait without
burning normal retries. Automatic readiness polling can resume those waits.
Offer a project-wide **Retry Oracle Builder jobs** action with a concrete eligible
count and explicit confirmation; preserve ordinary control permissions and the
project's finalized state. Avoid claiming live Oracle availability from a
historical failure message. Detailed policy belongs in Markdown help.

### Independent ML work status — 2026-12-05

A completed CPU recipe with requested downstream evidence is **ROIs complete**;
its separate ML state remains visible in activity and readiness. Distinguish ML
queued, running, waiting for Oracle Builder, waiting for ROI publication,
complete and failed. Parent inspection offers **Open ML job**, including when
the child is outside the currently loaded page. Keep the model result separate
from human annotation, and allow Review before optional evidence finishes.

### Import notices and asset editing — 2026-12-06

Report exact duplicate source imports as skipped rows with a dismissible batch
warning. Actual job failures belong to job rows/inspection, with user/project
acknowledgement and durable history preserved; ordinary checkpoint yields are not
failure retries. Keep focused/selected asset editing in the inspector so rows do
not move on focus. Expose common collection chips and descriptive metadata for
atomic selected-asset edits; distinguish mixed from unfiled values and preserve
scientific/finalized-asset guards. Shared column controls and range-selection
conventions apply to Status Assets, Import Assets, collection browsers and
processing-step tables. Clearing selection resets the range anchor; the first
Shift-click without a visible anchor establishes a new range at the target.

### Server runtime administration — 2026-12-06

System administrators have **Workers** and **Settings** sections in the existing
administration rail. Project administrators retain project/people management
without server process or Oracle credentials controls. Worker starts require an
explicit selected profile and **Start worker** action. Show stable worker IDs,
real heartbeat readiness and **Draining** separately; offer cooperative stop
for online external workers as well as API-managed workers. Keep column settings
and header sorting consistent with other list views.

Oracle Builder configuration opens a modal from Settings. Include enablement,
service URL, write-only token keep/replace/clear, bounded connection testing,
revision-checked saving and compact request limits. Never populate the token
input with a saved credential. Use contextual help for local process policy,
host scope, drain behavior and connection/transport consequences. The dialog
must remain usable with expanded limits on narrow viewports.
