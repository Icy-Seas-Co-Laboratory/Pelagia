# API v2 contract

Review descriptors use `GET /v2/descriptors` for active published and local
project terms. `POST /v2/observations/{id}/descriptors` accepts `kind`, `names`
and `expected_assertion_ids`; it resolves existing terms or creates project
terms and returns updated `tags` and `concepts`. Explicit concept choices and
removals continue through `PUT /v2/observations/{id}/tags`. All writes require
project write permission and preserve assignment history and CAS conflicts.

FastAPI exposes the v2 namespace at `/v2`. The standard reverse proxy mounts
the backend under `/api`. Requests use the existing project-scoped bearer
session. `GET /v2/capabilities` exposes the supported pipeline name. Existing
login, project switch, and logout endpoints issue, replace, or revoke sessions.

The browser sends `project_selection: true` with the username and password to
`POST /auth/login` to obtain a session without a project scope. Omit
`project_id`, `project_key`, and `create_project` in this flow. `GET /auth/me`
lists the active projects the account can choose. A server administrator may
create a project with `POST /projects`. `POST /auth/switch-project` with the
chosen project key issues the scoped session used for scientific requests.
Clients that omit `project_selection` retain their existing login behavior.

Browse assets with `GET /v2/assets`. Use `next_after_id` to fetch the next page.
Each row includes the acquisition run and current Production generation pointer.
Review can filter the paginated asset list to Production sources with
`preferred_only=true`. The authenticated observation image endpoint accepts
`max_edge` from 1 to 512. Fit tiles request 160-pixel thumbnails and the
inspector uses the default preview size. Pass `original=true` to request a PNG
at the retained array dimensions for ROI or mask inspection. The interactive
limit is 8192 pixels on either axis and 16 Mi pixels total. The response includes
`X-Pelagia-Source-Width`, `X-Pelagia-Source-Height`, `X-Pelagia-Image-Width`, and
`X-Pelagia-Image-Height` to distinguish the retained array shape from any
resize. Original-size PNGs are display renditions. The mask PNG renders finite
positive values as white, and the ROI PNG encoder can convert unsupported PNG
sample types. Stored payloads and the existing proxy behavior are unchanged.

`GET /v2/imports/browse` lists configured import roots for a project editor.
Passing a directory lists its immediate visible entries, subject to the browse
limits. The registration preview still verifies the chosen source and checksum.

`POST /v2/processing-runs/preview` takes `asset_ids` and `policy`. It reports
whether each asset would queue refinement, reuse a compatible completed
generation, or be blocked, together with candidate counts when available. A
ready plan has a digest. The browser includes it as `expected_plan_digest` on
submission. A changed or newly blocked plan returns `409` before committing
the run. Identical retries of an accepted submission return the original run.
Submit explicit asset IDs, a policy, and an idempotency UUID to
`POST /v2/processing-runs`. A 202 response identifies the accepted run. Repeating
the request returns the same ID. A changed request with that UUID returns 409.
The run endpoint returns the frozen configuration and generation results, and
its targets endpoint returns the registered source checksums and acquisition IDs.

Generation and observation UUIDs resolve within the selected project even
after a different generation is promoted. Observation lists use keyset pages
and carry frame-coordinate geometry, the retained crop dimensions when available,
and crop-local bounds when the recorded crop and payload dimensions agree.
Status distinguishes committed scientific output
from the job's terminal acknowledgment. Pause, resume, cancel, and retry only
affect jobs created by the requested run. Production promotion requires manager
access and the expected per-asset revision. Other writes require editor access.

`POST /v2/query/observations` serves the observation workbench. Project scope
comes from the authenticated session. `population` accepts `production` (the
backward-compatible API default) or `retained` (all completed generations, the
web Review default). The latter does not mutate preferences. `asset_id` narrows that scope to a source, and
`generation_id` names one exact generation. `run_id` uses the results mapped to
that run, including reused generations. A run and exact generation are mutually
exclusive.

The population travels through analysis and matching frozen selections and is
bound into query cursors. Explicit generation/run scopes retain their historical
membership, including an incomplete generation's committed outputs. Default
project populations exclude archived assets; explicit history remains readable.

Registered preset checkpoints project into stable generation/observation UUIDs
without copying or decoding their immutable ROI/mask payloads. Checkpoint
projection is lease-fenced and replay-safe; normal complete-job publication
validates the decoded frame population, product pairs and frozen configuration in
the same transaction as generation completion and first-preference initialization.
An existing preference is never overwritten. A video with no valid fixed-width
output window instead completes as `completed_with_warning_no_valid_outputs`:
it reports `valid_output_population: 0`, creates neither a generation nor a
preference, and leaves all earlier immutable checkpoints intact. Image previews
use exact retained descriptors through the shared codec reader, including JPG/PNG
and zstd masks. Queue inspection and recorded products expose links to exact
Review generations and clearly distinguish incomplete history. EOF provenance
includes reported and decoded counts, first-failure/corruption and coverage
uncertainty, packet proof when available, and user-visible warnings.

Migrations `0055_preference_promotion_provenance`,
`0056_recipe_observation_projection_markers`, and
`0057_review_generation_job_lookup` add preference provenance, resumable projection
markers and scoped job lookup. `pelagia migrate-recipe-observations` backfills
existing immutable products, reports per-job failures, and never rewrites source
or derived image bytes. It can be restricted with `--project-id`. The command
advances all bounded `--batch-size` keyset pages, continues past failed jobs,
prints resumable project-bound cursors, and exits nonzero if any page failed.

`search` matches source name or refinement method text, an exact observation
or frame UUID, or an ROI index. `method` filters by exact refinement method.
`annotation_state` filters observations by whether they have a current human
annotation. `label_id` filters by its exact label. Each row exposes the current
human annotation summary and revision ID when present. `GET /v2/observations/{id}/context`
returns this projection for an exact authorized observation, including one
outside the current gallery page. The original observation endpoint retains its
existing fields.
`sort` supports `recorded` (publication timestamp, then UUID) and `area`
(descending square pixels, missing values last, then UUID). The first page
returns method facets for the scope and search. Use `next_cursor` with the same
query for subsequent pages. Production is a live view and promotions may
change later pages. Reproducible operations require exact selection membership.

