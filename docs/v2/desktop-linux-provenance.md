# Linux desktop provenance

Pelagia Client and Pelagia Server Linux installers can be rebuilt and given a
keyless GitHub artifact provenance statement by manually dispatching
`.github/workflows/sign-desktop-linux.yml` from the repository default branch.
The workflow is intentionally not a pull-request, push, release, or tagging
workflow. Until a successful dispatch exists, locally produced Linux packages
and ordinary beta-build artifacts are **unsigned and unattested**.

The job rebuilds the checked-out default-branch source, runs the normal Linux
desktop checks, assembles the pinned Server private runtime, and produces one
`.deb`, `.AppImage`, and `.rpm` per desktop application. It writes a
`SHA256SUMS` manifest, `source-run.json`, and the generated
`attestation.json` Sigstore bundle alongside the retained installers.
The latter records the repository, source digest/ref, workflow path, run ID,
run attempt, and runner OS. The attestation subjects are the exact installer
files in Tauri's Linux bundle directories, not the evidence archive.

GitHub's `actions/attest` creates the SLSA build provenance with a short-lived
Sigstore certificate. It does not use a project signing key, create a release,
publish packages, or add a tag. The workflow is gated to the default branch
and its OIDC/attestation permissions are limited to that job.

This procedure supplies signed build provenance. It does not create an APT/RPM
repository signature or an embedded AppImage GPG signature.

## Verify a downloaded installer

Obtain the installer and its `SHA256SUMS` from the workflow artifact, check the
manifest locally, then replace the placeholders below with the repository and
the `source_digest` in `source-run.json`. Confirm that commit against the reviewed
source before trusting downloaded metadata:

```bash
sha256sum --check SHA256SUMS
gh attestation verify Pelagia\ Client_*.AppImage \
  --repo Icy-Seas-Co-Laboratory/Pelagia \
  --signer-workflow Icy-Seas-Co-Laboratory/Pelagia/.github/workflows/sign-desktop-linux.yml \
  --source-digest <full-commit-sha> \
  --deny-self-hosted-runners
```

Run the same command for the matching `.deb` or `.rpm`. `gh attestation verify`
uses `--deny-self-hosted-runners`; there is no `--deny-self-hosted` option.
Do not treat a successful hash check alone as a provenance verification.

To verify using the retained bundle, add `--bundle attestation.json` to the
same command. Fully offline verification also requires trusted-root material;
follow [GitHub's offline verification procedure](https://docs.github.com/en/actions/how-tos/secure-your-work/use-artifact-attestations/verify-attestations-offline).
The online form also confirms the repository currently associated with the
requested name.
