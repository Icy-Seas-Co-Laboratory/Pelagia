# ADR 0006 — Explorer experiment definitions and bounded RAM sessions

Status: incremental implementation, 2026-12-02. This extends
[ADR 0005](0005-in-memory-scientific-execution.md); it does not establish full
[Explorer goal](../explorer-goal.md) acceptance.

## Decision

Keep numerical functions storage-free and identical to production. Add two
separate lifecycles: explicitly saved experiment definitions in PostgreSQL,
and bounded interactive scientific artifacts in credential-free worker RAM.
An experiment definition is neither a preset revision nor a processing run.

Migration `0050_explorer_experiment_revisions` adds project-scoped named
containers and append-only revisions. Saves normalize configuration snapshots,
preserve base preset provenance even after edits, record exact ordered manual
input references, and use CAS plus caller-owned idempotency intents. View state
is stored separately from the definition digest. Reopening does not discard
unavailable source references or imply that their bytes have been retained.
Temporary preview image/array payloads are not saved by this API.

## Interim runtime topology

Use a process-local coordinator and a persistent, replaceable CPU child for an
explicit preview session. Scope is app-lifetime random authority ID, authenticated
user, project and opaque session ID. Every request reauthorizes its registered
asset and optional preset and validates acquisition facts/declared compatibility.
Explorer reports declared compatibility mismatches as warnings; production
application remains strict. Missing numerical inputs or auxiliary artifact
bindings are still explicit errors rather than inferred values.
Session identifiers and hashes are not authorization.

The child owns one deepest coherent chain of decoded source, preprocessing,
segmentation and refinement arrays. Source revisions and decoded-array hashes,
relevant settings and operation contract versions identify reusable work.
Refinement edits reuse segmentation; segmentation edits reuse preprocessing.
Upstream inspection preserves deeper coherent results. Copies at mutable
boundaries protect resident arrays. No image storage codec mediates these
normal stage transitions.

This is the explicit worker-owned interim topology permitted by the roadmap,
not a node-wide shared coordinator. Responses identify runtime/worker IDs and
cold/warm/rehydrated cache state. Another API process has a cold cache. There is
no concurrent-key coalescing or shared-subscriber cancellation yet. A hard
cancel, timeout, child failure or invalid response evicts the worker and its
cache; the next execution reports rehydration when its tombstone remains.
Lost-state bookkeeping is bounded. No files, memmaps or blob products hold the
cache.

Resident sessions have TTL/LRU limits, an array-byte ledger and active-execution
memory admission. Active previews retain deadline, process RSS and response
budgets. A limit refuses the operation or identifies unavailable presentation
data; it never silently truncates scientific membership. The arbitrary
500-candidate prototype ceiling is removed. These guards do not imply an
OS-enforced security sandbox or that unlimited input fits in memory.

## Source identity and scientific interpretation

A cheap filesystem snapshot detects ordinary source changes, including
same-size replacement and changed sequence membership. It is not verification
of the registered whole-file checksum. The materialized result also records
its decoded-array hash. Filesystem stat fields use decimal strings, preserving
nanosecond timestamps and inode identifiers through browser JSON round trips.
Saves preserve these observed bindings without claiming unavailable input
bytes or implementations can be reproduced later.

Responses include exact resolved settings, compatibility, operation keys,
source revision, layer identities, completed-zero states and explicit reasons
for unavailable renditions. An old result remains evidence for its own input
and configuration, never a current result for a new request.

Correction/mask/model bindings not implemented by the adapter remain explicit
errors. Production publication, project storage codecs, durable sample
evaluation, retention, archives and promotion remain separate work. This
runtime does not route to legacy automatic source preparation.

## Evidence and remaining gates

Focused numerical, runtime and API tests exercise parity, immutability, source
changes, authority isolation, hard cancellation/recovery, stage reuse,
completed-zero results and the absence of preview scientific writes. The
[bounded synthetic characterization](../benchmarks/explorer-session-reuse-2026-12-02.md)
records latency, RSS, response bytes and exact reuse at three input sizes.
Representative browser, deployment and larger scientific workload acceptance
are tracked separately. Shared transport/coordinator design must be revisited
before cross-process reuse or concurrent subscribers are claimed.
