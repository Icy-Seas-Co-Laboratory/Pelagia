# Desktop implementation validation — 2026-12-06

The three applications are implemented and have macOS Apple Silicon development
installers. Cross-platform beta acceptance remains incomplete. These artifacts
were built from the local working trees, including existing changes; they do not
identify a committed release revision.

## Delivered applications

| Application | Implemented behavior | macOS DMG |
| --- | --- | --- |
| Pelagia Server | Tray administration, bundled CPU Python runtime, persistent supervisor, worker controls, cooperative drain, explicit user-service registration | `apps/desktop-server/src-tauri/target/release/bundle/dmg/Pelagia Server_0.1.0_aarch64.dmg` |
| Pelagia Client | Existing scientific workspace, API selection, authenticated private Node gateway, upload and event streaming | `apps/desktop-client/src-tauri/target/release/bundle/dmg/Pelagia Client_0.1.0_aarch64.dmg` |
| Oracle Builder | Existing model workspace, remote connection or bundled Python/ML runtime, local worker lifecycle and safe runtime stop | In the Oracle Builder repository: `apps/desktop/src-tauri/target/release/bundle/dmg/Oracle Builder_0.3.0_aarch64.dmg` |

Each build also retained its `.app` in the adjacent `bundle/macos/` directory.
The DMGs are development artifacts without distribution signing/notarization.
Their Apple Silicon minimum OS metadata matches the bundled native dependency
floors: Client 13.5, Server 15.0 and Oracle 14.0. The actual UI checks ran on the
development host, not clean installations of each minimum OS.

| Artifact | Bytes | SHA-256 |
| --- | ---: | --- |
| Pelagia Client DMG | 44907988 | `cb60f6da07c84cd4a755e3070275a2c958677588cd85c372bd515801413af6ba` |
| Pelagia Server DMG | 206875242 | `0193c3439fafeaf27a51ba322079f2afb618a6d847dc3e99e15b2bca8b69043e` |
| Oracle Builder DMG | 442448031 | `536232edbbfde1796bb09ca65f6cfde26b5f9fff8684d5bf8ea4589ecb97433a` |

## Verification

Server and Oracle private runtimes were regenerated with managed CPython
3.12.16 using uv 0.13.13. The final regenerated Server packaged suite passed 57 tests
and a fresh PostgreSQL/SkerryKV lifecycle fixture passed and cleaned up. Oracle
passed 39 packaged runtime tests, 42-template discovery, a finite CPU TensorFlow
training/prediction smoke and fresh configure/start/status/stop outside the
checkout; its owned ports closed and fixture was removed. Both final bundles
retain their validated macOS dependency floors.

All three final DMGs passed `hdiutil verify` with valid checksums.

The final native builds passed:

```bash
npm run desktop:client:build -- --bundles app,dmg
npm run desktop:server:build -- --bundles app,dmg
# In oracle-builder:
npm run build --prefix apps/desktop -- --bundles app,dmg
```

