# ML working budget and cross-job batching — December 6, 2026

The benchmark used the existing 256-D ResNet18 Oracle artifact on the local
M3 Max Metal runtime, including classifier, embedding, prototype and exhaustive
training-reference nearest-neighbor evidence. Future 16-D PCA products were not
simulated by truncating embeddings; they require their actual sealed transform.

## Fixed-cohort results

The same ordered 2,048 frozen ROIs from three compatible producing jobs were
used for each policy. The production ML consumer was drained while ephemeral
Oracle requests ran, then resumed. No Pelagia jobs, evidence or blobs were
created or modified by the benchmark.

| Policy | Wire requests | Seconds | ROIs/second | Largest estimated staging group |
| --- | ---: | ---: | ---: | ---: |
| Current: 64 checkpoints/job, 32 MiB budget | 5 | 17.693 | 115.8 | 6.37 MiB |
| Within job: 256 checkpoints, 256 MiB budget | 3 | 17.521 | 116.9 | 6.57 MiB |
| Compatible jobs combined, 256 MiB budget | 2 | 17.270 | 118.6 | 19.27 MiB |

Cross-job aggregation reduced request count but improved throughput by only
about 2.4% in this informal single-pass comparison. Larger within-job discovery
improved it by about 1%. These small differences do not establish a repeatable
speedup. Neither memory budget bound this cohort: all combined admitted input
was below 32 MiB. The difference came from checkpoint/job boundaries, not extra
memory capacity.

An additional request-size sweep measured 114.5, 120.4 and 118.5 ROIs/s for
256, 512 and 1,024 ROIs, respectively. Each actual request retained the 32 MiB
wire cap and the model/protocol's 1,024-item cap. No categorical disagreements
were found across the fixed-cohort policies; the maximum numeric difference
was approximately `2e-6`.

## Memory scope

The staging estimates include decoded crop bytes and conservative item/metadata
admission overhead. They are not a whole-process RSS guarantee. The benchmark
retains the entire frozen cohort and comparison signatures for repeatability.
Its cumulative client RSS high-water mark rose from about 135 MiB after loading
the cohort to 412 MiB after all comparisons. Oracle runtime/launcher RSS was
approximately 9.2–9.4 GiB. Measurements across policies were not isolated process
memory comparisons and should not be interpreted as the cost of a 256 MiB
production budget.

## Backlog and scheduler interpretation

A separate read-only backlog snapshot found 14 compatible active ML jobs with
282,480 remaining observations across 12,774 checkpoint units. A checkpoint
contained a median of eight ROIs. Simulated claim groups containing at least
1,024 observations were 25.7%, 46.5% and 98% at discovery limits of 64, 128 and
256 checkpoints, respectively. These are claim-group sizes before wire/byte
packing, not measured GPU utilization or request-fill percentages.

Increasing discovery within a job can therefore capture much of the request
packing benefit. The timing result shows that packing is not the primary
bottleneck for the current model. Production scheduling and memory defaults were
left unchanged; the benchmark does not justify a complex multi-job coordinator
for a roughly 2% observed difference. Rebenchmark when PCA-enabled evidence
reduces compute cost and request overhead may become more significant.

A future worker may safely combine compatible jobs into one RPC, but must own
and heartbeat every contributing job's lease. Each job retains its own inference
run, item reservation ledger, fenced evidence transaction, checkpoint completion
and cancellation behavior. Compatibility must include project, model artifact
and fingerprint, input/crop policy, output contract and evidence settings. Never
merge inference runs or borrow one job's publication authority for another.
Use a bounded leased-job count and contribution limits to preserve fairness.

## Reproduction and validation

Run from the repository root using the managed environment. Without `--run-rpc`
the script performs only read-only cohort loading and packing analysis:

```sh
.venv/bin/python scripts/benchmark_ml_batching.py \
  --project-id PROJECT_UUID --model-ref ARTIFACT_ID --fingerprint ARTIFACT_SHA256 \
  --job-id RECIPE_JOB_A --job-id RECIPE_JOB_B --job-id RECIPE_JOB_C \
  --cohort-size 2048 --run-rpc > /tmp/pelagia-ml-batching.json
```

Drain the production ML consumer before enabling RPC timing. The script retains
configured smaller limits and caps its own wire/item limits at 32 MiB/1,024. It
checks successful item status, attested input hashes, exact cohort coverage,
categorical identities, finite numeric arrays and actual wire request IDs.
Configured schema and project scope are honored in a read-only SQL transaction.

Eight focused benchmark regression checks passed, covering packing boundaries,
job separation, byte limits, oversized items, wire splitting, failed/mismatched
results and output comparisons. Python compilation and diff checks passed.
The original local result is `/tmp/pelagia-ml-batching-2026-12-06.json`; its
cohort manifest, provenance digest and producing job IDs identify the recorded
input set. A planning-only replay matched all 2,048 frozen ROIs and retained
their manifest beside the original timings. Six workers were verified online
afterward, with the single ML worker actively consuming the queue.
