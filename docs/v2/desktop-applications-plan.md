# Pelagia Server and Pelagia Client: Tauri implementation plan

Date: 2026-12-06. Status: implementation in progress; desktop release acceptance
remains incomplete. See the [development/beta guide](desktop-beta.md) for the
implemented paths and recorded evidence. The owner requested two Pelagia applications and a separate
Oracle Builder application. This document plans the two Pelagia applications;
the [Oracle Builder plan](../../../oracle-builder/docs/desktop-application-plan.md)
covers the third application in its sibling repository. The companion link
assumes the existing sibling checkout layout.

The [implementation specification](../../PELAGIA_V2_IMPLEMENTATION.md),
[UI standard](../../PELAGIA_V2_UI_STANDARD.md), and current scientific/API
contracts remain authoritative. This plan adds desktop delivery and service
management without changing scientific semantics or retiring browser access.

## Product boundary

Deliver three independently installable Tauri 2 applications across the two
repositories. A workstation may install all three; client-only machines need
only Pelagia Client. Existing headless servers remain valid connection targets.

| Application | User-facing responsibility | Background responsibility |
|---|---|---|
| Pelagia Server | Small administration window and system tray/menu-bar controls | Manage the local Pelagia service, API, processing/ML-dispatch workers, and explicitly owned storage processes |
| Pelagia Client | Existing scientific workspace: Import, Process, Review, Export, and contextual Explorer | No local database, worker, or model runtime; connect to authorized local or remote APIs |
| Oracle Builder | Model design, verification, training, evaluation, artifacts, inference status, and local runtime controls | Separately managed orchestrator, inference runtime, and admitted CPU/GPU workers; see companion plan |

Pelagia Server is a Tauri application, not just a Python daemon. Its installer
also supplies a separately supervised headless runtime. The tray application
must not be the lifetime owner of durable work. Pelagia Client is a second
Tauri application with its own identifier, installer, preferences, permissions,
and update lifecycle.

Oracle Builder stays a separate product and environment. Pelagia's ML worker
dispatches requests to Oracle; it does not execute TensorFlow/Keras locally.
No fourth desktop application is required by this plan.

```mermaid
flowchart LR
    Client[Pelagia Client - Tauri] -->|Authenticated HTTP API| API[Pelagia API]
    Browser[Existing browser workspace] -->|Authenticated HTTP API| API
    Manager[Pelagia Server - Tauri tray and admin] -->|Local service control| Runtime[Headless Pelagia runtime]
    Runtime --> API
    Runtime --> Workers[Pelagia workers]
    API --> Stores[PostgreSQL and SkerryKV]
    Workers --> Stores
    Workers -->|Established inference API| Oracle[Oracle Builder services]
    OracleApp[Oracle Builder - Tauri] --> Oracle
```

## Current implementation to reuse

Baseline: Pelagia commit `3f22a58` plus the current, extensively modified
working tree. These are source-review findings, not rerun test results.

| Foundation | Evidence and consequence |
|---|---|
| Separate backend and frontend | `apps/web`, `packages/api-client`, and `docs/v2/deployment.md` already support independently deployed web and API services. Preserve the browser build. |
| Injectable API transport | `packages/api-client/src/index.ts` accepts a fetch transport. Extend this boundary for desktop networking rather than rewriting scientific API methods. Audit direct fetch, image, media, and download paths too. |
| Server directory and sessions | `apps/web/src/routes/+layout.server.ts`, `routes/servers/+server.ts`, and `lib/server/server-directory.ts` use Node, cookies, and environment configuration. Desktop needs native/local equivalents. Browser bearer sessions currently use tab session storage. |
| Node web build | `apps/web/vite.config.ts` uses `adapter-node`; the help source endpoint is another server route. A static Tauri build requires deliberate route/build adaptation. |
| Worker administration | `Pelagia/api/routes/v2_worker_control.py`, `services/worker_control.py`, and `storage/worker_control.py` provide fixed CPU/ML profiles, administrative authorization, local-spawn opt-in, request identities, and cooperative stop. Reuse these contracts. |
| Stack and shutdown paths | `scripts/pelagia_stack_from_toml.sh` starts configured services and requests worker shutdown before stopping the API/storage. Extract reusable lifecycle behavior; do not ship a development shell script as the desktop supervisor. |
| Relevant tests | `tests/test_worker_control.py`, `tests/test_worker_control_api.py`, configuration/project-isolation tests, and the web Playwright suite provide starting regression coverage. Desktop service ownership and packaging remain untested. |
| Distribution constraint | `pyproject.toml` currently points `oracle-data-contracts` at a sibling editable checkout. Releases need a pinned wheel/artifact and must install without sibling source repositories. Native scientific/codec wheels also need platform qualification. |

