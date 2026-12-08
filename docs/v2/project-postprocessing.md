# Project postprocessing policy

Project Freeze creates two analysis artifacts per immutable model source, using
that model's latest completed evidence for each ROI across its runs. It also
creates a UMAP/HDBSCAN product for each frozen inference run with embeddings,
using the run's own cohort and the recorded numerical policy. Each cohort needs
at least five compatible embeddings and is limited to 5,000 input embeddings.
The product records why an analysis is unavailable when a cohort cannot be
analyzed. Thaw archives all active products.

In Review, open **UMAP / HDBSCAN** or choose a stored analysis in **Plot**.
Select an HDBSCAN cluster or noise, draw a rectangle on the UMAP plot, or
combine both with the other Review filters. The server evaluates filters over
the whole selected cohort, including ROIs outside the displayed scatter sample
and gallery page. Existing frozen revisions retain their published products.
Revert to Processing and finalize again to generate analyses for a revision
that has only PCA and neighbor graph artifacts.

PCA uses Oracle's bundled basis when available: centered, unscaled,
unwhitened, with 32 components. A fit requires at least 33 rows and embedding
dimension >=32; zero-padding is never used. If Oracle PCA is unavailable, the
fallback is a uniform seeded reservoir (default 10,000 rows, configurable) and
the seed and membership are recorded.

Nearest-neighbor search is Euclidean in the 32-dimensional PCA space. `k` is
configurable (default 15, capped at `N-1`); adjacency stores UUIDs only, is
directed, excludes self, and does not store distances. Exact search is used for
<=10,000 vectors. Larger cohorts use disk-backed FAISS IVF with an explicit
approximate-search manifest. No 100M-scale readiness claim is made.

Transport batches carry project UUIDs as uint8 RFC-4122 bytes and coordinates as
float32; adjacency carries UUIDs. The Project configuration -> Postprocessing
tab controls policy and requires project-management permission. Graph retries
reuse the published projection and never refit it.

Artifacts use checksummed NPZ batches with O(batch-count) PostgreSQL references,
rather than one database row per neighbor edge. The authenticated v2 API lists
and downloads individual batches. A projection batch contains `observation_ids`
and `coordinates`; a graph batch contains `observation_ids` and `neighbors`.
The transform basis, source fingerprints, contributing runs, fit membership
digest, seed, graph method and index parameters remain in the product manifest
or its referenced transform blob. Missing/undersized cohorts are explicitly
unavailable; corrupt embeddings or transforms fail the job for inspection.

Install the CPU worker environment with `./scripts/pelagia_env sync cpu`
to include FAISS. Temporary projection and index files require local scratch
space proportional to cohort size; they are removed when the task exits.

The disk index follows FAISS's documented
[on-disk IVF workflow](https://github.com/facebookresearch/faiss/blob/main/demos/demo_ondisk_ivf.py).
This is an implementation path, not a 100M-ROI performance result.

Acceptance: 99 focused storage/API/finalization checks, 13 numerical/client
checks, 23 adjacent Review regressions, 8 Oracle reader/gateway checks, and two
focused browser flows passed. Type, contract and production-build checks passed.
Migration 0069 is applied locally. Pelagia and the idle managed Oracle stack
were reloaded; authenticated API boundaries and the new PCA absence/fallback
response were checked. No user project was frozen or reprocessed for validation.
Existing frozen revisions retain their original products until thaw/refreeze.

