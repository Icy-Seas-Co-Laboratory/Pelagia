# Pelagia web workspace

The SvelteKit workspace runs from `apps/web` independently of the Python
backend. `packages/api-client` supplies the generated v2 types and the session
transport. The bearer token and its API address are saved in tab-scoped session
storage. See the [v2 UI guides](ui/README.md) for daily use and [server directory
setup](ui/server-directory.md) for instance configuration.

## Local development

With PostgreSQL running and the Python environment, `skerry`, Node.js, and
npm installed, the repository launcher starts the v2 development stack:

```bash
./scripts/pelagia_v2_dev_stack.sh start
```

The browser workspace is available at `http://127.0.0.1:5173`. The launcher
uses the existing local backend settings, starts one CPU worker with the
`versioned_roi_refinement` stage, and installs or refreshes Node dependencies
from `package-lock.json` when needed. It keeps its PID files and logs under
`.pelagia/run/v2`. Use `stop`, `restart`, or `status` with the same command.
The API defaults to port `8000`. Set `PELAGIA_API_PORT` or `PELAGIA_WEB_PORT`
to select different local ports.
Stop another Pelagia stack before reusing its API or storage ports.

The launcher initializes storage using the existing development stack's
PostgreSQL and Skerry configuration. The [getting-started guide](../getting-started.md)
covers configuring those services and creating your first login and project.
On a fresh test instance, sign in with its administrator account and create the
first project from the workspace. Refreshing a workspace or reopening a project
link in the same tab validates the existing session and restores the page.

When an API is already running, start only the web workspace with:

```bash
npm ci
PELAGIA_DEV_API=http://127.0.0.1:8000 npm run dev -w @pelagia/web
npm run check -w @pelagia/web
npm run build -w @pelagia/web
```

To keep a live-reload session separate from other Vite sessions, set
`PELAGIA_WEB_STATE_DIR` to a dedicated directory such as
`$PWD/.pelagia/web-preview`. Point `PELAGIA_DEV_API` at the running API base.
Include `/api` in that base when using an existing Pelagia ingress.

Use a migrated backend, scoped login, and a CPU worker with the
`versioned_roi_refinement` stage. The development server forwards `/api` to the
API target. Production Node output is under `apps/web/build`. A same-origin
deployment needs an external proxy serving the API at `/api`; the Node build
can also connect to a configured remote API. This workspace is optional during
the existing PelagiaView deployment.

## Available workflows

### Sign in and choose a workspace

Choose a named server and sign in with that server's credentials. The picker
shows the API address and availability of every entry. The plus button adds a
personal server. After sign-in, select a project or create one if you are a
server administrator. The workspace opens Process by default or returns to a
valid link in the selected project. [Sign-in and project guide](ui/first-session.md)

The header switches between Import, Process, Review, and Export and between
projects available to your account. Account **Preferences** contains System, Light
or Dark theme, display image inversion, and Small/Medium/Large text size. The pinned rail footer shows connection and job
state and refreshes while the tab is visible; redundant page-level status strips
are removed.
Log out to clear the saved session. An expired or revoked session returns to
sign-in. If the API is temporarily unavailable during reload, use **Retry session**.

The user badge shows initials without repeating the username. Open it for
**Preferences** (local theme, image inversion and text size). These controls do
not appear in sidebar footers. Medium preserves the existing text scale; the
choice persists on this browser and does not change scientific pixels. If
authorized as a global administrator or active-project administrator/manager,
the badge also exposes **Administration**. Global administrators can review all
projects and people; project managers remain limited to the active project and
viewer/editor roles. New-project creation keeps identity fields primary; open
**Advanced** for scientific metadata and deployment-allowed storage codecs,
qualities, and ROI-area threshold. These values are validated and persisted as
the project's canonical storage configuration.

### Import files and folders

Open a configured server location and expand folders to browse files. Select
**Add** beside a path or **Add this folder** to open its registration details.
Choose **Area scan** or **Line scan**, the image axis for line scan, and the
acquisition polarity. Enter optional comma-separated **Collections**. For
folders, **Include subfolders** controls recursive discovery.

Choose **Add to import queue** and repeat for each path. Each entry keeps its
own settings, and the browser tab retains the queue across navigation and
reloads for the same server, account, and project. Signing out clears the tab’s
queue for that account. The browser remembers the
last confirmed scan type, axis, and polarity for the next Add dialog.
Collections start empty for each new path.

**Review import queue** submits source discovery to a durable server worker and
shows progress in the workbench. The scan continues when you leave the page.
Return to the queue to check its status. Individual files stay separate and
image folders form sequences per containing directory. If two queued paths
discover the same source and kind, the more specific path supplies its settings
and the preview reports the overlap.

Review discovered sources, verification, and duplicates, then select
**Register ready sources** once for the batch. Discovery fans out by subtree.
Verification and registration handle independent sources concurrently. Sources
with the same content fingerprint register in queue order, so the first
successful source supplies the acquisition settings. Editing a discovered
source’s settings requires verification again. **Stop remaining** stops
dispatching and cancels browser requests. A registration already in progress
may commit and can be safely retried while the same preview remains open.

