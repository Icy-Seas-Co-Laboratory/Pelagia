# v2 migration plan

This plan describes an additive migration from the current Pelagia schema to
the v2 domain model. It is a design and operating guide. It does not claim that
generation tables, experimental launches, or a complete historical backfill
already exist.

## Current schema and mutation boundary

The current schema is at migration `0041_registry_workspace_transfer_job.sql`.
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
These paths remain legacy behavior during migration and must not be described as
immutable generation publication.

## Narrow Phase 1 seam

The first v2 seam is fenced, durable refinement publication. A refinement
worker must retain its job lease token, publish payload references, insert a new
refined scientific row with its producing job and exact candidate/frame inputs,
and commit the metadata transaction before reporting success. Retries must
resolve an already committed row or safely publish an equivalent new UUID
according to the selected idempotency policy. A lost lease cannot publish an
authoritative completion.

This seam does not yet enable experimental generation launch, preferred-profile
promotion, or a complete legacy backfill. It also does not make frame
replacement, preprocessing, or background columns immutable. Those capabilities
require additive generation and stage-execution records plus caller-specific
compatibility work.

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
   model, parameter, or source provenance as unknown rather than inferring it.
   Record a migration batch/checksum and make each batch rerunnable.
4. **Dual-read verification.** Compare legacy projections with the new indexed
   views for counts, IDs, project scope, payload references, and preferred
   products. Keep v1 writes on compatibility adapters until the new path has
   passed fixture and integration tests.
5. **Controlled write cutover.** Enable the fenced refinement publisher for a
   bounded stage/tenant or fixture. Observe retries, lease loss, payload
   failures, and reconciliation. Expand only after legacy tests and historical
   resolution remain green.

## Rollback and recovery

Schema rollback is not a prerequisite for deployment rollback. Additive tables
and columns can remain unused if the application is reverted. Never delete
backfilled rows or drop legacy columns as part of an application rollback.
After a failed batch, resume from its recorded cursor or quarantine the batch
and reconcile counts, UUIDs, foreign keys, and payload checksums before retrying.
After partial payload publication, mark unreferenced objects for existing
reference-aware garbage collection; do not delete by age or by failed-job
status alone. A migration that has written new scientific products must be
forward-repaired or restored from a verified backup, not reversed by guessing.

## Local verification

Use the isolated PostgreSQL fixture and focused tests before broader validation:

```bash
./scripts/test_with_postgres.sh -q -ra
```

The fixture must cover legacy UUID preservation, project isolation, retry and
lease fencing, payload/metadata failure boundaries, and rerunnable backfill.
Production migration, archive detach, and bulk reprocessing are outside this
development plan.
