# v2 migration plan

The additive migration from the legacy Pelagia schema begins with frozen
processing intent. Generation tables, experimental execution, and historical
lineage backfill are later checkpoints.

## Current schema and mutation boundary

The legacy baseline ends at migration `0041_registry_workspace_transfer_job`.
It retains UUID identities for runs, assets, frames, candidate detections, and
refined detections. Existing uniqueness is `runs.run_key`,
`raw_assets(run_id, filename)`, `frames(asset_id, frame_index)`, and
`detection_candidate(frame_id, roi_index)`. `detections_refined` deliberately
allows multiple rows for one candidate because its former unique constraint is
dropped. Processing submissions already provide project-scoped request
idempotency and durable leases.

Several existing paths mutate rows in place. `replace_frames()` deletes all
frames for an asset before inserting a replacement set. Preprocessing,
background processing, and storage re-encoding update columns on existing frame
rows. Payload publication writes to the object store before inserting metadata.
These mutable legacy paths require compatibility changes before they can
publish immutable generations.

## Narrow Phase 1 seam

The first backend slice adds fenced refined-output publication for the legacy
worker and a repository boundary for storing future v2 run intent. Refinement
keeps its existing candidate and frame UUID references. Repeated delivery of a
committed job output reuses the same output UUID.

Migration `0042_processing_run_intents` adds run and target tables without
backfilling legacy rows. It reuses the project-scoped source and acquisition keys
from `0010_telemetry` and adds target indexes on the new table. Foreign key
installation can block concurrent writes to the referenced tables until the
migration transaction commits. It requires no legacy data rewrite. Frozen
targets retain the registered checksum and size,
including a recorded `uncomputed` checksum. The asset deletion endpoint returns
a conflict when a frozen target references that asset.

Migrations `0043` and `0044` add versioned generation, job, input, result,
and preference references. The job and asset indexes can scan existing
tables. Migration `0045` adds a typed observation target to the existing
assertion table and validates that each assertion has one target. Existing
legacy annotation and ROI IDs are preserved. Schedule migration locks with
the existing worker-drain process.

On a staging copy, apply the usual `pelagia migrate-db` command. Check its
reported schema status for a ready database and zero pending migrations. Run the
isolated upgrade fixture with `./scripts/test_with_postgres.sh -q
tests/test_processing_runs.py` before testing a representative copy. The new
refinement path has separate generation publication and preference history.
Legacy lineage backfill, extraction, preprocessing, and background mutations
still require compatibility work.

## Migration sequence

1. **Preflight.** Record the database/schema version, row counts, UUID and
   checksum samples, active jobs/submissions, object-store health, and current
   migration ledger. Verify a tested backup and a separate project-scoped
   fixture. Stop if project references, duplicate keys, missing payloads, or
   orphaned rows violate the expected invariants.
2. **Additive metadata.** Add versioned processing-run, target, stage-execution,
   generation, input-edge, and preferred-profile structures with project and
   foreign-key checks. Existing tables and routes continue to operate. New
   nullable lineage columns may be added only with an explicit unknown/legacy
   state.
3. **Backfill in bounded batches.** Preserve every existing UUID. Map known
   acquisition/run and source relationships. Mark unavailable generation,
   model, parameter, or source provenance as unknown.
   Record a migration batch/checksum and make each batch rerunnable.
4. **Dual-read verification.** Compare legacy projections with the new indexed
   views for counts, IDs, project scope, payload references, and preferred
   products. Keep v1 writes on compatibility adapters until the new path has
   passed fixture and integration tests.
5. **Controlled write cutover.** Enable versioned refinement for an isolated
   fixture. Observe retries, lease loss, payload failures, and reconciliation.
   Expand only after legacy reads and historical resolution pass.

## Rollback and recovery

Application rollback can leave additive tables and columns in place. Retain
backfilled rows and legacy columns during application rollback.
After a failed batch, resume from its recorded cursor or quarantine the batch
and reconcile counts, UUIDs, foreign keys, and payload checksums before retrying.
After partial payload publication, reclaim objects only after checking all
references. Repair a migration that has written new scientific products in
place or restore from a verified backup.

## Local verification

Use the isolated PostgreSQL fixture and focused tests before broader validation:

```bash
./scripts/test_with_postgres.sh -q -ra
```

The fixture must cover legacy UUID preservation, project isolation, retry and
lease fencing, payload/metadata failure boundaries, and rerunnable backfill.
Production migration, archive detach, and bulk reprocessing are outside this
development plan.
