# Import and Production workflow — December 5, 2026

## Accepted behavior

The project Production target pins an immutable preset revision. Saving a newer
revision asks whether to update the target or keep the pin. This target describes
desired processing; it is separate from each asset's preferred completed result.
Changing it does not promote, overwrite, reprocess or retarget queued work.

The target appears in Process → Presets, the actual destination of the Presets
route. Process readiness and Status's bounded asset pages compare exact stage
fingerprints with it. Explicit revision comparisons remain supported independently
of the project default for future intercomparison tools. Collection Status rows
remain operational history and link to Assets for exact target assessment.

Run basket contents are represented by a focusable count with a bounded tooltip.
The desktop basket is one line with preset/revision, Preview run, Clear and Close.
The default is the pinned revision, including when a newer revision exists; Apply
waits until the target is loaded. A manually chosen alternative remains explicit.
Tools stay at the bottom of the Process sidebar. Queue navigation preserves the
browser document and authenticated workspace.

Import separates Browser → Assets / Collections from adding raw sources or an
image archive. Both browsers offer list, gallery and filmstrip views. Filmstrips
show one source asset per thumbnail and scrub frames inside the focused asset.
Collection membership and metadata determine the inspector context; ROI-only
collections link to annotation rather than inventing recoverable source frames.
Collections rename inline with a pencil, Enter/blur to commit and Escape to cancel.
Asset filenames remain read-only.

Raw registration requires scan type and acquisition polarity. Selecting sources
and choosing those facts starts the verified preview; context changes invalidate
and replace that preview. Stale or incomplete previews cannot register. Preview
is separate from the explicit registration action and does not start processing.

`/import/archive` provides a dedicated inline form for SQLite ROI archives and
named collections. It preserves recorded metadata, offers an explicit policy for
missing masks and skips raw-image processing. Finalization protects new ingestion;
existing assets and collections remain readable. Unknown historical archive
metadata is not replaced with guessed acquisition facts.

## Persistence and compatibility

Migration `0071_project_preset_targets` adds the project-scoped target and immutable
change history. Composite foreign keys keep project, preset and revision aligned;
manager-only updates use an expected revision and compare-and-set. Previous-schema
upgrade and repeated migration application are tested. v1 defaults and API
functionality are preserved.

Collection renaming uses stable IDs and optimistic expected names. Active and
archived legacy asset tag arrays are updated atomically, preventing the old name
from reappearing when the asset catalog is synchronized or a registration restored.
ROI identities, memberships, image references and archival metadata remain intact.
Conflicting names and concurrent edits return a conflict rather than silently
merging collections.

The Collections inspector reports aggregate active-source size and recorded
duration. If duration is available for only some assets, the inspector shows
how many are included in the total. Editors can rename or delete a collection there.
Deletion requires typing its displayed name, removes its legacy tag and Review
membership atomically, and retains the source assets and ROI records. A last
removed source tag becomes `none` so the compatible asset registration remains
valid.

## Verification

- Backend integration: 60 tests passed across project targets, readiness, Status,
  collection identity/rename/isolation/concurrency, project settings and mandatory
  source-registration context. Fifteen collection/interchange regression checks
  also passed, including canonical-name reuse without an implicit rename.
- Pinned basket: R1 remained selected after R2 existed; desktop controls remain
  on one horizontal row. Tooltip bounds and real bottom-anchored Tools were
  checked. On narrow screens controls wrap with enough pane height to keep
  Preview run above the status footer; light/dark/narrow checks passed.
- Job Queue: navigation preserved a document-load sentinel.
- Raw Import → Process and immutable preset → recorded products workflows passed.
- Archive page, finalized guard and training export/re-import roundtrip passed.
- Production UI: Explorer Keep/Update and actual Process Presets controls passed.
- Import's final four-flow bundle passed: every gallery/filmstrip thumbnail and
  scrubbed frame decoded; asset inspector follows initial filmstrip focus;
  inline Escape/Enter renaming preserves identity; finalized browsing stays
  available while raw ingestion is blocked; the required-context preview
  registers successfully.
- Folder breadcrumbs and short location chips replace repeated full paths.
  Registration preview uses the main pane and provides a Back to sources action.
  Reported source-frame counts are distinguished from stored extracted frames.
- Svelte diagnostics: zero errors and warnings. API client type check, generated
  contract check and production build passed. Node's existing artifact
  module-type warning does not prevent compilation.
- Migration 0071 was applied to the local stack; API was refreshed with its
  existing environment and PostgreSQL health passed. No worker stack or
  processing run was started against the user's project.

Fresh ignored visual artifacts are in `tmp/import-production-final/`
(Import browsers, raw preview and inline rename), `tmp/import-workflow-archive/`
(archive page and lossless roundtrip), and `tmp/import-production-target-final/`
(Production controls and update prompt). Basket/Queue/processing captures are
in `tmp/import-production-basket-final/` and
`tmp/review-visual/artifacts/process-browser-*.png`. Checks cover light/dark 1440/1280 desktop and 390px narrow
layouts with microscopy imagery and actual decoded AVI frames.

This is functional and visual acceptance, not a large-catalog performance claim.
Target assessment remains bounded to loaded asset pages. Catalog/collection member
paging avoids loading every source into the browser. Full comparison studies and
100M-ROI responsiveness still need separate implementation and measurement.
