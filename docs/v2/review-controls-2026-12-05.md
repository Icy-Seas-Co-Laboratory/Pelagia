# Review controls milestone — 2026-12-05

Review uses a persistent flat sidebar: **Annotation**, **Review**, **Search**,
**Collection**, then **Labels**, **Filters**, **ML**, and **Source** tabs. Active
filter chips and Reset remain visible; there are no rail accordions. Tables use
server-backed sortable headers (ascending/descending) and a persistent gear for
column visibility/order. Asset, dashboard, administration, and export lists sort
globally before pagination; unsupported derived fields remain plain. Non-table
views retain a compact Order control and Random/Shuffle action rather than a
native Sort select.

Production preference remains explicit: Process can make a completed generation
preferred from a processing run; Review Source can use a selected completed
generation for Production after manager authorization, confirmation, and fresh
expected-revision CAS. Missing/stale processing has no unified project-wide
assessor or missing-only planner. Existing preset population preview, checkpoint
reuse, submission, and failed-job retry remain available. A future planner should
assess a chosen preset for missing frame preparation, ROI, ML, and outdated
preferred results, then preview/run missing work only with separate optional
promotion.

Oracle normal model `describe` exposes capabilities but no clean resolved
per-model batch limit. Warm responses carry nested `warmup.resolved_max_batch_size`
and `runtime.max_batch_size`; Pelagia currently uses its configured request cap
(default 64, also bounded by the 64-item protocol limit) and payload caps, without
consuming that warmup value. The dedicated classification worker calls warmup
but also discards its resolved limit. No batching changes are claimed here.

Validation: 237 backend tests passed across asset/global list ordering, dashboard,
v2 API, administration and legacy API coverage. Seven browser flows passed:
Review global pages/lifecycle, model-source registry parity, retained/Production
scope, Source preference confirmation, Import/Process headers and columns,
Status ordering, and administration ordering. Web type checks report zero errors
and warnings; API-client checks, generated contracts and production build pass.
Review imagery and shared table headers/column settings were inspected in
light/dark desktop and narrow layouts. Source
preference browser acceptance mocks only that preference endpoint; it performs
no real project promotion. A 100-million-ROI workload has not been benchmarked.

