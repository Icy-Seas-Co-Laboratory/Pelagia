# ROI collections and Oracle Builder exchange

Collections are project-local working sets. A source asset's existing collection
tag remains compatible with v1; explicit ROI memberships are independent. Adding,
copying or moving a membership never duplicates the scientific observation.
Create an empty collection under **Project configuration → Collections**, assign
one with autocomplete from the focused inspector, or use **Collection actions**
in Review for selected, matching or saved populations. Durable batch operations
capture exact selection snapshots without freezing the project.
Moving requires an explicit source collection. Controlled descriptor chips use
the project's published vocabulary; **Project configuration → Vocabulary** manages its terms.

## Source filmstrips

In Process, choose Assets or Collections and the filmstrip renderer. The main
preview shows a frame from the focused source asset. The strip contains one
first-frame thumbnail per asset, including in Collections. Select an asset, then
use its frame slider, frame number or previous/next buttons to scrub within that
asset; a new asset starts at frame one. Collection member assets are loaded in
bounded pages without expanding their individual frames. Archived registrations
are excluded from source members, asset/frame counts and preview availability;
their stored provenance and existing collection records remain intact. Preview requests are
cached and obsolete requests are cancelled. Temporary preview-capacity HTTP 429
responses receive at most five abortable backoff waits (six attempts total);
other errors remain failures. The focused asset's first-frame inspection and
filmstrip share the same rendition request. On narrow screens, scroll the main pane to reach the scrubber and
thumbnails while the run basket remains separate. The compact central header
contains the Gallery/List/Filmstrip selector; the preview fits the remaining
height. The Run basket defaults to 100 px (76–140 px resize range), with
collapsible member details and preset/revision/application controls. ROI-only collections remain accessible through Review, without
inventing source assets or frames.

## Import directly into Review

Use **Import ROIs** in an open project's Review workspace. Supply a server path
inside an allowed import root, inspect the dataset and select or name its
collection. This is a server-side import, not a browser upload. Supported sources
are Oracle Builder SQLite datasets, official portable export directories, and
ZIPs containing one self-contained SQLite dataset. Unsupported external ZIP
sidecars are rejected rather than guessed. Inspection pins the source digest;
changed or invalid data must be inspected again.

Unknown acquisition context, telemetry, calibration and absent masks stay
unknown. Oracle's recorded crop coordinates are retained without promoting them
to source-frame lineage. Imported ROIs can be annotated, tagged, collected,
selected, exported and included in project finalization without synthetic source
assets. Incomplete imports stay outside public observation queries until atomic
publication.

For native Oracle datasets, classification reviews remain associated with the
annotation they reviewed. A new classification enters Pelagia without a current
review until that classification is reviewed. Oracle image and target descriptor
revisions appear in the corresponding Review tag scopes.

**Preserve as unavailable** is the default missing-mask policy. The explicit
threshold option derives new masks from the imported images using a pinned preset
revision. It applies the threshold stage to imported pixels rather than rerunning
the preset’s preprocessing/refinement pipeline; it cannot recover original masks. Its manifest records the resolved
algorithm/settings and input/output digests. Read the import report before using
these derived products as training truth. Mask training requires both candidate
and accepted truth masks; classification training does not require masks.

## Export a training dataset

Select ROIs in Review and open Export, then validate the **Oracle Builder training
dataset** population. The default requires accepted labels and verified review
assertions. Verification can be explicitly waived for classification, but rejected
labels do not become accepted labels. Queuing creates a background export from a
frozen selection, not the current mutable filter or annotation state. Download
its completed SQLite artifact and import it into Oracle Builder or another
Pelagia project.

Oracle's trainable tables are accompanied by a versioned Pelagia preservation
extension. The extension retains original identities, scientific lineage,
annotation/review histories, collection/tag snapshots, model evidence, payload
roles and unknown supported metadata. New project-local UUIDs are mapped to
external source identities. Local audit actors identify the importer; external
actors remain provenance. Native ROI and mask bytes are verified against their
stored descriptors. Known measurements and ROI indices return to canonical
Review fields after re-import. Oracle training geometry uses image-local pixels;
original recorded Pelagia geometry remains separate. Source video/frame payloads
are external lineage and are not bundled into the ROI training archive.
Current Oracle item bindings reject archives whose training tables have been
externally edited while their Pelagia preservation extension remains stale.
Reconciling those external edits requires a future explicit merge workflow.

