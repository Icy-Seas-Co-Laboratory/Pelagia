# Pelagic Registry UI review

The reference was the Registry workspace in PelagiaView, especially its
independently scrolling image results, separate focus and selection, and compact
display controls. The desktop app also follows the applicable Review patterns in
[Pelagia’s UI standard](../../PELAGIA_V2_UI_STANDARD.md).

## Fixed in this pass

| Area | Change |
| --- | --- |
| Gallery | Explicit tile rows and a dedicated result scroller prevent a 500-item page from flattening into strips. Tall and wide images retain their aspect ratio. |
| Image scale | Fit tiles and Original pixels are distinct modes. **1:1** maps one raster pixel to one display pixel, including on Retina displays. The slider covers **0.1×–10×**. Original-pixel mode requests full-size images near the viewport and marks proxy fallbacks. This is display magnification. Physical calibration is separate. |
| Workspace shell | Open, Import, and Dataset menus leave room for the active file name. At narrow widths, Browse and Inspect open their panels without taking the gallery out of view. |
| Filters and selection | The result header shows the total match count. Applied filters can be cleared. Shift-click follows a selection anchor, hidden selections are counted, and batch review resolves every selected ROI from SQLite in one transaction. |
| Inspector and dialogs | The active ROI controls the preview and provenance. Dialogs support Escape and keyboard focus containment. Preview, mask, comparison, and metadata dialogs use the app theme. |

## Recommended structure changes

| Priority | Recommendation | Options and tradeoffs |
| --- | --- | --- |
| Implemented | Put review actions beside the image and make the lower inspector easier to scan. | Start with **Curate**, **Evidence**, and **History** sections or tabs. Keep label and verification visible in Curate. A tabbed inspector saves height, while collapsible sections allow simultaneous comparison. |
| Implemented | Split project and collection navigation from filters and taxonomy. | Keep a persistent navigation rail with **Collections**, **Filters**, and **Saved views** tabs. A compact applied-filter strip in results can expose active terms and remove them individually. |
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
