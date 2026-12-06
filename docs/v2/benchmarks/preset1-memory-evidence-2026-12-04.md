# Preset1 memory and batched evidence — December 4, 2026

The final **145-frame / 11,702-ROI** run takes **164.17 seconds**, versus
**338.66 seconds** after the previous SQL/batching pass: **2.06× faster**, with
**51.5% less elapsed time**. Worker lifetime peak RSS falls **15.5%**, from
**1,157.8 to 978.7 MiB**. All checked product descriptors, ROI measurements,
classifier/prototype classes, probabilities, ordered KNN identities and label
summaries match the previous pass. Numeric similarity/support drift remains
below 0.000001.

**Throughput is 0.883 frames/s E2E, below the requested 10–30 frames/s/worker.**
Post-first-frame intervals average 1.011 seconds. Native ROI refinement alone
takes 94.61 seconds, so this pass does not remove the major CPU bottleneck.
Relative to the original 595.37-second stopped run, elapsed time is 3.63× lower;
that run completed ML for 144 frames and had a lower 896.5 MiB memory peak.

## Implementation

- Routine scientific writes retain local encoded-byte SHA-256/length descriptors
  and complete store acknowledgements, while avoiding immediate downloads.
  `verify_write=True` remains diagnostic; normal reads still verify checksums,
  dimensions, dtype and decoding bounds.
- Production omits the source result copy and releases its internal source
  snapshot after independent preprocessing. Expanding ROIs share one immutable
  full processed frame; writable crops remain independent. Explorer retains its
  default source-return behavior. Decoder correction windows retain source
  frames only while neighboring calculations need them.
- Completed arrays, masks and candidate state are released before ML. Exact
  stored encoded ROI bytes pass directly to ML, bounded to **32 MiB per frame**.
  Overflow and resumed processing use verified store reads.
- A single CPU producer can process **one next frame** while ordered ML runs in
  the caller. Admission reserves two handoff budgets. Stop precedes producer
  join; decoder/client cleanup and publication lease fences remain intact. A
  failed inference can leave one extra valid resumable checkpoint. Reused
  analysis retains its serial ownership path.
- Owned Oracle clients are reused per job and closed on every exit; injected
  clients retain caller ownership. Neural inference keeps its existing bounded
  batching and GPU/service boundary.
- Oracle Builder classification serving uses its existing exhaustive blocked
  reference search, rather than one full-index scalar call for every ROI.
  Bounded batch diagnostics separate preparation, model and evidence timing.

The first batched trial exposed near-tied KNN reorderings and two minority-label
count changes, including one material support-margin change. It was investigated
and superseded, rather than accepted as complete parity. The final implementation
retains a sixth candidate for five-neighbor queries and uses the prior **whole
scalar packet** if an adjacent top-k/boundary score gap is ≤ **2e-6**. This is an
empirical numerical-compatibility trigger, not a scientific definition of a tie
or a platform-independent floating-point error bound. UUID exclusion remains
intact. **371/11,702 queries (3.17%)** take this fallback; 96.83% use batched
evidence. Neural inference remains batched for all valid inputs.

The [initial trial](preset1-memory-evidence-initial-2026-12-04.md) and
[near-tie audit](preset1-memory-evidence-initial-2026-12-04-knn-audit.json)
preserve the investigation and its measured limits.

## Same-workload results

Same source: `data/import/test1/camera1-101-2025-06-27 00-05-29.471.avi`,
4,248,842,240 bytes, 2048×2048. Latest Preset1 remains **revision 6**, ID
`995b17e4-7fd0-4e12-b796-693964f27288`, config hash
`875b670c53a986635de538c7479988111827eb221158b1a547af9b678c79bbfa`.
All scientific settings, acquisition facts and pinned classifier are unchanged.

| Metric | Previous pass | Final pass |
|---|---:|---:|
| Import preview / registration | 1.700 / 1.668 s | 1.719 / 1.649 s |
| Worker execution | 335.214 s | 160.731 s |
| E2E | 338.658 s | **164.165 s** |
| Complete-frame E2E throughput | 0.428 fps | **0.883 fps** |
| Post-first-frame interval mean / p95 | 2.221 / 2.707 s | **1.011 / 1.410 s** |
| Client SQL execute + executemany calls | 9,416 | 9,675 |
| SQL round-trip wall spans | 35.28 s | 36.06 s |
| Object PUT requests / objects | 432 / 47,388 | 432 / 47,388 |
| Object upload payload | 202.8 MiB | 202.8 MiB |
| Immediate object GET requests | 47,388 | **0** |
| Oracle requests / ROIs | 281 / 11,702 | 281 / 11,702 |
| Worker lifetime peak RSS | 1,157.8 MiB | **978.7 MiB** |

SQL calls rise 2.8%, including separate producer/consumer control checks. The
earlier reduction from 247,034 calls remains largely intact. This pass improves
overlap, storage reads and evidence calculation rather than further reducing SQL.

| Inclusive span | Previous pass | Final pass |
|---|---:|---:|
| Image analysis | 89.95 s | 101.84 s |
| Native ROI refinement | 83.99 s | 94.61 s |
| Product encode/store | 19.88 s | 9.93 s |
| Product publication / Review projection | 14.21 / 8.08 s | 14.23 / 8.78 s |
| ML including persistence | 193.88 s | 142.75 s |
| Oracle HTTP, nested inside ML | 163.15 s | 112.27 s |

