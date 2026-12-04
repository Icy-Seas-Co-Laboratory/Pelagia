# ADR 0004 — Project processing presets and execution boundary

## Decision

Store processing presets as project-scoped named containers whose scientific
configuration is an append-only immutable revision. A revision records its
pipeline/schema versions, fully normalized modeled settings, optional source
compatibility constraints, author, timestamp and stable configuration hash.
Advance a container's current pointer with compare-and-swap; concurrent editors
must reload rather than silently overwrite one another. Processing runs will
bind an exact revision and copy its resolved execution document into run
provenance. A mutable current pointer is never sufficient provenance.

Preset compatibility may constrain registered scan mode and foreground
polarity. Empty constraints mean any registered source facts. Declared
mismatches are hard blockers, not warnings. Scan mode, polarity, collections
and source paths remain registration facts and are not preset parameters.
Project frame, ROI and mask codecs remain authoritative project settings. The
preset resolver may show them read-only but the web preset editor cannot
override them.

`GET /v2/preset-options` is the authoritative web parameter description. It
projects the shared Pelagia algorithm definitions through the preset validator
so source selectors, storage/recording fields and operational request controls
cannot accidentally become scientific preset fields. The first schema models
preprocessing, segmentation and ROI refinement only. Extraction recipes,
background generation, flat-field generation, classification and exact
correction-product bindings remain explicitly unmodeled.

Do not route preset revisions through the legacy mutable processing-series
path or claim the versioned identity-refinement executor consumes them. Process
requires an explicit preset/revision selection, but Apply remains disabled
until a versioned executor can freeze exact correction/mask/model artifacts and
publish stage provenance. Mask application is unavailable until it can bind an
immutable artifact reference and hash; deployment-level mask paths cannot leak
into a revision.

Explorer may read one registered source frame without extraction or writes and
may create preset revisions. [ADR 0005](0005-in-memory-scientific-execution.md)
defines its shared in-memory execution boundary for modeled stages. Supported
previews must consume the exact normalized settings through production
functions. The legacy threshold-only preview is not a substitute for this
contract. Unbound correction/model dependencies remain explicit blockers;
durable production application is a separate integration gate.

## Compatibility, rollback and acceptance

Migration `0049` is additive. Existing legacy presets and processing records
are not rewritten. Application rollback may leave the new preset tables intact;
immutable revision rows must not be updated or deleted. Archive a named
container without erasing its revision history.

This ADR establishes persistence, validation and UI binding—not a complete
pipeline. Acceptance of execution requires versioned artifact bindings, the
generalized recipe worker boundary from ADR 0003, run snapshots, retries and
fencing, representative scientific comparisons, and realistic workload
measurements. No parity or production-readiness claim follows from saving a
preset or rendering its controls.
