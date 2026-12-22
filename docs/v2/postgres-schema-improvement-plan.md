# Pelagia schema improvement and project detachment plan

December 18, 2026 · Proposed design and rollout

## Decisions

1. **Retain less on new writes.** Omit full-frame threshold and augmented masks from new production checkpoints. Keep per-ROI masks and the inputs and versions needed for reproducibility.
2. **Give ROI data a single authoritative representation.** Share geometry, measurements and provenance between the two image/mask planes. Give immutable payload descriptors one canonical location and retain a narrow Review projection.
3. **Consolidate checkpoint product indexes.** Use one unique project-first index if the live constraints and query plans confirm it can cover both existing indexes.
4. **Make archive and local deletion one resumable workflow.** Keep a small archived project record for authorization, restore and lookup. Remove local scientific data with project-scoped, resumable batches. Evaluate project partitions for a faster future cutover.
5. **Use the project store as the SkerryKV deletion boundary.** Retire a proven exclusive store after independent archive verification. Use reference-aware object deletion for legacy shared stores.

The [storage review](postgres-storage-review.md) supplies the baseline. In the live snapshot, four tables accounted for 95.4% of 8.70 TB of allocated PostgreSQL space. Those tables should drive the schema work. Durable sources, annotations, acceptance decisions, released products and scientific lineage keep their identity and retention guarantees throughout the migration.

## 1. Stop writing full-frame masks

- Separate **in-memory stage outputs** from **durable checkpoint products**. Production can compute threshold and augmented masks and discard them after segmentation. Explorer can rerun segmentation for previews using the retained inputs and frozen settings.
- Change the reuse loader to accept a segmentation checkpoint with the preprocessed frame and complete candidate pairs. Continue to read mask products when present. Refinement uses candidate crops and masks and can use the preprocessed image for expansion. Preserve full-frame masks already explicitly frozen or published.
- Version the checkpoint publication format or retention profile. A retry of an older job must use its original profile and fingerprint rules. New jobs pin the new profile so that workers running different versions cannot publish two different sets of outputs under the same checkpoint identity.
- Deploy tolerant readers before the new writer policy. Test fresh and legacy checkpoints, no-ROI frames, cropped frames, refinement with expansion, partial retries, reuse and regenerated previews. Compare candidate and refined results, lineage and payload digests.
- Track new full-frame mask payload bytes and PostgreSQL product rows per checkpoint. Handle historical mask eligibility during archive or migration work after validating dependencies. Never infer that a mask can be reconstructed exactly from the retained ROI crops.

Sources [product writer](../../Pelagia/services/processing_recipe_io.py), [checkpoint loader](../../Pelagia/services/recipe_stage_inputs.py), [in-memory refinement](../../Pelagia/processing/memory_recipe.py).

## 2. Consolidate the checkpoint product indexes

The two existing indexes overlap in purpose. `(checkpoint_id, product_key)` currently enforces uniqueness and `(project_id, checkpoint_id, product_key)` serves the project-scoped reads. Checkpoint IDs are globally unique and the product row’s composite foreign key ties its project to the checkpoint’s project. With those constraints valid, a unique **`(project_id, checkpoint_id, product_key)`** index can enforce the same product identity and serve the production lookup. Keep the product UUID primary key as a separate identity.

1. Inventory the live dependencies and SQL readers, including queries that filter on checkpoint alone, explicit conflict targets, export/restore queries and referencing foreign keys. Move supported reads to the project-scoped query and compare plans for point lookup, ordered pagination, archive reads and parent deletion.
2. Build and validate the replacement unique index while the old uniqueness guard is still in place. On the existing table, use an explicit concurrent index build outside the repository’s transactional migration runner. Treat an invalid build as recoverable and measure build workspace, replication/WAL, lock waits and interference with an ongoing purge. Use a short lock window for constraint attachment and removal. Check lock and disk headroom before starting each stage.
3. Once the new key protects the invariant and plans pass, remove the old two-column unique constraint and the superseded non-unique three-column index. Check the final state for one project-first product key index plus the UUID primary key. Exercise duplicate product rejection, cross-project binding rejection, checkpoint retry and archive restore.
4. If the product table is moving soon to a compact replacement or project partitions, build the target indexes directly on that layout. That can avoid a temporary third large index on the live table. The old unique index occupied **159.71 GiB** and the non-unique project index **211.72 GiB** in the audit. Use those measurements to size staging. Net recovery depends on the replacement index size and build behavior.