- Pelagia focused runtime/service/worker API/project-isolation selection: **56 passed** with disposable PostgreSQL.
- Pelagia private packaged runtime/service tests outside the checkout: **57 passed**. Fresh live PostgreSQL/SkerryKV fixtures verified normal stop, exact PID/birth cleanup, restart with a fresh worker heartbeat, and force-stop cleanup.
- Oracle focused runtime/admission/security selection: **76 passed**; packaged runtime tests: **39 passed**, with 42 installed model templates and CPU TensorFlow training/prediction smoke.
- The final lifespan change passed **213 API tests** against fresh PostgreSQL. A diagnosed 10-second background pool-acquisition wait is now woken before task join; birth-bound direct-child handles preserve actual exit status. Focused runtime/service/output and lifespan checks passed **59 tests**, and the private packaged selection passed **57**. The final disposable live stack also passed drain/stop/restart/force cleanup.
- Native Rust tests: **7 Server, 16 Client, 15 Oracle** passed. Client and Oracle tests resolve their dynamic capabilities against the compiled Tauri permission manifest; both passed Clippy with warnings denied.
- Client session/staging tests: **5 passed**. Final production gateway fixtures: **1 Client + 2 Oracle passed**, using staged Node outside the checkout.
- Web checks and production builds passed. Pelagia HTML confirmation interaction passed in both themes at a narrow viewport, with inspected screenshots.
- The production-browser sign-in regression passed after reproducing a false unavailable label: same-origin health probes now retain the private gateway cookie without forwarding it upstream. The corrected Available label was also verified in the packaged Client.
- Native macOS testing exercised Client connection/login rendering, Server bundled API persistence after manager exit and explicit stop, and Oracle fresh runtime setup, custom ports, workspace connection, worker start/heartbeat/confirmed stop. The final packaged Oracle runtime also completed start and authenticated stop after the admission-fence update.
- With real disposable PostgreSQL and SkerryKV, the packaged Client signed in, opened its project, and displayed both CPU workers online. Server administration attached to the same runtime; Client remained connected after manager exit.
- Current native Save/streaming checks passed chooser cancellation in both Client and Oracle. Client saved a 1,100-byte Markdown guide to a path containing spaces and Unicode; SHA-256 matched its source (`0a3ca24febe8e71a9e627ac8140dda7a7878d3a09afc255a050c3c368be4ee04`). Oracle saved a 2,113,692-byte, 30-entry archive containing the sealed manifest; its 2 MiB fixture payload matched the source checksum. The workspace remained responsive. Current adapter checks passed (**5 Client, 9 Oracle**); the Client production-browser progress-dialog test passed in both themes at 390 px. A controlled slow proxy also exercised native cancellation after 64 KiB had arrived: Cancel returned to the model details, with no final file or temporary partial file left behind.
- Native Oracle acceptance found and fixed two integration failures: SvelteKit's earlier bubble listener bypassed archive interception, and the HTTP workspace CSP blocked raw binary IPC despite the native settings CSP allowing it. Capture-phase interception now precedes routing, and the authenticated private gateway permits only the required IPC sources while retaining SvelteKit's script nonce. The staged gateway regression reproduced the missing IPC policy before the fix and passed afterward.
- Native Oracle acceptance also caught a stale training-catalog identity: changing datasets updated previews while leaving the heading/download on the prior revision. One reactive selected-entry snapshot now drives identity and action targets. A compiled-Svelte DOM regression verifies heading, revision, link, identity, preview and training callback after selecting a second family; the corrected behavior was then verified in the packaged macOS WebView. A separate identity helper test covers nested contract metadata.
- Local SQLite upload uses a browser file picker and an explicit project upload action. Native picker cancellation, selection, upload, three-ROI inspection and explicit queue submission passed. An initial NumPy-encoded fixture transferred byte-for-byte but its worker correctly failed on the unsupported encoding. A separate frozen PNG/uint8 fixture transferred **618,496 bytes** with matching SHA-256 `9372f2fd655a346472815f25938d18922fdbeeb4b53424bced6d52285e98ccba`; its worker completed with **3 imported, 0 reused**. Native Review displayed all three synthetic microscopy-like images. Gallery/viewer interaction, image navigation and 1:1 controls were exercised, with inspected light/dark views. An original-size PNG saved through the native dialog decoded to **256×192 RGB** pixels identical to its SQLite source asset (91,010 bytes). Four API-client tests passed, including authenticated upload progress and cancellation. The shared API import resolver now admits the uploader's canonical project/user path while rejecting foreign scopes, traversal and symlink aliases: **212 API tests + 23 source-registration tests passed**.
- A real shutdown defect found during acceptance was fixed: supervisor exit alone can no longer report stopped while exact owned children survive. The packaged lifecycle suite and live-stack harness now independently verify PID/birth identities before accepting cleanup.
- Native geometry acceptance exposed a backend query that dropped imported ROIs without a local raw asset. The query now retains exact imported membership and exports immutable import-generation lineage, with unavailable local identities explicitly null. **9 selection-product/queued-export PostgreSQL tests passed**, including an authorized API export of three imported observations and three provenance records. The rebuilt private runtime and Server application match the fixed source. The native Client then froze three imported ROIs, queued the corrected geometry export and saved its **2,410-byte ZIP** through the native dialog. ZIP integrity, all three exact observation UUIDs, one imported-generation provenance record, null local identities and three unknown area values were verified. SHA-256: `4133bbf9e2754351c45127b0a963e40f36c5c1cc058724eb8782c97ad42c9b9c`.
- Oracle's final bundle includes the compatible adapter-node 5.5.8, Kit 2.70.4, devalue 5.9.3, Vite 7.3.7 and source-map-js 1.2.2 patches. Fresh installation, production build, 9 download tests, catalog/component regressions and 2 staged gateway tests passed. Remaining audit entries require inactive Kit features or untrusted cookie attributes absent from this application; exact conditions are recorded in Oracle's operator guide.
- `git diff --check` passed in both repositories.
- A fresh dependency install and framework-independent shared confirmation
  package removed Server's accidental reliance on web-generated configuration.
  Server frontend output retained its prior JS/CSS hashes; the shared dialog's
  Chromium interaction/theme test and standalone Client gateway test passed.
  Lockfile repair restored the resolver-generated Rollup/esbuild optional
  binaries for all target platforms without changing their pinned versions.

The final security-patched Oracle macOS bundle also opened the private workspace,
attached to the isolated local runtime and presented the native archive chooser
with the gzip-correct `artifacts-archive.tar.gz` suggestion. Cancel returned to
model details; the owned runtime was stopped and operator services were verified
still running afterward.

