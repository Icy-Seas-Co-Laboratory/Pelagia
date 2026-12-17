# Oracle Builder outages and queue recovery

An API connection does not imply that processing dependencies are available.
Process → Job Queue separates project work from server worker counts and shows
recorded errors, scheduled retries, and terminal failures. Claimed jobs count as
starting work; exhausted jobs remain visible in the project attention count even
when finished jobs are hidden from the result table.

## Waiting for Oracle Builder

An unavailable Oracle Builder service is a dependency wait. A worker releases its
job lease rather than sleeping while holding work. Committed processing checkpoints
remain available for resumption. The unavailable attempt does not consume the
job's ordinary failure budget. Other workers can continue independent work.

Invalid model requests, invalid inference inputs and model fingerprint mismatches
are ordinary processing errors. They are not treated as service outages.

Automatic recovery checks readiness while dependency waits exist, then makes
waiting jobs eligible again. It does not rerun inference as a health probe or
silently revive archived, cancelled, paused or previously exhausted jobs. Projects
that have been finalized remain protected from new processing.

## Manual recovery

**Retry Oracle Builder jobs** applies to recoverable Oracle failures in the
current project, across all result pages and filters. Its confirmation shows the
number of eligible jobs. It excludes running jobs, unrelated failures, and
archived, cancelled or paused records. Previously exhausted Oracle failures require
this explicit action. Retrying resumes durable jobs and checkpointed work; it
does not create replacement scientific observations or delete prior products.

The action does not start Oracle Builder. If it is still unavailable, workers
return the affected work to dependency wait. Viewer roles can inspect failures;
job recovery requires the project's processing permissions.

## Durable state

Dependency waits use the existing queued job state with
`control_reason=dependency_wait:oracle_builder` and a distinct unavailable failure
category. Ordinary workers do not claim these held records. Release and recovery
updates use existing lease authority and project lifecycle checks so a stale
worker cannot requeue another worker's claim. Recovery is separate from selecting
a project's Production target or promoting completed results.

## Configuration and API

The API process runs the readiness watcher. `[oracle].recovery_poll_seconds`
defaults to `30.0`; `PELAGIA_ORACLE_RECOVERY_POLL_SECONDS` overrides it. Polling
is active while Oracle integration is enabled and open projects have dependency
waits. The readiness request is capped at five seconds and never runs inference.
No waiting work means no readiness request. Multiple API instances can probe;
lease/state predicates make duplicate release operations harmless.

`GET /v2/projects/{project_id}/oracle-builder/recovery` reports waiting jobs,
manual-retry eligibility, processing openness and the polling policy. `POST` to
the same path requeues eligible project jobs with normal processing permissions;
finalized projects reject mutation. The operation is set-based and idempotent.

Waiting, automatic release and manual retry produce per-job events. They preserve
the original error after clearing the current failure. Manual events record the
authenticated operator. Invalid-model/authentication requests and corrupt model
assets are ordinary semantic errors; the outage recovery bulk action deliberately
uses narrow availability-error matching for historical jobs.

## Acceptance — December 5, 2026

167 focused backend tests passed, covering the client, workers, configuration,
preset execution, queue/dashboard projections, PostgreSQL fencing and recovery
API. Eleven isolated live-browser scenarios passed, covering outage feedback,
all-project manual retry, viewer/finalized restrictions, existing queue controls,
refresh races and renderer focus. Light/dark desktop and 390px narrow captures
were inspected in ignored `tmp/queue-recovery/`. Narrow queue content remains
vertically reachable. Leased jobs with current progress show Processing and their
actual phase/message instead of Starting or a stale initial summary.

Svelte, API-client and generated-contract checks pass, as does the isolated
production build. The local API and five workers were refreshed; the active
worker drained through a cooperative checkpoint and its same job was resumed.
No bulk recovery action was executed against the user's project during tests.
This is functional acceptance, not a large-queue throughput benchmark.

## Separate CPU and ML execution

Preset preprocessing, segmentation and CPU ROI refinement remain one batched
pipeline. Each committed ROI checkpoint and its ML handoff unit are recorded in
one transaction. A separate `classify` worker consumes those immutable units;
the CPU worker continues without contacting Oracle for optional model evidence.
Review can use the completed ROI generation while inference is pending. Queue
rows distinguish **ROIs complete** from the downstream ML state, and the parent
inspector opens the separate ML job.

The consumer batches across up to 64 checkpoint units, respecting the sealed
model's item limit, Pelagia's 1024 protocol ceiling and request byte limits. It
checks the exact producer, model fingerprint and classification crop policy.
Each ML worker may read and crop one next request and write one previous reply
while Oracle runs the current request. Requests and evidence commits keep their
original order. Concurrent stage timings are elapsed durations per stage and
can overlap within the same claim.
Identical scientific targets share one child and retain each requesting job's
provenance. Completed claims survive retries. A failed claim retries the same
checkpoints and stale leases cannot publish results.
Cancellation removes only the requesting workflow's interest in a shared target;
the consumer is cancelled after its last request is cancelled. Existing inline
inference ledgers are adopted when their exact scientific identity matches.

