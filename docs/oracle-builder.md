# Oracle Builder inference

Pelagia owns ROI inputs, project scope, processing jobs, human labels, and
evidence storage. Oracle Builder owns sealed model artifacts, model execution,
preprocessing, tiling, and thresholding. Pelagia never imports TensorFlow or
Keras. The default ROI refiner is Pelagia's CPU-only `heuristic_edge_v1`.
All three built-in heuristics finish with versioned, padded-border hole filling
and validate the final binary mask before publication. Ordinary enclosed holes
are filled. If an enclosed background component contains another candidate's
seed, the component remains background and the audit records it as a protected
hole so candidate identity is not destroyed. This behavior is algorithm
version 2 for `heuristic_edge_v1`, version 3 for `heuristic_v2`, and version 4
for `heuristic_v3`.
Select `method="heuristic_v2"` to expand each original candidate seed through
successively lower intensity thresholds. It scores boundary contrast and growth
stability, retains every seed pixel, and excludes neighboring candidate seeds.
Candidate generation records a scalar foreground threshold when its method has
one; v2 uses that threshold for stored processed ROI payloads and otherwise
infers a starting level from the seed. The original candidate mask is supplied
again on every crop-expansion iteration for all refiners.
Select `method="heuristic_v3"` for a seed-constrained minimum cut over pixel
intensity and eight-neighbor gradient costs. V3 allows different portions of
the outer boundary to have different intensities. It keeps candidate pixels
immutable, excludes neighboring seeds, and removes disconnected foreground
islands after optimization. `v3_max_graph_pixels` bounds graph memory; crops
that exceed it fail explicitly so the search limit can be adjusted.

Every refinement method runs a split/merge assessment before publication.
Configured residual discovery and overlap reconciliation then apply. Merge
assessment first rejects pairs whose tight foreground bounding boxes do not
intersect, then computes mask overlap only inside the shared rectangle. Per-ROI
mask geometry and area are cached for the pass; the audit keeps the selected
keeper/consumed lineage and its chosen metrics, not losing alternatives. All
built-in heuristics retain separate candidate identities. Identity promotion
also derives its foreground bounds from the unchanged mask, rather than trusting
a potentially padded imported candidate box.

After publication,
Pelagia automatically reassesses cross-frame connections for assets declared as
line scans; other assets are skipped. The assessment run is recorded with the
refinement result. Ingestion declares this geometry with
`metadata.line_scan_geometry={"scan_axis":"x"}` or `{"scan_axis":"y"}`;
Pelagia validates and stores that canonical field on the asset and extracted
frames. The `line_scan_continuity_v2` check considers only consecutive frames:
the source and target foreground boxes must touch their joining frame edges,
their transverse intervals must overlap, and the existing geometry score then
selects deterministic one-to-one links that form logical assemblies; pixels are
never merged. Continuity reads only IDs, metadata, dimensions, and bounding
boxes for ROIs touching either joining edge; interior ROIs are excluded by the
database query. It records selected links plus compact run parameters, an input
fingerprint, and counts. `segment_count` counts these edge ROIs, and the fingerprint
identifies their geometry and edge metadata, without copying image payloads.
An eligible run with no links is still recorded; rejected and
competing alternatives are not persisted. Historical `v1` audits remain
readable. `boundary_band_pixels` and `max_frame_gap` remain accepted legacy
fields but cannot relax exact edge contact or adjacency. Explicit continuity
jobs use the asset's declared scan axis by default and share this persistence
path, while an explicit request may override the axis. Automatic assessment still
recomputes the asset's edge connections after each refinement batch.

Queued refinement retries
reuse each refined output by its parent candidate and ROI index, preserving
distinct split/residual children, and reuse the continuity run already written
by the same job, including when continuity fails after the refined rows commit.
Direct refinement reports a
continuity-specific error in `connection_assessment` while retaining its
successfully stored ROI results. That error names the continuity-only retry
endpoint; it does not ask clients to repeat refinement. A failure to refresh
the processing-status projection is reported separately in
`status_publication` for the same reason.

## Interactive V2 contract

Pelagia sends bounded batches to Oracle Builder's Orchestrator at
`POST /v2/inference/models/{artifact_id}:predict`. The former `/v1/models`
resident HTTP service and `oracle-serve` are retired. Pelagia selects a sealed
artifact by its catalog UUID, reads its fingerprint and capabilities, and pins
the fingerprint on inference requests. A display name is never a selector.
The Python environment requires `oracle-data-contracts` 0.3.x for the shared
V2 NPZ encoder and decoder; upgrade that package with this Pelagia release.

