# macOS distribution signing and notarization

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
```

Alternatively, use the mutually exclusive App Store Connect API-key method:
`--notary-api-key-path`, `--notary-api-key-id`, and `--notary-api-issuer`.
Their environment equivalents are `APPLE_API_KEY_PATH`, `APPLE_API_KEY`, and
`APPLE_API_ISSUER`. Pass the key file's location; keep the private key outside
source control. Do not set both API-key authentication and a Keychain profile.
The Account Holder must accept any required Apple agreements.

The helper signs embedded native code individually before the outer bundle.
Hardened runtime and secure timestamps are required. Only the fixed private
Node and manifest-backed Python process hosts receive `allow-jit`; the Tauri
host and scientific libraries receive no exception entitlements. The Client's
Node-only manifest grants no Python exception. Exact certificate identity,
Team ID, runtime flags, timestamps and the entitlement allowlist are verified.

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
