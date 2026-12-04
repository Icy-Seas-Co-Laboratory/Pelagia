# ADR 0005 — Shared in-memory scientific execution

## Decision

Execution lifetime is extended by [ADR 0006](0006-explorer-session-runtime.md):
the disposable one-shot path remains compatible, while explicitly scoped RAM
sessions reuse upstream arrays. The scientific boundaries below still apply.

Explorer executes the same numerical operations as production over decoded
arrays. Source access, scientific processing, display serialization and durable
publication are separate boundaries. A preview must not create a processing job,
frame record, detection record, generation or blob-store product.

The shared processing contract receives an image, acquisition metadata, exact
normalized stage settings and explicitly bound auxiliary arrays when required.
It returns intermediate images, masks, ROI geometry, measurements and refinement
results in memory. Production preprocessing, segmentation and CPU refinement
functions remain the algorithm authority. A stage consumes its predecessor's
arrays directly; image codecs do not mediate normal stage transitions.

Registered acquisition facts retain their existing scientific meaning. In
particular, production preprocessing uses recorded foreground polarity to
resolve intensity inversion. Report the effective preprocessing and coordinate
origin alongside results. A crop must not silently change the meaning of ROI
coordinates.

A server-resolved source adapter supplies one selected original frame. HTTP
callers supply a project-scoped registered asset UUID and frame index, never a
filesystem path. The isolated preview process receives only the source input
description and resolved scientific request. It receives no repository, blob
store client or application context. Intermediate arrays remain in process
memory, and display images are returned directly without temporary products.

Each preview is a disposable execution. Resource bounds apply to concurrent
executions, wall time, decoded arrays, candidate populations and response size.
An exceeded bound produces an explicit refusal; it must not silently resize an
image, truncate scientific results or substitute a cheaper algorithm. Obsolete
requests are cancelled and their child processes reaped. Process isolation is
an operational boundary for trusted algorithms, not an operating-system
security boundary for arbitrary uploaded code.

Preset revisions remain durable project records. A preview may evaluate unsaved
draft settings through the same validator without saving them. Responses must
identify the base revision, exact resolved settings and draft configuration
hash. Saving a preset remains an explicit separate action. Declared scan-type
or polarity mismatches prevent production application. The subsequent Explorer
policy permits experimental previews with structured applicability warnings;
it preserves source facts and still requires the numerical inputs used by the
operation, including recorded polarity and explicit auxiliary arrays.

## Scientific and persistence boundaries

Correction modes require explicit background/flat-field inputs. Mask application
requires an explicit mask, and model inference requires its declared backend
and model binding. Missing dependencies are errors; deployment defaults or
mutable artifact pointers cannot fill them silently. The first Explorer adapter
must report unsupported bindings explicitly.

This contract is also a foundation for the generalized worker in ADR 0003.
A future durable sink can publish declared stage outputs while subsequent
operations continue from their arrays. Durable jobs, checkpoint encoding,
leases, fencing, retries, recovery and promotion remain separate integration
work. An in-memory preview does not establish production execution readiness.

## Acceptance

Compare arrays, masks, geometry and measurements against direct calls to the
production functions. Verify that inputs are unchanged, stages reuse the same
intermediates, configuration is frozen, and no persistence dependency is
available to the numerical executor. Exercise cancellation, limits, project
isolation and absence of scientific-record/blob writes at the API boundary.
Use representative imagery for actual browser interactions, stage switching,
overlays, source selection and preset editing. Record workload sizes and
unverified stages rather than inferring performance or parity from controls.

The durable adapter and legacy-entry-point migration are now implemented in
[ADR 0007](0007-durable-array-io-and-compatibility.md). Explorer remains RAM-only;
the same array operations can also execute as a leased, durable frame recipe.
