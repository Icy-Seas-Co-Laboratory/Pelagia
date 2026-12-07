# Desktop implementation validation — 2026-12-06

The three applications are implemented. All three macOS Apple Silicon
installers are signed with Developer ID Application, notarized, and stapled.
Windows and Linux development packages are also built; complete cross-platform
beta acceptance remains open. Source changes are published on the two desktop
review branches as draft PRs, without a release tag, merge, or deployment.

## Delivered applications

| Application | Implemented behavior | Signed macOS DMG |
| --- | --- | --- |
| Pelagia Server | Tray administration, bundled CPU Python, persistent supervisor, worker controls, cooperative drain, explicit user-service registration | `dist/desktop-signed/macos/Pelagia Server_0.1.0_aarch64.dmg` |
| Pelagia Client | Shared scientific workspace, API selection, authenticated private Node gateway, upload and event streaming | `dist/desktop-signed/macos/Pelagia Client_0.1.0_aarch64.dmg` |
| Oracle Builder | Shared model workspace, remote or bundled Python/ML runtime, local worker lifecycle and admission-fenced stop | Oracle repository: `dist/desktop-signed/macos/Oracle Builder_0.3.0_aarch64.dmg` |

The signed `.app` remains in each application's `src-tauri/target/release/bundle/macos/`.
The minimum Apple Silicon OS metadata matches native dependency floors: Client
13.5, Server 15.0 and Oracle 14.0. UI acceptance ran on the development host,
not clean installations of each minimum OS. These final signed outputs supersede
the earlier unsigned Tauri DMGs and the pre-LLVM Server candidate.

| Final signed artifact | Bytes | SHA-256 |
| --- | ---: | --- |
| Pelagia Client DMG | 44215465 | `f5582f3126c6e561fb036acb788d253a9e49a5b94787b54329601142b27cf64c` |
| Pelagia Server DMG | 207464762 | `3c42d793737eec59066c5de5e18020d97549fbea6eee1e0434468bae3fdce9af` |
| Oracle Builder DMG | 439106934 | `172b453d8970d1dfbdb998e54701b62aac86ad5ce2216cb97fb47a9cbd55bf0c` |

Both the application archive and resulting DMG were Accepted with zero issues
for every app. Their independent offline tickets validate, both Gatekeeper
assessments report Notarized Developer ID, and the read-only mounted DMG's
sole app matches the accepted CDHash and certificate/entitlement audit. Each
DMG also passed `hdiutil verify` after stapling.

| Application | Accepted app submission | Accepted DMG submission |
| --- | --- | --- |
| Pelagia Client | `a7bb7b0d-dac7-490e-a4af-700936acc684` | `52dce8c1-1ab0-4b42-bb51-3d8f6c9aed9c` |
| Pelagia Server | `92533287-762c-45de-8607-067505d7af52` | `004ee739-7886-4efa-ab6b-56392b456ffc` |
| Oracle Builder | `9973cc74-3410-47f3-a014-8842f7bf02cf` | `4c7f84b4-2478-4335-a053-2a1991477704` |

Full Apple logs and pre/post-staple digests are retained in the adjacent
`.dmg.notary.json` files; the local artifact index is
`.cache/desktop/final-platform-artifacts.json`. Signing credentials and private
keys are not part of source control or the evidence. The
[macOS signing guide](desktop-macos-signing.md) documents the reproducible process.

The signed Server passed the explicit LLVM executable-memory check, a Numba
JIT numeric function, SciPy/FAISS CPU operations, an OpenCV threshold and a
lossless PNG roundtrip. All imports resolved inside its private prefix and the
seal remained valid. Its final notarized payload also passed 58 packaged tests.
The Server-only Python LLVM exception is required by the bundled non-MAP_JIT
allocator; Node, Oracle Python, libraries and the outer host retain their exact
narrow policies. Oracle's final signed payload passed finite CPU TensorFlow
training and 39 packaged tests after notarization, with the full seal intact.
The notarized Client opened its native launcher and private workspace, then
closed its gateway on quit; the notarized Server manager's controls rendered
and quit normally. No clean-host or GPU execution qualification is implied.

## Verification

Server and Oracle private runtimes were regenerated with managed CPython
3.12.16 using uv 0.13.13. The final regenerated Server packaged suite passed 58 tests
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
- Pelagia private packaged runtime/service tests outside the checkout: **58 passed**. Fresh live PostgreSQL/SkerryKV fixtures verified normal stop, exact PID/birth cleanup, restart with a fresh worker heartbeat, and force-stop cleanup.
- Oracle focused runtime/admission/security selection: **76 passed**; packaged runtime tests: **39 passed**, with 42 installed model templates and CPU TensorFlow training/prediction smoke.
- The lifespan and stream-shutdown changes passed **214 API tests** against fresh PostgreSQL. A diagnosed 10-second background pool-acquisition wait is now woken before task join; birth-bound direct-child handles preserve actual exit status. Focused runtime/service/output and lifespan checks passed **59 tests**, and the private packaged selection passed **58**. The final disposable live stack also passed drain/stop/restart/force cleanup.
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

All three applications produced Linux x86-64 packages in an Ubuntu 24.04 VM
under QEMU on the macOS host. Server's final packaged suite passed **58 tests**;
Oracle's passed **39**, including finite CPU training. Extracted Server and
Oracle private imports resolved within their AppImage extractions. Server,
Oracle and the exact CI Client AppImage each completed bounded Xvfb/dbus launch
checks. Headless portal/DRI warnings were observed. These checks establish
noninteractive launch, not interactive GUI or clean-host qualification.

