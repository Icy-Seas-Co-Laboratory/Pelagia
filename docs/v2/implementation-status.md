# Pelagia v2 implementation status

## Phase 0 baseline

The implementation starts from `23b9298` on `main`, with PostgreSQL migrations through `0041_registry_workspace_transfer_job`. The existing API, CLI, worker queue, and Docker entry points remain in place. This work was scoped to the Pelagia checkout. The legacy frontend inventory uses Pelagia's documentation and deploy configuration, so browser behavior and individual PelagiaView components still require verification.

Run `./scripts/test_with_postgres.sh -q -ra` from the repository root. The script starts a disposable PostgreSQL cluster with a private Unix socket and runs the existing test suite against it. PostgreSQL tests create their own schemas, and the main storage fixture uses an in-memory, SHA-256-addressed payload adapter. The Docker stack specifies PostgreSQL 16. The local baseline uses PostgreSQL 18.4. Deployed SkerryKV, Oracle Builder, and PelagiaView require separate checks.

The unchanged backend passed 1,006 tests in 47.61 seconds. One JPEG XS test skipped because the installed `imagecodecs` lacks the codec. Pytest reported deprecation warnings for Starlette's HTTPX TestClient integration and for `fork()` in a multi-threaded process. This is a functional test baseline. Representative performance benchmarks remain pending.

Two full-suite attempts were stopped after a SQLite thread-isolation test hung during WAL setup. That test now initializes WAL before opening concurrent handles and bounds its barrier waits. The final isolated run completed it.

- [Baseline capabilities and acceptance matrix](baseline-inventory.md)
- [Migration and rollback plan](migration-plan.md)
- [Generation scope and historical lineage](decisions/0001-generation-scope.md)

## Roadmap

| Phase | State | Acceptance dependency |
| --- | --- | --- |
| 0. Baseline and migration design | Repository baseline complete | Live dependency, legacy browser, and representative-scale checks remain open. |
| 1. Versioned products and declarative runs | Identity refinement verified | Generalize to the remaining production stages and migrate legacy lineage. |
| 2. API and frozen selections | Identity-refinement contract verified | Extend query selections, pipeline capabilities, and notification support. |
| 3. Persistent workspace | Process-to-Review browser flow verified | Expand shared data ownership, stage summaries, and mode parity. |
| 4. Import and Process | Source registration verified | Add immutable source staging, extraction orchestration, collections, and preset workflows. |
| 5. Review and datasets | Versioned observation assertions verified | Add Registry migration, shared review decisions, geometry revisions, and frozen datasets. |
| 6. Analytical exports | Single-generation geometry verified | Integrate larger artifacts with the durable export worker and extend analytical selections. |
| 7. Storage and archive | Retained payload verification | Implement and verify a non-destructive project writer and isolated restore. |
| 8. Deployment and cutover readiness | Optional packaging verified locally | Run the combined-stack smoke test, scale benchmarks, and migration and rollback drills. |

## Phase 1 checkpoints

The existing refinement worker checks the project, worker, job stage, and current lease at the end of the refined ROI metadata transaction. Pause, cancellation, and lease expiry roll back new rows and their refinement queue projection. Successful retry retains the original output UUIDs. Payload writes can precede a rejected transaction. Automatic ROI continuity and refinement status updates also check the lease inside their own write transactions. Cancellation after the core write preserves the already committed ROIs and blocks later writes when it wins the publication lock.

`./scripts/test_with_postgres.sh -q tests/test_postgres.py tests/test_workers.py -k 'refinement and (publication or handler)'` passed 13 tests, with 115 deselected.

Migration `0042_processing_run_intents` and `ProcessingRunRepository` persist a distinct processing run UUID, a versioned digest of the supplied resolved configuration, and an exact project-scoped set of source assets with their acquisition IDs, registered checksums, and sizes. JSON preserves the canonical serialized settings, including signed zero. Identical requests converge on one UUID, even when submitted concurrently. A conflicting request fails and target reads use keyset pagination. The repository entry point assumes its caller has already authorized the project and resolved pipeline settings. The API and dispatcher have yet to adopt it.

`./scripts/test_with_postgres.sh -q -ra tests/test_processing_runs.py tests/test_processing_submissions.py -k 'processing_runs or durable_refinement_submission'` passed 5 tests, with 8 deselected. The upgrade fixture preserves legacy asset, frame, candidate, refined ROI, and annotation identities and payload references. A separate integration test exercises the existing durable submission, real worker, identity-refinement transform, and project-scoped output lookup.

`./scripts/test_with_postgres.sh -q -ra` passed 1,018 tests in 55.12 seconds on PostgreSQL 18.4. The JPEG XS skip and existing deprecation warnings remain. The final focused run across PostgreSQL, processing runs and submissions, workers, and continuity passed 153 tests. It covered cancellation immediately after the worker published a refined ROI.

Migrations `0043` and `0044` add the first retained generation path and the
Production preference for it. The isolated PostgreSQL fixture exercises exact
candidate snapshots, durable execution, reuse, forced alternatives, completed
zero-output generations, crash recovery, and revision-checked promotion. It
also retains legacy ROI and annotation identities. Remaining Phase 1 work
includes legacy lineage backfill, versioned extraction and segmentation,
optional inference, and a representative-scale scheduler check.

`./scripts/test_with_postgres.sh -q -ra tests/test_refinement_generations.py
tests/test_processing_runs.py tests/test_postgres.py` passed 86 tests. An initial
schema replay test caught a duplicate table during an empty migration-ledger
reset. Migration `0044` now tolerates that supported replay.

