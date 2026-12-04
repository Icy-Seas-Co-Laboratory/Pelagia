# Explorer session reuse characterization — 2026-12-02

This is a bounded synthetic characterization of the interim worker-owned RAM
runtime. It is not production-scale acceptance, a latency SLO, or evidence that
real user datasets, codecs, correction fields, Oracle inference, multi-process
routing, or production concurrency are ready.

## Method

The run used generated `uint8` BMP images at 512², 1024², and 2048² pixels,
containing respectively 16, 64, and 256 isolated bright squares. Registration
facts were `area_scan` and bright foreground. Each size used a fresh scoped
session and the production preprocessing/segmentation path plus identity
refinement. No user asset, movie, database product, blob product, or Oracle
service was used. Workers were explicitly evicted in `finally` blocks. The
three upstream-view measurements were repeated with the same fixture and
preceding edit sequence after the final response-visibility filter was applied;
the other rows are from the initial bounded run.

For each size the sequence was:

1. cold full execution;
2. refinement-only parameter edit;
3. segmentation threshold edit;
4. preprocessing-only upstream view;
5. full view restored from the preserved deepest coherent chain.

Host: macOS 26.7.3 arm64, Python 3.12.2, OpenCV 4.13.0, NumPy 2.4.6,
16 logical/physical CPUs and 128 GiB total RAM. The exact inspectable records
are in [explorer-session-reuse-2026-12-02.json](explorer-session-reuse-2026-12-02.json).

## Observed wall time and memory

| Input / population | Cold full | Refinement edit | Segmentation edit | Upstream view | Full reuse | Final array bytes | Largest observed RSS |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 512² / 16 | 433.6 ms | 8.5 ms | 8.0 ms | 8.0 ms | 8.1 ms | 1,095,232 | 122,011,648 |
| 1024² / 64 | 449.9 ms | 23.1 ms | 23.2 ms | 6.9 ms | 15.8 ms | 4,380,928 | 167,149,568 |
| 2048² / 256 | 535.0 ms | 89.2 ms | 106.4 ms | 8.2 ms | 38.5 ms | 17,523,712 | 301,891,584 |

Cold wall time includes interpreter/worker startup. Response JSON grew from
about 45 KiB at 16 candidate/refined rows to about 589 KiB at 256 rows. The
preprocessing-only views returned no candidate/refinement rows and were about
9 KiB, 25 KiB, and 81 KiB respectively; the deeper resident science remained
available and was reused by the following full request.

Observed RSS is polling-based process RSS, including the Python interpreter,
native libraries, allocator high-water behavior, and resident cache. It is not
an isolated operation allocation and may miss a short peak. In particular, the
2048² worker remained near 302 MiB after the segmentation edit although the
scientific ndarray ledger was about 17.5 MiB; this supports retaining the
separate RSS guard and treating array-byte accounting as necessary but not a
complete physical-memory measure.

## Reuse and scientific counts

All runs produced the requested 16, 64, or 256 candidates and the same number
of identity refinements; no scientific population was truncated. Reuse flags
matched the intended dependency graph at all three sizes:

| Step | Source | Preprocessing | Segmentation | Refinement |
| --- | --- | --- | --- | --- |
| Cold full | no | no | no | no |
| Refinement-only edit | yes | yes | yes | no |
| Segmentation edit | yes | yes | no | no |
| Preprocessing-only view | yes | yes | not requested | not requested |
| Full after upstream view | yes | yes | yes | yes |

The attached algorithm timings belong to the returned scientific artifact. On
a hit they describe how that resident artifact was originally produced; they
must not be interpreted as cache lookup time. Wall time is the relevant measure
for the warm response itself. Representative cold algorithm timings increased
from roughly 0.6 ms thresholding / 0.6 ms refinement at 512² to 2.7 ms
thresholding / 34.5 ms identity refinement at 2048². Full timing dictionaries
for the key production stages are retained in the JSON record.

## Interpretation and remaining gates

This run supports the narrow claims that the current operation keys invalidate
the edited stage, preserve exact upstream work, keep deeper science resident
across an upstream display request, and return complete small synthetic
populations within the current guards. It does not establish performance on
real imagery, dense or pathological populations, multi-frame inputs, correction
artifacts, heuristic/model refinement, multiple API processes, concurrent
subscribers, or memory pressure. Those remain separate workload-ladder and
deployment gates.