`GET /v2/analysis/scatter/axes` lists the supported scalar observation fields and
their units. `POST /v2/analysis/scatter` takes `scope`, two axis keys, and optional
`max_points`, `seed`, and `cluster_count`. The current client evaluates up to
1,000 rows, and the endpoint accepts up to 2,000. The matching scope count is
computed before sampling. Larger scopes use a deterministic UUID hash sample,
then exclude sample rows missing either finite value. The response distinguishes
matching, evaluated, missing, and displayed counts. A plot brush acts on
displayed observation UUIDs. Optional seeded k-means standardizes the two axes
and clusters the displayed points. The response includes requested and applied
cluster counts and the number of iterations when clustering applies. Clusters
are exploratory analysis and are separate from human annotation and model
evidence. Bounded previews still scan the matching scope to compute counts and
sampling order. Durable jobs, density aggregation and embedding-driven plots
remain separate work.

`POST /v2/labels` lets a project editor create a project-local human label. It
returns `409` when an exact name already exists in the project. Annotation writes
still take the expected current revision and append a new assertion. `GET
/v2/labels?include_deprecated=true` includes labels referenced by prior revisions.
Label responses include the parent ID where an existing project label has a
parent.

For a published generation, `GET /v2/generations/{id}/geometry-count` returns
the count for the entire generation. The existing GET requests to
`geometry-summary` and `geometry-export` keep their whole-generation scope.
POST to either product endpoint with `observation_ids` to preview or export an
explicit set of 1 to 1,000 distinct observations from that same generation.
A mismatched ID rejects the selection. The selected archive lists the exact
UUIDs in its manifest and has a deterministic ID based on the generation and
sorted selection. Legacy whole-generation archive IDs are preserved.

`POST /v2/selections/observations` freezes an observation population. Send a
`request_id` plus the same membership fields as `ObservationScope` to capture all
matching rows, including unloaded pages and multiple preferred generations.
`exclude_ids` removes explicit observations from that query. Alternatively,
`observation_ids` captures an explicit set independently of the live filters;
the server rejects missing or unauthorized members. A replay of the same request
returns the original snapshot; a different intent with that request ID returns
`409`. Explicit ID/exclusion request bodies are bounded at 10,000 IDs. Matching
membership is materialized by PostgreSQL rather than transmitted to the browser.

`GET /v2/selections` lists the current owner's saved populations in this project
with `after_id` pagination. `GET /v2/selections/{id}` returns the frozen scope,
creation boundary and exact count. `GET /v2/selections/{id}/items` pages exact
observation/generation identities and human annotation revision snapshots by
`after_position`. Members retain the label display name, notes, actor, method,
and parent assertion reference as captured. Later assertions and Production
promotion do not rewrite membership. These resources are private to their
owner, including for other readers of the same project. Auth-disabled mode uses
a shared development owner only within its configured project.

The corresponding `geometry-summary` and `geometry-export` GET endpoints under
`/v2/selections/{id}` support mixed generations. The ZIP contains observation
geometry with frozen annotation snapshots, distinct generation/run provenance
in JSONL, and a checksummed manifest. Units remain square pixels. Server-side
cursors, bounded batches and spooled files avoid materializing the full member
population in application memory. The older single-generation products and
their 1,000-observation limit remain compatible.

Selection freezing and ZIP preparation are synchronous. They are not durable
export jobs; the web client still buffers a completed download as a Blob.
Cancellation/restart recovery, quotas and unused-selection cleanup, named live
queries, collection/profile scope, processing and dataset consumers, additional
pipeline stages, legacy UUID types, and change streams remain future work.

Install the existing managed Python environment and run `npm ci`. Use
`npm run contracts:generate` to refresh OpenAPI and the generated TypeScript
types. `npm run contracts:check` checks both artifacts without a live database.
The framework-independent client is in `packages/api-client`.

## Import selection and source discovery

`POST /v2/imports/discover` accepts `source_paths` and `recursive` (default true).
It resolves and deduplicates allowed paths, reports covered descendants, and
returns typed source paths before checksum work. Standalone image files are
`image`; videos are `video`; image folders are `image_sequence`. When a selected
folder covers another selected path, its discovered representation takes
precedence and the response warns about that coverage. With recursion disabled,
explicit nested selections outside the parent's direct files remain included.

Sequences retain the existing whole-directory definition: all supported direct
image frames contribute to source identity and count, including hidden frames
with an explicit warning. V2 registration uses the versioned
`sha256-prefix16m-v1` identity: every member contributes its byte size and
relative path, while the asset has a total 16 MiB content-read budget allocated
in deterministic relative-path order. It is an operational change detector, not a whole-file integrity
checksum; legacy `sha256:<digest>` registrations retain their original full
checksum behavior. Hidden directory traversal and hidden video sources are
skipped. External frame symlinks are rejected, and unreadable traversal fails
discovery rather than claiming a complete result. Interchange packages require
their separate workflow and are reported as unsupported by this source slice.
Discovery is synchronous and bounded to 10,000 sources and 100,000 visited
directories; exceeding the budget fails visibly. Ordinary browsing does not
traverse descendants.

`GET /v2/imports/browse` adds `sort=name|type|size|modified`,
`direction=asc|desc`, and nullable `modified_at` per entry. The server sorts its
authorized scan before the response limit. Unknown sizes remain last. A
truncated scan/list remains explicit; it is not an all-matching selection.

Single preview/registration accepts `kind=image`; auto-selected image files no
longer expand their siblings. Explicit `image_sequence` file behavior and exact
request replay remain compatible. The browser verifies and registers each
discovered source separately, with bounded sequential requests, per-source
request IDs, checksums and outcomes. A stopped/lost browser request may have
committed; retrying the same intent returns its recorded identity. This flow is
not an atomic batch or a durable asynchronous ingestion job. Source registration
still creates no extraction jobs.

## Complete-population asset browsing

`GET /v2/assets` accepts optional `search`, `kind`, `preferred_only`, `after_id`
and bounded `limit` parameters. Search is a literal case-insensitive substring
across filename, asset UUID, acquisition-run UUID and collection names. Kind is
an asset-kind enum. `preferred_only` restricts the population to assets with a
preferred refinement revision. All predicates are project-scoped.