## Recommended delivery defaults

- Build both Pelagia shells with Tauri 2 and Svelte/TypeScript. Keep Python
  services and scientific transformations in their existing layers.
- Recommend macOS Apple Silicon for the first complete workstation slice,
  followed by Linux x86-64. Qualify Windows Client independently; Windows
  Server requires its own service, dependency, codec, and filesystem checks.
  This order is a planning assumption, not a published support commitment.
- Connect to an existing PostgreSQL installation for the first usable server
  release. Offer managed SkerryKV only from an explicit installed profile;
  attaching to existing storage is supported. A bundled PostgreSQL distribution
  is a later packaging decision, not an implicit requirement or completed feature.
- Prototype with a prepared Python environment, then provide a pinned private
  runtime for the server installer. A release must not depend on a source
  checkout, shell activation, user-installed Python/Node, or dependency resolution
  on every launch. Node remains build tooling for static desktop assets.
- Keep application binaries, configuration, service state, credentials, logs,
  and user-selected scientific data in separate locations. Never place mutable
  databases or data inside a signed application bundle.

## Pelagia Server application

### Administration window and tray

Provide a small static Svelte interface with four sections:

1. **Overview:** stopped/starting/ready/busy/degraded/draining/failed state,
   API address, versions, dependency readiness, queue summary, and last error.
2. **Workers:** configured CPU and ML-dispatch profiles, limits, heartbeats,
   active work, start, and cooperative stop with received/applied progress.
3. **Configuration:** workspace/data roots, PostgreSQL connection, storage
   endpoints, API binding, Oracle endpoint, and login/startup settings. Validate
   changes before applying; show which settings require restart.
4. **Diagnostics:** bounded, redacted logs, service checks, version information,
   and an exportable diagnostic report without secrets or scientific payloads.

Tray actions: Open administration, Open Pelagia Client, Start server, Safely
stop server, Open logs, startup preference, and Quit manager. Closing the admin
window hides it. Quitting the manager leaves the service running and says so.
Stopping the server is a separate action showing active work and drain state.
Launching a second manager focuses the existing one rather than spawning a
second runtime. A service-level lock must independently prevent duplicate stacks.

Keep people/project administration in the existing permission-aware scientific
workspace. Host process control is a distinct local administration capability.

### Headless runtime and ownership

Introduce a small headless runtime entry point with start/status/drain/stop
behavior shared by desktop and supported headless installation paths. Proposed
module/command names must be finalized during P0, not treated as existing APIs.

- Use the OS service manager: launchd on macOS, systemd on Linux, and a Windows
  service adapter when Windows Server is qualified. Record user-session versus
  machine-service installation explicitly. Login autostart for the tray is
  separate from boot startup and logout survival for the service.
- The OS supervisor owns the runtime; the runtime owns its service graph.
  Reuse worker-control persistence and fixed profiles. Establish one owner and
  one restart policy per process; API controls and the runtime must not create
  competing worker fleets. Preserve standalone API/CLI compatibility.
- Record instance identity, desired state, process birth identity, executable
  version, and owned resources. A PID alone is insufficient to stop a process.
  Never adopt/terminate a process merely because it occupies an expected port.
- Startup validates configuration, credentials, storage and schema readiness,
  starts only owned dependencies, starts the API, then reconciles worker
  profiles. Report dependency failures without silently creating a new database.
- Shutdown stops admission of new work, requests cooperative worker drain,
  observes completion/checkpoint/publication status, and stops owned API/storage
  in dependency order. An interrupted drain must remain inspectable after restart.
  Forced termination is separate and must preserve lease fencing/recovery behavior.
- Explicitly attached PostgreSQL, storage, Oracle, and remotely supervised
  workers remain externally owned. Show their health without stopping them.
- Preserve durable jobs across disconnect, client exit, tray exit, and restart.
  Reconcile incomplete work and orphaned owned processes before relaunching.

### Management boundary

Starting/stopping the API cannot require the API to be alive. Use narrowly
scoped native commands to the OS service controller and, where needed, an
owner-protected local socket/named pipe to the runtime. Reject arbitrary
commands, executable paths, and unvalidated environment injection.

Use existing authenticated system-admin worker APIs when the API is available;
extend them only where lifecycle gaps are demonstrated. New control operations
need request identities and accepted/applied/failed states. A read-only health
response must not grant service-control authority. Tray/local-control permission
must not automatically impersonate an API administrator. Bootstrap a fresh
installation's first administrator through an explicit owner-authorized flow;
attaching an existing server requires its existing credentials.