[Supported processing lifecycle](processing-lifecycle.md)

## Phase 2 checkpoint

Typed v2 resources cover project scope, keyset asset and observation lists,
processing-run submissions and controls, retained generations, and Production
promotion. `./scripts/test_with_postgres.sh -q tests/test_api_v2.py
tests/test_api.py` passed 209 tests. The v2 integration test exercises a real
worker run, same-project reads, and cross-project and role denials.
`npm run contracts:check` and the API client TypeScript check both passed.

[API v2 contract](api-contract.md)

## Phase 3 checkpoint

The local SvelteKit workspace signs in, switches projects, browses assets,
submits and controls a run, and opens retained observations. The browser check
used Vivaldi, isolated PostgreSQL 18.4, and the real API and worker, with the
test payload adapter. It verified an asset selection, completed identity
refinement, and the selected ROI PNG in Review. Both `npm run check -w
@pelagia/web` and `npm run build -w @pelagia/web` passed on Node 24.5.0.

[Workspace setup](workspace.md)

## Phase 4 checkpoint

Import previews one server-side video or image sequence within configured
source roots and records a server-computed checksum. Registration compares the
checksum against the preview, creates a distinct acquisition run and asset,
and leaves extraction separate. Request retries resolve the committed IDs
even when the source later becomes unavailable. The versioned run controls
operate on the jobs created for that run.

`./scripts/test_with_postgres.sh -q tests/test_v2_source_registration.py
tests/test_api_v2.py` passed 5 tests, including checksum drift, scoped request
replay, and rejection of an image-sequence child outside configured roots.

## Phase 5 checkpoint

Versioned observations use the existing project vocabulary and human assertion
history. Migration `0045` adds a typed observation reference to the existing
assertion table. Review displays the history on the selected ROI and lets
authorized users assign a label with a revision check. Earlier assertions keep
their exact observation identity, actor, and parent revision. Legacy curation
still projects its own ROI annotations.

`./scripts/test_with_postgres.sh -q -rs tests/test_versioned_observation_annotations.py
tests/test_processing_runs.py tests/test_api_v2.py tests/test_postgres.py`
passed 85 tests. It covered actor attribution, stale revisions, project
isolation, and preservation of the legacy annotation response during upgrade.

## Phase 6 checkpoint

Export previews one completed generation and downloads a reproducible ZIP of
observation geometry, area bins, and a checksummed manifest. Preview and ZIP
use the same calculation and distinguish missing area from zero. Bins are
lower-inclusive and upper-exclusive, expressed in square pixels. The endpoint
is a bounded synchronous product for up to 1,000 immutable observations.

`./scripts/test_with_postgres.sh -q tests/test_v2_refinement_products.py
tests/test_api_v2.py` passed 3 tests, including byte-for-byte replay, valid
manifest hashes, preview/export agreement, and cross-project denial. Broader
transforms, annotation-aware datasets, and durable v2 exports remain open.

## Phase 7 checkpoint

Managers can check the stored input and output blobs of a completed retained
generation. The operation reads each address once and reports missing objects,
recorded size conflicts, and observed SHA-256 values. The test fixture checks
project scope, missing and conflicting objects, and read-only behavior.

`./scripts/test_with_postgres.sh -q tests/test_refinement_payload_verification.py
tests/test_api_v2.py` passed 3 tests. Cataloging and restoring a complete
project remain separate acceptance gates.

[Payload verification and archive plan](storage-and-archives.md)

## Phase 8 checkpoint

The opt-in Compose overlay supplies a local web image and a runtime-validated
server directory. The existing full stack can still select the legacy view.
The standalone Node build serves the sign-in page with production
dependencies. Compose config validation passed with Docker Compose 5.1.2.
The local Docker engine was unavailable for a combined service run.

`./scripts/test_with_postgres.sh -q -ra` passed 1,033 tests in 56.60 seconds
on PostgreSQL 18.4. One JPEG XS test skipped because the installed codec lacks
support. The existing TestClient and fork deprecation warnings remain.
The locked npm install, API contract diff, client and web typechecks, and
production web build passed on Node 24.5.0.

[Optional web deployment](deployment.md)

## Test-instance UI beta

The standalone web stack connects to an existing Pelagia v2 API through a
same-origin proxy. The login page shows the configured server directory and
checks availability. Users choose their project after signing in. Server
administrators can create a project from the chooser.
Use existing segmented assets to exercise the versioned refinement
workflow. The Import screen registers a checked server-side source, and source
extraction and segmentation still use the existing tools.

Run the browser smoke with the managed Python environment, PostgreSQL tools on
`PATH`, and the locked npm dependencies installed. Install the Playwright
browser once or set `PELAGIA_BETA_CHROMIUM` to a local Chromium executable.

```bash
npm ci
npm exec -w @pelagia/web -- playwright install chromium
PELAGIA_TEST_WEB_BETA=1 ./scripts/test_with_postgres.sh -q tests/test_web_beta.py
```

The tests use isolated PostgreSQL schemas, a test blob adapter, a real FastAPI
server, and the real refinement worker. They cover the server picker, personal
entries, role-specific project choices, first-project creation and recovery,
source registration, running refinement on a seeded segmented
asset, rendering its ROI, opening a retained link after re-authentication,
downloading geometry, and switching projects.

With the browser tests enabled, the full suite passed 1,037 tests and skipped
the JPEG XS test because the installed codec lacks support. The client and web
typechecks, generated API contract check, and production web build passed.
The locked npm dependency audit reported zero advisories.

[UI guides](ui/README.md) · [Test-instance deployment and smoke check](deployment.md#test-instance-workspace)