The response retains `assets` and `next_after_id`, adding `matching_count` and
`facets.kinds` entries `{kind,count}`. Matching count excludes the page cursor;
kind facets use the search/preferred scope before the selected kind predicate.
Page, count and facets share a read-only repeatable-read snapshot. This is a
live query, not a durable frozen selection. Later requests may observe commits
made after the first page. Processing baskets retain explicit asset UUIDs
independently from query membership and loaded pages.

## Required source facts and full-frame preparation

New `POST /v2/imports` requests require `scan_mode=area_scan|line_scan`
and `source_foreground_polarity=dark|bright`. Line scans additionally require
`line_scan_axis=x|y`. Inspection preview remains available before these facts
are known. Exact replay of a previously registered legacy request remains
compatible; replay cannot relabel its scientific source metadata. Collection
membership is independent of these acquisition facts.

`POST /v2/asset-preparations/preview` accepts `asset_ids` (1–16 distinct UUIDs).
`POST /v2/asset-preparations` additionally requires `request_id`. Both require
project write access. Plans report extraction, segmentation or refinement-ready
state, recorded source facts, correction strategy, counts, durable job identity
and explicit blocking reasons. Submission queues source preparation only;
refinement and production promotion require separate operator actions.

Preparation verifies the registered SHA256 before writing extracted frames,
freezes resolved processing/storage options, and uses full frames (`n_tile=1`).
Every refinement candidate retains ROI/mask intermediates as typed lossless
Zstandard arrays, including candidates below configured output-retention gates;
the configured display/output codec policy is retained in provenance and is not
rewritten at project level. Existing candidate records are never transcoded.
Area scans use mean backgrounds; line scans use flat-field profiles along the
recorded scan axis. Segmentation successor jobs use decoded-byte/frame-count
batch budgets and stable dispatch identities. A failed child prevents readiness;
retry its durable job rather than re-registering or replacing partial work.
Container-reported and actually decoded frame counts are recorded separately;
a discrepancy returns warnings without inventing or discarding decoded frames.

New explicit tiling requests with `n_tile != 1` and queued historical tiling jobs
fail clearly. Historical tiled records remain readable. Removing input tiling
does not rewrite stored scientific inputs or published products.

Refinement freezes the complete candidate population with 256-row keyset pages
inside one repeatable-read transaction. The former 1,000-candidate ceiling is
replaced by a 16 MiB canonical frozen-input manifest budget and per-input
64 MiB encoded and decoded ROI/mask-pair budgets. Refinement batches target 16 MiB and at most
128 inputs; a larger admissible single input runs alone. There is no
generation-wide decoded-array ceiling. Exceeding any budget blocks
the whole target before committing run intent; no sampling or truncation is
performed. Verified raw output payloads are staged in bounded content-addressed batches;
only references, byte counts and records are retained for the final lease-fenced
atomic publication. Failed or cancelled work can leave unreferenced staged
blobs, as with prior publication, but exposes no partial generation. Submissions
through this compatibility endpoint remain limited to sixteen explicit assets. Immutable
input identities, generation fingerprints, retry/reuse and atomic publication
retain their existing contract. Durable processing populations remove the
browser selection cap, but versioned preset execution and the complete stage
model remain incomplete.

## Registered asset lifecycle and scalable Process populations

Import defaults to server-paged registered assets. `GET/PATCH/DELETE
/v2/assets/{id}/registration` inspects, edits, and removes registrations;
`POST /v2/assets/{id}/registration/restore` restores an archive. Collections
support partial edits. Source facts require a complete context and remain locked
once scientific work exists. Removal deletes only a pristine standalone v2
registration; processed, referenced or historical assets are archived with an
audit trail. Original source files are never deleted. `/v2/assets` is active-only;
`archived=true` requests the archived scope. Unqualified Production observation
queries omit archives, while explicit historical references remain readable.

`POST /v2/processing-populations/preview` accepts `operation=prepare|refine`,
`policy`, and a selection: explicit `asset_ids`, or matching `query` with optional
`include_ids` and `exclude_ids`. `POST /v2/processing-populations` adds a durable
`request_id` and returns 202 with the operation ID. The existing submission
director freezes membership through a database-side INSERT SELECT, then plans
bounded pages. Selection cardinality is independent of the page/job budgets.
Refinement uses versioned child runs; preparation tracks its successor work.
GET by operation ID exposes counters and paginated child outcomes; POST `cancel`
stops owned work through existing job-control semantics. Matching selections
can represent populations without transmitting every UUID. Existing bounded
small-run APIs remain compatible. Preview is not a membership reservation.

Current validation covers 33 explicit assets, 1,000 frozen matching members,
small end-to-end worker execution, and a mocked million-count UI request-size
check. Million-asset runtime/performance acceptance remains unverified.

## Processing preset revisions and Explorer source preview

`GET /v2/preset-options` requires project read access and returns exactly the
`preprocessing`, `segmentation`, and `roi_refinement` option documents accepted
by immutable preset revisions. These are filtered projections of the shared
algorithm definitions. Source selection, paths/facts, storage/retention and
operational request controls are absent. Correction mode has no inherited UI
default and must be selected explicitly. Mask application is unavailable until
an immutable artifact reference can be recorded.

The project-scoped preset resources are:

- `GET /v2/presets` lists active named containers and their current revisions;
  `include_archived=true` includes archived containers.
- `POST /v2/presets` requires project write access and creates revision 1 from
  `name`, optional `description`, `pipeline_version`, `settings` and optional
  `compatibility`.
- `GET/PATCH /v2/presets/{preset_id}` reads the container or edits only its
  non-scientific name/description metadata.
- `GET /v2/presets/{preset_id}/revisions` returns immutable history.
- `POST /v2/presets/{preset_id}/revisions` appends a revision and requires
  `expected_current_revision_id`; a stale current pointer returns 409.
- `POST /v2/presets/{preset_id}/archive` archives the named container without
  deleting revision history.
- `POST /v2/preset-revisions/{revision_id}/resolve` accepts optional
  `asset_ids`. It returns the exact revision/hash/settings, read-only effective
  project codecs, hard source-compatibility issues, modeled/unmodeled stages and
  execution capability.

Compatibility constraints contain arrays of `scan_modes` and
`foreground_polarities`. Empty arrays mean any registered value. A declared
mismatch makes `compatibility.compatible=false`; production application must
block it. Explorer instead presents it as an experimental applicability warning.
Resolve returns `execution.supported=false` for durable application. Its
`explorer_preview` and per-stage `explorer_preview_supported` fields report
the shared memory executor capabilities independently of declared source
compatibility. Resolve queues no work. Extraction,
background generation, flat-field generation, classification and exact
correction/mask artifact binding are explicitly unmodeled. Project codecs are
context only; the web preset contract provides no override.

