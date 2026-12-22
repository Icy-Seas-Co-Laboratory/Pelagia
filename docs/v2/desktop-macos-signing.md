# macOS distribution signing and notarization

## GitHub Actions

Run **Sign and notarize Pelagia macOS installers** from the repository's default
branch. It builds Pelagia Client, Pelagia Server, and Pelagic Registry for Apple
Silicon and Intel. Each successful job uploads a Developer ID signed, notarized
DMG, its SHA-256 checksum, and the notary evidence. Registry also runs a SQLite
smoke test through the signed service inside the app. Download the artifacts for
the intended source commit from that workflow run.

To rebuild a Registry release, dispatch from the default branch with the
existing `pelagic-registry-vX.Y.Z` tag in the `registry_tag` input. The job
checks that the tag matches the Registry version and is in the default branch's
history. The artifact records both the app source and workflow revisions.

Configure these secrets in the default-branch-only `desktop-release`
environment. The workflow uses the same secret names and file encodings as Icy
Seas Courier.

| Secret | Value |
| --- | --- |
| `APPLE_CERTIFICATE` | Base64-encoded PKCS#12 with one Developer ID Application identity and its private key |
| `APPLE_CERTIFICATE_PASSWORD` | Password for the PKCS#12 |
| `APPLE_API_ISSUER` | App Store Connect API issuer ID |
| `APPLE_API_KEY` | App Store Connect API key ID |
| `APPLE_API_PRIVATE_KEY` | Base64-encoded App Store Connect `.p8` key |

The app builds before credential import. Signing and notarization run with a
temporary keychain, which the runner deletes with the credential files after
the signing step. Publishing a GitHub Release does not trigger this workflow
or attach the notarized DMGs.

## Local signing

The distribution helper signs the Tauri application and every embedded Mach-O
file with one exact Developer ID Application certificate. It requires macOS and
an existing valid certificate in Keychain. It neither exports private keys nor
installs signing credentials.

Build and validate the application first. Run these commands from the repository
root after setting `APPLE_SIGNING_IDENTITY` to the certificate fingerprint or
exact Developer ID Application name, and `APPLE_NOTARY_KEYCHAIN_PROFILE` to an
existing `notarytool` profile:

```bash
mkdir -p dist/desktop-signed/macos

python3 scripts/sign_macos_desktop.py \
  --app "apps/desktop-client/src-tauri/target/release/bundle/macos/Pelagia Client.app" \
  --app-identifier org.pelagia.client \
  --dmg-output "dist/desktop-signed/macos/Pelagia Client_0.1.0_aarch64.dmg" \
  --notarize

python3 scripts/sign_macos_desktop.py \
  --app "apps/desktop-server/src-tauri/target/release/bundle/macos/Pelagia Server.app" \
  --app-identifier org.icyseas.pelagia.server \
  --dmg-output "dist/desktop-signed/macos/Pelagia Server_0.1.0_aarch64.dmg" \
  --notarize

python3 scripts/sign_macos_desktop.py \
  --app "apps/pelagic-registry/src-tauri/target/release/bundle/macos/Pelagic Registry.app" \
  --app-identifier org.pelagia.registry \
  --dmg-output "dist/desktop-signed/macos/Pelagic Registry_0.2.0_aarch64.dmg" \
  --notarize
```

Alternatively, use the mutually exclusive App Store Connect API-key method:
`--notary-api-key-path`, `--notary-api-key-id`, and `--notary-api-issuer`.
Their environment equivalents are `APPLE_API_KEY_PATH`, `APPLE_API_KEY`, and
`APPLE_API_ISSUER`. Pass the key file's location; keep the private key outside
source control. Do not set both API-key authentication and a Keychain profile.
The Account Holder must accept any required Apple agreements.

The helper signs embedded native code individually before the outer bundle.
Hardened runtime and secure timestamps are required. The fixed Node hosts and
Oracle Builder Python hosts receive only `allow-jit`. Pelagia Server's
manifest-backed Python launchers additionally receive
`allow-unsigned-executable-memory`, using a separate exact entitlement plist.
The helper requires pinned Numba/llvmlite metadata and their real packaged
library before allowing that Server-only exception. The Tauri host and native
libraries receive no exception entitlements.

This exception is required by the bundled LLVM path: it allocates anonymous
writable memory without `MAP_JIT` and then marks it executable. A signed Numba
import reproduced `CODESIGNING / Invalid Page` with `allow-jit` alone. Apple's
[MAP_JIT entitlement](https://developer.apple.com/documentation/BundleResources/Entitlements/com.apple.security.cs.allow-jit)
and [legacy executable-memory entitlement](https://developer.apple.com/documentation/BundleResources/Entitlements/com.apple.security.cs.allow-unsigned-executable-memory)
describe those distinct allocation paths. This broader memory permission is
limited to the three Server Python executables; a future MAP_JIT-capable LLVM
build should be reassessed so it can be removed.

After signing and strict verification, the Server helper automatically runs a
bounded scientific smoke before contacting Apple: llvmlite's executable-memory
check, a Numba `njit(cache=False)` numeric function, and NumPy/SciPy/FAISS, lossless PNG and OpenCV CPU
operations. It verifies that imports stay in the private prefix and
that the application seal still validates afterward. Bytecode writes are
disabled and caches use an owned temporary directory. The direct diagnostic
command is:

```bash
python3 scripts/test_signed_macos_scientific_runtime.py \
  --app "apps/desktop-server/src-tauri/target/release/bundle/macos/Pelagia Server.app"
```

Notarization has two stages: submit the signed app archive, require Apple's
Accepted result, staple and validate the app; then create the DMG from that app,
sign it, submit it, require Accepted, and staple and validate the DMG. Both
Gatekeeper assessments must pass. Finally, the helper mounts the DMG read-only
at its private mount point and verifies that its sole app has the accepted
CDHash, certificate identity and valid offline ticket. Output must be outside
the application and Tauri's generated packaging/support trees.

Each final DMG has a neighboring `.dmg.notary.json` file containing both Apple
submission IDs/logs, the accepted app CDHash and archive digest, and DMG digests
before and after stapling. Retain this evidence alongside the installer.
Rebuilding or modifying the app after signing invalidates the candidate; rerun
the full signing and notarization sequence on the replacement build. Signing
alone, or a successful upload without Accepted/stapled verification, does not
qualify the installer for distribution.

Current Apple Silicon dependency floors are Client macOS 13.5 and Server
macOS 15.0. Oracle Builder uses the same helper in its repository, identifier
`org.icyseas.oracle-builder`, and a macOS 14.0 dependency floor. A notarized
installer does not establish compatibility on untested OS versions or replace
clean-host, scientific-workflow and GPU acceptance.