| Linux artifact | Bytes | SHA-256 |
| --- | ---: | --- |
| Client Debian package | 52229994 | `5887697e2a86a4dc80591f84fb51bd5d14adf93622ff058a64633d11aa15590d` |
| Client AppImage | 125520376 | `4eae92881a1e96d44ac2c12e1c6d8eba6d98ca44e0265eaad4a67c7c88977e7f` |
| Server Debian package | 358901804 | `346bd3b8d2dc460c852e6553cf64e96bd9e84dd9df86924f39de7aede32656cc` |
| Server AppImage | 423516664 | `686798762a932db80ecbc67fa39cebc9a6e91a95b1b01c3a71f2e110cadbf6d2` |
| Oracle Debian package | 901382382 | `173de8d8d24de5ee4e53ca12ad04e6796a1cadf4ae0f7f5446a1fd110de5b515` |
| Oracle AppImage | 1340824056 | `473222096539b4ed5c13bb3147c47db2ede28b192af363b0aaf2d1334b160a42` |

Server artifacts are retained under `.cache/desktop/linux-validation/server/final-v4/`,
Oracle under `.cache/desktop/linux-validation/oracle/final/`, and Client under
`.cache/desktop/ci/8d08d4b/client-linux/`. The Client source is unchanged from
CI head `8d08d4b`, run `47748835016`, artifact `16029950421` (merge
`fcc56238ecfdaa4b0dfe2fb8ec4180a954887366`). These local packages do not yet have distribution signatures.
The later macOS-only exclusion of unused joblib legacy test fixtures leaves
Linux assembly unchanged.

The authorized review branches have passing native CI matrices:

| Repository / source commit | Platform jobs | Evidence |
| --- | --- | --- |
| Pelagia `01396bb0f3f6e964a995bdebdc74fe2cbe8c5c9a` | Client and Server on Windows 2025, macOS 15 and Ubuntu 24.04: all six passed | [Run 47771628217](https://github.com/Icy-Seas-Co-Laboratory/Pelagia/actions/runs/47771628217) |
| Oracle Builder `ed94eb0904f974c989b8416e9144a298b119bec9` | Windows x64 CPU, Linux x64 CPU and macOS arm64 Metal packaging: all three passed | [Run 47771273117](https://github.com/Icy-Seas-Co-Laboratory/oracle-builder/actions/runs/47771273117) |

Server's final packaged suite passed **58 tests on each platform**; native tests
passed **7 on macOS/Linux and 6 on Windows**. Oracle's packaged suite passed
**39 on macOS/Linux and 33 with 6 skipped on Windows**. Client's native tests
passed **16** per platform; Oracle's native tests passed **15** per platform.
Packaging a Metal runtime does not establish GPU execution acceptance.

All three Windows jobs passed a fresh NSIS install, private-runtime version and
import provenance checks, a 15-second live process/expected-window check, and
uninstall with retained markers in both roaming and local AppData. The harness
refuses to run outside hosted Windows Actions. These checks establish basic
installed launch, not interactive scientific-workflow acceptance. The first
uploads omitted hidden proof directories; the subsequent signing-helper change
explicitly includes those scoped diagnostic paths. Both matrices passed again;
the Client acceptance JSON was downloaded and confirmed its installed Node
version, 15-second expected window, retained AppData marker and cleaned install
root. Server's upload includes all seven installer/evidence files.

The separate read-only signing-policy matrices also pass on Windows, macOS and
Linux: [Pelagia 47771628255](https://github.com/Icy-Seas-Co-Laboratory/Pelagia/actions/runs/47771628255)
and [Oracle 47771273120](https://github.com/Icy-Seas-Co-Laboratory/oracle-builder/actions/runs/47771273120).
The Windows jobs exercise real signature metadata inspection on the installed
Microsoft PowerShell binary; no HSM or signing credential is used by policy CI.

The final API/SSE shutdown change passed **244 focused source tests** (214 API
and 30 runtime), and **58 private packaged tests**. A real authenticated job
stream was canceled within the HTTP grace budget; normal stop, restart and
force-stop left no exact-owned children behind. Canceled SQLite download
responses now remove temporary files even when their background response task
cannot complete.

macOS signing and both notarization stages are complete for the three final
installers listed above. Windows distribution signing remains blocked on the
SSL.com certificate and protected-environment credentials/configuration; the
[Windows signing workflow](desktop-windows-signing.md) is implemented and its
portable/real-Windows policy checks pass, but no Windows signing operation has
been performed. Ordinary Windows CI artifacts remain unsigned.

The [Linux provenance workflow](desktop-linux-provenance.md) is implemented as
a manual default-branch build with exact staged-file Sigstore subjects and
retained verification bundles. It has not been dispatched: current Linux
packages remain unsigned/unattested, and no merge or release is authorized by
this implementation work.

Clean-host macOS/Linux install/removal, login and reboot recovery, platform
WebView/tray behavior, representative scientific data in both themes, complete
training/publication/inference flows and GPU execution still require platform
acceptance. See the [acceptance matrix](desktop-applications-plan.md#acceptance-matrix).

The review branches were committed and pushed with explicit user authorization,
without changing the original `main` branches. Draft PRs:
[Pelagia #1](https://github.com/Icy-Seas-Co-Laboratory/Pelagia/pull/1) and
[Oracle Builder #1](https://github.com/Icy-Seas-Co-Laboratory/oracle-builder/pull/1).
No release, merge or deployment has been performed.
