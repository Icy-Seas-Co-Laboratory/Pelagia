# Export results and training data

Start with the population you intend to export. A focused ROI is not the same
as the selected ROIs, and a page of images is not the entire filtered dataset.

1. Apply the relevant filters or choose a collection.
2. Select the intended ROIs, or explicitly select all matching results.
3. Choose an export type and inspect its count and validation requirements.
4. Queue the export, wait for completion, then download the artifact.

Large selections are captured on the server so processing does not depend on
loading millions of IDs into the browser. Captured export inputs are stable;
if you change annotations after capturing a selection, recapture the selection
before making an export that should contain those new decisions.

## Choose the right output

| Output | Intended use |
| --- | --- |
| Geometry export | Tabular ROI measurements and coordinates; not a complete image archive. |
| ROI archive | Portable ROI images and recorded metadata for lossless interchange. |
| Training dataset | A dataset prepared for Oracle Builder, with the selected label/review policy. |

Training validation can require verified annotations. Disabling a verified-only
gate is a deliberate policy choice; it does not verify the annotations. Inspect
the readiness counts instead of assuming that an image's model prediction is a
human training label.

## What an archive cannot restore

Lossless interchange preserves recorded ROI metadata. It cannot reconstruct an
original source frame, physical calibration or a mask that never existed.
Explicitly deriving a missing mask creates derived data and should be recorded
as such.

Related: [Selection and annotation](annotation.md),
[Importing collections](imports-and-collections.md), [Model evidence](ml-evidence.md).
