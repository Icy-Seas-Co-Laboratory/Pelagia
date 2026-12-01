# ADR 0001 — Asset-stage generations and legacy provenance

Status: accepted for implementation design.

## Decision

Use an asset and stage as the ordinary generation boundary. A distinct processing run freezes its targets and effective scientific settings. Stage executions bind their exact upstream generations. Batched job attempts can publish units within a generation using the same durable queue. Acquisition `run_id` continues to identify the instrument and source context.

A profile points to a compatible set of completed generations for an asset. It changes only through an atomic, revision-checked promotion. Historical lookups use immutable product identities, independent of the profile. Cross-asset analysis will have an explicit scope and its own frozen inputs.

Existing rows preserve their UUIDs and known relationships. Classify imported lineage as `legacy_import` and leave unknown configurations and model fingerprints unset. Where a legacy job reliably links rows, retain that evidence. Multiple refined rows for one candidate cannot establish a coherent batch or a preferred branch by themselves. Keep exact UUID lookup separate from decisions about the preferred representation.

## Consequences

Legacy frame replacement and candidate conflict updates can change scientific rows under existing identities. Do not activate v2 history on these paths until their writers and cascading deletes preserve the scientific records that generations refer to. Refined rows already support more than one output per candidate. Use that path first after fencing publication, and ensure legacy list and aggregation semantics select an explicit representation before exposing alternate generations there.

Backfill separately from schema installation, in resumable project-scoped batches with identity and payload verification. The application must be able to distinguish legacy rows with incomplete evidence, legacy rows whose historical linkage is known, and newly published versioned output. An earlier overwrite cannot be recovered by the backfill.
