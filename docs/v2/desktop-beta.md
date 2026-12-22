# Pelagia desktop development and beta builds

Pelagia Server and Pelagia Client are separate Tauri 2 applications. Oracle
Builder has its [own desktop guide](../../../oracle-builder/docs/desktop-operator-guide.md)
and private ML environment. These sibling-checkout links are local development
links; each repository builds independently.

The desktop implementation is under active validation. Native macOS app bundles
have been exercised, and all three applications pass their Windows, macOS and
Linux build matrices. Windows jobs also pass fresh installed-app launch and
data-retaining uninstall checks. Broader scientific workflows, GPU execution
and the complete acceptance matrix remain unqualified.
Final local artifact paths, hashes, and validation results are recorded in
[the development handoff](desktop-validation-2026-12-06.md).

The current Apple Silicon bundle dependency floors are macOS **13.5 for Client**
(bundled Node), **15.0 for Server** (bundled FAISS), and **14.0 for Oracle Builder**
(bundled SciPy). Installer metadata follows those binaries' Mach-O minimum OS
load commands. These floors do not establish clean-host qualification on each
minimum version. The CI matrix uses `macos-15`, Ubuntu 24.04 and Windows 2025;
GitHub's retired macOS 14 runner is no longer selected.
[Runner support reference](https://github.com/actions/runner-images).

## Development

Install Node 24, a current stable Rust toolchain, and the
[Tauri platform prerequisites](https://v2.tauri.app/start/prerequisites/).
The Client requires neither Python nor a local database. Server development
needs a prepared Pelagia environment plus configured PostgreSQL and SkerryKV.

From the repository root:

```bash
npm ci
npm run desktop:client:dev
```

Choose an API address, including `/api` if the deployment uses that prefix.
Sign in through the ordinary Pelagia workspace. **Connection → Connection…**
switches endpoints; recent API addresses are retained without passwords. An
HTTP or HTTPS address is accepted, including VPN/LAN APIs without TLS. The
Connection window lists servers from `https://pelagia.studio/discovery.json`;
manual entry remains available when discovery fails. The selected server's
advertised name, access hints and public accounts appear on the sign-in screen.

```bash
npm run desktop:server:dev
```

In Server **Configuration**, choose the absolute Python interpreter from the
prepared environment and an existing Pelagia TOML. Create a new runtime JSON
with its own persistent state directory, or select an existing runtime JSON.
The runtime configuration is documented in [desktop-runtime.md](desktop-runtime.md).
The wizard attaches to existing storage; it does not initialize a database or
apply an installation migration. Check configuration before starting services.

Packaged Server builds use their private interpreter when the Python field is
empty. On macOS, install or copy the app outside protected development folders
before testing it. In this development session, launching from Documents caused
child-process file access to time out; the standalone copy outside Documents
worked. Permission descriptions are included, but signed-app protected-folder
access still needs acceptance testing. Keep runtime state in a user-owned
application-data directory, separate from the installed app.

Close the Server window to hide it to the system tray/menu bar. **Quit manager**
leaves the detached runtime running. **Drain work** and **Stop server** are
explicit runtime operations. A stop that cannot finish cooperative drain reports
that state; it must not claim that active work has safely stopped.

Worker administration requires an existing system-administrator bearer token,
held in window memory and never saved with preferences. Project managers do
not gain host/worker administration. External PostgreSQL, storage and Oracle
services are not stopped by the desktop manager.

To enable login startup, use the optional user-service integration described
in the runtime guide. Registering a service is an explicit operator action,
not a side effect of installing or opening the GUI. User-session services do
not imply boot-before-login or logout survival on every platform.

## Client transport

The first release packages the existing production Node/SvelteKit workspace
with a private Node runtime. This retains the existing server-side directory,
Help, streamed media, API paths and session behavior rather than replacing
only JSON requests with IPC. It is the Node-sidecar option allowed by the plan;
the static/native transport alternative remains future work.

The gateway binds a random loopback port and uses a per-launch random
`*.localhost` hostname to isolate its host cookie from other local services.
A one-time bootstrap nonce establishes
an independent HTTP-only, SameSite session cookie; the bootstrap URL cannot be
reused as the session credential. The desktop build restricts script/image/media/
network/frame origins, and the native window rejects cross-origin navigation
and new windows. Scientific pages receive no native service-control capability.
API forwarding strips cookies, proxy identity and hop-by-hop headers and rejects
upstream redirects. User API credentials still follow the existing tab-scoped
session behavior; remembered passwords/native keychain login is not implemented.

The client owns only its stateless UI child; quitting reaps that child and does
not stop backend work. Server-side path selection and local file selection are
different: a path on a remote client cannot be treated as a server-readable path.
Existing supported import/export interfaces remain authoritative.

Frozen geometry exports include imported ROI observations even when no local
raw-image asset exists. Their geometry and immutable import-generation manifest
remain in the bundle; unavailable asset, filename, processing-run and pipeline
identities remain empty in CSV or `null` in JSON. The export still rejects a
changed or incomplete frozen membership rather than silently dropping rows.

Scientific exports, image products and Help source downloads use a native Save
dialog. Rust keeps the chosen path and writes bounded chunks to a temporary file
in that directory. Completion flushes and atomically replaces the destination;
cancellation removes the temporary file. The progress dialog reports transferred
bytes and offers Cancel until final commit begins. The scientific workspace has
only four transfer commands, bound to its exact private origin and session; it
has no arbitrary filesystem or service-control command. Automatic WebView
downloads outside those explicit actions still use app-owned storage, available
through **Connection → Open Downloads**.

ROI archive import also accepts a local SQLite file through the system file
picker. **Upload to this project** transfers it to a project/user-owned server
staging path, with progress and cancellation, up to 2 GiB. Inspect the staged
dataset and explicitly queue its import afterward; selecting or uploading a file
does not queue scientific work. Use server browsing for larger files and other
server-managed archive formats. The API rejects foreign project/user upload
paths even when another route receives the path directly.

## Beta assembly

Client builds download a pinned portable Node binary from the official Node
distribution, verify its exact SHA-256 entry, and include its license. A dev
build can use the host Node; release builds stage the portable runtime.

```bash
npm run desktop:client:build
```

Before building the Server installer, build a compatible `oracle-data-contracts`
0.4 wheel from a pinned Oracle Builder source revision. Pelagia's dependency
range and lockfile now match that package. Then assemble a private Python 3.12
runtime with installed Pelagia/API/worker/native dependencies. The assembler
defaults to the managed portable CPython 3.12.16 security release and requires
uv 0.13.13 or newer, whose portable-Python catalog includes that release; it
fails instead of falling back when an older uv catalog cannot resolve it. CI
pins uv 0.13.13 for reproducible selection without changing a system Python.

```bash
uv build --wheel --out-dir dist/desktop-contracts ../oracle-builder/oracle_data_contracts
python3 scripts/assemble_desktop_runtime.py \
  --contracts-wheel-directory dist/desktop-contracts \
  --output apps/desktop-server/src-tauri/resources
npm run desktop:server:build
```

The assembler refuses a nonempty destination rather than overwriting a running
runtime. Use a fresh build workspace for subsequent assemblies. Release builds
verify isolated imports before bundling. For a development-only bundle using an
external prepared Python environment, explicitly set
`PELAGIA_DESKTOP_ALLOW_EXTERNAL_RUNTIME=1`; CI does not accept that exception.

Assembly installs dependencies with hashes preserved from the frozen lockfile.
The manifest records the application/contracts wheel hashes and installed
versions. Retain this manifest and the bundled application wheels with deployment provenance so an installed beta can be identified precisely. The private Python runtime root is traversable for system installs;
mutable state and credentials remain outside those resources.

Each app's artifacts appear under its own `src-tauri/target/release/bundle/`.
The [desktop beta workflow](../../.github/workflows/desktop-beta.yml) creates
native Windows/macOS/Linux build artifacts, runs native tests, and stages the
Server's contracts/private runtime. Published GitHub releases also trigger the
full matrix and attach explicitly unsigned bundles after all six jobs pass. A private
Oracle repository may require a read-only `ORACLE_CONTRACTS_READ_TOKEN` in the
build environment. The workflow pins a contracts source commit and allows an
explicit replacement commit at dispatch time.

Artifacts are development/beta builds unless release signing is configured.
Use the [macOS distribution signing guide](desktop-macos-signing.md) for the
explicit app-then-DMG notarization procedure. Distribution signing and clean-host
acceptance are separate gates; no signing credentials are stored in the repositories.

## Automatic release bundles

Publishing a GitHub Release runs the desktop workflow for both **Client** and
**Server** on Windows 2025, macOS 15 and Ubuntu 24.04. The workflow builds the
exact tagged source, checks that its Python version matches the tag, and sets
the installer version through Tauri's configuration override. Source tags remain
immutable. macOS bundles use the runner's native architecture; the filenames
state the architecture. This does not add an Intel/universal macOS target.

The matrix produces NSIS EXE/MSI on Windows, DMG on macOS, and DEB/RPM/AppImage
on Linux. Bundles are named
`pelagia-{client|server}-vVERSION-{platform}-{architecture}-unsigned.EXT`.
These automatically published bundles are unsigned. For verified distribution
artifacts, dispatch the platform workflows from the default branch. Each covers
Client, Server, and Registry and retains artifacts and evidence on its Actions
run.

| Platform | Workflow and artifacts |
| --- | --- |
| Windows x64 | [Sign Pelagia Windows desktop artifacts](desktop-windows-signing.md) produces Authenticode-signed NSIS installers. |
| macOS Apple Silicon and Intel | [Sign and notarize Pelagia macOS installers](desktop-macos-signing.md) produces Developer ID signed and notarized DMGs. |
| Linux x64 | **Attest Pelagia Linux desktop artifacts** produces DEB, RPM, and AppImage installers with signed Sigstore build provenance, checksums, and a verification bundle. The DEB and RPM have no native package signature. |

To verify a Linux installer against its retained Sigstore bundle, run
`gh attestation verify <installer> --repo Icy-Seas-Co-Laboratory/Pelagia --bundle attestation.json`.
Use the evidence from the same run as the installer.

All six build/acceptance jobs must succeed before the publisher runs. Only the
publisher gets release-write permission; pull requests and ordinary manual CI
runs cannot publish. The publisher checks six canonical target manifests,
installer sizes and SHA-256 hashes, source commit, pinned Server contracts
commit, run ID, and unchanged release
identity/tag before uploading. The release receives the installers, per-target
JSON manifests, and `SHA256SUMS-unsigned.txt`. Existing release assets are never
overwritten. A failed job leaves the release's existing assets intact; retry
failed jobs after diagnosing the logs. An interrupted upload can leave a partial
set of new unsigned assets; inspect those before retrying publication.

For an already published tag, dispatch the current workflow from `main`:

```bash
gh workflow run desktop-beta.yml --ref main -f release_tag=v0.2.1
```

This supports backfilling tags created before the automatic workflow existed.
Build source comes from that tag; staging/verification tools come from the
workflow commit. The tag must resolve to the default branch's history and match
the package version. An empty `release_tag` performs CI builds without release
publication. A `contracts_ref` override must be a full immutable Oracle Builder
commit; the default compatible contracts revision remains pinned.

The release event is `published`, which also covers published prereleases.
A tag push alone does not publish bundles. Releases created by another workflow
using its default `GITHUB_TOKEN` do not trigger a new release workflow; dispatch
this workflow explicitly in that case. The manual dispatch must originate from
the repository default branch. Workflow files must exist in the release's
source history for automatic events; use the backfill for older tags. See
[GitHub release events](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#release)
and [token triggering rules](https://docs.github.com/en/actions/concepts/security/github_token#when-github_token-triggers-workflow-runs).

## Verification and release gates

```bash
npm run check -w @pelagia/web
npm run check -w @pelagia/desktop-server
npm run desktop:test
npm run desktop:client:prepare
npm run desktop:test:gateway
cargo test --locked --manifest-path apps/desktop-client/src-tauri/Cargo.toml
cargo test --locked --manifest-path apps/desktop-server/src-tauri/Cargo.toml
./scripts/test_with_postgres.sh tests/test_desktop_runtime.py tests/test_worker_control.py tests/test_worker_control_api.py tests/test_project_isolation.py -q
```

Recorded development evidence on macOS Apple Silicon:

- Native Client settings → production scientific workspace, accurate unavailable
  API state, Connection-menu restoration, and quit with no owned process left.
- Native Server tabs, memory-only missing-token refusal, and retained Worker tab
  after an error. Native Start launched the bundled API in an isolated temporary
  runtime; its readiness endpoint remained available after manager quit, and
  cooperative stop completed. This smoke deliberately used no scientific
  database or workload. Full service/job interaction acceptance is separate.
- Production gateway tested outside the source tree with the bundled Node:
  private bootstrap, API-prefix routing, binary upload, streamed events, stripped
  forwarding credentials/headers, redirect refusal, and rendered workspace.
- Focused PostgreSQL worker/authorization/isolation tests and Oracle/interchange
  compatibility tests passed during implementation. Exact latest test totals and
  any remaining failures belong in the implementation handoff, not a blanket
  production-readiness claim.

The final focused PostgreSQL lifecycle, worker API, project-isolation, and CLI selection passed **56 tests**. The latest packaged Pelagia lifecycle/service tests passed **38 tests** outside
the checkout. Native Rust tests passed **7 Server + 16 Client**; Client
session/staging tests passed **5 tests**, and the isolated production gateway
test passed. The production-browser sign-in probe regression also passed, and the corrected Available state was verified in the packaged Client. Native Save cancellation and Markdown saving passed with source-matching bytes. A frozen PNG SQLite archive passed native file selection, upload and worker processing; all three imported observations rendered in Review. Light/dark synthetic imagery and viewer navigation were inspected, and an original-size PNG saved with pixels identical to the source. The in-page confirmation interaction test passed at a 390-pixel viewport in both themes, including Escape/Cancel and focus return; the two rendered states were inspected. Native geometry ZIP saving also passed for an exact three-ROI selection with preserved import provenance; representative scientific imagery behind the new confirmation prompts remains unverified. Final bundle/DMG evidence is recorded in [development validation](desktop-validation-2026-12-06.md); these checks alone do not establish a signed beta artifact.

An isolated Unix packaged-stack smoke also passed with a fresh UTF-8 PostgreSQL
socket cluster and loopback-only SkerryKV. It verified both configured and
API-created CPU workers reached idle heartbeats, then completed ordinary
cooperative drain and non-force stop with fixture cleanup. Three fresh fixture
runs also proved same-config restart with a new configured-worker PID/birth,
fresh idle heartbeat, cleared shutdown request, then explicit force-stop with
no owned-process survivors.

A broader backend run during implementation reported 1,609 passed, 3 failed,
and 5 skipped. The remaining failures are `recipe_pipeline` real-recipe
execution, `review_prototype_evidence` production-prototype filtering, and
`v2_asset_preparation` lossless-codec validation;
a targeted comparison reproduced all three at both the original baseline
`aa028ec0c52d` and desktop review `e2ab01f2abdc`. The ML tests omit the dedicated
evidence consumer, and the codec test constructs an invalid configuration
before reaching its intended check. Those failures were corrected by test-only fixture updates in v0.2.1: the
repository suite now passes 1,727 tests with six documented skips. The fixtures
run the dedicated ML consumer and preserve a valid lossless mask policy while
excluding Zstandard. See [release validation](../releases/v0.2.1.md). Cross-platform CI and Windows basic installed launch
checks now pass. Distribution signing, clean-host macOS/Linux install/removal,
reboot recovery and the complete scientific acceptance matrix are tracked in
the current validation record.

Before promoting any target, run the [plan's acceptance matrix](desktop-applications-plan.md#acceptance-matrix):
real imagery in both themes, worker/inference drain and crash/reboot recovery,
fresh-machine install, version skew, storage errors, large transfers, and all
three applications together. A CI build alone does not establish those behaviors.

## Upgrade and removal

Safely stop service-owned work before replacing a Server/private runtime or
Oracle runtime. Back up PostgreSQL and scientific payloads using the existing
operational procedures and confirm schema/API compatibility. Never replace
libraries under active workers or assume binary rollback reverses a migration.
Client-only updates do not update or restart connected servers.

Unregister an installed user service before removing its binaries. Retain
runtime configuration, databases, source imagery, derived products and exports
unless the operator explicitly performs a separate data-removal operation.
Automatic server/runtime updates are not enabled by this implementation.