`POST /v2/explorer/source-preview` requires project read access and accepts one
`registered_asset_id` plus a bounded `frame_index`. Any active registered image,
image sequence or video may supply one frame directly, regardless of whether it
has processed frames. The response is an exact PNG display data URL plus source
geometry/context. It creates no jobs, frames, products or database writes.
Archived and cross-project registrations are
unavailable; unsupported sources and files whose recorded size changed are
refused. Refusal limits are 100,000 for the frame index and
sequence file count, 32 million decoded pixels and 32 MiB encoded PNG. Exact
display accepts uint8 and uint16 only; other decoded dtypes return 422 rather
than being silently downcast. `preview_capabilities` is `{raw:true,
advanced:true}` for source inputs eligible for the separate processing-preview
adapter. The raw source endpoint still accepts no processing-option payload.
Recipe dependencies and source facts are validated separately before execution.

Focused acceptance covers an unprocessed video and a registered 480×320 image,
selected source frames, zero frame-record writes and project-scoped source
access. Separate mocked browser coverage exercises asset search, cursor paging
and retained selected-source state. These checks do not make the endpoint an
algorithm-preview or processing-execution API.

## In-memory recipe preview

`POST /v2/explorer/processing-preview` requires project read access and accepts
`registered_asset_id`, zero-based `frame_index`, an optional project-scoped
`preset_revision_id`, and unsaved `settings_draft` (legacy alias `settings`).
Providing both aliases is rejected. Without a base revision, explicit draft
settings are required except for source-only inspection. `compatibility`
optionally declares the draft's constraints; when omitted it inherits the base
revision's constraints. In Explorer, explicit mismatches return structured
`warnings` and do not block the preview. Production preset application stays
strict. Scan type and polarity remain registered facts; missing scan type warns
for the current array operations, while missing polarity blocks numerical
processing because it controls inversion. Draft settings use the preset validator and
are not saved by previewing.

Optional `target_stage`/`target_product` requests only the necessary scientific
work and selected presentation. `preview_session_id` enables bounded upstream
RAM reuse, scoped by app authority/user/project. A source-only session request
can inspect and cache raw input without a preset. Optional
`expected_source_array_hash` and `expected_source_revision` bind a saved input:
changed pixels or observed source revision fail explicitly rather than silently
rebinding the experiment. Filesystem stat fields in source revisions are exact
decimal strings, not JavaScript floating-point timestamps.

The service authorizes the source and recipe before using a credential-free CPU
child. One-shot calls remain disposable; explicit sessions keep a replaceable
worker-owned RAM cache. The response contains:

- `source`: selected-frame geometry and registered acquisition context.
- `preview`: source/preprocessed/threshold/augmented/refined-mask stage views,
  all candidate/refinement geometry and measurements, counts, effective
  preprocessing, source-coordinate origins and stage timings. Per-ROI display
  PNGs are optional; missing display views do not remove scientific geometry.
  Refinement population entries include production `candidate_id`,
  `refinement_id`, `roi_index`, `candidate_crop_bbox`, an aligned
  `candidate_mask_data_url`, and a `change_overlay_data_url` RGBA PNG. Green
  marks added pixels, red removed pixels, and all other pixels are transparent.
  `mask_change.baseline_kind=primary_candidate_mask` makes the comparison basis
  explicit; its candidate/refined/added/removed/unchanged counts are pixel sets.
  `relationships` exposes recorded residual split identities and overlap
  reconciliation consumption, separately from labeled within-ROI component
  counts. `refinement_population` accounts for returned/synthetic results,
  recorded consumed inputs and unresolved original candidates. Crop geometry
  aligns masks without resampling; omitted renditions retain explicit reasons.
- `provenance`: exact base revision, stored configuration hash, effective
  settings hash, draft flag, pipeline/schema versions and decoded
  `source_array_hash`, observed `source_revision`, full `resolved_settings` and
  effective `compatibility`. The array hash identifies the actual selected input;
  it is not a revalidation of the entire registered multi-frame file checksum.
- `capabilities`: stage-specific support and dependency reasons.
- `sandbox`: process isolation, no durable writes, selected-frame source access
  and operational array/response budgets. There is no arbitrary candidate-count
  truncation; an exceeded resource budget refuses the operation or reports why
  an optional display rendition is unavailable.
- `reuse`: exact operation keys, reused stages and cold/warm/rehydrated state,
  runtime/worker identity and explicit process-local topology. Completed-zero
  outputs and candidate/refined layers are distinct from missing presentations.

The core uses production preprocessing, segmentation and CPU refinement
functions. Registered polarity controls inversion. Unsupported bindings,
including mask products or an Oracle backend in the current Explorer adapter,
fail explicitly. Cropped inputs with nonzero origin and
requested frame-expansion refinement also fail rather than silently disabling
expansion. The numerical core can consume explicitly bound auxiliary arrays or
backends independently of this first HTTP adapter.

### Centered correction windows

`settings.preprocessing.correction_window_size` is a positive integer (default 1)
retained in preset revisions. For corrected preprocessing, omitting
`correction_input` derives the window from that setting. Clients may explicitly
send `{method: "mean_background" | "flatfield_profile", window_size: N}`;
the method and width must match the normalized settings. The registered source
and focused frame identify the center; the manual comparison sample is unrelated.

Interior window geometry uses the ingestion centering convention: left = `(N-1)//2`, right =
`N-1-left`. Width 1 uses only the current frame; width 3 uses its immediate
neighbors and itself. Bounds shift at source edges to retain the full width.
Sources shorter than the requested width fail explicitly rather than shortening
or repeating frames. Flatfielding uses the configured production axis without a GUI direction
choice. The worker streams neighboring video frames through one capture and
reuses the already decoded focused frame. Mean backgrounds/profiles use the
shared ingestion finalizers. There are no scientific product writes.

`provenance.correction_input` records selection mode, requested window, actual
bounds/count, ordered observed support revisions/hashes, algorithm and artifact
hash/shape/dtype. These identities participate in cache keys and resource
accounting. Saved experiments retain the portable window definition, not stale
expanded frame references; changing focus resolves a new centered population.

