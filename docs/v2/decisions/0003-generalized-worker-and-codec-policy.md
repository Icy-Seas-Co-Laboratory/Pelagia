# ADR 0003 — Generalized recipe execution and image codec policy

Owner-approved direction. The [durable array I/O checkpoint](0007-durable-array-io-and-compatibility.md) implements shared kernels, compatibility adapters and fenced frame work units; the broader scheduling and lifecycle gates below remain open.

## ROI storage amendment · December 17, 2026

New native candidate and refined ROIs store intensity and mask as channels 0
and 1 of one lossless height × width × 2 array compressed with Zstd level 1.
Logical descriptors share the SkerryKV reference while retaining each plane's
shape and dtype. Level 1 gave the best speed and size balance in the paired
benchmark. Separate ROI codecs, quality settings, and size tiers are deprecated.
Frame codec choices, external interchange payload provenance, and the read
contracts for previously stored products continue to apply. Previously frozen
jobs retain their selected policy when retried.

The remaining decision below records the original codec plan.

## Decision

Use a generalized worker runtime to execute versioned processing recipes over
typed data and registered operations. Scientific stages retain their identities,
parameters, dependencies, provenance and durable outputs, without requiring one
specialized worker process or queue job per stage. Extend the existing work-unit
planner, durable jobs, leases, retries, fencing, dispatch and backpressure.
Worker capabilities still describe available algorithms and resources; Oracle
Builder remains the established boundary for isolated model/GPU execution.

Within a bounded work unit, read/decode inputs once where dependencies permit,
pass intermediate arrays directly between operations, and persist the declared
stage products using the configured codecs. Bound buffers and pending writes;
release inputs after their consumers finish. Temporal windows and global
operations must declare their dependency and buffering requirements rather than
claiming every recipe can execute in one pass.

Default frame and ROI image storage to JPG and binary masks to Zstandard.
Retire size-dependent image codec selection in the planned simplification.
Users may select PNG for all image products, or other supported image codecs.
Refinement must accept the image formats supported by Pelagia's shared codec
layer and honor the resolved storage policy. Do not force lossless image
intermediates or raw outputs as an implicit reproducibility requirement.

For processing, Pelagia adopts the owner's application-level assumption that
stored JPG images are equivalent to their original images. This permits normal
in-memory continuation and recovery from configured stored products. It is not
a claim that JPG preserves exact pixels or that recomputation is bit-identical.
Keep exact payload hashes, codec/quality settings, recipe and operation versions,
input bindings and recovery/checkpoint lineage in provenance. Codec choice is
the user's scientific/storage tradeoff, not an undocumented worker override.

## Migration plan and acceptance gates

1. Unify codec resolution and refinement decoding; test JPG defaults and PNG
   policy with a small representative fixture before another full-file run.
2. Specify operation inputs/outputs, recipe versioning, work-unit boundaries,
   stage persistence, checkpoint publication and retry semantics.
3. Pilot a short multi-operation recipe on the existing queue, preserving
   stage records while avoiding intermediate rereads during normal execution.
4. Test restart, pause, cancel, stale leases and failed writes; compare fused
   execution with resumed execution under the declared codec-equivalence policy.
5. Measure reads, writes, peak buffers and throughput before wider migration.

The earlier raw/Zstandard-only refinement prototype and forced Zstandard ROI
preparation policy are implementation gaps superseded by this decision; this
document does not imply those code paths have already been corrected. Discuss
changes to scientific/storage semantics and unexpected workload costs with the
owner before extending the implementation or launching large validation runs.
