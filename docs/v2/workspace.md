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

Use a migrated backend, scoped login, and a CPU worker with the
`versioned_roi_refinement` stage. The development server forwards `/api` to the
API target. Production Node output is under `apps/web/build`. A same-origin
deployment needs an external proxy serving the API at `/api`; the Node build
can also connect to a configured remote API. This workspace is optional during
the existing PelagiaView deployment.

## Available workflows

Import previews and registers one server-side video or image sequence.
Registration checks the preview checksum and creates acquisition and asset
identities. Frame extraction remains a separate operation.

Process browses the current project, queues a versioned refinement run, and
reports per-generation publication and job status. Its run links open retained
observations in Review. The focused inspector fetches an authenticated image on
demand and applies image inversion in the browser. Authorized users can revise
human labels on an immutable observation. Exports previews and downloads
geometry for one generation and reads the existing project artifact history.
Geometry editing, sustained scale measurements, and durable v2 export jobs
are later checkpoints.
