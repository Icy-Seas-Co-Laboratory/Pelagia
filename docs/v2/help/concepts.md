# Projects, images and ROIs

| Term | Meaning |
| --- | --- |
| Project | The boundary for imagery, processing, vocabulary, collections and permissions. |
| Asset | An imported source, such as a video or an image sequence. |
| Frame | One image from a source asset. |
| ROI | A cropped observation, with an image and any recorded mask, measurements, evidence and annotations. |
| Collection | A named working set. Adding an ROI to another collection does not duplicate its stored image. |
| Preset | A saved recipe of processing settings. |
| Preset revision | An exact saved version. A later edit creates a new revision. |
| Run / job | Recorded execution of work. Queued work is not yet complete. |
| Generation | One particular set of processing results for a source asset. |
| Production | The chosen completed generation for each asset. Earlier generations remain available. |

## Why similar-looking ROIs can appear twice

Different processing generations can describe the same original object. The
default retained-results scope includes those alternatives. It is useful for
comparison, but it is not automatically a count of distinct biological objects.
Use the explicit Production scope when you want each asset's chosen result.

## Missing information is not zero

Imported ROI collections may have no original frame, calibration or mask. A
missing measurement or an unknown historical processing stage does not mean a
zero-valued measurement or a confirmed failed stage. Pelagia preserves that
distinction.

Related: [Production results](production-results.md),
[Importing collections](imports-and-collections.md), [Model evidence](ml-evidence.md).
