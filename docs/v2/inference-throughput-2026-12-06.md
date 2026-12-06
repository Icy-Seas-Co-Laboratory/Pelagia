# Inference throughput and bounded source identities — December 6, 2026

## Scope and measurement

This investigation used the local M3 Max instance, one Pelagia CLASSIFY worker,
the resident Oracle Metal GPU runtime, and the project's sealed ResNet18 model
(128×128×1 inputs, 256-dimensional embeddings, 32 classes). Its evidence index
contains 285,716 reference embeddings. Measurements include nearest-neighbor
and prototype evidence rather than reporting model forward speed as complete
pipeline throughput. The existing runtime already forwards the stacked batch
once; the model's training batch size of 16 does not limit these requests.

Before the Oracle evidence change, the same real-ROI sample produced:

| Request | Complete Oracle round trip | Model forward | Evidence computation |
| --- | --- | --- | --- |
| 512 ROIs | 4.229 s (121.1 ROIs/s) | 1.189 s | 2.040 s |
| 1,024 ROIs | 8.425 s (121.6 ROIs/s) | 2.378 s | 4.167 s |

Requesting embedding-only output did not skip evidence computation. Synthetic
zero-valued images triggered an unusually high tied-neighbor fallback rate, so
those synthetic timings were excluded from the representative comparison.

After the operational-tie fix, warm fixed-input measurements were 4.086 s for
512 ROIs (125.3/s) and 8.329 s for 1,024 (122.9/s). This is not a meaningful
throughput gain. The 1,024-item forward/evidence phases were 2.143/4.291 s.
The first cold request after restarting was excluded from this comparison.
Input digests confirmed the same ordered crops in both runs.

A profiled actual queue slice completed 297 ROIs in 3.876 seconds. Inclusive
timings included Oracle prediction/transport (2.530 s), image read/decode
(0.147 s), evidence conversion (0.213 s), SQL evidence commit (0.547 s),
and 64 checkpoint checks (0.101 s). These are instrumented timings, with
profiling overhead; the phases are not all additive. The profiler temporarily
mis-bound a static method on an earlier attempt; that instrumentation was
corrected and exactly one affected claim was refunded with an audit event.
Existing scientific products were preserved.

A later, different actual queue slice completed 1,946 ROIs in 23.254 seconds
(83.7/s under profiling), including 16.389 s Oracle time, 3.847 s SQL commit
and 1.233 s evidence conversion. This is an operational end-to-end observation,
not a controlled speedup comparison with the earlier, smaller slice.

## Oracle evidence policy

The exhaustive search keeps float32 matrix blocks and deterministically
rescores only candidates close to a cutoff using fixed float64 reductions.
This replaces full scalar reference rescans without allowing insignificant
score differences to change categorical choices in the adversarial regression.
Nearest-neighbor, prototype and support rankings share a documented operational
resolution. Raw similarities remain present; resident diagnostics persist the
algorithm/version and tolerances. The model artifact and its weights are
unchanged. Twenty-seven focused Oracle classification/contract/resident tests
passed, including the reproduced batch/block-layout counterexample.

A CPU evidence-only sweep used artifact-resident query vectors rather than live
model outputs. The existing 64-query/16,384-reference blocks remained best at
about 263 queries/s. Larger blocks increased RSS without improving throughput;
thread caps improved only about 3%. Selection rather than BLAS threading was
the dominant measured evidence cost. Neither the operational-tie fix nor batch
size alone establishes 1,000 ROIs/s.

Value-only cutoff partitioning was also tested and reverted: it reduced one
selection subphase but slightly worsened total evidence time (258 versus 263
queries/s). The managed Oracle stack was refreshed; all six Pelagia workers
are online with one active ML consumer. A live committed evidence row was
checked for `pelagia_batch_evidence_policy`, retaining the v4 algorithm and
both `2e-6` resolutions from the response envelope. Earlier evidence is
preserved without fabricating missing envelope metadata.

The remaining decision is whether routine inference needs training-reference
nearest neighbors at all, in addition to classifier/prototype/embedding
outputs. Output projection currently does not suppress that computation, so
making it optional requires an explicit execution/output policy. No evidence
outputs were silently dropped from existing queued work.

## Pelagia changes

The former input admission allowance added 64 KiB per ROI, limiting ordinary
requests to approximately 500 items despite a 1,024-item protocol/model limit.
Admission now accounts for image bytes, metadata, conservative archive overhead
and compression expansion. The exact encoded request remains subject to the
configured 32 MiB limit; decoded memory is still bounded. Regression checks
cover representative encoded sizes and a full 1,024-item request.

Checkpoint completion now drives the existing checkpoint-item index directly,
retaining legacy batch-level provenance and zero-output markers. A live
44-ROI checkpoint query improved from approximately 9.1–9.9 ms to 0.35–0.39 ms
execution time without another migration. Evidence writes remain material:
an isolated 297-row insert took approximately 352 ms, excluding fencing and
item-status updates. Full raw model evidence was retained. Compact JSON did
not measurably improve that insertion and was not adopted.

## Source identity

New v2 registrations use
`sha256-prefix16m-v1:<total-byte-size>:<prefix-digest>`. Content reads are capped
at 16 MiB total per asset. Sequences spend that budget in deterministic member
order and fold all member names, sizes and sampled-byte counts into their
identity. The identity deliberately cannot detect a same-size change solely
after the sampled prefix. This is the accepted observational-data duplicate
policy, not a full-file checksum claim.

Legacy full-SHA registrations and v1 retain their verification behavior.
Readable same-size legacy sources can be compared using the bounded policy;
unreadable legacy sources cannot be converted from their stored full digest and
are not silently declared duplicates. Existing checksums are not rewritten.
On a 4,248,842,240-byte AVI, the bounded calculation took 0.0109 s in a local
check; this is a single cache-dependent observation, not a disk benchmark.

The API and idle CPU workers were refreshed after confirming no CPU jobs were
queued or running. The API exposes the new source-identity contract and remains
healthy. This changes the CPU processing implementation fingerprint for future
plans; old immutable plans are not rewritten. Existing CLASSIFY work continues
against its already-published ROI products.

## Validation and limits

Ninety-seven focused Pelagia backend tests passed, including import through
preparation and legacy ingestion compatibility. API contracts matched generated
types; Svelte validation reported zero errors/warnings and the production build
passed. The scope changes backend behavior and import wording, with no layout
change. This does not establish 1,000 ROIs/s end-to-end throughput or 100M-ROI
capacity. In particular, the measured model-forward path itself was about
431 ROIs/s initially and about 478 ROIs/s in the warm after measurement,
before any evidence/storage costs. Eighteen targeted follow-up tests passed
after adding response-policy persistence.

Local profiling outputs are retained under ignored `tmp/ml-throughput/`;
the fixed-sample Oracle benchmark script and JSON are under
`/tmp/pelagia-oracle-evidence-benchmark-2026-12-06.*`.