**Columns** controls the Name, Type, Size, Modified, and Path fields. The server
sorts the authorized folder listing before its display limit. Add the folder
itself to scan beyond the displayed rows.

Self-hosted installations require a worker with the `source_discovery` stage
and access to the same configured import roots as the API. Apply the database
migrations and restart the API and worker when upgrading. Each discovery job
accepts up to 100 queued paths, scans up to 100,000 directories, and returns up
to 10,000 sources. Private Registry uploads use **Import Image Archive**.

`[file_browser].import_io_workers` defaults to four. Use the same value on
the API and workers. The limit is shared across the Pelagia installation’s
configured import roots, including overlapping mounts. Use a lower value on
slow disks or network mounts if needed.

### Import source properties

Registration records acquisition facts. Background correction and
flat-field settings belong to Processing. Display-only **Invert images** is
independent of the recorded source polarity.

### Process assets and inspect runs

The asset table lists name, type, size, and any preferred generation. Click a
row to inspect it; use the shared selection interactions to add explicit assets
or select the complete filtered population. Selection is not capped in the
browser. Large populations are represented by durable server-side scope and
processed in resource-bounded pages with backpressure.

Choose an explicit named processing preset and immutable revision. The resolve
panel shows its configuration hash, hard scan-mode/polarity compatibility
issues, project storage codecs as read-only context, and stages that are not yet
modeled. Source facts are edited in Import, not in a processing preset.

Assets and **Presets** are data lists within this same Process center pane.
Both offer Thumbnails, List and Filmstrip. Asset images show the original first
frame; presets use name thumbnails and a schematic of their major settings.
Focused items have a light tint; sticky processing selections have a distinct
background fill. The inspector shows first-frame geometry and available acquisition
metadata. Unknown scan rate, color mode or duration remains unavailable.

**Apply preset to selected assets** previews and confirms a durable population
operation. The server freezes the exact revision, project storage policy and
membership, then schedules bounded asset work through the existing leased
segment worker. Each asset is decoded forward once with a rolling correction
window; shared in-memory functions produce preprocessing, segmentation and
supported CPU refinement outputs. Source checksum verification is explicit;
source facts, correction windows, actual decoded input hashes, preset settings
and output codecs are retained. Existing source frames are never overwritten.

Use **Open recorded products** in run status to inspect paged completed-frame
products and ROI images. **View in Review** opens the exact projected generation,
including committed frame ROIs when a job is incomplete. Successful completion
publishes the complete generation and initializes its Production preference only
when that asset has no existing preference. Replays preserve observation IDs,
payload references and annotation revisions. Mask-artifact preprocessing and
unsupported Oracle refinement recipes remain blocked explicitly. Production ML
evidence is not part of this preset schema; Explorer's manual evidence is RAM-only.
Cancellation may retain already completed checkpoints and materialized source
frames; it never publishes a partial frame product set. Unreferenced staged
blobs can remain after cancellation or failure and need reference-aware cleanup.
The worker bounds correction/result arrays, but large candidate populations and
full-movie throughput still require realistic workload validation.

### Correcting frozen acquisition facts

For an unprocessed registration, **Import → Edit registration** edits its source
context directly. Once processing or frozen intent exists, use **Correct
acquisition facts** in that dialog. Supply a reason and the corrected facts;
collections are retained. The server verifies the original source checksum and
creates a linked, zero-job successor registration, then archives the predecessor
in the same transaction. Frames, jobs, observations, annotations and frozen
references remain attached to the original UUID. Superseded history cannot be
restored through ordinary Restore. Use **Open in Explorer** for the corrected
registration. This action changes scientific registration facts; it does not
rewrite original files or reprocess existing records.

### Presets and Explorer

Open **Presets** from the Process rail to create a project preset or append an
immutable revision. Preprocessing correction intent is required. Optional scan
mode and foreground-polarity constraints default to any source, but declared
mismatches block production application. Explorer instead warns on declared
compatibility mismatches without changing acquisition facts. The editor uses `/v2/preset-options`, the same
server-owned parameter definitions used by interactive and production execution.
The classical preset stages are preprocessing, segmentation and ROI refinement;
production extraction/background recipe management and classification remain open.
Explorer generates temporary mean backgrounds and flatfield profiles from
the correction window around the selected registered source frame.

Open **Explorer** from Process or Presets and select a registered image, image
sequence or video. Source inspection requires no preset or processed frame.
Explorer uses a minimal **Pelagia Explorer** header with a return to presets
and the user badge; the project selector and bottom application status bar are
hidden. Source access and saved records still use the authorized project.
Choose a complete draft or load an exact preset revision. Use the stage
navigator and product selector to inspect preprocessing, segmentation and CPU
refinement outputs. Change the asset or frame in **Source**. Later stages keep
the same source and show their own settings. Numeric input changes trigger debounced previews automatically.
Cancel stops in-flight work; Retry preview appears only after failure/cancellation. Automatic-update
preferences are not part of the workbench.

