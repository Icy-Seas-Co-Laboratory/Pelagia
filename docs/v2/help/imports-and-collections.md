# Importing sources and ROI collections

Use **Import → Add raw sources** to browse server files and folders. Select
**Add** for a path, choose its scan type, line-scan axis if applicable, polarity,
and optional collections, then choose **Add to import queue**. You can mix paths
with different settings. New paths start with your last image settings and
empty collections.

Choose **Review import queue** to start background discovery. You can leave
the page and return to check its progress. After verification, choose
**Register ready sources** to register the batch. Processing starts separately.


Use **Import Image Archive** for an Oracle Builder SQLite dataset or a Pelagia ROI archive.
Those ROIs join the project as a collection and can be reviewed immediately.
An archive can retain its original metadata. If masks are absent, the import
screen can offer an explicit threshold-derived mask option; choose it only when
that replacement is scientifically acceptable.

Registered sources appear in **Process**. Select assets there, choose a saved
preset, preview the proposed work, and submit it. Archiving a source removes it from active browsing while retaining its recorded
history. The original source file stays in place.

Browse existing **Assets** and **Collections** in list, gallery or filmstrip views.
The filmstrip keeps one item per asset and scrubs within that asset. Rename a
collection with its pencil: Enter or leaving the field saves, Escape cancels.
Filenames stay unchanged. Existing data remains readable after finalization;
new raw-source and archive imports require Revert to Processing.