Sources [checkpoint and product constraints](../../Pelagia/storage/sql/migrations/0051_processing_recipe_products.sql), [product queries](../../Pelagia/storage/processing_recipe_products.py), [observation projection queries](../../Pelagia/storage/recipe_observation_projection.py).

## 3. Normalize scientific records and preserve fast Review queries

Use these as logical records. The exact physical layout should follow a workload benchmark.

| Logical record | Canonical contents | Query path |
| --- | --- | --- |
| Checkpoint | Project, job, frame, immutable input binding, publication ID, recipe and format versions | Find or resume a checkpoint by project, job and unit. |
| ROI image with owned mask | Checkpoint, stage, ordinal, shared geometry, measurements, seed lineage, image descriptor and mask descriptor | Store one row for a candidate or refined ROI. Serve the same logical image and mask keys and UUIDs. Keep stage-level products separate. |
| Payload descriptor | Store identity and content key, codec, logical shape, dtype, length, and packed plane metadata where relevant | Fetch descriptors for a page or worker batch in one query. Preserve separate scientific references even when bytes are shared. |
| Refined observation and generation input | Stable identities, acquisition and generation bindings, scientific lineage, and references to immutable pairs/descriptors | Keep typed geometry and fields used by pagination, selection and filters. Hydrate large details only for the selected rows. Preserve imports and native refinement as independent producers. |
| Inference evidence | Observation and model/run binding, typed searchable outputs, compact full-evidence reference | Review reads typed values. Export or deep inspection retrieves the verified full evidence. |

- Store **one ROI image row** with its own descriptor, its mask descriptor and one copy of the ROI metadata. Then remove duplicate descriptors between products, generation inputs and Review where exact matching allows it. Keep lineage anchors and the distinction between a genuine seed product and a fallback to a refined payload.
- Preserve product UUIDs, observation UUIDs, fingerprints and exact archive interpretation. Use versioned reads, backfill by project/checkpoint in bounded batches on another volume or a staging database where practical, and compare outputs before switching authority. Avoid a long dual-write period on a nearly full disk. A reader can combine old and new representations during transition without writing both for every new row.
- Extend the existing compact Oracle evidence format to eligible legacy rows. Preserve exact probabilities and evidence required by downstream consumers. Measure whether compressed chunks should stay in PostgreSQL or move to content-addressed storage with a PostgreSQL descriptor. Prove export and restore before moving authority.
- Review the individual Review indexes against actual filter and pagination workloads. Keep supporting foreign-key and uniqueness constraints. Test rarely used paths with realistic data before retiring a low-use index. Handle logs, job diagnostics, expired sessions and rebuildable status projections through independent retention changes.

Sources [projection and lineage](../../Pelagia/storage/recipe_observation_projection.py), [generation schema](../../Pelagia/storage/sql/migrations/0043_refinement_generations.sql), [evidence chunk restore](../../Pelagia/storage/preset_ml_result_spool.py).

## 4. Make archive and local removal safe and fast

### Operator workflow

