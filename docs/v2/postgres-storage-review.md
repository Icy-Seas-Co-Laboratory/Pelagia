# Pelagia PostgreSQL storage review

December 18, 2026 · Pelagia on `100.64.0.22` · PostgreSQL 16

## Executive summary

Four tables account for **95.4% of Pelagia’s 8.70 TB of allocated PostgreSQL table space**. They are `processing_recipe_products`, `versioned_refined_rois`, `refinement_generation_inputs`, and `classification_evidence`. The largest opportunity is to store immutable ROI metadata and payload descriptors once, then keep the typed fields that Review needs to filter and sort. The audit found literal copies in live rows and traced the code that creates them.

Keep scientific identities, source bindings, generation and release history, human decisions, and the evidence required to interpret them. Stop retaining full-frame segmentation masks for new production checkpoints after making them optional for checkpoint reuse. Keep per-ROI masks. For inference results, extend the existing compact evidence format where it preserves all required historical information.

Reducing future writes, making allocated pages reusable in PostgreSQL, and returning space to the filesystem are separate outcomes. This review measures allocated bytes across all projects and identifies avoidable copies. It does not estimate how many bytes a production rewrite or SkerryKV GC would return.

## What is stored where

| Location | What it holds | Appropriate boundary |
| --- | --- | --- |
| PostgreSQL scientific records | Project and source identity, frame bindings, recipe versions, checkpoint and generation lineage, observation measurements, annotations and frozen releases | Keep durable identity, relationships, audit facts and indexed fields used by the application. |
| PostgreSQL descriptors and projections | Blob hash, codec, shape and dtype, plus Review and readiness projections | Keep one authoritative descriptor per scientific payload instance. Keep a typed projection when measured query performance warrants it. |
| PostgreSQL embedded payloads | Compressed Oracle result chunks, some Registry assets and evidence arrays, and numeric correction profiles | Small values can stay inline. Large immutable payloads can use a verified store with a versioned descriptor and an integrity check. |
| SkerryKV | Content-addressed source and derived arrays, including image and mask payloads | Keep required inputs and scientific products. Omit or expire reproducible intermediates only where reuse, preview and archival contracts support it. |
| External source, artifact, or export locations | Raw acquisition files, registered model artifacts, detached archives, and generated export files referenced by Pelagia | Preserve checksums and provenance. Document offline dependencies and apply the export or replica lifecycle independently of the scientific records. |

