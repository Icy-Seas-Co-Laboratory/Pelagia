# Pelagia v2 baseline inventory and acceptance matrix

This Phase 0 inventory is based on the checked-out Pelagia repository only. It
records implementation evidence from source, migrations, tests, and local
documentation. The isolated baseline exercises PostgreSQL and a test payload
adapter. Browser parity, deployed SkerryKV behavior, and Oracle Builder
integration require separate verification.

## Verified checkout baseline

- The backend exposes separate route modules for assets, collections, runs,
  processing, jobs/status, frame/detections, curation/Registry, telemetry,
  exports, authentication, health, and storage (`Pelagia/api/routes/`).
- Durable processing already has queue submission, incremental planning,
  per-stage work units, retries, lease/recovery support, progress snapshots,
  and stage-specific handlers (`Pelagia/services/processing_queue.py`,
  `Pelagia/workers/`). Existing migration history includes processing series,
  submissions, leases/fencing, and retry dispatch through migrations 0016–0033.
- Curation and Registry are project-scoped and persisted in PostgreSQL. Registry
  workspaces retain dataset/revision IDs, source checksums, labels, annotation
  history/current uniqueness, reviews, and model evidence
  (`Pelagia/storage/sql/migrations/0005_roi_curation.sql`,
  `Pelagia/storage/sql/migrations/0006_registry_workspaces.sql`).
- Payload roles are explicit. Cold storage holds source/preprocessed/background
  frames and hot storage holds candidate/refined ROI images and masks
  (`docs/skerrykv.md`). Migrations 0034 and 0035 add external ROI and Registry
  payload references with byte counts. Migration 0037 removes inline detection
  payload columns only after migration checks.
- Exports are asynchronous and freeze selected membership, payload fingerprints,
  and normalized selection parameters before publishing UUID-addressed archives
  (`Pelagia/services/exports/`, `docs/exports.md`).
- The documented deployment builds PelagiaView from a sibling checkout and
  runs API, workers, PostgreSQL, SkerryKV, proxy, and optional Oracle services
  (`deploy/docker/compose.yaml`, `deploy/docker/README.md`). No `apps/web`, API
  client package, or `contracts/` existed at the baseline commit.
- No root software license was found in the checkout. The
  `CC-BY-4.0` value in `docs/metadata.example.toml` is example dataset metadata,
  not a Pelagia software license.

## Capability and parity inventory

| Area | Current capability | v2 gap / priority | Evidence or verification needed |
| --- | --- | --- | --- |
| Identity and lineage | Stable legacy IDs, source/frame/ROI records, processing metadata | Add explicit processing runs, generations, input edges, and historical UUID resolution without repurposing acquisition `run_id` | Schema review, additive migration fixture, A/B/C generation test |
| Processing lifecycle | Durable queue, stages, retries, leases, incremental submissions, progress | Declarative graph, frozen targets/config, reuse and experiment branches, preferred profile promotion | Isolated PostgreSQL/worker lifecycle tests including restart and duplicate delivery |
| Product immutability | External payload references and checksums exist, but broad write-path audit remains | Enforce immutable scientific products and revisioned human assertions across all writers | Write-path inventory and attempted overwrite regression tests |
| Query and selection | Project-scoped route filters, cursor/pagination patterns, export snapshots | Typed common filters, keyset semantics, preferred-vs-history scope, scalable all-matching/frozen selection | Contract tests with null/time/unit semantics and concurrent edits |
| Curation and Registry | Separate curation evidence and Registry workspace/revision tables, SQLite import/export services | One operational observation/annotation/evidence/dataset model with safe legacy adapters | Migration fidelity, annotation/review revision and split/merge tests |
| Exports and analysis | Durable ZIP exports, estimates, checksums, ROI/telemetry products | Shared query/transformation service, typed export specs, reproducibility manifests and seeded analysis | Frozen-input round trips, format validation and failure recovery |
| Storage and archives | Hot/cold SkerryKV roles, verified migration and backup guidance, no automatic GC | Versioned project archive, catalog, restore/detach state machine, reference-aware cleanup | Corrupt/missing payload, interrupted restore, shared-reference tests |
| API compatibility | Existing versionless routes and project authorization helpers | Versioned v2 resources, deterministic OpenAPI, generated client, legacy adapters, notifications | API contract diff and legacy route parity checks |
| Web workspace | PelagiaView is external and documented; backend supports its existing workflows | Local `apps/web` SvelteKit workspace with persistent modes, shared query state, run and review vertical slice | Controlled browser fixture, deep links, auth/project switch, request coalescing |
| Deployment and operations | Compose and scripts cover backend, workers, Postgres, SkerryKV, proxy, sibling UI | Separate backend/web images, headless/standalone modes, upgrade/rollback and compatibility manifest | Build matrix, smoke tests, migration drill, no production detachment |
| Security and project isolation | Project-scoped routes, storage references, and auth/session code exist | Audit every v2 resolver, selection, payload, job, archive, cache, and event path | Cross-project authorization tests and expired/revoked credential tests |
| Licensing and distribution | No software license identified in checkout | Record owner decision before publishing or redistributing new web workspace | Explicit policy/ADR; do not infer from metadata examples |

## Phase acceptance matrix

| Phase | Exit acceptance | Current status | First implementation slice |
| --- | --- | --- | --- |
| 0 Baseline | Tracker, capability inventory, migration/lineage ADR, isolated fixture, baseline test results | Complete within the repository scope | Verify live and browser dependencies during integration and cutover |
| 1 Versioned products and runs | A/B/C runs coexist with exact IDs, reuse, experiment isolation, atomic promotion, retry/restart safety, legacy tests retained | Existing queue provides durable planning and execution | Fence refined-output publication, then add processing-run and generation persistence |
| 2 API/query | Typed v2 resources, deterministic OpenAPI/client, frozen target selection, common filters, legacy adapters | Not implemented | Expose assets, generations, runs, profiles, UUID resolution, and selections over shared services |
| 3 Web foundation | Connect, authenticate, switch project, browse assets, assemble basket, submit real run, inspect authoritative status without reload | Not implemented in this repo; sibling UI behavior unverified | Add local SvelteKit shell and API client against fixture API |
| 4 Import/process | Supported sources register idempotently, provenance is exact, presets/revisions and promotion/recovery work | Backend ingestion/process capabilities exist; end-to-end parity unverified | Adapt existing ingestion and queue services to v2 runs and profiles |
| 5 Review/datasets | Local/imported observations share model, annotations preserve history, masks revise safely, frozen datasets remain stable | Existing curation/Registry are separate but tested components | Define compatibility projection and migrate one annotation/review path |
| 6 Export/analysis | Exports and plots use identical frozen query/transformation semantics, units, seeds, and artifact provenance | Export subsystem exists; shared analytical contract unverified | Extract typed selection/transformation service from export snapshot code |
| 7 Archives | Verified archive round-trip preserves IDs, relationships, checksums, generations, annotations; interrupted/corrupt operations are recoverable | Backup and migration procedures exist; project archive state machine absent | Specify manifest/catalog and restore fixture before detach or cleanup |
| 8 Scale/cutover | Measured benchmarks, accessibility, deployment smoke tests, rollback drills, parity inventory, documented limitations | Not evaluated | Benchmark representative fixtures and maintain v1 compatibility through cutover |

## Phase 0 evidence and blockers

Focused tests exist for API, PostgreSQL migrations, workers, processing queue,
Registry generation, exports, project isolation, and interchange. The
[implementation tracker](implementation-status.md) records the PostgreSQL test
command and results. Live Oracle inference, PelagiaView parity, archive
restoration, and representative-scale performance remain open.