Bind new local installations to loopback by default. Remote access is an
explicit HTTPS/authentication configuration. Keep credentials in an OS secure
store or service-owned protected files appropriate to the service account.
Login keychain availability must not become an undocumented boot dependency.

## Pelagia Client application

Reuse `apps/web` as the scientific frontend through a separate static desktop
build profile consumed by `apps/desktop-client`. Keep routes, shared v2
components, image rendering, and server-owned data/query semantics common.
Extract a shared UI package only if a concrete build boundary requires it;
do not copy the entire workspace into a second implementation.

Introduce a narrow platform adapter for:

- Named server-directory persistence and explicit absolute API addresses;
  `/api` on a Tauri asset origin is not a working backend connection.
- Sign-in, session expiry/revocation, logout, server/project switching, and
  optional remembered credentials. Do not save passwords or bearer tokens in
  ordinary preference files; clear scope-specific state on identity changes.
- Native open/save dialogs, bounded file transfer, download progress/cancel,
  and external links. A local file chosen on the client is not automatically a
  server-readable path. Retain server-root browsing and use supported uploads
  for remote imports; missing transfer contracts are explicit implementation work.
- Bundled Help, deep links, window state, keyboard shortcuts, and notifications.
  Offline Help may work; scientific editing remains online in this release.

P0 must validate one coherent desktop network path for authenticated JSON,
image/media URLs, streaming events, and large uploads/downloads. Prefer a scoped
native HTTP bridge with credentials held natively; constrain destinations to
explicitly selected endpoints and reject redirect-based credential forwarding.
If a local proxy is required to preserve streaming/image behavior, authenticate
and bind it locally and document its lifecycle. A JSON-only IPC wrapper is not
sufficient. Do not broaden CORS to all origins as a shortcut.

Pelagia Client must connect to servers on other machines without installing any
server dependencies. Closing it has no effect on workers. Connection outages
retain an explicit stale/disconnected state and do not resubmit durable work
with fresh request IDs. Preserve existing browser session behavior separately.

## Proposed repository layout

```text
apps/desktop-server/        # static admin UI and its own src-tauri
apps/desktop-client/        # native client shell and its own src-tauri
apps/web/                  # shared scientific routes; web + desktop build profiles
packages/api-client/       # existing typed API methods and transport seam
Pelagia/services/          # shared runtime/lifecycle orchestration
Pelagia/cli/               # headless runtime entry points
scripts/                   # service templates, packaging, isolated smoke checks
```

Rust code handles OS integration and scoped native commands. It does not
duplicate scheduling, project authorization, storage, or scientific algorithms.
The Server manager has service-control capabilities; the Client does not.

## Implementation phases and exit gates

The phases below define release gates, not a declaration that every gate has
passed. Tauri shells, the Node gateway, runtime/service controls and native build
jobs now exist; see the development/beta guide for evidence and remaining gaps.

| Phase | Deliverables | Exit gate |
|---|---|---|
| P0 — contracts and spikes | Inventory direct browser/network dependencies; prove static build, images, events and a streamed download; exercise service startup/drain in an isolated workspace; record platform, transport, runtime and storage decisions | Both Tauri shells launch; one real authenticated scientific flow and one controlled runtime lifecycle work; risks and supported targets recorded |
| P1 — headless runtime | Typed service configuration, instance lock/ownership, service adapter, readiness, crash recovery, bounded logs, worker reconciliation and graceful shutdown | Without either GUI, start/restart/drain/stop works; no duplicate workers, unsafe PID adoption, or accidental external-service shutdown |
| P2 — Pelagia Server Tauri | Tray/menu bar, static admin window, configuration validation, diagnostics, worker controls, service install/status, local admin bootstrap and launch-client handoff | Close/quit/reopen, second launch, API-down start, active-job drain, failed dependency and permission-denied cases pass |
| P3 — Pelagia Client Tauri | Shared static scientific workspace; native connection/session/files/help adapter; safe downloads; server-version checks | Client-only machine connects to local and remote instances; Review reference and the remaining workflows pass UI/auth/transfer checks |
| P4 — integration with Oracle | Cross-link installation/configuration; expose Oracle dependency/capacity state; test existing inference and interchange contracts against Oracle Desktop's managed runtime | Pelagia work survives Oracle outage/recovery; no automatic startup of a duplicate Oracle runtime or loss of scientific provenance |
| P5 — reproducible installers | Separate app identifiers and installers; pinned Python/runtime/data-contract artifacts; service installation/removal; signatures/notarization; compatibility manifest and upgrade protocol | Fresh-machine install without checkout/Python/Node, offline relaunch, controlled upgrade, backup/restore rehearsal and uninstall-retains-data pass on each claimed target |
| P6 — beta and expansion | Run the acceptance matrix, document limitations/support, qualify additional OS/architectures, and publish operator/user guides | Recorded evidence for each supported app/platform; browser/headless regression checks pass; unresolved gates stay explicit |

