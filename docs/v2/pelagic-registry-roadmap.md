# Pelagic Registry roadmap

Pelagic Registry already curates Oracle V1.5 working classification databases,
imports image folders and SQLite files, and writes full preservation copies.
Supported Pelagia-bound classification archives also support reconciled edits.
This roadmap tracks the work from the
[implementation prompt](pelagic-registry-codex-prompt.md).

| Milestone | User outcome | Dependency |
| --- | --- | --- |
| 1. Round-trip edits and releases | Edit a Pelagia-exported archive and return it to Pelagia or Oracle Builder with its history intact | Existing Oracle V1.5 and Pelagia exchange contracts |
| 2. Collections, import, and metadata | Build a project from files, folders, and databases, then organize ROIs into named collections | Collection portability needs the contract from milestone 1. Native file selection and metadata form work can run in parallel. |
| 3. Compare datasets and transfer ROIs | Inspect shared, missing, and conflicting ROIs, then copy or move a reviewed selection | Stable identities and collection membership from milestones 1 and 2 |
| 4. Review workspace parity | Curate larger sets efficiently with saved views, structured history, a full ROI viewer, and bulk actions | Query and selection contract from milestone 3. Independent UI controls can land earlier. |
| 5. Mask and geometry editing | Correct truth masks and, where supported, revise geometry with traceable scientific lineage | Round-trip revision and payload coverage from milestone 1 and the viewer from milestone 4 |

## 1. Round-trip edits and releases

**Implemented and tested for supported classification archives.** The live
acceptance test covers an edited archive through Pelagia re-import and re-export.
Registry also checks stale bindings, rollback, and immutable Oracle checkpoints.
Unsupported and externally diverged inputs can still be inspected and exported.

- Extract the archive binding and preservation-record handling into a shared
  SQLite layer used by both Registry and Pelagia. Validate the starting binding
  against the current Oracle rows. Apply the edit, update its corresponding
  preserved records, and record provenance in the same transaction. Retain
  historical assertions, source identities, unknown fields, and opaque payloads.
- Start with classification, classification reviews, and both descriptor scopes.
  A label change creates a new assertion. Reviews stay on the revision they
  reviewed. Treat an ROI flag as a separate record so it can survive relabeling.
  Add per-edit and bulk history with an explicit actor, time, and prior revision.
  Undo appends a compensating action and refuses to overwrite an intervening edit.
- Reopen or fork frozen datasets using Oracle's lineage rules. Offer a standalone
  preservation export for continued editing and a separately validated, frozen
  training release. State what each release includes, check label or mask
  readiness before writing, and record exact membership and fingerprints.
- Keep unsupported or externally diverged archives available for inspection and
  full preservation export. Report the affected items and which fields diverged
  when a safe comparison is possible. Offer explicit reconciliation for
  supported conflicts after the ordinary round trip passes.

**Acceptance.** Edit a real Pelagia archive, export it, import it into Pelagia,
and export it again. Compare original and current image and mask bytes, source
identities, labels, reviews, descriptor history, model evidence, and unknown
metadata. Validate the same export in Oracle. Interrupt a write and retry it,
then prove an external edit creates a conflict without a partial commit. Verify
that a frozen training release passes Oracle preflight for its dataset type.

## 2. Collections, import, and metadata

**Implemented for native working datasets.** Registry supports individual
image selection, folder mappings, collection-level curation and native subset
export, and versioned source documents. Pelagia imports populated Registry
collections and retains their metadata snapshots. Bound or opaque SQLite graphs
still use whole-dataset preservation export when a safe subset cannot be proven.

- Store named collections, membership, collection metadata, and their revisions
  in a versioned extension inside each dataset SQLite file. Keep the project
  catalog for organizing managed files. A single ROI can belong to several
  collections while retaining one identity, payload, and curation history.
- Support empty collections, rename, archive, and membership changes. Within
  one dataset, copy adds membership and move adds the destination and removes
  the selected source membership atomically. Record both actions and support
  undo. Collection exports include their dependent records. When opaque records
  cannot be assigned to a subset safely, offer a full preservation export.
- Add native multi-file image selection and expand the folder preview to let
  users map directories to collections, class labels, or acquisition groups.
  Preview unreadable files, duplicates, unsupported formats, and sidecars.
  Preserve original bytes and relative source paths. Apply an explicit choice
  to skip, retain, or resolve duplicates, and reject changes to the inspected
  source before committing. Continue to import folder-derived labels as
  candidates until a curator accepts them.
- Extend the metadata editor across dataset, collection, and source-document
  scopes. Include dataset identity and version, contributors, license and
  citation, source and acquisition context, instrument, calibration and imaging
  polarity, and curation provenance. Support attaching and revising source
  documents with raw text, parsed values, and history preserved. Keep unknown
  fields and record the origin of each value applied from a sidecar.

**Acceptance.** In one project, import selected images, a mixed folder, a class
tree, and an original SQLite dataset. Move and copy membership, then undo both
and reopen the project. Export a collection and reopen it in Registry, validate
it in Oracle, and verify the collection and applicable metadata in Pelagia.
Exercise calibrated and uncalibrated images, malformed sidecars, and duplicates.

