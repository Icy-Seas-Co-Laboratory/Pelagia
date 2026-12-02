# Pelagia web workspace

The SvelteKit workspace runs from `apps/web` independently of the Python
backend. `packages/api-client` supplies the generated v2 types and the session
transport. Session credentials stay in the mounted tab. The server directory
always includes same-origin `/api`. Set `PELAGIA_SERVER_DIRECTORY` to a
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
first project from the workspace. Sessions stay only in the current browser tab,
so reloads and deep links return to sign-in before opening the requested project.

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

The workspace uses a compact branded header, shared light and dark controls,
global image inversion, and a project queue summary that refreshes while the
tab is visible. Review uses collapsible filter and inspector panes. Drag either
divider or use its arrow keys to resize it, with Home and End for the limits.
Widths persist in the browser. On narrow screens the panes open as drawers.

Fit tiles show the full ROI within a uniform cell. Original pixels preserves each
crop's source dimensions at the selected scale. Items without verified native
images show a labelled proxy or fit fallback. The scale runs from 50% to 300%.
Image requests from the gallery are limited to four at a time. Zooming the
gallery changes layout without requesting a new rendition for each scale.

Click a tile to focus it, use its checkbox, Space, or Ctrl/Command-click to
toggle selection, or Shift-select to extend a range in the current order.
Gallery and Table share focus and selection. Search, method and area sort apply to loaded
observations. Review can browse Production sources or open a specific retained
generation from Process.

Double-click a tile, press Enter on it, or use **Open image viewer** to inspect
the original-size PNG. Use the wheel to zoom around the pointer and drag to pan.
`0` fits the crop, `1` shows one source pixel per CSS pixel, and `M` toggles
line measurement. Arrow keys step through loaded results. The viewer can show
crop-local detection bounds, a mask overlay with adjustable opacity, and a
scale bar. Readout and measurements use crop pixels. The original-size PNG,
mask, masked ROI, and annotated ROI are available as downloads. The inspector
shows record IDs, generation provenance, and human annotation history.

Import browses configured server locations and previews and registers one
server-side video or image sequence. Manual paths are also supported.
Registration checks the preview checksum and creates acquisition and asset
identities. Frame extraction remains a separate operation.

Process browses the current project, queues a versioned refinement run, and
reports per-generation publication and job status. It has a separate run
basket with remove and clear controls. Build Run previews which assets will
queue refinement, reuse an existing generation, or are blocked. The API checks
the preview again on submission and asks for a fresh preview if the plan changes.
Managers can explicitly set a completed generation as preferred in Production.
Run links open retained observations in
Review. Authorized users can revise human labels on an immutable observation.
Export previews and downloads
geometry for one generation and reads the existing project artifact history.
Geometry editing, persistent measurements, and durable v2 export jobs are later
checkpoints. See the [Review audit](ui-audit.md) for the design baseline and
remaining parity work.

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
