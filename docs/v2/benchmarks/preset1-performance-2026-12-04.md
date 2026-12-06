# Preset1 performance retest — December 4, 2026

The same **145-frame analysis window** now takes **338.66 s**, compared with
**595.37 s** previously: **1.76× faster, 43.1% less elapsed time**. All 145 frames
now finish ML; the stopped baseline finished ML for 144. Complete-frame E2E
throughput rises from **0.242 to 0.428 fps**. This remains substantially below the
requested **10–30 fps/worker** target.

The same source AVI, latest Preset1 revision **6**, preset hash, pinned classifier,
scientific settings and acquisition facts were used. One Pelagia worker executes
the actual import → register → submit → process → ML → persist path in a fresh
schema. The original full AVI is hashed and decoded with its full correction
context; no shortened movie or fake EOF is substituted. At the 145th completed
ML checkpoint the harness deliberately cancels its isolated job. No incomplete
asset is promoted as a complete generation. The extra decoded frame (147 vs 146)
is read-ahead at this later stop boundary.

## Implemented changes

The [plan](preset1-performance-plan-2026-12-04.md) was implemented:

- Recipe control checks coalesce within **250 ms**; frame/publication boundaries
  and forced updates read fresh controls. Publication transactions retain lease
  locks/fences, and other handlers retain unthrottled defaults.
- Product publication batches **256 rows / ~1 MiB**; Review lineage/observation
  insertion and exact conflict verification use bounded set-wise SQL. A complete
  frame and its marker remain one atomic transaction.
- ML uses one completed-observation lookup per checkpoint, set-wise reservation,
  outcome updates and evidence insertion, retaining exact request/input identity,
  project scope, label mapping and retry behavior.
- Oracle batching honors the existing configured **64-item** maximum and
  **32 MiB** input budget. Requests fell from **439** (438 complete, one reserved)
  to **281** completed requests. Mean items/request rose from **26.7 to 41.6**.
- Scientific object PUTs use existing **250-object / 64 MiB** batches. All
  **47,388 objects** still receive individual byte-for-byte readback checks.

## Timing and SQL activity

| Metric | Baseline | Retest |
|---|---:|---:|
| Import preview | 2.869 s | 1.700 s |
| Registration | 2.667 s | 1.668 s |
| Worker execution | 589.755 s | 335.214 s |
| E2E registration/processing window | 595.368 s | 338.658 s |
| SQL execute + executemany calls | 247,034 | **9,416** |
| Client SQL calls / analyzed frame | 1,703.7 | **64.9** |
| SQL call wall spans, including round trips | 97.61 s | **35.28 s** |
| Shared database committed transactions | 139,150 | **12,228** |
| Shared database updated tuples | 16,411 | **14,547** |
| Object PUT HTTP requests | 47,388 | **432** |
| Object GET HTTP requests | 47,388 | 47,388 |
| Object payload bytes, each direction | 202.8 MiB | 202.8 MiB |

Client SQL calls fell **96.2%**, and shared committed transactions fell **91.2%**.
Rows still need durable storage: benchmark-schema size growth remained about
367.4 versus
368.9 MiB.
Calls are client-visible commands, not a count of SQL executed internally by
triggers. Shared server counters include the monitor and unrelated services.

| Worker component | Baseline | Retest |
|---|---:|---:|
| ML including Oracle/persistence | 330.34 s | 193.88 s |
| Image analysis including refinement | 133.20 s | 89.95 s |
| Product encode/store/verify | 79.98 s | 19.88 s |
| Product checkpoint publication | 20.13 s | 14.21 s |
| Review projection | 10.07 s | 8.08 s |
| Source-frame storage | 2.55 s | 1.68 s |
| Oracle prediction (nested in ML) | 261.80 s | 163.15 s |

These spans overlap; the Oracle and SQL spans must not be added to the outer
worker categories. The refinement algorithm was unchanged, yet its measured
native span also fell from **123.89 to 83.99 s**. That improvement is evidence of
run/cache/host variability, not an algorithm speedup from this patch. This is an
informal before/after observation, not a controlled estimate of each change's
causal contribution.

Post-startup complete-frame intervals: mean **3.891 → 2.221 s**, median
**3.917 → 2.231 s**, p95 **4.788 → 2.707 s**.

## Scientific parity

Read-only comparison of both isolated schemas verified:

- **47,243 image/mask product descriptors** match exactly, including payload
  references, byte hashes, encodings, dimensions and storage metadata.
- All **11,702 ROI measurement records** match, including boxes, area,
  perimeter, major/minor axes, direction, intensity and refinement method.
- All **11,677 common ML records** have identical input hashes, primary classes,
  prototype classes and probability class sets.
- Maximum absolute probability drift: **4.17×10⁻⁷**; maximum prototype-similarity
  drift: **1.19×10⁻⁷**, consistent with changed floating-point batch arithmetic.
- The retest completes the **25 additional evidence records** that were reserved
  but uncommitted when the baseline was stopped.

See [parity JSON](preset1-performance-2026-12-04-parity.json). The comparison is implemented by
`scripts/compare_preset_avi_profiles.py` and does not modify either schema.

## CPU, memory, disk and WAL

CPU uses **100% = one occupied logical CPU**. Each cell is baseline / retest;
PostgreSQL and storage groups include other local work. PostgreSQL summed RSS
repeats shared pages and is not unique physical RAM.

