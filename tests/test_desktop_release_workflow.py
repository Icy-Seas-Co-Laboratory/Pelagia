from pathlib import Path


WORKFLOW = Path(".github/workflows/desktop-beta.yml").read_text()


def test_release_and_manual_backfill_triggers_are_explicit() -> None:
    assert "release:" in WORKFLOW and "types: [published]" in WORKFLOW
    assert "workflow_dispatch:" in WORKFLOW and "release_tag:" in WORKFLOW
    assert "inputs.release_tag || github.event.release.tag_name" in WORKFLOW


def test_publication_requires_complete_matrix_and_successful_desktop_jobs() -> None:
    assert "needs: [prepare, desktop]" in WORKFLOW
    assert "needs.prepare.outputs.publish == 'true'" in WORKFLOW
    assert "actions/download-artifact" in WORKFLOW
    assert "pattern: pelagia-release-*" in WORKFLOW
    assert "desktop_release_assets.py verify" in WORKFLOW


def test_permissions_are_readonly_for_builds_and_write_only_for_publisher() -> None:
    assert "permissions:\n  contents: read" in WORKFLOW
    publish = WORKFLOW.split("\n  publish:", 1)[1]
    assert "permissions:" in publish and "contents: write" in publish
    assert "actions: read" in publish
    assert "persist-credentials: false" in WORKFLOW


def test_publisher_event_guard_is_independent_of_prepare_output() -> None:
    publish = WORKFLOW.split("\n  publish:", 1)[1]
    assert "github.event_name == 'release'" in publish
    assert "github.event_name == 'workflow_dispatch'" in publish
    assert "github.ref == format('refs/heads/{0}', github.event.repository.default_branch)" in publish
    assert "pull_request" not in publish


def test_release_source_and_tooling_are_checked_out_from_immutable_refs() -> None:
    assert "ref: ${{ needs.prepare.outputs.source_sha }}" in WORKFLOW
    assert "ref: ${{ github.workflow_sha }}" in WORKFLOW
    assert "RELEASE_TAG: ${{ inputs.release_tag || github.event.release.tag_name }}" in WORKFLOW
    assert "--source-sha \"$SOURCE_SHA\"" in WORKFLOW
    assert "--release-id \"$RELEASE_ID\"" in WORKFLOW


def test_contracts_reference_is_explicit_and_not_a_floating_branch() -> None:
    assert "contracts_ref:" in WORKFLOW
    assert "CONTRACTS_REF: ${{ inputs.contracts_ref ||" in WORKFLOW
    assert "--contracts-ref \"$CONTRACTS_REF\"" in WORKFLOW
    assert "default: main" not in WORKFLOW


def test_release_upload_does_not_clobber_existing_assets() -> None:
    assert "gh release upload \"$RELEASE_TAG\" distribution/*" in WORKFLOW
    assert "Never overwrite an existing asset" in WORKFLOW


def test_release_actions_are_immutable_and_contract_checkout_does_not_persist_token():
    import re
    workflow = Path('.github/workflows/desktop-beta.yml').read_text()
    actions = re.findall(r'^\s*(?:-\s*)?uses:\s+([^\s#]+)', workflow, re.MULTILINE)
    assert actions
    assert all(re.fullmatch(r'[^@]+@[0-9a-f]{40}', action) for action in actions)
    contracts = workflow.split('name: Fetch compatible standalone contracts source', 1)[1].split('name: Build compatible contracts wheel', 1)[0]
    assert 'persist-credentials: false' in contracts


def test_release_candidates_include_the_hidden_staging_directory():
    workflow = Path('.github/workflows/desktop-beta.yml').read_text()
    upload = workflow.split('name: Upload release candidates', 1)[1].split('      - uses:', 1)[0]
    assert 'path: .desktop-release/*' in upload
    assert 'include-hidden-files: true' in upload
