# Initial batched evidence trial (superseded): Preset1 memory and evidence retest — December 4, 2026

This trial identified a compatibility issue and is retained as investigation
evidence. The final implementation adds a narrow scalar fallback for ambiguous
neighbors and is retested in the [final report](preset1-memory-evidence-2026-12-04.md).

The same **145 analyzed and ML-completed frames / 11,702 ROIs** now take
**162.31 seconds**, versus **338.66 seconds** after the previous SQL/batching
pass: **2.09× faster**, with **52.1% less elapsed time**. E2E throughput rises
from **0.428 to 0.893 frames/s**. Worker lifetime peak RSS falls **12.5%**, from
**1,157.8 to 1,013.5 MiB**. The original stopped run took 595.37 seconds and
completed ML for 144 frames; elapsed time is now 3.67× lower, but memory remains
above that original run's 896.5 MiB peak.

**The 10–30 frames/s/worker target remains unmet.** Native ROI refinement alone
took 95.60 seconds for these frames. This is an informal shared-host comparison,
not a controlled attribution of each optimization or a production-scale claim.

## Implemented changes

- Routine scientific writes hash encoded bytes locally, record their lengths,
  and require complete nonempty store acknowledgements. Immediate byte-for-byte
  downloads are disabled by default. `verify_write=True` retains diagnostic
  verification; normal reads still validate hashes and array descriptors.
- Production recipes omit the source result copy and release their source
  snapshot after independent preprocessing exists. Expanding ROIs share one
  immutable processed frame, with independent writable crops. Explorer keeps
  its default source-return behavior. Decoder correction windows remain alive
  while neighboring frame calculations require them.
- Completed arrays/candidates/masks are released before ML. The exact bytes
  already encoded for storage pass to ML, avoiding another encode. Handoffs
  are capped at **32 MiB per frame**; overflow and resumed work use verified
  store reads. No full-asset payload cache is introduced.
- One CPU producer processes at most one next frame while the caller performs
  ordered ML batches. Memory admission reserves two handoff budgets. Stop is
  signaled before joining the producer; publication/projection keep their lease
  fences. Reused analysis retains its serial ownership path. A failed inference
  can leave one additional valid checkpoint for resume.
- Oracle clients are reused within a job and closed on success/failure/cancel.
  Injected clients retain caller ownership.
- In the separate **Oracle Builder** repo, classification serving now calls its
  existing exhaustive blocked `IdentityEvidenceIndex.packet_batch` once per
  prepared batch instead of a scalar full-index query per ROI. Input order,
  invalid-item correlation, reference identity and query self-exclusion remain
  intact. “Exhaustive” means every reference is searched; it does not promise
  bitwise equality between float32 GEMV and GEMM arithmetic.
- Oracle reports bounded prepare/model/evidence phase timings at batch scope,
  outside per-ROI scientific evidence, so future measurements can distinguish
  neural inference from reference search.

## Same-workload comparison

The AVI remains `data/import/test1/camera1-101-2025-06-27 00-05-29.471.avi`,
4,248,842,240 bytes, 2048×2048, with the same registered acquisition context.
Latest Preset1 remains **revision 6**, ID
`995b17e4-7fd0-4e12-b796-693964f27288`, config hash
`875b670c53a986635de538c7479988111827eb221158b1a547af9b678c79bbfa`.
The pinned classifier and all scientific processing settings are unchanged.

| Metric | Previous pass | This pass |
|---|---:|---:|
| Import preview | 1.700 s | 1.720 s |
| Registration | 1.668 s | 1.660 s |
| Worker execution | 335.214 s | 158.865 s |
| E2E | 338.658 s | **162.312 s** |
| Complete-frame E2E throughput | 0.428 fps | **0.893 fps** |
| Post-first-frame interval mean / p95 | 2.221 / 2.707 s | **0.997 / 1.400 s** |
| Client SQL execute + executemany calls | 9,416 | 9,670 |
| SQL round-trip wall spans | 35.28 s | 36.22 s |
| Object PUT requests / objects | 432 / 47,388 | 432 / 47,388 |
| Immediate object GET requests | 47,388 | **0** |
| Object upload payload | 202.8 MiB | 202.8 MiB |
| Oracle requests / ROIs | 281 / 11,702 | 281 / 11,702 |
| Worker lifetime peak RSS | 1,157.8 MiB | **1,013.5 MiB** |

