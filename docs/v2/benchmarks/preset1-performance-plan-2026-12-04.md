# Preset1 performance improvement plan

Compare against the stopped December 4 AVI profile using the same source,
Preset1 revision 6 (still the latest), exact model pin, correction support and
one Pelagia processing worker. Process the first **145 analyzed frames** and
finish ML for all 145, then cancel the isolated benchmark job deliberately.
The old run completed ML for only 144 frames; compare stage times per analyzed
frame and report the one-frame completion difference explicitly. Do not truncate
or rewrite the AVI, disable scientific stages, skip verification or promote the
partial asset as complete.

1. Reduce inner-loop control SQL: opt-in 250 ms polling in the preset recipe,
   with fresh reads at frame/publication/forced progress boundaries. Database
   publication continues to lock/fence the actual lease. Other handlers retain
   their current unthrottled behavior.
2. Publish projected observation/input rows with bounded setwise inserts and
   conflict verification. Preserve the atomic frame marker, deterministic IDs,
   metadata and rollback on mismatched retries.
3. Replace per-ROI ML resume queries with a checkpoint lookup. Reserve, update
   and persist evidence in bounded request transactions using setwise SQL while
   preserving input hashes, exact response correlation and stale-lease checks.
4. Honor the configured Oracle item limit up to its existing 64-item protocol
   bound and existing byte budget. Keep batch retry identities and canonical
   retained decode; compare actual predictions rather than assuming parity.
5. Batch scientific object PUTs using the existing Skerry API (250 objects /
   64 MiB aggregation), retaining per-object byte-for-byte readback. Bulk GET is
   unavailable; do not remove verification to improve a timing number.

Validate targeted control, transaction, resume, integrity and batching tests.
The benchmark records stage wall times, SQL calls by operation/table, batching,
worker/Oracle/PostgreSQL/storage CPU and RSS, host disk counters and shared PG
transaction/WAL deltas. Preserve baseline counter definitions and identify
changed observer overhead, shared-service activity and cache/cold-start effects.
Compare all image-product hashes and observation measurements for the common
145-frame prefix; compare model labels/input hashes and report any float drift.

Profile heuristic CPU work separately without changing its algorithm in this
pass. The earlier 0.85 s/frame refinement and 1.81 s/frame Oracle time mean SQL
and I/O improvements alone cannot establish 10–30 end-to-end fps. Measure the
actual improvement and use the remaining costs to prioritize the next pass.