An unavailable Oracle releases only the ML claim; the existing readiness watcher
and manual project recovery action apply to it. Oracle-based ROI *refinement*
still requires Oracle in the CPU recipe stage and can itself wait on that
service. There is no silent substitution of refinement algorithms. Requested
unfinished ML and active scientific jobs still prevent project finalization.

For this instance use one ML dispatch worker, independently of CPU worker count.
`PELAGIA_ML_WORKER_COUNT` defaults to `1`; explicit per-stage worker overrides
remain available for machines with multiple GPU resource pools. Pelagia's worker
is a CPU HTTP client; Oracle Builder continues to own GPU execution. This is a
deployment concurrency setting, not a distributed GPU lock.

`oracle.max_pending_observations` (`PELAGIA_ORACLE_MAX_PENDING_OBSERVATIONS`)
optionally caps unfinished ML observations **per project**. Zero disables it.
CPU work yields at a durable checkpoint at the high-water mark; the claim becomes
eligible below 80% (rounded up). Capacity waits preserve checkpoint products and
refund their claim attempt. Overshoot is bounded by one checkpoint per active
CPU worker; this setting is not a hard byte or whole-instance memory limit.

`oracle.max_rois_per_ml_claim` (`PELAGIA_ORACLE_MAX_ROIS_PER_ML_CLAIM`) defaults
to 8,192 ROIs. Each claim takes a prefix of available checkpoints from one
asset's ML handoff. The worker takes the whole remainder when it fits and returns
to the queue between slices of larger assets. A single oversized checkpoint can
exceed the limit so that it can still be processed.
`oracle.max_checkpoints_per_ml_claim` optionally applies an additional checkpoint
count limit from 1 through 256, with 0 disabling it. Oracle request item and byte
limits apply independently to each inference batch.

Within a claim, Pelagia keeps up to eight batches in flight when the warmed
Oracle runtime advertises that capacity. Each completed response frees room
to send another batch while the claim still has prepared ROIs. Oracle's fleet
assigns those requests to available workers. Warm responses without a capacity
field use one batch at a time. Oracle requests keep stable correlation IDs and
use the existing V2 transport integrity checks. The queue path has one durable
checkpoint lease per claim and no separate request or item status ledger.

The worker temporarily spools successful replies in bounded chunks. Once the
entire claim succeeds, it publishes per-ROI Review fields, zstd-compressed raw
Oracle results and full probabilities, and checkpoint completion in one fenced
PostgreSQL transaction. Failed or interrupted attempts leave no new visible
results. Archived chunks are project-scoped and retained for frozen exports.
New chunks use a binary float32 vector layout with shared class metadata.
The Review projection keeps top probabilities and typed `REAL` scores. It
resolves full scores and prototype vectors from the archive for ROI detail and
lossless interchange. Older JSON chunks and request-ledger evidence remain
readable.

Dedicated classification workers use their own round-robin claim state so
recipe polling does not hold their scheduling lock. Workers that accept
multiple stages retain the shared rotation.

## Independent-dispatch acceptance — December 5, 2026

183 focused backend checks passed for handoffs, dispatch, batching, evidence,
capacity, worker controls, readiness, dashboard, configuration and finalization.
The broader storage/API/queue/project-isolation/submission pass had 359 passing
checks and one migration-inventory expectation, which was updated for 0072 and
then passed in isolation. Contract/client/Svelte checks and an isolated web build
pass. One live-browser scenario verifies saved-preset reuse, CPU completion while
Oracle is offline, a separate held ML job, automatic readiness recovery, identical
request reuse and automatic Review evidence. Captures cover desktop light/dark,
390px narrow status and representative microscopy in Review.

The additive migration is applied locally. Five CPU-stage workers and one ML
worker are online; CPU checkpoints and ML evidence counters were observed
advancing concurrently. Existing source-based recipe fingerprints invalidated
unfinished old-build requests during reload. Those 32 operations across 25 assets
were superseded by linked new operations under the same saved settings; original
checkpoints and evidence are retained, with no snapshot rewriting or mixed-build
generation. Partial old work requires a fresh pass. This is not a performance
benchmark or a claim about 100M-observation query cost.

Final boundary checks also passed after the streaming-zero/direct-child-cancel
fixes: 55 focused checks with no skips. Four queue recovery browser scenarios
passed. An operator pause racing with ML publication now acknowledges the fenced
pause instead of recording an ordinary failure; its worker regression passes.
The final live reload retained both CPU and ML checkpoints under unchanged
scientific fingerprints and refunded maintenance claims.

## Artifact-defined classification inputs

Explorer, queued classification, and preset ML evidence use the pinned model's
V2 input capabilities.
Pelagia supplies the aligned refined mask when the artifact accepts it.
Explorer reads the lossless preview mask. Preset ML reads the retained mask
from the observation's recipe product descriptor. Missing required masks
cause an explicit error.

To request frame telemetry, declare a fitted auxiliary field with a source
such as `metadata.telemetry.depth` and the expected `unit`. The suffix must
match the Pelagia telemetry parameter key. Pelagia resolves the declared
measurements at the source frame's capture time, checks declared units,
and retains the values and source provenance with the evidence. Oracle Builder
applies the artifact's missing-value policy, transforms, and fitted scaling.

Use an updated Oracle Builder and build Pelagia with its updated shared
`oracle_data_contracts` source. Image-only artifacts and callers retain their
existing request shape.