| Stage | Operator sees | System guarantee |
| --- | --- | --- |
| Deactivate and drain | Project becomes read-only for new work, with remaining leases shown | Fence new API writes, imports, finalizations and job claims. Drain the project’s worker at checkpoints and account for cross-service publishers. Other projects can continue. |
| Export to external storage | Resumable export with byte counts, location and missing dependencies | Export registered inputs or bind them to approved independently retained sources. Include scientific records, required payloads, lineage, finalized state, and a manifest with integrity checks. A manifest that still depends on the local store cannot authorize removing it. |
| Verify and test restore | Archive status, verified revision and restore evidence | Independently verify manifests and declared payloads, then restore into isolation. Check counts, references, IDs, Review results, archive-only UUID lookup and scientific equality. Record the verified archive ID and location against the frozen project revision. |
| Confirm local removal | Show exact project, archive locator, estimated bytes, store identity, risks and progress | Recheck the archive and project fence. Keep the project’s catalog identity and authorization. Remove only the selected local data, with a persistent operation record that can resume after failure. |
| Reclaim and report | Separate database and payload reclamation results | Record row counts, database bytes made reusable, bytes returned to the filesystem and SkerryKV bytes retired as distinct outcomes. Keep catalog discovery and restore available. |

The archive manifest describes the exported files. A separate restore receipt authorizes **detach local data** against the active project fence. Detachment preserves the project root, archive registrations, access policy and removal ledger. The administrator can separately approve permanent removal of an inactive project with no registered archives.

Expose the workflow as one project-scoped administration operation with a dry run, a confirmation before local removal, and a single status and resume entry point. Show the archive verification result, the current table or storage phase, and the last committed batch. A retry should continue the recorded operation by ID.

