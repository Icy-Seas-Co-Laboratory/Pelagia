# Project configuration and freezing

Open **Project configuration** beside the project name in the shared header.
Vocabulary revisions, the project collection catalog, and storage codec policy
live here. Codec and vocabulary changes require project-management permission;
editors can create collections. Codec defaults govern new products; existing
payloads retain their recorded encoding. Review keeps collection membership,
copy and move operations beside its contextual batch tools.

## Freeze the whole project

In Review, choose **Freeze project** once initial imagery processing is complete.
This always applies to the whole project, independently of selected ROIs,
collection filters, plot rectangles or the current page.

Readiness requires every active image, image-sequence and video asset to have a
completed Production-preferred generation, at least one eligible ROI, and no
queued, leased, working or paused scientific processing jobs. Completed direct
ROI imports are included, including projects with no original source assets.
Readiness checks completed preferred-generation status; it does not independently
audit per-frame processing coverage. Archived source registrations are excluded. Alternative historical generations
remain stored; the finalization population uses preferred local generations and
completed direct imports.

ML readiness requires either no evidence in that Production ROI population, or
completed evidence from one immutable model covering every ROI. Separate runs
of the same model contribute to that coverage. Partial evidence or disjoint
coverage from different models blocks freezing; historical other-model evidence
does not block it when one model has full coverage. Preview, submission and the
snapshot worker enforce the same rule.

In Process → Processing steps, **ML evidence** shows **Yes** only for complete
same-model coverage of that asset's ROI generation, and **No** otherwise.
The tooltip gives coverage and execution state. A selected preset with ML enabled
checks its exact model and fingerprint. Preset optionality never means completed.

Submitting records a project lifecycle revision and queues a durable worker job.
The worker captures exact ROI, scientific and evidence references, builds the
requested analysis products and publishes them for Plot filtering. Database
write guards protect scientific inputs while the project is sealing,
postprocessing or finalized. Human classification, controlled descriptors and
collection curation can continue. A failed postprocessing job leaves the project
locked until retry or thaw.

**Thaw project** reopens processing, cancels its finalization work and archives
that revision's postprocessing products. They disappear from active plot
choices. Historical records and provenance remain stored. A later freeze creates
a new project revision.

**Saved selections** capture exact ROI membership and relevant revisions for
batch annotation, training and export. They do not freeze the project or prevent
later processing. The historical API/type names containing `freeze` remain
unchanged for compatibility and reproducibility.

## How postprocessing settings are determined

The freeze dialog currently exposes one analysis choice: **Include available
embedding UMAP and clustering**, enabled initially. These are built-in analysis
policies, rather than editable per-project numerical settings:

| Analysis | Current policy | Implementation |
|---|---|---|
| Geometry PCA | Always requested; full eligible geometry population; up to three components from recorded bounding-box dimensions, area, perimeter, axes and mean intensity | `Pelagia/services/project_finalization.py`, `Pelagia/processing/project_analysis.py:_geometry_pca` |
| Embedding source | Separate product per captured completed inference run; no mixing model/evidence cohorts | `Pelagia/storage/project_finalization.py` |
| UMAP | At least five compatible finite embeddings; 10 dimensions; cosine distance; up to 15 neighbors; `min_dist=0.1`; random initialization; seed `20260826` | `Pelagia/services/feature_space.py`, `Pelagia/processing/project_analysis.py:_embedding_umap_hdbscan` |
| HDBSCAN | Euclidean distance on UMAP coordinates; `min_cluster_size=max(5,min(50,n//20))`; default minimum samples; epsilon 0; `eom` selection | Same embedding analysis implementation |
| Exact embedding limit | 5,000 vectors per inference cohort; larger cohorts produce an explicitly unavailable analysis, without silently substituting a sample | `MAX_UMAP_VECTOR_SCAN` in `Pelagia/services/feature_space.py` |

PCA records its included fields, actual means/scales, constant fields, fitted
components and explained variance. Missing scientific geometry is not invented;
imported rows without geometry are excluded from geometry fitting. A population
with no usable geometry records an unavailable product. Products record exact
cohort coverage, model identities, algorithm settings and failures/unavailability
in their manifests. The 5,000-vector embedding bound is a current implementation
limit, not acceptance for 100-million-ROI projects.

The lifecycle and readiness rules are implemented in
`Pelagia/storage/project_finalization.py`, with durable write guards in migration
`0061_project_asset_finalization.sql`. HTTP resources remain
`/v2/project-finalization` and `/v2/project-finalizations`; selection snapshot
resources remain separate under `/v2/selections/observations`.