Client SQL calls rise 2.7% in this pass, including independent producer/consumer
control checks; the earlier reduction from 247,034 calls remains largely intact.
Lower elapsed time here comes from overlapping work, removing readbacks and
batched evidence, rather than another SQL-count reduction.

| Inclusive worker span | Previous pass | This pass |
|---|---:|---:|
| Image analysis | 89.95 s | 102.78 s |
| Native ROI refinement | 83.99 s | 95.60 s |
| Product encode/store | 19.88 s | 9.46 s |
| Product publication | 14.21 s | 14.39 s |
| Review projection | 8.08 s | 8.55 s |
| ML checkpoint, including persistence | 193.88 s | 138.94 s |
| Oracle HTTP, nested inside ML | 163.15 s | 108.32 s |

CPU production and ML now overlap: **do not sum these spans**. Per-span process
CPU timers also include concurrent work in the other thread; use process-group
sampling or whole-worker CPU totals for resource comparisons. Native refinement
arithmetic was unchanged; its higher time illustrates contention/host variability.
This pass's server-reported phase totals are **0.47 s preparation, 30.27 s neural
model, 41.13 s evidence search**, across 281 resident batches. Model preparation,
protocol work, persistence and other overhead lie outside those phase timers.

Memory instrumentation observed **zero source arrays returned in completed
frame results**, **zero ML storage reloads**, a maximum **20.51 MiB** of retained
result arrays, and maximum **322.5 KiB** of encoded ROI handoff data per frame.
Those byte counters are not total working-set/RSS measurements. Weak-reference
regressions verify actual completed-array release before ML. Python/native
allocators and caches can retain freed allocations, so releasing objects does
not imply RSS immediately returns to startup levels. This bounded sample does
not establish constant RSS for a full movie or a long-lived multi-job worker.

## Scientific parity

Read-only comparison against the previous pass verifies:

- All **47,243 product descriptors** match exactly, including encoded hashes,
  references, dimensions, formats and storage metadata.
- All **11,702 ROI measurements** match exactly, including geometry, axes,
  direction, area, perimeter, intensities and refinement method.
- All **11,702 ML input hashes, primary classes, prototype classes, probability
  class sets and probability values** match exactly.
- Maximum prototype-similarity absolute difference is **7.75×10⁻⁷**; maximum
  similarity difference among common KNN neighbors is **9.54×10⁻⁷**.
- Ordered KNN neighbors differ for **21 / 11,702 ROIs**. Four records differ in
  one or more compared KNN summary fields. These arithmetic differences are
  recorded explicitly; full evidence-packet bitwise parity is not claimed.

The 21 mismatches comprise 17 reorderings of the same five neighbors and four
rank-five membership swaps. Two swaps change minority-label counts; strongest
labels and agreement remain unchanged. One support margin changes materially,
**0.400130→0.200178**, despite the rank-five/six score gaps being only
2.27×10⁻⁸–3.83×10⁻⁷ under a float64 diagnostic calculation. This is why the
initial optimization was not accepted as the final compatibility behavior.

See [machine-readable parity](preset1-memory-evidence-initial-2026-12-04-parity.json).
The comparison script checks neighborhood identities/order and label summaries
in addition to the prior image/measurement/class checks.

## CPU, PostgreSQL and disk

CPU percentages use **100% = one occupied logical CPU**. PostgreSQL/storage are
shared process groups. RSS sums for PostgreSQL repeat shared pages.

