# Importing sources and ROI collections

Use **Import → Add raw sources** to register image files, folders, or video sources. Choose
the mandatory scan type and acquisition polarity. The selected sources are then
verified automatically; register the ready sources after checking the preview. Registration records the source and its acquisition
context; it does not begin image processing and never deletes the original file.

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