A partial export includes selected items and their dependencies. Opaque legacy
records whose ownership cannot be established block partial export; export the
whole imported cohort instead. Keep the Pelagia extension with the SQLite archive
for preservation; an Oracle-only export without it has Oracle's narrower metadata
contract. These archives are scientific interchange products, not full database
or installation backups.

## Operations and validation boundary

Workers need `registry_load` and `registry_export` capabilities, in addition to
selection and finalization stages. The v2 endpoints live below
`/v2/collections`, `/v2/roi-interchange`, and the existing observation/selection
routes. Migrations 0065–0068 add the catalog, direct-import lineage, assetless
finalization and exact frozen history records. Apply migrations through the
normal installation workflow; do not discard existing stores.

Focused tests exercise real isolated PostgreSQL schemas and representative ROI
payloads. Large archive admission, sustained throughput and 100-million-ROI
operation still require workload benchmarks. Bounded page queries and durable
jobs alone do not establish that scale.

## Acceptance recorded December 4, 2026

The full backend suite passed **1,391 tests**, with five environment/opt-in skips,
before the final scalar-restoration and collection-name lookup adjustments. The
focused exchange/collections/finalization/API suites were rerun after those
adjustments: **48 passed**. The final five-scenario browser run passed again. Existing v1 tests are included in the broad run. Contract generation,
client typing, Svelte diagnostics and the production web build also passed.

Five live browser scenarios cover asset/collection scrubbing, focused and batch
collection assignment, Review query/finalization, controlled vocabulary chips,
and import → verify → training export → download → re-import into another project.
Tests use isolated PostgreSQL/API/worker services. Representative microscopy crops
and synthetic tiny AVI inputs exercise mixed aspect ratios, missing masks and
unknown measurements. Captures were inspected at desktop and narrow widths in
light and dark themes; the thumbnail row is checked against the run basket's
visible boundary. A separate narrow-screen check scrolls to the controls,
advances the collection slider and verifies that the thumbnail strip is reachable.

Examples from the local acceptance artifacts:

- [Collection filmstrip, dark desktop](../../tmp/review-visual/artifacts/process-collection-filmstrip-dark-1440x900.png)
- [Collection working set, light desktop](../../tmp/review-visual/artifacts/review-collections-light-1440.png)
- [Imported ROIs, dark desktop](../../tmp/review-visual/artifacts/roi-import-dark-1440.png)
- [Re-imported training collection, narrow](../../tmp/review-visual/artifacts/roi-reimport-dark-390.png)

These captures are local ignored runtime artifacts. The implementation includes
migrations 0065–0068; acceptance did not migrate or restart an existing user
installation. Current admission is capped at 64 GiB per source and 512 MiB per
payload/folder member. Export still retains identity/deduplication maps proportional
to the selected cohort and reads individual blob objects into memory. Whole-project
exports at 100 million ROIs need further work on disk-backed mappings, streaming
blob I/O and measured resource budgets. This milestone makes no readiness claim
at that scale.

## Virtual collection browsing — December 5, 2026

Import and Process present a collection as one virtual asset in List, Gallery and
Filmstrip. Its summary shows source asset count and total frame count. Collection
filmstrips contain collections, and the focused preview traverses the member
assets' concatenated frames in deterministic filename/UUID order. Captions retain
the source asset and its local frame number; no source bytes or lineage change.
The backend resolves a bounded offset/window in SQL and aggregates registered
frame counts without generating preceding frames. Empty and ROI-only collections
have no invented source preview; their ROI membership remains accessible through
Annotate. Collection names still edit inline in Import.

This supersedes the earlier source-member strip design for Collections. The
standalone Assets filmstrip continues to show one thumbnail per asset and scrub
within that asset. Collection membership edits can change the live timeline;
this browser is not an immutable selection or finalized analysis artifact.

Acceptance: 13 focused media-browser/collection/rename tests and five isolated
browser scenarios passed. Tests cover two AVI boundaries and a still image,
truthful empty state, inline naming, source-frame provenance, bounded requests
without member pagination, and asset-local filmstrip behavior. Light/dark desktop
and narrow captures were inspected in ignored `tmp/virtual-collections/`. Svelte,
API-client and generated-contract checks pass. A 100M-frame SQL regression checks
deep window/count resolution; it is not an end-to-end scale benchmark.

The isolated production web build also passed. The local API was refreshed and
the running web server responds successfully. No processing jobs were queued.