## 3. Compare datasets and transfer ROIs

**Implemented for native same-task transfers and exact comparison.** The
Registry comparison cache supports two collection scopes, match reasons, and
field differences. Native transfers preview conflicts and record a durable
receipt. Moves remove source membership after the copy commits and can resume
from the destination. Transfers with bound archives, unresolved controlled
taxonomy mappings, or opaque extensions still fail closed. The comparison
index is rebuildable, and large-project scaling remains unverified.

- Support **Only in A**, **Only in B**, **In both**, and **Matches with differences**
  for two datasets or collections. Match by preserved ROI identity or exact
  encoded-image digest and show the basis of each match. Report same identity
  with different bytes and many-to-many content matches as conflicts for review.
  Compare annotations and review state, descriptor scopes, metadata, geometry,
  masks, and available model evidence side by side.
- Maintain a disposable project-local SQLite index for source identities,
  encoded-image digests, membership, and filterable fields. Fetch original
  records from the dataset files. Build the index in resumable batches, use it
  for indexed joins and stable pages, and refresh affected files after local
  writes or external changes. Revalidate authoritative records before applying a
  transfer or bulk resolution. Expose index freshness and a rebuild action.
- Ship cross-dataset **Copy** with a preview of identity, vocabulary, metadata,
  and task-type conflicts. Carry the dependency graph, including original bytes,
  annotations, reviews, descriptors, and evidence associated with the copied
  ROI. Use explicit policies for ambiguous matches and keep a transfer receipt.
- Add cross-dataset **Move** once copy and retry are verified. Use a durable
  transfer record, commit and validate the destination, then remove the
  requested source membership or retire the item under the agreed history
  rules. Recover safely if the app exits between those steps. Keep a user-facing
  distinction between removing a membership and retiring an ROI from a dataset.

**Acceptance.** Compare fixtures with shared identities, byte duplicates,
one-to-many matches, and conflicting annotations. Rebuild after an external
change and compare the result to a direct source query. Kill a transfer after
destination commit and verify that retry produces one destination copy and the
correct source state. Record cold indexing, warm comparison, and browsing times
on representative multi-database projects before making scale claims.

## 4. Review workspace parity

**Implemented for saved views, frozen selections, and the ROI viewer.** Saved
views retain collection scope, filters, sort, layout, and columns. Frozen
working classification selections can drive bulk classification, review, tags,
flags, membership changes, and supported subset exports. The viewer supports
keyboard navigation, pan, fit, and bounded intrinsic 1:1 display. The workspace adds label
search, a compact gallery, searchable taxonomy paths, scoped descriptor
suggestions, and model-evidence filters.

- Add named saved views with filters, sort, columns, layout, and collection
  scope. Keep appearance and shortcut preferences at user scope, and saved
  queries at project scope. Keep focused ROI, selection, and filtered
  population distinct. Make **Select all matching** freeze exact membership
  for bulk annotate, verify, tag, flag, move, and export operations.
- Bring over the Registry controls most useful for sustained review. Add
  searchable taxonomy hierarchy, selectable vocabulary terms with separate
  image and target descriptor suggestions, review/evidence and geometry
  filters, density and original-pixel views, and configurable shortcuts.
  Show human assertions, predictions, and their provenance distinctly.
- Add a keyboard-navigable ROI viewer with zoom, pan, fit and 1:1 modes,
  explicit scale, and independent overlays when available. Make the history
  panel readable by action, actor, and time, with prior and current values.

**Acceptance.** Curate a filtered selection spanning multiple pages, change the
filter, reopen the project, and confirm that saved views and selection behavior
are predictable. Verify representative imagery in light and dark themes, desktop
and narrow layouts, and keyboard-only workflows. Test responsive multi-file
operations in the native app as well as the browser harness.

## 5. Mask editing and geometry history

Registry 0.2 retires bounding-box and crop editing. Existing geometry revisions
remain readable and retain their source lineage.

**Implemented for native Oracle V1.5 working files.** The mask workspace
shows candidate and truth overlays on the exact stored ROI grid. Edits append
an accepted revision and preserve the source image and candidate. Native
bounding-box and supported lossless crop corrections create a derived ROI with
explicit source geometry and fresh review requirements. Bound mask and geometry
writes remain outside the supported preservation contract. Geometry revisions
use whole-file export pending subset lineage support.

- Add candidate and truth-mask overlays and a focused mask editor with brush,
  erase, and undo. Save a new accepted mask revision with the actor, source
  revision, and coordinate frame. Keep candidate masks and original image bytes
  intact. Validate shape, binary values, and alignment before save and release.
- Add bounding-box and crop corrections using explicit image-local coordinates
  and preserve any separately recorded source-frame geometry. Changes create a
  new revision. Mark measurements and model outputs that depend on prior
  geometry for recalculation, and require review before carrying a label or mask
  onto materially changed geometry.

**Acceptance.** Edit masks and geometry on non-square, resized, and calibrated
fixtures and verify alignment, revision history, undo, and exact payload
preservation. Re-import into Pelagia, validate a frozen mask-refinement release
in Oracle Builder, and check that no stale evidence is presented as current.