| Process group | Mean CPU | p95 CPU | Peak sampled RSS |
|---|---:|---:|---:|
| Pelagia worker | 38.8% / 40.2% | 92.8% / 84.4% | 0.88 / 1.13 GiB |
| Oracle control + resident | 39.8% / 42.9% | 77.9% / 85.4% | 3.80 / 4.56 GiB |
| PostgreSQL shared server | 15.7% / 14.5% | 30.6% / 20.0% | 1.66 / 2.07 GiB |
| Skerry shared processes | 1.7% / 1.2% | 6.9% / 3.1% | 0.70 / 0.70 GiB |

Worker lifetime peak RSS increased from **896.5 to 1,157.8 MiB**. Larger batches
trade memory for fewer round trips; the retest does not demonstrate a memory
reduction. The worker did not exhaust host memory. Resource samples are one-Hz
and can miss short peaks; GPU/Metal allocations are not separately measured.

**Write load did not improve in this shared-server trial.** Cluster WAL increased
from **441.5 MiB to 1,345.2 MiB**, and full-page images rose from **6,754 to
216,541**. Whole-host disk counters showed **2.81 → 3.22 GiB written** and
**10.53 → 0.25 GiB read**. Complete-interval median write rate was
**2.30 → 4.60 MiB/s**, with p95 **12.66 → 13.60 MiB/s**.

These counters are not attributable to this job alone. PostgreSQL has checksums
and full-page writes enabled, WAL compression disabled, a 300-second checkpoint
interval and a 1 GiB max WAL setting. The much higher full-page-image count needs
an attributed WAL/checkpoint investigation before claiming lower physical write
churn. The harness now records WAL LSN/checkpointer snapshots for future trials;
this run predates those extra fields. No server tuning was applied.

The much lower physical read counter also reflects cached source/model data and
content-addressed blob reuse; logical source hashing and payload verification
were retained. Existing background services remained running. The retest used an
isolated snapshot of Oracle's catalog and a freshly restarted resident runtime;
first model preparation/prediction remained inside timing. Full test execution
finished before the timed 145-frame run. The old run used an earlier v2 database
schema, while this run includes current lifecycle/integrity triggers. The newer
profiler throttles progress-file rewrites and adds SQL target classification.
These differences limit causal attribution.

## Remaining bottlenecks and next work

ML checkpoint work still consumes **193.88 s**, and unchanged refinement
**83.99 s**. Reducing SQL alone cannot reach 10–30 fps.

A read-only audit of the separate Oracle Builder repo found that 64-item requests
already form a fixed **128×128×1 tensor batch** and one classifier forward pass;
heterogeneous ROI shapes do not force per-item model calls. However, resident
serving then invokes scalar exact identity evidence once per ROI over a
**285,716×256** reference index. An existing blocked `packet_batch` implementation
has scalar-parity tests and is used offline, but serving does not use it.

The next high-value Oracle change is to call that exact batch method once per
resident batch, preserve neighbor ordering/self-exclusion/labels, and expose
phase timers for preparation, model execution and identity evidence. This needs
a separately scoped change in Oracle Builder. Afterwards, profile refinement's
boundary scoring (the single-frame CPU profile spends most time there) and
consider bounded phase overlap. Approximate neighbors or omitted evidence would
change scientific semantics and require explicit versioned contracts.

Separately, attribute WAL using saved LSNs and statement-level WAL profiles in an
isolated workload before selecting write-amplification changes. This retest
establishes reduced client SQL/transaction activity, not lower WAL/disk writes or
production capacity.

## Validation and reproduction

Full backend suite: **1,399 passed, 5 skipped**. Final product-publication and
projection suites: **25 passed** after the last batching change. Final combined
processing/control/I/O/ML regression suite: **106 passed**.
The tests cover SQL call growth by chunks, exact replay, mismatch rollback,
stale leases, project scope, byte-budget batching and readback corruption.

```bash
.venv/bin/python scripts/benchmark_preset_avi.py \
  --input 'data/import/test1/camera1-101-2025-06-27 00-05-29.471.avi' \
  --project test1 --preset Preset1 --frame-limit 145 \
  --output tmp/preset1-profile/fresh-run --oracle-pids '<control-pid>,<resident-pid>'
.venv/bin/python scripts/summarize_preset_avi_profile.py tmp/preset1-profile/fresh-run
.venv/bin/python scripts/compare_preset_avi_profiles.py \
  tmp/preset1-profile/run1 tmp/preset1-profile/fresh-run --frames 145
```

[Before/after comparison](preset1-performance-2026-12-04-comparison.png),
[resource plots](preset1-performance-2026-12-04-resources.png), [vector plots](preset1-performance-2026-12-04-resources.svg),
[time series](preset1-performance-2026-12-04.csv), [summary/provenance](preset1-performance-2026-12-04.json), and
[comparison data](preset1-performance-2026-12-04-comparison.json). Raw samples/logs remain under ignored
`tmp/preset1-profile/perf-145`. Only benchmark-owned Oracle processes were stopped;
pre-existing Pelagia/PostgreSQL/Skerry services were left running. Both benchmark
schemas and their checkpoints remain available. No existing installation schema
was migrated for this retest.