The three-application native transfer check saved the frozen PNG SQLite from Oracle,
selected that downloaded file through Client's native picker, uploaded it to Server,
and completed a duplicate-safe reimport (**0 imported, 3 reused**). Both the saved
and received 618,496 bytes matched the frozen source checksum. The check used
synthetic data and isolated temporary services. Full scientific workflows were not exercised by these native smoke checks.
Native tests used isolated temporary state; existing operator services were left
running. The in-page Oracle figure preview still needs real-artifact interaction
and visual acceptance.

## Broader suite results

Pelagia: **1,609 passed, 3 failed, 5 skipped**. Unresolved failures cover real
recipe execution, production-prototype filtering, and lossless-codec validation.
They are listed in [desktop-beta.md](desktop-beta.md). A targeted comparison
reproduced all three failures at both baseline `aa028ec0c52d` and desktop review
`e2ab01f2abdc`: the two ML tests stop after the segment producer instead of
running the dedicated evidence consumer, and the codec test constructs an
internally inconsistent configuration before reaching its intended validation.
The failures predate the desktop work; their expectations have not been changed.

Oracle Builder: **1,314 passed, 5 failed, 2 skipped**. Three failures passed in
isolation: TensorFlow already imported by earlier tests, probability-sum numeric
tolerance, and a temporary test directory inside an allowed workspace. Two
worker deployment/provider expectation failures remain reproducible. A targeted
comparison reproduced both at baseline `76163d493695` and desktop review
`e7088352ccf3`: reconciliation automatically recovers a desired-running worker,
and Docker performs an inspect preflight before run. The tests expect an unknown
state or inspect the first command respectively. These unchanged baseline
failures do not constitute a clean full-suite pass.

## Remaining beta gates

The current Client also built in an Ubuntu 24.04 x86-64 VM under QEMU on the
macOS host. Linux Rust tests passed **16/16** after replacing the timing-dependent
idle-expiry test with a controlled timestamp. The VM produced:

| Linux Client artifact | Bytes | SHA-256 |
| --- | ---: | --- |
| Debian package | 52232802 | `4c64c40911f5ae0bd5c3296737a19e557a7ca181fe6fc7a11b454a6ed8c4c5c5` |
| AppImage | 125516280 | `7b438d537d7c07361085fb540b5a588ff07fca88397b7dc6df7d840d2292d69d` |

These current-protocol artifacts are retained under
`.cache/desktop/linux-validation/client/current/`; an earlier Linux baseline
predates the native transfer protocol and is not current acceptance. Server and
Oracle Linux builds are still in progress. No Linux GUI or clean-host launch is
established by the build result.

Client CI builds and native tests passed Windows, macOS and Linux; Server Linux
packaging and Oracle macOS/Linux packaging also passed on earlier review heads.
The latest CI adds a hosted-Windows-only fresh NSIS install/private-runtime
provenance/15-second expected-window/uninstall check, including retained marker
files in both roaming and local AppData. This is a basic installed launch test,
not interactive scientific-workflow acceptance.

The native Windows/Linux CI build matrices are now running on the authorized
review branches; the first Windows jobs identified POSIX-only lock imports that
are being corrected before claiming a passing platform build. Signing/notarization, clean-host install/removal, login and
reboot recovery, platform WebView/tray behavior, representative scientific data
in both themes, full training/publication/inference flows, and full three-application scientific
integration remain open. GPU execution is not qualified by the CPU smoke test.
See the [acceptance matrix](desktop-applications-plan.md#acceptance-matrix).

Isolated local review branches were committed without altering the original
`main` branches: Pelagia `e2ab01f2abdcb30ac2e51b8b98681e6163f5cba8` and
Oracle Builder `e7088352ccf380e2e750713967dc9952ef358081`. Later validation
evidence and the Linux packaging correction are recorded separately before
publication. After explicit user authorization, the review branches were pushed
and draft PRs opened: [Pelagia #1](https://github.com/Icy-Seas-Co-Laboratory/Pelagia/pull/1)
and [Oracle Builder #1](https://github.com/Icy-Seas-Co-Laboratory/oracle-builder/pull/1).
Their native CI matrices are running; results will be recorded against exact
commits. No release, merge or deployment has been performed.
# Disposable packaged stack smoke

`scripts/test_desktop_stack.py` passed against the staged private Server
runtime. It is Unix-only because it provisions a private PostgreSQL Unix socket.
The fixture uses fresh UTF-8 PostgreSQL and loopback SkerryKV, waits for both
configured and API-created CPU worker heartbeats, then verifies cooperative
drain and ordinary non-force shutdown. It retains the fixture if cleanup fails.