Legacy `{method, support_frames, flatfield_axis}` inputs remain accepted for
replay of saved explicit bindings. They are mutually exclusive with `window_size`;
every reference remains project-authorized and validated. New GUI work uses the
window contract. Invalid input or incompatible geometry returns an actionable
error; the shared client preserves FastAPI validation paths/messages rather than
reducing validation arrays to a generic 422 string.

### Segmentation display bundle and augmentation layers

`target_product="segmentation_frame"` returns the accepted preprocessed frame,
threshold mask and augmented mask, plus complete candidate geometry/measurements.
Candidate crop PNGs are omitted from this bundle; `target_product="candidates"`
continues to request the ROI gallery. The web client switches binary, red-mask
and bounding-box displays locally within the accepted bundle. Display inversion,
color and renderer changes do not mutate processing parameters or scientific
pixels. Crop origins are applied to source-space geometry, not to mask pixels.

`settings.segmentation.mask_augmentation_layers` is an ordered array of
`{id, operation, enabled, parameters}`. New presets default to `[]`. Unique stable
IDs permit repeated operations with independent parameters. Morphology operations
(`dilate`, `erode`, `open`, `close`) use `kernel_w`, `kernel_h`, `iterations`;
`remove_small_components` uses `min_component_area`; `fill_holes` and
`clear_border` take no parameters. Capability metadata uses `ordered-layer-list`
with per-operation fields/defaults. Parameters are strictly validated even when
disabled, while disabled layers are numerically inert. Execution order is exact
and shared by production segmentation and the memory recipe.

Legacy augmentation fields remain accepted separately and normalize to an
ordered layer recipe with deterministic IDs, preserving old order, duplicates,
flags and numerical behavior. Mixing explicit layers and legacy augmentation
fields is rejected before defaults expansion. Existing stored preset revisions
are not rewritten. Saves preserve layer definitions in presets and experiments.

### Audited source-context correction

`POST /v2/assets/{asset_id}/registration/context-correction` requires project write
permission. Body: `request_id`, `expected_checksum`, complete expected
`scan_mode`/`line_scan_axis`/`source_foreground_polarity` fields (prefixed
`expected_`), corrected equivalents (prefixed `corrected_`), and nonempty
`reason` of at most 500 characters. The server reads the already authorized
registered path, recomputes SHA-256/probes outside database locks, verifies
filesystem identity around that read, and rechecks it under the transaction lock.

The operation creates a new run/asset, records bidirectional lineage and actor,
reason/timestamp/old/new facts, and archives the predecessor atomically. It never
copies or rewrites prior frames, jobs or frozen references and queues no jobs.
Exact request-ID replay returns the original 201 result without re-reading the
source; changed input for that ID is a conflict. Stale facts/checksum, changed
source revision, unchanged correction, telemetry, cross-project access and
ordinary correction of a pristine registration are refused. Use PATCH for
pristine context instead.

Registration details add `restorable`, `superseded_by_asset_id` and
`supersedes_asset_id`. Superseded predecessors cannot be restored normally;
successors with lineage cannot be hard-deleted even while pristine. Inheritance
of collections and source facts is server-owned, not a client-provided raw
manifest.

The persisted polarity enum remains foreground-based: `dark` is light-field and
requires post-correction inversion; `bright` is dark-field and requires no
inversion. This avoids changing the meaning of stored scientific records.
New-v2-preset omitted Otsu ceiling defaults to 255 independently of manual
threshold 100; explicit old ceilings and stored settings remain unchanged.

### Saved experiment definitions

`GET /v2/explorer/experiments` returns project-scoped lightweight summaries;
`GET /v2/explorer/experiments/{id}` opens the current definition. Writers create
a named experiment with `POST /v2/explorer/experiments` and append immutable
revisions with `POST /v2/explorer/experiments/{id}/revisions`. Saves use stable
caller-owned request IDs; revision saves also require
`expected_current_revision_id`. Replays preserve actor attribution and changed
payloads/stale revisions return 409. History is available at `/{id}/revisions`
and exact revisions at `/v2/explorer/experiment-revisions/{revision_id}`.

Definitions contain normalized configurations, base preset provenance, exact
ordered manual input references, focused input, notes and separately stored view
state. Each input records registered UUID/frame/checksum and optional observed
source revision/decoded-array hash. An edited configuration retains its base
preset provenance; it does not mutate that preset. Preview arrays are not
retained by saving a definition. Saving a preset, retaining scientific products
and submitting Process are separate actions. See
[ADR 0006](decisions/0006-explorer-session-runtime.md) for lifecycle, cache loss,
resource guards and outstanding deployment/evaluation gates.

Current operational defaults are two concurrent children, a 12-second wall
clock guard, 192 MiB retained-array budget, 64 MiB
response budget, 32 MiB per stage display PNG, and a parent-polled 1 GiB child
RSS guard. Admission reserves 512 MiB per active child plus 256 MiB available
headroom using the host/container memory check. These are refusal boundaries,
not scientific parameters; no automatic resampling, result truncation or
algorithm substitution is performed. There is no candidate-count truncation:
the response includes the complete population or explicitly refuses the work.
Optional ROI image rendering has its own
bounded presentation budget. Process isolation applies to trusted algorithms;
it is not an OS security sandbox for arbitrary code.

Missing, archived or cross-project resources return 404. Unsupported settings,
missing numerical inputs/bindings or resource failures return 422; exhausted capacity returns 429;
timeout returns 504. Disconnects cancel the child (499 when a response can
still be represented). Every request releases interactive capacity. Cancellation
and errors terminate/reap the child; successful explicit sessions retain their
bounded RAM worker until idle expiry or eviction. One-shot workers terminate
after completion. No queue job,
frame, ROI, generation or blob product is created by this endpoint.

### Registered preset recipes and Explorer evidence — 2026-12-03

`POST /v2/processing-populations/preview` and `POST /v2/processing-populations`
accept `operation: "preset"`, an exact `preset_revision_id`, and the existing
explicit or filter-defined selection. Submission captures the immutable preset
and project codec policy; the dispatcher materializes membership and registered
source facts before planning bounded asset work. Retries retain their accepted
snapshot. Explicit compatibility mismatches and missing scan/polarity facts are
recorded blockers, never acquisition edits. Supported recipes stream all source
frames through the existing `segment` worker and common in-memory functions.
There is no asset-count prototype cap. Correction windows shift at boundaries
without changing width; arrays are resource-admitted and oversize work fails
explicitly rather than thinning data.

