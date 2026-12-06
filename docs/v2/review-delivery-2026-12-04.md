# Review v2 delivery — December 4, 2026

Review now has an annotation-oriented Registry, complete-query sorting and fixed
pages, controlled descriptors, durable population actions, linked plot filters,
and project-wide finalization/thaw. This is the implemented foundation of the
[approved plan](review-implementation-plan.md), with the explicit capacity and
parity limits below. PelagiaView was used as a read-only reference.

## Delivered behavior

- **Query and pages:** all Review renderers share SQL filtering/order, 100/250
  cursor pages, stable UUID ties and reproducible indexed random starts. Counts
  disclose exact versus bounded lower bounds. Taxonomy counts self-exclude the
  current label filter; method suggestions are bounded while method filtering
  still covers the full population.
- **Evidence:** a shared Explorer/Review widget separates classifier confidence
  from prototype cosine similarity and identifies disagreement by recorded
  class identity. Evidence display source and cohort filtering are distinct.
  Gallery/table enrichment is compact; inspection fetches full packet context.
- **Annotation:** Registry uses the shared gallery/table and explicit batch
  target controls. Select page or freeze all matching, including unloaded
  records. Queue labels, tags and review decisions; inspect progress/conflicts,
  cancel, or queue compensating undo. Concurrent edits are preserved.
- **Vocabulary:** managers can create a built-in/custom/imported draft, fork a
  published revision, edit concepts/aliases/hierarchy/selectability/exclusivity,
  deprecate terms and publish. Controlled target/image chips replace routine
  notes. Stable concepts span revisions; new annotation assertions retain an
  immutable label/vocabulary snapshot. Old assertions lacking one are marked
  historically unknown instead of silently rewritten.
- **Export:** a frozen selection drives a queued ZIP64 geometry export with
  provenance and frozen annotation/tag/review snapshots. Server spooling and
  browser file streaming bound buffering; browsers without streamed saving have
  an explicit 64 MiB fallback limit. Existing compatibility endpoints remain.
- **Plots:** add/remove linked plots, edit axes and transforms, and draw/move/
  resize one inclusion rectangle per plot. Rectangles filter the full query
  with AND; each plot self-excludes only its own rectangle. The same paged ROI
  gallery remains underneath. Sampling and invalid displayed domains are
  disclosed rather than treated as exact selected membership.
- **Finalize:** a manager readiness preview describes the project independent
  of current Review filters. Submission seals science writes and queues
  repeatable-read population/evidence capture, followed by manifested geometry
  PCA and separate UMAP/HDBSCAN products for compatible inference-run cohorts.
  Product inputs, parameters, versions, coverage and coordinate identities are
  recorded. Filtering stored products does not refit analyses.
- **Thaw:** cancel/fence the revision's in-flight database analysis, archive and
  deactivate products, and reopen scientific processing. Live plot scopes drop
  archived products; explicit historical references remain inspectable.
  Re-finalizing creates a new revision. Human annotations remain editable while
  project science is sealed.

## Integrity and compatibility

Durable jobs recheck authorization, including global-admin and revoked-user
cases. Selection publication, per-member edits/checkpoints, duplicate workers,
crash recovery and compensating undo are guarded transactionally. Scientific
write guards cover shared database paths and return actionable 409 responses
through the actual application. V1 remains available for open projects; sealed
projects require thaw for scientific mutations through either version.

The standard's left taxonomy/query rail, right image/evidence inspector and
lower annotation pane are retained. Shared evidence helpers and table controls
avoid separate Explorer/Registry implementations. Query controls survive
renderer changes. A browser regression also exposed and corrected a Process
focus/double-click gesture that toggled selection twice.

## Validation

Validation commands and actual results:

- `.venv/bin/pytest -q`: 1,359 passed, 5 opt-in skips, one stale migration
  expectation failed, and two deprecation warnings in 278.63 seconds. The test
  expected the pre-0064 annotation shape. It now explicitly asserts that old
  `label_snapshot` stays NULL and that every previous field is preserved.
