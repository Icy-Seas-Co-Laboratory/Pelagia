# Heuristic v2b implementation and benchmarks — December 4, 2026

`heuristic_v2b` is implemented as a separately selectable method. It preserves
v2's scientific parameters and outputs while reducing repeated CPU work.
**Refinement was 1.61× faster in repeated CPU-only trials and 1.74× faster in
the full 145-frame run.** End-to-end elapsed time improved **4.3%**, from
**165.94 to 158.77 seconds**. Worker CPU consumption fell about **25.1%**;
ML/persistence now dominate the overlapped pipeline. The 10–30 fps target remains
unmet: this run achieved **0.913 fps**.

## Implemented scope

The first three [profile priorities](heuristic-v2-profile-2026-12-04.md) are
implemented without changing threshold schedules, growth limits, seed identity,
competition, selection scores or protected-hole semantics:

- Exact 511-bin boundary-drop histograms for uint8 images replace repeated
  general-purpose median/percentile work. Other types and nonfinite controls
  retain the general calculation path. Both quantiles and coverage reuse one
  cumulative histogram. Orientation is calculated only for the selected mask.
- Threshold connectivity and boundary scoring use the permitted-region bounding
  box plus a one-pixel halo. Noise estimation, competitor distances, original
  image-edge context and final full-crop hole filling retain v2 semantics.
- A component-label boolean lookup replaces generic membership testing.
  Invariant masks are precomputed, rejected boundaries avoid unused recovery/
  diffuse calculations, and unchanged nested masks reuse metrics while still
  evaluating every threshold's stability and selection rules.

The tested erode/boundary-coordinate traversal was not selected: its first
variant slowed representative small working crops by about 4–5%; a broadcast
variant improved compact masks but worsened dense checkerboards. The released
method uses local slices rather than adding data-dependent traversal or a new
compiled dependency. ROI parallelism and a connectivity-tree rewrite are outside
this implementation.

Provenance identifies `heuristic_v2b`, algorithm version **1**, and
`heuristic_v2b_audit`. It uses the existing `v2_*` fields. Preset capabilities,
Explorer/in-memory execution, workers, direct ROI API, OpenAPI and generated
client support the new method. The implementation fingerprint now includes the
new source module, with a regression test ensuring changes invalidate reuse.
Existing v2 code/defaults/presets were not changed or promoted automatically.

## Paired CPU refinement experiment

Ten original source frames / **727 ROIs**, with original three-frame flatfield
context and Preset1 revision 6 settings. Preprocessing/segmentation, fixture
copies, measurements/parity serialization and storage/ML are outside the timer.
Both methods warm on the first fixture; method order alternates across three
repetitions. No cProfile instrumentation is enabled.

| Trial | v2 | v2b |
|---|---:|---:|
| 1 | 5.231 s | 3.306 s |
| 2 | 5.212 s | 3.231 s |
| 3 | 5.195 s | 3.226 s |
| Median | **5.212 s** | **3.231 s** |

The median reduction is **38.0%**, speedup **1.61×**. Masks, ROI images,
measurements, selected thresholds and every audit value match exactly in every
trial. [Kernel JSON](heuristic-v2b-2026-12-04-kernel.json) includes settings,
methodology and source hashes. Reproduce with
`scripts/benchmark_heuristic_v2b.py --manifest <baseline-manifest> --output <new-json> --frames 10 --repeats 3`.

## Fresh end-to-end comparison

Each run processes the same **145 analyzed / 145 ML-completed frames and
11,702 ROIs** from
`data/import/test1/camera1-101-2025-06-27 00-05-29.471.avi`. Source checksum:
`426f3b6abd7b1d9303f0375007ebf18b417f864b55c8a154c5b701385b89ec11`.
Baseline: latest Preset1 **revision 6**, ID
`995b17e4-7fd0-4e12-b796-693964f27288`. Candidate: a real **revision 7**, ID
`520e4e8f-09fa-4014-9e1f-8881b5d8a0eb`, created only inside the candidate's
isolated schema, changing **only `roi_refinement.method`** to `heuristic_v2b`.
Its configuration hash is
`062cdbe8998cd5319ad74cfd19e5d07ef57f379f9c29ea8fb174425cae06c65d`.
The source project's Preset1 remains revision 6.

One production worker uses real PostgreSQL, Skerry and a freshly restarted
benchmark-owned Oracle runtime for each trial. Oracle code, pinned model,
parameters and request limits are identical. Cold model startup is timed;
service/schema setup is outside timing. Existing services stay running and OS
caches are not flushed. Tests/builds finish before the timed runs. Both decode
146 source frames for unchanged correction support, then deliberately cancel
their isolated jobs after ML frame 145; no partial asset is promoted or fake EOF
substituted. These are sample-completion measurements.

