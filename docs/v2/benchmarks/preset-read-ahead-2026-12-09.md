# Bounded read-ahead for registered preset processing

December 9, 2026

The test ran on the wired Linux worker host, using mounted SMB camera video
with 2048 × 2048 frames. The prototype used one sequential decoder per worker.
It converted frames to grayscale before placing them in an ordered queue, and
reserved space before decoding each queued frame. The queue cap covers
grayscale read-ahead. The decoder's transient buffers, the active correction
window, and scientific work arrays use separate memory.

Each timed sample used current source identity verification, the three-frame
flat-field window from the recorded Preset1 revision, the production CPU recipe
through ROI refinement, and production source and product encoding.
The benchmark discarded the encoded bytes after hashing them. It excluded
PostgreSQL, durable blob writes, and ML inference. OpenCV used one processing
thread per worker. Encodings were JPEG quality 75 and lossless zstd masks.

The two-worker parity test replayed the same two files with 0, 32, 64, and
128 MiB caps under `heuristic_v2`. Encoded product hashes were identical across
all four runs. A separate same-file check under `heuristic_v2b` matched at 0 and
128 MiB.
These short replays shared cached data and populated at most 24 MiB per worker.
They establish parity for the sample and do not rank the buffer sizes.

The bulk sweep used `heuristic_v2b` and separate shuffled file groups from one
acquisition. Each group contained 32 camera AVIs from the same share. Each
trial processed the first 36 frames of every file. Identity setup sampled each
asset prefix before timing. OS and share caches stayed enabled. The sweep
replaced a broader `heuristic_v2` run whose first batch was dominated by a long
ROI refinement outlier.

| Trial order | Buffer cap | Peak queued data per worker | Batch time | Frames/s | Input wait across workers | Encoded products |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 0 MiB | 0 MiB | 19.89 s | 57.9 | 27.56 worker-s | 21,460 |
| 2 | 128 MiB | 128 MiB | 18.48 s | 62.3 | 31.42 worker-s | 26,520 |
| 3 | 128 MiB | 124 MiB | 28.98 s | 39.8 | 6.10 worker-s | 29,272 |
| 4 | 0 MiB | 0 MiB | 21.92 s | 52.6 | 21.80 worker-s | 29,252 |

Pooling the equal-sized runs, synchronous processing delivered 55.1 frames/s
and 128 MiB read-ahead delivered 48.6 frames/s. Total input wait fell from
49.36 to 37.51 worker-seconds. The two settings encoded different numbers of
products, so this sweep does not isolate an exact throughput effect. The test
showed no consistent throughput gain to justify a 128 MiB default. At 32
workers, the configured worst case is 4 GiB of queued grayscale data.

```sh
.venv/bin/python scripts/benchmark_preset_read_ahead.py "${videos[@]}" \
  --preset-report docs/v2/benchmarks/preset1-avi-2026-12-04.json \
  --refinement-method heuristic_v2b --workers 32 --frames 36 \
  --buffer-mib 0 128 128 0 --interface "$iface"
```

## Follow-up with 16 and 64 MiB

The follow-up held the host, preset, encoding policy, worker count, and 36-frame
sample constant. It used previously unused files from the same acquisition.
For each block of five nearby recordings, one file went to each trial to balance
changes in scene content across the acquisition. The sequence was 16, 64, 0,
64, and 16 MiB, with a fresh synchronous baseline in the middle. The two-worker
parity check replayed two separate files at all three settings and produced
identical hashes for the 772 encoded products.

| Trial order | Buffer cap | Peak queued data per worker | Batch time | Frames/s | Input wait across workers | Encoded products |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 16 MiB | 16 MiB | 28.63 s | 40.2 | 3.25 worker-s | 30,880 |
| 2 | 64 MiB | 64 MiB | 24.26 s | 47.5 | 15.04 worker-s | 26,224 |
| 3 | 0 MiB | 0 MiB | 20.13 s | 57.2 | 21.83 worker-s | 28,892 |
| 4 | 64 MiB | 64 MiB | 19.76 s | 58.3 | 11.83 worker-s | 25,184 |
| 5 | 16 MiB | 16 MiB | 21.98 s | 52.4 | 3.50 worker-s | 30,140 |

Pooling the repeats by elapsed time gives 45.5 frames/s at 16 MiB and 52.3
frames/s at 64 MiB. Mean input wait per trial was 3.37 and 13.44 worker-seconds,
respectively. Both caps reduced measured input wait. Neither showed a consistent
throughput gain over the fresh baseline. Scene complexity still varied across
batches. At 32 workers the two caps allow 512 MiB and 2 GiB of queued grayscale
data, respectively.