| Process group | Previous mean / p95 CPU | Current mean / p95 CPU | Previous / current peak sampled RSS |
|---|---:|---:|---:|
| Worker | 40.2% / 84.4% | 82.8% / 95.8% | 1.13 / 0.99 GiB |
| Oracle control + resident | 42.9% / 85.4% | 55.6% / 99.8% | 4.56 / 4.64 GiB |
| PostgreSQL | 14.5% / 20.0% | 20.7% / 30.3% | 2.07 / 2.07 GiB |
| Skerry | 1.2% / 3.1% | 1.0% / 1.3% | 0.70 / 0.70 GiB |

Higher mean utilization accompanies a shorter run. Sample-boundary CPU totals
for this run are approximately **134.2 worker, 89.5 Oracle, 33.5 PostgreSQL and
1.6 Skerry CPU-seconds**. Host mean CPU is 15.3%. GPU/Metal usage and allocations
are not measured separately.

| Shared / host metric | Previous | Current |
|---|---:|---:|
| Database committed transactions | 12,228 | 7,799 |
| Database updated tuples | 14,547 | 13,109 |
| Benchmark relation-size growth | 368.9 MiB | 369.5 MiB |
| Cluster WAL bytes | 1,345.2 MiB | 398.5 MiB |
| Cluster WAL full-page images | 216,541 | 573 |
| Whole-host disk written | 3.22 GiB | 1.36 GiB |
| Whole-host disk read | 0.25 GiB | 0.025 GiB |
| Host write rate median / p95 | 4.60 / 13.60 MiB/s | 3.75 / 14.11 MiB/s |

These counters **do not establish attributed physical-write improvement**.
The new run records zero completed-checkpoint increments and 725 checkpointer
buffers written; checkpoints may span snapshot boundaries. Its WAL LSN advance
is 400.2 MiB. The much smaller FPI population and shorter shared-server exposure
limit comparison with the prior trial. No database tuning was applied. The
prior WAL regression remains an attributed-investigation requirement.

## Method and validation

Actual import/register/submit route handlers execute through in-process ASGI,
followed by one production worker, real PostgreSQL/Skerry and a fresh isolated
Oracle runtime/catalog snapshot. Browser/login/network latency is excluded.
Schema/service setup is outside timing; model preparation and cold process
inference startup are inside timing. The kernel/filesystem caches are not
flushed. Existing background services remain running; only benchmark-owned
Oracle services were stopped afterward. Full tests finished before this trial.

The full original AVI remains the source and correction context. To prevent
one-frame lookahead from analyzing extra frames, the harness bounds the producer
to 145 frames and deliberately cancels its isolated job after ML frame 145.
It does not fabricate a shortened-file EOF or promote an incomplete asset.
146 frames are decoded for correction support, versus 147 in the previous
ML-boundary-only cancellation. Product parity confirms unchanged analyzed pixels.
The deliberately cancelled population is not evidence of whole-asset completion.

Validation: **1,408 backend tests passed, 5 skipped**; Oracle focused/broader
tests passed **27 cases** with three unrelated TensorFlow warnings. New coverage
checks shared read-only frame ownership, source/result release, canonical-byte
validation, opaque store acknowledgements, optional diagnostic readback, client
ownership, bounded overlap, producer exceptions, cancellation and ML resume.
A real 3-frame smoke preceded the 145-frame trial. No existing project schema
was migrated or existing service restarted. No UI changes were made.

Artifacts: [summary/manifest](preset1-memory-evidence-initial-2026-12-04.json),
[samples CSV](preset1-memory-evidence-initial-2026-12-04.csv),
[resource chart](preset1-memory-evidence-initial-2026-12-04-resources.png),
[SVG](preset1-memory-evidence-initial-2026-12-04-resources.svg),
[comparison](preset1-memory-evidence-initial-2026-12-04-comparison.json).
Implementation hashes include the Pelagia pipeline and Oracle serving/index
files. Raw ignored data remains under `tmp/preset1-profile/memory-145`.

The next performance boundary is unchanged CPU refinement, followed by
reference-index search and protocol/persistence overhead. Reaching 10–30 fps
will require changes beyond this storage/lifetime/overlap pass, with the same
scientific parity checks.
