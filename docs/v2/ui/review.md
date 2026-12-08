# Review scientific observations

Projects automatically include the complete label catalogs of the ML models
used in processing, including classes without predictions. These labels are
available in classification search, taxonomy and batch labeling. Importing them
does not assign human annotations or change the project's vocabulary. Review
Refresh reloads the palette when processing has added a model.

Open **Review** to browse the project's completed retained observations across
sources. Narrow the scope by source or open a run or retained generation from
**Process**. The filter rail applies its search and filters to the chosen
scope on the server. Choose fixed pages of **100** or **250** ROIs and use
Previous/Next. Sorting, including reproducible Random order, applies to the
complete query. Large matching counts show an explicit lower bound until an
exact selection snapshot is prepared. Production-preferred is an explicit scope.

| View | Use it to |
| --- | --- |
| Gallery | Compare ROI images visually. Use Fit tiles or 1:1 pixels and the scale control in the persistent gallery footer. |
| Table | Scan ROI thumbnails alongside measurements. Use the thumbnail scale slider to change preview size and row height. |
| Plot | Add compact plots above the gallery, choose axes/transforms, and draw one inclusion rectangle per plot. Open **UMAP / HDBSCAN** from Review or choose a stored analysis in Plot. Filter by a cluster or noise and combine with rectangles and other Review filters across the selected cohort. |
| Registry | Annotate from image tiles, filter by taxonomy, and inspect automatic model evidence. Use the separate Table view for rows. |

## Inspect and select

Single-click a tile, table row, or plot point to inspect that observation.
Double-click a tile/row or press Space to toggle selection. Use Shift with the arrow keys
to extend selection in Gallery or Table. Focus and selection carry over when
you change views. Resize the filter rail and inspector by dragging their
dividers or using the arrow keys on the focused divider.

Press Enter on a focused ROI or choose **Open image viewer**. Use the wheel
to zoom at the pointer, drag to pan, and use the arrow keys to move through
loaded results. Use `0` for Fit, `1` for 1:1, and `M` for line measurement.
The viewer can show detection bounds, a mask overlay, and a scale bar.
Measurements are in crop pixels.

## Annotate and export

In Registry, use the label hierarchy to filter the current scope. Project
editors can stage a label in the classification tray and apply it to the
focused observation. Use **Annotate** or **Edit focused annotation** to view
history and edit a label. Controlled target/image descriptor chips replace
routine note entry; historical notes remain readable.

The lower annotation pane identifies its target: selected ROIs, the focused
ROI, or a saved selection snapshot. **Select page** adds the current page;
**Select all matching** prepares exact membership in a background job, including
unloaded pages and optional exclusions. Batch labels, descriptors and review
decisions run as durable jobs, report concurrent-edit conflicts and support
compensating undo. Selection persists across pages and filters.

Managers can open **Project configuration → Vocabulary** beside the project name
to start from the built-in catalog,
import JSON concepts, or fork and edit a published vocabulary. Drafts validate
before publication; referenced historical terms remain identifiable.

Classifier confidence and prototype similarity appear as separate evidence in
the inspector, with explicit agreement/disagreement. Evidence is keyed to the
immutable model artifact; the UI resolves the latest stored successful result
for each ROI across runs, retaining incomplete parent-run status. The automatic source is shown first; source selection is a
disclosure, not a prerequisite for inspecting evidence.

**Export selected** or **Export all matching** prepares a selection snapshot and
opens Export. **Queue saved-selection geometry export** creates a durable job and artifact;
the ZIP includes measurements, captured annotation/review/descriptor snapshots
and a checksummed manifest. Large downloads stream directly to a file where the
browser supports it; the memory-backed fallback is limited to 64 MiB.
[Workspace reference](../workspace.md#export-geometry)

Saved selections are exact server-side membership revisions. They can be reused
for batch annotation and export and retain project, owner, query revision,
membership, and annotation/review snapshots. **Select all matching** first creates
an automatic snapshot of the current query; it does not freeze the project. A
project freeze is a separate whole-project revision that fixes scientific inputs.

Review does not expose a manual saved-selection/freeze list. Selection snapshots
are internal durable inputs for bulk and export operations; project Freeze is the
separate lifecycle action. See [project postprocessing policy](../project-postprocessing.md).

## Freeze and thaw the whole project

Managers choose **Freeze project** from Review. The readiness preview covers the whole project's active
Production-preferred assets independently of current gallery filters. Complete
the outstanding processing before freezing the project. A frozen project revision fixes its
scientific inputs and evidence while allowing revisioned human annotation.
Queued postprocessing creates manifested transformations and stored coordinates;
filtering those products does not refit the analysis.

**Thaw project** reopens processing and archives/removes the old postprocessing
products from active plot choices. Original data, evidence and annotations stay
intact. Referenced historical analysis artifacts are retained. Freezing the project again
creates a new revision. Unavailable analysis products show their reason and
coverage instead of implying that every ROI was analyzed.

Use **Project configuration → Collections** to create or inspect the catalog;
**Collection actions** in Review applies membership changes to its explicit
selection/query. See [project configuration and analysis defaults](../project-configuration.md)
for codec permissions, readiness and current PCA/UMAP/clustering parameters.

## Evidence coverage

Evidence is eligible per ROI when its packet succeeded, even if the parent run
is still running; the run status remains visible in provenance. The ML tile badge
is classifier confidence (percent). Prototype similarity is separate, and the
disagreement filter means classifier class differs from prototype class. Local
project terms may be added beside immutable published vocabulary concepts.

Review uses a flat sidebar with task tabs and removable applied-filter chips
above the results. Tables sort globally before pagination; a gear configures
columns. Gallery ordering retains Order and Shuffle. Fit tiles/1:1 pixels and
scale live in the persistent image footer; Normalize height is removed.

Production selection requires manager confirmation and a fresh revision check.
**Process → Processing steps** assesses a bounded asset page against the selected
preset, depicts required stages and optional ML, and adds incomplete assets to
the existing run basket. A global missing-only population planner remains future
work. ROI archive import belongs to **Import → Collections**. See the
[processing and Review record](../processing-review-2026-12-05.md).
