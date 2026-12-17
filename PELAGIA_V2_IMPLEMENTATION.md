# Pelagia v2 — architecture and implementation specification

**Status:** Owner-approved design direction; implementation details subject to repository verification and documented architectural decisions.  
**Audience:** Codex and human contributors working from the existing `Pelagia` repository.  
**Scope:** Evolve the existing Pelagia backend and build its replacement default web workspace in the same repository, while preserving the legacy API and PelagiaView during transition.  
**Primary objective:** A coherent, responsive scientific imaging platform with declarative processing runs, permanent scientific identities, retained alternative processing products, unified review and annotation, reproducible exports, and verified project archival.

---

## 0. Instructions for Codex

Use this document as the implementation brief and architectural contract. You are starting from an existing scientific processing system, not a blank project. Preserve its validated behavior and evolve it incrementally. The requested outcome is working software, migrations, tests, documentation, and a deployable replacement workspace, not merely scaffolding or a proposal.

### 0.1 Execution protocol

1. Read this specification and the repository's current `AGENTS.md` and relevant subsystem documentation. Inspect `git status`, the current branch, project layout, migrations, tests, lockfiles, deployment scripts, and relevant source. Do not discard existing changes. Treat the checked-out code as the factual source of current behavior; the paths and observations below describe the reviewed baseline and may have changed.
2. Inventory existing capabilities and identify the implementation gaps against this specification. Inspect the sibling `PelagiaView` checkout if present; otherwise use the available GitHub repository read access. Do not assume a sibling checkout is present or silently substitute a new implementation for unavailable behavior. Record gaps and blockers explicitly.
3. Create and maintain a concise implementation tracker in `docs/v2/implementation-status.md`, with phases, decisions, dependencies, tests, migration risks, and completed acceptance criteria. Record consequential implementation choices in short ADRs under `docs/v2/decisions/`. Do not require approval for every reversible engineering detail; use the defaults in this specification unless repository evidence warrants a different design.
4. Implement the phases in Section 15 in dependency order, using small, reviewable vertical slices. Begin with a working baseline and build the foundation and a minimal end-to-end workflow before broadening functionality. Each phase must leave the repository buildable and existing supported workflows operational. When a phase is too large for one session, finish a coherent slice and record the exact next step; do not claim the entire system is complete.
5. Prefer extending existing services and tests over adding parallel subsystems. Where legacy and v2 paths coexist, both must invoke the same domain logic and obey the same security and integrity invariants. Do not introduce a second operational data store or a second job scheduler merely for the new UI.
6. Use repository-local development fixtures and isolated test databases/stores. Do not run destructive migrations, archival, garbage collection, or bulk reprocessing against a real installation. Do not alter production services, external repositories, remote branches, or release/deployment credentials without separate authorization. Do not publish or push changes unless explicitly instructed.
7. Run relevant focused tests during each change and appropriate full-suite, integration, and build checks at phase boundaries. Report exact commands, results, skipped tests, and reasons. Do not claim that an integration works merely because the code compiles. Where external services are unavailable, implement and test at the appropriate boundary and mark the integration as unverified.
8. Document backward compatibility, deployment changes, migration and rollback instructions, and any remaining limitations. Do not fabricate performance results or hide unresolved scientific ambiguities.

**Priority when requirements conflict:** scientific correctness and data preservation > project isolation and security > recoverability and compatibility > responsiveness > implementation convenience. Prefer the least complex design that satisfies these requirements. Do not introduce generic frameworks or additional abstraction layers without a concrete need.

### 0.2 Decisions already agreed

These are intentional defaults; do not reopen them without evidence of a material problem.

- Use a modular monorepo in `Pelagia`; the new default web interface is an optional, independently deployable component. Keep existing Python import paths, CLI and headless operation. Keep Oracle Builder and SkerryKV as separate products.
- Use SvelteKit, Svelte 5, TypeScript, npm, and the existing Python/uv ecosystem; avoid an unnecessary frontend framework change or heavy monorepo orchestrator.
- Present a single persistent, project-scoped workspace with four top-level modes: Import, Process, Review, Export, and contextual Explorer launched from Process/Presets. Use addressable routes, not independently initialized pages or one giant component. The owner-supplied [Explorer goal](docs/v2/explorer-goal.md) specifies the scientific workbench; the subsequent navigation decision keeps it contextual; its [implementation plan](docs/v2/explorer-implementation-plan.md) distinguishes that target from the current manual-preview foundation.
- Use declarative, backend-defined pipelines and asset-level progression, with durable batched jobs underneath. Do not build a general-purpose workflow editor.
- Distinguish acquisition runs from processing runs. Processing-run identifiers, product generations, and permanent record UUIDs are first-class provenance handles.
- Retain all committed scientific products and alternative generations by default. Reprocessing does not delete or overwrite previous results. Scientific products remain addressable even if superseded.
- Build replacement generations before changing preferred results. Experimental runs do not change the preferred profile unless explicitly promoted. Preserve historical human assertions and their reviewed revision.
- Use PostgreSQL as the operational authority; payload stores hold large binary data. Unify Registry and curation around a single observation, annotation, evidence, and dataset model. SQLite remains an explicit import/export format, not the live editing store.
- Support dynamic dataset selections and frozen revisions. Separate source registration from extraction while permitting a convenient combined workflow.
- Establish a versioned v2 API with legacy adapters. Preserve the current API and existing PelagiaView workflows until a deliberate cutover.
- Support cold-online payload storage and explicitly verified, restorable project archives. Archive detachment is not scientific deletion.
- Keep processing, analysis, inference, I/O, and interactive workloads distinguishable; resource scheduling must protect interactive responsiveness.

### 0.3 Decisions to verify or document during implementation

The owner has approved the design direction, not every physical schema or operational implementation detail. Investigate: existing uniqueness constraints and in-place write paths, precise stage dependencies, generation granularity, legacy write compatibility, archive encoding and UUID-index strategy, performance at representative scale, browser authentication and server directory configuration, and the licensing/distribution policy. Use ADRs for deviations. Do not assume that public GitHub visibility establishes a license. Do not add or change licensing or publish the new UI without owner guidance.

---

## 1. Existing system and repository boundary

Reviewed baseline (verify in checkout):

| Area | Existing source / capability |
| --- | --- |
| Backend | `Pelagia/api/`, `Pelagia/services/`, `Pelagia/processing/`, `Pelagia/storage/`, `Pelagia/workers/`, `Pelagia/domain.py`, `Pelagia/config.py` |
| Persistence | PostgreSQL metadata, durable jobs and project-scoped records; SkerryKV payload storage with hot/cold roles |
| Processing | `Pelagia/services/processing_queue.py`; existing durable submissions, incremental planning, job series, memory-aware batching, retries and reconciliation |
| Legacy routes | `Pelagia/api/routes/processing.py`, `processing_status.py`, `runs.py`, `curation.py`, `registry.py`, `assets.py`, `frame.py`, `detections.py`, `exports.py`, and other route modules |
| Acquisition context | Existing `RunManifest`, `WorkItem`, `FrameRecord`, `DetectionRecord` and run API. Existing `run_id` is not a new processing-run identifier. |
| Interchange | `pelagia_interchange/`, lightweight standalone archive tooling; preserve its low-dependency runtime and public format compatibility |
| Legacy UI | `PelagiaView/src/lib/api/client.ts`, `types.ts`, `stores/session.ts`, `stores/queueStatus.ts`, `registry/`, `processing/`, existing tests and operational documentation |
| Deployment | `deploy/docker/compose.yaml`, `deploy/docker/update-dev.py`, `scripts/pelagia_dev_stack.sh`, systemd and current environment tools |
| Model execution | Oracle Builder via its established service and model contracts; do not bring its GPU runtime into the CPU backend |

