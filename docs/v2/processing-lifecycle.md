# Versioned refinement lifecycle

`versioned_roi_refinement.v1` starts from an asset's registered legacy
candidate ROIs. Submit up to 16 asset IDs and a client-generated request UUID.
The submission transaction freezes the asset targets, candidate geometry,
stored crop and mask references, effective settings, and generation mappings.
Each new generation has one job in the existing durable worker queue. A
project/request retry with identical intent returns the original run.

Workers read the bound snapshots and check the stored content keys before
running the existing identity refinement transform. The pipeline accepts typed
raw and Zstandard arrays with explicit masks. It rejects other input encodings,
assets above 1,000 candidates or 64 MiB of referenced payloads, and unverified
empty inputs. A zero-observation generation requires completed legacy
segmentation. Output encoding is raw and lossless. Overlap reconciliation and
residual discovery are disabled for this pipeline version.

`complete` and `refresh` reuse a completed generation when its frozen inputs
and algorithm fingerprint match. `experiment` and `reprocess` create an
alternative generation, including for identical settings. Use the processing
run's result mapping to retrieve the original results or exact reused results.

The worker verifies written payloads before acquiring its publication fence.
It commits the observations and generation completion timestamp together under
its job lease. Retry uses the existing publication UUIDs. Collecting unused
object payloads will require accounting for references in both the frozen input
and versioned observation tables.

The Production profile records an append-only, per-asset promotion history.
Promotion takes the expected revision and rejects an incomplete generation or
a stale revision. Initial revision is zero. Historical runs and observations
keep their recorded identities after promotion.

Start a CPU worker that includes `versioned_roi_refinement` in its explicit
stage list to process these jobs. Legacy scientific rows and annotations are
read through their established endpoints. Versioned outputs use their own
typed catalog so legacy counts do not include alternative representations.
Source re-extraction, versioned segmentation, model evidence, and the legacy
lineage backfill are later Phase 1 work.