Sources [storage and archive design](../../PELAGIA_V2_IMPLEMENTATION.md#9-storage-archival-and-restoration), [inventory and payload rules](../../Pelagia/storage/project_archive_inventory.py), [Registry hot storage migration](../../Pelagia/storage/sql/migrations/0035_registry_assets_hot_storage.sql).

## Where the physical space is

At **11:12 a.m. Alaska time on December 18**, the Pelagia schema contained **124 logical tables**. Its total was **8,100.59 GiB (7.91 TiB)**, including **5,359.23 GiB of TOAST relations and their indexes** and **946.05 GiB of indexes on the main tables**. TOAST stores oversized PostgreSQL values, which include JSONB and compressed binary evidence. It is part of the allocated table footprint.

| Table | Total GiB | Heap GiB | TOAST GiB | Main indexes GiB | Approx. live rows |
| --- | ---: | ---: | ---: | ---: | ---: |
| `processing_recipe_products` | 4,889.21 | 821.31 | 3,630.34 | 437.33 | 1.71 billion |
| `versioned_refined_rois` | 1,738.89 | 249.77 | 1,100.40 | 388.65 | 425 million |
| `refinement_generation_inputs` | 607.00 | 541.19 | 0.00 | 65.67 | 426 million |
| `classification_evidence` | 490.96 | 63.90 | 412.24 | 14.80 | 34.2 million |
| `frames` | 110.50 | 17.13 | 90.08 | 3.29 | 14.0 million |
| `preset_ml_result_chunks` | 83.93 | 0.09 | 83.81 | 0.04 | 787,000 |
| `detection_candidate` | 72.43 | 65.56 | 0.00 | 6.85 | 26.5 million |
| `processing_recipe_checkpoints` | 37.21 | 11.45 | 23.13 | 2.63 | 5.99 million |

The larger four tables are the best starting point for reducing ongoing growth. The difference between total and the sum of the displayed components includes visibility/free-space maps and rounding. Row counts come from PostgreSQL statistics and can be stale. Source [live catalog method](#evidence-and-reproducibility).

## ROI metadata and payload descriptors are stored several times

### Recipe products

A checkpoint can publish a preprocessed frame, two segmentation masks, and image/mask pairs for many candidate and refined ROIs. Each product has a separate key and descriptor. The writer supplies the same geometry, measurements and provenance metadata to both planes. The observation projector explicitly checks that the image metadata equals the mask metadata.

On `.22`, **24 of 24 sampled image rows** had a matching mask row with identical metadata. Their image and mask payload references were distinct. The image-row metadata averaged **1,818 bytes** in this sample. This is a direct case for a **single immutable ROI-pair metadata record** with two plane descriptors. Preserve the logical product keys and reader contract so stored checkpoints, hashes, archives and retries remain interpretable. Use a versioned write path and support both representations on reads. Sources [product writer](../../Pelagia/services/processing_recipe_io.py), [observation projector](../../Pelagia/storage/recipe_observation_projection.py), [live samples](#evidence-and-reproducibility).

### Review observations and generation inputs

- In **256 of 256 sampled versioned observations**, the two JSON descriptor references agreed with the two typed payload references. In a separate **24-row** join, every observation’s ROI descriptor matched its source product descriptor exactly, and every bounding box matched. Keep typed geometry and the observation’s provenance. Store the authoritative descriptor once and hydrate it by ID or immutable reference, while retaining an efficient batched lookup for Review.
- In **256 of 256 sampled generation input rows**, both top-level payload references agreed with their JSON descriptors. The descriptor pair averaged **712 bytes** as extracted JSON. Preserve the lineage identity and the frozen input. The projector can create a lineage anchor per output and can use refined payloads as a fallback when the seed product is missing. A smaller reference format must preserve that distinction. Collapsing those rows by payload hash alone would change the interpretation of historical lineage.

The target is one source of truth for each descriptor and provenance record, with deliberate projections for frequently used predicates. Measure Review page latency, batched image and ML loading, replay digests and archive/restore fidelity before removing any old representation. Sources [generation schema](../../Pelagia/storage/sql/migrations/0043_refinement_generations.sql), [observation projector](../../Pelagia/storage/recipe_observation_projection.py), [Review image reader](../../Pelagia/api/routes/v2_observation_images.py), [live samples](#evidence-and-reproducibility).

## Full-frame masks belong in previews by default

Production checkpoints currently retain both `threshold_mask` and `augmented_mask`. The reuse loader requires both when it reconstructs a segmentation result. The refinement call itself receives the candidate ROIs and the preprocessed frame. It does not take either full-frame mask. Explorer can show the masks from the in-memory preview result.

Make these two full-frame products optional in new production checkpoints. Retain candidate and refined ROI masks, exact recipe settings and provenance, and any explicitly frozen or published mask artifacts. Preserve the preprocessed frame where exact reuse or frame expansion requires it. Verify preview regeneration and segmentation-prefix reuse with and without the old mask rows. A sample augmented mask on `.22` was 2,048 × 2,048 and referenced **8,858 bytes** of encoded payload. Full-frame mask omission primarily reduces **SkerryKV** payload writes, with a smaller PostgreSQL descriptor saving. The audit did not count all masks or measure their total unique payload bytes. Sources [product writer](../../Pelagia/services/processing_recipe_io.py), [checkpoint loader](../../Pelagia/services/recipe_stage_inputs.py), [refinement inputs](../../Pelagia/processing/memory_recipe.py), [preview worker](../../Pelagia/services/explorer_preview_worker.py).

## Inference evidence already has a compact format

Older classification rows carry queryable scalars together with large `probabilities`, `evidence_packet`, and complete `oracle_result` values. The 256 sampled legacy rows averaged **21,310 bytes for `oracle_result`** and **13,848 bytes for `probabilities`**. All 256 also carried a nested `class_probabilities` object in the raw result. The extracted nested object and the stored probabilities array have different structures, so byte-for-byte or semantic equivalence between them was not established.

A separate **128-row** sample of the compact claim path averaged **782 bytes for `oracle_result`** and **919 bytes for `probabilities`**. All sampled compact rows pointed to a result chunk. The writer keeps queryable fields in the evidence row and packs fuller typed output into a compressed chunk. The archive reader resolves a chunk by project, inference run and claim, checks its size and restores the full result. The separate **256-chunk** sample averaged **522 KB compressed** versus **1.33 MB raw**, and every sampled chunk belonged to a completed inference run. Completion alone is not a reason to expire a chunk. Portable evidence export still needs it.

Extend compact representations to eligible historical formats only after a lossless field-by-field and read-path comparison. A typed vector and shared model label catalog can avoid repeated class labels while preserving every probability required by downstream consumers. Move large raw chunks to content-addressed storage only with tested store availability, durable reference publication, and unchanged export and restore behavior. Sources [evidence writer](../../Pelagia/storage/preset_ml_evidence.py), [packed result restore](../../Pelagia/storage/preset_ml_result_spool.py), [compact evidence columns](../../Pelagia/storage/sql/migrations/0083_preset_ml_compact_evidence.sql), [live samples](#evidence-and-reproducibility).

## Indexes and cleanup need separate decisions

The submission dispatcher sweeps terminal reservations at startup and once per minute during idle operation. It also releases reservations when reconciliation makes a submission terminal and drains full batches on subsequent passes. Cancellation, planning failure, and terminal series transitions can release reservations for the affected submission directly.

The recipe completion product audit counts rows and product keys using the existing project/checkpoint index. For the separate projected-observation audit, a local test with 240,000 synthetic observations compared the generation lookup with a partial `(project_id, generation_id)` index restricted to `metadata->>'projection' = 'recipe-observation-projection.v1'`. Both scans matched 26,667 rows. The partial index avoided heap fetches and reduced shared buffer accesses from 24,244 to 27 and execution time from 42.8 ms to 1.0 ms in this run. The table had been vacuumed and the test used a constant projection predicate. Check prepared plans, freshly written rows, and index build cost before using this result to size a production change.

- **Review indexes.** The largest recipe product index uses `(project_id, checkpoint_id, product_key)`, occupies **211.72 GiB**, and had **22.7 million recorded scans**. The unique `(checkpoint_id, product_key)` index occupies **159.71 GiB** and enforces the product identity contract. Their similar names and columns do not establish redundancy. Three non-unique Review indexes on frame, aspect ratio and bounding box area totaled **95.42 GiB** and showed zero recorded scans at capture. Those filters have code paths. Exercise actual Overview, Review and Explorer queries, confirm the observation window for the counters, and compare plans before removing anything.
- **Foreign-key lookup cost.** The purge of `gak-sm23` was still in a single project transaction at inspection. The `processing_jobs` delete had been running more than 13 hours. The database was reading data, and a prior lock check showed no blocker. Several large referencing tables lack an unconditional index with their full foreign key in the leading keys, including `processing_submission_units(job_id)` and three job columns in `frame_processing_status`. This is a concrete risk for repeated probes. Some predicates may still use an existing partial or narrower index. Verify the actual plans and measure the write cost of the proposed indexes before the next representative purge.
- **Leases, status, and logs.** Operational traces have different value from source or release evidence. Bound expired sessions and routine diagnostics. Keep both essential job provenance and the facts required for retry. The code has a log pruning policy, so check deployed settings and observed reclamation before proposing a new policy.
- **Allocated space can outlast the rows that used it.** `model_artifacts` occupies about **723 MiB**, but its one visible row has **22.8 KB** of stored metadata. `worker_sessions` occupies about **315 MiB**, with roughly **370 KB** of metadata and capabilities across 1,181 visible rows. These discrepancies warrant checking relation history and free space before redesigning the data. A third lower-priority opportunity is frame corrections. In one 256-frame sample with a flat-field profile, there were 182 distinct serialized profile values when grouped by asset. Sharing exactly identical correction profiles could save bytes without merging different frame identities.
- **Physical reclamation.** An ordinary vacuum makes eligible space reusable inside PostgreSQL. Filesystem return depends on relation layout and maintenance choice. A rewrite of a multi-terabyte shared table needs ample workspace and operational planning. With **396 GB free** at the snapshot window and a purge transaction still open, treat a production rewrite as a separate decision. SkerryKV GC compacts objects already deleted from its catalog. Newly detached hashes need Pelagia’s reference checks across live projects, storage routes, and archives before SkerryKV deletes them.

Sources [Review query paths](../../Pelagia/storage/refinement_generations.py), [geometry index migration](../../Pelagia/storage/sql/migrations/0077_review_geometry_filter_indexes.sql), [purge implementation](../../Pelagia/storage/project_purge.py), [storage operations](storage-and-archives.md), [log retention defaults](../../Pelagia/default.config.toml), [live catalog method](#evidence-and-reproducibility).

## Recommended order

The [schema improvement and project detachment plan](postgres-schema-improvement-plan.md) develops the rollout, index replacement and long-term layout options.

| Order | Change | Acceptance evidence |
| --- | --- | --- |
| 1 | Make full-frame masks optional in new production checkpoints and stop emitting them by default. | New and old checkpoints resume refinement with identical observations and downstream evidence. Preview can generate the diagnostic masks. |
| 2 | Store recipe product pair metadata once and normalize immutable payload descriptors across products, Review and generation inputs. | Compare physical write volume per checkpoint and ROI, deterministic retry results, bulk image reads, Review filters and full archive round trips. Keep hot typed fields when measured query performance justifies them. |
| 3 | Compact legacy inference evidence and evaluate tiering for raw result chunks. | Preserve predictions, full probability precision where required, result fingerprints and portable export/restore. Confirm live UI and analysis reads after migration. |
| 4 | Measure queue/index changes and retention on a replay of the production workload. | Measure project purge and FK probe time, WAL, write rate, Review p95, and recovery of resumed jobs. Include coverage for partial and finalizing data. |
| 5 | Reclaim historical space through a separately sized migration or verified project detachment. | Compare post-commit database reuse, actual filesystem bytes returned and protected SkerryKV references. Rehearse restore before any destructive cutover. |

## Table-by-table review

**Keep** preserves a durable scientific, access, scheduling or integrity function. **Compact** retains the information with less duplication or a narrower operational representation. **Rebuildable** is derived state with a rebuild and availability requirement. **Expire** calls for a controlled lifecycle. **Tier** evaluates moving bulk bytes behind durable references. **Compatibility** requires a reader and dependency audit before retiring legacy storage.

Scope shows the presence of a direct `project_id` or a relationship-derived scope where identifiable. Sizes are snapshot allocations, including the table’s TOAST and indexes. A small or apparently empty table can still protect future work or existing history.

### Project identity, ingestion, and access

| Table | Allocated | Scope | Disposition and purpose |
| --- | ---: | --- | --- |
| `projects` | 64 KiB | Project root | **Keep**. Project identity, activation and project settings. Root for lifecycle and isolation. |
| `project_memberships` | 48 KiB | Project ID | **Keep**. Project membership and access role for each user. |
| `users` | 64 KiB | Deployment | **Keep**. Deployment identities, password hashes and account flags. Separate from project exports. |
| `user_sessions` | 32.4 MiB | Project or deployment | **Expire**. Authentication and session metadata. Apply bounded expiry and revoked-session cleanup. |
| `runs` | 12.2 MiB | Project ID | **Keep**. Acquisition identity, instrument and source location. Distinct from processing executions. |
| `raw_assets` | 24.9 MiB | Project ID | **Keep**. Source file identity, checksums, size and source metadata. Source bytes live at their recorded location. |
| `frames` | 110.50 GiB | Via parent | **Compact**. Frame identity and source, preprocessed and background descriptors, thumbnails and flat-field profiles. Keep binding and required source fidelity, reuse shared correction profiles where exact. |
| `project_asset_lifecycle` | 32 KiB | Project ID | **Keep**. Project state and revision that fence scientific writes. |
| `project_payload_stores` | 24 KiB | Project ID | **Keep**. Project-to-store routing and readiness. Preserve through storage migration. |
| `schema_migrations` | 72 KiB | Deployment | **Keep**. Deployment schema ledger and migration checksums. |

### Processing, segmentation, and Review observations

| Table | Allocated | Scope | Disposition and purpose |
| --- | ---: | --- | --- |
| `processing_presets` | 64 KiB | Project ID | **Keep**. Named preset and current revision pointer. |
| `processing_preset_revisions` | 96 KiB | Project ID | **Keep**. Frozen preset settings, schema version and configuration hash. |
| `project_preset_targets` | 48 KiB | Project ID | **Keep**. Current project preset assignment. |
| `project_preset_target_history` | 32 KiB | Project ID | **Keep**. Assignment history with actor and revision. |
| `processing_runs` | 23.3 MiB | Project ID | **Keep**. Versioned execution request and resolved configuration. |
| `processing_run_targets` | 3.5 MiB | Project ID | **Keep**. Frozen asset targets and source checksums for an execution. |
| `processing_recipe_checkpoints` | 37.21 GiB | Project ID | **Compact**. Durable per-work-unit or frame commit, input binding, policy, product count and results. Reduce repeated config/source context with immutable references. |
| `processing_recipe_products` | 4,889.21 GiB | Project ID | **Compact**. Checkpoint product identities, payload descriptors and per-plane metadata. Factor ROI-pair metadata and optional preview products. |
| `recipe_observation_projection_checkpoints` | 1.39 GiB | Project ID | **Keep**. Checkpoint-to-generation completion marker and expected observation count for safe replay and evidence coverage. |
| `refinement_generations` | 4.2 MiB | Project ID | **Keep**. Immutable generation identity, asset binding and fingerprint. |
| `refinement_generation_inputs` | 607.00 GiB | Project ID | **Compact**. Generation input or lineage anchor with frozen record and payload references. Preserve the identity and exact input binding, investigate shared descriptors. |
| `versioned_refined_rois` | 1,738.89 GiB | Project ID | **Compact**. Canonical Review observation identity, lineage, typed geometry/measurements, payload accessors and copied recipe descriptors. Retain identity and hot filter columns. |
| `refinement_run_results` | 2.1 MiB | Project ID | **Keep**. Processing run, target asset and generation binding. |
| `preferred_refinement_revisions` | 2.1 MiB | Project ID | **Keep**. Immutable history of which generation was promoted for each asset. |
| `detection_candidate` | 72.43 GiB | Via parent | **Compatibility**. Legacy frame-segment candidate rows with geometry, measurements and ROI/mask descriptors. Check readers and generation dependencies before any migration. |
| `detections_refined` | 14.57 GiB | Via parent | **Compatibility**. Legacy refined detections and linked ROI/mask descriptors. Review and evidence compatibility paths can still depend on these. |
| `recipe_analysis_reuse_index` | 13.6 MiB | Project ID | **Rebuildable**. Fingerprinted producer and stage lookup. Depends on immutable published products and compatible settings. |
| `recipe_analysis_reuse_consumers` | 2.2 MiB | Project ID | **Keep**. Binds consuming execution to the exact reused producer, generation and evidence. |
| `roi_continuity_runs` | 1.0 MiB | Project ID | **Keep**. Continuity algorithm, run parameters and source binding. |
| `roi_continuity_assemblies` | 2.41 GiB | Via parent | **Compact**. Track or assembly identities and metadata. Keep identity, assess repeated feature/context fields. |
| `roi_continuity_links` | 1.31 GiB | Via parent | **Compact**. Scored links, decisions and features between refined observations. Keep links that support published analyses. |

### Jobs, queues, and operational state

| Table | Allocated | Scope | Disposition and purpose |
| --- | ---: | --- | --- |
| `processing_jobs` | 4.64 GiB | Project ID | **Compact**. Queue identity, payload, lease/control, result/progress and diagnostics. Keep active state and durable provenance, bound bulky terminal detail. |
| `job_events` | 3.45 GiB | Via parent | **Expire**. Append-only job transitions and emitted details. Preserve material events and bound routine history. |
| `logs` | 6.38 GiB | Project or deployment | **Expire**. Operational diagnostics with event context. Bound retention according to severity and debugging need. |
| `worker_sessions` | 314.9 MiB | Deployment | **Expire**. Worker capabilities, heartbeat, lease and stop state. Retain current sessions and useful recent diagnostics. |
| `processing_job_dispatches` | 32 KiB | Project ID | **Keep**. Idempotent dispatch outbox and generated child job bindings. Reclaim terminal detail only after retry and dependency checks. |
| `processing_job_dependencies` | 16 KiB | Via parent | **Keep**. Dependencies that gate job claims. Prune only with the parent job lifecycle. |
| `processing_submissions` | 78.5 MiB | Project ID | **Compact**. User request, idempotency digest, planning, claim and result state. Keep the accepted request and essential outcome. |
| `processing_submission_units` | 14.00 GiB | Project ID | **Compact**. Submission-stage/unit/job ownership and release state. Review indexes and lifecycle of released allocation history. |
| `processing_submission_jobs` | 6.2 MiB | Via parent | **Keep**. Submission-to-job and step membership. Retain lineage or replace with a verified terminal summary. |
| `processing_population_assets` | 30.8 MiB | Project ID | **Keep**. Frozen source population and child execution outcomes. Needed to audit the cohort. |
| `processing_series` | 32 KiB | Project ID | **Keep**. Orchestration series policy, selection and preset snapshot. |
| `processing_series_steps` | 32 KiB | Via parent | **Keep**. Series step filters, state and planning cursor. |
| `processing_work_units` | 32 KiB | Via parent | **Keep**. Series unit-to-step/job binding needed for resume and coverage. |
| `job_claim_project_turns` | 72 KiB | Project ID | **Rebuildable**. Per-project fairness cursor for general work. |
| `job_claim_user_turns` | 176 KiB | Project ID | **Rebuildable**. Per-submitter fairness cursor for general work. |
| `job_claim_ml_project_turns` | 2.0 MiB | Project ID | **Rebuildable**. Per-project fairness cursor for ML work. |
| `job_claim_ml_user_turns` | 2.2 MiB | Project ID | **Rebuildable**. Per-submitter fairness cursor for ML work. |
| `frame_processing_status` | 11.51 GiB | Project ID | **Rebuildable**. Frame readiness and counts projected from durable scientific artifacts and jobs. Benchmark narrower indexes or a rebuild policy. |
| `project_processing_status_snapshots` | 1.9 MiB | Project ID | **Rebuildable**. Cached project status summaries for the UI. Bound age and preserve last valid generation only as needed. |
| `object_gc_candidates` | 2.46 GiB | Store-wide | **Keep**. Potentially detached content hashes awaiting authoritative reference checks. Clear resolved entries through a verified consumer. |

### Model evidence, inference, and labels

| Table | Allocated | Scope | Disposition and purpose |
| --- | ---: | --- | --- |
| `model_artifacts` | 722.5 MiB | Project ID | **Compact**. Pinned Oracle artifact identity, fingerprint, version and metadata. Keep catalog/provenance and inspect large metadata fields before moving them. |
| `models` | 32 KiB | Project ID | **Compatibility**. Legacy model catalog with labels and external artifact location. |
| `model_class_mappings` | 80 KiB | Via parent | **Keep**. Artifact class index to Oracle/project label mapping. Reuse immutable class catalog for typed vectors. |
| `classification_labels` | 104 KiB | Project ID | **Keep**. Project label hierarchy and stable concept mapping. |
| `classification_results` | 32 KiB | Via parent | **Compatibility**. Legacy per-candidate classification scores and embeddings. Preserve dependent annotations and exports until verified migration. |
| `classification_evidence` | 490.96 GiB | Project ID | **Compact**. Versioned predictions, scalar filters, probability/evidence JSON and Oracle result or chunk pointer. Prioritize lossless legacy compaction. |
| `classification_evidence_neighbors` | 16 KiB | Via parent | **Compact**. Ranked exemplar evidence and scores. Preserve source identity when packing neighbors. |
| `clustering_evidence` | 40 KiB | Project ID | **Compact**. Cluster decision, similarity, evidence output and embedding reference. Keep lineage, narrow duplicate envelopes. |
| `embedding_evidence` | 32 KiB | Project ID | **Compact**. Embedding provenance, dimensions, payload hash/reference and Oracle output. Keep the reusable vector and remove copies only after reader checks. |
| `classification_inference_runs` | 24.5 MiB | Project ID | **Keep**. Model, input selection, fingerprint, result contract and inference status. |
| `classification_inference_batches` | 13.7 MiB | Project ID | **Keep**. Request/batch correlation, ordering, state and retry evidence. |
| `classification_inference_batch_items` | 6.34 GiB | Project ID | **Compact**. Item-level input digest, target identity, result and completion ledger. Retain exact evidence binding, compact terminal detail. |
| `preset_ml_handoffs` | 39.8 MiB | Project ID | **Keep**. Producer/consumer binding, pinned target and coverage totals. |
| `preset_ml_handoff_requests` | 1.8 MiB | Project ID | **Keep**. Request provenance and cancellation linkage for reused ML handoffs. |
| `preset_ml_handoff_units` | 593.7 MiB | Project ID | **Compact**. Checkpoint work units, claim state, outcome and coverage. Keep zero-output and retry proof. |
| `preset_ml_result_chunks` | 83.93 GiB | Project ID | **Tier**. Compressed typed Oracle result payloads used to restore full evidence in portable snapshots. Move only with verified durable references. |

### Human review, scientific selection, and release

| Table | Allocated | Scope | Disposition and purpose |
| --- | ---: | --- | --- |
| `roi_label_annotations` | 56 KiB | Project ID | **Keep**. Human label assertions and revision lineage, with optional model suggestion provenance. |
| `roi_annotation_reviews` | 24 KiB | Via parent | **Keep**. Review decisions and notes tied to annotation identities. |
| `observation_review_assertions` | 32 KiB | Project ID | **Keep**. Observation review history and current assertion. |
| `observation_tag_assertions` | 40 KiB | Project ID | **Keep**. Observation tag history, current state and operation attribution. |
| `review_collections` | 80 KiB | Project ID | **Keep**. Named Review collections and membership revision. |
| `review_collection_members` | 32 KiB | Project ID | **Keep**. Observation membership and ordering. |
| `project_vocabulary_revisions` | 40 KiB | Project ID | **Keep**. Versioned scientific vocabulary manifest and publication state. |
| `vocabulary_concepts` | 48 KiB | Project ID | **Keep**. Stable concepts and hierarchy within a vocabulary revision. |
| `scientific_selections` | 40 KiB | Project ID | **Keep**. Frozen selection intent, scope digest, count and provenance. |
| `scientific_selection_observations` | 40 KiB | Project ID | **Compact**. Ordered frozen membership and annotation/review/tag snapshots. Preserve historical interpretation through immutable references or lossless packaging. |
| `scientific_selection_observation_history` | 32 KiB | Project ID | **Compact**. Versioned record snapshots necessary to reconstruct past selection context. |
| `scientific_selection_source_extension_records` | 24 KiB | Project ID | **Keep**. Frozen selection binding to imported extension record digests. |
| `scientific_selection_source_payloads` | 24 KiB | Project ID | **Keep**. Frozen selection binding to imported payload hashes. |
| `scientific_selection_freeze_requests` | 24 KiB | Project ID | **Compact**. Freeze request, idempotency, job and progress. Bound terminal operational detail. |
| `selection_operations` | 32 KiB | Project ID | **Keep**. Auditable action, target selection, retry and completion state. |
| `selection_operation_results` | 16 KiB | Via parent | **Compact**. Per-member operation outcome and detail. Keep conflicts and the ability to audit or resume. |
| `project_finalizations` | 48 KiB | Project ID | **Keep**. Release/finalization identity, manifest, lifecycle revision and coverage. |
| `project_finalization_observations` | 48 KiB | Project ID | **Compact**. Frozen release observation and annotation snapshots. Preserve exact published state. |
| `project_finalization_evidence` | 24 KiB | Project ID | **Compact**. Frozen release evidence and inference links. Dedup only by immutable snapshot identity. |
| `project_analysis_products` | 40 KiB | Project ID | **Keep**. Scientific analysis product manifest and lifecycle tied to a finalization. |
| `project_analysis_artifact_batches` | 32 KiB | Project ID | **Tier**. Indexed descriptors and hashes for analysis payload batches, with payloads in the configured store. |
| `project_analysis_points` | 24 KiB | Project ID | **Compact**. Query-ready analysis coordinates and cluster attributes. Keep searchable access or verify a compact equivalent. |
| `explorer_experiments` | 32 KiB | Project ID | **Keep**. Saved experiment identity and active revision. |
| `explorer_experiment_revisions` | 72 KiB | Project ID | **Keep**. Versioned experiment definition, view state and provenance. |
| `export_artifacts` | 48 KiB | Project ID | **Expire**. Export request, manifest, integrity, expiry and filesystem location. Expire generated files independently of scientific inputs. |

### Registry and interchange

| Table | Allocated | Scope | Disposition and purpose |
| --- | ---: | --- | --- |
| `registry_workspaces` | 96 KiB | Project ID | **Keep**. Workspace/dataset revision identity and contract metadata. |
| `registry_assets` | 19.0 MiB | Via parent | **Tier**. Asset identity and provenance with inline legacy payload or external/store reference. Prefer one authoritative byte location. |
| `registry_items` | 50.4 MiB | Via parent | **Keep**. Dataset item order, source key, weight, assets and coordinate metadata. |
| `registry_labels` | 200 KiB | Via parent | **Keep**. Workspace label hierarchy and class index. |
| `registry_annotations` | 25.9 MiB | Via parent | **Keep**. Versioned workspace annotation and current-state lineage. |
| `registry_descriptor_annotations` | 48 KiB | Via parent | **Keep**. Versioned descriptor assignments with actor and lineage. |
| `registry_descriptors` | 48 KiB | Via parent | **Keep**. Workspace descriptor definitions and hierarchy. |
| `registry_mask_annotations` | 24 KiB | Via parent | **Keep**. Mask asset references, provenance and reviewable revision history. |
| `registry_reviews` | 32 KiB | Via parent | **Keep**. Review decisions tied to workspace annotations. |
| `registry_dataset_events` | 32 KiB | Via parent | **Keep**. Auditable dataset-revision events. |
| `registry_contract_records` | 104 KiB | Via parent | **Compact**. Portable contract extension records. Keep unknown extension semantics and avoid duplicate serialization when lossless. |
| `registry_inference_runs` | 16 KiB | Via parent | **Keep**. Workspace inference identity, fingerprint and input contract. |
| `registry_model_evidence` | 24 KiB | Via parent | **Compact**. Workspace item prediction and links to logits, embeddings or other arrays. |
| `registry_evidence_arrays` | 24 KiB | Via parent | **Tier**. Numeric payloads can be inline with hash, shape and type. Move large arrays only through verified content-addressed references. |
| `roi_interchange_imports` | 40 KiB | Project ID | **Keep**. Import source identity, integrity, request and outcome. |
| `roi_interchange_generations` | 32 KiB | Project ID | **Keep**. Imported generation identity, source contract and manifest. |
| `roi_interchange_items` | 32 KiB | Project ID | **Keep**. Imported item and asset IDs mapped to Pelagia observations. |
| `roi_interchange_extension_records` | 24 KiB | Project ID | **Compact**. Retained source extensions for fidelity and round trips. |
| `roi_interchange_payloads` | 24 KiB | Project ID | **Tier**. Import-side payload descriptors and content hashes. Check shared references before cleanup. |
| `roi_interchange_exports` | 40 KiB | Project ID | **Expire**. Export request, target selection, artifact status and filesystem reference. Apply artifact lifecycle separately from audit record. |

### Telemetry, timelines, archives, and storage migration

| Table | Allocated | Scope | Disposition and purpose |
| --- | ---: | --- | --- |
| `telemetry_parameters` | 32 KiB | Project ID | **Keep**. Scientific parameter meaning and canonical unit. |
| `telemetry_sensors` | 32 KiB | Project ID | **Keep**. Sensor identity and instrument metadata. |
| `telemetry_sources` | 48 KiB | Project ID | **Keep**. Source, parser version, observation coverage and source payload identity. |
| `telemetry_streams` | 104 KiB | Project ID | **Keep**. Project/run source and sensor binding, sampling, interpolation and QC configuration. |
| `telemetry_observations` | 64 KiB | Via parent | **Keep**. Timestamped value/QC facts, physically partitioned. Evaluate compression only with exact numerical and time fidelity. |
| `timeline_event_types` | 32 KiB | Project ID | **Keep**. Project vocabulary for timed events. |
| `timeline_events` | 64 KiB | Project ID | **Keep**. Time intervals, source, event value and actor. |
| `project_archives` | 24 KiB | Project ID | **Keep**. Archive registration identity and catalog hash. |
| `project_archive_locations` | 32 KiB | Via parent | **Keep**. Archive replica locator, integrity and availability. |
| `project_payload_migration` | 16 KiB | Deployment | **Keep**. Migration operation gate and verified completion state. Retire only when the migration contract allows. |
| `project_payload_migration_objects` | 32 KiB | Migration | **Expire**. Per-object verification, ordering and release state for a migration. Bound after verified completion. |
| `project_payload_migration_refs` | 16 KiB | Migration + project | **Expire**. Migration inventory of project-object bindings. Protect until migration and reference-check obligations are complete. |


## Evidence and reproducibility

**Live catalog.** The main allocation snapshot was taken on December 18 at 11:12 a.m. Alaska time, with PostgreSQL 16.15. The database reported `8,697,997,892,631` bytes. The 124 logical tables in the `pelagia` schema accounted for `8,697,940,508,672` bytes. The latter excludes WAL, SkerryKV, and source or export files. The size extraction used `pg_total_relation_size`, `pg_relation_size`, `pg_indexes_size`, and `pg_class.reltoastrelid`. Physical partitions were summed under their logical root once using `pg_partition_root`. The largest-table live row estimates came from `pg_stat_user_tables.n_live_tup`. They are not exact counts. Index use comes from `pg_stat_user_indexes.idx_scan`. The catalog did not establish a counter observation window.

**Content and overlap samples.** Read-only, time-bounded block samples on the live database used fixed seeds, with 24–512 rows per query. The review compared checkpoint/product pairs, joined observation-to-product IDs, compared JSON and typed payload references, and measured JSON or bytea column lengths. The compact evidence cohort used up to 128 claim-backed rows from `skq202307s`. The raw chunks sample included 256 rows and used source run state from the inference run table. These are examples of storage patterns, with block-local correlation and possible overrepresentation of specific jobs or formats. They do not establish project-wide duplication rates, exact reclaimable bytes, or that a zero counter means a table is obsolete.

| Evidence | Population sampled | Check |
| --- | --- | --- |
| Recipe pair metadata | 24 sampled ROI image rows, joined by project/checkpoint and paired mask key | 24 matches with equal metadata, 0 with equal blob references |
| Observation copies | 256 versioned observations, plus 24 separate observation-to-product joins | 256 matching pairs of typed/embedded references, 24 equal ROI descriptors and bounding boxes |
| Generation inputs | 256 sampled records | 256 matching pairs of typed/embedded references |
| Legacy evidence | 256 sampled non-claim rows | 256 raw results carried a nested class probability object. Equality to the separately stored probability array was not established. |
| Compact evidence | 128 claim-backed rows | 128 raw archive pointers. The sample had much smaller inline JSON. |
| Compressed evidence | 256 chunk rows | All sampled chunks linked to a complete inference run. Mean raw and encoded sizes were 1.33 MB and 522 KB. |
| Frame storage | 256 sampled frames | 256 equal current and legacy source references. Metadata, preprocessed metadata and flat-field profile averaged 1,808, 2,321 and 7,488 stored column bytes respectively. |
| Flat-field profiles | Separate sample of 256 frames with a profile | 182 distinct asset/profile combinations across 27 assets, compared by digest of the serialized stored profile. |

**Implementation reviewed.** The live API image was `pelagia/backend:status-evidence-20261218-api`. Definitions and read/write paths were reviewed in the shared Pelagia checkout at base commit `d300d45` with existing workspace edits. Where code and measurements address different versions, the live catalog and row samples govern deployed allocations and observed duplication. [Project retention specification](../../PELAGIA_V2_IMPLEMENTATION.md#9-storage-archival-and-restoration), [schema migrations](../../Pelagia/storage/sql/migrations), [purge and archive inventory](../../Pelagia/storage/project_archive_inventory.py).

PostgreSQL was serving a live deployment and a purge was still open. The review did not run blocking full-table scans, perform a production rewrite, or delete payloads. Exact project-level ownership of the physical pages, unique SkerryKV payload bytes, and potential post-migration savings require separate measurement.