- `.venv/bin/pytest tests/test_processing_runs.py tests/test_project_finalization.py tests/test_selection_snapshot_provenance.py -q`:
  13 passed after that assertion correction. No application code changed after
  the full run.
- Opt-in `tests/test_review_ui.py` with the new Review/evidence/transform grep:
  9 Playwright tests passed in 17.4 seconds. Older main visual, linked plots,
  table classification and retained-selection browser scenarios also passed
  in targeted live runs.
- `npm run check -w @pelagia/web`: zero errors/warnings;
  `npm run build -w @pelagia/web`, `npm run contracts:check`, `git diff --check`
  and `bash -n scripts/pelagia_dev_stack.sh` passed.

Focused PostgreSQL/API coverage includes query scopes/cursors/transform domains,
production prototype packets, vocabulary revision/CAS, async freeze,
authorization/cancellation, batch recovery/undo, export provenance,
finalization snapshots/write guards, model cohort separation and thaw fencing.

Live isolated-service Playwright coverage exercises fixed pages, server table
sort, random seed, multiple plot filters, axis transforms, batch labeling,
finalize → stored PCA → thaw, vocabulary fork/edit/publish and descriptor chips,
and frozen queued export/download. Captures use representative microscopy at
1440×900 in light/dark themes, 1280×800 and 390×820. The narrow layout collapses
the lower pane to retain image space. Screenshots are local ignored artifacts
under `tmp/review-visual/artifacts/review-v2-*.png`; they are not production data
or biological accuracy validation.

The [one-million-row benchmark](benchmarks/review-query-2026-12-04.md) records
30 warm requests per query, API payloads, memory and PostgreSQL query plans.
Warm p50 was 17.2 ms recorded order, 21.0 ms area, 17.8 ms random and 24.8 ms for
a sparse rectangle/tag query on the documented local synthetic fixture. These
are single-project loopback measurements, not production service objectives.

## Remaining acceptance gates

- **100M capacity is unverified.** No 10M/100M runs, production concurrency,
  cold-storage/network throughput, WAL/disk sizing or full job-throughput
  benchmark has been performed. Full snapshots/PCA are durable cancellable SQL
  scans; exact readiness/facet/source counts may still be expensive. Batch edits
  currently use one transaction per member.
- **Embedding analysis has a real bound.** Exact UMAP/HDBSCAN cohorts above 5,000
  embeddings are explicitly unavailable, as are missing optional dependencies
  or incompatible inputs. A representative fit/transform strategy and its
  scientific validation remain necessary for large projects. No model cohorts
  are silently mixed or sampled.
- Random order uses a seed-dependent start in a fixed indexed shuffle, not an
  independent full permutation for every seed. Scatter is a disclosed stable
  bounded sample when the display limit is exceeded.
- Analysis, freeze and batch jobs share `feature_space_analysis` worker capacity;
  separate scheduling lanes, quotas and large-workload fairness remain open.
- Full PelagiaView parity is not claimed. General dataset assembly/SQLite
  interchange, advanced similarity/cluster proposal workflows, complete
  screen-reader/keyboard acceptance and every original plan acceptance gate
  remain follow-up work. Current work is focused on ROI Review.

## Rollout

Apply the repository's normal database migration workflow through **0064** and
restart API/workers with the updated code. The added migrations are 0060 query
indexes, 0061 finalization, 0062 vocabulary/batch actions, 0063 evidence scalar
compatibility, and 0064 annotation label snapshots. Existing rows and immutable
raw evidence are preserved; sealed evidence is not rewritten by scalar backfill.

Custom stacks need `feature_space_analysis` and `export_bundle` CPU workers.
The standard dev-stack defaults now include both. Add analysis capacity when
long postprocessing would otherwise delay annotation operations. This change
was validated in isolated schemas/services; it does not itself deploy or migrate
a production database. Updated API/client contracts and user guidance are in
[API contracts](api-contract.md#review-annotation-linked-filters-and-finalization--2026-12-04)
and [Review help](ui/review.md).