Sources [current archive verification](../../Pelagia/services/project_archive_verify.py), [archive registry schema](../../Pelagia/storage/sql/migrations/0079_project_archive_locations.sql), [current purge guard](../../Pelagia/storage/project_purge.py), [archive requirements](../../PELAGIA_V2_IMPLEMENTATION.md#9-storage-archival-and-restoration).

### Speed up the PostgreSQL part

1. **Preflight the dependency graph.** Use the project ownership inventory as an allowlist. Reject unknown or ambiguous ownership, validate cross-project references and identify every expensive incoming foreign-key lookup on representative tables. Start with the job-related gaps in `processing_submission_units` and `frame_processing_status`, then rehearse deletes through checkpoints, frames and versioned observations. Test whether existing partial or composite indexes support the actual probe before adding another index. Keep useful indexes for repeated purges when measured write cost is acceptable.
2. **Use project-scoped keys and bounded set-based deletes.** Delete dependent tables and join-derived rows first. Index project and resume keys needed to find the next batch without scanning completed ranges. Persist the chosen archive ID, frozen revision, table phase, batch cursor and committed row counts in an operation ledger. Use stable IDs or an explicit worklist for restart and recheck zero remaining rows under the same project fence. Keep foreign keys and lifecycle guards effective. Current product/checkpoint immutability guards need a narrow, audited authorization for verified detach rather than a broad trigger disable.
3. **Keep the maintenance boundary local to the project.** Use a short lock timeout and a project maintenance fence, an idempotency key, and a single active operation per project. Make transaction batches small enough to bound lock duration and recovery work. Let operators pause between committed batches. After the first destructive commit, recovery is resume or restore from the verified archive, while a failed individual batch remains transactional.
4. **Throttle and measure.** Track rows and bytes by table, per-phase runtime, lock wait, WAL, disk reserve, read/write latency on another project, and actual filesystem return. Stop admitting more batches when the disk or workload budget is breached. Validate interruption and resume, stale worker fencing, cross-project effects, archive unavailability and repeat requests with representative volumes before enabling the live operator UI.

A fast logical purge and a fast filesystem reclaim can have different implementations. Batching gives reliable progress and bounded transactions on current shared tables. Independent project partitions can make physical removal much faster when the schema and workload support them.

## 5. Use dedicated SkerryKV namespaces as a deletion boundary

New projects have a dedicated namespace and worker. Treat the verified binding as the authority. Use the recorded project UUID, store marker and a stable store/volume identity, with credentials and deployment configuration that prevent another project’s workers from writing to it. The existing provisioning flow already checks marker isolation. Reverify at removal to catch a reused endpoint, proxy alias, shared volume or unexpected route.

- **Retire the entire exclusive local store after verified detach.** Once the archive is independently restorable, stop writing, deprovision the project worker and store, and remove the explicitly verified local volume or namespace. Keep a durable store-retirement record for retry. A hash that exists in a different physical store has an independent lifetime. This path needs no other project catalog scan and avoids millions of individual delete requests.
- **Keep a dedicated store while selectively deleting objects.** Check the selected project’s own remaining catalog, exports and pending writes. Preserve referencing products and use the normal store deletion/GC path for the rest. Never delete objects referenced by the archive unless it holds an independent verified copy or the dependency has changed safely.
- **Handle legacy or ambiguous stores separately.** Shared or unverified namespaces use a reference-aware path. Pelagia records and checks candidates against live routes, archive dependencies and concurrent publishers before issuing SkerryKV deletes, then measures GC. Keep namespace identity with each candidate so equal hashes in different stores are handled independently. An ambiguous route should stop the operation without deleting objects.
- **Incident recovery and capacity.** Allow separate retry and status for archived data, PostgreSQL detach and store retirement. Confirm measured bytes returned and preserve the external archive location when the local store is permanently removed.

Sources [project storage provisioning](../project-storage.md), [namespace marker verification](../../Pelagia/services/project_storage_migration.py), [SkerryKV deletion and GC](../skerrykv.md).

## Rollout on an existing database

Migration `0090_processing_recipe_owned_masks` creates the owner table and the logical product view. It leaves historical product rows in their existing layouts. New recipe publishers write candidate and refined image/mask products as one owner row per ROI. Checkpoint counts and fingerprints continue to describe logical products. API reads, Review, reuse and exports resolve both storage layouts.

Migration `0091_recipe_seed_references` lets new recipe observations reference the immutable checkpoint’s candidate image and owned mask through their logical UUIDs. An unavailable seed plane is recorded as null. Standalone refinement still freezes its exact inputs because acquisition candidate rows can be replaced after submission.

Migration `0092_compact_recipe_candidate_metadata` factors candidate frame and ordinal references, geometry aliases, and exact copies of checkpoint settings and counts. Common candidate-specific execution context, such as the effective segmentation threshold, can be recorded once per frame. Per-candidate measurements and distinct provenance remain on the ROI. Logical readers reconstruct the original metadata, so publication fingerprints and reuse inputs retain their meaning.

Apply the migration with `pelagia migrate-db` before starting the updated services. Switch recipe-product readers and writers together so older readers never query checkpoints published in the new layout. The existing pair-metadata and observation-descriptor backfills still apply to their historical rows. Rewriting historical image/mask rows into the owner table would be a separate maintenance operation.

Review disk reserve for index builds, WAL, and dead tuples before backfilling a large installation.

Run the backfills in bounded windows and measure space and query latency after each group.

1. Run `pelagia consolidate-recipe-product-indexes` to build the project-first replacement and pair lookup concurrently.
2. Run `pelagia normalize-recipe-product-metadata --project-id PROJECT_UUID --batch-size 250 --batches 10` in repeated windows. Continue until it reports no further eligible rows. Pairs with differing historical metadata retain their original values. After old publishers are drained and the new query paths have been checked, run `pelagia consolidate-recipe-product-indexes --drop-legacy-indexes`.
3. Run `pelagia compact-recipe-observation-descriptors PROJECT_UUID --max-batches 10` for each historical project. Repeat until no further eligible rows are reported. Only exact matches to canonical products qualify.
4. Run `pelagia compact-project-ml-evidence PROJECT_UUID` for a sizing estimate, then repeat with `--apply --batch-size 250 --max-batches 10` for bounded historical evidence compaction. It preserves full evidence on demand. Historical masks remain part of checkpoints published under the earlier retention policy.
5. Run `pelagia prepare-project-removal-indexes` to see missing foreign-key probes on large relations. Select the required `--constraint TABLE.CONSTRAINT` values after reviewing relation sizes. The helper builds them concurrently.
6. After switching seed readers, run `pelagia compact-recipe-generation-inputs PROJECT_UUID --batch-size 250 --max-batches 10` in bounded windows. Pass the last committed `next_key` as `--after` to continue. Each batch compares the historical record and both descriptors to the same checkpoint, updates the observation, and deletes its redundant input row in the same transaction. Historical fallback rows, unmatched snapshots, and data under archive or removal fences remain available through the old readers. This compactor deletes PostgreSQL metadata rows only. PostgreSQL allocation and filesystem recovery remain separate operations.
7. Run `pelagia compact-recipe-candidate-metadata PROJECT_UUID --batch-size 250 --max-batches 10` to compact exact copies in already-normalized pair rows. Run `pelagia compact-recipe-observation-metadata PROJECT_UUID --max-batches 10` to remove inline refinement detail where it matches the canonical scoped product. Both commands page by UUID and accept the last scanned `next_key` via `--after`. Historical ML compaction also trims prototype similarities and neighbor arrays that its lossless archive can restore, while retaining inline probabilities and filter fields.

Where a nonunique B-tree duplicates a valid unique constraint index exactly, compare key order, operator classes, collations, predicates and dependencies before removing the redundant index concurrently. On the audited production schema, `idx_pelagia_frames_asset_id` duplicated `frames_asset_id_frame_index_key`, and `idx_processing_recipe_checkpoints_project_job` duplicated `processing_recipe_checkpoints_project_id_job_id_unit_key_key`. Retiring these redundant indexes returns their files without copying the table. A whole-table rewrite requires space for a second copy of the affected data and indexes, in addition to operational headroom.

A December 21 block sample on `100.64.0.22` contained 50 candidate pair rows. Exact compaction reduced mean logical JSON text from 2,420 to 1,642 bytes in that sample. This measures serialized values and leaves physical reclaimable space unmeasured.

For a large retained project, `scripts/pelagia_historical_backfill_worker.py` divides the UUID key space into disjoint ranges for each backfill. Use checkpoint IDs for product pairs, observation IDs for descriptor copies, and evidence IDs for historical model evidence. Keep the worker count and the state directory fixed for each run. Workers save the next key after each commit, and their state is independent of the legacy unpartitioned commands. The observation worker requires migration `0089`. Stop the legacy backfill jobs before starting the range workers.

### Archive and detach

Configure `artifacts.project_archive_root` on independently retained storage. Deactivate the project and drain its work before exporting. Use `preview-project-archive` to inspect scope and dependency samples.

```sh
pelagia export-project-snapshot PROJECT_UUID --freeze-project-key PROJECT_KEY
pelagia restore-project-snapshot ARCHIVE_DIRECTORY --target-config ISOLATED_CONFIG --authorize-detach
pelagia detach-project PROJECT_UUID ARCHIVE_UUID --confirm-project-key PROJECT_KEY --reason "Verified external archive"
pelagia project-removal-status PROJECT_UUID
```

The restore configuration must name an independent PostgreSQL database and one isolated SkerryKV endpoint for both hot and cold roles. Preserve the manifest and accompanying files at a registered external location. A fenced export bundles regular local source files and other declared file dependencies by content. Source files must resolve inside the configured import roots or local artifact root. Dependencies that cannot be verified and copied stop the export. Use the dependency ledger to recover the original file locations before running workflows that reopen source paths in the restored environment. The local SQLite catalog retains every exported UUID field and supports discovery when the external archive is offline. Exporting a metadata-only snapshot supports inspection and UUID search. An archive with unavailable payloads or unresolved external dependencies cannot authorize detach. If the archive operation is abandoned before removal begins, `release-project-archive-fence` releases the write fence. A later export receives a new fence UUID.

### Administrator deletion without archiving

Deactivate the project and drain its work. The direct deletion command checks the project key and records the administrator's reason.

```sh
pelagia purge-project PROJECT_UUID --confirm-project-key PROJECT_KEY --online --reason "Approved permanent deletion"
```

Use `--max-steps` to pause after a limited number of committed steps. Rerun the same command to resume. System admin clients can also start, inspect, and advance batches through `/v2/administration/projects/{project_id}/removal`.

PostgreSQL removal reports committed row counts and a verified dedicated store marker when applicable. Shared namespaces still require reference-checked cleanup of the queued legacy object hashes. Physical volume retirement requires the deployment's verified store-to-volume mapping. A completed PostgreSQL removal makes space reusable through ordinary vacuuming. Filesystem reclamation requires measuring actual file shrinkage or separately retiring storage.

## Long-term table structures to evaluate

| Layout | Why it may help | Cost and decision criterion |
| --- | --- | --- |
| **Normalized shared PostgreSQL tables with narrow read projections** | Removes large JSON duplication while preserving existing authorization, joins, Review filters and migrations. Applies to both old and new projects. | Introduces joins or descriptor lookups. Adopt first if batched lookups and query projections meet current Review and worker latency at representative scale. |
| **Project-list partitions for large scientific tables** | A large dedicated project partition may be detached and retired as a unit. Other projects keep their own indexes and storage. Partition pruning can improve bounded project queries. | Partitioned unique keys must include the partition key in PostgreSQL. Prototype migration of UUID foreign keys to project-aware keys, a bounded partition count, creation, restore, concurrent locks, and true filesystem reclamation. Use explicit lifecycle groups so parent/child partitions can detach together safely. Start on new projects after proving it against a large workload. |
| **Project groups or hash partitions** | Bound index sizes and keep catalog overhead manageable when many small projects share a deployment. | A group or hash bucket can hold several projects, so deletion within it remains row-based. Choose when project count and query plans warrant it. A hybrid can reserve dedicated partitions for high-volume projects and group the rest. |
| **External immutable archive and hot PostgreSQL catalog** | Keeps inactive scientific data on external storage while maintaining searchable project and UUID discovery. Columnar snapshots may reduce archive scan and footprint for analysis. | Verify exact type, precision, relationship and restore fidelity and preserve independent payloads. A columnar archive is an exchange/analysis format until it can meet Pelagia’s restore contract. |
| **Separate database or schema for each project** | Stronger operational separation for a project requiring its own retention, backup or deployment. Enables completely independent database disposal. | Expands bootstrap, upgrades, monitoring and cross-project search. Reserve for isolation requirements that justify a separate control plane. The dedicated SkerryKV design alone does not require it. |

**Preferred trajectory.** Normalize shared tables and add a measured batch detach path first. Prototype project-list partitioning on the dominant scientific tables, with dedicated partitions for new large projects if the prototype proves substantially better removal and acceptable query and migration behavior. Keep active workflow state and the cross-project catalog in PostgreSQL, and use a verified external archive for inactive history.

## Delivery sequence and completion gates

| Milestone | Deliverable | Gate |
| --- | --- | --- |
| A · Reduce growth and unblock purge engineering | Versioned mask retention, foreign-key lookup inventory, and replay of indexed project deletes | New production rows omit full-frame masks. Old and new checkpoint reuse and preview tests pass. Benchmark the delete graph with another project serving reads and writes. |
| B · Compact scientific writes and consolidate indexes | ROI-pair metadata, canonical descriptors, compatible readers and one project-first product key index | Measure bytes per checkpoint and per observation, Review query plans, ingest and retry. No identity or lineage drift. Apply the index change to the replacement table if that avoids a redundant live build. |
| C · Verify and detach a project | External export, isolated restore, durable detach and dedicated store retirement | Demonstrate one project’s complete **deactivate → export → verify/restore → remove local data** path in staging. Inject interruption in each destructive phase. Prove another project still works and the detached project restores. |
| D · Migrate historical allocations and choose longer-term layout | Legacy evidence compaction, controlled backfill and partition prototype | Compare projected versus measured writes, query performance, disk/S3 workspace, database bytes returned and SkerryKV bytes retired. Decide on historical migration only after measuring headroom and recovery. |

Milestones A and the archive/restore work in C can proceed in parallel. Track baseline and post-change bytes per retained ROI, recipe/checkpoint publication rate, Review p95, archive/restore throughput, purge runtime and disk recovery on the same representative workload. Select production performance targets after measuring that baseline. This document proposes a rollout and acceptance criteria. It makes no schema or retention changes to the running deployment.
