# Get started

Pelagia turns scientific imagery into small observations called **ROIs** (regions
of interest). A typical project follows four steps.

1. **Import** original videos/images, or import an existing ROI dataset under **ROI collections**.
2. **Process** original imagery with a saved preset. Use **Processing steps** to find incomplete work; ML evidence is optional.
3. **Review** images, assign human labels, verify decisions and organize collections.
4. **Export** the selected results or a training dataset, checking its validation requirements first.

**Status** shows recorded work and failures. It is safe to inspect results while
other work continues. Selecting an image does not start processing.

## Before a large run

Open a preset in **Explorer** and inspect representative frames. Check the masks
and object boundaries, not just whether the images look attractive. Save the
preset revision you want, then return to Process to queue it explicitly.

## When processing is finished

**Finalize project** locks imagery processing and evidence so postprocessing can
build stable projections and neighbor data. Human review remains available.
**Revert to Processing** reopens processing and archives those postprocessing
artifacts; it does not erase source images or annotations.

## Find your next action

| You want to… | Open… |
| --- | --- |
| Add original imagery | Import → Add assets |
| Add an Oracle Builder or ROI archive | Import → ROI collections |
| Complete processing | Process → Processing steps |
| Develop a processing recipe | Process → Presets → Explorer |
| Label many observations | Review → annotation image view |
| Change vocabulary or codecs | The gear beside the project name |
| Check failures or queued jobs | Status, or Process → Job Queue |

Use the **?** beside a consequential setting for a focused guide. Display
settings such as zoom, theme and inversion do not change stored scientific data.

Related: [Projects and ROIs](concepts.md), [Processing](processing.md),
[Annotation](annotation.md), [Finalization](project-finalization.md).
