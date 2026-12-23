# Pelagic Registry UI review

The reference was the Registry workspace in PelagiaView, especially its
independently scrolling image results, separate focus and selection, and compact
display controls. The desktop app also follows the applicable Review patterns in
[Pelagia’s UI standard](../../PELAGIA_V2_UI_STANDARD.md).

## Fixed in this pass

| Area | Change |
| --- | --- |
| Gallery | Explicit tile rows and a dedicated result scroller prevent a 500-item page from flattening into strips. Tall and wide images retain their aspect ratio. |
| Image scale | The **0.1×–10×** slider resizes fitted previews and magnifies original pixels. **1×** in Original pixels maps one raster pixel to one display pixel, including on Retina displays. Original-pixel mode requests full-size images near the viewport and marks proxy fallbacks. Physical calibration is separate. |
| Workspace shell | Open, Import, and Dataset menus leave room for the active file name. At narrow widths, Browse and Inspect open their panels without taking the gallery out of view. |
| Filters and selection | The result header shows the total match count. Applied filters can be cleared. Shift-click follows a selection anchor, hidden selections are counted, and batch review resolves every selected ROI from SQLite in one transaction. |
| Curation | The bottom results bar applies classifications, reviews, flags, and descriptors to the selection, including offscreen ROIs. With an empty selection, the bar targets the focused ROI. |
| Inspector and dialogs | Summary shows the focused ROI's classification, review, flags, and descriptors alongside the Evidence and History tabs. Dialogs support Escape and keyboard focus containment. |
| Table | ROI thumbnails serve as selection controls. The table thumbnail scale is saved with the curator profile. |
| Recovery and copies | Dataset Edit History opens restored SQLite copies from named and session-start checkpoints. The ROI History tab restores classification revisions. Save a Copy saves the full database and Export a Copy follows the active scope. |
| ROI deletion | The results action menu confirms deletion of the focused ROI or selected ROIs in a native working dataset. The deletion event links to a pre-deletion checkpoint in Edit History. |

## Recommended structure changes

| Priority | Recommendation | Options and tradeoffs |
| --- | --- | --- |
| Implemented | Make the lower inspector easier to scan. | Keep **Summary**, **Evidence**, and **History** in the inspector and place curation controls in the results pane. |
| Implemented | Split collection navigation, filters, and taxonomy. | Use section dividers around taxonomy, create dataset labels in a dialog, and keep active filter chips in the results pane. |
| Implemented | Give bulk curation an explicit action bar. | Show the affected population, count outside the visible results, operation, and undo in one place. Keep the frozen-query path for durable all-matching actions. |
| Implemented | Add resizable desktop rails and a thumbnail-density preference. | Reuse the keyboard-adjustable resize pattern from PelagiaView. Persist widths per window class and start with fit tiles on new workspaces. |
| Later | Introduce a dedicated import and release workflow. | A guided import can preview folder mapping and metadata before committing. A release review can show exact collection membership and missing labels or masks before writing a checkpoint. |
| Later | Profile and virtualize the gallery and comparison views. | Measure on representative datasets around 20,000 ROIs, including full-resolution demand and paging. At extreme magnification, preserve the ROI under review while rows reflow. |
| Later | Add a calibration-aware image overlay. | An optional source-pixel scale bar and ROI dimensions help with orientation. Physical units require verified calibration from the source dataset. |

## Verification scope

The browser workflow exercises real Oracle SQLite fixtures in Chromium and
WebKit. It includes 500 initially loaded tiles in a 650-ROI dataset, subsequent
paging, mixed aspect ratios, light and dark themes, 1440×900, 1280×800, 960×680,
and 390×850 viewports, keyboard selection, a filtered batch review, and actual
gallery pixel measurements at 2× display density. The automation substitutes
test adapters for operating-system file choosers. Representative project
performance and full native dialog interaction remain separate checks.

## Compact workspace implementation

1. Give navigation and the inspector independent, keyboard-operable tabs.
   Keep the preview and viewer entry point above the inspector tabs. Show
   applied filters in the results and let each filter be removed individually.
2. Put selection, outside-results counts, batch operations, and supported
   undo in one results toolbar. Keep focused-ROI edits independent. Check
   filtered, paginated, and frozen selections against SQLite.
3. Add pointer and keyboard rail resizing with separate preferences for
   standard and wide windows. Move density to the gallery footer and keep
   fit tiles as the default for new users. Verify that drawers, pixel scale,
   metadata, and mask curation still work at narrow sizes.

The four items marked Implemented use separate Collections, Filters, and Saved
views tabs, plus Curate, Evidence, and History in the inspector. The batch bar
reports selected ROIs outside the loaded results, including frozen matches.
It keeps batch labeling, review, flags, descriptors, membership transfers, and
subset export separate from focused-ROI actions. Undo covers supported
membership operations and batches where every ROI had a prior label and the
dataset has stayed at the same edit revision. Standard and wide windows retain
separate rail widths. Fit tiles offer Comfortable, Compact, and Dense settings.