| Metric | v2 | v2b |
|---|---:|---:|
| Import preview / registration | 1.682 / 1.658 s | 1.668 / 1.671 s |
| Native ROI refinement | **95.067 s** | **54.594 s** |
| Image analysis including refinement | 102.401 s | 61.736 s |
| Worker execution | 162.530 s | 155.339 s |
| E2E | **165.938 s** | **158.767 s** |
| E2E throughput | 0.874 fps | 0.913 fps |
| Post-first-frame interval mean / p95 | 1.010 / 1.436 s | 0.972 / 1.195 s |
| Worker CPU, sample-boundary total | 134.29 CPU-s | 100.65 CPU-s |
| Worker CPU mean / p95 (100% = one core) | 81.2% / 95.3% | 63.3% / 87.0% |
| Worker lifetime peak RSS | 979.7 MiB | 1,007.2 MiB |
| Client SQL commands | 9,676 | 9,683 |
| Oracle requests / items | 281 / 11,702 | 281 / 11,702 |
| Object PUT requests / objects | 432 / 47,388 | 432 / 47,388 |
| Immediate blob GETs / ML store reloads | 0 / 0 | 0 / 0 |

Refinement time falls **42.6%**, but its saved 40.47 seconds cannot be subtracted
from E2E: CPU and ML already overlap. ML checkpoint spans are **144.50 → 148.94 s**,
Oracle HTTP **114.06 → 112.51 s**, and client SQL round trips **36.19 → 46.74 s**.
Publication/projection spans are **14.38/8.80 → 15.62/12.75 s**. They overlap and
include client round trips and scheduling, rather than pure server execution.
The SQL wall-time increase warrants investigation of waits/contention and shared
host conditions before attributing E2E differences solely to the algorithm.
Candidate server phases total **29.86 s model, 45.47 s evidence and 0.48 s
preparation**, essentially unchanged from baseline. A future performance pass
should address ML batch utilization, protocol/persistence and SQL latency.

**RSS did not improve** in this pair; it rose 2.8%. Smaller temporary arrays and
lower CPU do not imply an immediate allocator/RSS reduction. This sample does
not establish steady memory across full movies or long-lived workers.

## Scientific parity

[Read-only parity JSON](heuristic-v2b-2026-12-04-parity.json) verifies:

- All **47,243 product descriptors** match exactly: hashes, references, encodings,
  shapes and storage metadata. No missing/extra products.
- All **11,702 measurement values** match exactly. The method provenance changes
  from `heuristic_v2` to `heuristic_v2b` for exactly those rows; the comparison
  reports that intended difference separately.
- All **11,702 normalized refinement audits** match exactly, including selected
  thresholds, counts, scores, orientation and hole ownership.
- All **11,702 common ML input hashes, classes, probability values, prototype
  scores, ordered KNN identities, support and margin values** match exactly.
  Same 371 legacy numerical-compatibility fallbacks in both Oracle runs; the
  separately recorded tie-aware-evidence requirement is unchanged by this work.

## Shared resources and limits

Oracle CPU totals are **93.92 → 93.61 CPU-s**, PostgreSQL **37.55 → 32.81 CPU-s**,
Skerry **1.56 → 1.59 CPU-s**. These groups include the scope described in the
resource summaries; PostgreSQL RSS repeats shared pages. GPU/Metal usage is not
separately measured. One-Hz samples can miss short peaks.

Shared database commits are **7,948 → 7,717**. Cluster WAL is approximately
**1,021 → 532 MiB**, full-page images **149,358 → 19,243**; whole-host writes
**2.17 → 1.48 GiB**. Each window includes a requested/completed checkpoint, with
different write histories and checkpoint boundary effects. These figures do not
establish attributed write-amplification improvement. No server tuning or SQL
batching change was made. This is one sequential E2E pair on a shared host, not
a controlled confidence interval or a production-readiness claim.

## Validation and artifacts

Full backend suite: **1,447 passed, 5 skipped**. After the final fingerprint and
parity-test additions, **80 focused checks** passed. Combined v2/v2b parity suite:
**43 passed**, including genuine uint8 fast-path execution, uint16/float fallback,
NaN/Inf, disconnected seeds, diagonal paths, crop edges, competition, protected
holes, plateaus, nonfinite controls and source immutability. Additional exploratory
checks covered 903 randomized mask/audit fixtures and 5,000 boundary-metric cases.
Contracts check, Svelte check (zero errors/warnings), production web build,
compile and whitespace checks pass. New method selection is backend tested;
live browser interaction was not rerun. No existing installation migration or
service restart was required. Only benchmark-owned Oracle services were stopped.

- [Baseline summary/manifest](heuristic-v2b-2026-12-04-baseline.json),
  [CSV](heuristic-v2b-2026-12-04-baseline.csv),
  [resource chart](heuristic-v2b-2026-12-04-baseline-resources.png)
- [V2b summary/manifest](heuristic-v2b-2026-12-04-candidate.json),
  [CSV](heuristic-v2b-2026-12-04-candidate.csv),
  [resource chart](heuristic-v2b-2026-12-04-candidate-resources.png)
- [Comparison JSON](heuristic-v2b-2026-12-04-comparison.json)

Raw local runs remain in `tmp/preset1-profile/v2b-baseline-145` and
`tmp/preset1-profile/v2b-candidate-145`. The AVI harness's
`--refinement-method heuristic_v2b` creates the isolated method-only revision;
both summaries record implementation hashes verified against the final files.