These spans overlap and must not be summed. Per-span process CPU timers include
other concurrent threads; use whole-process sampling/totals for CPU attribution.
Refinement arithmetic is unchanged: its increased time illustrates contention
and host variability. Server-reported batch phases total **0.47 s prepare,
30.20 s neural model, 45.29 s evidence**, excluding startup, protocol and durable
persistence overhead outside those timers.

## Memory and scientific checks

The run returns **zero source arrays in completed frame results**, performs
**zero ML storage reloads**, retains at most **20.51 MiB** of result arrays and
**322.5 KiB** of encoded ROI handoff data per frame. These are array/payload
counters, not RSS or a complete working-set estimate. Weak-reference tests
verify completed-array release before ML. Freed Python/native allocations can
remain in allocator caches; this sample does not establish constant RSS across
full movies or long-lived multi-job workers.

Read-only [parity comparison](preset1-memory-evidence-2026-12-04-parity.json):

- **47,243 product descriptors** and **11,702 ROI measurement rows** match exactly.
- All **11,702 ML input hashes, primary/prototype classes, probability class
  sets and probability values** match exactly.
- All ordered KNN UUIDs/labels, nearest identities, label counts, strongest
  labels, agreement, k and metric match. No missing or extra evidence rows.
- Maximum absolute drift: KNN similarity **9.54e-7**, prototype similarity
  **7.75e-7**, weighted support **9.19e-8**, support margin **1.84e-7**.

This confirms the measured workload; it does not promise bitwise floating-point
equality across platforms or every possible near-tie input.

## CPU, PostgreSQL and disk

CPU uses **100% = one occupied logical CPU**. PostgreSQL/storage process groups
include other work. PostgreSQL summed RSS repeats shared pages.

| Group | Previous mean / p95 CPU | Current mean / p95 CPU | Previous / current peak sampled RSS |
|---|---:|---:|---:|
| Worker | 40.2% / 84.4% | 81.6% / 95.3% | 1.13 / 0.96 GiB |
| Oracle | 42.9% / 85.4% | 57.2% / 98.2% | 4.56 / 4.57 GiB |
| PostgreSQL | 14.5% / 20.0% | 20.1% / 27.2% | 2.07 / 1.79 GiB |
| Skerry | 1.2% / 3.1% | 1.0% / 1.3% | 0.70 / 0.70 GiB |

Current sample-boundary CPU totals: **134.0 worker, 93.3 Oracle, 33.0 PostgreSQL,
1.6 Skerry CPU-seconds**. Host mean CPU is 15.1%. GPU/Metal usage and allocations
are not measured separately. Higher mean utilization accompanies shorter runtime.

| Shared / whole-host metric | Previous | Current |
|---|---:|---:|
| Database committed transactions / updated tuples | 12,228 / 14,547 | 7,878 / 13,164 |
| Benchmark relation-size growth | 368.9 MiB | 369.1 MiB |
| Cluster WAL | 1,345.2 MiB | 398.5 MiB |
| Cluster WAL full-page images | 216,541 | 615 |
| Host disk written / read | 3.22 / 0.25 GiB | 1.27 / 0.10 GiB |
| Host write rate median / p95 | 4.60 / 13.60 MiB/s | 3.63 / 20.93 MiB/s |

These observations **do not establish attributed physical-write improvement**.
The final run records one timed checkpoint, zero completed-checkpoint increments
and 847 checkpointer buffers written; checkpoints can span snapshot boundaries.
WAL LSN advance is 400.0 MiB. Fewer full-page images and shorter shared-server
exposure limit comparison with the prior run. No database tuning was applied.
The prior WAL regression still requires an attributed investigation.

## Method and acceptance

One production Pelagia worker executes actual import/register/submit handlers
through in-process ASGI and uses real PostgreSQL, Skerry and an isolated fresh
Oracle runtime/catalog snapshot. Login/browser/network latency is excluded;
service/schema setup is outside timing, model preparation and cold inference
process startup inside timing. Filesystem/kernel caches are not flushed.
Existing background services remain running. Only benchmark-owned Oracle
services were stopped afterward. Tests finished before the timed trial.

The full AVI remains the source/correction context. The harness bounds production
to 145 analyzed frames, then deliberately cancels its isolated job after ML
frame 145. 146 frames are decoded for support, versus 147 at the prior
ML-boundary-only cancellation. No shortened-file EOF is fabricated and no
incomplete asset is promoted. Exact product parity confirms unchanged analyzed
pixels. This is sample completion, not full-asset success.

Validation: **1,408 backend tests passed, 5 skipped**; **35 Oracle tests passed**
after the compatibility fix (index, bundle contracts, resident and transport).
Coverage includes shared read-only ownership, source/result release, canonical
payload validation, acknowledgements/diagnostic readback, client ownership,
bounded overlap, exceptions, cancellation/resume and adversarial near ties.
Initial real 3-frame and 145-frame trials preceded the final 145-frame retest.
Implementation hashes match the final files. Compile and whitespace checks pass.
No existing project schema was migrated or existing service restarted; no UI
acceptance claim is added.

Artifacts: [summary and manifest](preset1-memory-evidence-2026-12-04.json),
[samples CSV](preset1-memory-evidence-2026-12-04.csv),
[resource PNG](preset1-memory-evidence-2026-12-04-resources.png),
[SVG](preset1-memory-evidence-2026-12-04-resources.svg),
[comparison JSON](preset1-memory-evidence-2026-12-04-comparison.json).
Raw ignored data: `tmp/preset1-profile/memory-compat-145`.

Next performance work should target unchanged CPU refinement, then reference
search and protocol/persistence overhead, preserving these scientific checks.
