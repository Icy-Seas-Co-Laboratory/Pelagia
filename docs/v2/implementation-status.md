# Pelagia v2 implementation status

## Review annotation and finalization checkpoint — 2026-12-04

Review now includes global SQL order/fixed pages, controlled vocabularies and
tags, asynchronous population/batch/export jobs, linked plot filters and
finalize/thaw with manifested analysis. The [delivery record](review-delivery-2026-12-04.md)
records validation and remaining scale/parity gates. The one-million-row query
benchmark does not establish 100M readiness; exact embedding analysis remains
bounded to 5,000 rows per cohort.

## Durable array I/O checkpoint — 2026-12-02

Shared array operations now serve Explorer and legacy API/CLI/worker adapters.
Frozen frame recipes execute through the existing worker with immutable,
lease-fenced checkpoint products; storage snapshots, verified codecs, source
reads, retries and legacy typed-input migration have focused acceptance.
[ADR 0007](decisions/0007-durable-array-io-and-compatibility.md) and the
[tracker](requirements-tracker.md#durable-array-io-and-compatibility-migration--2026-12-02)
record the scope. Preset-driven production planning, preferred observations,
archive packaging and realistic workloads remain incomplete.

## Contextual Explorer follow-up — 2026-12-02

Explorer now launches within Process/Presets rather than a fifth header mode.
Its compact rail/center layout, internal automatic previews, applicability
warnings and correction-field guidance follow the owner's revised workflow.
Production remains strict. See the [acceptance record](ui-audit.md#contextual-explorer-simplification--2026-12-02)
and [granular tracker](requirements-tracker.md#contextual-explorer-simplification--2026-12-02).

## Explorer v2 checkpoint — 2026-12-02

The first Explorer v2 implementation milestone adds the fifth workspace mode,
live Develop with shared production array functions and bounded upstream RAM
reuse, immutable server-side experiment revisions, ordered manual input samples,
configuration controls and shared scientific ROI inspection. Compare and Overview
have initial workspace views; correspondence, linked analysis, durable sample
evaluation, external inference, retained products and full Process handoff remain
incomplete. This checkpoint does not establish feature parity or realistic-scale
performance. See the granular [requirements tracker](requirements-tracker.md#explorer-v2-foundation-and-live-develop-checkpoint--2026-12-02),
[acceptance record](ui-audit.md), and [runtime decision](decisions/0006-explorer-session-runtime.md).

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
| 2. API and frozen selections | Observation membership and geometry consumer verified | Extend collection/profile scope, saved live queries, asset selection, quotas/lifecycle and downstream consumers. |
| 3. Persistent workspace | Process-to-Review browser flow verified | Expand shared data ownership, stage summaries, and mode parity. |
| 4. Import and Process | Source registration verified | Add immutable source staging, extraction orchestration, collections, and preset workflows. |
| 5. Review and datasets | Versioned observation assertions verified | Add Registry migration, shared review decisions, geometry revisions, and frozen datasets. |
| 6. Analytical exports | Frozen mixed-generation geometry verified | Integrate preparation/artifacts with the durable export worker, transformations and additional formats. |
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

## Durable observation selection milestone — 2026-12-01

Migration `0046` adds owner/project-scoped frozen selection headers and exact
observation/generation membership. One materialization statement captures both
the membership predicate and human assertion snapshots; capture time is the
statement boundary. Request digests distinguish exact replay from changed
intent. Composite foreign keys enforce project and generation consistency.
Named server cursors and spooled files feed mixed-generation geometry CSV,
distinct generation provenance JSONL and a checksummed deterministic ZIP.
Existing APIs and processing limits remain available.

Review can freeze matching populations or explicit working selections, request
exclusions, reopen saved populations, page member previews, inspect members and
open Export using a durable selection UUID. Export refresh does not depend on
the old browser-memory selection. Current-label inspection is distinguished
from frozen annotation export. Light/dark and narrow screenshots retain the
compact shared Review workspace.

The current code and the sibling PelagiaView Registry/Explorer/viewer inventory
were inspected. The [granular tracker](requirements-tracker.md) and
[parity audit](ui-audit.md#frozen-observation-selection-milestone) distinguish
tested capabilities from incomplete and outstanding workflows. The
[selection decision](decisions/0002-frozen-observation-selections.md) records
ownership, compatibility and migration/rollback limits.

Focused API/product integration: 12 passed, including 1,200 exact observations
across two retained generations, frozen labels after revision, malformed area
rejection, owner/project isolation and auth-disabled operation. Chrome's Review
suite passed at 240 ROIs; its population-selection scenario also passed at
10,440 ROIs across 19 source generations. Both used the existing microscopy
fixture and real local services. Production-like scale and external-service
acceptance remain unverified.

Final combined command with the live Review suite enabled:
`PELAGIA_TEST_REVIEW_UI=1 ./scripts/test_with_postgres.sh -q -ra` passed **1,053
tests**, with three skips in 78.49 seconds. JPEG XS was unavailable in the
installed codec; the two separately opt-in web beta cases were not enabled.
Existing TestClient and fork deprecation warnings remain. Contract verification,
client/web typechecks, production web build and `git diff --check` passed.

Next foundation work: collection/profile scope and asset selections, saved live
queries, bulk-annotation/dataset consumers, then generalized processing stages
and shared Explorer parameter definitions. Selection freezing and archive
preparation are still synchronous, with a five-second database statement budget
for interactive freezing. Quotas, unreferenced-selection cleanup, asynchronous
jobs, interruption/restart recovery and browser streaming remain outstanding.

## Account, administration, and project creation — 2026-12-02

The user badge provides local Preferences and permission-aware Administration.
Global administrators and active-project administrators/managers may enter the
latter; viewers do not. New-project creation keeps advanced options collapsed
and accepts description/scientific metadata plus deployment-allowed frame,
ROI, and mask codecs, qualities, and large-ROI threshold. Initial storage
configuration is validated atomically and persisted in canonical
`project.settings`; no migration is required. Two new PostgreSQL tests and three browser workflows validate this slice,
including error recovery, role boundaries, account creation/password reset and
persisted advanced settings. Light/dark desktop and narrow screenshots were
inspected; realistic-scale behavior remains open.
Storage-policy editing/re-encoding, project activation/deactivation, account
deactivation/deletion and global-admin promotion, audit/resource charts, and
worker lifecycle controls remain outstanding.


Final combined validation enabled both browser fixture families:
`PELAGIA_TEST_REVIEW_UI=1 PELAGIA_TEST_WEB_BETA=1
./scripts/test_with_postgres.sh -q -ra` passed **1,064 tests**, with one JPEG XS
codec skip in 105.02 seconds. Ten current Review/Import/administration browser
scenarios and both onboarding/refinement cases passed; historical baseline
capture remains intentionally skipped. Contract verification, client/web
checks, production build and whitespace checks passed. A delayed native
Preferences close event was corrected so it cannot steal resumed image focus.
The local stack was restarted with existing PostgreSQL/SkerryKV data. Its
OpenAPI advertises the new routes/storage options, anonymous administration
reads return 401, and the web proxy and administration route respond on port
5173. No database reset or scientific-record mutation was performed.

## Import selection and common tables — 2026-12-02

Import supports sticky mixed file/folder selection, ordered keyboard ranges,
selection retention across folders/modes, recursive source discovery and
sequential verification/registration with individual outcomes. New standalone
image registration preserves the selected file rather than importing siblings.
Folder image sequences retain their previous whole-directory membership with
hidden-frame warnings. Overlap decisions, unreadable paths and resource limits
are visible. Source request identities survive response loss, cancellation and
temporary removal from the working selection. Re-preview rechecks already
registered source bytes and distinguishes a changed-checksum source revision.

`TableControls` and `tablePreferences` provide validated persisted column order,
visibility, reset and sort controls for Import, Process, Review, Registry list
and export history. Registry list is now a typed wrapper over the shared
observation table. Tables preserve selected identities through order changes;
loaded-row sorts are labeled independently from server query sorts. The
[UI standard](../../PELAGIA_V2_UI_STANDARD.md) records this general table rule.

Backend source tests cover authorization, image/sequence semantics,
overlapping/nonrecursive paths, symlink boundaries, unreadable traversal,
checksums/replay and sorting. Browser coverage includes mixed selection,
preferences, partial registration/retry, checksum change, source-ledger reuse,
authentication isolation, all current Review scenarios and the legacy beta
onboarding/refinement flow. See [the acceptance evidence](ui-audit.md#import-selection-and-common-table-milestone--2026-12-02).

No persisted schema change is required for this milestone. New API fields and
discovery are additive, and explicit image-sequence registration/replay remains
compatible. The new auto-file image behavior is deliberate and documented.
Restart the API to load the new handlers; browser assets are built separately.
Working import state does not survive a browser reload; durable ingestion,
telemetry/dataset context and generalized extraction/pipeline execution remain
future work.

Validation with both browser fixture families enabled passed 1,062 tests with
one JPEG XS codec skip in 101.53 seconds. The seven current Review/Import/table
Playwright scenarios and both onboarding/refinement beta scenarios passed;
the historical baseline capture remains intentionally skipped by Playwright.
Source-specific PostgreSQL coverage passed 13 tests. Contract verification,
client/web typechecks, production build and whitespace checks passed. The live
local v2 stack was restarted without resetting storage and verified through its
OpenAPI contract and same-origin capability response.

## Import source context — 2026-12-02

Import treats source context as explicit scientific metadata: collection names,
`area_scan`/`line_scan`/null, line geometry axis `x`/`y`, and foreground
polarity `dark`/`bright`/null. The UI labels null as Unspecified, avoiding
silently applying legacy area-scan or polarity assumptions. Typed preview/registration requests persist
context through existing `RawAssetManifest.collections` and asset metadata
(`collections`, `source_scan_mode`, `source_foreground_polarity`,
`line_scan_geometry`); no migration is required. Frozen request identity includes
context, so legacy defaults replay compatibly while changed context requires a
fresh preview and a new registration request identity. Reimporting unchanged
source bytes cannot relabel an existing asset. Registered source declarations
are not revised by this workflow. Recursive batches apply one context to all sources; mixed populations should be separate
batches until per-asset overrides exist. Source facts do not auto-queue
background/flatfield/continuity corrections; those remain Processing concerns.
The generalized production pipeline and parameter UI remain incomplete.


Validation enabled the live Review and beta browser fixtures:
`PELAGIA_TEST_REVIEW_UI=1 PELAGIA_TEST_WEB_BETA=1
./scripts/test_with_postgres.sh -q -ra` passed **1,067 tests**, one JPEG XS codec
skip, in 139.20 seconds. All eleven current Review/Import/administration browser
scenarios and both beta cases passed; historical baseline capture remains
intentionally skipped. The focused source-registration suite passed sixteen
PostgreSQL cases. Contract verification, client/web checks, production build and
whitespace checks passed. These are workflow/regression results, not a
large-ingestion or processing-performance benchmark.

The local dev stack was restarted with its existing PostgreSQL/SkerryKV data.
The active API advertises all source-context fields, rejects anonymous preview
requests, and the port-5173 web proxy responds successfully.

## Shared workspace rail — 2026-12-02

The four-mode workspace now uses a shared left rail while keeping the existing
header mode navigation unchanged. Import exposes scoped roots/navigation and
source filters; Process exposes loaded-asset search and kind filtering; Review
retains its authoritative filter rail; Export exposes product/history navigation
and loaded-history status; Administration provides desktop section navigation.
The rail reuses `WorkbenchPanes` for resize, collapse, and mobile behavior.
These are implementation facts awaiting browser acceptance checks, not claims of
unsupported Explorer or alternative-view parity.

The authoritative sidebar design is `docs/v2/sidebar-specification.md`: the
left rail is a contextual entity/scope/filter query surface, not merely
navigation. Current Import/Process/Export controls are transitional until
complete population queries, counts, facets, collections/profiles, hierarchies,
and entity coverage are server-backed. The persistent footer owns system health,
job summary, theme, and inversion across all modes. Export history status is
only a loaded-result convenience, not a server-side scientific filter.


### Sidebar query-surface implementation update

The [owner specification](sidebar-specification.md) is authoritative. All four
scientific modes share the rail structure and pinned system/preferences footer,
with independent scrolling, resize/collapse and narrow drawers. Queue state
reuses the existing layout poll rather than adding a request per rail.

Process now queries the entire project or Production-preferred asset population
with server search/kind filters, exact matching counts and kind facets. Page,
count and facets use one repeatable-read snapshot. Selection and focused metadata
remain separate from the visible page; filters are restored per authenticated
client. The first loaded-row filter implementation was replaced. Export's local
history status filter was removed until a complete server query exists; its
fifty-record history boundary remains explicit. Import uses filesystem source
navigation/scope and retains source editing in the inspector and selection in
the tray. Review retains its existing server-side scientific query and tools.
Administration uses desktop left section navigation.

The broader entity, scope, taxonomy/evidence/hierarchy and all-mode restoration
inventory remains incomplete. This update does not claim full acceptance of the
owner's sidebar specification. Browser captures under `tmp/left-rail-visual/`
cover light/dark desktop rails, narrow drawers and selection preservation during
server filtering.


Sidebar validation: the combined isolated PostgreSQL run with both browser
fixture families enabled passed **1,069 tests**, one JPEG XS codec skip, in
145.97 seconds. It includes twelve current Review/Import/administration/sidebar
browser scenarios and both beta cases; historical baseline capture is skipped.
A subsequent focused sidebar browser check passed in 8.25 seconds after adding
a clear error for older servers without complete-population query responses;
they cannot silently substitute loaded rows. Final client/web checks, contract
verification, production build and whitespace checks passed. Desktop light/dark
and mobile drawer screenshots were inspected under `tmp/left-rail-visual/`.
The development stack was updated with existing database/KV data, and the live
asset-query contract and web proxy were verified. These are regression/workflow
checks, not broad entity/filter parity or realistic-scale performance acceptance.

## Full-frame ingestion and fresh-video preparation — 2026-12-02

New v2 inputs use full-frame ingestion (`n_tile=1`). Historical config 4 is
ignored for new defaults; explicit tiling requests and stored jobs with
`n_tile>1` reject clearly, while historical tiled payloads remain readable.
Focused agent validation reported 365 passing tests and one skip; parent
integration remains the acceptance authority. Import preview is permissive; new v2 registration requires explicit scan mode
and polarity (plus line-scan axis), without silently assigning facts. Exact
legacy-default replay remains compatible. Fresh video needs hash-guarded frozen options
then extract, background/preprocess, and segment before operator refinement
preview refresh. No automatic refinement/promotion. Full preset/pipeline versioning and Explorer parity remain open. Refinement
retains sixteen-asset submission and explicit payload/decoded/manifest budgets;
the former 1,000-candidate ceiling is replaced by bounded snapshot paging.


### Refinement input codec boundary

Source preparation creates lossless Zstandard ROI/mask intermediates for the
versioned refinement input contract, retaining payloads for every candidate
regardless of the configured small/large ROI codec and payload-retention policy. Each candidate and segmentation result records
the intermediate policy version and the configured policy in provenance. Project
settings and historical candidates are not rewritten. Deployments that disable
Zstandard reject new preparation before queuing. This does not add arbitrary
codec support to refinement or establish full pipeline/preset parity.


### Full-frame preparation validation — 2026-12-02

The isolated PostgreSQL repository suite after bounded refinement execution,
including both live-browser fixture families, passed 1,088 tests with one
unavailable JPEG XS codec skip in 155.60 seconds. The final preparation-readiness
gate passed 26 focused refinement/API/preparation cases, and the preparation
browser flow passed again in 12.02 seconds. Earlier preparation/refinement/worker
regressions passed 68 tests; typed-payload verification passed two cases. The browser uses real extraction, segmentation
and refinement workers with an isolated three-frame AVI, and explicitly injects
only a labeled count-warning fixture to verify acknowledgement. Light/dark
screens and the 390-pixel drawer were inspected under `tmp/full-frame-visual/`.
Client/web checks, OpenAPI contract checks and the production build passed.
These results do not establish full scientific feature parity or production
readiness. Large exports, broader entity workspaces, Explorer and generalized
processing preset/stage versioning remain outstanding.


### Bounded refinement execution

The current independent identity algorithm processes normal batches of at most
128 candidates and a 16 MiB decoded-input target; a larger admissible input runs
alone, up to 64 MiB per ROI/mask pair. Encoded input admission is also per input,
not per generation. Frozen metadata remains bounded by the 16 MiB manifest
budget. Raw v1 output bytes are verified and staged per batch, retaining only
payload references, byte counts and scientific records before final publication.
The final lease-fenced transaction requires exactly one matching output for
every frozen input. Late staging failures, omitted outputs and stale leases
cannot expose a partial generation. Unreferenced staged-blob cleanup remains
outstanding. This batching relies on the frozen independent identity algorithm;
future algorithms with cross-candidate dependencies need separate validation.


V2-prepared assets cannot freeze a refinement generation while preparation
has active/pending work or a current-root failure. The readiness decision uses
the existing preparation planner in the same repeatable-read snapshot; completed
work unlocks refinement. Legacy candidate-only workflows remain compatible.


## Owner direction: recipe workers and uniform codec policies

[ADR 0003](decisions/0003-generalized-worker-and-codec-policy.md) records the
approved direction: generalized recipe workers reuse existing durable work-unit
machinery, retain bounded intermediates in memory between operations, and keep
stage provenance/persistence independent of worker boundaries. Default frames
and ROIs to JPG, binary masks to Zstandard; PNG image storage is a user choice.
JPG processing equivalence is an explicit application assumption. Retiring
size-dependent codecs, shared-format refinement, removal of forced lossless/raw
image policies, and the worker migration are **outstanding**, not implemented or
tested by this decision. Earlier prototype behavior above is superseded as a
design direction. Small codec/workflow checks precede further large-file runs;
scientific/storage policy changes require discussion with the owner.


## Shift-click range selection

Implemented and browser-tested single Shift-click additive range selection in
Import sources, Process assets, Review gallery/table and the shared Registry
list. Plain focus establishes the anchor; ranges follow displayed/sorted loaded
rows, include both endpoints, and preserve selections outside the range and
across mode changes. Missing/filtered anchors start at the target without
removing an existing selection. Existing Space/double-click and keyboard range
controls remain supported. Process retains its existing sixteen-asset basket
budget and rejects an over-capacity range explicitly without partial additions.

The live Review browser suite passed in 46.71 seconds, including the new
cross-workspace range scenario and prior sorting/keyboard/selection checks.
Web type checks and production build passed. Light Process and dark sorted
Review table captures were inspected under `tmp/shift-click-visual/`. These
checks cover existing selectable renderers; future entity/filmstrip/hierarchy
renderers must follow the same UI-standard rule. Nonselectable administrative
and export-history records gain no bulk actions from this change. Cross-page
ranges beyond loaded results remain distinct from server-side all-matching
scientific selections.


## Registered assets and scalable Process selection

| Capability | Status | Acceptance / remaining gate |
|---|---|---|
| Shared selection/table controls | implemented, tested | SelectionActions, range helpers and existing TableControls reused by scientific lists |
| Import registered-assets landing | implemented, tested | Server-paged search, configurable table, sticky Shift ranges, source-browse subview retained |
| Registration edits | implemented, tested | Collections editable, including legacy missing facts; complete source facts editable only before scientific work |
| Remove/archive/restore | implemented, tested | Pristine standalone registrations removed; historical/processed/referenced assets archived; audit/history retained; source files untouched |
| Archive scope | implemented, tested | Active/archived asset queries plus default Review/analysis scope; exact and frozen historical references remain readable |
| Process selection cardinality | implemented, tested | Removed browser 16-asset cap and persistence truncation; large explicit and matching scopes use durable population submissions |
| Frozen population planning | implemented, tested | Existing submission director freezes DB membership, pages child preparation/versioned runs, records blockers and supports cancellation/recovery |
| Population scale acceptance | incomplete | 33 explicit and 1,000 matching members tested; million-count UI uses a mock to check bounded request format, not throughput |
| Million-asset workload benchmark | outstanding | Requires resource measurements, storage/time estimates and owner check-in before a large run |

Internal page/job budgets remain resource controls, not user selection limits.
Compatibility small-run endpoints retain their bounded request contract. This
milestone does not complete codec-policy correction, generalized recipe workers,
Explorer, full entity parity, or large-export lifecycle work. Screenshots for
registered-asset light/dark/narrow views are retained in
`tmp/asset-management-visual/`; browser tests exercise isolated scientific data.


Final acceptance evidence: the broad isolated PostgreSQL run passed 1,100 tests
with one unavailable JPEG XS skip; its two Import navigation failures were
corrected and the complete Review browser fixture then passed in 52.94 seconds.
The final registered-asset Shift/sticky/edit/archive/restore and narrow-dialog
check passed again in 7.19 seconds. The population and existing incremental
submission suites passed 32 focused cases after adding backpressure: 80 frozen
members generated only 32 active jobs while workers were paused, then resumed
as capacity became available. Normal planning pages are at most 16 assets;
the 32-member in-flight window is independent of selection cardinality. Typed
web/client, contract and production-build checks passed. No million-asset
execution benchmark or generalized recipe-worker migration is claimed.

## Immutable processing presets and bounded Explorer — 2026-12-02

Migration `0049_processing_preset_revisions` adds project-scoped named preset
containers and immutable numbered revisions. Revisions store normalized modeled
settings, compatibility constraints, pipeline/schema versions, actor/time and a
stable configuration hash. The current pointer advances transactionally with a
row lock and compare-and-swap; stale and concurrent writers receive a conflict.
The API enforces project read/write roles and cross-project unavailability.

`GET /v2/preset-options` is the authoritative UI contract. It filters Pelagia's
shared algorithm definitions to the fields accepted by a preset revision,
removing source selection, storage/retention and operational controls. The
modeled subset is preprocessing, segmentation and ROI refinement. Correction
mode is explicit; declared scan-mode/polarity constraints are hard blockers.
Source paths, collections, scan mode and polarity remain registered source
facts. Project frame/ROI/mask codecs resolve read-only and are not web preset
overrides. Deployment mask defaults cannot enter a revision; mask application
awaits immutable artifact binding.

The persistence and editor foundation does not execute a preset. Resolve reports
the versioned executor unavailable and queues no work. Extraction, background
generation, flat-field generation, classification and exact correction-product
bindings remain unmodeled. Process therefore replaced automatic preparation and
the old identity Build control with explicit preset/revision selection while
leaving Apply disabled. [ADR 0004](decisions/0004-processing-preset-revisions.md)
records this boundary.

Explorer can decode a selected source frame directly from any active registered
image, image sequence or video, including assets with no processed frames.
This requires no extraction, jobs, derived products or frame-record writes. It
shares preset editing/revision saving and stale-request guards. Its
algorithm preview is intentionally disabled: the legacy threshold-only preview
does not consume the complete revision and cannot establish production parity.

The shared shell was tightened at the same checkpoint: scientific rails extend
to the bottom frame, the Process basket aligns below the center asset pane, the
account badge uses initials without duplicating the username, and redundant
source navigation/context/status strips were removed. Three focused browser
scenarios re-passed in **8.92 seconds** over the preset, raw-preview and shell
paths. Eight focused preset/source tests passed in **2.77 seconds**; the
raw-preview case verified zero persisted frame records and the exact uint8/
uint16 display boundary.

The broad isolated suite passed **1,109 tests** with one unavailable JPEG XS
skip in **158.68 seconds**, including the enabled Review/browser beta. OpenAPI
contracts, generated client/web type checks and the production build passed.
This is not evidence for a complete configurable pipeline, preset-aware
algorithm preview, PelagiaView parity, realistic-scale performance or
production readiness.

## Registered-source Explorer checkpoint — 2026-12-02

Explorer source selection is independent of processing and presets. It searches
and pages active registered imaging assets, reads the chosen original frame via
the source-preview endpoint, and keeps a selected asset available when search
results change. The one-based frame control maps explicitly to the recorded
zero-based source index. Switching source assets or frames does not replace an
unsaved preset draft.

Six focused backend source-preview cases passed. The real 480×320 microscopy
browser scenario passed in **8.02 seconds** and verified an unprocessed video,
registered still image, source-frame selection, preserved unsaved `min_area`,
persisted revision data, zero derived-frame writes and no browser request to an
asset-frame endpoint. Light 1440, dark 1280 and narrow 390 captures were
reviewed. A separate mocked browser interaction passed for cursor paging,
filtering and retained selection; it validates UI state rather than decoding.
This is focused evidence only, separate from the earlier broad suite.

## Shared memory recipe and Explorer adapter — 2026-12-02

Modeled CPU algorithm preview is now implemented through the production
scientific functions. The shared array contract returns exact segmentation
intermediates and array-backed refinement results without a persistence or
codec dependency. Explorer evaluates selected registered-source frames and
unsaved normalized drafts in disposable credential-free child processes,
then displays stage masks, source-origin ROI overlays, production measurements
and effective preprocessing. Explicit cancellation and stale-request guards
protect newer source/parameter selections.

The API keeps scientific records and blob stores unchanged. Source/recipe
isolation, declared compatibility checks, draft provenance, process cleanup,
resource refusals and CPU refinement have focused regression coverage. The
first source adapter has no correction/mask/Oracle artifact bindings; those
requests fail explicitly. Nonzero-origin cropped refinement requesting frame
expansion also refuses rather than changing the requested operation.

This implements the in-memory contract from
[ADR 0005](decisions/0005-in-memory-scientific-execution.md), not the generalized
worker migration. Production Apply, durable sinks/checkpoints, leases/retries,
correction-artifact generation, complete comparisons and large-workload
acceptance remain open. The
[synthetic measurements](benchmarks/in-memory-preview-2026-12-02.md) are bounded
pipeline checks rather than performance claims for representative populations.

Validation for the memory-preview checkpoint: the broad isolated run passed
1,132 checks and skipped one unavailable JPEG XS codec test. Its shared-fixture
browser setup failure was corrected by copying the existing still to a separate
fixture source; the complete combined Review browser acceptance then passed in
49.03 seconds. Real PostgreSQL/API guards and scientific-record/blob nonmutation
passed focused tests. Contracts, client/web checks and build passed; actual
microscopy stage overlays were reviewed in light/dark layouts, with narrow
viewport coverage. This remains a bounded CPU-preview acceptance, not full
Explorer parity or production-worker readiness.

## Explorer interaction acceptance correction — 2026-12-02

The [Explorer capability review](explorer-capability-review.md) distinguishes
the tested manual memory-preview foundation from realtime scientific option
evaluation. V2 does not yet schedule replacement previews on parameter edits,
reuse upstream arrays across requests or preserve the last diagnostic view.
ROI comparison/viewer features and control/stage correctness gaps remain.
The original implementation's automatic behavior was threshold-stage-specific;
other stages used explicit actions. No product code changed during this review.

### 2026-12-03: registered-source preset execution and workbench data browsers

The former hard-disabled preset execution foundation is superseded for supported
CPU recipes: frozen populations schedule registered-source work in the existing
leased segment worker, preserve raw frames, generate centered correction windows
and publish immutable per-frame recipe checkpoints. A paged recorded-products
view makes those outputs inspectable. They remain separate from Review's
preferred ROI-generation projection; dataset/export integration is outstanding.

Process now treats Assets and Presets as center-pane data populations with three
view modes and first-frame/media inspection. Import has an inline folder tree,
a compact selection summary, and center-pane verification with required bulk and
per-source context. Explorer adds manual remote Oracle model evidence with exact
ROI/model/input provenance. On December 3, 2026, the configured local Oracle
service passed readiness and Explorer's catalog service returned 23 eligible
models. Backend/browser inference tests use a deterministic remote fake; real
model inference remains unverified. Full scientific parity,
large movie throughput and large inference-gallery scale remain unverified.


## Status landing and selection backgrounds — December 3, 2026

The project landing is now a shared-layout Status workspace with job activity,
queue, asset/collection stage matrices, end-user health and a job/event inspector.
Controls reuse the durable queue system, while migrations 0052–0054 add reversible
terminal-job archive visibility and history indexes. Retry requires restoration;
archival never removes scientific products. Scientific progress derives from
committed checkpoints or complete attributable batch cohorts, with uncertainty
preserved for legacy/shared/mixed or unfinished-planning cases.

Selection uses shared background tokens across scientific lists and galleries,
without removing keyboard focus rings or changing image pixels. The new status
read model has synthetic metadata-scale coverage at 5,000 assets / 25,000 jobs;
real processing throughput, million-row history and active payload-store health
probes remain outside this milestone's validated scope.

The current dev schema has applied 0052–0054; its archived-active audit found zero
invalid records and the terminal-status constraint was validated. The dev API
was refreshed without resetting data or stopping processing workers.


## Recipe-to-Review publication repair — 2026-12-03

Registered preset output checkpoints now project into shared versioned observations
without rewriting source or derived image bytes. Worker completion validates the
whole decoded frame population and atomically completes the generation and first
Production preference; replay preserves observation and annotation identity.
Existing preferences remain unchanged. Review defaults to all completed retained
results, with a separate Production scope and explicit incomplete history links.

Shared image decoding supports retained JPG ROIs and zstd masks. An AVI header
overcount is verified against packet metadata for supported codecs, rather than
repeatedly failing the entire asset or silently skipping frames. Fixed-width
correction windows use the actual decoded tail. Migrations 0055–0057 and an
idempotent metadata-only backfill support existing installations.

Focused worker/codec/API and GUI processing-to-Review acceptance passed. Live
development results returned through both populations and their JPG/zstd payloads
decoded successfully. Broader parity and production-load gates remain separate.

## Heuristic v2b — December 4, 2026

The separately selectable `heuristic_v2b` implements the first three CPU
optimization priorities while preserving v2 defaults and existing presets.
Kernel medians improve 1.61×; a fresh paired 145-frame trial improves refinement
1.74× and E2E elapsed time 4.3%, with exact image/mask, measurement, audit and ML
parity apart from the intentional method identity. ML/persistence and shared SQL
latency limit further E2E gains; 10–30 fps is not reached. Full backend suite
1,447 passed/5 skipped, followed by 80 final focused checks; web/contract/build
checks pass. See the [implementation and benchmark record](benchmarks/heuristic-v2b-2026-12-04.md).