Baseline references: [Pelagia](https://github.com/Icy-Seas-Co-Laboratory/Pelagia), [PelagiaView](https://github.com/Icy-Seas-Co-Laboratory/PelagiaView), [backend developer reference](https://github.com/Icy-Seas-Co-Laboratory/Pelagia/blob/main/docs/developer-reference.md), [legacy frontend development guide](https://github.com/Icy-Seas-Co-Laboratory/PelagiaView/blob/main/docs/development.md).

### 1.1 Target repository structure

Use the existing layout wherever practical. The following is a target, not a mandate to move working files solely for symmetry:

```text
Pelagia/                         # repository root
  Pelagia/                       # existing Python package: keep imports stable
    api/                         # existing routes + new versioned routes
    services/                    # domain workflows and orchestration
    processing/                  # scientific transforms
    storage/                     # repositories, migrations, storage adapters
    workers/                     # durable jobs and resource scheduling
    cli/
  pelagia_interchange/           # independently usable format/tools
  apps/
    web/                         # replacement SvelteKit application
      src/
      static/
      tests/
      package.json
  packages/
    api-client/                  # framework-independent TypeScript API client
      src/generated/
      src/transport/
      src/resources/
      package.json
  contracts/                     # deterministic OpenAPI artifact, fixtures
  tests/                         # existing backend + contract/integration tests
  deploy/docker/
  scripts/
  docs/v2/                       # design, ADRs, implementation tracker, migration
  .github/workflows/
  AGENTS.md
  pyproject.toml
  uv.lock
  package.json                   # npm workspace root, when introduced
  package-lock.json              # one authoritative npm workspace lockfile
```

Keep Python and Node dependencies separate. Python install, CLI and worker startup must not require Node. Web build must not require a live database. The API client must not import Svelte, browser stores, or application UI. Use path-scoped CI and simple existing scripts or thin root commands, not Nx/Bazel/Turborepo by default. Establish scoped `AGENTS.md` guidance only where helpful.

Maintain separate backend and web images and a full-stack default deployment. The standard reverse proxy serves web at `/` and backend at `/api`; preserve configurable prefixes and the ability to connect to other instances. Keep legacy UI independently runnable during development. Replace sibling checkout requirements for the new frontend with local workspace paths; consider pinned external dependencies separately without blocking the UI migration.

---

## 2. Non-negotiable domain invariants

1. Every scientific record, acquisition run, asset, processing run, generation, annotation revision and exported artifact has a permanent identity. A UUID is never reassigned. Scientific supersession never invalidates a UUID. Existing IDs must be preserved during migration.
2. Source content is immutable. Changing source bytes creates a new source identity or explicit revision, never silently changes an input previously used by a run. Persist source hashes and capture provenance. A missing source must be visible as missing, not treated as an empty source.
3. Committed scientific products are immutable: frames, corrected images, segmentation outputs, ROI crops/masks/geometry, derived measurements, predictions and embeddings. Corrections create new revisions/products. Operational metadata such as job status, preferences, and storage locator may change. Editable scientific metadata and human assertions require appropriate audit/revision history.
4. All outputs identify the producing generation, execution and relevant immutable input references. Keep original and derived data distinct. No silent promotion of model predictions, inferred matches, or clusters into verified human annotations.
5. Default queries return one coherent preferred representation of a source under the selected processing profile; historical branches must be explicit. Never silently aggregate alternate representations as independent organisms.
6. Project scope and authorization are enforced server-side through every API, service, scheduler, storage query, payload request, UUID resolution, export, archive and restore. A client-supplied project or UUID is not authorization.
7. A run's exact resolved configuration, input bindings, model versions, selection and execution history are durable; changes to mutable presets or profile pointers cannot change past run meaning.
8. Durable operations acknowledge acceptance separately from completion; results are committed and validated before reported successful. Cancellation, retries, worker leases, and restart recovery must be safe and idempotent.
9. Normal browsing and planning rely on indexed metadata and transactionally maintained state rather than rescanning all frame and ROI records. Reconciliation is a repair and audit mechanism, not a normal query strategy.
10. No implicit destruction of committed scientific history. Project archiving and physical payload cleanup must be explicit, validated, recoverable and reference-aware. Administrative deletion is a separate privileged operation, with audit, dependency checks and explicit confirmation. Do not implement a default historical-retention TTL.
11. No scientific data are silently coerced: missing is not zero; approximate counts are marked; physical units/calibration, coordinate transforms and timestamps are explicit; distinguish measured, inferred, human and machine-generated information.

---

## 3. Logical domain model and identities

Use strongly typed relational domain tables, not an EAV database or a universal JSONB record table. JSON/JSONB is appropriate for versioned configurations, extensible metadata and canonical filter specifications, not for fields requiring referential integrity, frequent joins or indexes.

Names in this section are conceptual and may map to existing tables or additive migrations. Choose physical types and constraints after reviewing current schema and realistic cardinalities.

| Entity | Role and cardinality |
| --- | --- |
| Project | Authorization and operational isolation boundary. Contains source data, observations, processing profiles, datasets, vocabulary references and runs. |
| Acquisition run | Instrument/deployment/source context; existing run identifier is retained. One run may contain many assets. |
| Asset | Registered immutable source object (video, image sequence, interchange or other supported input). Stable UUID, checksum, source metadata, collection membership and acquisition reference. |
| Collection | Project-local organizational tag for source assets and/or an explicit ROI working set. ROI membership changes preserve scientific identity. |
| Processing run | Immutable submitted execution intent and history; may target many assets from several acquisition runs in one project. |
| Run target | Frozen asset membership and, where needed, upstream generation bindings and per-asset overrides for a run. |
| Stage execution | Work for one target and stage, including resolved parameters, dependency bindings, state and attempts. |
| Generation | A coherent, identifiable set of products for a stage/asset or explicitly declared broader scope. |
| Generation input | Directed dependency edge to exact upstream generations, source identities, model artifacts or scientific inputs; records dependency role. |
| Job / work unit | Durable, retryable scheduler unit with lease, resource requirements, progress and events. Not a scientific product ID. |
| Frame | Immutable frame identity for a specific extraction generation; source index/time alone is not a global key. |
| ROI / observation | Immutable scientific record with origin, generation, geometry, payload refs, capture context, and optional parent frame. |
| Product relation | Explicit typed lineage/correspondence, including split, merge, derived-from, revision-of; no inferred successor without evidence. |
| Model artifact / evidence | Immutable identity and fingerprint of a model and its generated prediction/embedding/other evidence, linked to exact observation revision. An immutable project-local model artifact is one ML source across inference executions; runs retain execution provenance. |
| Annotation / review | Human-authored assertion and revision chain, reviewed observation ID, author, timestamps, vocabulary/concept, review status and rationale. |
| Dataset / dataset revision | Saved dynamic query or frozen membership; frozen revision pins scientific inputs and selected assertion/evidence revisions. |
| Processing preset / revision | Editable named preset with immutable versioned parameter snapshots. |
| Processing profile / revision | Named preferred representation; maps each asset to a coherent selection of compatible generations; changes auditable. |
| Analysis run / artifact | Immutable or revisioned analytical output with frozen inputs, transformations, configuration, seed and provenance. |
| Export / archive | Immutable manifest plus artifact(s), checksums, selection and provenance; operational state changes separately. |

### 3.1 Identity and lineage rules

- Keep current acquisition `run_id` semantics and expose it as `acquisition_run_id` in the new contract. Introduce `processing_run_id` distinctly. Do not repurpose existing values.
- For a generated product, keep its exact UUID and its producing generation. A new result from an alternative processing run has a different UUID, even if it has the same coordinates. Identical binary content may share a payload reference without conflating scientific identities.
- A stable observation-family ID may be useful for explicit manual revisions or demonstrated correspondence. Do not assume ROIs across segmentation branches are the same organism. Model many-to-many relations with correspondence confidence/method if needed. Human annotations reference the original specific product/revision, not an ambiguous family.
- Preserve exact parent-child relationships: source asset -> extraction generation/frame -> preprocessing and segmentation products -> refinement products -> model evidence. Handle stages that split/merge products or generate no ROIs. Preserve precise frame capture timestamps and references to telemetry rather than confusing capture and processing time.
- A generation's input graph must be acyclic and project-consistent. Validate compatibility before activation or reuse; downstream references point to exact upstream generations, not a mutable preferred pointer.
- Generation scope should normally be asset + stage. Some operations (e.g. a cross-asset UMAP, taxonomy mapping, or aggregate) naturally have multi-asset scope and should use explicit analysis/dataset generations rather than forcing them into an asset-stage key.

### 3.2 Generation model

A minimal conceptual generation record includes:

```text
generations:
  id, project_id, scope_kind, asset_id (nullable for other scopes), product_type,
  stage_key, producing_processing_run_id, stage_execution_id,
  resolved_config_hash, implementation_version, execution_fingerprint,
  execution_status, expected_unit_count, committed_unit_count,
  created_at, completed_at, validation_summary

generation_inputs:
  generation_id, input_kind, input_id, dependency_role, input_fingerprint
```

Implement concrete foreign keys or validated typed references, not unconstrained polymorphic IDs. Separate execution status from storage availability and scientific designation. A completed experimental generation is a valid scientific result; it is not inherently stale, invalid or inferior. Distinguish deprecated products (known issue) from simply unpreferred ones.

Fingerprints must be computed from canonical, versioned serialization of effective scientific settings, actual implementation versions, relevant model artifact digests, input generation IDs or source checksums, and relevant calibration/context revisions. Include seeds where applicable. Do not include priority, user-facing name, timestamps or operational scheduling fields unless they affect scientific output. Record the resolved configuration itself, not just its digest. Use fingerprint equality for reuse eligibility, not as proof that nondeterministic outputs are bitwise identical. A forced experiment can produce a new generation with the same fingerprint.

### 3.3 Preferred processing profiles

Provide a default project profile (e.g. `Production`) and named alternate profiles. A profile revision identifies the generation choices for assets. A profile must not combine incompatible branches: if refinement is replaced, downstream evidence inherited from a different refinement cannot be represented as current in that profile. Promote a coherent set of products atomically at least at the asset level, using a profile revision/CAS or equivalent transaction to guard concurrent updates.

A profile pointer is a convenience for ordinary use, not ownership of the underlying products. Completed generations outside the selected profile remain fully searchable. Keep the previous profile mapping if replacement fails. A partially successful multi-asset run can activate completed assets according to policy; make partial completion explicit and ensure analyses/exports can freeze the profile membership at a particular boundary.

The UI/API must distinguish:

- **Generated by run X:** outputs actually created by that run.
- **Targets of run X:** assets targeted, including work that was reused or skipped.
- **Result as of run X:** exact output generation mapping recorded for that execution, including reused inputs; never resolve through a subsequently changed preferred profile.

Use a stable human-readable processing-run key/name in addition to the permanent UUID if useful. UUIDs, not display names, are authoritative.

---

## 4. Declarative processing lifecycle

### 4.1 Pipeline graph and stages

Start with a backend-owned, versioned graph of supported stages. Derive actual dependencies from existing capabilities, not a hardcoded UI-only sequence. The ordinary pipeline is approximately:

```text
Register immutable source asset
  -> Extract/import frames (+ correction fields where possible)
  -> Preprocess / correct frames
  -> Segment (candidate ROI detection)
  -> Refine ROIs / continuity where applicable
  -> Optional classification, embeddings, and other production evidence
```

Some current paths combine preprocessing and segmentation; some sources already contain imported products; background/profile generation can occur during decoding; some stages use original rather than preprocessed frames. Model these as explicit dependencies/capabilities, reusable intermediate products and intentional skip/alternative paths, not exceptions inferred by the UI. Classification and embeddings are optional terminal production stages; on-demand inference from Review can use the same services and provenance with an appropriate execution context, without a separate write path. Analysis such as UMAP/clustering is normally a review workload and not a required production stage.

The user chooses all relevant settings and the desired outcome in one Build Run workflow. The backend validates options, resolves defaults, binds inputs, and manages scheduling. The UI does not submit a sequence of independent processing requests or determine dependency satisfaction.

### 4.2 Processing run submission

A run specification should include:

```json
{
  "request_id": "client-generated-uuid",
  "name": "DPI refinement experiment",
  "selection_id": "frozen-asset-selection-uuid",
  "pipeline_version": "versioned-definition",
  "preset_revision_id": "uuid-or-null",
  "stage_overrides": {"roi_refinement": {"method": "example-method"}},
  "start_stage": "roi_refinement",
  "target_stage": "classify",
  "policy": "experiment",
  "input_profile_revision_id": "uuid",
  "output_profile_id": null,
  "priority": "normal",
  "failure_policy": "continue_other_assets"
}
```

This is illustrative, not a frozen wire schema. Use validated stage-specific option models and capability discovery. Ensure unambiguous semantics for absent vs disabled stages, invalid presets, unsupported methods, missing prerequisites, output profile, and per-asset overrides. The server is authoritative for resolved settings, exact model versions, target selection and cost estimates.

A preview must show matched asset count, reuse vs new work per stage, dependencies, storage implications, conflicts, potential annotation effects, unavailable inputs and estimates. A preview is not a reservation; execution revalidates authorization, input revisions, resource/conflict state, and selection boundary. If preview assumptions have changed, require explicit reconfirmation or clearly report the revised plan before mutating preferred state. For expensive planning, return a durable planning operation immediately and checkpoint incremental planning.

Submission should be idempotent per project and request ID. Same request ID plus same canonical body returns the same operation; same ID plus different body returns a conflict. A lost HTTP response or refresh must not duplicate work. Store exact resolved target membership in a scalable server-side representation, not an unbounded browser array or a query re-evaluated against drifting data later.

### 4.3 Run policies

| Policy | Meaning |
| --- | --- |
| `complete` | Produce missing or incomplete required products using compatible inputs and effective settings. If existing products differ from the requested configuration, do not silently treat them as compatible or overwrite the profile; surface the mismatch and either explicitly resolve/refresh or use the already-bound configuration according to the validated plan. |
| `refresh` | Reuse compatible completed generations and regenerate stages whose effective settings or input dependencies differ. |
| `reprocess` | Force a new generation from the selected stage onward, reusing explicitly bound compatible upstream generations. |
| `experiment` | Create alternative output generation(s) from a chosen start stage/configuration without modifying the preferred profile. Permit forced reruns of identical fingerprints. |
| `retry` | Resume an existing failed/interrupted execution using its original frozen inputs and resolved settings. Do not silently create a different run. |

For normal production runs, profile promotion occurs only after the target's required products are complete and validated. For experiments, promotion is an explicit separate action. Do not physically delete prior generations. A user can later compare or select them or explicitly archive their project.

### 4.4 Scheduler and durable execution

The owner-approved [generalized worker and codec policy](docs/v2/decisions/0003-generalized-worker-and-codec-policy.md)
sets the migration direction: versioned recipes can execute several scientific
stages within one bounded worker unit, preserving durable stage records while
passing intermediates in memory. JPG is the default for frames and ROIs,
Zstandard for binary masks; users may choose PNG image storage. JPG processing
equivalence is an explicit application assumption, not bitwise equality.
Refinement must use shared codec support and honor resolved storage settings.

Extend the existing processing submission/series and durable job machinery. First audit how it currently selects units, claims jobs, advances series, writes outputs, records progress and reconciles interrupted work. Preserve proven batching, lease recovery, idempotency and incremental planning behavior.

- Advance each asset as its prerequisites complete; do not wait for a global stage barrier unless the scientific operation genuinely requires one. For very large assets, allow existing page/batch execution internally while maintaining a coherent generation boundary. Do not create millions of jobs at once merely to model every ROI.
- Persist runs, frozen targets, stage executions, generation identifiers, unit checkpoints, exact input bindings, output references and progress before execution. Use stable work-unit identities and uniqueness constraints to prevent duplicated commits from retries or lease expiry.
- Plan batches by memory/input size and compute profile. Preserve existing incremental, fair dispatch, backpressure, and resource-aware behavior. Prefer bounded active work over eager full expansion. Job payloads carry exact generation and input references, not a mutable preferred query.
- Durable state transitions should distinguish accepted/planning, blocked, queued, running, paused, succeeded, partially succeeded, failed, cancelled. Use explicit allowed transitions, transactions and lease/fencing checks. Record failure reason and attempt history. Map legacy statuses without losing information. A stage can legitimately succeed with zero detections.
- Separate expected work, processed work, committed work and validation. Unknown denominator is not zero or 100%. Progress must be monotonic where meaningful; estimates and uncertainty are marked.
- Commit output metadata and stage counters consistently. Payload stores are external to PostgreSQL transactions: use staging/content hashes, verify writes before publishing metadata, make reconciliation safe for orphaned staged payloads and interrupted commits. Never publish a record referring to a missing blob. If workers race, fencing/uniqueness rules must prevent obsolete workers from publishing or activating a generation.
- A new run may create alternative generations concurrently with an existing run if resources and write conflicts permit. Prevent concurrent incompatible updates to the same preferred profile/asset; use explicit conflict handling and revision checks rather than accidental last-write-wins. Legacy mutating operations must pass through these guards too.
- Pause prevents new work and defines treatment of leased/running work; cancel prevents new work and records what was committed, with a clear policy for incomplete staged outputs. Retry uses original configuration and inputs; already committed units are not duplicated. Do not expose incomplete generations as normal preferred results. Retain committed partial products/history with clear incomplete status and explicit scope; abandoned uncommitted scratch data may be cleaned up safely.
- Provide recovery/reconciliation for lost leases, interrupted planning, missing counters, completed units awaiting advancement and profile activation. The system must survive API/worker restarts and repeated requests.

### 4.5 Authoritative asset-stage state

Maintain normalized, indexed state for each project/asset/profile/stage (or separate generation/execution state with a small profile projection). A single `active_generation_id` on an asset is insufficient for multiple profiles and concurrent runs. Keep run-specific execution state independently from preferred mappings.

A conceptual projection:

```text
asset_stage_summary:
  project_id, asset_id, profile_id, stage_key,
  preferred_generation_id, latest_execution_id, desired_config_hash,
  preferred_product_status, execution_status,
  expected_units, committed_units, failed_units,
  updated_at, revision
```

Define one authoritative ownership path for transitions and avoid contradictory duplicate sources of truth. Prefer transactional summary updates from the durable stage/work-unit commit path, with a documented rebuild/audit command. An asset with a valid preferred generation and a replacement running must display both facts. Provide efficient list/summary/facet endpoints; do not repeatedly query raw frames/detections or recalculate full counts on routine browsing.

Index project + asset + stage/profile, processing run and generation IDs, state, timestamps and common query filters. Benchmark write amplification and update contention; use batch/checkpoint updates where appropriate while preserving correctness and explicit freshness. Keep the small asset summary distinct from per-frame/ROI historical details.

### 4.6 Workload classes and scheduling

Retain a common durable scheduler with workload profiles. Separate `production`, `inference`, `analysis`, `interactive` and `io` classes, capability requirements, priority and resource/concurrency budgets. Inference remains under Oracle Builder's model/runtime boundary. Introduce practical CPU, memory, I/O and concurrency controls only to the extent they can be enforced; estimates must not be presented as guarantees.

Reserve some interactive capacity or use a dedicated bounded worker pool so overnight processing cannot monopolize the system. Make previews cancellable, bounded and ephemeral; any operation that writes durable scientific records is audited and durable. Provide configuration and status visibility for these pools. Avoid indefinite starvation and honor worker capability matching, lease safety and project isolation.

---
## 5. Unified observations, annotations, Registry and datasets

### 5.1 Single operational model

Review mode replaces the separate legacy Registry and curation interfaces. PostgreSQL must own all operational observation, annotation, review, taxonomy, evidence and dataset membership records. SkerryKV or the configured payload adapter owns large image/mask/embedding payloads as appropriate. SQLite is an explicit import/export boundary, not an alternate live authority. Inspect the current Registry storage implementation before choosing migrations; do not assume every current workspace is already in PostgreSQL.

- Support observations originating from Pelagia-generated frames/ROIs and observations imported from external datasets with no local source frame or acquisition asset. Represent absent lineage honestly; do not fabricate fake source assets or timestamps.
- Map legacy fields and preserve original record IDs when possible, external identifiers, source archive identity/checksum, label vocabulary, geometry, descriptors, masks, model evidence, review history and membership. Detect duplicate IDs and content; distinguish exact duplicate, compatible merge and conflict. Never silently overwrite divergent scientific records.
- Import through a validated, durable operation with preview, explicit duplicate policy, transaction/checkpoint behavior, resumability, and an import report. Retain source artifact provenance. Large archives must not be loaded into memory wholesale. Validate untrusted archive paths, schema, sizes, content and payload integrity.
- Maintain a single annotation/review service across imported and locally generated observations. Use explicit annotation revision identities and actor/timestamp, reviewed product revision, vocabulary/concept, assertion type, source, confidence where meaningful and audit history. Support bulk annotation, review, corrections, undo as a new revision, and conflict checks for concurrent edits. Define taxonomy/concept IDs separately from mutable display labels. Preserve non-taxonomic descriptor tags and controlled vocabularies where supported today.
- Preserve human annotations on their exact reviewed observation even after reprocessing. A classification rerun must not alter human assertions. When a geometry revision is explicitly related, offer a reviewed transfer or a flagged inherited assertion with provenance; split/merge and independent segmentation outputs require explicit reconciliation. Automated correspondence is evidence, not verification.
- Manual mask/geometry correction creates a new immutable product revision; record the actor and derivation, recompute dependent measurements as appropriate, and mark evidence requiring recalculation. Never replace an original mask or silently attach measurements to a different geometry.
- Keep model predictions, embeddings, human assertions, and analytical clusters distinct. Evidence may support multiple competing models/artifacts; retain exact model versions. A user can explicitly accept a prediction as a new human assertion. Do not treat cluster assignments as taxonomy.

### 5.2 Collections, datasets and revisions

Review exposes each durable successful, attested ROI evidence packet even if
the parent inference run remains incomplete. Retain the real parent status;
never promote a generation or declare a run complete merely to expose evidence.
Project finalization keeps its separate readiness and sealed-input rules.

Project-specific descriptor terms coexist with published vocabulary concepts
in an operational `local` term bank. Published revisions remain immutable.
Typed names resolve uniquely within scope before creating a term; explicit
suggestions retain their concept IDs. Add/create/assign is one project-scoped,
compare-and-swap transaction, and conflicted writes create no stray terms.

Register the full fingerprint-pinned class catalog of each model used by a
project, including unpredicted classes, once at model/job preparation. Reuse
exact-name project labels while retaining model class indices, IDs and concept
identities. Do not turn synthetic cluster IDs into labels, overwrite human
assertions or mutate published vocabularies. Missing catalogs remain absent;
never infer the complete class catalog from observed predictions. Persist a
canonical catalog digest and reject drift for an immutable model identity.

Project Freeze materializes two analysis products per immutable model source:
a 32-D PCA projection (bundled Oracle basis preferred, otherwise a configurable
seeded sample fit) and an ID-only Euclidean neighbor graph over that projection.
Pin latest completed evidence per ROI across runs in the sealed cohort, together
with source contracts and effective configuration. Persist checksummed batches,
not one SQL row per graph edge. Preserve historical products on thaw and reuse
an already-published projection when retrying its graph. See
[project postprocessing](docs/v2/project-postprocessing.md) for numerical,
storage, sampling and approximation contracts. Selection snapshots remain
internal inputs to bulk operations and exports; they have no manual UI lifecycle.

Collections organize source assets and explicit ROI working sets within a project. Source-asset tags and ROI memberships are independent; copying or moving membership does not duplicate an observation. Support empty collections and create-on-assignment autocomplete/chips. Datasets organize selected scientific observations (or supported other entities) for review, training, publication, or export; they can span several source collections/acquisition runs within the project. Do not enable cross-project membership by default; it requires a deliberate authorization and lineage design.

Direct Oracle Builder ROI imports enter Review as a collection without fabricated source frames or calibration. Preserve missing masks as unavailable by default; any threshold derivation is explicit, version-pinned and recorded as a new product. Training SQLite exports use frozen populations and a versioned preservation extension for metadata and payload roundtrips, with project-local identity remapping. See [ROI collections and exchange](docs/v2/roi-collections.md).

Support dynamic datasets (saved typed query) and frozen dataset revisions (exact membership and relevant observation, annotation, evidence, taxonomy revisions). Freeze on training/publication/distribution. A frozen revision must remain reproducible when preferences, profile pointers, labels or live queries change. Membership operations are atomic or durable with a consistent boundary, provenance and conflict handling. Reuse shared selection services for preview/transfer. A historical dataset revision must remain accessible after a newer one is created. Record source-import mappings for legacy Registry workspaces and ensure one authoritative write path; legacy routes must adapt to the same service instead of editing parallel copies.

---

## 6. Scientific query, selection and analytical contracts

### 6.1 Query specification

Use a shared, typed, serializable query specification and backend query services across modes, renderers, processing selection, annotation, datasets, analysis, export, and future Pelagia Inquiry/MCP. This does not require a single universal SQL endpoint: entity-specific query schemas and optimized implementations can share common primitives. Never accept arbitrary SQL or unrestricted field names from a client.

Example (illustrative):

```json
{
  "entity": "roi",
  "filters": {
    "collection_ids": ["uuid"],
    "processing_run_ids": ["uuid"],
    "depth_m": {"min": 50, "max": 100},
    "review_state": ["verified"]
  },
  "sort": [{"field": "captured_at", "direction": "asc"}],
  "scope": {"kind": "profile", "profile_id": "uuid"}
}
```

Project scope is determined and checked by the server. Define explicit types and validation for ranges, null inclusion, time zones, units, taxonomic hierarchy, annotation/evidence source, generation scope, and boolean combinations. Expose allowed filters, sortable fields, available units and renderable variables as capabilities. A scope of `all_generations` requires conspicuous double-counting warnings and explicit confirmation for scientific aggregations that combine alternative branches. Default queries use one coherent preferred profile. Distinguish generated-by-run from result-as-of-run (Section 3).

Use cursor/keyset pagination with deterministic tie-breaker IDs for large lists; cursors must be tied to query scope, sorting and revision semantics. Offset pagination can remain in the legacy API. Return compact list projections, lazy details, batched summaries, facets, bounded exact/estimated counts and coverage metadata. Never issue N+1 detail queries just to render a gallery. Large exact counts/aggregates may be asynchronous or deferred; do not substitute zero for unknown. Distinguish live browsing from reproducible operations.

### 6.2 Focus, selection, basket and frozen membership

In user-facing v2 controls, **Freeze/Thaw** denotes the project-wide scientific-data lifecycle only. A user freezes the project after initial imagery processing is complete. Review filters, selected ROIs and collection scope never restrict a project freeze. Durable ROI membership captures remain reproducible selection snapshots; call them **saved selections** or **selection snapshots**, without implying a project lock. Preserve existing API/type identities and exact membership/revision semantics.

Project-freeze ML readiness requires no evidence in the frozen Production/imported ROI population, or completed evidence from one immutable model covering every ROI in that population. Runs of the same model contribute together; historical other-model evidence remains available. Partial or disjoint model coverage cannot qualify. Recheck under the lifecycle lock at submission and snapshot capture.

- Focus = one primary entity shown in the inspector. Selection = explicit or query-based current working selection. Basket = persistent project-scoped set prepared for a later operation. These are distinct concepts, not three independent data sources.
- Selection supports individual IDs, multi-select, ranges, all matching current filters, explicit exclusions, and clearing. Selection across pages must not be limited to loaded rows. Do not materialize millions of UUIDs in client memory.
- For production operations, freeze exact asset membership and input bindings on submission. For bulk annotation, dataset revisions and exports, freeze observation membership plus appropriate scientific/annotation/evidence revisions. A high-water mark alone is insufficient if editable fields can change the meaning of a predicate; use materialized membership, consistent snapshot/version semantics or another demonstrated equivalent. Server-side frozen selection resources have owner/project scope, lifecycle, count, creation boundary and optional expiry only for temporary selections (not the durable references of submitted runs/products). Recheck current permissions and existence at execution time; never silently substitute newer records.
- Collections and acquisition runs in the Process basket resolve to deduplicated asset targets. A query-based selection should be understandable as a query and count, not a misleading filmstrip of all items. Show previews and inclusion/exclusion counts. On project change, clear or securely save/restore project-specific baskets; never leak them to a different server/user/project.
- Saved live queries and filters can be named. Persist UI preferences separately from scientific specifications. Avoid exposing credentials or sensitive metadata in URLs. Shareable links may use saved query IDs or safe serialized filter parameters.

### 6.3 Analysis and aggregation

Define backend-owned analytical services for histograms, profiles, time series, categorical/taxonomic summaries, coverage, scatter sampling/density aggregation, feature-space analysis and export transforms. Review plots, exports and future Inquiry adapters must share calculation semantics. Keep aggregations scientifically explicit: bin boundaries (including inclusive/exclusive conventions), units, missing values, time basis/time zone, calibration, normalization/denominator, sampling effort, source revisions and evidence/annotation selection. ROI count is not automatically organism abundance or concentration; require appropriate sampling volume and effort metadata before reporting calibrated abundance.

Use bounded interactive queries for previews and large durable analysis jobs for expensive computation. For scatter/brush selection, distinguish displayed sample/density bins from underlying observations. A brush can translate into a server-side predicate or frozen membership; never imply a downsampled display contains every observation. Store seeds, algorithms, parameters and input membership for stochastic or derived analyses. Expose query/analysis provenance and allow export of plotted data where appropriate.

### 6.4 Operational equivalence of similarity evidence

Operationally indistinguishable similarity scores are ties. Numerical noise at
the approximately 1e-6 scale observed in batched/scalar reference search must not
become meaningful neighbor rank, class support, support margin or an annotation
warning. Preserving an old floating-point ordering is not an acceptance goal.
Retain raw scores for provenance, while versioning an explicit operational
resolution and tie policy for evidence calculations and interpretation.

Tie handling must include the top-k boundary: do not select an arbitrary subset
of equally useful neighbors and give it full votes. Aggregate the complete
boundary tie cohort with normalized/fractional contribution, or another explicit
policy that treats all cohort members equally. Bounded deterministic UUID order
may select display examples, but must not decide label support. Aggregate large
tie cohorts in bounded reference blocks rather than retaining every ROI payload.

Prototype comparisons must represent operationally tied classes as ambiguous;
do not invent a confident winner or disagreement from insignificant score gaps.
UI rounding alone is insufficient. Query filters, sorting, batch actions and
exports must use the same versioned interpretation. Existing committed evidence
remains inspectable under its original policy; changed semantics produce new
versioned evidence, not silent historical rewrites. Preserve v1 behavior until
its explicit retirement.

Acceptance must cover mixed-label cutoff ties, large duplicate/tie cohorts,
self-exclusion, reference-order and batch/block-size changes, numerical
perturbations within the declared operational resolution, prototype ambiguity,
and downstream display/filter behavior. The scalar compatibility fallback from
the December 4 benchmark is transitional; it does not implement this policy.

---

## 7. Web application: one persistent workspace

### 7.1 Layout and navigation

Build a SvelteKit application using Svelte 5 and TypeScript. Preserve the established browser-to-HTTP boundary. Use an addressable, persistent shell with project-scoped routes (illustrative `/projects/:project/import`, `/process`, `/explorer`, `/review`, `/export` within that project layout). Changing modes or renderer must not recreate the connection/session or duplicate the cache. Do not replace routing with one monolithic Svelte component. Modal/workbench routes may have meaningful URLs and browser-back behavior without destroying the underlying workspace.

The layout must be consistent across modes where practical:

```text
+--------------------------------------------------------------------------+
| Pelagia | Import | Process | Review | Export | Project | User             |
+----------------+-----------------------------------------+---------------+
| Entity type    | Main workspace                           | Inspector     |
| Filters        | Gallery / Table / Filmstrip / Plot / Tree | Focus/details |
| Sort / options |                                         | Collapsible   |
| Saved views    |                                         |               |
|                +-----------------------------------------+               |
|                | Contextual lower pane / basket / preview |               |
| System status  |                                         |               |
+----------------+-----------------------------------------+---------------+
```

- Header: brand/home, four mode selectors, project dropdown with a Project configuration icon, account/settings menu. Project configuration is a scoped modal for vocabulary revisions, the collection catalog and effective storage codec policy. Everyone with project read access can inspect these settings; vocabulary/codec changes require the server’s project-management permission and collection creation requires project write permission. Bulk collection assignment/copy/move remains contextual to Review selection tools. Connection switching and administration accessible without creating another primary scientific mode.
- Left sidebar: flat Review task tabs, active filter chips and reset; do not nest the primary Review controls in accordions. Bottom: compact system status. Theme (light/dark/system), image inversion and Small/Medium/Large text size are available only in account Preferences. Status indicates disconnected/degraded/ready/busy/error with separate worker/queue details available; busy is not itself an error. Open a system status panel/workbench for jobs, workers, storage, logs and operations.
- Center: primary renderer with reusable toolbar, count/estimate, selection and renderer controls. Tables use server-backed sortable headers and persistent column visibility/order settings; non-table renderers use a compact Order control and supported Random/Shuffle action. Virtualize large results. Use stable IDs and consistent visual selection/focus states.
- Lower pane: mode-specific basket/filmstrip, options or preview; hide/collapse when not useful. In Process, the persistent basket lists selected targets and counts with Build Run action. Make clear when it is a proposed selection, not a running job queue.
- Right inspector: collapsible, resizable, lazy detail loading for focused record, or summary for multiple selected records. Show source metadata, lineage, run/generation identifiers, availability, relevant metrics, evidence and annotations; provide copyable UUID and links to related records. Don't issue heavyweight inspector requests when closed.
- Panels must be keyboard accessible, use visible focus, handle tablet/laptop/narrow layouts, allow resizing where valuable, and persist safe preferences. On small viewports, use drawers or full-screen tools rather than squeezing all panes into unusable widths.
- Theme and invert are presentation preferences; inversion must not change source images, scientific measurements, processing parameters or exported imagery unless explicitly specified as a scientific transform. Keep physical scale bars honest; uncalibrated images use pixel units. Preserve exact image coordinates through zoom, resize and masks.

### 7.2 Frontend component and module architecture

Organize by capability and feature, not global piles of workflow components and helpers:

```text
apps/web/src/
  routes/                       # thin addressable route composition
  lib/
    core/
      connection/               # server directory, login, auth lifecycle
      workspace/                # active project, profile, baskets, permissions
      query/                    # shared query cache/keys and invalidation
      preferences/              # theme, invert, layout
      events/                   # system/processing notifications
    ui/
      primitives/               # controls, popovers, dialogs, accessibility
      layout/                   # persistent shell, panel splitter, drawers
      renderers/                # reusable table, gallery, hierarchy, filmstrip
      inspectors/               # composable entity details
      plots/                    # common plotting and selection primitives
    imaging/
      canvas/                   # viewer, zoom/pan, calibration, overlay editing
      geometry/                 # coordinate transforms, masks, measurements
      thumbnails/
    features/
      import/
      process/
      explorer/
      review/
      export/
      presets/
      system/
      datasets/
      analysis/
```

Each feature owns feature-specific orchestration, state and tests. Share UI primitives and data services only where genuinely reusable. Maintain one framework-independent typed HTTP transport package; generated contract types should not depend on UI state. Keep application/domain transformations out of presentational components. Avoid both oversized feature modules and dozens of trivial abstractions with no reuse.

Port proven legacy code selectively: image geometry/rendering, processing preset translations (including TOML compatibility), queue/session isolation and idempotency behavior, exact before/after ROI refinement comparison, Registry import/export behavior, and regression tests. Do not copy the old global page structure/CSS wholesale. Review current `src/lib/api/client.ts`, `types.ts`, `stores/session.ts`, `stores/queueStatus.ts`, Registry and processing utilities before porting. Preserve known bug fixes and scientific semantics.

### 7.3 Modes and interactions

#### Import

Entity categories: source assets, telemetry sources, imported datasets; allow organization into acquisition runs and collections. Main area offers tile/list/hierarchy renderers where appropriate. Show import status, source availability, duplicates, metadata and source previews. Ingestion task wizard: choose source (server-side allowed roots, upload or supported interchange), discover/validate, preview duplicates and failures, organize acquisition context/collection/instrument, configure decoding/calibration/metadata, confirm. Separate registration from extraction/production; provide convenient combined action. Existing correction-field generation during decoding should be retained when efficient. For telemetry, preserve original/native-resolution observations, column mappings, units and temporal context. For SQLite/Registry data, use unified PostgreSQL import flow (Section 5).

#### Process

Categories: assets, collections, acquisition runs, processing runs. Projects remain header-scoped. Main area displays thumbnails, table or hierarchy; include compact asset-stage matrix, availability, relevant profile/generation status, latest run and errors. Filters include collection, acquisition/processing run, instrument, capture period, asset kind, processing state and profile. Allow group selection, deduplication and all-matching frozen asset sets. Focus and selection are distinct; selection can be added to or removed from the lower basket. Basket persists across filter/renderer changes within project, with selected target count, estimated work and clear/remove controls.

**Build Run** opens a task wizard with preset revision, target stages, start stage where relevant, stage options, run policy, input/output profile, priority, failure policy, and a server-computed preview. Show reuse/regeneration, blockers, annotations/history effects and cost estimates, then submit one idempotent request. The backend creates the durable plan, not the browser. Show accepted/planning/running/partial/terminal status and links to run details. Processing run inspection supports targeted assets, resolved settings, produced/reused generations, per-stage progress, failures, pause/resume/cancel/retry and explicit promotion of completed experiment outputs. Never confuse a proposed basket with actual scheduled work.

#### Explorer

A dedicated interactive scientific workbench with Develop, Compare and Overview presentations of one experiment state: configuration × stage/product × scientific input. Launch from Process/Presets and preserve existing work and return context; do not add a fifth header mode. Automatic preview scheduling is internal, without timing/enablement/pause controls in the workbench. Explore raw frames from supported registered assets without requiring prior extraction or processing. Resolve controls from the same complete parameter definitions and execute the same scientific functions as production, using bounded RAM artifacts and dependency-aware reuse. Keep selected diagnostic views and last-valid results while previews are pending, stale or failed; expensive sample evaluation is explicit and uses resource-aware durable jobs.

Explorer warns on declared preset scan/polarity compatibility mismatches instead of blocking experimentation; production application remains strict. Required numerical inputs and artifact bindings still fail explicitly when unavailable. Acquisition facts are unchanged.

Compare independent ROI populations before inferring correspondence. Preserve source coordinates, coverage, exact sample membership and support-input provenance; inferred correspondence is separate from recorded lineage and biological identity. Temporary previews, saved experiment definitions, retained scientific products, immutable preset revisions and submitted production runs have separate lifecycles and explicit actions. Use shared panes, viewers, galleries, plots and filmstrips rather than a second rendering system. Follow the detailed [Explorer goal](docs/v2/explorer-goal.md) and gated [implementation plan](docs/v2/explorer-implementation-plan.md); their target features are not evidence of current implementation or parity.

#### Review

One unified environment for exploring and interpreting observations, including former Curation and Registry functionality. Model entity type, renderer and tool as mostly independent dimensions, constrained by capabilities.

| Dimension | Examples |
| --- | --- |
| Entity | Assets, frames, ROIs/imported observations, datasets, telemetry, taxonomies or evidence where useful |
| Renderer | Annotation tiles/gallery, table/list, filmstrip, scientific plot, hierarchy/tree |
| Tool | Inspect, annotate, review, compare, analyze, group, edit geometry |

One query and selection context should feed alternative renderers. A renderer can request an appropriate projection/aggregation, not re-create project state. Preserve selection by UUID across renderer changes. Annotation gallery shows thumbnails, labels, evidence source/confidence, taxonomy and verification state without treating them as equivalent. Filmstrip supports ordered navigation. Plot supports axis/color/size/group selection, units, sampling/density indications, linked brushing and inspector, and selection transfer to annotation/export. Hierarchy supports meaningful taxonomic or source relationships; don't misrepresent many-to-many collections as strict trees.

Default to selected preferred profile. Offer specific named profiles, specific processing run (generated by vs result as of), generation, and explicitly all history. A direct UUID link opens an older record even if outside the default profile, with clear historical context and navigation to related records. Compare branches using common source frames or explicit correspondence: overlays, ROI counts, size distributions, classifications, overlap/geometry metrics, runtime/storage and agreement with human annotations. Do not invent one-to-one correspondence between branches. Offer comparison/export of the underlying data and assumptions. Review operations include labels, annotations, review decisions, dataset membership and revisions, taxonomy management, coverage checks, telemetry context, bins, clustering/UMAP and other analysis. Heavy tasks are durable analysis/inference jobs, not untracked browser computations.

#### Export

Use a consistent sequence **Selection -> Transformation -> Serialization -> Preview/Validate -> Submit**. Choose product type and scope (assets, ROI/frame metadata, telemetry, annotations, taxonomy, datasets, raw imagery, collection or project archive where applicable). Select live query then freeze exact inputs for the export. Select transformations appropriate to product (none, bins by size/time/depth/taxon, grouping, normalization, subsampling, stratified sampling, etc.). Select compatible format (SQLite/Registry SQLite, CSV, XLSX, Parquet, JSON, Interchange, project archive as implemented). Do not list unsupported combinations; expose capabilities and constraints, such as spreadsheet row limits. Explicitly distinguish tabular results from image/mask/metadata bundles. Show counts, size estimates, units, missing context, duplicates/alternative generation warnings and validation. Large exports are durable asynchronous jobs with progress, artifact metadata, downloads and checksums. Record exact input generation/annotation/taxonomy revisions, query and transforms, seeds, software/model provenance, serialization version and output hashes. A project archive is not a disaster-recovery backup (Section 9).

### 7.4 Modal and workbench system

Use compact dialogs for simple confirmations/edits; task wizards for ingestion, Build Run, presets and export configuration; full-screen or large resizable workbenches for detailed image/ROI inspection, comparison, zoom/pan, masks, measurements and geometry editing. Explorer is a contextual addressable workbench with a minimal Pelagia Explorer header, return to presets and account menu, without the project selector, mode navigation or bottom application status bar. Source access and saved experiments remain project-authorized; contextual inspection tools may open over it without replacing experiment state. A modal must retain underlying workspace context, keyboard focus, escape/cancel behavior and explicit unsaved changes handling. A heavy contextual workbench may use an addressable route rendered over the shell. Preview operations must be bounded, cancellable, isolated and must not mutate scientific products; saving an experiment definition does not publish products, saving a preset creates an immutable preset revision, and applying edits creates new product/annotation revisions as applicable. Ensure correct pixel coordinates, calibration and source identity. Keep exact before/after comparison behavior including merged ROI source candidates.

---

## 8. API v2 and connection management

### 8.1 Contract and namespaces

The new web app is not constrained to mimic the current API. Introduce explicit versioned routes in FastAPI, with a documented prefix convention: internal router prefix `/v2`, externally `/api/v2` behind the standard proxy. Respect existing configurable root path and CORS behavior. Preserve existing unversioned legacy endpoints; use shared domain services, not a second implementation. Use typed Pydantic request/response models, stable errors, explicit pagination, validation, version/capability discovery and operation statuses.

Suggested resource groups (adjust names for consistency, document deviations):

| Resource | Responsibility |
| --- | --- |
| `/v2/projects`, `/v2/auth` | Project/access/session lifecycle |
| `/v2/assets`, `/v2/collections`, `/v2/acquisition-runs` | Source records, summaries, organization |
| `/v2/processing-runs` | Preview, submit, inspect, control, history and promotion |
| `/v2/presets`, `/v2/profiles`, `/v2/generations` | Immutable revisions, preferred mappings and lineage |
| `/v2/observations`, `/v2/frames` | Scientific list/detail, image/mask and context |
| `/v2/resolve/{uuid}` | Authorized permanent identity resolution incl. historical/archive state |
| `/v2/annotations`, `/v2/evidence`, `/v2/taxonomies` | Unified assertions, reviews, models and vocabularies |
| `/v2/datasets`, `/v2/selections` | Live queries, frozen membership and dataset revisions |
| `/v2/query`, `/v2/analyses` | Typed scientific query/aggregations and durable analysis |
| `/v2/imports`, `/v2/exports` | Explicit data exchange and artifacts |
| `/v2/archives` | Preview, archive, verify, mount/catalog, restore, status |
| `/v2/system`, `/v2/events` | Capabilities, jobs/workers/resources, event notifications |

Example processing-run resources: `POST /processing-runs/preview`, `POST /processing-runs`, `GET /processing-runs/{id}`, `GET /processing-runs/{id}/targets`, `GET /processing-runs/{id}/generations`, `POST /processing-runs/{id}/actions/{action}`. Document exact method, request/response shapes, authorization, error semantics, idempotency and async lifecycle. Use optimistic revisions for editable metadata/profile changes; return explicit conflict errors. Avoid over-general resource controllers that obscure scientific rules.

Generate deterministic OpenAPI from the backend without requiring production data or secrets. Audit current route schema coverage; add missing typed response models incrementally. Generate TypeScript types with a pinned `openapi-typescript` or equivalent tool. Keep generated artifacts reproducible and CI-checked. A thin handwritten transport handles auth, binary payloads, image headers and geometry metadata, errors, cancellation, base paths, upload/download and durable job semantics. Use common domain helpers in backend. Do not hand-copy large collections of request/response interfaces when they can be generated. Preserve unknown fields where compatibility requires them; explicitly version breaking semantic changes including units, job state and identity semantics.

### 8.2 UUID resolution

Resolve entity IDs including superseded products and imported observations. An authorized result identifies entity type, project, origin/generation/processing run, availability, designation where meaningful, exact resource URL, and known typed lineage links. A preferred profile is not a filter on direct resolution. Cross-project or unauthorized resolution must not disclose existence. If legacy IDs collide across entity types, support typed resolution and document ambiguity rather than reassigning IDs. For archived records, return archive availability/location reference and permitted restore/mount operation, not a fabricated online record. See Section 9. Provide efficient indexed lookup; benchmark whether a global online directory or typed indexes plus archive catalogs is preferable.

### 8.3 Server directory and login

The web host maintains a server-side directory of approved Pelagia instances: stable directory ID, display name, normalized URL, optional description, enabled state, audit fields. It is not stored exclusively in a target Pelagia instance because it must be available before connection. Use a small durable host configuration/store, separate from scientific authority. Define administrator management and optional personal connections explicitly; don't permit anonymous callers to add globally trusted servers. Server names/URLs must be intentionally publishable if exposed on the login screen; do not expose private endpoints or account information unintentionally. Standard bundled deployment registers the same-origin `/api` backend by default. Users can choose an existing instance and authenticate with that instance, not the directory itself.

Show lightweight health/capability status with a bounded timeout, cached checks and explicit unavailable/unknown states. A server-side checker must allow only approved destinations and safely handle DNS/redirects, ports and private networks; never accept arbitrary client-provided URLs as an open proxy/SSRF primitive. For explicitly administrator-managed LAN servers, configure allowed endpoints intentionally. Support HTTP API endpoints on trusted VPN/LAN networks and prefer HTTPS outside them; enforce appropriate browser origin policies, and document remote server CORS/mixed-content limitations. Do not forward auth credentials between instances or store private credentials in the directory. The hosted schema-version-1 discovery document may advertise intentionally public demonstration credentials, applied only by an explicit user action on the selected endpoint; never persist them in personal-directory cookies or session storage. See [server directory configuration](docs/v2/ui/server-directory.md). Clear or isolate connection-specific sessions, events, caches and selections when switching servers or users. Use secure session storage appropriate to the chosen direct-browser/proxy architecture; avoid global SSR module state sharing between users. If using cookies/proxy, address CSRF and session isolation; if bearer tokens, address XSS exposure, expiry and logout. Preserve legacy connection behavior through its own client.

---

## 9. Storage, archival and restoration

### 9.1 Retention and storage tiers

Retain committed scientific records and generations indefinitely by default. Do not automatically purge superseded branches. Identical content may share content-addressed payloads, but record identities remain distinct. Separate physical representation/encoding/location from scientific content identity; storage reencoding must preserve scientific semantics and record provenance as applicable. Do not assume SkerryKV currently supports every proposed deduplication/tiering operation; verify actual capabilities and extend adapters safely. Physical reclamation is allowed only for unreachable staged/scratch data or explicitly authorized deletion/detachment after reference checks. Cross-project and cross-archive references must be accounted for; avoid making archive integrity depend on a mutable online blob without an explicit, verified dependency policy.

| Tier | Metadata | Payloads | User experience |
| --- | --- | --- | --- |
| Active | PostgreSQL indexed live project | Fast/readily accessible configured store | Normal read/write processing and review |
| Cold online | PostgreSQL remains searchable | Lower-cost accessible storage | Normal metadata queries; slower/lazy image retrieval |
| Archived/detached | Lightweight project/catalog record remains online | Verified local archive includes or explicitly binds all required payloads | Discover, inspect limited catalog, mount/restore before normal use |

Archival reduces operational database storage, indexes, backups and maintenance overhead. Do not claim inactive rows automatically slow every query. Benchmark at representative scale. Consider project-aware partitioning only if measured benefit justifies schema/index/foreign-key/migration complexity; do not require partition-per-project by default. A safe project purge/detach strategy may be batched; PostgreSQL space reclamation behavior and maintenance impact must be documented.

### 9.2 Pelagia Project Archive

Define a versioned, self-describing, verifiable project archive separate from Pelagia Interchange and Registry SQLite. An archive is a portable scientific project, not necessarily a full system disaster-recovery backup. Default archive destination is configured local/cold storage; allow other adapters later. Prefer a directory or sharded package with streaming writers, resumable transfers and atomic manifest publication; do not create a monolithic multi-terabyte ZIP or load all metadata into RAM.

Illustrative layout:

```text
project.pelagia/
  manifest.json                   # format/schema versions, project UUID, scope, created time
  checksums.sha256                # or versioned sharded integrity manifests
  catalog.sqlite                  # indexed project/UUID/catalog discovery
  metadata/                       # schema-versioned relational data, e.g. Parquet shards
    assets.parquet
    frames/
    observations/
    generations/
    annotations/
    evidence/
    ...
  payloads/                       # content-addressed files or verified portable shards
  configuration/                  # project-scoped presets/profiles/settings, no secrets
  provenance/                     # software/model refs, schema and archive history
```

Choose the physical metadata format after testing exact round-trip fidelity: UUIDs, timestamps, binary/array/numeric values, nullable fields, relationships, schema versions and constraints must be preserved. Parquet is a candidate, not a reason to introduce a heavy dependency without need; a typed SQLite/sharded representation or another robust format is acceptable with an ADR. Archive must preserve all project-owned source metadata and accessible source/product payloads required by its declared completeness policy, historical and incomplete committed generations, run history, annotations/reviews, evidence, dataset revisions, profiles, presets, lineage, relevant telemetry/context and export metadata. Record immutable software/model artifact identities; bundle artifacts when practical/authorized or explicitly report external requirements. Do not imply full computational reproducibility if dependencies or original sources are unavailable. Do not include password hashes, bearer tokens, connection secrets or unrelated projects; define how user/actor IDs and access policies map on restore without losing historical attribution.

Make the archive inspectable by independent tooling. Publish a verified SQLite
UUID catalog with every archive and retain a server-local, rebuildable lookup
index so exact UUID search works with the archive volume offline. PostgreSQL
owns project state, permissions, and archive registrations. Register and verify
the lookup coverage before detachment. Apply current project authorization to
every archive result. See [project lifecycle and UUID search](docs/v2/storage-and-archives.md#project-lifecycle-and-uuid-search).

The proposed [compact archive option](docs/v2/storage-and-archives.md#proposed-compact-detached-archives)
can substitute a verified reconstruction recipe for an eligible intermediate
payload. The archive retains its product identity and provenance. The initial
candidate is the flat-field-corrected frame. Compaction depends on the verified
archive and restore workflow below.

### 9.3 Archive state machine and safety

Implement a durable, resumable administrative operation with explicit states, progress, events, a dry run and storage estimates:

```text
online -> quiescing -> snapshotting -> writing -> verifying
       -> verified -> detaching -> archived
archived -> restoring -> validating -> online
```

- Quiesce project writes and block new jobs; resolve running/leased work and prevent stale workers from committing. Ensure the archive represents a consistent database/payload boundary. If a project cannot be safely quiesced or dependencies are missing, fail with a report and preserve online state. Record project revision and counts.
- Export metadata and payloads with streaming, bounded memory and safe paths. Copy/reference only permitted project resources; verify content hashes, lengths, schema and dependency closure. Persist checkpoint and manifest; temporary/incomplete archives are not eligible for detachment.
- Independently verify manifest, counts, referential integrity, identity mapping, payload presence and checksums, and restore compatibility. Require a successful test restore in an isolated environment before enabling destructive detach in production; document ongoing verification policy. The archive must be durably published to approved storage before online data are removed. A local archive is not automatically a backup; warn if it is the only copy and support a verified second copy policy before detach. Never delete the sole known valid copy to reclaim space.
- Detach only after explicit authorized confirmation of the verified archive, with a consistent checkpoint/revision recheck and dependency checks. Preserve online project catalog, archive locator, integrity/version/status, access policy and sufficient audit history. Remove detailed operational metadata and unneeded physical payloads safely; reference-aware cleanup must not remove blobs still required elsewhere. Handle interruption/resume without losing both copies; make failed intermediate states diagnosable. Archive creation and detach may be separate actions; creating an archive alone never implies deletion.
- Restore into staging/isolated scope, validate IDs and references, detect collisions and idempotent re-import, apply supported schema migrations, rebuild indexes/state projections, validate payloads and scientific records, then activate atomically or through a controlled finalization barrier. Preserve original IDs; if destination contains conflicting records, fail explicitly or require an approved conflict resolution policy, not silent UUID reassignment. Restore into another instance should be possible subject to permissions/dependencies and actor mapping. Do not overwrite unrelated existing projects.
- Maintain archive operation audit, integrity verification timestamps, available/offline state and restore history. Expose administrative archive/restore controls from project settings/system and show archived projects in project selection. A detached project cannot accept normal writes; catalog inspection is read-only. Restore job progress and errors remain visible.

Initial deliverable may implement and validate a non-destructive archive export plus restore before detach is enabled. Do not expose a working-looking detach action until the safety gates above are implemented and tested. Benchmark archive throughput, storage amplification, UUID resolution and restore fidelity. Support future cold-tier migration independently of archival.

---
## 10. Responsiveness, state ownership and operational visibility

### 10.1 Shared frontend data plane

Define state owners before implementing mode-specific screens. Use one connection-scoped session, one project-scoped workspace, one shared server-state cache and one event/status service. Keep local UI state local. Do not mirror backend resources in unrelated stores or have each renderer fetch the same records.

| State | Owner / lifetime |
| --- | --- |
| Auth, server identity, connection | Connection controller; clear on logout/switch |
| Project, preferred profile, permissions | Workspace controller; project/session scoped |
| Capabilities, entities, summaries, facets | Shared query cache, scoped to auth/server/project and query revision |
| Filters, sort, entity type, renderer | Mode/view state, safe URL or preference persistence |
| Focus and immediate selection | View/workspace controller, UUID based |
| Processing/export basket | Project-scoped workspace state, independently of filter |
| Theme, inversion, text size, panel layout | Preferences, persistent and non-scientific |
| Jobs, system status, resource changes | One connection-scoped event/status service |
| Dialog/wizard draft | Modal-local; explicit save/submit, cancel and reset |

Evaluate Svelte-compatible TanStack Query, Table and Virtual for caching/grids/virtualization, retain Konva where appropriate, and prototype ECharts or a suitable lightweight primary plotting library (uPlot if specialized time-series needs justify it). Pin versions after checking compatibility, bundle size, license, keyboard accessibility, maintenance and realistic benchmarks. Prefer one charting library and common plotting adapters; do not add overlapping libraries without a measured need. Avoid gratuitous state frameworks or heavy UI kits. Keep visual primitives accessible and consistent.

### 10.2 Caching and invalidation

- Use canonical typed query keys containing connection/server identity, authorization identity or cache epoch, project, scientific scope/profile revision, resource, projection, normalized filters, sorting and pagination. Never share a cache across users or projects. Use a separate session epoch on switching so late responses cannot re-populate a previous scope. Do not embed raw auth tokens in loggable keys.
- Deduplicate in-flight requests; cancel obsolete ones; prevent stale responses from overriding newer state. Cache list projections and focused details appropriately; reuse data when switching renderer. Prefer targeted invalidation from server mutation results/events rather than blanket global refetches. Use visibility-aware refresh and sensible staleness; display stale/error/unknown explicitly. Never allow stale authorization to grant access.
- Version immutable image/mask/thumbnail payload URLs or use content identities, with correct authorization, ETag/cache headers and bounded browser memory. Do not assume content-addressed URLs may be cached publicly. Lazy load thumbnails, cancel off-screen requests, prioritize visible/focused records, bound image decode/concurrency, revoke object URLs and use lower-resolution previews. Full-resolution imagery is loaded on demand.
- Virtualize tables and image grids, stable item keys and bounded overscan. Do not render a million nodes or fetch all rows for count/filter/plot. Avoid reflow on image load. Use projections, batches, server-side sorting/faceting, cursor pagination and aggregate endpoints. Inspect query plans and indexes for common filters.
- Measure rather than optimize blindly. Instrument request counts, duplicate requests, payload sizes, query latency, visible-frame performance, memory, and job responsiveness. Never expose credentials or sensitive payloads in diagnostics.

### 10.3 Events and polling

Introduce a multiplexed connection-scoped SSE stream (or demonstrably equivalent lightweight change notification mechanism) with authenticated/project-scoped subscriptions, event cursor/revision, bounded retention and reconnect/resync behavior. Events should identify changed resources/revisions, not broadcast entire scientific records. Handle multi-tab use, logout, switch, transport failure, backpressure and missed events. Native EventSource does not allow arbitrary bearer headers: choose an appropriate authenticated fetch-stream or secure same-origin session mechanism; never place long-lived credentials in URL query parameters. Keep visibility-aware polling as fallback, coalesced per scope. Preserve existing queue-store semantics: current state is authoritative, stale snapshots marked, request dedupe, immediate refresh after mutation, obsolete session responses ignored. Do not treat notifications as source of truth; reconcile via indexed snapshots when a cursor is lost.

### 10.4 Initial performance acceptance targets

Targets are engineering goals, not current measured results or unconditional latency guarantees. Define hardware, deployment topology, workload, dataset sizes, cache state, measurement procedure and percentiles in benchmark results. Measure cold and warm paths separately; report misses and bottlenecks.

| Operation | Initial target under representative LAN conditions |
| --- | --- |
| Switch cached mode/renderer | <100 ms to useful interactive view |
| Focus already-loaded record | <50 ms |
| Fetch and display typical inspector metadata | <300 ms |
| Typical indexed list/filter/facet query | <250 ms server-side (defer expensive exact counts) |
| Gallery scroll | Near 60 FPS on ordinary laptop with bounded memory |
| Run/status change propagation | <2 s with event stream and healthy connection |
| Durable submission acknowledgement | <500 ms; detailed planning may be async |

Create deterministic small integration fixtures and scalable synthetic or approved representative benchmark datasets, including multi-million ROI metadata, multiple generations per asset, telemetry, masks, evidence and annotations. Benchmark realistic query filters, plot aggregates, UUID lookup, profile navigation, archive round-trip and simultaneous production/interactive use. Establish an initial baseline before interpreting regressions. Use only authorized or synthetic data in public fixtures.

---

## 11. Security, scientific integrity and failure handling

Apply existing project roles/permissions and strengthen them where needed. Document the role matrix for read, review/annotate, process, profile promotion, exports, administration, archive/restore and destructive operations. Enforce it server-side on every data path, including background jobs and cached payload access. No cross-project inference from counts, error differences, UUID resolution, events or archive catalogs. Authorization changes must invalidate appropriate sessions/caches; choose and document policy for queued jobs after permission revocation.

Use validated input schemas, parameterized queries, path allowlists for server browsing/import/export, bounded uploads and decompression, safe archive extraction, typed errors and audited destructive actions. Treat external archives, metadata, model responses, image files and user-supplied settings as untrusted. Never log secrets or put them in archive manifests, source code or generated fixtures. Preserve explicit provenance, calibrated units, original capture context, source checksums and review identity; unknown metadata and inferred correspondence remain visible. Support cancellation and recoverable errors in both UI and backend. For destructive or expensive operations show affected scope, dependencies and consequences before confirmation. Production defaults must be conservative and reversible.

---

## 12. Database and API migration strategy

The backend evolves in place; the new UI is not a reason to reset a project or lose history. Review the current SQL migrations, indexes, data contracts and all writers (API, CLI, workers, registry, imports, maintenance) before altering scientific tables. Existing implementations may overwrite fields or enforce uniqueness on asset/frame/ROI indexes that are no longer appropriate with generations. Identify and replace those assumptions deliberately. Do not infer exact historic configurations that were never recorded.

1. **Baseline and inventory:** record current schema/version, existing tests and deployment behavior. Build a migration fixture representing the oldest supported current installation and realistic Registry workspaces. Enumerate all scientific write paths, legacy IDs, references, uniqueness constraints, mutable columns, current annotations and payload stores. Identify features that cannot be mapped losslessly yet.
2. **Additive schema:** introduce processing runs, generation/input relations, immutable revisions, run targets and profile mappings without dropping legacy fields/tables. Preserve old acquisition run IDs and every known scientific UUID. Backfill a coherent legacy/default generation mapping based on available evidence. Record `legacy_import` provenance, unknown settings/model versions and uncertain lineage explicitly. Do not fabricate historical generations or infer equivalence between independently created products. Existing history that was overwritten before v2 cannot be recovered by schema changes alone.
3. **Write-path migration:** transition services and workers to version-aware writes, exact generation bindings and safe promotion. Use one authoritative model. For temporary dual writes/compatibility projections, document ownership, transaction boundaries, consistency checks and removal criteria. Avoid indefinite independent stores. Validate v1 legacy routes against the new lifecycle; legacy stage actions must create/reuse generations without deleting old products. If an operation cannot be safely preserved exactly, adapt it with explicit compatibility behavior/error and document the limitation rather than allowing silent data loss.
4. **Unified review migration:** import/migrate legacy Registry records/workspaces and curation annotations, map labels/evidence/geometry and memberships, retain exact provenance and resolve conflicts explicitly. Verify counts, identity and payload integrity. Retain original SQLite artifacts as source/provenance where appropriate; do not routinely edit them. Switch legacy Registry writes to the shared operational model or block unsafe operations with documented migration path.
5. **Read cutover:** v2 reads through typed APIs, indexed projections and coherent preferred profile. Legacy read paths use compatibility views/adapters to show expected current/preferred products without exposing unintended duplicate branches. Direct historical ID resolution remains available. Ensure old CLI/system flows continue working.
6. **Deployment cutover:** v1 stays available separately until v2 passes parity, performance and recovery gates. Same backend supports both interfaces where safe. Do not remove old routes or legacy data structures until a separately authorized retirement phase. Preserve old UI repository history and deployment rollback path.

Every migration must be versioned, resumable where large, tested with existing data and compatible with rolling/restart behavior as appropriate. For large backfills use bounded batches, monitor locking and disk/index/WAL requirements, and avoid long exclusive locks where feasible. Document preflight, backup requirements, exact migration and verification commands, downtime expectations, rollback/forward-repair options and compatibility matrix. Be explicit when reversing a database migration is unsafe after new data are written; deployment rollback is not automatically schema rollback. Require verified backups and owner approval for real deployments. Never run production migration/detach in this development brief.

---

## 13. Testing and acceptance criteria

Keep existing tests and add focused regression coverage before changing behavior. Use existing pytest/environment tooling and npm lockfile; add a browser end-to-end runner such as Playwright. Integration tests should exercise a real isolated PostgreSQL and representative payload adapter where available, with Oracle service contracts/stubs and separately reported live inference integration. Do not rely exclusively on mocked endpoints for scheduler, migrations or archive correctness.

### 13.1 Required backend scenarios

- **Baseline compatibility:** existing API/CLI/worker/import/export tests; original PelagiaView can still connect, switch projects, query/submit supported workflows, and observe authoritative state. Contract tests cover legacy and v2 response semantics.
- **Migration fidelity:** migration fixture retains asset/frame/ROI UUIDs, source relationships, annotations, evidence, masks, project roles and payload checksums; unknown historical settings remain unknown; preferred projection matches expected legacy state. Repeated migration/backfill is safe.
- **Run lifecycle:** register source; submit multi-asset pipeline; exact frozen membership and resolved settings; per-asset advancement; correct final generations; legitimate zero ROI output; one asset fails without invalidating successful assets; pause/resume/cancel/retry and restart recovery. Verify failure states and input bindings.
- **Reuse and experiments:** run A processes assets; run B changes refinement only, reuses correct extraction/preprocessing/segmentation, creates distinct downstream UUIDs; run C with same settings can force an alternate generation. All earlier records resolve. Experiment does not alter Production profile. Promotion is coherent and atomic per asset; no incompatible inherited downstream evidence. Historical run output mapping stays unchanged after profile promotion.
- **Concurrency/idempotency:** duplicate request IDs, ambiguous retry, lost leases, duplicate work delivery, overlapping runs, profile revision conflict and interrupted planner/worker. Verify no duplicate committed unit, no obsolete activation, no lost or overwritten scientific records. Simulate failures between payload write, metadata commit and stage advancement; reconciliation remains safe.
- **Annotations and Registry:** external SQLite import with no local frame, duplicate/conflict handling, unified annotation and review revisions, exact actor attribution, manual geometry revision, reclassification preserves labels, split/merge correspondence does not silently transfer verified assertions. Frozen datasets remain unchanged after live edits. Round-trip Registry SQLite where supported.
- **Query correctness:** filters, null/time/units semantics, keyset ordering, cursor scope, large all-matching selection/exclusions, frozen boundary despite concurrent edits, project scoping and preferred profile vs history. Generated-by-run vs result-as-of-run tested. Avoid duplicate scientific aggregation across branches; report sampling/effort assumptions.
- **Export reproducibility:** freeze exact inputs, run shared transformations, record seeds and checksums, compare plot/export results under same query semantics, detect unsupported formats/limits, recover from cancellation and failed writes.
- **Archive:** create and verify archive, restore into isolated environment, compare counts/IDs/relationships/checksums for all retained generations and annotations; corrupt/missing blob or manifest blocks detach; UUID lookup behavior documented and tested; interrupted archive/detach/restore resumes safely; restore conflict rejected; reference-aware payload reclamation preserves shared references. No real data destruction in tests.
- **Authorization:** cross-project access attempts through queries, payload URLs, UUID resolver, selection, mutations, job controls, archives, restore and events; expired/revoked credentials; server directory/health SSRF controls; no leaked caches, actor data or secrets.

### 13.2 Required web scenarios

- Server directory loads before login; health statuses are truthful; connect to same-origin and configured remote instances; expired auth/logout/switch isolates data and cancels obsolete fetches.
- Persistent shell and project context remain mounted across four modes and contextual Explorer. Explorer experiment state survives contextual launches and mode changes. Browser history/deep links and historical UUID links work. Theme/invert/layout preferences persist safely and never mutate scientific records.
- Gallery, table, filmstrip, plot and inspector use shared query state. Selection and focus remain coherent across renderers/filters. Closed inspector does not fetch full records. All-matching selection is scalable and basket deduplicates groups/assets.
- Import wizard registers and organizes assets, handles duplicates and reports actual import state. Build Run preview, edit/preset, submission, progress and recovery are accurate. Failed or partial jobs never show as successful. Experiment and profile promotion clear to user.
- Review generated/imported observations in one model; annotations, evidence, review states and exact lineage visible. Select historical branches, compare them and warn on double-counting. Mask/geometry tools preserve coordinates, scale, revision history and originals. Scientific plots show units, missing data and sampling status.
- Export flow restricts combinations, freezes inputs, reports durable status and supports verified artifact download. Archived projects visible but not writable until restored. Modal focus/cancel, accessible keyboard workflows and responsive panels tested.
- Network tests or instrumentation show no duplicate requests for identical shared query keys, stale project responses ignored, status refresh coalesced, events reconnect/resync, gallery virtualization and bounded image memory. Browser tests use a controlled integration fixture rather than real user records.

### 13.3 CI and delivery gates

Configure path-aware jobs for backend pytest, web typecheck/unit/build, API generation/diff, integration, deployment smoke tests, and independent interchange tests. Test the combined stack and headless installation. Use exact lockfiles and pinned build dependencies. Do not require Node for Python-only package tests or a live database to compile web. Introduce a root convenience command layer (`make` or repository scripts) only if helpful: setup, dev, dev-backend, dev-web, contracts, test, integration, build. Document actual commands, not placeholders.

A phase is complete only when its scope is working, migrations and tests relevant to it pass (or external limitations are explicitly recorded), no known data-loss/security regressions remain, docs are updated, and status tracker references the implementation. A UI screenshot alone is not acceptance. A mock backend alone is not an end-to-end implementation. A stub endpoint must not be advertised as functional.

---

## 14. Deployment, documentation and release

Maintain deployable configurations: full stack (web/API/workers/storage), headless backend, standalone web connecting to remote authorized instances. Keep separate backend and web container images, reproducible tags tied to commit/platform release and compatibility manifest for Oracle Builder/SkerryKV/schema/API versions. Existing Docker and systemd flows should be adapted rather than replaced unnecessarily. Preserve safe worker draining, active inference coordination, migration/health checks, prefix handling and deployment audit from existing scripts. Update build contexts to `apps/web` or the monorepo workspace as required. Keep v1 deployable during transition; do not silently change existing production defaults.

Required documentation to maintain in `docs/v2/` (or equivalent organized paths):

- `architecture.md`: components, boundaries, operational dependencies, invariants.
- `domain-model.md`: schema and IDs, generation DAG, profiles, annotation/data revisions.
- `processing-lifecycle.md`: pipeline graph, submission, execution state machine, resource scheduling, reuse/experiments/promotion, failure semantics.
- `scientific-query-model.md`: typed filters, scopes, frozen selection, aggregation semantics and units.
- `api-contract.md`: v2 resources, OpenAPI generation, client, auth, legacy mapping, error semantics.
- `workspace-design.md` and `component-system.md`: persistent shell, modes, interactions, renderer state, accessibility, modal behavior.
- `storage-and-archives.md`: payload identity, tiering, archive format/verification, detachment, restoration, lookup guarantees.
- `performance-requirements.md`: benchmark methods and measured results, limits, regressions.
- `migration-plan.md`: compatibility, data migration, deployment/rollback, retention policy.
- `implementation-status.md`: completed work, exact test results, blockers and next actions.
- `decisions/`: short ADRs for material unresolved choices and deviations from this brief.

Update root README to present Pelagia as the platform, with optional default web workspace, backend/headless setup, independent interchange tools and external Oracle Builder/SkerryKV. Document operator workflows, scientific history/navigation, processing experiments, profile promotion, import/export and archive behavior. Keep docs tied to actual implemented features. Do not create redundant documentation solely to fill file names; consolidate if useful while retaining the required content.

---

## 15. Implementation roadmap and gates

The following phases are ordered by dependency, not an instruction to implement everything in a single enormous change. The first goal is a narrow but real end-to-end path; then expand coverage. Keep each phase shippable/testable and record what remains.

### Phase 0 — Baseline, inventory and migration design

- Inspect repository and sibling legacy frontend, current SQL/data migrations, scheduler, payload adapters, registry and curation, tests and deployment. Identify all in-place mutations and uniqueness constraints affecting historical products.
- Establish current test results and reproducible local fixture. Write implementation tracker, prioritized capability/parity inventory, initial domain and migration ADRs, and explicit acceptance matrix. Decide generation granularity and how to map old records without inventing lineage. Identify dependency/license/availability blockers.
- **Gate:** documented baseline, migration plan and test fixture; no speculative full rewrite or unapproved data changes.

### Phase 1 — Versioned scientific products and declarative run foundation

- Add generation lineage, processing runs/targets, stage execution and preferred profile models with additive migrations and legacy backfill. Make first selected pipeline stages write immutable generation-scoped outputs and maintain state projection. Preserve UUIDs and legacy API behavior.
- Extend durable submission/series machinery to plan exact asset inputs and advance per asset; implement one real narrow production pipeline, retry, reuse, experiment, promotion and historical resolution. Verify behavior before broadening stages.
- Expand to the remaining existing production stages and optional inference, respecting combined/alternative paths. Add resource classification and isolation incrementally; retain proven worker batching. Add comparison/reconciliation tests.
- **Gate:** fixture run A/B/C produces coexisting outputs with exact IDs, reuse and preserved annotations/history; profile promotion and recovery correct; no data overwrite; legacy tests pass or limitations are documented with safe handling.

### Phase 2 — API v2 and query/selection foundation

- Add typed resources for connection/project capabilities, assets, summaries, presets, profiles, generations, UUID resolution, processing runs and selections. Introduce deterministic OpenAPI and typed API client package. Implement common query/filter/pagination and frozen target semantics.
- Add shared system status and change notifications (polling initially acceptable if centralized; SSE/reconnect before responsiveness release gate). Legacy API routes invoke common services.
- **Gate:** contract tests and real API pipeline integration; generated types reproducible; legacy compatibility checks; large lists use bounded indexed requests.

### Phase 3 — Monorepo web foundation and first vertical slice

- Introduce `apps/web` and npm workspace; connection directory/login, persistent shell, project switch, shared query/cache, theme/invert, panels, reusable gallery/table/inspector and selection/basket. Keep routes addressable, modal system accessible and project state isolated.
- Implement read-only asset list and stage matrix plus historical run/generation inspection; then Build Run preview/submit/status against real API. Add integration/browser tests. Ensure headless Python remains independent.
- **Gate:** user can connect, select project, browse assets, assemble basket, submit a real run and view its authoritative outputs/status without reload or duplicate requests.

### Phase 4 — Import and complete Process workflows

- Port supported ingestion and telemetry discovery/configuration, registration, import/reporting, collections and acquisition context. Add presets/revisions and Explorer preview workbench; finish processing policies, run history, conflicts, promotion and resource controls.
- **Gate:** existing supported source types and representative telemetry can be registered/imported and processed to intended output; exact provenance, idempotency and reprocessing verified. Legacy preset compatibility tested.

### Phase 5 — Unified Review and datasets

- Consolidate Registry/curation into one PostgreSQL observation/annotation/evidence model, migrate/import current data and route legacy operations safely. Build frame/ROI gallery, filmstrip, table, taxonomy hierarchy, inspectors and annotation/review tools. Support imported observations, mask/geometry revision, dataset membership and frozen revisions.
- Implement generation scope and compare tools, scientific plots/brush selection, coverage/telemetry context, feature-space analysis, model evidence and workload separation. Port proven legacy exact refinement comparisons and other domain-specific capabilities.
- **Gate:** local and imported observations reviewed/annotated in one system, historical UUIDs available, annotations preserved through experiments, dataset revisions frozen; review and analysis scientifically correct and resource bounded.

### Phase 6 — Export and analytical service reuse

- Implement shared scientific query/transformation services, typed export specifications, preview/validation, durable artifacts, compatible formats and reproducibility manifests. Use same calculations in plots and exports. Prepare a stable service boundary for later Pelagia Inquiry/MCP, but do not build an unrestricted chatbot or general query language as a prerequisite.
- **Gate:** representative raw and aggregated outputs reproduce exact frozen selection and units; verify format/round-trip behavior and seeded sampling.

### Phase 7 — Storage tiering and project archival

- Verify current SkerryKV capabilities, implement necessary physical reference accounting and safe storage-tier operations. Build versioned project archive writer, catalog and verifier; test restoration into a fresh isolated instance, preserving all generations/IDs and metadata. Introduce durable quiesce/detach/restore only after safety and integrity gates pass; retain light project discovery and documented UUID search guarantees.
- **Gate:** complete verified round-trip; interrupted/corrupt archive cannot lose online data; explicit authorized detach and shared-payload safety tested; archive availability shown correctly in UI. No production detachment without separate authorization.

### Phase 8 — Scale validation, deployment and cutover readiness

- Benchmark realistic data/workloads, optimize queries/caches/virtualization/scheduler using measured bottlenecks. Complete parity inventory, end-to-end testing, accessibility, docs, deployment manifests, and upgrade/rollback drills. Test combined, headless and standalone deployment. Maintain v1 compatibility adapters and document unsupported edge cases.
- **Gate:** owner can evaluate a deployable v2 against documented scientific, operational, performance and compatibility criteria. Default switch/legacy retirement is a deliberate release decision, not automatic as part of this implementation brief.

---

## 16. Definition of done and final delivery report

Deliver a working monorepo with evolved backend and new optional web workspace, database migrations preserving existing records, typed API v2 and legacy compatibility, tested durable pipeline lifecycle, immutable historical generations and scientific UUID lookup, unified PostgreSQL review/dataset model, reproducible exports, and safe archive/restore functionality. Deliver only claims supported by tests or actual verification; explicitly distinguish implemented, partially implemented, deferred and blocked capabilities.

At each checkpoint and final handoff report:

- Changes by subsystem and relevant files/ADRs; rationale for material deviations.
- Completed acceptance criteria, migration/compatibility status and actual test commands/results (including failures and skips).
- Performance benchmark environment and measured results, not just target values.
- Risks, unresolved design details, dependencies, licensing or deployment blockers, known limitations and data migration implications.
- Local setup and verification commands and exact remaining next steps. Do not push, deploy, delete real records or retire the old UI without the owner's explicit authorization.

**Architectural success criterion:** Pelagia should behave as one scientific workspace over a coherent domain model. Users should be able to register an asset once, run several independently reproducible processing experiments on it, select a preferred representation without destroying the alternatives, retrieve any historical scientific UUID, annotate and compare the resulting observations, create reproducible data products, and archive/restore a complete project without losing identity or provenance. The backend, not the browser, is authoritative for scientific state, lifecycle and interpretation semantics.

### Oracle Builder dependency waits — accepted 2026-12-05

Availability failures release a fenced worker claim into a durable dependency
wait without consuming the ordinary retry budget. Preserve committed scientific
checkpoints and keep inference runs resumable; terminal inference publication
must use the owning job lease atomically. Exclude held jobs from ordinary claims
and allow unrelated CPU work to continue. Readiness polling releases only current
holds in open projects, while historical exhausted Oracle failures require an
explicit project-wide recovery action. Semantic model/input/integrity failures
retain normal error handling. Record original causes, operator identity and
recovery events transactionally. See [operational policy](docs/v2/oracle-outage-recovery.md).

### Independent optional ML dispatch — accepted 2026-12-05

CPU recipe checkpoints must atomically publish projected ROIs and durable ML
handoff intent. Optional model evidence runs in an independently leased `classify`
job, with one dispatch worker per configured GPU resource pool (one on this
instance). Batch across checkpoint units within model/protocol/byte caps.
Deduplicate by immutable producer generation and scientific target, preserving
request provenance separately. Fence unit claims, evidence publication, completion
and cancellation. A completed ROI generation is available in Review before ML
finishes; requested unfinished ML still blocks project finalization. Oracle
availability and capacity holds must release worker claims without ordinary
failure retries. Keep Oracle-based ROI refinement explicitly dependent on Oracle.
See [dispatch policy and limits](docs/v2/oracle-outage-recovery.md#separate-cpu-and-ml-execution).

### Exact import duplicates and organizational asset metadata — 2026-12-06

V2 raw-source registration revalidates its versioned bounded source identity in
its project transaction under a project/checksum advisory lock. The current
`sha256-prefix16m-v1` identity combines source size/member metadata with a
SHA-256 digest of at most 16 MiB total per source asset; it is not a full-content integrity checksum.
Legacy full SHA-256 registrations retain their existing verification semantics.
Skip duplicate registrations without deleting historical records or deduplicating
across project boundaries. Use indexed identity lookup; no fuzzy image
equivalence is implied. Organizational
asset metadata edits operate atomically on at most 250 exact project-owned asset
IDs, preserve unrelated metadata, mirror mutable collection projections and queue
transaction-coupled actor/old-new audit events. Acquisition facts retain the
existing pristine/audited-successor correction workflow; finalized raw asset
guards remain enforced. Status source cardinality comes from recorded media
facts instead of scanning frame rows while browsing. See
[workflow and acceptance](docs/v2/import-status-metadata-2026-12-06.md).

### Host-local administration control plane — 2026-12-06

The v2 administration API supports system-admin-only worker overview, idempotent
start and cooperative stop. Start is a deployment opt-in with fixed CPU/ML
profiles, a total cap and an independent ML cap. Profiles must contain only
claimable PostgreSQL stages. A pre-spawn reservation is not an online worker;
readiness requires a real idle/working heartbeat. Private SQLite reservations
serialize local API processes and allow restart adoption using process identity
and worker registration. Do not accept client executable paths, shell commands
or environment mappings, or put database credentials in child process arguments.
Stop preserves work and lease fencing; later jobs in a claim batch return to the
queue. Start/stop actor attribution remains durable across heartbeats/replays.

Oracle settings are host-local operational state, distinct from project settings
and immutable model/input identities. Private SQLite updates and redacted audit
records share one transaction with optimistic revisions. API tokens are
write-only in HTTP and excluded from configuration repr; private state is
service-account readable only. Configuration snapshots apply between requests
and worker units, and recovery clients refresh when connection settings change.
An in-flight call retains its old configuration. Changes never repin model
fingerprints or modify earlier scientific evidence. Remote worker hosts require
their own deployment configuration; this is not a distributed process launcher.
