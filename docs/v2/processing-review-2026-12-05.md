# Processing and Review refinement — December 5, 2026

Registry is the annotation tile renderer. The independent Review Table renderer
remains available; Registry no longer has its own Images/List switch or the
redundant Edit focused annotation toolbar. Removed global Refresh, Select page,
and Export all matching controls; explicit selections retain export actions.
ROI archives enter through **Import → Collections**, using the existing lossless
interchange preview/import workflow. An imported ROI is already refined; import
does not declare the whole project finalized. Missing masks are not inferred
unless the user explicitly requests derived masks.

Applied filters appear as removable chips above the results. Review display
controls live in the image gallery footer: **Fit tiles**, **1:1 pixels**, and
scale. They persist across paging and gallery/Registry/plot renderer changes.
Old normalize-height preferences migrate to Fit tiles. Source-pixel scale bars
use the actual contained source-image rectangle, including letterboxing and
proxy scaling; unknown dimensions omit the bar. Pixels are not physical units.

Finalized projects show a blocking overlay in processing/import surfaces. It
explains that the project must be unfinalized and offers the existing manager
confirmation workflow. Protected controls are inert while blocked; project
navigation, Status, Review annotation, and Export remain available. Lifecycle
loading/error also prevents submission. Server lifecycle authorization remains
the write boundary, including dialogs already open when finalization begins.

**Process → Processing steps** shows a bounded asset page with Source,
Preprocess, Segment, Refine ROIs and optional ML evidence. Choosing a preset in
the run basket assesses against its current computation fingerprints, including
source binding, scientific settings, implementation and storage identity.
Completed prefixes remain available when later stages differ. No known matching
work is Missing; historical stages without proof are Unknown. Queued/scheduled
states come from recorded recipe jobs, not simulated progress. ML is excluded
from required-stage readiness. A completed wrapper with no valid decoded frames
remains incomplete. Source Registered attests registration only,
not filesystem or decoder availability.

Select incomplete assets adds that page's eligible gaps to the existing run
basket. Applying its selected preset uses the existing explicit population
preview/confirmation and worker reuse path. It does not automatically queue
work, or silently select the entire project. Active operations refresh the
status; idle pages do not poll continuously. Telemetry/interchange assets are
not imagery pipeline targets.

A completed generation can be selected for Production from this view. It reuses
the fresh-revision manager confirmation component. Status recipe-stage rows
follow the chosen Production generation where one exists; latest attributable
work is the fallback. Production selection does not change queue priority or
overwrite previous results. Recent completed candidates are bounded to 20,
including the current preferred generation.

Oracle transport and serving batching are addressed in the
[paired benchmark record](benchmarks/oracle-batch-1024-2026-12-05.md). The ceiling
is now 1024; Pelagia honors the warmup-resolved model limit and unchanged byte
caps. The same 145 frames / 11,702 ROIs reduced Oracle requests 281 → 145, SQL
calls 9,741 → 7,854, ML span 136.28 → 126.95 seconds and end-to-end time
176.72 → 174.60 seconds. Actual maximum batch was 111 because requests still
finish at source-frame boundaries. This single pair does not establish a
general speedup or the earlier 10–30 fps target.

Validation: 293 backend regressions passed, followed by five focused readiness
checks including model-identity scheduling and the no-valid-frames gate. Final
readiness/interchange/worker integration checks passed 65 tests. Oracle Builder's
26 resident/server/gateway checks and three focused Pelagia worker checks passed.
Web/API-client types, generated contracts and production build passed. Browser
checks passed for Review visuals, model-source Registry parity, finalized
processing protection, processing stage selection and nonsquare inspector
scale-bar geometry after resize. Light/dark desktop and narrow imagery was
inspected. The full collection import → export/download → second-project import browser
round trip passed after correcting fixture storage wiring and import status
polling. Import preflight errors are durably marked failed; six PostgreSQL
interchange checks and 54 worker checks pass.

No 100-million-ROI processing/UI performance is established by this milestone.