Supported stages call the same production functions over arrays. Each stage
validates and previews only its inputs, so changing ROI refinement leaves
preprocessing and segmentation results current. Scoped RAM sessions retain
source and upstream previews; cancellation can evict a worker's cache,
which is reported on recomputation. Last-good evidence keeps its own source,
settings and geometry while a replacement is pending, cancelled or failed.
The scientific order is ingestion, raw background/flatfield correction, conditional
inversion, thresholding, mask augmentation, then ROI assembly/filtering. Light-field
(light background/dark objects) is inverted **after** correction; dark-field
(dark background/bright objects) is already standardized. Source bytes remain
unchanged. Persisted `source_foreground_polarity` names the objects: `dark` means
light-field/invert, while `bright` means dark-field/keep. Registration and preset
compatibility controls show acquisition terms rather than these ambiguous raw
values. Binary threshold/augmented/refined masks always show white foreground;
account display inversion applies to derived intensity images; original source
frames and binary masks ignore that preference.
Choose **Correction mode**, adjust its limits if needed, then set **Correction
window**. A new correction starts with a minimum of 0 and a maximum of 255. The window follows the current frame of the selected registered
source: 1 uses that frame; 3 averages the previous, current and next frames.
At source boundaries the window shifts to keep the requested frame count.
For example, width 5 at frame 1 uses frames 1–5; the last frame uses the last
five frames. A source shorter than the requested window is rejected explicitly.
Even widths include one extra following frame in the interior. Backgrounds average
pixelwise; flatfielding averages line-scan intensity using the production axis.
No correction-frame picker, sample binding or direction selector is required.

The window size is a processing setting saved with the preset. The server uses
ingestion's shared mean finalizers in RAM, recording the actual source frames,
axis and generated-array hash in the preview provenance. Navigating frames
recalculates the corresponding window automatically. Legacy saved experiments
with explicit support references remain readable; entering a window replaces
that prototype binding. Missing mask/Oracle bindings continue to fail explicitly.

For **Segmentation**, **Preview product** offers the preprocessed frame with
candidate bounding boxes, a binary threshold image, a transparent red threshold
overlay, and the augmented binary mask. These display choices use the same
accepted result without another processing request. Box coordinates and mask
pixels remain aligned through cropping, zooming and resizing. Candidate ROI
inspection remains a separate gallery choice.

**Mask augmentation layers** starts empty in new presets/configurations. Choose
an operation and **Add layer**; layers run in the displayed top-to-bottom order.
Drag the layer handle to reorder it, or use the arrow keys on the focused
handle. Use its edit icon to open a dialog for that operation’s parameters.
Repeated operations have independent parameters. Disabled layers retain their
settings. Invalid layers block segmentation and its downstream previews, as
well as saving the full preset. Legacy presets are translated
without dropping their recorded operations; historical stored revisions are not
rewritten. Presets and Explorer share this editor and the production algorithms.

Use the **Source** tab to choose an asset and frame. The
single **Presets** list selects and names working configurations in place, with
Save preset, Lock/Unlock, Clone and Remove on the active row. Saving records
server-side processing settings and locks the matching configuration after
success. Clone before editing a locked reference. Develop and Compare are the
only workspace modes; Overview, Inspector, experiment/sample controls and
Preview state panels have been intentionally removed. Historical experiment
records remain readable through the compatibility APIs.

Candidate/refined products provide paged image/mask inspection using the shared
viewer. Full frames support wheel zoom, drag pan, Fit and 1:1. Compare links an
exact rectangle in source-image coordinates across full-frame panes, including
unequal crops and panel sizes; letterboxing preserves image proportions. Saving
presets never retains preview arrays or submits production work. Saved input
expectations detect source changes before replay; refreshing an input binding
remains explicit.

Compare automatically updates all checked configurations on the currently bound
source frame, stage and product without selecting or unlocking them. Outdated
or missing results run sequentially through the bounded Explorer worker/session;
current results are reused. Locks protect settings and do not prevent previewing
new data. There are no manual Preview now or Preview compared controls.

Pending state, failures and retry actions belong to the relevant panel. Cancel
stops the actual running configuration and the remaining comparison queue.
Changing source, stage, product or queued recipes retires obsolete work; late
responses cannot replace a result with a different identity. A failed/cancelled
run waits for Retry preview or a new scientific-input/settings change.
Retry after cancelling a comparison queue resumes its still-needed cancelled
configurations; a single failed configuration retries independently.

The current delivery is the foundation/live-Develop milestone. Scientific
correspondence, multi-frame evaluation, advanced evidence,
retained products and real Process handoff remain in the
[implementation roadmap](explorer-implementation-plan.md).

See [ADR 0005](decisions/0005-in-memory-scientific-execution.md) for the execution
contract and the separate durable-worker integration gate.

### Review observations

Review opens on **all completed retained results**. Select **Production-preferred
results** to use one explicitly preferred generation per asset. The first completed
preset generation initializes that preference automatically; later runs preserve
it. Alternative generations may describe the same biological targets and are not
a deduplicated population. Narrow to one source in the filter rail, or follow a link from Process
to review a run's results or a specific retained generation. The toolbar names
the scientific scope. Search by source name, exact observation or frame UUID,
ROI index, or method. Filter by method and sort by record order or area. The
server applies these controls across the chosen scope and returns more results
by cursor. The toolbar count reports the records loaded so far.

