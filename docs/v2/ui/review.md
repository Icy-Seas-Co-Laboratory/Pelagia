# Review scientific observations

Open **Review** to browse the project's Production observations across
sources. Narrow the scope by source or open a run or retained generation from
**Process**. The filter rail applies its search and filters to the chosen
scope on the server. Additional results load as you browse.

| View | Use it to |
| --- | --- |
| Gallery | Compare ROI images visually. Choose Fit, Original pixels, or Normalize height, then adjust the gallery scale. |
| Table | Scan ROI thumbnails alongside measurements. Use the thumbnail scale slider to change preview size and row height. |
| Plot | Compare two numeric measurements, color by source or explore k-means clusters, and brush displayed points into the selection. |
| Registry | Review current human labels in Images or List, filter by taxonomy, and annotate from the classification tray. |

## Inspect and select

Single-click a tile, table row, or plot point to inspect that observation.
Double-click or press Space to toggle selection. Use Shift with the arrow keys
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
history and edit a label or note.

Send a selection from a single generation to **Export geometry**, or open
Export and choose a whole generation. The geometry ZIP contains observation
measurements, area bins, and a checksummed manifest. [Workspace reference](../workspace.md#export-geometry)
