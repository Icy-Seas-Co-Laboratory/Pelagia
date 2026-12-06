# Finalize a project

Finalize after you are satisfied that the intended imagery processing has
finished. Finalization is **project-wide**, not a way to lock a temporary ROI
selection.

## What finalization changes

- New imagery processing and evidence writes are blocked.
- Review, human labels, descriptors and exports remain available where permitted.
- Postprocessing can build stable artifacts from the captured data.

The current postprocessing plan uses a **32-dimensional PCA projection** and a
neighbor graph measured with **Euclidean distance in that projection**. A compatible
model-provided PCA transform is used when available; otherwise PCA is fitted
from a reproducible project sample. Defaults are 10,000 sampled ROIs and 15
neighbors; a project manager can change the supported settings in configuration.

These artifacts describe the captured input cohort. Missing embeddings or
incompatible model spaces cannot be repaired by pretending that they share a
common coordinate system. Read the finalization preview and any blockers before
confirming.

## Revert to Processing

Use **Revert to Processing** when more imagery processing or evidence is needed.
The confirmation archives the project's postprocessing artifacts and reopens
processing. Source images, retained ROI results and human annotations remain.
Finalize again when the new work is ready to produce a fresh set of artifacts.

A project manager or administrator must perform this lifecycle action. It is a
different decision from choosing which completed result is preferred for
Production.

Related: [Processing](processing.md), [Production results](production-results.md),
[Project configuration](project-configuration.md).
