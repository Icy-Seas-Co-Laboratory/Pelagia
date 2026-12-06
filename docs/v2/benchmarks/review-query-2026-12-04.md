# Review query scale benchmark

Recorded: 2026-12-05T00:09:25.400103+00:00. Synthetic rows: 1,000,000.

This is an isolated fixture-schema measurement, not a production or 100M readiness claim. `first_use_ms` is the first request in this Python process; no operating-system/database cache was cleared.

| Query | first use | p50 | p95 | p99 | payload |
| --- | ---: | ---: | ---: | ---: | ---: |
| recorded | 67.658 ms | 17.157 ms | 42.066 ms | 50.433 ms | 139,530 B |
| area | 57.636 ms | 20.985 ms | 44.116 ms | 44.974 ms | 139,400 B |
| random | 42.019 ms | 17.843 ms | 27.821 ms | 51.816 ms | 139,421 B |
| sparse_rectangle_and_tag | 78.341 ms | 24.822 ms | 49.972 ms | 50.834 ms | 64,547 B |

Samples per warm query: 30; page size: 250; tracemalloc delta for the largest response: 2,479,812 B.

Representative `EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON)` plans are retained in the adjacent JSON artifact.

## Environment

Collected separately at 2026-12-05T00:11:58Z on an Apple M3 Max (16 logical CPUs; 137,438,953,472 B RAM). PostgreSQL 18.4 (Homebrew); `shared_buffers=128MB`; `work_mem=4MB`; `max_parallel_workers=8`; `max_parallel_workers_per_gather=2`; `max_worker_processes=8`. Transport: local managed PostgreSQL fixture; DSN intentionally omitted.

## Scope and limitations

The synthetic cohort is one project, asset, and refinement generation with generated geometry and sparse tags. It does not measure real image/object-store throughput, concurrent production traffic, multiple-project isolation, or 10M/100M populations. The [optimized 1M evidence](review-query-2026-12-04.json) is the adjacent JSON artifact; it must not be extrapolated to those unmeasured workloads.