AVI frame counts are container hints. Sequential decoding stops at its first
failed read or decoder error and never skips ahead. When the header overstates
the population, packet proof is recorded for supported one-frame-per-packet
codecs (`rawvideo`/MJPEG) when available. Missing, unsuccessful, or disagreeing
verification completes with visible warnings while retaining the contiguous
decoded prefix; intended capture completeness is never inferred from a header.
Correction windows keep their full width at the actual decoded start/end. If no
such window can be formed, completion records zero valid outputs and creates no
Review generation or Production preference. A retry reuses matching checkpoints.

For an existing installation, run database migrations followed by
`pelagia migrate-recipe-observations --project-id PROJECT_UUID` to index retained
products. This metadata-only operation is idempotent, preserves products and
annotations, and reports failures. Completed generations remain separate from
partial/failed history. `--batch-size` controls keyset page size rather than a
total selection limit; failed pages are reported while later pages continue.
The printed `next_cursor` can resume an interrupted command with `--cursor`.
Dataset packaging and full export parity retain their
separate acceptance gates.

**Plot** offers scatter plots of any pair of supported numeric ROI measurements.
Choose the axes, color by source or run exploratory k-means on the standardized
axes, and use the plot controls to zoom, pan, or brush. A point focuses its exact
ROI in the inspector. With the plot focused, use Left and Right to step through
its points, Space to toggle selection, and Enter to open the viewer. Brushing
adds the displayed points in the rectangle to the shared Review selection.
The plot distinguishes matching observations, missing values and a sampled
display. Cluster assignments describe the plotted points and have no effect on
their annotations.

**Table** shows an ROI preview on each row. Its thumbnail slider changes the
row height and preview size from 50% to 200%. The browser remembers the scale.
Use Up and Down to move focus, Shift with an arrow to extend selection, and
Enter to open the viewer.

**Annotate** shows image tiles and keeps the annotation controls below the
results. Stage a label from the taxonomy or search by name or concept ID. Click
any shortcut key from **1** through **0** to edit its assignment. Press an
assigned key to label the focused ROI. **Auto-advance** moves to the next ROI.
Batch actions apply to all selected ROIs, including a saved **Select all
matching** selection. Gallery, Table, Plot and Annotate share the selection.

Under **Review → Filters → ROI geometry**, use either slider handle or enter
an exact minimum or maximum for bounding-box area, width-to-height ratio, or
contour area. Area sliders use square-root spacing and show values in px².
Bounds are inclusive and apply across all pages. Remove a filter from its chip
above the results or clear it in the sidebar.

The compact gallery footer groups Fit tiles, 1:1 pixels, scale and pagination.
Choose **ROI image size** in the Order menu or Table header to sort by the
crop's width × height across all matching pages. Enable the column from the
table gear if it is hidden. **Mask area** orders the recorded object area.
Fit tiles
contain the whole image; pixel mode preserves relative native dimensions under
one zoom factor, with explicit proxy/fallback indicators. Display preferences
persist across pages and image views. Pixel scale bars use the contained ROI
rectangle and remain accurate when the inspector is resized. Physical units
require calibration and are not inferred. Resize panes with the dividers or
arrow keys; Home/End select their limits. Narrow layouts use drawers.

Click a tile, row, or plot point to focus it for inspection. Double-click or
press Space to toggle selection. Use Shift with an arrow to extend selection
across ordered tiles or Table rows.
Gallery and Table share focus and selection. Focus drives the inspector. Its
ROI and Mask tabs show the current crop, and provenance exposes the source
record IDs and producing generation. Editors and managers can record a human
label with notes and inspect its history. Managers can verify referenced
payloads for a completed generation.

Press Enter on a focused observation or use **Open image viewer** to inspect
the original-size PNG. Use the wheel to zoom around the pointer and drag to pan.
`0` fits the crop, `1` shows one source pixel per CSS pixel, and `M` toggles
line measurement. Arrow keys step through loaded results. Fit or 1:1 stays
active as you move between crops. Manual zoom and pan reset to the last chosen
preset on the next crop. The viewer can show
crop-local detection bounds, a mask overlay with adjustable opacity, and a
scale bar. Readout and measurements use crop pixels. The original-size PNG,
mask, masked ROI, and annotated ROI are available as downloads.

### Export geometry

Open Export from Review to carry the generation and any selected ROIs, or enter
a generation UUID in Export. Choose **Selected ROIs** or **Whole generation**.
The selection is available while the workspace is open. The generation total
appears when the backend supplies the count. Opening a selected-export link in
another tab or refreshing requires a new selection or an explicit switch to Whole generation.
Project-wide Review can send a selection from one loaded generation into the
current geometry export. Multi-generation data products remain open.

**Preview geometry** shows the observation total, missing area values, and
area bins in square pixels. **Download geometry ZIP** exports that same scope
as `observations.csv`, `area_bins.csv`, and a checksummed `manifest.json` with
run provenance. A selected ZIP records the exact observation UUIDs. Export
history lists existing project artifacts. Geometry supports up to 1,000
immutable observations per download.

Frame filmstrips, additional scientific plots, geometry editing, calibrated or persistent
measurements, configurable export transformations and formats, and durable v2
export jobs remain later checkpoints. See the [Review audit](ui-audit.md) for the
design baseline and remaining parity work.

## Parity milestones

