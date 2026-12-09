# Review API scaling benchmark

Measured on December 9, 2026 against Pelagia revision `2dc5ffb` using the
opt-in Review scale harness. The fixture exercises a single project's single
asset and refinement generation with deterministic scalar values, randomized
UUIDs, and a descriptor tag on every 10,000th synthetic ROI. The timed FastAPI
route is `POST /v2/query/observations` through Starlette's in-process TestClient.
It includes project authorization, PostgreSQL queries, and
response serialization. It excludes network transfer, frontend rendering,
image payload I/O, concurrent traffic, and processing/export jobs.

## Results

Latency is shown as warm p50 / p95 in milliseconds.

| Synthetic ROIs | Recorded order | Area order | Seeded random | Sparse rectangle and tag | Fixture size | Load and analyze |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 100,000 | 13.5 / 41.8 | 12.5 / 40.1 | 12.5 / 13.2 | 3.4 / 4.6 | 0.12 GiB | 3.6 s |
| 1,000,000 | 12.9 / 39.0 | 13.2 / 39.4 | 12.8 / 13.3 | 6.8 / 7.9 | 1.12 GiB | 40.0 s |
| 10,000,000 | 13.6 / 45.1 | 15.1 / 42.8 | 13.1 / 14.3 | 21.5 / 25.2 | 11.21 GiB | 1,321.9 s |
| 100,000,000 | — | — | — | — | ~112 GiB estimated | — |

At 10M ROIs, warm p95 was below 46 ms across all four queries, inside the
250 ms [engineering target for typical indexed queries](../../../PELAGIA_V2_IMPLEMENTATION.md#104-initial-performance-acceptance-targets)
in this local fixture. Full 250-row responses at 10M were 151–173 KiB. The
sparse filter matched 9, 99, and 999 ROIs at 100K, 1M, and 10M respectively.
The representative order plans at 10M took 0.26–0.77 ms and used the Review
recorded, area, and shuffle indexes.

The 10M fixture took 22 minutes to load and analyze and occupied 11.21 GiB.
Scaling its tables and indexes linearly gives about **112 GiB at 100M**.
The PostgreSQL volume had about 41 GiB free at the start, so the 100M run
was blocked by capacity. WAL, temporary files, and image storage would add
to that footprint. Query latency at 100M remains unmeasured.

The [measurement bundle](review-scale-2026-12-09.json) contains the full
latency summaries, payload sizes, Python allocation measurements, and
PostgreSQL plans for all three completed runs.

## Method

- A private PostgreSQL 18.4 cluster on an Apple M3 Max (16 logical CPUs,
  128 GiB RAM) used a Unix socket, `shared_buffers=4GB`, `work_mem=4MB` and up to
  two parallel workers per gather. The disposable cluster used
  `wal_level=minimal`, `max_wal_size=3GB`, `fsync=off`, and
  `full_page_writes=off`. Fixture build times describe synthetic SQL loading
  under those settings. Load duration includes inserts, commit, and
  `ANALYZE`. Fixture size includes PostgreSQL tables, indexes, and TOAST.
- Each scale used a fresh schema, the current migrations and indexes, and a
  250-row page limit. Reported latency uses the nearest rank across 30
  sequential requests per query shape after its first call. Neither OS nor
  PostgreSQL caches were cleared. The JSON evidence preserves first-use
  latency, p50/p95/p99, payload sizes, and representative SQL plans for the
  ordering paths. Plans cover simplified SQL, while the API includes the
  page, bounded count, and method suggestions.
- The harness checks expected page lengths and counts. Broad queries return
  the `10,000+` lower bound and the sparse query returns an exact count.
  Whenever a second page exists, the harness checks its size and verifies
  that it has no IDs in common with the first page.

## Reproduction

Point `PELAGIA_TEST_DATABASE_DSN` at a PostgreSQL test instance with sufficient
disk space. Each run creates and drops its own schema. The output path is
optional and defaults to the system temporary directory.

```bash
PELAGIA_RUN_REVIEW_SCALE=1 PELAGIA_REVIEW_SCALE_ROWS=10000000 \
  PELAGIA_REVIEW_SCALE_OUTPUT=/tmp/pelagia-review-10m.json \
  .venv/bin/pytest tests/test_review_scale.py -q -rs
```