P2 and P3 can progress independently after P0's contracts, with P2 consuming P1.
P4 depends on the corresponding Oracle integration milestone. P5 packaging
spikes should begin in P0; release promotion waits for P1–P4 acceptance. Set
calendar estimates after the transport/service/native-dependency spikes.

## Upgrade, compatibility, and data preservation

Each app reports UI, native shell, backend API, schema, Python/native dependency,
SkerryKV, and Oracle contract versions where applicable. Clients check supported
API capabilities before enabling incompatible operations. Client updates never
implicitly update a connected server.

Server updates enter maintenance, drain work, verify a recoverable backup, stage
new binaries, apply required versioned migrations through existing mechanisms,
and check readiness before resuming. Never run two incompatible writers against
one data directory. Binary rollback is permitted only when schema compatibility
allows it; otherwise use a documented forward repair or verified restore.
Do not overwrite an active runtime/environment in place.

Initial releases may use signed manual installers. Automatic updates are later
work using signed artifacts and the same maintenance protocol. Uninstall removes
the installed service/app and credentials as documented, retaining scientific
data by default. No task here authorizes a production migration or release.

## Acceptance matrix

| Area | Required evidence |
|---|---|
| Independent applications | Separate Server and Client packages; both on one host; Client only on another host; existing browser and CLI still work |
| Background lifecycle | Window close, tray quit/crash, logout for each service mode, reboot, repeated launch, suspend/resume, port collision, permission failure, and stale process records |
| Worker/job integrity | Active work drains; timeout/force-stop consequences are visible; restart and duplicate requests retain correct job/lease identities; no orphan or duplicate workers |
| Authorization | Global-admin versus project-manager worker control, cross-project denial, revoked sessions, native command scopes, local IPC owner checks, and no credential leakage |
| Scientific UI | Review reference, representative imagery, both themes, keyboard/focus, pan/zoom/overlays, desktop/narrow viewport checks, and Import/Process/Export/Explorer parity |
| Remote I/O | Same-origin and configured-prefix servers, HTTPS, offline/expired sessions, image/media authentication, bounded large transfers, cancel/resume behavior where supported, and server/client path distinction |
| Dependencies | Unavailable/full PostgreSQL or storage, unsupported codecs, Oracle offline/busy/recovered, and degraded-state reporting without destructive reinitialization |
| Installation and upgrades | Clean OS account/host, paths with spaces/non-ASCII, no developer tools at runtime, signatures, service permissions, migration compatibility, data retention and restore |

Reuse focused worker-control, API/project-isolation, configuration and web tests;
add runtime/desktop tests for the new contracts. Use isolated PostgreSQL and
storage fixtures. Browser Playwright is not evidence for packaged WebView or
OS-service behavior; attach real packaged-app checks for each supported target.

## Decisions to close during P0

Record the first supported OS/architectures, minimum versions, service account
and startup mode, native transport strategy, package/runtime format, external
versus bundled storage policy, licensing/redistribution requirements, and
release-signing ownership. Defaults above allow planning to proceed; they are
not claims that packaging or distribution rights have been verified.

Keep the [requirements tracker](requirements-tracker.md) and
[parity matrix](ui-audit.md) current. Focused implementation evidence does not
establish all-platform packaged-app, service-recovery or production readiness.

## Framework references

- [Tauri SvelteKit integration](https://v2.tauri.app/start/frontend/sveltekit/): static frontend build and SSR considerations.
- [Tauri system tray](https://v2.tauri.app/learn/system-tray/) and [autostart](https://v2.tauri.app/plugin/autostart/): desktop integration; OS-service supervision is separate work.
- [External binaries](https://v2.tauri.app/develop/sidecar/) and [single-instance plugin](https://v2.tauri.app/plugin/single-instance/): packaging/process building blocks; neither establishes full service ownership/recovery.
- [Tauri updater](https://v2.tauri.app/plugin/updater/): signed app updates; backend/schema maintenance remains an application responsibility.