1. Align the workspace shell and Review with the legacy workbench, with a browser
   check of gallery, table, inspector, theme, and narrow layout.
2. Restore source browsing and scoped queue visibility. Verify registration,
   refinement, Production promotion, and export with an isolated project.
3. Stage immutable source bytes with an ordered checksum manifest. Bind
   extraction and segmentation to that manifest, then add server-side run
   planning and frozen selections. Verify source drift, crash recovery, and
   retained identities before extending legacy processing compatibility.
4. Bring imported Registry observations, datasets, comparison, and durable
   selection-driven exports into Review and Export. Exercise round-trip and
   legacy migration fixtures.
5. Validate scale, archival recovery, and the deployment and rollback paths
   before a default cutover.

## Shared left rail

The workspace keeps the four-mode header navigation and adds a shared desktop
left rail. Import provides scoped roots/navigation and source filters. Process
provides project asset search, kind filters and Presets/Explorer entry. Review retains its authoritative
filter rail. Export provides product/history navigation and loaded-history
status. Administration provides desktop section navigation. The rail uses the
existing resizable/collapsible `WorkbenchPanes` behavior and becomes mobile
responsive. Rails continue to the bottom frame; the Process lower basket belongs
to the center asset pane rather than spanning either rail. Focused desktop and
narrow browser interaction acceptance has passed.

The authoritative sidebar contract is [the sidebar specification](sidebar-specification.md).
Its stable anatomy is Browse, Scope, Filters, adaptable scientific content, and
a persistent footer. Rail controls define the server-side population shown in
the central workspace; they are not merely navigation. Current Import/Process
controls are transitional until complete entity coverage, collections/profiles,
facets, counts, and hierarchies are available. Export history status is only a
loaded-result convenience until a server-side history filter exists.


### Sidebar query-surface implementation update

The [owner specification](sidebar-specification.md) is authoritative. All four
scientific modes share the rail structure and pinned system-status footer,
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

## Fresh-video preparation and tiling boundary

Import preview may inspect sources without guessing scan mode or polarity;
new v2 registration requires both facts and a line-scan axis where applicable.
Exact legacy-default replay remains compatible. New inputs are ingested as full frames. Multi-frame tiling is
retired for new requests and legacy queued requests with `n_tile>1` fail
clearly; historical tiled records remain readable. For fresh video, guard the
source hash and freeze options, then queue extraction, background/preprocess,
and segmentation. Refresh refinement afterward; preparation does not
automatically refine or promote a generation. Preparation uses decoded-byte/frame-count segmentation batches. Refinement
uses complete snapshot paging with per-input byte/manifest budgets and bounded decoded batches;
broader asynchronous large-population execution remains incomplete.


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

## Preset and Explorer checkpoint — 2026-12-02

The durable preset model and bounded Explorer behavior are governed by
[ADR 0004](decisions/0004-processing-preset-revisions.md). Preset persistence,
CAS conflicts, project isolation, normalized revision round-trip and hard source
compatibility were exercised in focused backend tests. Three focused browser
scenarios re-passed in **8.92 seconds** after the final correction-control fix.
Exact uint8/uint16 source-display safeguards passed three targeted tests; raw
preview preserved zero frame records.

Explorer source selection is independent of processing: any active registered
image, image sequence or video may provide a selected original source frame.
The workbench searches and pages registered assets, and requests that frame
directly rather than reading a derived frame record.

The live development stack restarted under the idle guard, applied migration
`0049`, and served the four preset/Explorer endpoint families through both the
API and web proxy while preserving the existing camera asset registration. The
broad isolated run passed **1,109 tests** with one unavailable JPEG XS skip in
**158.68 seconds**. Contracts, client/web checks completed with zero errors and
warnings, and the production build passed. This evidence covers management,
resolution and raw read-only preview only; Apply, full algorithm preview and
the complete generation/Review projection remain incomplete. The registered-source
preset executor described above now publishes immutable recipe checkpoints.

## Registered-source Explorer interaction — 2026-12-02

Explorer can open any active registered image, video or image sequence without
requiring processing or a preset. Its Source pane searches and pages registered
assets, preserves a selected item across filtering, and maps the displayed
one-based frame number to an exact zero-based source frame. It always uses the
read-only original-source endpoint; selecting another source/frame preserves
the unsaved recipe draft.

The real 480×320 microscopy source passed a focused browser flow in **8.02
seconds**, with reviewed light 1440, dark 1280 and narrow 390 captures. Six
focused backend source-preview tests and a separate mocked search/paging UI
interaction passed. These focused checks are separate from the earlier broad
suite and do not establish processing execution or algorithm-preview parity.

## Memory preview lifecycle — 2026-12-02

Use **Run memory preview** to evaluate the current source frame and preset draft.
**View** switches between the returned source, preprocessing and mask stages.
ROI boxes use the returned source origin; the inspector distinguishes registered
source polarity from processed polarity and shows the actual scientific
measurements and timings. **Cancel preview**, a source/frame change or a
parameter change discards an obsolete request/result. **Save as new revision**
is the only operation here that writes a preset; previewing does not publish
scientific products or schedule durable work.

