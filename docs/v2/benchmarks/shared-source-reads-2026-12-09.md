# Concurrent video reads from one SMB share

December 9, 2026

## Linux worker host

The worker host has 88 logical CPUs and a 10 GbE path to its SMB 3.1.1 share. The
read-only test used an isolated copy of the current checkout and OpenCV 4.13.0.
Each concurrency level used 32 distinct 2048 × 2048 camera AVIs from the same
share. The timed sample included bounded identity verification and decoding
the first 32 frames of each file.

| Readers | Batch time | Aggregate frames/s | Per-file read p95 | Interface receive rate |
| ---: | ---: | ---: | ---: | ---: |
| 8 | 12.41 s | 82.5 | 3.67 s | 384 MiB/s |
| 16 | 10.97 s | 93.3 | 6.15 s | 429 MiB/s |
| 32 | 11.16 s | 91.8 | 11.11 s | 409 MiB/s |

A longer run used 96 frames from each of 32 files per trial, with new, disjoint
cohorts and the 32-reader trial first.

| Readers | Batch time | Aggregate frames/s | Per-file read p95 | Interface receive rate |
| ---: | ---: | ---: | ---: | ---: |
| 16 | 26.65 s | 115.3 | 14.34 s | 520 MiB/s |
| 32 | 29.74 s | 103.3 | 29.61 s | 442 MiB/s |

Start the full-job benchmark on this host at 16 active readers per share with
32 processing workers available. The 32-reader trials completed successfully,
while 16 readers had higher aggregate throughput and lower per-file latency in
both sweeps. The cohort and run order can affect results. Interface receive
counters include other traffic and do not identify the component limiting
throughput.

## Mac over Wi-Fi

The benchmark ran directly against the mounted SMB 3.1.1 share from one
16-logical-CPU Apple Silicon Mac on Wi-Fi using OpenCV 4.13.0. Every trial assigned
different camera videos to separate reader processes and read the first 32
frames of each of 32 files. The frames were 2048 × 2048. Identity setup read
the current bounded source prefix before timing. The timed path checked that
identity and used the production video decoder. OS caches stayed enabled.
Source files were opened read-only.

Three disjoint file cohorts produced essentially the same aggregate decode rate
from 8 through 32 readers. Each row covers the same number of files and frames.
The p95 for reading an active file rose from 12.62 seconds to 40.44 seconds
while the full-batch time stayed close to 40 seconds. For this share and client,
eight active readers are the starting point for a full processing test with
32 workers.

| Readers | Batch time | Aggregate frames/s | Per-file read p95 |
| ---: | ---: | ---: | ---: |
| 8 | 39.73 s | 25.8 | 12.62 s |
| 16 | 40.03 s | 25.6 | 21.04 s |
| 32 | 40.69 s | 25.2 | 40.44 s |

A separate cohort sampled the cache effect by decoding the same files multiple
times. The initial 32-reader pass finished in 58.22 seconds. Later passes finished
in 1.5–2.2 seconds. Interface traffic during the cached 32-reader repeat was less
than 1 MiB.

| Same file cohort | Readers | Aggregate frames/s | Time to first frame p95 | Per-file read p95 |
| --- | ---: | ---: | ---: | ---: |
| First decode pass | 32 | 17.6 | 0.87 s | 58.10 s |
| Cached repeat | 4 | 465.7 | 0.19 s | 0.37 s |
| Cached repeat | 8 | 657.7 | 0.03 s | 0.39 s |
| Cached repeat | 16 | 675.6 | 0.09 s | 0.78 s |
| Cached repeat | 32 | 663.4 | 0.27 s | 1.50 s |

A third cohort repeated the 32-reader comparison with the macOS 64-bit interface
counters. The first pass finished in 39.87 seconds with 3,720 MiB received
(93.3 MiB/s). The cached pass finished in 1.48 seconds with 0.29 MiB received.
The interface counters include unrelated client traffic.

Per-file latency covers verification, decoder open, and decoding the sample.
It excludes time waiting for a reader to become available.
The benchmark isolates those operations from scientific processing, product
publication, PostgreSQL, and Oracle. It does not measure sustained whole-file
processing or multiple hosts accessing the share.

The worker now reports `source_verify`, `source_open`, and
`source_read_decode` in the existing job result timings. Use these fields in
full-job samples alongside overall completion rate and share throughput.

Run the benchmark from a worker host with one filesystem path per file.
With `--disjoint-trials`, the script uses one equally sized group in argument
order for each worker count. Supply at least 32 distinct files per group for a
32-reader comparison. Omit the flag to repeat the same files and expose the
effect of caching.

```sh
.venv/bin/python scripts/benchmark_source_reads.py "${videos[@]}" \
  --workers 8 16 32 --frames 32 --interface en0 --disjoint-trials
```
