# ADR 0007 — Durable array I/O and compatibility migration

## Decision

Use one scientific implementation for preprocessing, segmentation and ROI
refinement. Separate loaded-array computation, codec serialization, blob I/O and
transactional scientific publication. Keep existing callable entry points as
compatibility adapters instead of maintaining alternate numerical implementations.
This implements the frame-work-unit foundation of [ADR 0003](0003-generalized-worker-and-codec-policy.md),
using the numerical contract from [ADR 0005](0005-in-memory-scientific-execution.md).

### Numerical and compatibility boundaries

- `preprocess_frame_in_memory` requires loaded data. The old
  `preprocess_frame_for_segmentation` name loads a lazy legacy frame if needed
  and delegates to that operation.
- `segment_frame_in_memory` produces array-backed candidates and diagnostic
  intermediates without codec calls. `segment_frame` retains the legacy call
  signature/default behavior and serializes through `processing/detection_io`.
- Refinement shares the existing identity, CPU heuristic and external-backend
  algorithms. Legacy ROI decoder names and `as_detection_record` delegate to
  `detection_io`; the recipe passes transient arrays so these adapters do not
  decode intermediates. Numerical algorithms are preserved, not duplicated.
- Historical versioned identity jobs use the bounded shared array reader and
  continue to emit their originally frozen raw/Zstandard products. Their
  recorded settings and scientific identities are not changed by this migration.

### Typed storage boundary

`services/scientific_array_io.py` provides:

- `StoredArray`: immutable JSON descriptor with opaque object reference,
  encoded-content SHA-256, codec/format, dtype, shape, decoded/encoded sizes and
  optional quality.
- `ProjectArrayStoragePolicy`: resolve once from the authoritative project
  settings, serialize, and rehydrate without consulting mutable settings during
  retries. Explicit API-side overrides remain distinguishable at planning time;
  this adds no web codec overrides.
- `write_array`: encode using that policy, upload, verify readback, and return a
  byte-free descriptor. A failed write/verification never yields publishable
  metadata. Work-unit publication remains the repository's responsibility.
- `read_array`: verify content and sizes, admit bounded zstd expansion and
  PNG/JPEG dimensions before decoding, and verify actual dtype/shape afterward.
  JXL/JXS require installed codecs and an explicitly trusted, owned descriptor;
  untrusted JXL/JXS descriptors are refused until safe header admission exists.

Packaged image defaults are now JPG for both frame and ROI sizes, with lossless
zstd masks. Existing explicit small/large project policies remain readable and
are honored; this does not rewrite projects or stored bytes. Auxiliary numerical
background/profile arrays use lossless storage. JPG equivalence is the owner's
processing assumption, not a claim of byte or pixel equality.

### Frozen frame work units

`services/processing_recipe_io.py` supplies `plan_frame_recipe`,
`execute_frame_recipe`, `read_recipe_product`, and the explicit legacy helper
`migrate_frame_recipe_input`.

Planning freezes the normalized scientific settings, source descriptor and
record identity/context, selected correction binding, operation-contract version
and resolved storage policy into a hashed manifest. Newly stored frame metadata
includes encoded SHA-256/size so planning can avoid reading its blob. A legacy
payload without a digest requires one bootstrap read. Execution then reads the
source once, continues through the operations using arrays, and stages the
requested frame/mask/candidate/refinement products using the frozen policy.
Output verification reads are separate from the source-read guarantee.

Correction dependencies are explicit: No correction does not load or depend on
an unrelated stored background/profile. Actual crop origins, measurements,
refinement metadata and the complete frozen manifest accompany the products.
Refined outputs use independent output keys and separate seed references; a
recipe may produce zero or multiple ROI outputs without an index-based identity
claim. Volatile candidate timing diagnostics do not determine scientific publication
fingerprints. The versioned recipe contract must change when numerical behavior
changes; a separate reproducible deployment/build archive remains a cutover gate.

Migration adds missing typed metadata only after scoped bounded decode and
source compare-and-swap under a row lock. It never rewrites source bytes or
invents acquisition facts. Ambiguous encodings or conflicting existing metadata
are refused. Planning does not invoke migration implicitly.

### Publication, retries and queue integration

Migration `0051_processing_recipe_products` adds immutable
`processing_recipe_checkpoints` and `processing_recipe_products`. A complete
frame work unit, including a zero-product unit, is committed atomically:

1. Verify project/run/asset/frame input ownership and frozen source identity.
2. Reassert the existing job's worker/lease/control claim under a row lock.
3. Insert a deterministic UUID5 checkpoint and complete product set together.
4. On exact retry, return the checkpoint before reading/decoding/recomputing or
   uploading anything. Changed frozen content conflicts instead of overwriting.

Blob writes precede metadata publication. A failed/cancelled attempt can leave
unreferenced blobs, never a published partial checkpoint. Bulk job deletion
refuses jobs that remain part of retained recipe history. Blob garbage collection
must include checkpoint source/auxiliary and product references. A checkpoint
means a committed frame unit, not that the entire job or project is complete.

The existing `Worker` and `SEGMENT` registration accept `memory_recipe_units`
containing server-produced frozen manifests. This executes the short pipeline
in one leased job rather than creating one job per numerical operation. Existing
job payloads continue through the compatibility adapters. No second queue,
lease system or GPU runtime is introduced.

Example for an internal application caller:

```python
from Pelagia.domain import PipelineStage
from Pelagia.services.processing_recipe_io import plan_frame_recipe

manifest = plan_frame_recipe(context, project_id, frame_id, settings)
binding = manifest["input_binding"]
job = context.repository.create_job(
    PipelineStage.SEGMENT,
    project_id=project_id,
    run_id=binding["run_id"],
    asset_id=binding["asset_id"],
    payload={"memory_recipe_units": [manifest]},
)
```

Use the existing resource-aware job planner for population-sized submissions;
this example is one work unit, not a client-side population enumerator.

## Acceptance boundary

Focused tests exercise real PostgreSQL claims, the real worker path, JPG/zstd
products, PNG exact arrays, normalized/frozen settings, single source reads,
no-work retries, failed blob writes, cancellation, project isolation, source
changes, selected correction dependencies, measured geometry and typed migration.

This does not complete preset-driven Build Run, production observations/profile
promotion for the new generic products, streamed extraction/background generation,
all-stage recipe scheduling, intermediate-stage recovery, portable archive
packaging, or realistic-scale throughput validation. Existing generation and
annotation history remains authoritative. Do not remove compatibility entry
points while their API/CLI/historical-job consumers still exist.

Acceptance recorded: 1,205 broad backend tests passed (four skips), final
focused durability matrix 49 passed, retained-job/worker matrix 19 passed, and
four real-API browser smoke cases passed. Focused sets overlap.