Operational budgets are documented in the
[API contract](api-contract.md#in-memory-recipe-preview). Exceeding one produces
an explicit refusal rather than changing image resolution, truncating scientific
results or selecting a different algorithm. Correction/mask/Oracle bindings
and nonzero-origin cropped frame-expansion refinement require further adapter
work. Production application and the durable worker migration remain separate.

Validation for the memory-preview checkpoint: the broad isolated run passed
1,132 checks and skipped one unavailable JPEG XS codec test. Its shared-fixture
browser setup failure was corrected by copying the existing still to a separate
fixture source; the complete combined Review browser acceptance then passed in
49.03 seconds. Real PostgreSQL/API guards and scientific-record/blob nonmutation
passed focused tests. Contracts, client/web checks and build passed; actual
microscopy stage overlays were reviewed in light/dark layouts, with narrow
viewport coverage. This remains a bounded CPU-preview acceptance, not full
Explorer parity or production-worker readiness.

## Durable array processing developer checkpoint — 2026-12-02

Explorer remains sandboxed in RAM. The same operations now also have an internal
durable frame-recipe adapter: `plan_frame_recipe` freezes settings, input/context
and project codecs; an existing SEGMENT job containing `memory_recipe_units`
executes and publishes immutable checkpoint products. `read_recipe_product`
resolves those products within their project. `migrate_frame_recipe_input`
explicitly fills missing legacy typed metadata without re-encoding source data.

Existing API/CLI calls retain their public entry points through compatibility
adapters. Packaged frame and ROI image defaults are JPG, masks zstd; existing
explicit project codecs and historical jobs are preserved. This does not enable
the still-incomplete preset-consuming Build Run or preferred-observation
publication. See [ADR 0007](decisions/0007-durable-array-io-and-compatibility.md)
for the library contract, example and acceptance boundaries.

### Manual thresholds and Otsu ceilings

A manual threshold of 100 is distinct from **Maximum Threshold**, which caps
computed Otsu thresholds. As approved, new v2 preset settings default that Otsu
ceiling to 255; manual threshold remains 100. Existing explicit ceilings, saved
presets and deployment configuration are preserved. Neither value is a substitute
for the required background/flatfield correction and source-polarity handling.

### Explorer outlines and restored drafts

The segmentation frame shows solid red detection bounds and solid dark yellow
crop bounds, including recorded padding and edge clipping. The legend identifies
both; all detection outlines draw above the crop outlines. Both use accepted
result geometry, including the preprocessing crop origin, so editing padding
does not silently change an older snapshot's overlay.

Explorer upgrades restored browser drafts and reopened definitions that still
contain legacy augmentation fields. Explicit layer arrays, including an empty
array, remain authoritative; legacy-only recipes translate to the ordered stack.
This changes the editable draft, not a historical server revision. New mixed
schema API submissions still fail validation.

If a source no longer matches an experiment's saved binding, the alert exposes
**Refresh input binding** directly above the workbench. Refresh explicitly reads
the current registered source and replaces the focused binding only after a
successful read. Failed reads retain the prior binding. Samples and saved
experiment revisions remain unchanged until their own explicit edit/save.

### ROI and refinement inspection

Candidate and refined ROI galleries show one scientific crop per tile. The
refinement stage opens the ROI gallery by default. **Changes from candidate**
overlays green added pixels and red removed pixels on the image; unchanged
pixels remain visible. The baseline is the primary candidate seed, including
when overlap reconciliation consumed other candidates. Pixel counts are exact
foreground set differences, rather than contour-area measurements. The overlay
selector also offers candidate mask, refined mask and image-only views without
running processing again. Image inversion affects the intensity image only.

Inspecting an ROI opens the shared image viewer with the same aligned overlay,
candidate identity, change counts and recorded split/merge details. RGBA change
overlays retain their colors and transparency; they can be downloaded separately
or included in an annotated image. They are not binary selection masks.

Recorded residual split parents/children and candidates consumed by overlap
reconciliation appear on the corresponding tiles and in inspection details.
Connected-component counts within one ROI are displayed separately: they do not
establish a lineage relationship. Population totals expose original candidates,
returned refinements, synthetic split candidates and recorded consumed inputs.
Candidates lacking both a returned result and recorded consumption are listed
explicitly. Optional images/overlays can be unavailable under rendering budgets;
that does not remove measurements or lineage records.

### Name and lock a finished preset

Select or rename a preset directly in the **Presets** list. Enter or leaving the
name field commits the local name; Escape restores its prior value. Names are
metadata and remain editable while scientific settings are locked. **Save preset**
on that row saves the named server recipe and locks its settings after success.
Saving an unchanged name appends an immutable revision to its existing preset
with a current-revision check; changing the name creates a distinct preset.
Failure preserves the draft. Lock/Unlock and Clone operate in the same list.

The asset/frame picker is always visible within the open controls rail and has
no search or collapsible source section. Develop and Compare are the only view
modes. The separate inspector, preview-state card, experiment/sample workflow
and Overview tab have been retired. Previously saved experiment records and
compatibility APIs remain intact; the current UI does not create those records.

All full-frame images support wheel/button zoom and drag pan. Compared frames
share one exact source-coordinate rectangle, including across unequal crop
origins, panel sizes and resizing. Letterboxing and clipping preserve that view
without stretching pixels or inventing crop coverage. ROI populations remain
independent. Original source frames ignore the global display-inversion
preference; processed intensity images retain it and scientific mask colors stay
unchanged.

### Explorer ML evidence step

After ROI refinement, select **ML evidence** to choose an Oracle Builder model
and **Run model** against the selected frame and preset’s refined ROI population.
This step owns model controls, per-ROI evidence cards, and pending/ready/stale
status; it does not edit ROI geometry. Classical previews stay automatic, while
ML runs only on explicit request. Switching back to refinement and returning
retains the current session’s evidence; changing source, settings or model
withholds obsolete results. This UI step does not add production classification
to the saved preset recipe.

ML results support **Thumbnail**, **List**, and **Filmstrip** views. Thumbnail
size, view, sort and list-column preferences persist locally; presentation
changes reuse the same evidence without running a model again. Sort by predicted
label, confidence, top-two probability gap, ROI area or source order, in either
direction. Missing numeric evidence sorts last. The top-two gap is the largest
minus second-largest class probability, not calibrated uncertainty. Confidence
uses the probability associated with the primary decision’s class.

Tiles show the image, resolved label and probabilities. **Evidence details**
retains exact class/label identifiers, ROI/candidate IDs, source order, hashes,
timing, embeddings and supplemental model outputs. Select an image to inspect
it in the shared scientific viewer. The list reuses shared column controls.
Rendering pages contain 48 results; all returned evidence remains available.
Names come from Oracle `label_name` (legacy display fields remain supported),
or an explicitly provided, fingerprint-pinned model label catalog. Unresolvable
identifiers remain explicit; Pelagia does not infer taxonomy names.

Clustering models display their recorded cluster/novelty decision and cluster
similarity separately from class confidence. Similarity can be negative and is
not a probability. Both list columns and sorting support cluster similarity.


## Status start page

After selecting a project, Pelagia opens **Status**. The brand and sidebar footer
return here; explicit links to Import, Process, Review, Export and Explorer keep
their destinations. Status shares the normal left rail and right inspector.

- **Activity** lists recent project jobs, with archived history hidden by default.
- **Assets** and **Collections** show aligned stage-progress columns. Defaults
  follow recorded stages; Columns can expose other known stages. Missing work
  stays unknown. Collections may overlap, so their counts are not additive.
- **Queue** shows queued, leased, working and paused jobs.
- **Health** shows API/database/queue availability, project queue conditions,
  server-wide worker counts and SkerryKV health. Server admins can see reported
  disk use, cache memory, the hit rate, and other cache counters. Hot and cold
  roles sharing an endpoint appear once. Health probes SkerryKV separately
  from the project queue so a storage outage leaves queue information readable.

Select a job to inspect its record and paged event history. Click again or press
Space to toggle sticky selection; Shift adds the inclusive displayed range.
Selections survive filtering and pagination, and clear when project/authority
changes. Pause, resume, stop and archive can operate on the explicit selection.
The inspector also provides individual controls and retry. Stop records
cancellation; workers observe it at safe boundaries and prior committed products
remain. Pause requests for working jobs remain visible until acknowledged.
Only terminal jobs can be archived; restore before retrying. Archive history
retains authenticated actors and reasons, and never deletes products or jobs.
Historical failure totals remain recorded after archival.

Click **Needs attention** in Status or Job Queue to review failed jobs and
jobs that exhausted their retries. Select the jobs to requeue and choose
**Retry stopped jobs**. The dialog lists unarchived failures across the project,
including jobs hidden by the current queue view.

Tables have configurable columns. Job activity sorting applies across all
matching jobs. Data pages are bounded server-side, and Load next page appends
records while preserving selection.

**Process → Job Queue** opens the same project queue and detailed job inspector
inside the Process workspace. Assets, Presets and Job Queue share the Browse
navigation. Include finished jobs to inspect completed/failed history, then Include
archived jobs when needed. Permissions and job controls are identical to Status.
**All queue jobs** includes queued, active, and paused jobs. Use **Queued only**
to see jobs that are waiting to be claimed. In Job Queue or Status Activity,
choose **Hide completed jobs** from **Show** to keep failures and cancellations
in the list. **Completed jobs only** and **All jobs** show successful jobs again.
The filter applies across all result pages. The queue shows how many jobs are
loaded out of the matching total. **Load more jobs** appends the next page.
The Activity column shows the job summary and any current worker message.
The asset name has its own column. Show or hide either using the column menu.
The inspector shows when the job was created and first claimed. **Time to
finish** measures elapsed wall time from the first claim to the recorded
finish, including any pauses or retries. **Total age** measures time from
creation to finish for completed jobs and to the current time for active jobs.
Choose the **Progress** column header to sort by completion percentage. Unreported
percentages appear last in both directions. Active frame-based jobs show an
estimated processing rate in frames per second when a fresh sample is available.

Activity, queue, asset progress and collection progress offer **List**, **Thumbnails**
and **Filmstrip**. Sorting, focus, sticky job selection and inspector state remain
shared when changing views. Cards show original first source frames where available;
unattributed jobs show reported progress, and collections show asset counts
and recorded stage coverage. View changes do not queue processing or model inference.

Automatic refresh holds while additional pages are open; Refresh returns to the
first page. Late, cancelled and prior-project responses cannot replace the current
view. Errors retain an explicitly stale prior snapshot rather than inventing a
successful empty response.

Stage progress describes attributable execution, not preferred scientific-result
status. A registered recipe uses committed frame checkpoints and a recorded source
frame total, distinguishing live reported totals from final decoder-confirmed
counts. Submission stages aggregate their batch cohort; unfinished planning,
mixed units and unpartitionable multi-asset counters remain unknown. A lone
legacy job can report its own state without proving complete asset processing.
Collection stage coverage distinguishes assets with recorded work from the full
collection population. Different evidence sources are not combined into one
misleading percentage.

Whole-series retry also requires restoring archived retryable children; a conflict
rejects the whole retry before sibling jobs are requeued. The database independently
fences archived jobs from active states, including older/direct update paths.

### Video completion, ML evidence, and segment workers — December 3, 2026

For video, the first failed decoder read or OpenCV decoder error is terminal.
Pelagia retains the exact contiguous prefix already decoded and never seeks past
that failure. Header mismatch, damaged EOF, unavailable packet proof, or packet
disagreement completes with visible reported/decoded-count and coverage warnings
so an operator can judge the retained outputs. Packet proof is recorded when
available, but does not gate completion. A configured correction window is never
narrowed: when the decoded prefix cannot fill it, the job completes with zero
valid outputs and an explicit warning, creating no Review generation or
Production preference.

An optional preset **ML evidence** stage stores machine results separately from
human annotations; Explorer inference remains an explicit interactive action. It pins a sealed Oracle Builder `model_ref` and SHA with
the preset revision, uses bounded production batches, and retains durable
per-observation retry state. Legacy presets remain unchanged unless they opt in.

The local stack currently runs four `segment` workers. Set
`PELAGIA_WORKER_COUNTS=segment=4` to override the count; stop cleans PID files
from earlier count configurations too. This is not a throughput benchmark. GUI preset-to-production-to-Review acceptance
passed with a fake Oracle, with light/dark captures. The local Oracle service also
returned a validated response for one retained ROI. Full-scale inference, model
quality, and PelagiaView parity remain unverified.

### Cross-preset stage reuse — December 4, 2026

Applying a preset revision plans against reusable completed stage results rather
than replaying every stage. A stage fingerprint binds the frozen registered
source checksum and acquisition facts, effective settings and upstream keys,
pipeline version, a bounded digest of relevant scientific code plus recorded
OpenCV/NumPy versions, and applicable storage policy. Preset naming alone does
not invalidate an identical scientific stage.

Exact refinement matches can run ML evidence only, or become a no-op when exact
sealed model/input evidence already exists. Existing generations, ROI IDs,
candidate lineage and annotations are preserved. Changed refinement reuses
segmentation; changed segmentation reuses preprocessing; changed preprocessing
invalidates downstream reuse. Prefix runs retain upstream descriptors and write
only the changed suffix. Reuse avoids AVI decoding but SHA verification still
reads registered source bytes. Coverage, damaged-video warnings and fixed
correction-window semantics remain attached. Legacy jobs without current
implementation fingerprints stay visible but require a new run before reuse;
there is no silent legacy blessing. Workers validate each job against its saved
preset revision and registered source. A deployment can resume a job from its
completed checkpoints. New frames record their own implementation. A generation
with mixed implementation provenance stays available in Review and is excluded
from exact cross-job stage reuse.
Migration 0059 is applied; integrated ML,
browser, and local-service acceptance passed. These checks do not establish
scientific-model quality, realistic-scale throughput, or full feature parity.

Validated acceptance: baseline processing → add ML in Explorer without changing upstream settings → apply with the same ROI IDs and generation → repeat without another inference run. Review can pin an inference run independently of human annotations; focused scopes prefer completed evidence. Source checksums and cached-product hashes are still verified, so reuse avoids analysis and AVI decoding rather than all storage reads. The local Oracle workflow was also checked with one real 2048 × 2048 retained frame and 69 ROIs in an isolated schema.


### Processing steps summaries

In **Process → Processing steps**, choose **Collections** or **Project** from
**Summarize by**. Each step shows how many registered assets have completed it.
The summaries use the same preset comparison as the Assets view and include
all registered, unarchived assets, including assets beyond the loaded list.
An asset assigned to multiple collections counts in each of those collections
and once in the project. Use **Refresh totals** to check progress again.
The **Project** view also shows **Registered source frames** and
**Production ROIs**. The frame total uses registered image and video frame
counts. The ROI total matches the unfiltered Production population in Review,
including completed ROI imports.

### Process Run basket

In **Process → Collections**, focus a collection and choose **Add to run
basket** in the inspector. Pelagia adds the collection’s active source assets
to the current basket and counts assets shared by selections once. The basket
holds these asset IDs for the current project and tab.

Choose **Preview run** to review the selected assets, remove individual entries,
or clear the basket. Choose a preset and immutable revision and select **Queue
run**. Pelagia opens run status after accepting the request. You can return to
the status from Process. For **Select all matching assets**, the dialog shows a
paged preview of the query and keeps individual exclusions when the server
captures membership for the queued run.
