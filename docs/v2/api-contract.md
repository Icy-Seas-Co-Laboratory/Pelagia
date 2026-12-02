# API v2 contract

FastAPI exposes the v2 namespace at `/v2`. The standard reverse proxy mounts
the backend under `/api`. Requests use the existing project-scoped bearer
session. `GET /v2/capabilities` exposes the supported pipeline name. Existing
login, project switch, and logout endpoints issue, replace, or revoke sessions.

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
comes from the authenticated session. The default uses the current Production
generation for each asset. `asset_id` narrows that scope to a source, and
`generation_id` names one exact generation. `run_id` uses the results mapped to
that run, including reused generations. A run and exact generation are mutually
exclusive.

`search` matches source name or refinement method text, an exact observation
or frame UUID, or an ROI index. `method` filters by exact refinement method.
`sort` supports `recorded` (publication timestamp, then UUID) and `area`
(descending square pixels, missing values last, then UUID). The first page
returns method facets for the scope and search. Use `next_cursor` with the same
query for subsequent pages. Production is a live view and promotions may
change later pages. Reproducible operations require exact selection membership.

For a published generation, `GET /v2/generations/{id}/geometry-count` returns
the count for the entire generation. The existing GET requests to
`geometry-summary` and `geometry-export` keep their whole-generation scope.
POST to either product endpoint with `observation_ids` to preview or export an
explicit set of 1 to 1,000 distinct observations from that same generation.
A mismatched ID rejects the selection. The selected archive lists the exact
UUIDs in its manifest and has a deterministic ID based on the generation and
sorted selection. Legacy whole-generation archive IDs are preserved.

The current contract supports explicit selections and identity refinement.
Query-wide frozen selections, named presets and profiles, legacy UUID types, and
change streams remain future work.

Install the existing managed Python environment and run `npm ci`. Use
`npm run contracts:generate` to refresh OpenAPI and the generated TypeScript
types. `npm run contracts:check` checks both artifacts without a live database.
The framework-independent client is in `packages/api-client`.
