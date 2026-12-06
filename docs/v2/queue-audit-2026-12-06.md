# Queue audit — December 6, 2026

The local instance has six live workers: five CPU stage workers and one
CLASSIFY worker. At inspection, CPU workers were idle because current CPU
processing had finished; the ML consumer was active with 29 queued consumers.
Oracle Builder's gateway reported ready. No Oracle dependency holds were
present. Queue state is transient; these are observations, not deployment
capacity guarantees.

## Resolved checkpoint lookup bottleneck

The ML consumer loads each checkpoint's ROIs by project and
`metadata->>'recipe_checkpoint_id'`, ordered by ROI index and ID. This predicate
had no matching index. On the current catalog, a lookup returning 47 ROIs used
a parallel sequential scan across approximately 1.496 million rows and took
4,424.341 ms in `EXPLAIN (ANALYZE, BUFFERS)`.

Migration `0074_preset_ml_checkpoint_roi_lookup` adds a partial B-tree on
`(project_id, (metadata->>'recipe_checkpoint_id'), roi_index, id)`, omitting
rows without a checkpoint marker. The index was built concurrently on the live
instance (17.48 seconds), checked valid/ready, then recorded using the normal
migration runner. Existing workers immediately benefit; scientific settings,
source fingerprints and stored products are unchanged.

The same lookup then used an index scan, took 0.233 ms execution time, and
accessed 13 shared buffers. This is a local query comparison with different
cache conditions, not an end-to-end speedup claim. A subsequent one-minute
window recorded eight completed inference batches containing 3,482 ROI items;
the queue was advancing after the index change.

## Historical failures

All 12 `implementation_changed` CPU failures and four `lease_expired` dead
letters had later successful replacements for the same assets and saved
preset revision. The replacements have the current implementation fingerprint
and complete checkpoint generations. These failures are historical records,
not uncovered processing work. Retain their checkpoints and provenance; do
not retry obsolete immutable plans or rewrite their fingerprints. Successful
jobs can retain prior failure metadata, so status must remain authoritative.

Six dashboard-resumed ML jobs retained their attempt history but were still
claimable: the claim predicate does not exclude them at the previous attempt
limit. No attempt counters or retry budgets were modified. Earlier cooperative
publication-lease losses appear in the ML worker log; their precise cause was
not captured. The worker has an independent heartbeat, so missing control polls
alone do not establish a cause. Current batch commits and heartbeats are healthy;
capture lock/heartbeat diagnostics if publication-lease loss recurs.

## Import identity

This section records the audit's initial recommendation. The subsequent user
decision adopted a 16 MiB prefix plus file size for new v2 imports; see the
[implemented policy and throughput investigation](inference-throughput-2026-12-06.md).

At the time of this audit, imports computed a full-file SHA-256, and processing
verified that checksum before reading the registered source. A bounded prefix hash had a
different contract: equal first 64 MiB and equal file length are useful
duplicate candidates, but do not prove equal remaining bytes. Recommended
future optimization: record a separately named/versioned 64 MiB prefix
fingerprint plus file length, and confirm a match using full content checksums
before skipping an exact duplicate. Do not relabel a prefix digest as a full
source checksum. Hash behavior was not changed in this audit.

## Validation

Seventeen focused PostgreSQL/ML tests passed, including migration discovery,
checkpoint indexability, durable handoff behavior and inference dispatch.
Live checks cover worker heartbeats, Oracle readiness, index validity, query
plans, batch commits and replacement ancestry. This backend-only change did
not require a visual acceptance pass or a worker restart.