`resolve.execution` now reports supported CPU stages and hard focused-asset
compatibility. It includes `contract: pelagia-registered-preset-recipe-v1`,
`publication: immutable_frame_recipe_checkpoints`, and `review_projection: false`.
Algorithm capability is distinct from asset compatibility. Extraction uses full
registered source frames, not the former implicit prepare defaults. Production
mask artifact bindings remain outside the classical preset contract.

The optional `ml_evidence` preset stage is separately versioned from the
classical recipe. Its accepted snapshot pins a sealed Oracle Builder `model_ref`
and model SHA. Production invocation uses bounded batches and durable
per-observation retry records. Its machine evidence is separate from Explorer's
manual, RAM-only human-review evidence, and revisions without this explicit
stage retain legacy behavior.

Completed frame checkpoints preserve exact preset settings, registered checksum,
acquisition facts, correction indices, decoded execution-input hash and decoder,
and frozen codec policy. The archival source-frame descriptor is distinct from
the actual decoded processing input (`result_metadata.execution_input`), following
the accepted project image-codec equivalence policy. Source inserts use
`ON CONFLICT DO NOTHING`; prior source rows are never replaced. Publication uses
the existing project/job lease fence. Cancel/failure can leave materialized source
frames and unreferenced staged blobs, but never a partial committed frame product
set. Earlier completed checkpoints remain readable.

Read APIs are project-authorized:

- `GET /v2/recipe-products/jobs/{job_id}`: bounded frame checkpoints with seek cursor.
- `GET /v2/recipe-products/checkpoints/{checkpoint_id}`: role-filtered product pages.
- `GET /v2/recipe-products/checkpoints/{checkpoint_id}/image?key=...`: recorded image
  decoded through typed scientific array I/O and represented as PNG, without
  silently coercing unsupported scientific dtypes.

Candidate and refined ROI masks are owned by their image rows. The product API
still exposes logical `/image` and `/mask` keys and stable product UUIDs with
separate descriptors. The checkpoint product count includes both. Historical
checkpoints may also carry the nullable `pair_id` for shared metadata.

`AssetSummary.media` exposes whitelisted recorded dimensions, frame count/rate,
scan rate in Hz, color mode, duration in seconds, SHA-256 and acquisition facts.
Unknown values remain null; large/sensitive raw registration metadata is not
returned. Source-thumbnail `POST /v2/explorer/source-preview` accepts optional
`max_edge` (32–1024); it is a bounded, sandboxed display rendition that retains
original scientific geometry/hashes. It does not extract or materialize frames.

`GET /v2/explorer/oracle-models` lists eligible sealed Oracle Builder models.
`POST /v2/explorer/oracle-evidence` is an explicit manual operation over exact
RAM-only refined ROIs. It pins model artifact/fingerprint, source/settings,
refinement IDs, crop policy and input hashes. Classification, embedding and
clustering evidence crosses the existing remote Oracle contract; Pelagia loads
no ML runtime and performs no durable Explorer writes. API tests use a
contract-faithful fake remote; the configured live service must be available
before real model acceptance can be claimed.

For API callers only, preset-population requests may include validated
`storage_overrides` using the existing storage resolver's frame/ROI/mask codec
and quality fields. The accepted snapshot records resolved values and retries
reuse it. These overrides do not change project preferences and are not exposed
in the web processing controls.


## Project status dashboard

All `/v2/dashboard` routes require project read permission; archive mutations
require project write permission. Data is bounded and scoped server-side.

`POST /v2/dashboard/processing-status` accepts 1–250 `asset_ids` and an optional
`preset_revision_id`. It assesses only those authorized, nonarchived assets;
missing/foreign assets receive the same 404. Stage identities compare complete
computation fingerprints when a target preset is supplied. The response includes
required-stage readiness, optional ML status, matching active work and up to 20
completed generation candidates per asset, including its current Production
selection. This read-only assessment neither freezes a population nor queues
work. Page selection feeds the existing processing-population confirmation API.
ML scheduling must match both the ROI population and the ML evidence identity.
Status recipe-stage cohorts follow the preferred generation where selected,
and return its generation and preset name for the UI; otherwise they use latest
attributable work.

`GET /v2/dashboard/processing-summary` returns a bounded chunk of the same
readiness assessment as per-step completion counts, aggregated for the project
and its collection memberships. Send an optional `preset_revision_id` and
continue with `next_cursor` until it is null. Add the counts from each chunk for
full totals. The cursor is scoped to the project and the selected comparison.

`GET /v2/dashboard/project-totals` returns registered source frames from active
image assets and the exact unfiltered Production ROI count. It uses the same
population as Review's Production view and is fetched when the Project
summary is opened or refreshed.

List ordering is applied before pagination. Asset queries (`GET /v2/assets`)
accept `sort=id|filename|kind|size|frames|created_at` and `direction=asc|desc`
(defaults `id`, `asc`); `after_id` refers to the selected ordering, with stable
ID ties and unknown frame counts last. An unavailable or foreign-project anchor
is rejected. Activity queries accept `summary|stage|status|asset|updated`
(default `updated`, `desc`); progress accepts `name|count` (default `name`,
`asc`). Dashboard cursors bind ordering and direction, so changing either starts
a new page sequence. Stage percentages are not sortable fields.

Administration project lists accept `project_key|project_name|is_active`;
people lists accept `username|display_name|is_active|is_admin|role`; export
history accepts `id|status|created_at|byte_size`. These existing offset-based
routes also order globally before paging, retain authorization/project scoping,
and preserve their previous default ordering. None of these additions establish
large-population query performance; that requires workload-specific measurement.

| Route | Behavior |
|---|---|
| `GET /v2/dashboard/overview` | Timestamped project queue snapshot, safe health indicators, explicitly server-wide worker aggregates; storage availability marked unprobed |
| `GET /v2/dashboard/activities` | Keyset pages, limit 1–250; repeated `status`/`stage`, optional `asset_id`, `include_archived=false` by default |
| `GET /v2/dashboard/progress` | Keyset asset/collection pages, `group_by=asset|collection`, optional literal substring search; per-stage evidence, units, known/unknown totals and population coverage |
| `GET /v2/dashboard/jobs/{id}` | Scoped safe job record and ascending event history; `event_limit` and `event_after_id` support pagination |
| `POST /v2/dashboard/jobs/{id}/archive` | Terminal-only reversible visibility, `{reason?: string}`; same-transaction authenticated audit event |
| `POST /v2/dashboard/jobs/{id}/unarchive` | Restores visibility and records an audit event; scientific products remain untouched |