Image models for classification, embedding, and clustering share one V2 request
task (`classification`) and one versioned image-output shape. Pelagia requests
the fields supported by the selected artifact and records its per-item status,
request/item IDs, input hash, model fingerprint, output schema version, and
project-scoped evidence. A null output field is not a human label. Segmentation
models use the V2 `mask_refinement` task; Oracle returns the final reconstructed
mask for candidate-delta models. Pelagia retains frame expansion, residual
discovery, overlap reconciliation, measurement, and refined-ROI publication.

```toml
[oracle]
enabled = true
base_url = "http://127.0.0.1:8110" # Orchestrator, not the private runtime
default_mask_model = ""            # sealed catalog artifact UUID, if desired
default_classification_model = ""  # sealed catalog artifact UUID, if desired
connect_timeout_seconds = 5
read_timeout_seconds = 120
max_items_per_request = 1024
max_payload_bytes = 33554432
# Storage is prefetched independently of the wire frame size.  These are
# bounded SkerryKV reads, not decoded-image residency limits.
storage_read_window_items = 1024
storage_read_request_items = 256
storage_read_request_bytes = 33554432
storage_read_concurrency = 4 # SkerryKV's bounded reader permits 1–4
# Cap aggregate compatible resident credits advertised by Oracle Builder.
max_concurrent_batches = 8
max_output_bytes_per_item = 33554432
packed_classification_responses = true
retry_attempts = 2
```

The 1,024-item value is a ceiling, not a promise that every request reaches
that size. Pelagia first warms the pinned model and uses Oracle Builder's
OOM-resolved effective batch limit, then further splits frames at the unchanged
32 MiB encoded-input boundary. Per-item output limits remain independently
enforced.

## Resident assay fixture

Export a representative request from the same retained ROI, crop, and feature
preparation path used by production ML evidence.  This operation reads frozen
project data only: it neither creates an inference run nor calls prediction.

```bash
pelagia export-oracle-assay-fixture \
  --project-key PROJECT --checkpoint-id CHECKPOINT_UUID --checkpoint-id ANOTHER_CHECKPOINT_UUID \
  --model-ref ARTIFACT_UUID \
  --items 1024 --output /tmp/roi-request.npz
```

Repeat `--checkpoint-id` to include ROIs from multiple frames. The export cap
is 1,024 distinct ROIs. Use a fixture with at least as many ROIs as the largest
tested batch size.

On the Oracle Builder worker host, run the assay on an idle GPU with the
extracted sealed artifact used to create the fixture:

```bash
oracle-inference-assay --gpu GPU_UUID --artifact /path/to/sealed-artifact \
  --request /tmp/roi-request.npz --workers 1,2,4 --cores 4,8 \
  --batch-sizes 32,64,128 --in-flight 4,8 --repeats 2
```

An Oracle image without the CLI launcher can run the same assay with
`python -m oracle_builder.inference.assay`. The recommendation includes model
and device identity, per-process CPU affinity, a VRAM cap, a batch size, and
concurrent request credits. Apply the layout on each physical GPU through
Oracle Builder's worker profiles. Reassay when the model, GPU family, or
available CPU budget changes. Measure committed Pelagia ROIs per second
afterward to include storage, transport, and database work.

Classification requests can negotiate the V2 `packed_f32_v1` response. Packed
responses transmit probability, embedding, logit, and prototype vectors as
float32 arrays and share class identities within the response. Older Oracle
servers return the standard format. Set
`PELAGIA_ORACLE_PACKED_CLASSIFICATION_RESPONSES=false` to request the standard
format during a canary or rollback. Mask refinement already transports its
arrays in NPZ and uses the standard response.

Pelagia also requests an NPZ response for the sealed model's embedding PCA
basis. This transfer preserves the sealed array dtypes and accepts JSON from
older Oracle Builder versions.

Set `PELAGIA_ORACLE_API_TOKEN` to an Oracle Builder analyst-or-higher role
token. Keep it server-side. The Oracle Builder stack must run its Orchestrator
and private inference runtime; see its `docs/inference-api.md` for runtime and
accelerator placement. The private runtime is not a Pelagia endpoint.

The HTTP V2 path returns one result per submitted item. Pelagia records progress
after each completed batch. Oracle Builder does not currently publish a
separate progress message queue. On an unknown transport outcome, Pelagia may
repeat the same request with the same correlation IDs and pinned fingerprint;
evidence writes preserve the first stored result per run and ROI. A fingerprint mismatch
requires reselecting the intended artifact. Oversized or invalid requests must
be corrected before retrying.

`GET /roi-refinement/options` and `GET /curation/options` expose compatible
catalog models through Pelagia. PelagiaView does not call Oracle Builder.
Oracle outages fail learned inference without silently substituting an
identity model. Existing historical evidence remains readable.

Oracle Builder's durable V1 inference runs remain available for explicit
frozen-dataset batch operations. Pelagia's operational ROI jobs use V2 because
Pelagia owns and batches those inputs.
