# Pelagia web workspace

The SvelteKit workspace runs from `apps/web` independently of the Python
backend. `packages/api-client` supplies the generated v2 types and the session
transport. The bearer token and its API address are saved in tab-scoped session
storage. The server directory always includes same-origin `/api`. Set
`PELAGIA_SERVER_DIRECTORY` to a
comma-separated list of additional browser-accessible Pelagia API base URLs.
Availability checks go from the browser to the selected server with a short
timeout. Remote APIs need to allow the workspace origin through their CORS
configuration.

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

Choose a configured server or enter an API address. The sign-in page probes
the active server's health and checks for the v2 refinement capability. Enter
your credentials and, optionally, a project key. An administrator whose account
needs its first project can create or recover it from the sign-in flow. The
workspace opens Process by default or returns to a valid project link.

The header switches between Import, Process, Review, and Export and between
projects available to your account. Choose System, Light, or Dark and toggle
image inversion for display. The footer shows the current project, API base,
and active and queued job counts. It refreshes while the tab is visible.
Log out to clear the saved session. An expired or revoked session returns to
sign-in. If the API is temporarily unavailable during reload, use **Retry session**.

### Import a source

Open a configured server location, browse its folders and files, or enter a
server path. Let Pelagia detect the source type or choose Video or Image
sequence. **Preview source** reports the filename, type, size, item count, and
checksum. **Confirm registration** rechecks the checksum and creates the
acquisition and asset records. Frame extraction remains a separate operation.

### Process assets and inspect runs

The asset table lists name, type, size, and any preferred generation. Click a
row to inspect the asset. Double-click it or press Space on its filename to add
or remove it from the run basket. The basket holds up to 16 assets and stays available across mode
changes in the same project. Remove individual entries or clear the basket.
Choose **Complete missing work**, **Reuse completed generations**, **Reprocess
selected assets**, or **Create an experiment**. Compatible generations can be
reused under the first two policies. Reprocessing and experiments can create
alternative generations for the same asset.

**Build run** previews which assets will queue, reuse an existing result, or
be blocked. Confirm the plan to submit it. If the inputs or eligibility change,
refresh the preview before confirming again. The current pipeline starts with
retained segmentation candidates and runs versioned identity refinement.

Run status distinguishes published scientific outputs from the job's state.
Authorized users can pause, resume, cancel, or retry eligible work. Managers
can make a successful generation preferred in Production. Open a generation
from its run to review the exact result. Earlier generations retain their IDs.

### Review observations

Review opens on the project's Production observations across all preferred
sources. Narrow to one source in the filter rail, or follow a link from Process
to review a run's results or a specific retained generation. The toolbar names
the scientific scope. Search by source name, exact observation or frame UUID,
ROI index, or method. Filter by method and sort by record order or area. The
server applies these controls across the chosen scope and returns more results
by cursor. The toolbar count reports the records loaded so far.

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

**Registry** opens with an image gallery and current human labels. **List**
shows a small ROI image and the actor and date for each current label. The left rail shows the
project label hierarchy and filters the full scope by annotation state or an
exact label. **Use** stages a label in the classification tray. Choose a label
by name or concept ID, assign it to the focused observation, or configure 1–9
shortcuts. Auto-advance moves focus after a successful save. The tray can be
resized or collapsed. **Annotate** in List and **Edit focused annotation** in
Images open revision history and editing with notes. Project editors can also
add a label from the inspector. Gallery, Table, Plot and Registry keep the
same observation selection.

Fit tiles show the full ROI within a uniform cell. Original pixels preserves each
crop's source dimensions at the selected scale. Items without verified native
images show a labelled proxy or fit fallback. Normalize height renders ROIs at
the same displayed height, preserving each image's aspect ratio. Adjust the gallery scale from 50% to 300%
or reset it to 100%. Drag either divider or use its arrow keys to resize it, with
Home and End for the limits. Widths persist in the browser. On narrow screens
the filter rail and inspector open as drawers.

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

Frame filmstrips, scientific plots, geometry editing, calibrated or persistent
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