Percent values are 0–100, never fractions. Missing totals remain null. Archive
conflicts return 409; absent or wrong-project jobs return 404. Archived jobs
cannot be retried until restored. Existing `/jobs/control` handles explicit-ID
pause/resume; `/jobs/clear` with `mode=cancel` fences cancellation without deleting
history. An empty ID list is a filtered bulk operation in those legacy APIs;
clients must never send it for an empty explicit selection.

Migrations `0052_job_archive` and `0053_dashboard_submission_unit_lookup` add
nullable archival metadata and status/history lookup indexes. Migration
`0054_archived_job_terminal_invariant` adds a terminal-status CHECK as NOT VALID
to fence new/direct transitions without scanning old history during upgrade.
Audit existing archive states before validating that constraint. Both single-job
and whole-series retry reject archived retry targets; series conflicts return
409 atomically, without requeuing sibling jobs. They preserve
existing records. Shared multi-asset batch counters are not divided among assets
without defensible attribution; progress reports that limitation explicitly.

Recipe progress distinguishes `reported_source_frame_count` from a decoder-confirmed
`decoded_frame_count` result. Live reported totals are not labelled as already
decoded. Submission progress uses explicit job-progress units; unknown and mixed
units never receive a fabricated percentage.

### Cross-preset stage reuse — December 4, 2026

Recipe execution records a canonical stage fingerprint over frozen source and
acquisition facts, normalized settings and upstream keys, pipeline version,
bounded scientific implementation digest with OpenCV/NumPy versions, and
storage policy. Completed producers are indexed by this fingerprint; consumers
store frozen foreign-key links to producer generation/checkpoint/result.
Migration `0059_recipe_stage_reuse.sql` adds this linkage and is applied to the development instance.

An exact refinement match may execute ML-only, or return a no-op when exact
sealed evidence exists. Existing generation, ROI IDs and annotations are
preserved. Changed refinement reuses segmentation; changed segmentation reuses
preprocessing; preprocessing changes start fresh work. Prefix runs retain
upstream descriptors and persist only the changed suffix. Reuse does not decode
AVI, but SHA verification still reads source bytes. Missing/invalid products are
errors, never approximate fallback inputs. Coverage and video warnings persist.
Only completed, fingerprinted producers are eligible; legacy rows remain
visible but are not silently blessed. Explicit Review inference-run context and
reused/executed summaries identify the selected model cohort. Fingerprints canonicalize equivalent numeric spellings (`4` and `4.0`) while retaining genuine parameter differences.

`GET /v2/recipe-products/jobs/{job_id}` returns the frozen `reuse` plan, actual `reused_stages` / `executed_stages`, original `review_generation_id`, and selected `inference_run_id`. `GET /v2/review/inference-runs` lists available runs in the supplied Review scope; `inference_run_id` in observation scope freezes the exact succeeded evidence cohort for queries, plots, and selections. Partial-prefix ML verifies its new observation population, while ML-only reuse verifies the producer population.

Backend, GUI, and local Oracle acceptance passed; these checks do not establish production throughput or scientific-model accuracy.


## Review annotation, linked filters and finalization — 2026-12-04

The generated `contracts/pelagia-v2.openapi.json` is authoritative for exact
schemas. These additions preserve the unversioned/v1 interfaces; scientific
writes to a sealed project intentionally return actionable HTTP 409 responses
through either API until thaw.

`POST /v2/query/observations` accepts global `sort` values `recorded`, `area`,
`source`, `method`, `annotation`, `ml_label`, `ml_confidence`,
`prototype_similarity`, and `random`, with `direction`, `random_seed`, and
scope-bound keyset `cursor`. The API permits up to 250 rows; Review offers fixed
100/250 pages. `matching_count` and `count_status: exact|at_least` disclose the
10,000-match bounded count. Method names are bounded suggestions, not an
exhaustive facet; a supplied method still filters the complete population.

The shared scope adds review/tag/evidence thresholds, `analysis_product_id`,
`analysis_cluster_labels`, and `plot_filters`. Each range is
`{axis, transform, minimum, maximum}` in displayed coordinates, with inclusive
bounds and `linear|log10|sqrt|reciprocal` transforms. Ranges combine with AND;
invalid transform domains do not match. Plot rendering omits its own rectangle
from its display request while the gallery, freeze and export use every range.
Scatter responses disclose bounded count status and
`sampling: full_scope|stable_index_sample`; displayed points are not the full
selection. Archived analysis products are rejected in active query scopes.

Use `bbox_area_px2`, `aspect_ratio`, and `contour_area_px2` for the Review
geometry sliders. The sliders send inclusive raw values with the linear
transform, including when their visual spacing is square-root. The shared scope
accepts up to 19 ranges. `POST /v2/observations/geometry-bounds` accepts that
scope and returns raw minimum and maximum values for the three measurements.
An empty measurement range has null endpoints.

`inference_run_id` filters cohort membership; `evidence_source_run_id` chooses
evidence without removing ROIs lacking that packet. Evidence filters and sort
use the same successful packet shown by the selected source. Query enrichment
includes compact probabilities (top five plus primary/prototype classes), tags
and review state. `/v2/observations/{id}/context?inference_run_id=...` retains
full probabilities, recorded neighbors and provenance for inspection.
`POST /v2/review/taxonomy-facets` shares the scope and self-excludes the current
human label filter; verified, unverified and machine counts can overlap.

`/v2/vocabularies` supports project draft creation from a built-in, custom
concepts or an imported manifest. Detail/concept create/PATCH/fork/publish
routes provide immutable published revisions with stable concept identities.
Only mutable concept fields can be patched; names, aliases, parent relationships,
selectability, exclusivity and deprecation are validated at publication.
`GET|PUT /v2/observations/{id}/tags` exposes append-only tag assertions; PUT
requires `action`, `concept_ids`, and `expected_assertion_ids` for concurrency.
Annotation responses include nullable immutable `label_snapshot`; old assertions
with no snapshot remain explicitly unknown rather than acquiring invented
historical spellings. New assertions from all writers are snapshotted by a
shared database trigger, including vocabulary references.

`POST /v2/selections/observations/async` queues exact membership capture. Poll
`GET /v2/selections/observations/async/{freeze_id}` and cancel through its
`/cancel` action. A selection UUID is published only after complete capture;
changing filters in the browser does not change that sealed population.
`POST /v2/selection-operations` takes a `request_id`, `selection_id`, and
`kind: assign_label|add_tags|remove_tags|set_review_status` plus the action's
label/concepts/status. Poll the operation and paged `/results`; `/cancel` and
`/undo` are explicit actions. Mutations and member checkpoints are atomic,
compare frozen pre-edit assertions, and preserve intervening edits as conflicts.
Undo is a queued compensating operation, not deletion of history. Authorization
is rechecked during work and before publishing frozen selections.

`POST /v2/selections/{selection_id}/geometry-exports` with `request_id` queues
an owner-scoped frozen ZIP export. Poll `/exports/{id}` and download
`/exports/{id}/download`. ZIP64/spooled writing bounds server buffering; the
manifest includes selection/scientific provenance and annotation/tag/review
snapshots. The browser streams to a chosen file where supported; the portable
in-memory fallback is limited to 64 MiB. The synchronous compatibility endpoint
remains available, but the Review flow uses the durable job.

`GET /v2/project-finalization/preview` gives managers project-wide readiness,
coverage and active science-job information. `GET /v2/project-finalization`
returns the lifecycle and current finalization. Submit
`POST /v2/project-finalizations` with `request_id`,
`expected_lifecycle_revision`, and `include_embedding_analysis` to return 202
in `sealing`; a worker captures one repeatable-read population/evidence snapshot
before postprocessing. Readiness is revalidated at submission. Mutable human
annotations remain available while science inputs and evidence are sealed.

Poll `/v2/project-finalizations/{id}` and its `/products`; read explicitly
referenced coordinates through `/v2/analysis-products/{id}/points` with bounded
UUID keysets. Geometry PCA manifests parameters, normalization, components,
variance and coordinate identity. Embedding UMAP/HDBSCAN products are separated
by inference run/model cohort. Missing dependencies, unsuitable input and exact
cohorts above 5,000 rows produce explicit unavailable products/reasons, never an
undisclosed representative fit.

Review scopes use `analysis_product_id` to select a ready point product from
the active finalization. Add `analysis_cluster_labels` to filter HDBSCAN
membership (label `-1` is noise), and `analysis_component_*` plot ranges to
filter coordinates. Scatter points return the stored label as `cluster` when
the caller is not requesting K-means. Display sampling does not limit the ROI
query or a saved selection.

Manager `/retry` and `/thaw` actions require idempotency request IDs and expected
lifecycle revision. Thaw cancels the revision's running PostgreSQL work, fences
late publication, archives/deactivates products, and reopens science processing.
Re-finalizing creates a new revision. Explicit historical product references
remain inspectable; live filters cannot continue using archived products.

Apply migrations through `0064` using the normal migration workflow before
starting these workers. `feature_space_analysis` serves freeze, batch and
finalization dispatch; `export_bundle` serves geometry export. The standard dev
stack now includes both; custom worker configurations must provide them.
See the [delivery record](review-delivery-2026-12-04.md) for measured limits.

## Project configuration read policy — 2026-12-05

`GET /v2/project-settings/storage` returns the authenticated project's
`project_id`, explicit `configured` storage overrides and `effective` codec policy
(including value sources). It requires project read permission and accepts no
project selector. Existing v1 `GET/PATCH /projects/{id}/storage-settings` retain
management permissions; the configuration UI uses the privileged PATCH to save
overrides. This read-only v2 resource exposes codec settings, not arbitrary
project metadata or credentials.

In the UI, Freeze/Thaw denotes project lifecycle only. Selection resources keep
their existing API identities and durable membership/revision behavior while
controls call them saved selections or selection snapshots. See
[project configuration](project-configuration.md) for current analysis defaults.

### Project Production target and collection naming

`GET /v2/project-preset-targets/production` reads the desired immutable preset
revision and pointer revision. Manager-authorized `PATCH` supplies
`preset_revision_id` (nullable to clear) and `expected_revision`; stale state is
409 and unavailable project revisions are 404. Changes append immutable history,
never promote existing outputs or enqueue work. Readiness explicit revision
requests override the project default, retaining future comparison capability.

`PATCH /v2/collections/{collection_id}` accepts `name` and `expected_name` for
project-authorized inline renaming. Stale or occupied names return 409. Stable
IDs and ROI memberships remain unchanged; active and archived legacy asset tags
are renamed in the same transaction. Creating/reusing a case-insensitive name
preserves the canonical spelling rather than implicitly renaming it.

### Virtual collection source timeline

`GET /v2/media-browser/collections/{id}/frames?offset=0&limit=1` resolves a bounded
logical concatenation of active collection assets, ordered by filename and asset
UUID. Each row retains `asset_id`, `asset_filename` and source-local `frame_index`;
`position` is the logical collection offset. `frame_count` aggregates registered
source frames without enumerating them. An existing empty collection returns zero;
a missing or foreign collection exposes no frame count or rows. The next cursor
is null at the known final page. This endpoint is a live browse projection and
does not create, merge or finalize assets. Standalone source preview requests
continue to address the original asset and local frame index.

### Oracle Builder recovery

`GET /v2/projects/{project_id}/oracle-builder/recovery` returns `waiting`,
`manual_retry_eligible`, `total_recoverable`, `processing_open`, and
`auto_recovery {enabled,poll_seconds}`. The project must match the authorized
project. `POST` applies the project-wide recovery operation and adds `retried` to
the response. Viewer writes and project mismatches return 403; finalized-project
writes return 409. Running, unrelated, paused, cancelled and archived jobs are
excluded. Manual and automatic releases append per-job provenance in the same
transaction as the queue change. Duplicate operations recover zero further jobs.

`GET /v2/dashboard/overview` now has a typed extensible response for full-project
failure/retry/dependency-wait counts and bounded attention records. These counts
do not follow row filters or paging. Server worker aggregates retain their
explicit server scope; job records remain project scoped.
