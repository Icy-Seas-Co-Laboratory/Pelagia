# Pelagia PostgreSQL column catalog

December 21, 2026 · production example `100.64.0.22` · PostgreSQL 16.15 · checkout `fad6190`

This catalog covers **130 logical tables and 1,520 deployed columns**. [The review summary](postgres-column-review.md) explains the recommendations and the backfill checks. Physical partitions appear under their logical parent.

Each table lists its purpose, estimated live rows, allocated size, representative runtime callers, and outgoing constraints. Each column lists the production type, nullability/default, use, a decision, and an example. The production schema can carry indexes in addition to the constraints listed. **Keep** preserves an active contract. **Compact**, **Tier candidate**, **Keep projection**, **Expire**, and **Retire after migration** identify different review paths. Decisions are review proposals.

Examples shown for populated tables come from bounded production reads. The sample column can use a different row for each field. The row excerpt below each populated table shows related fields from one actual row, with the same redactions. UUID placeholders are stable within this capture. Hashes, free text, credential material, paths, and binary contents are represented by shape or size. JSON objects and arrays are abbreviated. **Illustrative** values for empty tables are sketches based on SQL defaults/types or application contracts. Treat them as examples of shape only. `NULL` includes JSON null in this capture.

Links in a column’s **Use and evidence** cell point to representative SQL statements with an explicit column mention. Dynamic SQL, wildcard selects, COPY paths and application adapters can carry additional references. Where the cell lacks a direct link, the use is a catalog/contract interpretation and needs an explicit reader check before modifying the field.

## Table index

### Project identity, ingestion, and access

- [`projects`](#projects) · Keep
- [`project_memberships`](#project_memberships) · Keep
- [`users`](#users) · Keep
- [`user_sessions`](#user_sessions) · Expire
- [`runs`](#runs) · Keep
- [`raw_assets`](#raw_assets) · Keep
- [`frames`](#frames) · Compact
- [`project_asset_lifecycle`](#project_asset_lifecycle) · Keep
- [`project_payload_stores`](#project_payload_stores) · Keep
- [`schema_migrations`](#schema_migrations) · Keep

### Processing, segmentation, and Review observations

- [`processing_presets`](#processing_presets) · Keep
- [`processing_preset_revisions`](#processing_preset_revisions) · Keep
- [`project_preset_targets`](#project_preset_targets) · Keep
- [`project_preset_target_history`](#project_preset_target_history) · Keep
- [`processing_runs`](#processing_runs) · Keep
- [`processing_run_targets`](#processing_run_targets) · Keep
- [`processing_recipe_checkpoints`](#processing_recipe_checkpoints) · Compact
- [`processing_recipe_products`](#processing_recipe_products) · Compact
- [`recipe_observation_projection_checkpoints`](#recipe_observation_projection_checkpoints) · Keep
- [`refinement_generations`](#refinement_generations) · Keep
- [`refinement_generation_inputs`](#refinement_generation_inputs) · Compact
- [`versioned_refined_rois`](#versioned_refined_rois) · Compact
- [`refinement_run_results`](#refinement_run_results) · Keep
- [`preferred_refinement_revisions`](#preferred_refinement_revisions) · Keep
- [`detection_candidate`](#detection_candidate) · Compatibility
- [`detections_refined`](#detections_refined) · Compatibility
- [`recipe_analysis_reuse_index`](#recipe_analysis_reuse_index) · Rebuildable
- [`recipe_analysis_reuse_consumers`](#recipe_analysis_reuse_consumers) · Keep
- [`roi_continuity_runs`](#roi_continuity_runs) · Keep
- [`roi_continuity_assemblies`](#roi_continuity_assemblies) · Compact
- [`roi_continuity_links`](#roi_continuity_links) · Compact
- [`processing_recipe_product_pairs`](#processing_recipe_product_pairs) · Keep

### Jobs, queues, and operational state

- [`processing_jobs`](#processing_jobs) · Compact
- [`job_events`](#job_events) · Expire
- [`logs`](#logs) · Expire
- [`worker_sessions`](#worker_sessions) · Expire
- [`processing_job_dispatches`](#processing_job_dispatches) · Keep
- [`processing_job_dependencies`](#processing_job_dependencies) · Keep
- [`processing_submissions`](#processing_submissions) · Compact
- [`processing_submission_units`](#processing_submission_units) · Compact
- [`processing_submission_jobs`](#processing_submission_jobs) · Keep
- [`processing_population_assets`](#processing_population_assets) · Keep
- [`processing_series`](#processing_series) · Keep
- [`processing_series_steps`](#processing_series_steps) · Keep
- [`processing_work_units`](#processing_work_units) · Keep
- [`job_claim_project_turns`](#job_claim_project_turns) · Rebuildable
- [`job_claim_user_turns`](#job_claim_user_turns) · Rebuildable
- [`job_claim_ml_project_turns`](#job_claim_ml_project_turns) · Rebuildable
- [`job_claim_ml_user_turns`](#job_claim_ml_user_turns) · Rebuildable
- [`frame_processing_status`](#frame_processing_status) · Rebuildable
- [`project_processing_status_snapshots`](#project_processing_status_snapshots) · Rebuildable
- [`object_gc_candidates`](#object_gc_candidates) · Keep

### Model evidence, inference, and labels

- [`model_artifacts`](#model_artifacts) · Compact
- [`models`](#models) · Compatibility
- [`model_class_mappings`](#model_class_mappings) · Keep
- [`classification_labels`](#classification_labels) · Keep
- [`classification_results`](#classification_results) · Compatibility
- [`classification_evidence`](#classification_evidence) · Compact
- [`classification_evidence_neighbors`](#classification_evidence_neighbors) · Compact
- [`clustering_evidence`](#clustering_evidence) · Compact
- [`embedding_evidence`](#embedding_evidence) · Compact
- [`classification_inference_runs`](#classification_inference_runs) · Keep
- [`classification_inference_batches`](#classification_inference_batches) · Keep
- [`classification_inference_batch_items`](#classification_inference_batch_items) · Compact
- [`preset_ml_handoffs`](#preset_ml_handoffs) · Keep
- [`preset_ml_handoff_requests`](#preset_ml_handoff_requests) · Keep
- [`preset_ml_handoff_units`](#preset_ml_handoff_units) · Compact
- [`preset_ml_result_chunks`](#preset_ml_result_chunks) · Tier
- [`preset_ml_historical_result_archives`](#preset_ml_historical_result_archives) · Tier
- [`preset_ml_historical_result_archive_members`](#preset_ml_historical_result_archive_members) · Keep

### Human review, scientific selection, and release

- [`roi_label_annotations`](#roi_label_annotations) · Keep
- [`roi_annotation_reviews`](#roi_annotation_reviews) · Keep
- [`observation_review_assertions`](#observation_review_assertions) · Keep
- [`observation_tag_assertions`](#observation_tag_assertions) · Keep
- [`review_collections`](#review_collections) · Keep
- [`review_collection_members`](#review_collection_members) · Keep
- [`project_vocabulary_revisions`](#project_vocabulary_revisions) · Keep
- [`vocabulary_concepts`](#vocabulary_concepts) · Keep
- [`scientific_selections`](#scientific_selections) · Keep
- [`scientific_selection_observations`](#scientific_selection_observations) · Compact
- [`scientific_selection_observation_history`](#scientific_selection_observation_history) · Compact
- [`scientific_selection_source_extension_records`](#scientific_selection_source_extension_records) · Keep
- [`scientific_selection_source_payloads`](#scientific_selection_source_payloads) · Keep
- [`scientific_selection_freeze_requests`](#scientific_selection_freeze_requests) · Compact
- [`selection_operations`](#selection_operations) · Keep
- [`selection_operation_results`](#selection_operation_results) · Compact
- [`project_finalizations`](#project_finalizations) · Keep
- [`project_finalization_observations`](#project_finalization_observations) · Compact
- [`project_finalization_evidence`](#project_finalization_evidence) · Compact
- [`project_analysis_products`](#project_analysis_products) · Keep
- [`project_analysis_artifact_batches`](#project_analysis_artifact_batches) · Tier
- [`project_analysis_points`](#project_analysis_points) · Compact
- [`explorer_experiments`](#explorer_experiments) · Keep
- [`explorer_experiment_revisions`](#explorer_experiment_revisions) · Keep
- [`export_artifacts`](#export_artifacts) · Expire

### Registry and interchange

- [`registry_workspaces`](#registry_workspaces) · Keep
- [`registry_assets`](#registry_assets) · Tier
- [`registry_items`](#registry_items) · Keep
- [`registry_labels`](#registry_labels) · Keep
- [`registry_annotations`](#registry_annotations) · Keep
- [`registry_descriptor_annotations`](#registry_descriptor_annotations) · Keep
- [`registry_descriptors`](#registry_descriptors) · Keep
- [`registry_mask_annotations`](#registry_mask_annotations) · Keep
- [`registry_reviews`](#registry_reviews) · Keep
- [`registry_dataset_events`](#registry_dataset_events) · Keep
- [`registry_contract_records`](#registry_contract_records) · Compact
- [`registry_inference_runs`](#registry_inference_runs) · Keep
- [`registry_model_evidence`](#registry_model_evidence) · Compact
- [`registry_evidence_arrays`](#registry_evidence_arrays) · Tier
- [`roi_interchange_imports`](#roi_interchange_imports) · Keep
- [`roi_interchange_generations`](#roi_interchange_generations) · Keep
- [`roi_interchange_items`](#roi_interchange_items) · Keep
- [`roi_interchange_extension_records`](#roi_interchange_extension_records) · Compact
- [`roi_interchange_payloads`](#roi_interchange_payloads) · Tier
- [`roi_interchange_exports`](#roi_interchange_exports) · Expire

### Telemetry, timelines, archives, and storage migration

- [`telemetry_parameters`](#telemetry_parameters) · Keep
- [`telemetry_sensors`](#telemetry_sensors) · Keep
- [`telemetry_sources`](#telemetry_sources) · Keep
- [`telemetry_streams`](#telemetry_streams) · Keep
- [`telemetry_observations`](#telemetry_observations) · Keep
- [`timeline_event_types`](#timeline_event_types) · Keep
- [`timeline_events`](#timeline_events) · Keep
- [`project_archives`](#project_archives) · Keep
- [`project_archive_locations`](#project_archive_locations) · Keep
- [`project_payload_migration`](#project_payload_migration) · Keep
- [`project_payload_migration_objects`](#project_payload_migration_objects) · Expire
- [`project_payload_migration_refs`](#project_payload_migration_refs) · Expire
- [`project_archive_fences`](#project_archive_fences) · Keep
- [`project_archive_restore_receipts`](#project_archive_restore_receipts) · Keep
- [`project_removal_operations`](#project_removal_operations) · Keep

## Project identity, ingestion, and access detail

### projects

Project identity, activation and project settings. Root for lifecycle and isolation.

**Decision** Keep. **Allocated** 64.00 KiB. **Estimated live rows** 3. **Redacted rows** 4 distinct examples from bounded probes.

**Schema and runtime** [schema.sql](../../Pelagia/storage/sql/schema.sql#L87) · [Read · _owner_can_read](../../Pelagia/workers/stages/selection_freeze.py#L15) · [Write · _ensure_default_project](../../Pelagia/storage/postgres.py#L857)

**Primary key** `(id)`

**Referenced by** [`classification_evidence`](#classification_evidence), [`classification_inference_batch_items`](#classification_inference_batch_items), [`classification_inference_batches`](#classification_inference_batches), [`classification_inference_runs`](#classification_inference_runs), [`classification_labels`](#classification_labels), [`clustering_evidence`](#clustering_evidence), [`embedding_evidence`](#embedding_evidence), [`explorer_experiments`](#explorer_experiments), [`export_artifacts`](#export_artifacts), [`frame_processing_status`](#frame_processing_status), [`job_claim_ml_project_turns`](#job_claim_ml_project_turns), [`job_claim_project_turns`](#job_claim_project_turns), [`logs`](#logs), [`model_artifacts`](#model_artifacts), [`models`](#models), [`observation_review_assertions`](#observation_review_assertions), [`observation_tag_assertions`](#observation_tag_assertions), [`preset_ml_handoff_requests`](#preset_ml_handoff_requests), [`preset_ml_handoff_units`](#preset_ml_handoff_units), [`preset_ml_handoffs`](#preset_ml_handoffs), [`preset_ml_historical_result_archive_members`](#preset_ml_historical_result_archive_members), [`preset_ml_historical_result_archives`](#preset_ml_historical_result_archives), [`preset_ml_result_chunks`](#preset_ml_result_chunks), [`processing_job_dispatches`](#processing_job_dispatches), [`processing_jobs`](#processing_jobs), [`processing_population_assets`](#processing_population_assets), [`processing_presets`](#processing_presets), [`processing_recipe_checkpoints`](#processing_recipe_checkpoints), [`processing_recipe_product_pairs`](#processing_recipe_product_pairs), [`processing_recipe_products`](#processing_recipe_products), [`processing_runs`](#processing_runs), [`processing_series`](#processing_series), [`processing_submission_units`](#processing_submission_units), [`processing_submissions`](#processing_submissions), [`project_archive_fences`](#project_archive_fences), [`project_archive_restore_receipts`](#project_archive_restore_receipts), [`project_archives`](#project_archives), [`project_asset_lifecycle`](#project_asset_lifecycle), [`project_finalizations`](#project_finalizations), [`project_memberships`](#project_memberships), [`project_payload_stores`](#project_payload_stores), [`project_preset_target_history`](#project_preset_target_history), [`project_preset_targets`](#project_preset_targets), [`project_processing_status_snapshots`](#project_processing_status_snapshots), [`project_vocabulary_revisions`](#project_vocabulary_revisions), [`raw_assets`](#raw_assets), [`recipe_analysis_reuse_consumers`](#recipe_analysis_reuse_consumers), [`recipe_analysis_reuse_index`](#recipe_analysis_reuse_index), [`refinement_generations`](#refinement_generations), [`registry_workspaces`](#registry_workspaces), [`review_collections`](#review_collections), [`roi_continuity_runs`](#roi_continuity_runs), [`roi_interchange_exports`](#roi_interchange_exports), [`roi_interchange_extension_records`](#roi_interchange_extension_records), [`roi_interchange_generations`](#roi_interchange_generations), [`roi_interchange_imports`](#roi_interchange_imports), [`roi_interchange_items`](#roi_interchange_items), [`roi_interchange_payloads`](#roi_interchange_payloads), [`roi_label_annotations`](#roi_label_annotations), [`runs`](#runs), [`scientific_selection_freeze_requests`](#scientific_selection_freeze_requests), [`scientific_selection_observations`](#scientific_selection_observations), [`scientific_selections`](#scientific_selections), [`selection_operations`](#selection_operations), [`telemetry_parameters`](#telemetry_parameters), [`telemetry_sensors`](#telemetry_sensors), [`telemetry_sources`](#telemetry_sources), [`timeline_event_types`](#timeline_event_types), [`user_sessions`](#user_sessions), [`vocabulary_concepts`](#vocabulary_concepts).

<details>
<summary>PostgreSQL constraints</summary>

- `PRIMARY KEY (id)`
- `UNIQUE (project_key)`

</details>

| Column | Production type and default | Use and evidence | Decision | Production example |
| --- | --- | --- | --- | --- |
| `id` | `uuid` · required · `gen_random_uuid()` | Stable identity of this row, used for API references, relationships or idempotent writes. [read](../../Pelagia/workers/stages/selection_freeze.py#L15) · [write](../../Pelagia/storage/postgres.py#L857) | Keep | `<uuid 291>` |
| `project_key` | `text` · required | Lookup/deduplication key for project within the owning scope. [read](../../Pelagia/storage/project_search.py#L54) · [write](../../Pelagia/storage/postgres.py#L857) | Keep | `<text 10 chars>` |
| `project_name` | `text` · required | Human-readable project title used in authorized project listings. [read](../../Pelagia/storage/project_search.py#L54) · [write](../../Pelagia/storage/postgres.py#L857) | Keep | `<text 11 chars>` |
| `description` | `text` · nullable | Free-form human-readable description of the entity or field. [write](../../Pelagia/storage/postgres.py#L857) | Keep | NULL in sample |
| `kvstore_root_path` | `text` · nullable | Legacy project storage root used for resolving existing payload layouts. [write](../../Pelagia/storage/postgres.py#L1169) | Keep | NULL in sample |
| `is_active` | `boolean` · required · `true` | Is active flag in the owning workflow. See table constraints and callers for transitions. [read](../../Pelagia/workers/stages/selection_freeze.py#L15) · [write](../../Pelagia/storage/postgres.py#L1169) | Keep | `false` |
| `settings` | `jsonb` · required · `'{}'::jsonb` | Project-scoped processing and storage overrides resolved by project services. [write](../../Pelagia/storage/postgres.py#L1169) | Keep | `{"storage":{"roi":"<object with 5 keys>","frame":"<object with 2 keys>"}}` |
| `metadata` | `jsonb` · required · `'{}'::jsonb` | Project operational and catalog metadata, including lifecycle presentation extensions. [write](../../Pelagia/storage/postgres.py#L857) | Keep | `{"deleted_by_user_id":"<uuid 795>"}` |
| `created_at` | `timestamp with time zone` · required · `now()` | Creation timestamp for ordering, provenance and record lifecycle. | Keep | `2026-11-17T<time>` |
| `updated_at` | `timestamp with time zone` · required · `now()` | Latest mutable state timestamp, used for freshness, version checks or listing. [read](../../Pelagia/services/project_archive_snapshot.py#L99) | Keep | `2026-12-07T<time>` |

<details>
<summary>Redacted production row excerpt 1</summary>

```json
{
  "id": "<uuid 291>",
  "project_key": "<text 10 chars>",
  "project_name": "<text 11 chars>",
  "description": null,
  "settings": {
    "storage": "<object with 2 keys>"
  },
  "metadata": {
    "deleted_by_user_id": "<uuid 795>"
  }
}
```

</details>

### project_memberships

Project membership and access role for each user.

**Decision** Keep. **Allocated** 48.00 KiB. **Estimated live rows** 10. **Redacted rows** 6 distinct examples from bounded probes.

**Schema and runtime** [schema.sql](../../Pelagia/storage/sql/schema.sql#L100) · [Read · _owner_can_read](../../Pelagia/workers/stages/selection_freeze.py#L15) · [Write · add_project_member](../../Pelagia/storage/postgres.py#L1383)

**Primary key** `(user_id, project_id)`

<details>
<summary>PostgreSQL constraints</summary>

- `PRIMARY KEY (user_id, project_id)`
- `FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE`
- `CHECK ((role = ANY (ARRAY['viewer'::text, 'editor'::text, 'manager'::text, 'admin'::text])))`
- `FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE`

</details>

| Column | Production type and default | Use and evidence | Decision | Production example |
| --- | --- | --- | --- | --- |
| `user_id` | `uuid` · required | Binds account membership or session to its user. [read](../../Pelagia/workers/stages/selection_freeze.py#L15) · [write](../../Pelagia/storage/postgres.py#L1383) | Keep | `<uuid 356>` |
| `project_id` | `uuid` · required | Project ownership and isolation. Preserve the scoped join and lifecycle fence even where project membership can be inferred. [read](../../Pelagia/workers/stages/selection_freeze.py#L15) · [write](../../Pelagia/storage/postgres.py#L1383) | Keep | `<uuid 291>` |
| `role` | `text` · required · `'viewer'::text` | Typed authorization role, product role or other relation discriminator, as shown by the table. [read](../../Pelagia/workers/stages/selection_freeze.py#L15) · [write](../../Pelagia/storage/postgres.py#L1383) | Keep | `admin` |
| `metadata` | `jsonb` · required · `'{}'::jsonb` | Extensible attributes interpreted by the owning code and archive/export paths. Inspect per-table sample keys before promoting or retiring any key. [write](../../Pelagia/storage/postgres.py#L1383) | Keep | `{"updated_by_user_id":"<uuid 356>"}` |
| `created_at` | `timestamp with time zone` · required · `now()` | Creation timestamp for ordering, provenance and record lifecycle. | Keep | `2026-11-17T<time>` |
| `updated_at` | `timestamp with time zone` · required · `now()` | Latest mutable state timestamp, used for freshness, version checks or listing. [write](../../Pelagia/storage/postgres.py#L1383) | Keep | `2026-11-17T<time>` |

<details>
<summary>Redacted production row excerpt 1</summary>

```json
{
  "user_id": "<uuid 356>",
  "project_id": "<uuid 291>",
  "role": "admin",
  "metadata": {}
}
```

</details>

### users

Deployment identities, password hashes and account flags. Separate from project exports.

**Decision** Keep. **Allocated** 64.00 KiB. **Estimated live rows** 0. **Redacted rows** 5 distinct examples from bounded probes.

**Schema and runtime** [schema.sql](../../Pelagia/storage/sql/schema.sql#L75) · [Read · _owner_can_read](../../Pelagia/workers/stages/selection_freeze.py#L15) · [Write · create_user](../../Pelagia/storage/postgres.py#L986)

**Primary key** `(id)`

**Referenced by** [`export_artifacts`](#export_artifacts), [`observation_review_assertions`](#observation_review_assertions), [`observation_tag_assertions`](#observation_tag_assertions), [`project_memberships`](#project_memberships), [`project_vocabulary_revisions`](#project_vocabulary_revisions), [`review_collection_members`](#review_collection_members), [`review_collections`](#review_collections), [`roi_annotation_reviews`](#roi_annotation_reviews), [`roi_interchange_exports`](#roi_interchange_exports), [`roi_interchange_imports`](#roi_interchange_imports), [`roi_label_annotations`](#roi_label_annotations), [`scientific_selection_freeze_requests`](#scientific_selection_freeze_requests), [`scientific_selections`](#scientific_selections), [`selection_operations`](#selection_operations), [`timeline_events`](#timeline_events), [`user_sessions`](#user_sessions).

<details>
<summary>PostgreSQL constraints</summary>

- `PRIMARY KEY (id)`
- `UNIQUE (username)`

</details>

| Column | Production type and default | Use and evidence | Decision | Production example |
| --- | --- | --- | --- | --- |
| `id` | `uuid` · required · `gen_random_uuid()` | Stable identity of this row, used for API references, relationships or idempotent writes. [read](../../Pelagia/workers/stages/selection_freeze.py#L15) · [write](../../Pelagia/storage/postgres.py#L1079) | Keep | `<uuid 790>` |
| `username` | `text` · required | Account login and operator-facing identifier. [read](../../Pelagia/storage/postgres.py#L1049) · [write](../../Pelagia/storage/postgres.py#L986) | Keep | `<text 9 chars>` |
| `display_name` | `text` · nullable | Human-readable text independent of the stable key. [read](../../Pelagia/storage/postgres.py#L1049) · [write](../../Pelagia/storage/postgres.py#L986) | Keep | NULL in sample |
| `password_hash` | `text` · nullable | Local authentication verifier, required while password-based authentication is supported. [write](../../Pelagia/storage/postgres.py#L986) | Keep | `<restricted>` |
| `is_active` | `boolean` · required · `true` | Is active flag in the owning workflow. See table constraints and callers for transitions. [read](../../Pelagia/workers/stages/selection_freeze.py#L15) · [write](../../Pelagia/storage/postgres.py#L986) | Keep | `true` |
| `is_admin` | `boolean` · required · `false` | Is admin flag in the owning workflow. See table constraints and callers for transitions. [read](../../Pelagia/workers/stages/selection_freeze.py#L15) · [write](../../Pelagia/storage/postgres.py#L986) | Keep | `true` |
| `metadata` | `jsonb` · required · `'{}'::jsonb` | Extensible attributes interpreted by the owning code and archive/export paths. Inspect per-table sample keys before promoting or retiring any key. [read](../../Pelagia/storage/postgres.py#L1049) · [write](../../Pelagia/storage/postgres.py#L986) | Keep | `{}` |
| `created_at` | `timestamp with time zone` · required · `now()` | Creation timestamp for ordering, provenance and record lifecycle. [read](../../Pelagia/storage/postgres.py#L1049) | Keep | `2026-10-02T<time>` |
| `updated_at` | `timestamp with time zone` · required · `now()` | Latest mutable state timestamp, used for freshness, version checks or listing. [read](../../Pelagia/storage/postgres.py#L1049) | Keep | `2026-10-02T<time>` |

<details>
<summary>Redacted production row excerpt 1</summary>

```json
{
  "id": "<uuid 790>",
  "username": "<text 9 chars>",
  "display_name": null,
  "password_hash": "<restricted>",
  "metadata": {}
}
```

</details>

### user_sessions

Authentication and session metadata. Apply bounded expiry and revoked-session cleanup.

**Decision** Apply expiry/revocation cleanup with correct authentication semantics. **Allocated** 16.96 MiB. **Estimated live rows** 599. **Redacted rows** 5 distinct examples from bounded probes.

**Schema and runtime** [schema.sql](../../Pelagia/storage/sql/schema.sql#L111) · [Read · get_session](../../Pelagia/storage/postgres.py#L1532) · [Write · deactivate_user](../../Pelagia/storage/postgres.py#L1092)

**Primary key** `(id)`

**Referenced by** [`project_processing_status_snapshots`](#project_processing_status_snapshots).

<details>
<summary>PostgreSQL constraints</summary>

- `PRIMARY KEY (id)`
- `FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE`
- `UNIQUE (token_hash)`
- `FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE`

</details>

| Column | Production type and default | Use and evidence | Decision | Production example |
| --- | --- | --- | --- | --- |
| `id` | `uuid` · required · `gen_random_uuid()` | Stable identity of this row, used for API references, relationships or idempotent writes. [read](../../Pelagia/storage/postgres.py#L1546) | Keep | `<uuid 1137>` |
| `user_id` | `uuid` · required | Binds account membership or session to its user. [read](../../Pelagia/storage/postgres.py#L1546) · [write](../../Pelagia/storage/postgres.py#L1092) | Keep | `<uuid 356>` |
| `project_id` | `uuid` · nullable | Project ownership and isolation. Preserve the scoped join and lifecycle fence even where project membership can be inferred. [read](../../Pelagia/storage/postgres.py#L1546) · [write](../../Pelagia/storage/postgres.py#L1454) | Keep | `<uuid 291>` |
| `token_hash` | `text` · required | Authenticator lookup and revocation handle. Never sample the value. [read](../../Pelagia/storage/postgres.py#L1532) · [write](../../Pelagia/storage/postgres.py#L1493) | Keep | `<restricted>` |
| `user_agent` | `text` · nullable | Session client diagnostic metadata with privacy and retention implications. [write](../../Pelagia/storage/postgres.py#L1493) | Expire | `<restricted>` |
| `remote_addr` | `text` · nullable | Session network diagnostic metadata with privacy and retention implications. [write](../../Pelagia/storage/postgres.py#L1493) | Expire | `<restricted>` |
| `metadata` | `jsonb` · required · `'{}'::jsonb` | Extensible attributes interpreted by the owning code and archive/export paths. Inspect per-table sample keys before promoting or retiring any key. [write](../../Pelagia/storage/postgres.py#L1493) | Expire | `{"<extension key 1>":"<text 11 chars>"}` |
| `expires_at` | `timestamp with time zone` · required | Time boundary after which the session or generated artifact is unusable. [read](../../Pelagia/storage/postgres.py#L1532) · [write](../../Pelagia/storage/postgres.py#L1493) | Keep | `2026-12-07T<time>` |
| `revoked_at` | `timestamp with time zone` · nullable | Timestamp of revoked for ordering, freshness or audit. [read](../../Pelagia/storage/postgres.py#L1532) · [write](../../Pelagia/storage/postgres.py#L1092) | Keep | NULL in sample |
| `last_seen_at` | `timestamp with time zone` · required · `now()` | Timestamp of last seen for ordering, freshness or audit. [write](../../Pelagia/storage/postgres.py#L1519) | Expire | `2026-12-03T<time>` |
| `created_at` | `timestamp with time zone` · required · `now()` | Creation timestamp for ordering, provenance and record lifecycle. | Expire | `2026-11-30T<time>` |

<details>
<summary>Redacted production row excerpt 1</summary>

```json
{
  "id": "<uuid 1137>",
  "user_id": "<uuid 356>",
  "project_id": "<uuid 291>",
  "token_hash": "<restricted>",
  "metadata": {
    "<extension key 1>": "<text 11 chars>"
  }
}
```

</details>

### runs

Acquisition identity, instrument and source location. Distinct from processing executions.

**Decision** Keep. **Allocated** 12.25 MiB. **Estimated live rows** 5,492. **Redacted rows** 10 distinct examples from bounded probes.

**Schema and runtime** [schema.sql](../../Pelagia/storage/sql/schema.sql#L175) · [Read · migrate_project](../../Pelagia/services/migrate_cold_storage.py#L42) · [Write · remove](../../Pelagia/services/asset_registrations.py#L474)

**Primary key** `(id)`

**Referenced by** [`detection_candidate`](#detection_candidate), [`detections_refined`](#detections_refined), [`frame_processing_status`](#frame_processing_status), [`frames`](#frames), [`logs`](#logs), [`processing_jobs`](#processing_jobs), [`processing_recipe_checkpoints`](#processing_recipe_checkpoints), [`processing_run_targets`](#processing_run_targets), [`raw_assets`](#raw_assets), [`roi_continuity_runs`](#roi_continuity_runs), [`telemetry_sources`](#telemetry_sources), [`timeline_events`](#timeline_events).

<details>
<summary>PostgreSQL constraints</summary>

- `UNIQUE (id, project_id)`
- `PRIMARY KEY (id)`
- `FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE RESTRICT`
- `UNIQUE (run_key)`

</details>

| Column | Production type and default | Use and evidence | Decision | Production example |
| --- | --- | --- | --- | --- |
| `id` | `uuid` · required · `gen_random_uuid()` | Stable identity of this row, used for API references, relationships or idempotent writes. [read](../../Pelagia/services/migrate_cold_storage.py#L42) · [write](../../Pelagia/services/asset_registrations.py#L474) | Keep | `<uuid 1117>` |
| `project_id` | `uuid` · required | Project ownership and isolation. Preserve the scoped join and lifecycle fence even where project membership can be inferred. [read](../../Pelagia/services/migrate_cold_storage.py#L42) · [write](../../Pelagia/services/asset_registrations.py#L474) | Keep | `<uuid 2>` |
| `run_key` | `text` · required | Lookup/deduplication key for run within the owning scope. [write](../../Pelagia/storage/postgres.py#L2466) | Keep | `<text 56 chars>` |
| `instrument` | `text` · required | Acquisition instrument designation preserved with the run and scientific metadata. [read](../../Pelagia/storage/dashboard.py#L487) · [write](../../Pelagia/storage/postgres.py#L2466) | Keep | `<text 19 chars>` |
| `source_path` | `text` · required | Original source locator used for registration/import and reconstruction where available. [read](../../Pelagia/storage/project_archive_inventory.py#L425) · [write](../../Pelagia/storage/postgres.py#L2466) | Keep | `<text 115 chars>` |
| `source_type` | `text` · required | Acquisition source kind selecting the source reader or preparation path. [write](../../Pelagia/storage/postgres.py#L2466) | Keep | `video` |
| `status` | `text` · required · `'registered'::text` | Lifecycle state consulted by the module for eligibility, progress, history or display. [write](../../Pelagia/storage/postgres.py#L2466) | Keep | `registered` |
| `metadata` | `jsonb` · required · `'{}'::jsonb` | Extensible attributes interpreted by the owning code and archive/export paths. Inspect per-table sample keys before promoting or retiring any key. [read](../../Pelagia/storage/dashboard.py#L548) · [write](../../Pelagia/services/asset_registrations.py#L709) | Keep | `{"project_id":"<uuid 2>","api_endpoint":"<text 16 chars>","source_registration":{"input":"<object with 8 keys>","response":"<object with 6 keys>"}}` |
| `created_at` | `timestamp with time zone` · required · `now()` | Creation timestamp for ordering, provenance and record lifecycle. [read](../../Pelagia/storage/postgres.py#L1811) · [write](../../Pelagia/storage/postgres.py#L2466) | Keep | `2026-12-09T<time>` |
| `updated_at` | `timestamp with time zone` · required · `now()` | Latest mutable state timestamp, used for freshness, version checks or listing. [write](../../Pelagia/storage/postgres.py#L12679) | Keep | `2026-12-09T<time>` |

<details>
<summary>Redacted production row excerpt 1</summary>

```json
{
  "id": "<uuid 1117>",
  "project_id": "<uuid 2>",
  "run_key": "<text 56 chars>",
  "instrument": "<text 19 chars>",
  "metadata": {
    "project_id": "<uuid 2>",
    "api_endpoint": "<text 16 chars>",
    "source_registration": "<object with 2 keys>"
  }
}
```

</details>

### raw_assets

Source file identity, checksums, size and source metadata. Source bytes live at their recorded location.

**Decision** Keep. **Allocated** 24.94 MiB. **Estimated live rows** 9,778. **Redacted rows** 10 distinct examples from bounded probes.

**Schema and runtime** [schema.sql](../../Pelagia/storage/sql/schema.sql#L212) · [Read · assets](../../Pelagia/storage/processing_readiness.py#L15) · [Write · migrate_project](../../Pelagia/services/migrate_cold_storage.py#L76)

**Primary key** `(id)`

**Referenced by** [`frame_processing_status`](#frame_processing_status), [`frames`](#frames), [`logs`](#logs), [`processing_jobs`](#processing_jobs), [`processing_population_assets`](#processing_population_assets), [`processing_recipe_checkpoints`](#processing_recipe_checkpoints), [`processing_run_targets`](#processing_run_targets), [`recipe_analysis_reuse_index`](#recipe_analysis_reuse_index), [`roi_continuity_runs`](#roi_continuity_runs), [`telemetry_sources`](#telemetry_sources).

<details>
<summary>PostgreSQL constraints</summary>

- `CHECK ((cardinality(collections) > 0))`
- `UNIQUE (id, project_id)`
- `UNIQUE (id, project_id, run_id)`
- `PRIMARY KEY (id)`
- `FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE RESTRICT`
- `UNIQUE (run_id, filename)`
- `FOREIGN KEY (run_id) REFERENCES runs(id) ON DELETE CASCADE`

</details>

| Column | Production type and default | Use and evidence | Decision | Production example |
| --- | --- | --- | --- | --- |
| `id` | `uuid` · required · `gen_random_uuid()` | Stable identity of this row, used for API references, relationships or idempotent writes. [read](../../Pelagia/storage/processing_readiness.py#L15) · [write](../../Pelagia/storage/dashboard.py#L630) | Keep | `<uuid 802>` |
| `project_id` | `uuid` · required | Project ownership and isolation. Preserve the scoped join and lifecycle fence even where project membership can be inferred. [read](../../Pelagia/storage/processing_readiness.py#L15) · [write](../../Pelagia/storage/review_collections.py#L88) | Keep | `<uuid 291>` |
| `run_id` | `uuid` · required | Binds the record to its acquisition run or, for externally registered model artifacts, the Oracle run. [read](../../Pelagia/storage/refinement_profile.py#L34) · [write](../../Pelagia/storage/postgres.py#L2484) | Keep | `<uuid 288>` |
| `filename` | `text` · required | Source basename surfaced in asset selection and exports and recorded in provenance. [read](../../Pelagia/storage/refinement_profile.py#L34) · [write](../../Pelagia/storage/postgres.py#L2484) | Keep | `<text 44 chars>` |
| `path` | `text` · required | Locator for opening original source or establishing availability, distinct from the identity digest. [read](../../Pelagia/storage/project_archive_inventory.py#L430) · [write](../../Pelagia/storage/postgres.py#L2484) | Keep | `<text 98 chars>` |
| `kind` | `asset_kind` · required | Discriminator for row subtype or operation dispatch. Review cases before replacing the representation. [read](../../Pelagia/storage/refinement_profile.py#L34) · [write](../../Pelagia/storage/postgres.py#L2484) | Keep | `video` |
| `checksum` | `text` · required | Source identity and duplicate detection. Inspect metadata for identity scheme before interpreting it as a full byte checksum. [read](../../Pelagia/storage/refinement_profile.py#L34) · [write](../../Pelagia/storage/postgres.py#L2484) | Keep | `<text 55 chars>` |
| `size_bytes` | `bigint` · required | Source/artifact byte length used for integrity, transport or operator display. [read](../../Pelagia/storage/review_collections.py#L26) · [write](../../Pelagia/storage/postgres.py#L2484) | Keep | `4248842240` |
| `collections` | `text[]` · required · `ARRAY['none'::text]` | Source grouping used in Import/Process filters and population selection. [read](../../Pelagia/storage/review_collections.py#L26) · [write](../../Pelagia/storage/review_collections.py#L88) | Keep | `["<text 7 chars>"]` |
| `media_count` | `integer` · required · `1` | Media count for coverage, progress or reconciliation. The underlying rows remain the source where the count is derived. [read](../../Pelagia/storage/review_collections.py#L26) · [write](../../Pelagia/storage/postgres.py#L2484) | Keep | `1014` |
| `metadata` | `jsonb` · required · `'{}'::jsonb` | Source format, registration, identity scheme and acquisition context. Preserve immutable facts used by input binding and archive restore. [read](../../Pelagia/storage/processing_readiness.py#L15) · [write](../../Pelagia/services/asset_registrations.py#L345) | Compact | `{"fps":20.5159,"width":2048,"height":2048,"opencv_fps":20.5159,"project_id":"<uuid 291>","collections":["<text 7 chars>"],"source_type":"video","api_endpoint":"<text 22 chars>","…":"<9 more keys>"}` |
| `created_at` | `timestamp with time zone` · required · `now()` | Creation timestamp for ordering, provenance and record lifecycle. [read](../../Pelagia/storage/dashboard.py#L487) | Keep | `2026-11-18T<time>` |

<details>
<summary>Redacted production row excerpt 1</summary>

```json
{
  "id": "<uuid 802>",
  "project_id": "<uuid 291>",
  "run_id": "<uuid 288>",
  "filename": "<text 44 chars>",
  "collections": [
    "<text 7 chars>"
  ],
  "metadata": {
    "fps": 20.5159,
    "width": 2048,
    "height": 2048,
    "opencv_fps": 20.5159,
    "…": "<13 more keys>"
  }
}
```

</details>

### frames

Frame identity and source, preprocessed and background descriptors, thumbnails and flat-field profiles. Keep binding and required source fidelity, reuse shared correction profiles where exact.

**Decision** Prefer one canonical locator per plane after GC, migration and legacy-reader compatibility checks. **Allocated** 50.84 GiB. **Estimated live rows** 8,734,794. **Redacted rows** 14 distinct examples from bounded probes.

**Schema and runtime** [schema.sql](../../Pelagia/storage/sql/schema.sql#L324) · [Read · _live_identities](../../Pelagia/storage/project_search.py#L28) · [Write · migrate_project](../../Pelagia/services/migrate_cold_storage.py#L123)

**Primary key** `(id)`

**Referenced by** [`detection_candidate`](#detection_candidate), [`detections_refined`](#detections_refined), [`frame_processing_status`](#frame_processing_status), [`frames`](#frames), [`processing_recipe_checkpoints`](#processing_recipe_checkpoints).

<details>
<summary>PostgreSQL constraints</summary>

- `FOREIGN KEY (asset_id) REFERENCES raw_assets(id) ON DELETE CASCADE`
- `UNIQUE (asset_id, frame_index)`
- `FOREIGN KEY (parent_frame_id) REFERENCES frames(id) ON DELETE SET NULL`
- `PRIMARY KEY (id)`
- `FOREIGN KEY (run_id) REFERENCES runs(id) ON DELETE CASCADE`

</details>

| Column | Production type and default | Use and evidence | Decision | Production example |
| --- | --- | --- | --- | --- |
| `id` | `uuid` · required · `uuidv7()` | Stable identity of this row, used for API references, relationships or idempotent writes. [read](../../Pelagia/storage/project_search.py#L28) · [write](../../Pelagia/services/processing_recipe_io.py#L197) | Keep | `<uuid 310>` |
| `run_id` | `uuid` · required | Binds the record to its acquisition run or, for externally registered model artifacts, the Oracle run. [read](../../Pelagia/services/migrate_cold_storage.py#L42) · [write](../../Pelagia/processing/frame_store.py#L264) | Keep | `<uuid 311>` |
| `asset_id` | `uuid` · required | Binds the row to the input/raw asset for lookup, coverage or project scope. [read](../../Pelagia/storage/project_search.py#L28) · [write](../../Pelagia/services/processing_recipe_io.py#L197) | Keep | `<uuid 312>` |
| `frame_index` | `integer` · required | Frame position within the acquisition asset, used for lookup and deterministic ordering. [read](../../Pelagia/services/registry_generation.py#L171) · [write](../../Pelagia/processing/frame_store.py#L264) | Keep | `754` |
| `captured_at` | `timestamp with time zone` · nullable | Timestamp of captured for ordering, freshness or audit. [read](../../Pelagia/services/registry_generation.py#L210) · [write](../../Pelagia/processing/frame_store.py#L264) | Keep | `2026-09-05T<time>` |
| `width` | `integer` · required | Frame pixel width used for dimension checks and geometry. [read](../../Pelagia/services/registry_generation.py#L210) · [write](../../Pelagia/processing/frame_store.py#L264) | Keep | `2048` |
| `height` | `integer` · required | Frame pixel height used for dimension checks and geometry. [read](../../Pelagia/services/registry_generation.py#L210) · [write](../../Pelagia/processing/frame_store.py#L264) | Keep | `2048` |
| `bbox_x` | `integer` · required · `0` | Pixel left x coordinate of the object bounding box. Keep separate coordinate and geometry semantics. [read](../../Pelagia/services/registry_generation.py#L210) · [write](../../Pelagia/processing/frame_store.py#L264) | Keep | `0` |
| `bbox_y` | `integer` · required · `0` | Pixel top y coordinate of the object bounding box. Keep separate coordinate and geometry semantics. [read](../../Pelagia/services/registry_generation.py#L210) · [write](../../Pelagia/processing/frame_store.py#L264) | Keep | `0` |
| `parent_frame_id` | `uuid` · nullable | Binds a derived frame to its original/source frame. [read](../../Pelagia/services/registry_generation.py#L210) · [write](../../Pelagia/processing/frame_store.py#L264) | Keep | NULL in sample |
| `source_ref` | `text` · nullable | Acquisition source recipe or locator for reconstruction. A blob payload key alone does not encode original source context. [read](../../Pelagia/services/registry_generation.py#L210) · [write](../../Pelagia/processing/frame_store.py#L264) | Keep | `<text 138 chars>` |
| `kvstore_hash` | `text` · required | Legacy source locator, equal to payload_ref in the sample. Current payload enumeration, reference checks and older reads still account for it. [read](../../Pelagia/services/processing_recipe_io.py#L197) · [write](../../Pelagia/services/processing_recipe_io.py#L197) | Retire after migration | `<hex 64 chars>` |
| `preview_thumbhash` | `bytea` · required | Compact source image preview. Regenerate against the same source if removed or moved behind an on-demand cache. [read](../../Pelagia/storage/postgres.py#L3125) · [write](../../Pelagia/processing/frame_store.py#L264) | Keep projection | `<binary; 25 stored B>` |
| `payload_ref` | `text` · nullable | Payload plane/output. Stored payload locator used for loading, archive inventory and reference-aware cleanup. [read](../../Pelagia/services/processing_recipe_io.py#L197) · [write](../../Pelagia/services/processing_recipe_io.py#L197) | Keep | `<hex 64 chars>` |
| `payload_encoding` | `text` · nullable | Payload plane/output. Codec used to encode/decode the underlying bytes. [read](../../Pelagia/services/processing_recipe_io.py#L197) · [write](../../Pelagia/services/processing_recipe_io.py#L197) | Keep | `jpg` |
| `payload_format` | `text` · nullable | Payload plane/output. Versioned on-disk or interchange representation needed for decoding. [read](../../Pelagia/services/processing_recipe_io.py#L197) · [write](../../Pelagia/services/processing_recipe_io.py#L197) | Keep | `jpg` |
| `payload_dtype` | `text` · nullable | Payload plane/output. Numerical element type required to interpret a typed payload. [read](../../Pelagia/services/processing_recipe_io.py#L197) · [write](../../Pelagia/services/processing_recipe_io.py#L197) | Keep | `<text 3 chars>` |
| `payload_shape` | `jsonb` · required · `'[]'::jsonb` | Payload plane/output. Array dimensions required to reconstruct or validate the payload. [read](../../Pelagia/services/processing_recipe_io.py#L197) · [write](../../Pelagia/services/processing_recipe_io.py#L197) | Keep | `[2048,2048]` |
| `preprocessed_kvstore_hash` | `text` · nullable | Legacy preprocessed locator. Same value in 112 sampled rows where both fields were present. Dual reads and writes need conversion. [read](../../Pelagia/storage/project_archive_inventory.py#L310) · [write](../../Pelagia/services/migrate_cold_storage.py#L123) | Retire after migration | `<hex 64 chars>` |
| `preprocessed_preview_thumbhash` | `bytea` · nullable | Compact derived frame preview used separately from source preview. [write](../../Pelagia/storage/postgres.py#L3368) | Keep projection | `<binary; 24 stored B>` |
| `preprocessed_payload_ref` | `text` · nullable | Preprocessed plane/output. Stored payload locator used for loading, archive inventory and reference-aware cleanup. [read](../../Pelagia/storage/project_archive_inventory.py#L310) · [write](../../Pelagia/services/migrate_cold_storage.py#L123) | Keep | `<hex 64 chars>` |
| `preprocessed_payload_encoding` | `text` · nullable | Preprocessed plane/output. Codec used to encode/decode the underlying bytes. [write](../../Pelagia/storage/postgres.py#L3368) | Keep | `jpg` |
| `preprocessed_payload_format` | `text` · nullable | Preprocessed plane/output. Versioned on-disk or interchange representation needed for decoding. [write](../../Pelagia/storage/postgres.py#L3368) | Keep | `jpg` |
| `preprocessed_payload_dtype` | `text` · nullable | Preprocessed plane/output. Numerical element type required to interpret a typed payload. [write](../../Pelagia/storage/postgres.py#L3368) | Keep | `uint8` |
| `preprocessed_payload_shape` | `jsonb` · required · `'[]'::jsonb` | Preprocessed plane/output. Array dimensions required to reconstruct or validate the payload. [write](../../Pelagia/storage/postgres.py#L3368) | Keep | `[2048,1856]` |
| `preprocessed_metadata` | `jsonb` · required · `'{}'::jsonb` | Preprocessing options, measurements and output provenance. Separate shared settings from per-frame results and keep a compatible historical read. [read](../../Pelagia/services/registry_generation.py#L210) · [write](../../Pelagia/services/migrate_cold_storage.py#L123) | Compact | `{"dtype":"uint8","shape":[2048,1856],"width":1856,"bbox_x":0,"bbox_y":0,"height":2048,"run_id":"<uuid 235>","asset_id":"<uuid 336>","…":"<50 more keys>"}` |
| `background_kvstore_hash` | `text` · nullable | Legacy background locator still included in reference checks. The sample had no populated background pairs to establish parity. [read](../../Pelagia/storage/project_archive_inventory.py#L310) · [write](../../Pelagia/services/migrate_cold_storage.py#L123) | Keep compatibility | NULL in sample |
| `background_payload_ref` | `text` · nullable | Background plane/output. Stored payload locator used for loading, archive inventory and reference-aware cleanup. [read](../../Pelagia/storage/project_archive_inventory.py#L310) · [write](../../Pelagia/services/migrate_cold_storage.py#L123) | Keep | NULL in sample |
| `background_payload_encoding` | `text` · nullable | Background plane/output. Codec used to encode/decode the underlying bytes. [read](../../Pelagia/storage/postgres.py#L3125) · [write](../../Pelagia/storage/postgres.py#L3542) | Keep | NULL in sample |
| `background_payload_format` | `text` · nullable | Background plane/output. Versioned on-disk or interchange representation needed for decoding. [read](../../Pelagia/storage/postgres.py#L3125) · [write](../../Pelagia/storage/postgres.py#L3542) | Keep | NULL in sample |
| `background_payload_dtype` | `text` · nullable | Background plane/output. Numerical element type required to interpret a typed payload. [read](../../Pelagia/storage/postgres.py#L3125) · [write](../../Pelagia/storage/postgres.py#L3542) | Keep | NULL in sample |
| `background_payload_shape` | `jsonb` · required · `'[]'::jsonb` | Background plane/output. Array dimensions required to reconstruct or validate the payload. [read](../../Pelagia/storage/postgres.py#L3125) · [write](../../Pelagia/storage/postgres.py#L3542) | Keep | `[]` |
| `background_metadata` | `jsonb` · required · `'{}'::jsonb` | Background correction/provenance scoped to this frame. Sample absence is insufficient to infer retirement. [read](../../Pelagia/services/migrate_cold_storage.py#L115) · [write](../../Pelagia/services/migrate_cold_storage.py#L123) | Keep | `{}` |
| `flatfield_profile` | `real[]` · nullable | Numeric correction values actually used to reproduce flat-field processing. Consider an immutable shared profile only where values match exactly. [read](../../Pelagia/storage/postgres.py#L3125) · [write](../../Pelagia/storage/postgres.py#L3542) | Compact | `[7.241699,8.048633,13.988379,"…"]` |
| `flatfield_metadata` | `jsonb` · required · `'{}'::jsonb` | Correction algorithm and profile provenance. Separate repeated config from per-frame correction state where exact. [read](../../Pelagia/services/registry_generation.py#L210) · [write](../../Pelagia/storage/postgres.py#L3542) | Keep | `{"method":"mean","stack_axis":0,"window_end":673572,"window_start":673568,"window_width":5,"window_center":673570,"window_stride":5,"flatfield_axis":0,"…":"<7 more keys>"}` |
| `metadata` | `jsonb` · required · `'{}'::jsonb` | Acquisition/source metadata and payload integrity details, including video dimensions and frame identity. Factor repeated acquisition-level values while preserving frame-specific provenance. [read](../../Pelagia/storage/project_search.py#L28) · [write](../../Pelagia/services/processing_recipe_io.py#L197) | Compact | `{"fps":20.5159,"width":2048,"height":2048,"opencv_fps":20.5159,"collections":["<text 7 chars>","<text 8 chars>","<text 9 chars>"],"source_type":"video","opencv_width":2048,"opencv_height":2048,"…":"<13 more keys>"}` |
| `created_at` | `timestamp with time zone` · required · `now()` | Creation timestamp for ordering, provenance and record lifecycle. [read](../../Pelagia/storage/postgres.py#L3210) | Keep | `2026-12-10T<time>` |

<details>
<summary>Redacted production row excerpt 1</summary>

```json
{
  "id": "<uuid 310>",
  "run_id": "<uuid 311>",
  "asset_id": "<uuid 312>",
  "frame_index": 754,
  "payload_shape": [
    2048,
    2048
  ],
  "preprocessed_payload_shape": [],
  "preprocessed_metadata": {},
  "background_payload_shape": []
}
```

</details>

### project_asset_lifecycle

Project state and revision that fence scientific writes.

**Decision** Keep. **Allocated** 32.00 KiB. **Estimated live rows** 4. **Redacted rows** 4 distinct examples from bounded probes.

**Schema and runtime** [0061_project_asset_finalization.sql](../../Pelagia/storage/sql/migrations/0061_project_asset_finalization.sql#L5) · [Read · has_waiting_jobs](../../Pelagia/storage/oracle_job_recovery.py#L42) · [Write · _ensure_lifecycle](../../Pelagia/storage/project_finalization.py#L59)

**Primary key** `(project_id)`

<details>
<summary>PostgreSQL constraints</summary>

- `FOREIGN KEY (active_finalization_id, project_id) REFERENCES project_finalizations(id, project_id) ON DELETE RESTRICT`
- `PRIMARY KEY (project_id)`
- `FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE RESTRICT`
- `CHECK ((revision >= 0))`
- `CHECK ((state = ANY (ARRAY['open'::text, 'sealing'::text, 'postprocessing'::text, 'finalized'::text, 'thawing'::text])))`

</details>

| Column | Production type and default | Use and evidence | Decision | Production example |
| --- | --- | --- | --- | --- |
| `project_id` | `uuid` · required | Project ownership and isolation. Preserve the scoped join and lifecycle fence even where project membership can be inferred. [read](../../Pelagia/storage/oracle_job_recovery.py#L42) · [write](../../Pelagia/storage/project_finalization.py#L59) | Keep | `<uuid 337>` |
| `revision` | `bigint` · required · `0` | Recorded version used for optimistic concurrency, lifecycle checks or durable history. [read](../../Pelagia/services/project_archive_snapshot.py#L99) · [write](../../Pelagia/services/project_archive_restore.py#L206) | Keep | `0` |
| `state` | `text` · required · `'open'::text` | Lifecycle or publication state used to gate the owning workflow. [read](../../Pelagia/storage/oracle_job_recovery.py#L42) · [write](../../Pelagia/services/project_archive_restore.py#L206) | Keep | `open` |
| `active_finalization_id` | `uuid` · nullable | Identity or link for active finalization within this record’s owning contract. [read](../../Pelagia/api/routes/_v2_observation_scope.py#L166) · [write](../../Pelagia/services/project_archive_restore.py#L206) | Keep | NULL in sample |
| `updated_at` | `timestamp with time zone` · required · `now()` | Latest mutable state timestamp, used for freshness, version checks or listing. [read](../../Pelagia/storage/project_finalization.py#L790) · [write](../../Pelagia/services/project_archive_restore.py#L206) | Keep | `2026-12-08T<time>` |

<details>
<summary>Redacted production row excerpt 1</summary>

```json
{
  "project_id": "<uuid 337>",
  "revision": 0,
  "state": "open",
  "active_finalization_id": null
}
```

</details>

### project_payload_stores

Project-to-store routing and readiness. Preserve through storage migration.

**Decision** Keep. **Allocated** 24.00 KiB. **Estimated live rows** 0. **Redacted rows** 0 distinct examples from bounded probes.

**Schema and runtime** [0078_project_payload_stores.sql](../../Pelagia/storage/sql/migrations/0078_project_payload_stores.sql#L2) · [Read · _initialize](../../Pelagia/services/project_storage_migration.py#L235) · [Write · _initialize](../../Pelagia/services/project_storage_migration.py#L227)

**Primary key** `(project_id)`

**Referenced by** [`project_payload_migration_refs`](#project_payload_migration_refs).

<details>
<summary>PostgreSQL constraints</summary>

- `UNIQUE (endpoint)`
- `PRIMARY KEY (project_id)`
- `FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE RESTRICT`

</details>

| Column | Production type and default | Use and evidence | Decision | Illustrative value |
| --- | --- | --- | --- | --- |
| `project_id` | `uuid` · required | Project ownership and isolation. Preserve the scoped join and lifecycle fence even where project membership can be inferred. [read](../../Pelagia/services/project_storage_migration.py#L235) · [write](../../Pelagia/services/project_storage_migration.py#L227) | Keep | `<UUID>` |
| `endpoint` | `text` · required | Operational store endpoint resolved for the owning storage route. [read](../../Pelagia/services/project_storage_migration.py#L235) · [write](../../Pelagia/services/project_storage_migration.py#L227) | Keep | `<locator>` |
| `marker_key` | `text` · required | Marker identifying the bound storage namespace and used for verification. [read](../../Pelagia/services/project_storage_migration.py#L235) · [write](../../Pelagia/services/project_storage_migration.py#L227) | Keep | `<reference key>` |
| `ready` | `boolean` · required · `false` | Ready flag in the owning workflow. See table constraints and callers for transitions. [read](../../Pelagia/storage/project_purge.py#L349) · [write](../../Pelagia/services/project_storage_migration.py#L345) | Keep | `true` |

The bounded live probe returned zero rows. The examples describe the column types or likely contract shapes.

### schema_migrations

Deployment schema ledger and migration checksums.

**Decision** Keep. **Allocated** 72.00 KiB. **Estimated live rows** 49. **Redacted rows** 6 distinct examples from bounded probes.

**Schema and runtime** [schema.sql](../../Pelagia/storage/sql/schema.sql#L67) · [Read · write_project_archive_snapshot](../../Pelagia/services/project_archive_snapshot.py#L213) · [Write · _apply_migrations](../../Pelagia/storage/postgres.py#L756)

**Primary key** `(migration_id)`

<details>
<summary>PostgreSQL constraints</summary>

- `PRIMARY KEY (migration_id)`

</details>

| Column | Production type and default | Use and evidence | Decision | Production example |
| --- | --- | --- | --- | --- |
| `migration_id` | `text` · required | Identity or link for migration within this record’s owning contract. [read](../../Pelagia/services/project_archive_snapshot.py#L213) · [write](../../Pelagia/storage/postgres.py#L756) | Keep | `0001_processing_status` |
| `checksum` | `text` · required | Content or identity digest used to verify that the bound record matches its source. [read](../../Pelagia/services/project_archive_snapshot.py#L213) · [write](../../Pelagia/storage/postgres.py#L756) | Keep | `<hex 64 chars>` |
| `description` | `text` · nullable | Free-form human-readable description of the entity or field. [read](../../Pelagia/storage/postgres.py#L787) · [write](../../Pelagia/storage/postgres.py#L756) | Keep | `<text 69 chars>` |
| `metadata` | `jsonb` · required · `'{}'::jsonb` | Extensible attributes interpreted by the owning code and archive/export paths. Inspect per-table sample keys before promoting or retiring any key. [read](../../Pelagia/storage/postgres.py#L787) · [write](../../Pelagia/storage/postgres.py#L756) | Keep | `{"filename":"<text 26 chars>"}` |
| `applied_at` | `timestamp with time zone` · required · `now()` | Timestamp of applied for ordering, freshness or audit. [read](../../Pelagia/services/project_archive_snapshot.py#L213) · [write](../../Pelagia/storage/postgres.py#L756) | Keep | `2026-10-22T<time>` |

<details>
<summary>Redacted production row excerpt 1</summary>

```json
{
  "migration_id": "0001_processing_status",
  "checksum": "<hex 64 chars>",
  "description": "<text 69 chars>",
  "metadata": {
    "filename": "<text 26 chars>"
  }
}
```

</details>

## Processing, segmentation, and Review observations detail

### processing_presets

Named preset and current revision pointer.

**Decision** Keep. **Allocated** 64.00 KiB. **Estimated live rows** 2. **Redacted rows** 2 distinct examples from bounded probes.

**Schema and runtime** [0049_processing_preset_revisions.sql](../../Pelagia/storage/sql/migrations/0049_processing_preset_revisions.sql#L8) · [Read · set](../../Pelagia/storage/project_preset_targets.py#L85) · [Write · create](../../Pelagia/storage/processing_presets.py#L123)

**Primary key** `(id)`

**Referenced by** [`processing_preset_revisions`](#processing_preset_revisions).

<details>
<summary>PostgreSQL constraints</summary>

- `FOREIGN KEY (current_revision_id, id, project_id) REFERENCES processing_preset_revisions(id, preset_id, project_id) ON DELETE RESTRICT`
- `UNIQUE (id, project_id)`
- `CHECK (((length(TRIM(BOTH FROM name)) >= 1) AND (length(TRIM(BOTH FROM name)) <= 120)))`
- `PRIMARY KEY (id)`
- `FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE RESTRICT`

</details>

| Column | Production type and default | Use and evidence | Decision | Production example |
| --- | --- | --- | --- | --- |
| `id` | `uuid` · required · `gen_random_uuid()` | Stable identity of this row, used for API references, relationships or idempotent writes. [read](../../Pelagia/storage/project_preset_targets.py#L85) · [write](../../Pelagia/storage/processing_presets.py#L135) | Keep | `<uuid 628>` |
| `project_id` | `uuid` · required | Project ownership and isolation. Preserve the scoped join and lifecycle fence even where project membership can be inferred. [read](../../Pelagia/storage/project_preset_targets.py#L85) · [write](../../Pelagia/storage/processing_presets.py#L123) | Keep | `<uuid 2>` |
| `name` | `text` · required | Human-readable or contract-local name used for selection, display and export. [read](../../Pelagia/storage/project_preset_targets.py#L167) · [write](../../Pelagia/storage/processing_presets.py#L123) | Keep | `<text 25 chars>` |
| `description` | `text` · nullable | Free-form human-readable description of the entity or field. [read](../../Pelagia/storage/processing_presets.py#L274) · [write](../../Pelagia/storage/processing_presets.py#L123) | Keep | NULL in sample |
| `current_revision_id` | `uuid` · nullable | Pointer to the active immutable revision, used directly by workflow reads. [read](../../Pelagia/storage/project_preset_targets.py#L167) · [write](../../Pelagia/storage/processing_presets.py#L135) | Keep | `<uuid 577>` |
| `archived_at` | `timestamp with time zone` · nullable | Recorded archive timestamp and visibility/retention boundary. [read](../../Pelagia/storage/project_preset_targets.py#L85) · [write](../../Pelagia/storage/processing_presets.py#L307) | Keep | NULL in sample |
| `created_by_user_id` | `text` · nullable | Stable creation actor, where known, for audit and authorization history. [write](../../Pelagia/storage/processing_presets.py#L123) | Keep | `<uuid 356>` |
| `created_by_username` | `text` · required | Human-readable creation actor at write time, retained for historical interpretation. [write](../../Pelagia/storage/processing_presets.py#L123) | Keep | `<text 7 chars>` |
| `created_at` | `timestamp with time zone` · required · `now()` | Creation timestamp for ordering, provenance and record lifecycle. | Keep | `2026-12-09T<time>` |
| `updated_at` | `timestamp with time zone` · required · `now()` | Latest mutable state timestamp, used for freshness, version checks or listing. [write](../../Pelagia/storage/processing_presets.py#L135) | Keep | `2026-12-09T<time>` |

<details>
<summary>Redacted production row excerpt 1</summary>

```json
{
  "id": "<uuid 628>",
  "project_id": "<uuid 2>",
  "name": "<text 25 chars>",
  "description": null
}
```

</details>

### processing_preset_revisions

Frozen preset settings, schema version and configuration hash.

**Decision** Keep. **Allocated** 96.00 KiB. **Estimated live rows** 3. **Redacted rows** 3 distinct examples from bounded probes.

**Schema and runtime** [0049_processing_preset_revisions.sql](../../Pelagia/storage/sql/migrations/0049_processing_preset_revisions.sql#L26) · [Read · submit_import](../../Pelagia/storage/roi_interchange.py#L68) · [Write · _insert_revision](../../Pelagia/storage/processing_presets.py#L215)

**Primary key** `(id)`

**Referenced by** [`processing_presets`](#processing_presets), [`project_preset_target_history`](#project_preset_target_history), [`project_preset_targets`](#project_preset_targets), [`roi_interchange_imports`](#roi_interchange_imports).

<details>
<summary>PostgreSQL constraints</summary>

- `CHECK ((jsonb_typeof(compatibility) = 'object'::text))`
- `CHECK ((config_hash ~ '^[0-9a-f]{64}$'::text))`
- `UNIQUE (id, preset_id, project_id)`
- `UNIQUE (id, project_id)`
- `CHECK ((length(TRIM(BOTH FROM pipeline_version)) > 0))`
- `PRIMARY KEY (id)`
- `FOREIGN KEY (preset_id, project_id) REFERENCES processing_presets(id, project_id) ON DELETE RESTRICT`
- `UNIQUE (preset_id, revision_number)`
- `CHECK ((revision_number >= 1))`
- `CHECK ((jsonb_typeof(settings) = 'object'::text))`
- `CHECK ((length(TRIM(BOTH FROM settings_schema_version)) > 0))`

</details>

| Column | Production type and default | Use and evidence | Decision | Production example |
| --- | --- | --- | --- | --- |
| `id` | `uuid` · required · `gen_random_uuid()` | Stable identity of this row, used for API references, relationships or idempotent writes. [read](../../Pelagia/storage/project_preset_targets.py#L85) | Keep | `<uuid 577>` |
| `preset_id` | `uuid` · required | Identity or link for preset within this record’s owning contract. [read](../../Pelagia/storage/project_preset_targets.py#L85) · [write](../../Pelagia/storage/processing_presets.py#L215) | Keep | `<uuid 628>` |
| `project_id` | `uuid` · required | Project ownership and isolation. Preserve the scoped join and lifecycle fence even where project membership can be inferred. [read](../../Pelagia/storage/project_preset_targets.py#L85) · [write](../../Pelagia/storage/processing_presets.py#L215) | Keep | `<uuid 2>` |
| `revision_number` | `integer` · required | Monotonically ordered revision within the parent entity. [read](../../Pelagia/storage/project_preset_targets.py#L167) · [write](../../Pelagia/storage/processing_presets.py#L215) | Keep | `1` |
| `pipeline_version` | `text` · required | Version of pipeline used to interpret or validate recorded inputs and outputs. [read](../../Pelagia/storage/project_preset_targets.py#L167) · [write](../../Pelagia/storage/processing_presets.py#L215) | Keep | `pelagia_processing.v1` |
| `settings_schema_version` | `text` · required | Version of settings schema used to interpret or validate recorded inputs and outputs. [read](../../Pelagia/storage/processing_presets.py#L230) · [write](../../Pelagia/storage/processing_presets.py#L215) | Keep | `pelagia.processing-settings.v1` |
| `settings` | `jsonb` · required | Configuration consumed by the workflow or frozen recipe execution. [read](../../Pelagia/storage/processing_presets.py#L230) · [write](../../Pelagia/storage/processing_presets.py#L215) | Keep | `{"ml_evidence":{"enabled":false},"segmentation":{"padding":50,"max_area":null,"min_area":null,"max_width":null,"…":"<29 more keys>"},"preprocessing":{"crop_h":null,"crop_w":null,"crop_x":null,"crop_y":null,"…":"<7 more keys>"},"roi_refinement":{"method":"heuristic_v2b","model_ref":null,"max_iterations":5,"expansion_pixels":256,"…":"<29 more keys>"}}` |
| `compatibility` | `jsonb` · required · `'{}'::jsonb` | Revision-specific pipeline/data compatibility envelope validated when resolving presets. [read](../../Pelagia/storage/processing_presets.py#L230) · [write](../../Pelagia/storage/processing_presets.py#L215) | Keep | `{"scan_modes":[],"foreground_polarities":[]}` |
| `config_hash` | `text` · required | Digest of resolved settings, used for version identity, equality and provenance. [read](../../Pelagia/storage/project_preset_targets.py#L167) · [write](../../Pelagia/storage/processing_presets.py#L215) | Keep | `<hex 64 chars>` |
| `created_by_user_id` | `text` · nullable | Stable creation actor, where known, for audit and authorization history. [read](../../Pelagia/storage/processing_presets.py#L230) · [write](../../Pelagia/storage/processing_presets.py#L215) | Keep | `<uuid 356>` |
| `created_by_username` | `text` · required | Human-readable creation actor at write time, retained for historical interpretation. [read](../../Pelagia/storage/processing_presets.py#L230) · [write](../../Pelagia/storage/processing_presets.py#L215) | Keep | `<text 7 chars>` |
| `created_at` | `timestamp with time zone` · required · `now()` | Creation timestamp for ordering, provenance and record lifecycle. [read](../../Pelagia/storage/processing_presets.py#L230) | Keep | `2026-12-09T<time>` |

<details>
<summary>Redacted production row excerpt 1</summary>

```json
{
  "id": "<uuid 577>",
  "preset_id": "<uuid 628>",
  "project_id": "<uuid 2>",
  "revision_number": 1,
  "settings": {
    "ml_evidence": "<object with 1 keys>",
    "segmentation": "<object with 33 keys>",
    "preprocessing": "<object with 11 keys>",
    "roi_refinement": "<object with 33 keys>"
  },
  "compatibility": {
    "scan_modes": [],
    "foreground_polarities": []
  }
}
```

</details>

### project_preset_targets

Current project preset assignment.

**Decision** Keep. **Allocated** 48.00 KiB. **Estimated live rows** 1. **Redacted rows** 1 distinct examples from bounded probes.

**Schema and runtime** [0071_project_preset_targets.sql](../../Pelagia/storage/sql/migrations/0071_project_preset_targets.sql#L6) · [Read · set](../../Pelagia/storage/project_preset_targets.py#L71) · [Write · set](../../Pelagia/storage/project_preset_targets.py#L107)

**Primary key** `(project_id, target_key)`

<details>
<summary>PostgreSQL constraints</summary>

- `CHECK (((preset_id IS NULL) = (preset_revision_id IS NULL)))`
- `PRIMARY KEY (project_id, target_key)`
- `FOREIGN KEY (preset_revision_id, preset_id, project_id) REFERENCES processing_preset_revisions(id, preset_id, project_id) ON DELETE RESTRICT`
- `FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE RESTRICT`
- `CHECK ((revision >= 1))`
- `CHECK ((target_key = 'production'::text))`

</details>

| Column | Production type and default | Use and evidence | Decision | Production example |
| --- | --- | --- | --- | --- |
| `project_id` | `uuid` · required | Project ownership and isolation. Preserve the scoped join and lifecycle fence even where project membership can be inferred. [read](../../Pelagia/storage/project_preset_targets.py#L167) · [write](../../Pelagia/storage/project_preset_targets.py#L107) | Keep | `<uuid 2>` |
| `target_key` | `text` · required | Lookup/deduplication key for target within the owning scope. [read](../../Pelagia/storage/project_preset_targets.py#L167) · [write](../../Pelagia/storage/project_preset_targets.py#L107) | Keep | `production` |
| `preset_id` | `uuid` · nullable | Identity or link for preset within this record’s owning contract. [read](../../Pelagia/storage/project_preset_targets.py#L167) · [write](../../Pelagia/storage/project_preset_targets.py#L107) | Keep | `<uuid 630>` |
| `preset_revision_id` | `uuid` · nullable | Identity or link for preset revision within this record’s owning contract. [read](../../Pelagia/storage/project_preset_targets.py#L167) · [write](../../Pelagia/storage/project_preset_targets.py#L107) | Keep | `<uuid 197>` |
| `revision` | `bigint` · required | Recorded version used for optimistic concurrency, lifecycle checks or durable history. [read](../../Pelagia/storage/project_preset_targets.py#L71) · [write](../../Pelagia/storage/project_preset_targets.py#L107) | Keep | `3` |
| `updated_by_user_id` | `text` · nullable | Identity or link for updated by user within this record’s owning contract. [write](../../Pelagia/storage/project_preset_targets.py#L107) | Keep | `<uuid 356>` |
| `updated_by_username` | `text` · required | Historical actor label for the target assignment change. [write](../../Pelagia/storage/project_preset_targets.py#L107) | Keep | `<text 7 chars>` |
| `created_at` | `timestamp with time zone` · required · `now()` | Creation timestamp for ordering, provenance and record lifecycle. | Keep | `2026-12-10T<time>` |
| `updated_at` | `timestamp with time zone` · required · `now()` | Latest mutable state timestamp, used for freshness, version checks or listing. [write](../../Pelagia/storage/project_preset_targets.py#L123) | Keep | `2026-12-17T<time>` |

<details>
<summary>Redacted production row excerpt 1</summary>

```json
{
  "project_id": "<uuid 2>",
  "target_key": "production",
  "preset_id": "<uuid 630>",
  "preset_revision_id": "<uuid 197>"
}
```

</details>

### project_preset_target_history

Assignment history with actor and revision.

**Decision** Keep. **Allocated** 32.00 KiB. **Estimated live rows** 3. **Redacted rows** 3 distinct examples from bounded probes.

**Schema and runtime** [0071_project_preset_targets.sql](../../Pelagia/storage/sql/migrations/0071_project_preset_targets.sql#L27) · [Write · set](../../Pelagia/storage/project_preset_targets.py#L144)

**Primary key** `(project_id, target_key, revision)`

<details>
<summary>PostgreSQL constraints</summary>

- `CHECK (((preset_id IS NULL) = (preset_revision_id IS NULL)))`
- `PRIMARY KEY (project_id, target_key, revision)`
- `FOREIGN KEY (preset_revision_id, preset_id, project_id) REFERENCES processing_preset_revisions(id, preset_id, project_id) ON DELETE RESTRICT`
- `FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE RESTRICT`
- `CHECK ((revision >= 1))`
- `CHECK ((target_key = 'production'::text))`

</details>

| Column | Production type and default | Use and evidence | Decision | Production example |
| --- | --- | --- | --- | --- |
| `project_id` | `uuid` · required | Project ownership and isolation. Preserve the scoped join and lifecycle fence even where project membership can be inferred. [write](../../Pelagia/storage/project_preset_targets.py#L144) | Keep | `<uuid 2>` |
| `target_key` | `text` · required | Lookup/deduplication key for target within the owning scope. [write](../../Pelagia/storage/project_preset_targets.py#L144) | Keep | `production` |
| `revision` | `bigint` · required | Recorded version used for optimistic concurrency, lifecycle checks or durable history. [write](../../Pelagia/storage/project_preset_targets.py#L144) | Keep | `1` |
| `preset_id` | `uuid` · nullable | Identity or link for preset within this record’s owning contract. [write](../../Pelagia/storage/project_preset_targets.py#L144) | Keep | `<uuid 628>` |
| `preset_revision_id` | `uuid` · nullable | Identity or link for preset revision within this record’s owning contract. [write](../../Pelagia/storage/project_preset_targets.py#L144) | Keep | `<uuid 577>` |
| `updated_by_user_id` | `text` · nullable | Identity or link for updated by user within this record’s owning contract. [write](../../Pelagia/storage/project_preset_targets.py#L144) | Keep | `<uuid 356>` |
| `updated_by_username` | `text` · required | Historical actor label for the target assignment change. [write](../../Pelagia/storage/project_preset_targets.py#L144) | Keep | `<text 7 chars>` |
| `created_at` | `timestamp with time zone` · required · `now()` | Creation timestamp for ordering, provenance and record lifecycle. | Keep | `2026-12-10T<time>` |

<details>
<summary>Redacted production row excerpt 1</summary>

```json
{
  "project_id": "<uuid 2>",
  "target_key": "production",
  "revision": 1,
  "preset_id": "<uuid 628>"
}
```

</details>

### processing_runs

Versioned execution request and resolved configuration.

**Decision** Keep. **Allocated** 23.27 MiB. **Estimated live rows** 7,237. **Redacted rows** 6 distinct examples from bounded probes.

**Schema and runtime** [0042_processing_run_intents.sql](../../Pelagia/storage/sql/migrations/0042_processing_run_intents.sql#L9) · [Read · _provenance_rows](../../Pelagia/services/selection_products.py#L78) · [Write · freeze](../../Pelagia/storage/processing_runs.py#L99)

**Primary key** `(id)`

**Referenced by** [`processing_population_assets`](#processing_population_assets), [`processing_run_targets`](#processing_run_targets).

<details>
<summary>PostgreSQL constraints</summary>

- `UNIQUE (id, project_id)`
- `CHECK ((length(TRIM(BOTH FROM pipeline_version)) > 0))`
- `PRIMARY KEY (id)`
- `FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE RESTRICT`
- `UNIQUE (project_id, request_id)`
- `CHECK ((json_typeof(resolved_config) = 'object'::text))`

</details>

| Column | Production type and default | Use and evidence | Decision | Production example |
| --- | --- | --- | --- | --- |
| `id` | `uuid` · required · `gen_random_uuid()` | Stable identity of this row, used for API references, relationships or idempotent writes. [read](../../Pelagia/services/selection_products.py#L78) · [write](../../Pelagia/storage/processing_runs.py#L99) | Keep | `<uuid 719>` |
| `project_id` | `uuid` · required | Project ownership and isolation. Preserve the scoped join and lifecycle fence even where project membership can be inferred. [read](../../Pelagia/services/selection_products.py#L78) · [write](../../Pelagia/storage/processing_runs.py#L99) | Keep | `<uuid 2>` |
| `request_id` | `uuid` · required | Correlates and deduplicates an incoming operation under its owning scope. [read](../../Pelagia/storage/processing_runs.py#L109) · [write](../../Pelagia/storage/processing_runs.py#L99) | Keep | `<uuid 733>` |
| `pipeline_version` | `text` · required | Version of pipeline used to interpret or validate recorded inputs and outputs. [read](../../Pelagia/services/selection_products.py#L78) · [write](../../Pelagia/storage/processing_runs.py#L99) | Keep | `recipe-observation-projection.v1` |
| `resolved_config` | `json` · required | Exact settings resolved for a versioned processing run, including inherited defaults. [read](../../Pelagia/services/selection_products.py#L78) · [write](../../Pelagia/storage/processing_runs.py#L99) | Keep | `{"reuse":null,"preset":{"name":"<text 25 chars>","settings":"<object with 4 keys>","config_hash":"<hex 64 chars>","compatibility":"<object with 2 keys>","…":"<4 more keys>"},"projection":"recipe-observation-projection.v1","source_binding":{"id":"<uuid 666>","kind":"video","path":"<text 114 chars>","run_id":"<uuid 665>","…":"<4 more keys>"},"recipe_contract":"<text 35 chars>"}` |
| `config_hash` | `text` · required | Digest of resolved settings, used for version identity, equality and provenance. [read](../../Pelagia/storage/processing_runs.py#L109) · [write](../../Pelagia/storage/processing_runs.py#L99) | Keep | `<hex 64 chars>` |
| `created_at` | `timestamp with time zone` · required · `now()` | Creation timestamp for ordering, provenance and record lifecycle. [read](../../Pelagia/storage/processing_runs.py#L162) · [write](../../Pelagia/storage/recipe_observation_projection.py#L604) | Keep | `2026-12-09T<time>` |

<details>
<summary>Redacted production row excerpt 1</summary>

```json
{
  "id": "<uuid 719>",
  "project_id": "<uuid 2>",
  "request_id": "<uuid 733>",
  "pipeline_version": "recipe-observation-projection.v1",
  "resolved_config": {
    "reuse": null,
    "preset": "<object with 8 keys>",
    "projection": "recipe-observation-projection.v1",
    "source_binding": "<object with 8 keys>",
    "…": "<1 more keys>"
  }
}
```

</details>

### processing_run_targets

Frozen asset targets and source checksums for an execution.

**Decision** Keep. **Allocated** 3.53 MiB. **Estimated live rows** 7,237. **Redacted rows** 6 distinct examples from bounded probes.

**Schema and runtime** [0042_processing_run_intents.sql](../../Pelagia/storage/sql/migrations/0042_processing_run_intents.sql#L21) · [Read · freeze](../../Pelagia/storage/processing_runs.py#L119) · [Write · freeze](../../Pelagia/storage/processing_runs.py#L138)

**Primary key** `(processing_run_id, asset_id)`

**Referenced by** [`refinement_generations`](#refinement_generations), [`refinement_run_results`](#refinement_run_results).

<details>
<summary>PostgreSQL constraints</summary>

- `FOREIGN KEY (acquisition_run_id, project_id) REFERENCES runs(id, project_id) ON DELETE RESTRICT`
- `FOREIGN KEY (asset_id, project_id, acquisition_run_id) REFERENCES raw_assets(id, project_id, run_id) ON DELETE RESTRICT`
- `PRIMARY KEY (processing_run_id, asset_id)`
- `FOREIGN KEY (processing_run_id, project_id) REFERENCES processing_runs(id, project_id) ON DELETE CASCADE`
- `UNIQUE (processing_run_id, project_id, asset_id)`
- `CHECK ((source_size_bytes >= 0))`

</details>

| Column | Production type and default | Use and evidence | Decision | Production example |
| --- | --- | --- | --- | --- |
| `processing_run_id` | `uuid` · required | Binds the row to the versioned execution intent and its resolved settings. [read](../../Pelagia/storage/processing_runs.py#L119) · [write](../../Pelagia/storage/processing_runs.py#L138) | Keep | `<uuid 719>` |
| `project_id` | `uuid` · required | Project ownership and isolation. Preserve the scoped join and lifecycle fence even where project membership can be inferred. [read](../../Pelagia/services/asset_registrations.py#L558) · [write](../../Pelagia/storage/processing_runs.py#L138) | Keep | `<uuid 2>` |
| `asset_id` | `uuid` · required | Binds the row to the input/raw asset for lookup, coverage or project scope. [read](../../Pelagia/services/asset_registrations.py#L558) · [write](../../Pelagia/storage/processing_runs.py#L138) | Keep | `<uuid 666>` |
| `acquisition_run_id` | `uuid` · required | Binds the selected asset/observation to the original acquisition rather than the processing run. [read](../../Pelagia/storage/processing_runs.py#L186) · [write](../../Pelagia/storage/processing_runs.py#L138) | Keep | `<uuid 665>` |
| `source_checksum` | `text` · required | Frozen checksum/version of the input asset at the time it was selected. [read](../../Pelagia/storage/processing_runs.py#L186) · [write](../../Pelagia/storage/processing_runs.py#L138) | Keep | `<text 95 chars>` |
| `source_size_bytes` | `bigint` · required | Frozen source length, used with the checksum when validating acquisition or transfer identity. [read](../../Pelagia/storage/processing_runs.py#L186) · [write](../../Pelagia/storage/processing_runs.py#L138) | Keep | `4248842240` |
| `created_at` | `timestamp with time zone` · required · `now()` | Creation timestamp for ordering, provenance and record lifecycle. [read](../../Pelagia/storage/processing_runs.py#L186) · [write](../../Pelagia/storage/recipe_observation_projection.py#L614) | Keep | `2026-12-09T<time>` |

<details>
<summary>Redacted production row excerpt 1</summary>

```json
{
  "processing_run_id": "<uuid 719>",
  "project_id": "<uuid 2>",
  "asset_id": "<uuid 666>",
  "acquisition_run_id": "<uuid 665>"
}
```

</details>

### processing_recipe_checkpoints

Durable per-work-unit or frame commit, input binding, policy, product count and results. Reduce repeated config/source context with immutable references.

**Decision** Reference immutable configuration and acquisition context where safe. Keep unit publication and expected count together. **Allocated** 37.25 GiB. **Estimated live rows** 5,993,161. **Redacted rows** 14 distinct examples from bounded probes.

**Schema and runtime** [schema.sql](../../Pelagia/storage/sql/schema.sql#L1189) · [0051_processing_recipe_products.sql](../../Pelagia/storage/sql/migrations/0051_processing_recipe_products.sql#L3) · [Read · checkpoint](../../Pelagia/storage/preset_ml_evidence.py#L32) · [Write · publish](../../Pelagia/storage/processing_recipe_products.py#L396)

**Primary key** `(id)`

**Referenced by** [`classification_inference_batch_items`](#classification_inference_batch_items), [`classification_inference_batches`](#classification_inference_batches), [`preset_ml_handoff_units`](#preset_ml_handoff_units), [`processing_recipe_product_pairs`](#processing_recipe_product_pairs), [`processing_recipe_products`](#processing_recipe_products), [`recipe_observation_projection_checkpoints`](#recipe_observation_projection_checkpoints).

<details>
<summary>PostgreSQL constraints</summary>

- `FOREIGN KEY (asset_id) REFERENCES raw_assets(id) ON DELETE RESTRICT`
- `FOREIGN KEY (frame_id) REFERENCES frames(id) ON DELETE RESTRICT`
- `UNIQUE (id, project_id)`
- `CHECK ((jsonb_typeof(input_binding) = 'object'::text))`
- `FOREIGN KEY (job_id, project_id) REFERENCES processing_jobs(id, project_id) ON DELETE RESTRICT`
- `PRIMARY KEY (id)`
- `CHECK ((product_count >= 0))`
- `FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE RESTRICT`
- `UNIQUE (project_id, job_id, unit_key)`
- `CHECK ((publication_fingerprint ~ '^[0-9a-f]{64}$'::text))`
- `CHECK (((length(TRIM(BOTH FROM recipe_hash)) >= 1) AND (length(TRIM(BOTH FROM recipe_hash)) <= 256)))`
- `CHECK ((jsonb_typeof(result_metadata) = 'object'::text))`
- `FOREIGN KEY (run_id) REFERENCES runs(id) ON DELETE RESTRICT`
- `CHECK ((jsonb_typeof(storage_policy) = 'object'::text))`
- `CHECK (((length(TRIM(BOTH FROM unit_key)) >= 1) AND (length(TRIM(BOTH FROM unit_key)) <= 512)))`

</details>

| Column | Production type and default | Use and evidence | Decision | Production example |
| --- | --- | --- | --- | --- |
| `id` | `uuid` · required | Stable identity of this row, used for API references, relationships or idempotent writes. [read](../../Pelagia/storage/preset_ml_evidence.py#L32) · [write](../../Pelagia/storage/processing_recipe_products.py#L396) | Keep | `<uuid 631>` |
| `project_id` | `uuid` · required | Project ownership and isolation. Preserve the scoped join and lifecycle fence even where project membership can be inferred. [read](../../Pelagia/storage/preset_ml_evidence.py#L32) · [write](../../Pelagia/storage/processing_recipe_products.py#L396) | Keep | `<uuid 2>` |
| `job_id` | `uuid` · required | Queue/job identity for traceability, status or join to initiating work. [read](../../Pelagia/storage/preset_ml_evidence.py#L32) · [write](../../Pelagia/storage/processing_recipe_products.py#L396) | Keep | `<uuid 632>` |
| `frame_id` | `uuid` · required | Binds scientific results or status to their source frame. [read](../../Pelagia/storage/dashboard.py#L174) · [write](../../Pelagia/storage/processing_recipe_products.py#L396) | Keep | `<uuid 635>` |
| `asset_id` | `uuid` · required | Binds the row to the input/raw asset for lookup, coverage or project scope. [read](../../Pelagia/storage/dashboard.py#L838) · [write](../../Pelagia/storage/processing_recipe_products.py#L396) | Keep | `<uuid 634>` |
| `run_id` | `uuid` · required | Binds the record to its acquisition run or, for externally registered model artifacts, the Oracle run. [write](../../Pelagia/storage/processing_recipe_products.py#L396) | Keep | `<uuid 633>` |
| `unit_key` | `text` · required | Lookup and deduplication key for a job work unit. The value can encode frame scope. [read](../../Pelagia/storage/recipe_stage_reuse.py#L231) · [write](../../Pelagia/storage/processing_recipe_products.py#L396) | Keep | `<text 16 chars>` |
| `recipe_hash` | `text` · required | Binds publication and reuse to exact recipe settings. [read](../../Pelagia/storage/recipe_observation_projection.py#L387) · [write](../../Pelagia/storage/processing_recipe_products.py#L396) | Keep | `<hex 64 chars>` |
| `publication_fingerprint` | `text` · required | Binds immutable inputs, policy, metadata and products to one publication for replay verification. [write](../../Pelagia/storage/processing_recipe_products.py#L396) | Keep | `<hex 64 chars>` |
| `input_binding` | `jsonb` · required | Freezes the input frame, codec and source provenance. Store repeated source context by immutable reference only where exact. [read](../../Pelagia/storage/recipe_observation_projection.py#L387) · [write](../../Pelagia/storage/processing_recipe_products.py#L396) | Compact | `{"dtype":"<text 3 chars>","shape":[2048,2048],"format":"jpg","run_id":"<uuid 633>","asset_id":"<uuid 634>","encoding":"jpg","frame_id":"<uuid 635>","payload_ref":"<hex 64 chars>","…":"<1 more keys>"}` |
| `storage_policy` | `jsonb` · required | Resolved frame/ROI/mask encoding and quality at publication. Dedup repeated immutable policies and retain the policy binding. [write](../../Pelagia/storage/processing_recipe_products.py#L396) | Compact | `{"mask":{"quality":null,"encoding":"zstd"},"frame":{"quality":75,"encoding":"jpg"},"auxiliary":{"quality":null,"encoding":"zstd"},"large_roi":{"quality":75,"encoding":"jpg"},"small_roi":{"quality":75,"encoding":"jpg"},"project_id":"<uuid 2>","large_roi_min_pixels":1000}` |
| `result_metadata` | `jsonb` · required · `'{}'::jsonb` | Per-checkpoint stage counts plus contract and settings. Move repeated settings to an immutable revision while keeping counts and checkpoint-specific results. [read](../../Pelagia/storage/recipe_observation_projection.py#L387) · [write](../../Pelagia/storage/processing_recipe_products.py#L396) | Compact | `{"counts":{"source_component_count":447,"refined_detection_count":8,"filtered_candidate_count":8,"recorded_detection_count":8,"…":"<6 more keys>"},"stages":["<text 13 chars>","<text 12 chars>","<text 14 chars>"],"contract":"<text 35 chars>","settings":{"ml_evidence":"<object with 1 keys>","segmentation":"<object with 33 keys>","preprocessing":"<object with 11 keys>","roi_refinement":"<object with 33 keys>"},"source_binding":{"id":"<uuid 634>","kind":"video","path":"<text 138 chars>","run_id":"<uuid 633>","…":"<4 more keys>"},"execution_input":{"kind":"registered_source_decoded_grayscale","dtype":"<text 3 chars>","shape":[2048,2048],"decoder":"<object with 2 keys>","…":"<10 more keys>"},"source_revision":{"root":"<object with 5 keys>","manifest_sha256":"<hex 64 chars>","support_members":[]},"preset_revision_id":"<uuid 577>","…":"<7 more keys>"}` |
| `product_count` | `integer` · required | Expected complete product count. Hydration uses it to reject incomplete checkpoints. [read](../../Pelagia/storage/recipe_stage_reuse.py#L268) · [write](../../Pelagia/storage/processing_recipe_products.py#L396) | Keep | `35` |
| `completed_at` | `timestamp with time zone` · required · `now()` | Time the work unit or record reached its completed state. [read](../../Pelagia/storage/dashboard.py#L174) | Keep | `2026-12-10T<time>` |
| `created_at` | `timestamp with time zone` · required · `now()` | Creation timestamp for ordering, provenance and record lifecycle. | Keep | `2026-12-10T<time>` |

<details>
<summary>Redacted production row excerpt 1</summary>

```json
{
  "id": "<uuid 631>",
  "project_id": "<uuid 2>",
  "job_id": "<uuid 632>",
  "frame_id": "<uuid 635>",
  "input_binding": {
    "dtype": "<text 3 chars>",
    "shape": [
      2048,
      2048
    ],
    "format": "jpg",
    "run_id": "<uuid 633>",
    "…": "<5 more keys>"
  },
  "storage_policy": {
    "mask": "<object with 2 keys>",
    "frame": "<object with 2 keys>",
    "auxiliary": "<object with 2 keys>",
    "large_roi": "<object with 2 keys>",
    "…": "<3 more keys>"
  },
  "result_metadata": {
    "counts": "<object with 10 keys>",
    "stages": "<array excerpt>",
    "contract": "<text 35 chars>",
    "settings": "<object with 4 keys>",
    "…": "<11 more keys>"
  }
}
```

</details>

### processing_recipe_products

Checkpoint product identities, payload descriptors and per-plane metadata. Factor ROI-pair metadata and optional preview products.

**Decision** Finish the existing lossless pair backfill where eligible. Keep unpaired or non-equivalent siblings self-contained. **Allocated** 4,937.72 GiB. **Estimated live rows** 1,720,775,966. **Redacted rows** 14 distinct examples from bounded probes.

**Schema and runtime** [schema.sql](../../Pelagia/storage/sql/schema.sql#L1212) · [0051_processing_recipe_products.sql](../../Pelagia/storage/sql/migrations/0051_processing_recipe_products.sql#L26) · [Read · observations_by_checkpoint](../../Pelagia/storage/preset_ml_evidence.py#L84) · [Write · _insert_products](../../Pelagia/storage/processing_recipe_products.py#L448)

**Primary key** `(id)`

<details>
<summary>PostgreSQL constraints</summary>

- `UNIQUE (checkpoint_id, product_key)`
- `FOREIGN KEY (checkpoint_id, project_id) REFERENCES processing_recipe_checkpoints(id, project_id) ON DELETE RESTRICT`
- `CHECK ((jsonb_typeof(descriptor) = 'object'::text))`
- `CHECK ((jsonb_typeof(metadata) = 'object'::text))`
- `FOREIGN KEY (pair_id, project_id, checkpoint_id) REFERENCES processing_recipe_product_pairs(id, project_id, checkpoint_id) ON DELETE RESTRICT NOT VALID`
- `PRIMARY KEY (id)`
- `CHECK (((length(TRIM(BOTH FROM product_key)) >= 1) AND (length(TRIM(BOTH FROM product_key)) <= 512)))`
- `FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE RESTRICT`
- `CHECK (((length(TRIM(BOTH FROM role)) >= 1) AND (length(TRIM(BOTH FROM role)) <= 128)))`

</details>

| Column | Production type and default | Use and evidence | Decision | Production example |
| --- | --- | --- | --- | --- |
| `id` | `uuid` · required | Stable identity of this row, used for API references, relationships or idempotent writes. [read](../../Pelagia/storage/preset_ml_evidence.py#L84) · [write](../../Pelagia/storage/processing_recipe_products.py#L597) | Keep | `<uuid 701>` |
| `project_id` | `uuid` · required | Project ownership and isolation. Preserve the scoped join and lifecycle fence even where project membership can be inferred. [read](../../Pelagia/storage/preset_ml_evidence.py#L84) · [write](../../Pelagia/storage/processing_recipe_products.py#L597) | Keep | `<uuid 2>` |
| `checkpoint_id` | `uuid` · required | Which immutable work-unit checkpoint owns the output or completion marker. [read](../../Pelagia/storage/preset_ml_evidence.py#L84) · [write](../../Pelagia/storage/processing_recipe_products.py#L597) | Keep | `<uuid 703>` |
| `product_key` | `text` · required | Stable logical product address within a checkpoint. Image and mask siblings have distinct keys and can carry distinct payloads. [read](../../Pelagia/storage/recipe_stage_reuse.py#L245) · [write](../../Pelagia/storage/processing_recipe_products.py#L448) | Keep | `refined/66/image` |
| `role` | `text` · required | Selects product class for worker replay, preview and paginated product reads. Verify all key prefixes before deriving it. [write](../../Pelagia/storage/processing_recipe_products.py#L448) | Keep | `refined_roi_image` |
| `descriptor` | `jsonb` · required | Canonical per-plane codec, shape, payload key and byte envelope. Keep image and mask descriptors separate. [read](../../Pelagia/storage/preset_ml_evidence.py#L84) · [write](../../Pelagia/storage/processing_recipe_products.py#L448) | Keep | `{"dtype":"<text 3 chars>","shape":[119,143],"format":"jpg","sha256":"<hex 64 chars>","quality":75,"encoding":"jpg","byte_count":17017,"payload_ref":"<hex 64 chars>","…":"<1 more keys>"}` |
| `metadata` | `jsonb` · required · `'{}'::jsonb` | Historical inline or unpaired product metadata. The reader hydrates paired metadata with COALESCE. Keep singletons and unequal siblings readable. [read](../../Pelagia/storage/processing_recipe_products.py#L544) · [write](../../Pelagia/storage/processing_recipe_products.py#L448) | Compact | `{"area":1156.5,"bbox":[1587,1837,79,"…"],"method":"heuristic_v2b","seed_id":null,"frame_id":"<uuid 702>","crop_bbox":[1556,1798,143,"…"],"perimeter":368.0904002189636,"centroid_x":1627.0022831050228,"…":"<12 more keys>"}` |
| `created_at` | `timestamp with time zone` · required · `now()` | Creation timestamp for ordering, provenance and record lifecycle. | Keep | `2026-12-10T<time>` |
| `pair_id` | `uuid` · nullable | Project/checkpoint-scoped pointer to shared immutable metadata. Null preserves unpaired or pre-backfill records. [read](../../Pelagia/storage/recipe_stage_reuse.py#L245) · [write](../../Pelagia/storage/processing_recipe_products.py#L597) | Keep | NULL in sample |

<details>
<summary>Redacted production row excerpt 1</summary>

```json
{
  "id": "<uuid 701>",
  "project_id": "<uuid 2>",
  "checkpoint_id": "<uuid 703>",
  "product_key": "refined/66/image",
  "descriptor": {
    "dtype": "<text 3 chars>",
    "shape": [
      119,
      143
    ],
    "format": "jpg",
    "sha256": "<hex 64 chars>",
    "…": "<5 more keys>"
  },
  "metadata": {
    "area": 1156.5,
    "bbox": "<array excerpt>",
    "method": "heuristic_v2b",
    "seed_id": null,
    "…": "<16 more keys>"
  }
}
```

</details>

### recipe_observation_projection_checkpoints

Checkpoint-to-generation completion marker and expected observation count for safe replay and evidence coverage.

**Decision** Keep. **Allocated** 1.39 GiB. **Estimated live rows** 5,993,087. **Redacted rows** 14 distinct examples from bounded probes.

**Schema and runtime** [0056_recipe_observation_projection_markers.sql](../../Pelagia/storage/sql/migrations/0056_recipe_observation_projection_markers.sql#L4) · [Read · checkpoint](../../Pelagia/storage/preset_ml_evidence.py#L32) · [Write · project_checkpoint](../../Pelagia/storage/recipe_observation_projection.py#L187)

**Primary key** `(checkpoint_id, project_id)`

<details>
<summary>PostgreSQL constraints</summary>

- `FOREIGN KEY (checkpoint_id, project_id) REFERENCES processing_recipe_checkpoints(id, project_id) ON DELETE RESTRICT`
- `FOREIGN KEY (generation_id, project_id) REFERENCES refinement_generations(id, project_id) ON DELETE RESTRICT`
- `CHECK ((observation_count >= 0))`
- `CHECK (((eligible AND (generation_id IS NOT NULL)) OR ((NOT eligible) AND (generation_id IS NULL))))`
- `PRIMARY KEY (checkpoint_id, project_id)`

</details>

| Column | Production type and default | Use and evidence | Decision | Production example |
| --- | --- | --- | --- | --- |
| `checkpoint_id` | `uuid` · required | Which immutable work-unit checkpoint owns the output or completion marker. [read](../../Pelagia/storage/preset_ml_evidence.py#L32) · [write](../../Pelagia/storage/recipe_observation_projection.py#L187) | Keep | `<uuid 873>` |
| `project_id` | `uuid` · required | Project ownership and isolation. Preserve the scoped join and lifecycle fence even where project membership can be inferred. [read](../../Pelagia/storage/preset_ml_evidence.py#L32) · [write](../../Pelagia/storage/recipe_observation_projection.py#L187) | Keep | `<uuid 2>` |
| `generation_id` | `uuid` · nullable | Which immutable refinement generation produced or owns the record. [read](../../Pelagia/storage/preset_ml_evidence.py#L32) · [write](../../Pelagia/storage/recipe_observation_projection.py#L187) | Keep | `<uuid 874>` |
| `eligible` | `boolean` · required | Eligible flag in the owning workflow. See table constraints and callers for transitions. [read](../../Pelagia/storage/preset_ml_evidence.py#L32) · [write](../../Pelagia/storage/recipe_observation_projection.py#L187) | Keep | `true` |
| `observation_count` | `integer` · required | Observation count for coverage, progress or reconciliation. The underlying rows remain the source where the count is derived. [read](../../Pelagia/storage/preset_ml_evidence.py#L32) · [write](../../Pelagia/storage/recipe_observation_projection.py#L187) | Keep | `165` |
| `projected_at` | `timestamp with time zone` · required · `now()` | Timestamp of projected for ordering, freshness or audit. | Keep | `2026-12-09T<time>` |

<details>
<summary>Redacted production row excerpt 1</summary>

```json
{
  "checkpoint_id": "<uuid 873>",
  "project_id": "<uuid 2>",
  "generation_id": "<uuid 874>",
  "eligible": true
}
```

</details>

### refinement_generations

Immutable generation identity, asset binding and fingerprint.

**Decision** Keep. **Allocated** 4.17 MiB. **Estimated live rows** 5,973. **Redacted rows** 6 distinct examples from bounded probes.

**Schema and runtime** [0043_refinement_generations.sql](../../Pelagia/storage/sql/migrations/0043_refinement_generations.sql#L30) · [Read · assets](../../Pelagia/storage/processing_readiness.py#L15) · [Write · submit](../../Pelagia/services/refinement_runs.py#L257)

**Primary key** `(id)`

**Referenced by** [`preferred_refinement_revisions`](#preferred_refinement_revisions), [`preset_ml_handoff_units`](#preset_ml_handoff_units), [`recipe_analysis_reuse_consumers`](#recipe_analysis_reuse_consumers), [`recipe_analysis_reuse_index`](#recipe_analysis_reuse_index), [`recipe_observation_projection_checkpoints`](#recipe_observation_projection_checkpoints), [`refinement_generation_inputs`](#refinement_generation_inputs), [`refinement_run_results`](#refinement_run_results), [`versioned_refined_rois`](#versioned_refined_rois).

<details>
<summary>PostgreSQL constraints</summary>

- `UNIQUE (id, project_id, asset_id)`
- `UNIQUE (id, project_id)`
- `FOREIGN KEY (job_id, project_id) REFERENCES processing_jobs(id, project_id) ON DELETE RESTRICT`
- `PRIMARY KEY (id)`
- `FOREIGN KEY (processing_run_id, project_id, asset_id) REFERENCES processing_run_targets(processing_run_id, project_id, asset_id) ON DELETE RESTRICT`
- `FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE RESTRICT`

</details>

| Column | Production type and default | Use and evidence | Decision | Production example |
| --- | --- | --- | --- | --- |
| `id` | `uuid` · required · `gen_random_uuid()` | Stable identity of this row, used for API references, relationships or idempotent writes. [read](../../Pelagia/storage/processing_readiness.py#L15) · [write](../../Pelagia/services/refinement_runs.py#L257) | Keep | `<uuid 907>` |
| `project_id` | `uuid` · required | Project ownership and isolation. Preserve the scoped join and lifecycle fence even where project membership can be inferred. [read](../../Pelagia/storage/processing_readiness.py#L15) · [write](../../Pelagia/services/refinement_runs.py#L257) | Keep | `<uuid 2>` |
| `asset_id` | `uuid` · required | Binds the row to the input/raw asset for lookup, coverage or project scope. [read](../../Pelagia/services/selection_products.py#L78) · [write](../../Pelagia/storage/recipe_observation_projection.py#L421) | Keep | `<uuid 909>` |
| `processing_run_id` | `uuid` · required | Binds the row to the versioned execution intent and its resolved settings. [read](../../Pelagia/services/selection_products.py#L78) · [write](../../Pelagia/services/refinement_runs.py#L590) | Keep | `<uuid 910>` |
| `job_id` | `uuid` · nullable | Queue/job identity for traceability, status or join to initiating work. [read](../../Pelagia/storage/processing_readiness.py#L15) · [write](../../Pelagia/services/refinement_runs.py#L257) | Keep | `<uuid 908>` |
| `fingerprint` | `text` · required | Stable equivalence signature for versioned inputs, rules or scientific output. [read](../../Pelagia/services/selection_products.py#L78) · [write](../../Pelagia/services/refinement_runs.py#L590) | Keep | `<hex 64 chars>` |
| `created_at` | `timestamp with time zone` · required · `now()` | Creation timestamp for ordering, provenance and record lifecycle. [read](../../Pelagia/storage/refinement_generations.py#L94) · [write](../../Pelagia/storage/recipe_observation_projection.py#L634) | Keep | `2026-12-09T<time>` |
| `completed_at` | `timestamp with time zone` · nullable | Time the work unit or record reached its completed state. [read](../../Pelagia/storage/recipe_stage_reuse.py#L72) · [write](../../Pelagia/storage/refinement_generations.py#L291) | Keep | `2026-12-10T<time>` |

<details>
<summary>Redacted production row excerpt 1</summary>

```json
{
  "id": "<uuid 907>",
  "project_id": "<uuid 2>",
  "asset_id": "<uuid 909>",
  "processing_run_id": "<uuid 910>"
}
```

</details>

### refinement_generation_inputs

Generation input or lineage anchor with frozen record and payload references. Preserve the identity and exact input binding, investigate shared descriptors.

**Decision** Keep immutable input/seed identity and typed reference discovery. Prototype shared candidate descriptors. **Allocated** 607.00 GiB. **Estimated live rows** 424,890,483. **Redacted rows** 14 distinct examples from bounded probes.

**Schema and runtime** [0043_refinement_generations.sql](../../Pelagia/storage/sql/migrations/0043_refinement_generations.sql#L68) · [Read · _freeze_history_in_cursor](../../Pelagia/storage/scientific_selections.py#L111) · [Write · _store_inputs](../../Pelagia/services/refinement_runs.py#L602)

**Primary key** `(generation_id, candidate_id)`

**Referenced by** [`versioned_refined_rois`](#versioned_refined_rois).

<details>
<summary>PostgreSQL constraints</summary>

- `UNIQUE (generation_id, project_id, candidate_id)`
- `FOREIGN KEY (generation_id, project_id) REFERENCES refinement_generations(id, project_id) ON DELETE RESTRICT`
- `PRIMARY KEY (generation_id, candidate_id)`

</details>

| Column | Production type and default | Use and evidence | Decision | Production example |
| --- | --- | --- | --- | --- |
| `generation_id` | `uuid` · required | Which immutable refinement generation produced or owns the record. [read](../../Pelagia/storage/scientific_selections.py#L111) · [write](../../Pelagia/services/refinement_runs.py#L602) | Keep | `<uuid 890>` |
| `project_id` | `uuid` · required | Project ownership and isolation. Preserve the scoped join and lifecycle fence even where project membership can be inferred. [read](../../Pelagia/storage/scientific_selections.py#L111) · [write](../../Pelagia/services/refinement_runs.py#L602) | Keep | `<uuid 2>` |
| `candidate_id` | `uuid` · required | Candidate/seed identity used as the generation input, including synthetic recipe anchors. [read](../../Pelagia/storage/scientific_selections.py#L111) · [write](../../Pelagia/services/refinement_runs.py#L602) | Keep | `<uuid 889>` |
| `frame_id` | `uuid` · required | Binds scientific results or status to their source frame. [read](../../Pelagia/storage/refinement_generations.py#L120) · [write](../../Pelagia/services/refinement_runs.py#L602) | Keep | `<uuid 888>` |
| `record` | `jsonb` · required | Frozen candidate context, including recipe seed descriptors or explicit refined fallback. Keep lineage and normalize descriptor copies only with exact binding. [read](../../Pelagia/storage/recipe_observation_projection.py#L989) · [write](../../Pelagia/services/refinement_runs.py#L602) | Compact | `{"run_id":"<uuid 887>","frame_id":"<uuid 888>","roi_index":243,"projection":"recipe-observation-projection.v1","source_seed_id":null,"candidate_descriptor":{"dtype":"<text 3 chars>","shape":[126,117],"format":"jpg","sha256":"<hex 64 chars>","…":"<5 more keys>"},"candidate_product_key":"<text 19 chars>","candidate_mask_descriptor":{"dtype":"<text 3 chars>","shape":[126,117],"format":"zstd_ndarray_c_order","sha256":"<hex 64 chars>","…":"<5 more keys>"},"…":"<1 more keys>"}` |
| `roi_payload_ref` | `text` · required | Typed candidate input image locator, used by payload inventory and readers. Normalize the JSON copy while preserving the typed access path. [read](../../Pelagia/storage/project_archive_inventory.py#L358) · [write](../../Pelagia/services/refinement_runs.py#L602) | Keep | `<hex 64 chars>` |
| `mask_payload_ref` | `text` · nullable | Typed candidate input mask locator, used by payload inventory and readers. Preserve the seed/fallback distinction. [read](../../Pelagia/storage/scientific_selections.py#L111) · [write](../../Pelagia/services/refinement_runs.py#L602) | Keep | `<hex 64 chars>` |
| `created_at` | `timestamp with time zone` · required · `now()` | Creation timestamp for ordering, provenance and record lifecycle. [read](../../Pelagia/storage/recipe_observation_projection.py#L989) · [write](../../Pelagia/storage/recipe_observation_projection.py#L917) | Keep | `2026-12-10T<time>` |

<details>
<summary>Redacted production row excerpt 1</summary>

```json
{
  "generation_id": "<uuid 890>",
  "project_id": "<uuid 2>",
  "candidate_id": "<uuid 889>",
  "frame_id": "<uuid 888>",
  "record": {
    "run_id": "<uuid 887>",
    "frame_id": "<uuid 888>",
    "roi_index": 243,
    "projection": "recipe-observation-projection.v1",
    "…": "<5 more keys>"
  }
}
```

</details>

### versioned_refined_rois

Canonical Review observation identity, lineage, typed geometry/measurements, payload accessors and copied recipe descriptors. Retain identity and hot filter columns.

**Decision** Keep stable observation and indexed Review fields. Finish the exact descriptor backfill, then audit copied refinement audit JSON. **Allocated** 1,835.30 GiB. **Estimated live rows** 425,512,711. **Redacted rows** 14 distinct examples from bounded probes.

**Schema and runtime** [0043_refinement_generations.sql](../../Pelagia/storage/sql/migrations/0043_refinement_generations.sql#L86) · [Read · _live_identities](../../Pelagia/storage/project_search.py#L20) · [Write · _insert_projected_observations](../../Pelagia/storage/recipe_observation_projection.py#L935)

**Primary key** `(id)`

**Referenced by** [`classification_evidence`](#classification_evidence), [`classification_inference_batch_items`](#classification_inference_batch_items), [`observation_review_assertions`](#observation_review_assertions), [`observation_tag_assertions`](#observation_tag_assertions), [`project_finalization_observations`](#project_finalization_observations), [`review_collection_members`](#review_collection_members), [`roi_interchange_items`](#roi_interchange_items), [`roi_label_annotations`](#roi_label_annotations), [`scientific_selection_observations`](#scientific_selection_observations).

<details>
<summary>PostgreSQL constraints</summary>

- `UNIQUE (generation_id, input_candidate_id, roi_index)`
- `FOREIGN KEY (generation_id, project_id, input_candidate_id) REFERENCES refinement_generation_inputs(generation_id, project_id, candidate_id) ON DELETE RESTRICT`
- `TRIGGER DEFERRABLE INITIALLY DEFERRED`
- `UNIQUE (id, project_id, generation_id)`
- `UNIQUE (id, project_id)`
- `FOREIGN KEY (import_generation_id, project_id) REFERENCES roi_interchange_generations(id, project_id) ON DELETE RESTRICT`
- `FOREIGN KEY (generation_id, project_id, asset_id) REFERENCES refinement_generations(id, project_id, asset_id) ON DELETE RESTRICT`
- `CHECK ((((import_generation_id IS NULL) AND (asset_id IS NOT NULL) AND (input_candidate_id IS NOT NULL) AND (acquisition_run_id IS NOT NULL) AND (frame_id IS NOT NULL) AND (bbox_x IS NOT NULL) AND (bbox_y IS NOT NULL) AND (bbox_w IS NOT NULL) AND (bbox_h IS NOT NULL)) OR ((import_generation_id IS NOT NULL) AND (generation_id = import_generation_id) AND (asset_id IS NULL) AND (input_candidate_id IS NULL) AND (acquisition_run_id IS NULL) AND (frame_id IS NULL) AND (((bbox_x IS NULL) AND (bbox_y IS NULL) AND (bbox_w IS NULL) AND (bbox_h IS NULL)) OR ((bbox_x IS NOT NULL) AND (bbox_y IS NOT NULL) AND (bbox_w > 0) AND (bbox_h > 0))))))`
- `PRIMARY KEY (id)`

</details>

| Column | Production type and default | Use and evidence | Decision | Production example |
| --- | --- | --- | --- | --- |
| `id` | `uuid` · required · `gen_random_uuid()` | Stable identity of this row, used for API references, relationships or idempotent writes. [read](../../Pelagia/storage/observation_visibility.py#L23) · [write](../../Pelagia/storage/recipe_observation_projection.py#L935) | Keep | `<uuid 1143>` |
| `project_id` | `uuid` · required | Project ownership and isolation. Preserve the scoped join and lifecycle fence even where project membership can be inferred. [read](../../Pelagia/storage/observation_visibility.py#L23) · [write](../../Pelagia/storage/recipe_observation_projection.py#L935) | Keep | `<uuid 2>` |
| `generation_id` | `uuid` · required | Which immutable refinement generation produced or owns the record. [read](../../Pelagia/services/selection_products.py#L61) · [write](../../Pelagia/storage/recipe_observation_projection.py#L935) | Keep | `<uuid 1149>` |
| `asset_id` | `uuid` · nullable | Binds the row to the input/raw asset for lookup, coverage or project scope. [read](../../Pelagia/services/selection_products.py#L61) · [write](../../Pelagia/storage/recipe_observation_projection.py#L935) | Keep | `<uuid 1144>` |
| `input_candidate_id` | `uuid` · nullable | Binds the observation to its scoped generation input and seed lineage. Synthetic anchors are meaningful for recipe observations. [read](../../Pelagia/services/selection_products.py#L61) · [write](../../Pelagia/storage/recipe_observation_projection.py#L935) | Keep | `<uuid 1151>` |
| `acquisition_run_id` | `uuid` · nullable | Binds the selected asset/observation to the original acquisition rather than the processing run. [read](../../Pelagia/storage/refinement_generations.py#L359) · [write](../../Pelagia/storage/recipe_observation_projection.py#L935) | Keep | `<uuid 1150>` |
| `frame_id` | `uuid` · nullable | Binds scientific results or status to their source frame. [read](../../Pelagia/services/selection_products.py#L61) · [write](../../Pelagia/storage/recipe_observation_projection.py#L935) | Keep | `<uuid 1145>` |
| `roi_index` | `integer` · required | ROI ordinal within the source frame and scientific processing result. [read](../../Pelagia/storage/preset_ml_evidence.py#L84) · [write](../../Pelagia/storage/recipe_observation_projection.py#L935) | Keep | `19` |
| `bbox_x` | `integer` · nullable | Pixel left x coordinate of the object bounding box. Keep separate coordinate and geometry semantics. [read](../../Pelagia/services/selection_products.py#L61) · [write](../../Pelagia/storage/recipe_observation_projection.py#L935) | Keep | `1400` |
| `bbox_y` | `integer` · nullable | Pixel top y coordinate of the object bounding box. Keep separate coordinate and geometry semantics. [read](../../Pelagia/services/selection_products.py#L61) · [write](../../Pelagia/storage/recipe_observation_projection.py#L935) | Keep | `1952` |
| `bbox_w` | `integer` · nullable | Pixel width of the object bounding box. Keep separate coordinate and geometry semantics. [read](../../Pelagia/services/selection_products.py#L61) · [write](../../Pelagia/storage/recipe_observation_projection.py#L935) | Keep | `34` |
| `bbox_h` | `integer` · nullable | Pixel height of the object bounding box. Keep separate coordinate and geometry semantics. [read](../../Pelagia/services/selection_products.py#L61) · [write](../../Pelagia/storage/recipe_observation_projection.py#L935) | Keep | `55` |
| `crop_bbox_x` | `integer` · nullable | Pixel left x coordinate of the actual stored crop. Keep separate coordinate and geometry semantics. [read](../../Pelagia/storage/refinement_generations.py#L359) · [write](../../Pelagia/storage/recipe_observation_projection.py#L935) | Keep | `1351` |
| `crop_bbox_y` | `integer` · nullable | Pixel top y coordinate of the actual stored crop. Keep separate coordinate and geometry semantics. [read](../../Pelagia/storage/refinement_generations.py#L359) · [write](../../Pelagia/storage/recipe_observation_projection.py#L935) | Keep | `1932` |
| `crop_bbox_w` | `integer` · nullable | Pixel width of the actual stored crop. Keep separate coordinate and geometry semantics. [read](../../Pelagia/storage/refinement_generations.py#L359) · [write](../../Pelagia/storage/recipe_observation_projection.py#L935) | Keep | `123` |
| `crop_bbox_h` | `integer` · nullable | Pixel height of the actual stored crop. Keep separate coordinate and geometry semantics. [read](../../Pelagia/storage/refinement_generations.py#L359) · [write](../../Pelagia/storage/recipe_observation_projection.py#L935) | Keep | `116` |
| `area` | `double precision` · nullable | Object area measured on the segmentation/refinement result. [read](../../Pelagia/services/selection_products.py#L31) · [write](../../Pelagia/storage/recipe_observation_projection.py#L935) | Keep | `461.5` |
| `perimeter` | `double precision` · nullable | Object boundary length from the declared measurement method. [read](../../Pelagia/storage/refinement_generations.py#L359) · [write](../../Pelagia/storage/recipe_observation_projection.py#L935) | Keep | `280.977702498436` |
| `major_axis_length` | `double precision` · nullable | Length of the principal object axis for morphology and Review filtering. [read](../../Pelagia/storage/refinement_generations.py#L359) · [write](../../Pelagia/storage/recipe_observation_projection.py#L935) | Keep | `49.873008728027344` |
| `minor_axis_length` | `double precision` · nullable | Length of the secondary object axis for morphology and Review filtering. [read](../../Pelagia/storage/refinement_generations.py#L359) · [write](../../Pelagia/storage/recipe_observation_projection.py#L935) | Keep | `25.39995765686035` |
| `centroid_x` | `double precision` · nullable | Object centroid x coordinate. [read](../../Pelagia/storage/refinement_generations.py#L359) · [write](../../Pelagia/storage/recipe_observation_projection.py#L935) | Keep | `1414.7396551724137` |
| `centroid_y` | `double precision` · nullable | Object centroid y coordinate. [read](../../Pelagia/storage/refinement_generations.py#L359) · [write](../../Pelagia/storage/recipe_observation_projection.py#L935) | Keep | `1983.6189655172413` |
| `major_axis_center_x` | `double precision` · nullable | X coordinate of the fitted major-axis center. [read](../../Pelagia/storage/refinement_generations.py#L359) · [write](../../Pelagia/storage/recipe_observation_projection.py#L935) | Keep | `1343.4218778740317` |
| `major_axis_center_y` | `double precision` · nullable | Y coordinate of the fitted major-axis center. [read](../../Pelagia/storage/refinement_generations.py#L359) · [write](../../Pelagia/storage/recipe_observation_projection.py#L935) | Keep | `1948.5925504264037` |
| `major_axis_orientation_degrees` | `double precision` · nullable | Undirected principal-axis orientation in degrees. [read](../../Pelagia/storage/refinement_generations.py#L359) · [write](../../Pelagia/storage/recipe_observation_projection.py#L935) | Keep | `114.54704954971254` |
| `major_axis_direction_degrees` | `double precision` · nullable | Directed major-axis angle in degrees, distinct from the undirected orientation. [read](../../Pelagia/storage/refinement_generations.py#L359) · [write](../../Pelagia/storage/recipe_observation_projection.py#L935) | Keep | `294.54704954971254` |
| `min_gray_value` | `integer` · nullable | Minimum grayscale intensity measured for the object. [read](../../Pelagia/storage/refinement_generations.py#L359) · [write](../../Pelagia/storage/recipe_observation_projection.py#L935) | Keep | `0` |
| `mean_gray_value` | `double precision` · nullable | Mean grayscale intensity measured for the object. [read](../../Pelagia/storage/refinement_generations.py#L359) · [write](../../Pelagia/storage/recipe_observation_projection.py#L935) | Keep | `59.717241379310344` |
| `roi_payload_ref` | `text` · nullable | Roi plane/output. Stored payload locator used for loading, archive inventory and reference-aware cleanup. [read](../../Pelagia/storage/scientific_selections.py#L111) · [write](../../Pelagia/storage/recipe_observation_projection.py#L935) | Keep | `<hex 64 chars>` |
| `mask_payload_ref` | `text` · nullable | Mask plane/output. Stored payload locator used for loading, archive inventory and reference-aware cleanup. [read](../../Pelagia/storage/scientific_selections.py#L111) · [write](../../Pelagia/storage/recipe_observation_projection.py#L935) | Keep | `<hex 64 chars>` |
| `roi_payload_bytes` | `bigint` · nullable | Roi plane/output. Encoded byte length used for integrity, transfer or storage accounting. [read](../../Pelagia/storage/project_archive_inventory.py#L343) · [write](../../Pelagia/storage/recipe_observation_projection.py#L935) | Keep | `2953` |
| `mask_payload_bytes` | `bigint` · nullable | Mask plane/output. Encoded byte length used for integrity, transfer or storage accounting. [read](../../Pelagia/storage/project_archive_inventory.py#L343) · [write](../../Pelagia/storage/recipe_observation_projection.py#L935) | Keep | `311` |
| `roi_encoding` | `text` · nullable | Roi plane/output. Codec used to encode/decode the underlying bytes. [read](../../Pelagia/storage/refinement_generations.py#L359) · [write](../../Pelagia/storage/recipe_observation_projection.py#L935) | Keep | `jpg` |
| `roi_format` | `text` · nullable | Roi plane/output. Versioned on-disk or interchange representation needed for decoding. [read](../../Pelagia/storage/refinement_generations.py#L359) · [write](../../Pelagia/storage/recipe_observation_projection.py#L935) | Keep | `jpg` |
| `roi_dtype` | `text` · nullable | Roi plane/output. Numerical element type required to interpret a typed payload. [read](../../Pelagia/storage/refinement_generations.py#L359) · [write](../../Pelagia/storage/recipe_observation_projection.py#L935) | Keep | `<text 3 chars>` |
| `roi_shape` | `jsonb` · required · `'[]'::jsonb` | Roi plane/output. Array dimensions required to reconstruct or validate the payload. [read](../../Pelagia/storage/refinement_generations.py#L359) · [write](../../Pelagia/storage/recipe_observation_projection.py#L935) | Keep | `[116,123]` |
| `mask_encoding` | `text` · nullable | Mask plane/output. Codec used to encode/decode the underlying bytes. [read](../../Pelagia/storage/refinement_generations.py#L359) · [write](../../Pelagia/storage/recipe_observation_projection.py#L935) | Keep | `zstd` |
| `mask_format` | `text` · nullable | Mask plane/output. Versioned on-disk or interchange representation needed for decoding. [read](../../Pelagia/storage/refinement_generations.py#L359) · [write](../../Pelagia/storage/recipe_observation_projection.py#L935) | Keep | `zstd_ndarray_c_order` |
| `mask_dtype` | `text` · nullable | Mask plane/output. Numerical element type required to interpret a typed payload. [read](../../Pelagia/storage/refinement_generations.py#L359) · [write](../../Pelagia/storage/recipe_observation_projection.py#L935) | Keep | `<text 3 chars>` |
| `mask_shape` | `jsonb` · required · `'[]'::jsonb` | Mask plane/output. Array dimensions required to reconstruct or validate the payload. [read](../../Pelagia/storage/refinement_generations.py#L359) · [write](../../Pelagia/storage/recipe_observation_projection.py#L935) | Keep | `[116,123]` |
| `refinement_method` | `text` · required | Algorithm identifier used for provenance, filtering and comparison of ROI results. [read](../../Pelagia/storage/refinement_generations.py#L359) · [write](../../Pelagia/storage/recipe_observation_projection.py#L935) | Keep | `heuristic_v2b` |
| `metadata` | `jsonb` · required · `'{}'::jsonb` | Recipe product IDs and keys, projection/import provenance and refinement audit. Remove only verified embedded descriptor copies and keep alternative producers readable. [read](../../Pelagia/storage/project_finalization.py#L79) · [write](../../Pelagia/storage/recipe_observation_projection.py#L935) | Compact | `{"projection":"recipe-observation-projection.v1","recipe_hash":"<hex 64 chars>","source_seed_id":null,"recipe_product_ids":{"roi":"<uuid 1146>","mask":"<uuid 1147>"},"recipe_product_keys":{"roi":"<text 16 chars>","mask":"<text 15 chars>"},"recipe_checkpoint_id":"<uuid 1148>","recipe_result_metadata":{"edge_strength":8.0,"refined_shape":[116,123],"candidate_shape":[116,123],"refinement_bbox":"<array excerpt>","…":"<21 more keys>"},"recipe_product_descriptors":{"roi":"<object with 9 keys>","mask":"<object with 9 keys>"}}` |
| `created_at` | `timestamp with time zone` · required · `now()` | Creation timestamp for ordering, provenance and record lifecycle. [read](../../Pelagia/storage/refinement_generations.py#L359) · [write](../../Pelagia/storage/recipe_observation_projection.py#L935) | Keep | `2026-12-09T<time>` |
| `review_shuffle_key` | `bigint` · nullable · `hashtextextended((id)::text, (0)::bigint)` | Stable Review shuffle/pagination key. Recompute only with equivalent ordering and workload checks. | Keep projection | `6629411350638005005` |
| `import_generation_id` | `uuid` · nullable | Distinguishes imported observations and binds them to imported source lineage. [read](../../Pelagia/storage/project_finalization.py#L79) · [write](../../Pelagia/services/roi_interchange.py#L1213) | Keep | NULL in sample |

<details>
<summary>Redacted production row excerpt 1</summary>

```json
{
  "id": "<uuid 1143>",
  "project_id": "<uuid 2>",
  "generation_id": "<uuid 1149>",
  "asset_id": "<uuid 1144>",
  "roi_shape": [
    116,
    123
  ],
  "mask_shape": [
    116,
    123
  ],
  "metadata": {
    "projection": "recipe-observation-projection.v1",
    "recipe_hash": "<hex 64 chars>",
    "source_seed_id": null,
    "recipe_product_ids": "<object with 2 keys>",
    "…": "<4 more keys>"
  }
}
```

</details>

### refinement_run_results

Processing run, target asset and generation binding.

**Decision** Keep. **Allocated** 2.05 MiB. **Estimated live rows** 8,840. **Redacted rows** 6 distinct examples from bounded probes.

**Schema and runtime** [0043_refinement_generations.sql](../../Pelagia/storage/sql/migrations/0043_refinement_generations.sql#L52) · [Read · list_for_run](../../Pelagia/storage/refinement_generations.py#L94) · [Write · _map_result](../../Pelagia/services/refinement_runs.py#L624)

**Primary key** `(processing_run_id, asset_id)`

<details>
<summary>PostgreSQL constraints</summary>

- `FOREIGN KEY (generation_id, project_id, asset_id) REFERENCES refinement_generations(id, project_id, asset_id) ON DELETE RESTRICT`
- `PRIMARY KEY (processing_run_id, asset_id)`
- `FOREIGN KEY (processing_run_id, project_id, asset_id) REFERENCES processing_run_targets(processing_run_id, project_id, asset_id) ON DELETE RESTRICT`

</details>

| Column | Production type and default | Use and evidence | Decision | Production example |
| --- | --- | --- | --- | --- |
| `processing_run_id` | `uuid` · required | Binds the row to the versioned execution intent and its resolved settings. [read](../../Pelagia/storage/refinement_generations.py#L94) · [write](../../Pelagia/services/refinement_runs.py#L624) | Keep | `<uuid 719>` |
| `project_id` | `uuid` · required | Project ownership and isolation. Preserve the scoped join and lifecycle fence even where project membership can be inferred. [read](../../Pelagia/storage/refinement_generations.py#L94) · [write](../../Pelagia/services/refinement_runs.py#L624) | Keep | `<uuid 2>` |
| `asset_id` | `uuid` · required | Binds the row to the input/raw asset for lookup, coverage or project scope. [write](../../Pelagia/services/refinement_runs.py#L624) | Keep | `<uuid 666>` |
| `generation_id` | `uuid` · required | Which immutable refinement generation produced or owns the record. [read](../../Pelagia/storage/refinement_generations.py#L94) · [write](../../Pelagia/services/refinement_runs.py#L624) | Keep | `<uuid 885>` |
| `created_at` | `timestamp with time zone` · required · `now()` | Creation timestamp for ordering, provenance and record lifecycle. [write](../../Pelagia/storage/recipe_observation_projection.py#L652) | Keep | `2026-12-09T<time>` |

<details>
<summary>Redacted production row excerpt 1</summary>

```json
{
  "processing_run_id": "<uuid 719>",
  "project_id": "<uuid 2>",
  "asset_id": "<uuid 666>",
  "generation_id": "<uuid 885>"
}
```

</details>

### preferred_refinement_revisions

Immutable history of which generation was promoted for each asset.

**Decision** Keep. **Allocated** 2.10 MiB. **Estimated live rows** 5,433. **Redacted rows** 6 distinct examples from bounded probes.

**Schema and runtime** [0044_preferred_refinement.sql](../../Pelagia/storage/sql/migrations/0044_preferred_refinement.sql#L2) · [Read · assets](../../Pelagia/storage/processing_readiness.py#L15) · [Write · promote](../../Pelagia/storage/refinement_profile.py#L200)

**Primary key** `(project_id, asset_id, revision)`

<details>
<summary>PostgreSQL constraints</summary>

- `FOREIGN KEY (generation_id, project_id, asset_id) REFERENCES refinement_generations(id, project_id, asset_id) ON DELETE RESTRICT`
- `PRIMARY KEY (project_id, asset_id, revision)`
- `CHECK ((revision > 0))`

</details>

| Column | Production type and default | Use and evidence | Decision | Production example |
| --- | --- | --- | --- | --- |
| `project_id` | `uuid` · required | Project ownership and isolation. Preserve the scoped join and lifecycle fence even where project membership can be inferred. [read](../../Pelagia/storage/project_finalization.py#L79) · [write](../../Pelagia/storage/refinement_profile.py#L200) | Keep | `<uuid 2>` |
| `asset_id` | `uuid` · required | Binds the row to the input/raw asset for lookup, coverage or project scope. [read](../../Pelagia/storage/project_finalization.py#L79) · [write](../../Pelagia/storage/refinement_profile.py#L200) | Keep | `<uuid 389>` |
| `revision` | `bigint` · required | Recorded version used for optimistic concurrency, lifecycle checks or durable history. [read](../../Pelagia/storage/project_finalization.py#L79) · [write](../../Pelagia/storage/refinement_profile.py#L200) | Keep | `1` |
| `generation_id` | `uuid` · required | Which immutable refinement generation produced or owns the record. [read](../../Pelagia/storage/project_finalization.py#L79) · [write](../../Pelagia/storage/refinement_profile.py#L200) | Keep | `<uuid 390>` |
| `promoted_by` | `text` · nullable | Historical actor label attached to the generation promotion. [read](../../Pelagia/storage/refinement_profile.py#L163) · [write](../../Pelagia/storage/refinement_profile.py#L200) | Keep | `<text 7 chars>` |
| `promoted_at` | `timestamp with time zone` · required · `now()` | Timestamp of promoted for ordering, freshness or audit. [read](../../Pelagia/storage/refinement_profile.py#L163) · [write](../../Pelagia/storage/refinement_profile.py#L200) | Keep | `2026-12-09T<time>` |
| `promoted_by_user_id` | `text` · nullable | Identity or link for promoted by user within this record’s owning contract. [write](../../Pelagia/storage/recipe_observation_projection.py#L1212) | Keep | `<uuid 356>` |
| `promotion_reason` | `text` · nullable | Reason given for preferring this generation over earlier outputs. [write](../../Pelagia/storage/recipe_observation_projection.py#L1212) | Keep | `<text 26 chars>` |

<details>
<summary>Redacted production row excerpt 1</summary>

```json
{
  "project_id": "<uuid 2>",
  "asset_id": "<uuid 389>",
  "revision": 1,
  "generation_id": "<uuid 390>"
}
```

</details>

### detection_candidate

Legacy frame-segment candidate rows with geometry, measurements and ROI/mask descriptors. Check readers and generation dependencies before any migration.

**Decision** Compatibility workload. Keep existing consumers and candidate provenance until a migration closes the dependency graph. **Allocated** 54.47 GiB. **Estimated live rows** 26,496,283. **Redacted rows** 14 distinct examples from bounded probes.

**Schema and runtime** [schema.sql](../../Pelagia/storage/sql/schema.sql#L470) · [Read · ](../../Pelagia/storage/project_archive_inventory.py#L321) · [Write · delete_asset](../../Pelagia/storage/postgres.py#L2847)

**Primary key** `(id)`

**Referenced by** [`classification_results`](#classification_results), [`detections_refined`](#detections_refined).

<details>
<summary>PostgreSQL constraints</summary>

- `FOREIGN KEY (frame_id) REFERENCES frames(id) ON DELETE CASCADE`
- `UNIQUE (frame_id, roi_index)`
- `PRIMARY KEY (id)`
- `FOREIGN KEY (run_id) REFERENCES runs(id) ON DELETE CASCADE`
- `CHECK (((bbox_w > 0) AND (bbox_h > 0)))`
- `CHECK ((((crop_bbox_x IS NULL) AND (crop_bbox_y IS NULL) AND (crop_bbox_w IS NULL) AND (crop_bbox_h IS NULL)) OR ((crop_bbox_x IS NOT NULL) AND (crop_bbox_y IS NOT NULL) AND (crop_bbox_w > 0) AND (crop_bbox_h > 0))))`

</details>

| Column | Production type and default | Use and evidence | Decision | Production example |
| --- | --- | --- | --- | --- |
| `id` | `uuid` · required · `gen_random_uuid()` | Stable identity of this row, used for API references, relationships or idempotent writes. [read](../../Pelagia/services/refinement_runs.py#L430) | Keep compatibility | `<uuid 234>` |
| `run_id` | `uuid` · required | Binds the record to its acquisition run or, for externally registered model artifacts, the Oracle run. [read](../../Pelagia/services/refinement_runs.py#L430) · [write](../../Pelagia/storage/postgres.py#L3706) | Keep compatibility | `<uuid 235>` |
| `frame_id` | `uuid` · required | Binds scientific results or status to their source frame. [read](../../Pelagia/storage/project_archive_inventory.py#L321) · [write](../../Pelagia/storage/postgres.py#L2847) | Keep compatibility | `<uuid 236>` |
| `roi_index` | `integer` · required | ROI ordinal within the source frame and scientific processing result. [read](../../Pelagia/services/refinement_runs.py#L430) · [write](../../Pelagia/storage/postgres.py#L3706) | Keep compatibility | `4` |
| `bbox_x` | `integer` · required | Pixel left x coordinate of the object bounding box. Keep separate coordinate and geometry semantics. [read](../../Pelagia/storage/postgres.py#L4469) · [write](../../Pelagia/storage/postgres.py#L3706) | Keep compatibility | `1393` |
| `bbox_y` | `integer` · required | Pixel top y coordinate of the object bounding box. Keep separate coordinate and geometry semantics. [read](../../Pelagia/storage/postgres.py#L4469) · [write](../../Pelagia/storage/postgres.py#L3706) | Keep compatibility | `60` |
| `bbox_w` | `integer` · required | Pixel width of the object bounding box. Keep separate coordinate and geometry semantics. [read](../../Pelagia/storage/postgres.py#L4469) · [write](../../Pelagia/storage/postgres.py#L3706) | Keep compatibility | `32` |
| `bbox_h` | `integer` · required | Pixel height of the object bounding box. Keep separate coordinate and geometry semantics. [read](../../Pelagia/storage/postgres.py#L4469) · [write](../../Pelagia/storage/postgres.py#L3706) | Keep compatibility | `20` |
| `crop_bbox_x` | `integer` · nullable | Pixel left x coordinate of the actual stored crop. Keep separate coordinate and geometry semantics. [read](../../Pelagia/storage/postgres.py#L4469) · [write](../../Pelagia/storage/postgres.py#L3706) | Keep compatibility | `1343` |
| `crop_bbox_y` | `integer` · nullable | Pixel top y coordinate of the actual stored crop. Keep separate coordinate and geometry semantics. [read](../../Pelagia/storage/postgres.py#L4469) · [write](../../Pelagia/storage/postgres.py#L3706) | Keep compatibility | `10` |
| `crop_bbox_w` | `integer` · nullable | Pixel width of the actual stored crop. Keep separate coordinate and geometry semantics. [read](../../Pelagia/storage/postgres.py#L4469) · [write](../../Pelagia/storage/postgres.py#L3706) | Keep compatibility | `132` |
| `crop_bbox_h` | `integer` · nullable | Pixel height of the actual stored crop. Keep separate coordinate and geometry semantics. [read](../../Pelagia/storage/postgres.py#L4469) · [write](../../Pelagia/storage/postgres.py#L3706) | Keep compatibility | `120` |
| `area` | `double precision` · nullable | Object area measured on the segmentation/refinement result. [write](../../Pelagia/storage/postgres.py#L3706) | Keep compatibility | `640` |
| `perimeter` | `double precision` · nullable | Object boundary length from the declared measurement method. [write](../../Pelagia/storage/postgres.py#L3706) | Keep compatibility | `89.5979791879654` |
| `major_axis_length` | `double precision` · nullable | Length of the principal object axis for morphology and Review filtering. [write](../../Pelagia/storage/postgres.py#L3706) | Keep compatibility | `32.557716369628906` |
| `minor_axis_length` | `double precision` · nullable | Length of the secondary object axis for morphology and Review filtering. [write](../../Pelagia/storage/postgres.py#L3706) | Keep compatibility | `9.889800071716309` |
| `centroid_x` | `double precision` · nullable | Object centroid x coordinate. [write](../../Pelagia/storage/postgres.py#L3706) | Keep compatibility | `1409.0555555555557` |
| `centroid_y` | `double precision` · nullable | Object centroid y coordinate. [write](../../Pelagia/storage/postgres.py#L3706) | Keep compatibility | `69.48333333333333` |
| `major_axis_center_x` | `double precision` · nullable | X coordinate of the fitted major-axis center. [write](../../Pelagia/storage/postgres.py#L3706) | Keep compatibility | `1407.6443497698367` |
| `major_axis_center_y` | `double precision` · nullable | Y coordinate of the fitted major-axis center. [write](../../Pelagia/storage/postgres.py#L3706) | Keep compatibility | `68.6052433558103` |
| `major_axis_orientation_degrees` | `double precision` · nullable | Undirected principal-axis orientation in degrees. [write](../../Pelagia/storage/postgres.py#L3706) | Keep compatibility | `30.439144786041687` |
| `major_axis_direction_degrees` | `double precision` · nullable | Directed major-axis angle in degrees, distinct from the undirected orientation. [write](../../Pelagia/storage/postgres.py#L3706) | Keep compatibility | `30.439144786041687` |
| `min_gray_value` | `integer` · nullable | Minimum grayscale intensity measured for the object. [write](../../Pelagia/storage/postgres.py#L3706) | Keep compatibility | `84` |
| `mean_gray_value` | `double precision` · nullable | Mean grayscale intensity measured for the object. [write](../../Pelagia/storage/postgres.py#L3706) | Keep compatibility | `143.26666666666668` |
| `roi_encoding` | `text` · nullable | Roi plane/output. Codec used to encode/decode the underlying bytes. [read](../../Pelagia/storage/postgres.py#L4469) · [write](../../Pelagia/storage/postgres.py#L3706) | Keep compatibility | `jpg` |
| `roi_format` | `text` · nullable | Roi plane/output. Versioned on-disk or interchange representation needed for decoding. [read](../../Pelagia/storage/postgres.py#L4469) · [write](../../Pelagia/storage/postgres.py#L3706) | Keep compatibility | `jpg` |
| `roi_dtype` | `text` · nullable | Roi plane/output. Numerical element type required to interpret a typed payload. [read](../../Pelagia/storage/postgres.py#L4469) · [write](../../Pelagia/storage/postgres.py#L3706) | Keep compatibility | `uint8` |
| `roi_shape` | `jsonb` · required · `'[]'::jsonb` | Roi plane/output. Array dimensions required to reconstruct or validate the payload. [read](../../Pelagia/storage/postgres.py#L4469) · [write](../../Pelagia/storage/postgres.py#L3706) | Keep compatibility | `[120,132]` |
| `mask_encoding` | `text` · nullable | Mask plane/output. Codec used to encode/decode the underlying bytes. [read](../../Pelagia/storage/postgres.py#L4469) · [write](../../Pelagia/storage/postgres.py#L3706) | Keep compatibility | `zstd` |
| `mask_format` | `text` · nullable | Mask plane/output. Versioned on-disk or interchange representation needed for decoding. [read](../../Pelagia/storage/postgres.py#L4469) · [write](../../Pelagia/storage/postgres.py#L3706) | Keep compatibility | `zstd_ndarray_c_order` |
| `mask_dtype` | `text` · nullable | Mask plane/output. Numerical element type required to interpret a typed payload. [read](../../Pelagia/storage/postgres.py#L4469) · [write](../../Pelagia/storage/postgres.py#L3706) | Keep compatibility | `uint8` |
| `mask_shape` | `jsonb` · required · `'[]'::jsonb` | Mask plane/output. Array dimensions required to reconstruct or validate the payload. [read](../../Pelagia/storage/postgres.py#L4469) · [write](../../Pelagia/storage/postgres.py#L3706) | Keep compatibility | `[120,132]` |
| `metadata` | `jsonb` · required · `'{}'::jsonb` | Extensible attributes interpreted by the owning code and archive/export paths. Inspect per-table sample keys before promoting or retiring any key. [write](../../Pelagia/storage/postgres.py#L3706) | Keep compatibility | `{"padding":50,"roi_bbox":[1343,10,132,"…"],"mask_kind":"<text 9 chars>","collections":["<text 26 chars>"],"object_bbox":[1393,60,32,"…"],"stage_counts":{"source_component_count":14532,"filtered_candidate_count":60,"recorded_detection_count":60,"assembled_candidate_count":60,"…":"<5 more keys>"},"actual_padding":{"top":50,"left":50,"right":50,"bottom":50},"assembly_method":"<text 20 chars>","…":"<23 more keys>"}` |
| `created_at` | `timestamp with time zone` · required · `now()` | Creation timestamp for ordering, provenance and record lifecycle. [read](../../Pelagia/storage/postgres.py#L10582) | Keep compatibility | `2026-10-28T<time>` |
| `roi_payload_ref` | `text` · nullable | Roi plane/output. Stored payload locator used for loading, archive inventory and reference-aware cleanup. [read](../../Pelagia/storage/project_archive_inventory.py#L321) · [write](../../Pelagia/storage/postgres.py#L3706) | Keep compatibility | `<hex 64 chars>` |
| `mask_payload_ref` | `text` · nullable | Mask plane/output. Stored payload locator used for loading, archive inventory and reference-aware cleanup. [read](../../Pelagia/storage/project_archive_inventory.py#L321) · [write](../../Pelagia/storage/postgres.py#L3706) | Keep compatibility | `<hex 64 chars>` |
| `roi_payload_bytes` | `bigint` · nullable | Roi plane/output. Encoded byte length used for integrity, transfer or storage accounting. [read](../../Pelagia/storage/project_archive_inventory.py#L321) · [write](../../Pelagia/storage/postgres.py#L3706) | Keep compatibility | `4495` |
| `mask_payload_bytes` | `bigint` · nullable | Mask plane/output. Encoded byte length used for integrity, transfer or storage accounting. [read](../../Pelagia/storage/project_archive_inventory.py#L321) · [write](../../Pelagia/storage/postgres.py#L3706) | Keep compatibility | `140` |

<details>
<summary>Redacted production row excerpt 1</summary>

```json
{
  "id": "<uuid 234>",
  "run_id": "<uuid 235>",
  "frame_id": "<uuid 236>",
  "roi_index": 4,
  "roi_shape": [
    120,
    132
  ],
  "mask_shape": [
    120,
    132
  ],
  "metadata": {
    "padding": 50,
    "roi_bbox": "<array excerpt>",
    "mask_kind": "<text 9 chars>",
    "collections": "<array excerpt>",
    "…": "<27 more keys>"
  }
}
```

</details>

### detections_refined

Legacy refined detections and linked ROI/mask descriptors. Review and evidence compatibility paths can still depend on these.

**Decision** Compatibility workload. Keep older Review, continuity, Registry and archive access paths. **Allocated** 14.57 GiB. **Estimated live rows** 4,056,074. **Redacted rows** 14 distinct examples from bounded probes.

**Schema and runtime** [schema.sql](../../Pelagia/storage/sql/schema.sql#L651) · [Read · preview_registry_dataset](../../Pelagia/services/registry_generation.py#L171) · [Write · delete_asset](../../Pelagia/storage/postgres.py#L2832)

**Primary key** `(id)`

**Referenced by** [`classification_evidence`](#classification_evidence), [`classification_inference_batch_items`](#classification_inference_batch_items), [`clustering_evidence`](#clustering_evidence), [`embedding_evidence`](#embedding_evidence), [`roi_continuity_links`](#roi_continuity_links), [`roi_label_annotations`](#roi_label_annotations).

<details>
<summary>PostgreSQL constraints</summary>

- `FOREIGN KEY (candidate_detection_id) REFERENCES detection_candidate(id) ON DELETE CASCADE`
- `FOREIGN KEY (frame_id) REFERENCES frames(id) ON DELETE CASCADE`
- `FOREIGN KEY (job_id) REFERENCES processing_jobs(id) ON DELETE SET NULL`
- `PRIMARY KEY (id)`
- `FOREIGN KEY (run_id) REFERENCES runs(id) ON DELETE CASCADE`

</details>

| Column | Production type and default | Use and evidence | Decision | Production example |
| --- | --- | --- | --- | --- |
| `id` | `uuid` · required · `gen_random_uuid()` | Stable identity of this row, used for API references, relationships or idempotent writes. [read](../../Pelagia/services/registry_generation.py#L171) | Keep compatibility | `<uuid 253>` |
| `candidate_detection_id` | `uuid` · required | Links a legacy refinement result to its original candidate. [read](../../Pelagia/storage/postgres.py#L2749) · [write](../../Pelagia/storage/postgres.py#L2832) | Keep compatibility | `<uuid 256>` |
| `job_id` | `uuid` · nullable | Queue/job identity for traceability, status or join to initiating work. [read](../../Pelagia/storage/postgres.py#L3896) · [write](../../Pelagia/storage/postgres.py#L3826) | Keep compatibility | `<uuid 254>` |
| `run_id` | `uuid` · required | Binds the record to its acquisition run or, for externally registered model artifacts, the Oracle run. [read](../../Pelagia/storage/postgres.py#L4578) · [write](../../Pelagia/storage/postgres.py#L3826) | Keep compatibility | `<uuid 235>` |
| `frame_id` | `uuid` · required | Binds scientific results or status to their source frame. [read](../../Pelagia/services/registry_generation.py#L171) · [write](../../Pelagia/storage/postgres.py#L2832) | Keep compatibility | `<uuid 255>` |
| `roi_index` | `integer` · required | ROI ordinal within the source frame and scientific processing result. [read](../../Pelagia/services/registry_generation.py#L171) · [write](../../Pelagia/storage/postgres.py#L3826) | Keep compatibility | `3` |
| `bbox_x` | `integer` · required | Pixel left x coordinate of the object bounding box. Keep separate coordinate and geometry semantics. [read](../../Pelagia/storage/postgres.py#L4578) · [write](../../Pelagia/storage/postgres.py#L3826) | Keep compatibility | `1756` |
| `bbox_y` | `integer` · required | Pixel top y coordinate of the object bounding box. Keep separate coordinate and geometry semantics. [read](../../Pelagia/storage/postgres.py#L4578) · [write](../../Pelagia/storage/postgres.py#L3826) | Keep compatibility | `559` |
| `bbox_w` | `integer` · required | Pixel width of the object bounding box. Keep separate coordinate and geometry semantics. [read](../../Pelagia/storage/postgres.py#L4578) · [write](../../Pelagia/storage/postgres.py#L3826) | Keep compatibility | `84` |
| `bbox_h` | `integer` · required | Pixel height of the object bounding box. Keep separate coordinate and geometry semantics. [read](../../Pelagia/storage/postgres.py#L4578) · [write](../../Pelagia/storage/postgres.py#L3826) | Keep compatibility | `54` |
| `crop_bbox_x` | `integer` · nullable | Pixel left x coordinate of the actual stored crop. Keep separate coordinate and geometry semantics. [read](../../Pelagia/storage/postgres.py#L4578) · [write](../../Pelagia/storage/postgres.py#L3826) | Keep compatibility | `1726` |
| `crop_bbox_y` | `integer` · nullable | Pixel top y coordinate of the actual stored crop. Keep separate coordinate and geometry semantics. [read](../../Pelagia/storage/postgres.py#L4578) · [write](../../Pelagia/storage/postgres.py#L3826) | Keep compatibility | `512` |
| `crop_bbox_w` | `integer` · nullable | Pixel width of the actual stored crop. Keep separate coordinate and geometry semantics. [read](../../Pelagia/storage/postgres.py#L4578) · [write](../../Pelagia/storage/postgres.py#L3826) | Keep compatibility | `130` |
| `crop_bbox_h` | `integer` · nullable | Pixel height of the actual stored crop. Keep separate coordinate and geometry semantics. [read](../../Pelagia/storage/postgres.py#L4578) · [write](../../Pelagia/storage/postgres.py#L3826) | Keep compatibility | `150` |
| `area` | `double precision` · nullable | Object area measured on the segmentation/refinement result. [read](../../Pelagia/storage/postgres.py#L4578) · [write](../../Pelagia/storage/postgres.py#L3826) | Keep compatibility | `2322` |
| `perimeter` | `double precision` · nullable | Object boundary length from the declared measurement method. [read](../../Pelagia/storage/postgres.py#L4578) · [write](../../Pelagia/storage/postgres.py#L3826) | Keep compatibility | `323.2792181968689` |
| `major_axis_length` | `double precision` · nullable | Length of the principal object axis for morphology and Review filtering. [write](../../Pelagia/storage/postgres.py#L3826) | Keep compatibility | `70.69107818603516` |
| `minor_axis_length` | `double precision` · nullable | Length of the secondary object axis for morphology and Review filtering. [write](../../Pelagia/storage/postgres.py#L3826) | Keep compatibility | `48.74612045288086` |
| `centroid_x` | `double precision` · nullable | Object centroid x coordinate. [read](../../Pelagia/storage/postgres.py#L6545) · [write](../../Pelagia/storage/postgres.py#L3826) | Keep compatibility | `1801.1200324412002` |
| `centroid_y` | `double precision` · nullable | Object centroid y coordinate. [read](../../Pelagia/storage/postgres.py#L6545) · [write](../../Pelagia/storage/postgres.py#L3826) | Keep compatibility | `587.4282238442822` |
| `major_axis_center_x` | `double precision` · nullable | X coordinate of the fitted major-axis center. [read](../../Pelagia/storage/postgres.py#L6545) · [write](../../Pelagia/storage/postgres.py#L3826) | Keep compatibility | `1779.9118356086954` |
| `major_axis_center_y` | `double precision` · nullable | Y coordinate of the fitted major-axis center. [read](../../Pelagia/storage/postgres.py#L6545) · [write](../../Pelagia/storage/postgres.py#L3826) | Keep compatibility | `501.5201998090055` |
| `major_axis_orientation_degrees` | `double precision` · nullable | Undirected principal-axis orientation in degrees. [read](../../Pelagia/storage/postgres.py#L6545) · [write](../../Pelagia/storage/postgres.py#L3826) | Keep compatibility | `168.99958942934038` |
| `major_axis_direction_degrees` | `double precision` · nullable | Directed major-axis angle in degrees, distinct from the undirected orientation. [read](../../Pelagia/storage/postgres.py#L6545) · [write](../../Pelagia/storage/postgres.py#L3826) | Keep compatibility | `168.99958942934038` |
| `min_gray_value` | `integer` · nullable | Minimum grayscale intensity measured for the object. [write](../../Pelagia/storage/postgres.py#L3826) | Keep compatibility | `0` |
| `mean_gray_value` | `double precision` · nullable | Mean grayscale intensity measured for the object. [write](../../Pelagia/storage/postgres.py#L3826) | Keep compatibility | `135.5596107055961` |
| `roi_encoding` | `text` · nullable | Roi plane/output. Codec used to encode/decode the underlying bytes. [read](../../Pelagia/storage/postgres.py#L4578) · [write](../../Pelagia/storage/postgres.py#L3826) | Keep compatibility | `zstd` |
| `roi_format` | `text` · nullable | Roi plane/output. Versioned on-disk or interchange representation needed for decoding. [read](../../Pelagia/storage/postgres.py#L4578) · [write](../../Pelagia/storage/postgres.py#L3826) | Keep compatibility | `zstd_ndarray_c_order` |
| `roi_dtype` | `text` · nullable | Roi plane/output. Numerical element type required to interpret a typed payload. [read](../../Pelagia/storage/postgres.py#L4578) · [write](../../Pelagia/storage/postgres.py#L3826) | Keep compatibility | `uint8` |
| `roi_shape` | `jsonb` · required · `'[]'::jsonb` | Roi plane/output. Array dimensions required to reconstruct or validate the payload. [read](../../Pelagia/storage/postgres.py#L4578) · [write](../../Pelagia/storage/postgres.py#L3826) | Keep compatibility | `[150,130]` |
| `mask_encoding` | `text` · nullable | Mask plane/output. Codec used to encode/decode the underlying bytes. [read](../../Pelagia/storage/postgres.py#L4578) · [write](../../Pelagia/storage/postgres.py#L3826) | Keep compatibility | `zstd` |
| `mask_format` | `text` · nullable | Mask plane/output. Versioned on-disk or interchange representation needed for decoding. [read](../../Pelagia/storage/postgres.py#L4578) · [write](../../Pelagia/storage/postgres.py#L3826) | Keep compatibility | `zstd_ndarray_c_order` |
| `mask_dtype` | `text` · nullable | Mask plane/output. Numerical element type required to interpret a typed payload. [read](../../Pelagia/storage/postgres.py#L4578) · [write](../../Pelagia/storage/postgres.py#L3826) | Keep compatibility | `uint8` |
| `mask_shape` | `jsonb` · required · `'[]'::jsonb` | Mask plane/output. Array dimensions required to reconstruct or validate the payload. [read](../../Pelagia/storage/postgres.py#L4578) · [write](../../Pelagia/storage/postgres.py#L3826) | Keep compatibility | `[150,130]` |
| `refinement_method` | `text` · required · `'identity'::text` | Algorithm identifier used for provenance, filtering and comparison of ROI results. [read](../../Pelagia/storage/postgres.py#L4213) · [write](../../Pelagia/storage/postgres.py#L3826) | Keep compatibility | `heuristic_v2` |
| `metadata` | `jsonb` · required · `'{}'::jsonb` | Extensible attributes interpreted by the owning code and archive/export paths. Inspect per-table sample keys before promoting or retiring any key. [read](../../Pelagia/storage/postgres.py#L4578) · [write](../../Pelagia/storage/postgres.py#L3826) | Keep compatibility | `{"padding":50,"roi_bbox":[1726,512,130,"…"],"mask_kind":"<text 7 chars>","collections":["<text 26 chars>"],"object_bbox":[1776,562,59,"…"],"stage_counts":{"source_component_count":4915,"filtered_candidate_count":10,"recorded_detection_count":10,"assembled_candidate_count":10,"…":"<5 more keys>"},"edge_strength":25.0,"refined_shape":[150,130],"…":"<50 more keys>"}` |
| `created_at` | `timestamp with time zone` · required · `now()` | Creation timestamp for ordering, provenance and record lifecycle. [read](../../Pelagia/storage/postgres.py#L4213) | Keep compatibility | `2026-11-03T<time>` |
| `roi_payload_ref` | `text` · nullable | Roi plane/output. Stored payload locator used for loading, archive inventory and reference-aware cleanup. [read](../../Pelagia/storage/project_archive_inventory.py#L332) · [write](../../Pelagia/storage/postgres.py#L3826) | Keep compatibility | `<hex 64 chars>` |
| `mask_payload_ref` | `text` · nullable | Mask plane/output. Stored payload locator used for loading, archive inventory and reference-aware cleanup. [read](../../Pelagia/storage/project_archive_inventory.py#L332) · [write](../../Pelagia/storage/postgres.py#L3826) | Keep compatibility | `<hex 64 chars>` |
| `roi_payload_bytes` | `bigint` · nullable | Roi plane/output. Encoded byte length used for integrity, transfer or storage accounting. [read](../../Pelagia/services/registry_generation.py#L171) · [write](../../Pelagia/storage/postgres.py#L3826) | Keep compatibility | `13058` |
| `mask_payload_bytes` | `bigint` · nullable | Mask plane/output. Encoded byte length used for integrity, transfer or storage accounting. [read](../../Pelagia/storage/project_archive_inventory.py#L332) · [write](../../Pelagia/storage/postgres.py#L3826) | Keep compatibility | `269` |

<details>
<summary>Redacted production row excerpt 1</summary>

```json
{
  "id": "<uuid 253>",
  "candidate_detection_id": "<uuid 256>",
  "job_id": "<uuid 254>",
  "run_id": "<uuid 235>",
  "roi_shape": [
    150,
    130
  ],
  "mask_shape": [
    150,
    130
  ],
  "metadata": {
    "padding": 50,
    "roi_bbox": "<array excerpt>",
    "mask_kind": "<text 7 chars>",
    "collections": "<array excerpt>",
    "…": "<54 more keys>"
  }
}
```

</details>

### recipe_analysis_reuse_index

Fingerprinted producer and stage lookup. Depends on immutable published products and compatible settings.

**Decision** Rebuildable. **Allocated** 13.56 MiB. **Estimated live rows** 5,855. **Redacted rows** 10 distinct examples from bounded probes.

**Schema and runtime** [0059_recipe_stage_reuse.sql](../../Pelagia/storage/sql/migrations/0059_recipe_stage_reuse.sql#L15) · [Read · index_completed_job_in_transaction](../../Pelagia/storage/recipe_stage_reuse.py#L46) · [Write · index_completed_job_in_transaction](../../Pelagia/storage/recipe_stage_reuse.py#L29)

**Primary key** `(project_id, producer_job_id)`

<details>
<summary>PostgreSQL constraints</summary>

- `FOREIGN KEY (asset_id, project_id) REFERENCES raw_assets(id, project_id) ON DELETE RESTRICT`
- `CHECK ((frame_count > 0))`
- `FOREIGN KEY (generation_id, project_id) REFERENCES refinement_generations(id, project_id) ON DELETE RESTRICT`
- `CHECK ((observation_count >= 0))`
- `PRIMARY KEY (project_id, producer_job_id)`
- `FOREIGN KEY (producer_job_id, project_id) REFERENCES processing_jobs(id, project_id) ON DELETE RESTRICT`
- `CHECK ((product_count >= 0))`
- `FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE RESTRICT`
- `CHECK ((refinement_key ~ '^[0-9a-f]{64}$'::text))`
- `CHECK ((jsonb_typeof(source_binding) = 'object'::text))`
- `CHECK ((source_key ~ '^[0-9a-f]{64}$'::text))`
- `CHECK ((jsonb_typeof(stage_keys) = 'object'::text))`
- `CHECK ((jsonb_typeof(storage_policy) = 'object'::text))`

</details>

| Column | Production type and default | Use and evidence | Decision | Production example |
| --- | --- | --- | --- | --- |
| `project_id` | `uuid` · required | Project ownership and isolation. Preserve the scoped join and lifecycle fence even where project membership can be inferred. [read](../../Pelagia/storage/recipe_stage_reuse.py#L72) · [write](../../Pelagia/storage/recipe_stage_reuse.py#L29) | Keep projection | `<uuid 2>` |
| `producer_job_id` | `uuid` · required | Identifies the job that owns the reused source products. [read](../../Pelagia/storage/recipe_stage_reuse.py#L72) · [write](../../Pelagia/storage/recipe_stage_reuse.py#L29) | Keep projection | `<uuid 844>` |
| `asset_id` | `uuid` · required | Binds the row to the input/raw asset for lookup, coverage or project scope. [read](../../Pelagia/storage/recipe_stage_reuse.py#L72) · [write](../../Pelagia/storage/recipe_stage_reuse.py#L29) | Keep projection | `<uuid 841>` |
| `generation_id` | `uuid` · required | Which immutable refinement generation produced or owns the record. [read](../../Pelagia/storage/recipe_stage_reuse.py#L72) · [write](../../Pelagia/storage/recipe_stage_reuse.py#L29) | Keep projection | `<uuid 842>` |
| `source_key` | `text` · required | Stable origin/reuse key, used for deduplication or source correspondence. [read](../../Pelagia/storage/recipe_stage_reuse.py#L72) · [write](../../Pelagia/storage/recipe_stage_reuse.py#L29) | Keep projection | `<hex 64 chars>` |
| `refinement_key` | `text` · required | Lookup/deduplication key for refinement within the owning scope. [write](../../Pelagia/storage/recipe_stage_reuse.py#L29) | Keep projection | `<hex 64 chars>` |
| `stage_keys` | `jsonb` · required | Stage-specific reuse fingerprints for candidate and refinement products. [read](../../Pelagia/storage/recipe_stage_reuse.py#L72) · [write](../../Pelagia/storage/recipe_stage_reuse.py#L29) | Keep projection | `{"source":"<hex 64 chars>","analysis":"<hex 64 chars>","ml_evidence":"<hex 64 chars>","segmentation":"<hex 64 chars>","preprocessing":"<hex 64 chars>","implementation":"<hex 64 chars>","roi_refinement":"<hex 64 chars>"}` |
| `source_binding` | `jsonb` · required | Resolved source identity and stage input digest used to find compatible producers. [write](../../Pelagia/storage/recipe_stage_reuse.py#L29) | Keep projection | `{"id":"<uuid 841>","kind":"video","path":"<text 138 chars>","run_id":"<uuid 843>","checksum":"<text 95 chars>","project_id":"<uuid 2>","size_bytes":4248842240,"scientific_metadata":{"source_scan_mode":"<text 9 chars>","line_scan_geometry":"<object with 1 keys>","source_foreground_polarity":"<text 4 chars>"}}` |
| `storage_policy` | `jsonb` · required | Compatibility criterion for reuse of producer outputs, distinct from the consumer request. [write](../../Pelagia/storage/recipe_stage_reuse.py#L29) | Keep projection | `{"mask":{"quality":null,"encoding":"zstd"},"frame":{"quality":75,"encoding":"jpg"},"auxiliary":{"quality":null,"encoding":"zstd"},"large_roi":{"quality":75,"encoding":"jpg"},"small_roi":{"quality":75,"encoding":"jpg"},"project_id":"<uuid 2>","large_roi_min_pixels":1000}` |
| `frame_count` | `integer` · required | Frame count for coverage, progress or reconciliation. The underlying rows remain the source where the count is derived. [write](../../Pelagia/storage/recipe_stage_reuse.py#L29) | Keep projection | `1013` |
| `observation_count` | `bigint` · required | Observation count for coverage, progress or reconciliation. The underlying rows remain the source where the count is derived. [write](../../Pelagia/storage/recipe_stage_reuse.py#L29) | Keep projection | `3526` |
| `product_count` | `bigint` · required | Product count for coverage, progress or reconciliation. The underlying rows remain the source where the count is derived. [write](../../Pelagia/storage/recipe_stage_reuse.py#L29) | Keep projection | `17143` |
| `completed_at` | `timestamp with time zone` · required | Time the work unit or record reached its completed state. [read](../../Pelagia/storage/recipe_stage_reuse.py#L72) · [write](../../Pelagia/storage/recipe_stage_reuse.py#L29) | Keep projection | `2026-12-09T<time>` |
| `indexed_at` | `timestamp with time zone` · required · `now()` | Timestamp of indexed for ordering, freshness or audit. | Keep projection | `2026-12-09T<time>` |

<details>
<summary>Redacted production row excerpt 1</summary>

```json
{
  "project_id": "<uuid 2>",
  "producer_job_id": "<uuid 844>",
  "asset_id": "<uuid 841>",
  "generation_id": "<uuid 842>",
  "stage_keys": {
    "source": "<hex 64 chars>",
    "analysis": "<hex 64 chars>",
    "ml_evidence": "<hex 64 chars>",
    "segmentation": "<hex 64 chars>",
    "…": "<3 more keys>"
  },
  "source_binding": {
    "id": "<uuid 841>",
    "kind": "video",
    "path": "<text 138 chars>",
    "run_id": "<uuid 843>",
    "…": "<4 more keys>"
  },
  "storage_policy": {
    "mask": "<object with 2 keys>",
    "frame": "<object with 2 keys>",
    "auxiliary": "<object with 2 keys>",
    "large_roi": "<object with 2 keys>",
    "…": "<3 more keys>"
  }
}
```

</details>

### recipe_analysis_reuse_consumers

Binds consuming execution to the exact reused producer, generation and evidence.

**Decision** Keep. **Allocated** 2.23 MiB. **Estimated live rows** 1,265. **Redacted rows** 10 distinct examples from bounded probes.

**Schema and runtime** [0059_recipe_stage_reuse.sql](../../Pelagia/storage/sql/migrations/0059_recipe_stage_reuse.sql#L43) · [Read · checkpoint](../../Pelagia/storage/preset_ml_evidence.py#L45) · [Write · bind_consumer](../../Pelagia/storage/recipe_stage_reuse.py#L189)

**Primary key** `(project_id, consumer_job_id)`

<details>
<summary>PostgreSQL constraints</summary>

- `CHECK ((consumer_job_id <> producer_job_id))`
- `FOREIGN KEY (consumer_job_id, project_id) REFERENCES processing_jobs(id, project_id) ON DELETE RESTRICT`
- `FOREIGN KEY (evidence_run_id, project_id) REFERENCES classification_inference_runs(id, project_id) ON DELETE RESTRICT`
- `CHECK ((frame_count > 0))`
- `FOREIGN KEY (generation_id, project_id) REFERENCES refinement_generations(id, project_id) ON DELETE RESTRICT`
- `CHECK ((observation_count >= 0))`
- `PRIMARY KEY (project_id, consumer_job_id)`
- `FOREIGN KEY (producer_job_id, project_id) REFERENCES processing_jobs(id, project_id) ON DELETE RESTRICT`
- `CHECK ((product_count >= 0))`
- `FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE RESTRICT`
- `CHECK ((refinement_key ~ '^[0-9a-f]{64}$'::text))`
- `CHECK ((source_key ~ '^[0-9a-f]{64}$'::text))`
- `CHECK ((jsonb_typeof(stage_keys) = 'object'::text))`

</details>

| Column | Production type and default | Use and evidence | Decision | Production example |
| --- | --- | --- | --- | --- |
| `project_id` | `uuid` · required | Project ownership and isolation. Preserve the scoped join and lifecycle fence even where project membership can be inferred. [read](../../Pelagia/storage/preset_ml_evidence.py#L45) · [write](../../Pelagia/storage/recipe_stage_reuse.py#L189) | Keep | `<uuid 2>` |
| `consumer_job_id` | `uuid` · required | Identifies the downstream execution consuming the products or handoff. [read](../../Pelagia/storage/preset_ml_evidence.py#L45) · [write](../../Pelagia/storage/recipe_stage_reuse.py#L189) | Keep | `<uuid 812>` |
| `producer_job_id` | `uuid` · required | Identifies the job that owns the reused source products. [read](../../Pelagia/storage/preset_ml_evidence.py#L45) · [write](../../Pelagia/storage/recipe_stage_reuse.py#L189) | Keep | `<uuid 813>` |
| `generation_id` | `uuid` · required | Which immutable refinement generation produced or owns the record. [read](../../Pelagia/storage/preset_ml_evidence.py#L45) · [write](../../Pelagia/storage/recipe_stage_reuse.py#L189) | Keep | `<uuid 811>` |
| `evidence_run_id` | `uuid` · nullable | Identity or link for evidence run within this record’s owning contract. [read](../../Pelagia/storage/recipe_stage_reuse.py#L268) · [write](../../Pelagia/storage/recipe_stage_reuse.py#L189) | Keep | NULL in sample |
| `source_key` | `text` · required | Stable origin/reuse key, used for deduplication or source correspondence. [read](../../Pelagia/storage/recipe_stage_reuse.py#L268) · [write](../../Pelagia/storage/recipe_stage_reuse.py#L189) | Keep | `<hex 64 chars>` |
| `refinement_key` | `text` · required | Lookup/deduplication key for refinement within the owning scope. [read](../../Pelagia/storage/recipe_stage_reuse.py#L268) · [write](../../Pelagia/storage/recipe_stage_reuse.py#L189) | Keep | `<hex 64 chars>` |
| `stage_keys` | `jsonb` · required | Frozen stage keys identifying the actual producer inputs reused by this consumer. [read](../../Pelagia/storage/recipe_stage_reuse.py#L268) · [write](../../Pelagia/storage/recipe_stage_reuse.py#L189) | Keep | `{"source":"<hex 64 chars>","analysis":"<hex 64 chars>","ml_evidence":"<hex 64 chars>","segmentation":"<hex 64 chars>","preprocessing":"<hex 64 chars>","implementation":"<hex 64 chars>","roi_refinement":"<hex 64 chars>"}` |
| `frame_count` | `integer` · required | Frame count for coverage, progress or reconciliation. The underlying rows remain the source where the count is derived. [read](../../Pelagia/storage/recipe_stage_reuse.py#L268) · [write](../../Pelagia/storage/recipe_stage_reuse.py#L189) | Keep | `1013` |
| `observation_count` | `bigint` · required | Observation count for coverage, progress or reconciliation. The underlying rows remain the source where the count is derived. [read](../../Pelagia/storage/recipe_stage_reuse.py#L268) · [write](../../Pelagia/storage/recipe_stage_reuse.py#L189) | Keep | `2790` |
| `product_count` | `bigint` · required | Product count for coverage, progress or reconciliation. The underlying rows remain the source where the count is derived. [read](../../Pelagia/storage/recipe_stage_reuse.py#L268) · [write](../../Pelagia/storage/recipe_stage_reuse.py#L189) | Keep | `14199` |
| `bound_at` | `timestamp with time zone` · required · `now()` | Timestamp of bound for ordering, freshness or audit. [read](../../Pelagia/storage/recipe_stage_reuse.py#L268) | Keep | `2026-12-17T<time>` |

<details>
<summary>Redacted production row excerpt 1</summary>

```json
{
  "project_id": "<uuid 2>",
  "consumer_job_id": "<uuid 812>",
  "producer_job_id": "<uuid 813>",
  "generation_id": "<uuid 811>",
  "stage_keys": {
    "source": "<hex 64 chars>",
    "analysis": "<hex 64 chars>",
    "ml_evidence": "<hex 64 chars>",
    "segmentation": "<hex 64 chars>",
    "…": "<3 more keys>"
  }
}
```

</details>

### roi_continuity_runs

Continuity algorithm, run parameters and source binding.

**Decision** Keep. **Allocated** 1.02 MiB. **Estimated live rows** 1,358. **Redacted rows** 6 distinct examples from bounded probes.

**Schema and runtime** [0021_roi_continuity.sql](../../Pelagia/storage/sql/migrations/0021_roi_continuity.sql#L4) · [Read · record_roi_continuity](../../Pelagia/storage/postgres.py#L4678) · [Write · record_roi_continuity](../../Pelagia/storage/postgres.py#L4686)

**Primary key** `(id)`

**Referenced by** [`roi_continuity_assemblies`](#roi_continuity_assemblies), [`roi_continuity_links`](#roi_continuity_links).

<details>
<summary>PostgreSQL constraints</summary>

- `FOREIGN KEY (asset_id) REFERENCES raw_assets(id) ON DELETE CASCADE`
- `FOREIGN KEY (job_id) REFERENCES processing_jobs(id) ON DELETE SET NULL`
- `PRIMARY KEY (id)`
- `FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE`
- `FOREIGN KEY (run_id) REFERENCES runs(id) ON DELETE SET NULL`

</details>

| Column | Production type and default | Use and evidence | Decision | Production example |
| --- | --- | --- | --- | --- |
| `id` | `uuid` · required · `gen_random_uuid()` | Stable identity of this row, used for API references, relationships or idempotent writes. [read](../../Pelagia/storage/postgres.py#L4678) | Keep | `<uuid 1106>` |
| `project_id` | `uuid` · required | Project ownership and isolation. Preserve the scoped join and lifecycle fence even where project membership can be inferred. [read](../../Pelagia/storage/postgres.py#L4678) · [write](../../Pelagia/storage/postgres.py#L4686) | Keep | `<uuid 337>` |
| `job_id` | `uuid` · nullable | Queue/job identity for traceability, status or join to initiating work. [read](../../Pelagia/storage/postgres.py#L4678) · [write](../../Pelagia/storage/postgres.py#L4686) | Keep | `<uuid 1107>` |
| `run_id` | `uuid` · nullable | Binds the record to its acquisition run or, for externally registered model artifacts, the Oracle run. [write](../../Pelagia/storage/postgres.py#L4686) | Keep | `<uuid 235>` |
| `asset_id` | `uuid` · required | Binds the row to the input/raw asset for lookup, coverage or project scope. [read](../../Pelagia/storage/postgres.py#L4678) · [write](../../Pelagia/storage/postgres.py#L4686) | Keep | `<uuid 336>` |
| `method` | `text` · required | Producer method or algorithm used to interpret the scientific output or human assertion. [read](../../Pelagia/storage/postgres.py#L4678) · [write](../../Pelagia/storage/postgres.py#L4686) | Keep | `line_scan_continuity_v2` |
| `parameters` | `jsonb` · required · `'{}'::jsonb` | Producer settings retained for exact interpretation of computed output. [write](../../Pelagia/storage/postgres.py#L4686) | Keep | `{"scan_axis":"<text 1 chars>","max_frame_gap":1,"min_link_score":0.7,"<extension key 1>":null,"boundary_band_pixels":0,"<extension key 2>":0.25,"<extension key 3>":64.0,"<extension key 4>":1.0}` |
| `metadata` | `jsonb` · required · `'{}'::jsonb` | Extensible attributes interpreted by the owning code and archive/export paths. Inspect per-table sample keys before promoting or retiring any key. [write](../../Pelagia/storage/postgres.py#L4686) | Keep | `{"input_scope":"<text 17 chars>","segment_count":14527,"assembly_count":996,"input_fingerprint":"<hex 64 chars>","line_scan_declared":true,"accepted_link_count":1072}` |
| `created_at` | `timestamp with time zone` · required · `now()` | Creation timestamp for ordering, provenance and record lifecycle. [read](../../Pelagia/storage/postgres.py#L4678) | Keep | `2026-11-17T<time>` |

<details>
<summary>Redacted production row excerpt 1</summary>

```json
{
  "id": "<uuid 1106>",
  "project_id": "<uuid 337>",
  "job_id": "<uuid 1107>",
  "run_id": "<uuid 235>",
  "parameters": {
    "scan_axis": "<text 1 chars>",
    "max_frame_gap": 1,
    "min_link_score": 0.7,
    "<extension key 1>": null,
    "…": "<4 more keys>"
  },
  "metadata": {
    "input_scope": "<text 17 chars>",
    "segment_count": 14527,
    "assembly_count": 996,
    "input_fingerprint": "<hex 64 chars>",
    "…": "<2 more keys>"
  }
}
```

</details>

### roi_continuity_assemblies

Track or assembly identities and metadata. Keep identity, assess repeated feature/context fields.

**Decision** Current writer persists assembly groups. Inventory external readers and published scientific use before consolidating. **Allocated** 2.41 GiB. **Estimated live rows** 3,947,212. **Redacted rows** 14 distinct examples from bounded probes.

**Schema and runtime** [0021_roi_continuity.sql](../../Pelagia/storage/sql/migrations/0021_roi_continuity.sql#L16) · [Write · record_roi_continuity](../../Pelagia/storage/postgres.py#L4694)

**Primary key** `(id)`

**Referenced by** [`roi_continuity_links`](#roi_continuity_links).

<details>
<summary>PostgreSQL constraints</summary>

- `UNIQUE (continuity_run_id, assembly_key)`
- `FOREIGN KEY (continuity_run_id) REFERENCES roi_continuity_runs(id) ON DELETE CASCADE`
- `PRIMARY KEY (id)`

</details>

| Column | Production type and default | Use and evidence | Decision | Production example |
| --- | --- | --- | --- | --- |
| `id` | `uuid` · required · `gen_random_uuid()` | Stable identity of this row, used for API references, relationships or idempotent writes. [write](../../Pelagia/storage/postgres.py#L4694) | Keep | `<uuid 1003>` |
| `continuity_run_id` | `uuid` · required | Identity or link for continuity run within this record’s owning contract. [write](../../Pelagia/storage/postgres.py#L4694) | Keep | `<uuid 1006>` |
| `assembly_key` | `text` · required | Lookup/deduplication key for assembly within the owning scope. [write](../../Pelagia/storage/postgres.py#L4694) | Keep | `<text 67 chars>` |
| `metadata` | `jsonb` · required · `'{}'::jsonb` | Extensible attributes interpreted by the owning code and archive/export paths. Inspect per-table sample keys before promoting or retiring any key. [write](../../Pelagia/storage/postgres.py#L4694) | Keep | `{"link_pairs":["<array excerpt>"],"assembly_id":"<text 67 chars>","segment_ids":["<uuid 1004>","<uuid 1005>"]}` |
| `created_at` | `timestamp with time zone` · required · `now()` | Creation timestamp for ordering, provenance and record lifecycle. | Keep | `2026-11-16T<time>` |

<details>
<summary>Redacted production row excerpt 1</summary>

```json
{
  "id": "<uuid 1003>",
  "continuity_run_id": "<uuid 1006>",
  "assembly_key": "<text 67 chars>",
  "metadata": {
    "link_pairs": "<array excerpt>",
    "assembly_id": "<text 67 chars>",
    "segment_ids": "<array excerpt>"
  }
}
```

</details>

### roi_continuity_links

Scored links, decisions and features between refined observations. Keep links that support published analyses.

**Decision** Current writer persists accepted/rejected scored edges. Preserve continuity evidence while checking whether features can be shared. **Allocated** 1.31 GiB. **Estimated live rows** 4,133,872. **Redacted rows** 14 distinct examples from bounded probes.

**Schema and runtime** [0021_roi_continuity.sql](../../Pelagia/storage/sql/migrations/0021_roi_continuity.sql#L25) · [Write · record_roi_continuity](../../Pelagia/storage/postgres.py#L4720)

**Primary key** `(id)`

<details>
<summary>PostgreSQL constraints</summary>

- `FOREIGN KEY (assembly_id) REFERENCES roi_continuity_assemblies(id) ON DELETE SET NULL`
- `FOREIGN KEY (continuity_run_id) REFERENCES roi_continuity_runs(id) ON DELETE CASCADE`
- `UNIQUE (continuity_run_id, source_refined_detection_id, target_refined_detection_id)`
- `PRIMARY KEY (id)`
- `FOREIGN KEY (source_refined_detection_id) REFERENCES detections_refined(id) ON DELETE CASCADE`
- `FOREIGN KEY (target_refined_detection_id) REFERENCES detections_refined(id) ON DELETE CASCADE`

</details>

| Column | Production type and default | Use and evidence | Decision | Production example |
| --- | --- | --- | --- | --- |
| `id` | `uuid` · required · `gen_random_uuid()` | Stable identity of this row, used for API references, relationships or idempotent writes. | Keep | `<uuid 1048>` |
| `continuity_run_id` | `uuid` · required | Identity or link for continuity run within this record’s owning contract. [write](../../Pelagia/storage/postgres.py#L4720) | Keep | `<uuid 1050>` |
| `assembly_id` | `uuid` · nullable | Identity or link for assembly within this record’s owning contract. [write](../../Pelagia/storage/postgres.py#L4720) | Keep | `<uuid 1049>` |
| `source_refined_detection_id` | `uuid` · required | Identity or link for source refined detection within this record’s owning contract. [write](../../Pelagia/storage/postgres.py#L4720) | Keep | `<uuid 1051>` |
| `target_refined_detection_id` | `uuid` · required | Identity or link for target refined detection within this record’s owning contract. [write](../../Pelagia/storage/postgres.py#L4720) | Keep | `<uuid 1052>` |
| `score` | `double precision` · required | Numeric score used by the owning evidence or continuity decision. [write](../../Pelagia/storage/postgres.py#L4720) | Keep | `0.72909865` |
| `accepted` | `boolean` · required | Accepted flag in the owning workflow. See table constraints and callers for transitions. [write](../../Pelagia/storage/postgres.py#L4720) | Keep | `true` |
| `reason` | `text` · nullable | Human or machine explanation of a decision, transition or operation. [write](../../Pelagia/storage/postgres.py#L4720) | Keep | NULL in sample |
| `features` | `jsonb` · required · `'{}'::jsonb` | Measured continuity link features that explain the edge score and acceptance decision. [write](../../Pelagia/storage/postgres.py#L4720) | Keep | `{}` |
| `created_at` | `timestamp with time zone` · required · `now()` | Creation timestamp for ordering, provenance and record lifecycle. | Keep | `2026-11-17T<time>` |

<details>
<summary>Redacted production row excerpt 1</summary>

```json
{
  "id": "<uuid 1048>",
  "continuity_run_id": "<uuid 1050>",
  "assembly_id": "<uuid 1049>",
  "source_refined_detection_id": "<uuid 1051>",
  "features": {}
}
```

</details>

### processing_recipe_product_pairs

One immutable shared metadata row for a checkpoint image/mask pair. Complements the individual product rows, which own distinct descriptors.

**Decision** Keep as the canonical shared metadata table for linked siblings. **Allocated** 119.05 GiB. **Estimated live rows** 47,926,585. **Redacted rows** 14 distinct examples from bounded probes.

**Schema and runtime** [0086_processing_recipe_product_pairs.sql](../../Pelagia/storage/sql/migrations/0086_processing_recipe_product_pairs.sql#L3) · [Read · checkpoints](../../Pelagia/storage/recipe_stage_reuse.py#L245) · [Write · _insert_metadata_pairs](../../Pelagia/storage/processing_recipe_products.py#L468)

**Primary key** `(id)`

**Referenced by** [`processing_recipe_products`](#processing_recipe_products).

<details>
<summary>PostgreSQL constraints</summary>

- `UNIQUE (project_id, checkpoint_id, pair_key)`
- `FOREIGN KEY (checkpoint_id, project_id) REFERENCES processing_recipe_checkpoints(id, project_id) ON DELETE RESTRICT`
- `UNIQUE (id, project_id, checkpoint_id)`
- `CHECK ((jsonb_typeof(metadata) = 'object'::text))`
- `CHECK (((length(TRIM(BOTH FROM pair_key)) >= 1) AND (length(TRIM(BOTH FROM pair_key)) <= 510)))`
- `PRIMARY KEY (id)`
- `FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE RESTRICT`

</details>

| Column | Production type and default | Use and evidence | Decision | Production example |
| --- | --- | --- | --- | --- |
| `id` | `uuid` · required | Stable identity of this row, used for API references, relationships or idempotent writes. [read](../../Pelagia/storage/recipe_stage_reuse.py#L245) · [write](../../Pelagia/storage/processing_recipe_products.py#L468) | Keep | `<uuid 679>` |
| `project_id` | `uuid` · required | Project ownership and isolation. Preserve the scoped join and lifecycle fence even where project membership can be inferred. [read](../../Pelagia/storage/recipe_stage_reuse.py#L245) · [write](../../Pelagia/storage/processing_recipe_products.py#L468) | Keep | `<uuid 2>` |
| `checkpoint_id` | `uuid` · required | Which immutable work-unit checkpoint owns the output or completion marker. [read](../../Pelagia/storage/recipe_stage_reuse.py#L245) · [write](../../Pelagia/storage/processing_recipe_products.py#L468) | Keep | `<uuid 681>` |
| `pair_key` | `text` · required | Checkpoint-local image/mask key stem used to enforce one pair and derive deterministic identity. [write](../../Pelagia/storage/processing_recipe_products.py#L468) | Keep | `candidate/75` |
| `metadata` | `jsonb` · required | Authoritative common geometry, measurements, seed/refinement fields and audit metadata for eligible siblings. [write](../../Pelagia/storage/processing_recipe_products.py#L468) | Keep | `{"bbox":[1467,776,40,"…"],"frame_id":"<uuid 680>","crop_bbox":[1417,726,140,"…"],"roi_index":75,"measurements":{"area":800.0,"perimeter":125.8406195640564,"centroid_x":1486.0966666666666,"centroid_y":786.49,"…":"<8 more keys>"},"record_metadata":{"padding":50,"roi_bbox":"<array excerpt>","mask_kind":"<text 9 chars>","collections":"<array excerpt>","…":"<23 more keys>"},"coordinate_origin":"<text 5 chars>"}` |
| `created_at` | `timestamp with time zone` · required · `now()` | Creation timestamp for ordering, provenance and record lifecycle. | Keep | `2026-12-19T<time>` |

<details>
<summary>Redacted production row excerpt 1</summary>

```json
{
  "id": "<uuid 679>",
  "project_id": "<uuid 2>",
  "checkpoint_id": "<uuid 681>",
  "pair_key": "candidate/75",
  "metadata": {
    "bbox": "<array excerpt>",
    "frame_id": "<uuid 680>",
    "crop_bbox": "<array excerpt>",
    "roi_index": 75,
    "…": "<3 more keys>"
  }
}
```

</details>

## Jobs, queues, and operational state detail

### processing_jobs

Queue identity, payload, lease/control, result/progress and diagnostics. Keep active state and durable provenance, bound bulky terminal detail.

**Decision** Retain active ownership and scheduling state. Bound verbose terminal detail, with retention by consumer. **Allocated** 2.70 GiB. **Estimated live rows** 36,064. **Redacted rows** 10 distinct examples from bounded probes.

**Schema and runtime** [schema.sql](../../Pelagia/storage/sql/schema.sql#L753) · [Read · jobs](../../Pelagia/storage/preset_ml_status.py#L17) · [Write · hold_claim](../../Pelagia/storage/preset_ml_capacity.py#L47)

**Primary key** `(id)`

**Referenced by** [`classification_inference_runs`](#classification_inference_runs), [`detections_refined`](#detections_refined), [`export_artifacts`](#export_artifacts), [`frame_processing_status`](#frame_processing_status), [`job_events`](#job_events), [`logs`](#logs), [`preset_ml_handoff_requests`](#preset_ml_handoff_requests), [`preset_ml_handoff_units`](#preset_ml_handoff_units), [`preset_ml_handoffs`](#preset_ml_handoffs), [`processing_job_dependencies`](#processing_job_dependencies), [`processing_job_dispatches`](#processing_job_dispatches), [`processing_population_assets`](#processing_population_assets), [`processing_recipe_checkpoints`](#processing_recipe_checkpoints), [`processing_submission_jobs`](#processing_submission_jobs), [`processing_submission_units`](#processing_submission_units), [`processing_work_units`](#processing_work_units), [`project_finalizations`](#project_finalizations), [`recipe_analysis_reuse_consumers`](#recipe_analysis_reuse_consumers), [`recipe_analysis_reuse_index`](#recipe_analysis_reuse_index), [`refinement_generations`](#refinement_generations), [`roi_continuity_runs`](#roi_continuity_runs), [`roi_interchange_exports`](#roi_interchange_exports), [`roi_interchange_generations`](#roi_interchange_generations), [`roi_interchange_imports`](#roi_interchange_imports), [`worker_sessions`](#worker_sessions).

<details>
<summary>PostgreSQL constraints</summary>

- `CHECK (((archived_at IS NULL) OR (status = ANY (ARRAY['succeeded'::job_status, 'failed'::job_status, 'cancelled'::job_status, 'dead_lettered'::job_status])))) NOT VALID`
- `FOREIGN KEY (asset_id) REFERENCES raw_assets(id) ON DELETE CASCADE`
- `UNIQUE (id, project_id)`
- `PRIMARY KEY (id)`
- `FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE RESTRICT`
- `FOREIGN KEY (run_id) REFERENCES runs(id) ON DELETE CASCADE`

</details>

| Column | Production type and default | Use and evidence | Decision | Production example |
| --- | --- | --- | --- | --- |
| `id` | `uuid` · required · `gen_random_uuid()` | Stable identity of this row, used for API references, relationships or idempotent writes. [read](../../Pelagia/storage/preset_ml_status.py#L17) · [write](../../Pelagia/storage/oracle_job_recovery.py#L147) | Keep | `<uuid 546>` |
| `project_id` | `uuid` · required | Project ownership and isolation. Preserve the scoped join and lifecycle fence even where project membership can be inferred. [read](../../Pelagia/storage/preset_ml_status.py#L17) · [write](../../Pelagia/storage/oracle_job_recovery.py#L227) | Keep | `<uuid 337>` |
| `run_id` | `uuid` · nullable | Binds the record to its acquisition run or, for externally registered model artifacts, the Oracle run. [read](../../Pelagia/services/asset_registrations.py#L558) · [write](../../Pelagia/storage/preset_ml_handoffs.py#L257) | Keep | `<uuid 235>` |
| `asset_id` | `uuid` · nullable | Binds the row to the input/raw asset for lookup, coverage or project scope. [read](../../Pelagia/storage/preset_ml_status.py#L41) · [write](../../Pelagia/storage/preset_ml_handoffs.py#L257) | Keep | `<uuid 336>` |
| `stage` | `stage_name` · required | Processing stage selector for routing, admission and dependency checks. [read](../../Pelagia/storage/preset_ml_evidence.py#L32) · [write](../../Pelagia/storage/preset_ml_handoffs.py#L257) | Keep | `preprocess_frames` |
| `status` | `job_status` · required · `'queued'::job_status` | Lifecycle state consulted by the module for eligibility, progress, history or display. [read](../../Pelagia/storage/preset_ml_status.py#L17) · [write](../../Pelagia/storage/oracle_job_recovery.py#L227) | Keep | `succeeded` |
| `priority` | `integer` · required · `100` | Scheduling order or stream tie-breaking priority. [read](../../Pelagia/storage/preset_ml_handoffs.py#L79) · [write](../../Pelagia/storage/preset_ml_handoffs.py#L257) | Keep | `100` |
| `attempt_count` | `integer` · required · `0` | Retry/lease attempt counter used for policy and diagnosis. [read](../../Pelagia/storage/postgres.py#L2308) · [write](../../Pelagia/storage/preset_ml_capacity.py#L47) | Keep | `1` |
| `max_attempts` | `integer` · required · `3` | Retry policy bound for this job independent of global defaults. [read](../../Pelagia/storage/preset_ml_handoffs.py#L79) · [write](../../Pelagia/storage/preset_ml_handoffs.py#L257) | Keep | `3` |
| `available_at` | `timestamp with time zone` · required · `now()` | Earliest time a job or outbox item may be claimed. [read](../../Pelagia/storage/postgres.py#L11895) · [write](../../Pelagia/storage/preset_ml_capacity.py#L47) | Keep | `2026-10-28T<time>` |
| `failure_category` | `text` · nullable | Machine-readable error category driving retry and operational filtering. [read](../../Pelagia/storage/oracle_job_recovery.py#L227) · [write](../../Pelagia/storage/oracle_job_recovery.py#L227) | Keep | NULL in sample |
| `idempotency_key` | `text` · nullable | Uniqueness/retry key scoped to the initiating project or parent operation. [read](../../Pelagia/services/asset_preparation.py#L234) · [write](../../Pelagia/storage/preset_ml_handoffs.py#L257) | Keep | `<text 90 chars>` |
| `lease_expires_at` | `timestamp with time zone` · nullable | Controls claim expiration and recovery eligibility. [read](../../Pelagia/services/project_archive_snapshot.py#L351) · [write](../../Pelagia/storage/preset_ml_capacity.py#L47) | Keep | NULL in sample |
| `lease_token` | `uuid` · nullable | Fences stale workers from completing a claim after a retry or lease transfer. [read](../../Pelagia/workers/stages/registry_transfer.py#L149) · [write](../../Pelagia/storage/preset_ml_capacity.py#L47) | Keep | NULL in sample |
| `worker_id` | `text` · nullable | Identity or link for worker within this record’s owning contract. [read](../../Pelagia/workers/stages/registry_transfer.py#L149) · [write](../../Pelagia/storage/preset_ml_capacity.py#L47) | Keep | NULL in sample |
| `submitted_by_user_id` | `text` · nullable | Stable submitting account used for ownership, fairness or audit. [write](../../Pelagia/storage/preset_ml_handoffs.py#L257) | Keep | `<uuid 367>` |
| `submitted_by_username` | `text` · nullable | Historical submitting actor label, also useful when a stable actor ID is unavailable. [write](../../Pelagia/storage/preset_ml_handoffs.py#L257) | Keep | `<text 6 chars>` |
| `payload` | `jsonb` · required · `'{}'::jsonb` | Worker input and dispatch contract. Immutable accepted intent is needed for retry and provenance. [read](../../Pelagia/storage/preset_ml_evidence.py#L32) · [write](../../Pelagia/storage/preset_ml_handoffs.py#L257) | Keep | `{"frame_ids":["<uuid 547>","<uuid 548>","<uuid 549>","…"],"apply_mask":false,"command_type":"<text 17 chars>","crop_enabled":false,"command_version":1,"max_field_value":255,"min_field_value":20}` |
| `result` | `jsonb` · nullable | Terminal output and coverage fields. Keep IDs used by recovery and downstream jobs. Bound descriptive or repeated details. [read](../../Pelagia/storage/processing_readiness.py#L66) · [write](../../Pelagia/storage/postgres.py#L12061) | Compact | `{"stage":"preprocess_frames","run_id":"<uuid 235>","run_ids":["<uuid 235>"],"timings":{"total_ms":58657.535,"phases_ms":"<object with 15 keys>","unit_count":263,"measured_ms":22185.251,"…":"<6 more keys>"},"asset_id":"<uuid 336>","asset_ids":["<uuid 336>"],"frame_ids":["<uuid 547>","<uuid 548>","<uuid 549>","…"],"project_id":"<uuid 337>","…":"<2 more keys>"}` |
| `progress` | `jsonb` · required · `'{}'::jsonb` | Frequently updated progress and wait status for Queue/Status. Retain last useful terminal state or a bounded summary. [read](../../Pelagia/storage/processing_readiness.py#L66) · [write](../../Pelagia/storage/preset_ml_handoffs.py#L257) | Expire | `{"unit":"<text 6 chars>","phase":"finalizing","rates":{"method":"recent_progress","window_seconds":22.497349446173757,"units_per_second":11.690266030193605},"stage":"preprocess_frames","total":263,"failed":0,"current":{"phase":"finalizing"},"message":"<text 23 chars>","…":"<12 more keys>"}` |
| `logs_tail` | `jsonb` · required · `'[]'::jsonb` | In-row diagnostic tail. Govern independently from structured job state. | Expire | `[]` |
| `summary` | `text` · nullable | Queue-facing condensed fields. Verify the UI and recovery consumers before merging with result or progress. [read](../../Pelagia/storage/project_finalization.py#L272) · [write](../../Pelagia/storage/preset_ml_handoffs.py#L257) | Compact | `<text 23 chars>` |
| `control_reason` | `text` · nullable | Recorded explanation for an explicit scheduling/pause/cancellation control. [read](../../Pelagia/storage/preset_ml_status.py#L17) · [write](../../Pelagia/storage/oracle_job_recovery.py#L227) | Keep | NULL in sample |
| `error_message` | `text` · nullable | Human-readable failure detail from the last failed operation. [read](../../Pelagia/storage/preset_ml_status.py#L17) · [write](../../Pelagia/storage/oracle_job_recovery.py#L227) | Keep | NULL in sample |
| `created_at` | `timestamp with time zone` · required · `now()` | Creation timestamp for ordering, provenance and record lifecycle. [read](../../Pelagia/storage/processing_readiness.py#L66) · [write](../../Pelagia/storage/postgres.py#L11895) | Keep | `2026-10-28T<time>` |
| `updated_at` | `timestamp with time zone` · required · `now()` | Latest mutable state timestamp, used for freshness, version checks or listing. [read](../../Pelagia/storage/dashboard.py#L838) · [write](../../Pelagia/storage/preset_ml_capacity.py#L47) | Keep | `2026-10-28T<time>` |
| `started_at` | `timestamp with time zone` · nullable | Execution start timestamp used to measure progress and maintain lifecycle history. [write](../../Pelagia/storage/preset_ml_capacity.py#L47) | Keep | `2026-10-28T<time>` |
| `finished_at` | `timestamp with time zone` · nullable | Terminal execution timestamp used in queue history and retention. [read](../../Pelagia/storage/recipe_observation_projection.py#L504) · [write](../../Pelagia/storage/preset_ml_capacity.py#L47) | Keep | `2026-10-28T<time>` |
| `archived_at` | `timestamp with time zone` · nullable | Recorded archive timestamp and visibility/retention boundary. [read](../../Pelagia/storage/oracle_job_recovery.py#L42) · [write](../../Pelagia/storage/oracle_job_recovery.py#L227) | Keep | NULL in sample |
| `archived_by_user_id` | `text` · nullable | Identity or link for archived by user within this record’s owning contract. [write](../../Pelagia/storage/dashboard.py#L407) | Keep | NULL in sample |
| `archived_by_username` | `text` · nullable | Historical actor label for archiving a terminal job. [write](../../Pelagia/storage/dashboard.py#L407) | Keep | NULL in sample |
| `archive_reason` | `text` · nullable | Explains explicit operator archival of a terminal job. [write](../../Pelagia/storage/dashboard.py#L407) | Keep historical | NULL in sample |

<details>
<summary>Redacted production row excerpt 1</summary>

```json
{
  "id": "<uuid 546>",
  "project_id": "<uuid 337>",
  "run_id": "<uuid 235>",
  "asset_id": "<uuid 336>",
  "payload": {
    "frame_ids": "<array excerpt>",
    "apply_mask": false,
    "command_type": "<text 17 chars>",
    "crop_enabled": false,
    "…": "<3 more keys>"
  },
  "result": {
    "stage": "preprocess_frames",
    "run_id": "<uuid 235>",
    "run_ids": "<array excerpt>",
    "timings": "<object with 10 keys>",
    "…": "<6 more keys>"
  },
  "progress": {
    "unit": "<text 6 chars>",
    "phase": "finalizing",
    "rates": "<object with 3 keys>",
    "stage": "preprocess_frames",
    "…": "<16 more keys>"
  },
  "logs_tail": []
}
```

</details>

### job_events

Append-only job transitions and emitted details. Preserve material events and bound routine history.

**Decision** Expire. **Allocated** 1.70 GiB. **Estimated live rows** 90,008. **Redacted rows** 10 distinct examples from bounded probes.

**Schema and runtime** [schema.sql](../../Pelagia/storage/sql/schema.sql#L1047) · [Write · hold_claim](../../Pelagia/storage/oracle_job_recovery.py#L82) · [append_job_event](../../Pelagia/storage/postgres.py#L10967) · [list_job_events](../../Pelagia/storage/postgres.py#L11180)

**Primary key** `(id)`

<details>
<summary>PostgreSQL constraints</summary>

- `FOREIGN KEY (job_id) REFERENCES processing_jobs(id) ON DELETE CASCADE`
- `PRIMARY KEY (id)`

</details>

| Column | Production type and default | Use and evidence | Decision | Production example |
| --- | --- | --- | --- | --- |
| `id` | `bigint` · required · `nextval('job_events_id_seq'::regclass)` | Stable identity of this row, used for API references, relationships or idempotent writes. | Keep | `1140856` |
| `job_id` | `uuid` · nullable | Queue/job identity for traceability, status or join to initiating work. [write](../../Pelagia/storage/oracle_job_recovery.py#L82) | Expire | `<uuid 354>` |
| `event_type` | `text` · required | Machine-readable event discriminator supporting event filtering and interpretation. [write](../../Pelagia/storage/oracle_job_recovery.py#L82) | Expire | `job.created` |
| `payload` | `jsonb` · required · `'{}'::jsonb` | Event-specific transitions, progress or diagnosis. Keep material events through an explicit lifecycle. [write](../../Pelagia/storage/oracle_job_recovery.py#L82) | Expire | `{"stage":"extract_frames","run_id":"<uuid 288>","status":"queued","asset_id":"<uuid 355>","priority":100,"depends_on":[],"project_id":"<uuid 291>","submitted_by_user_id":"<uuid 356>","…":"<1 more keys>"}` |
| `created_at` | `timestamp with time zone` · required · `now()` | Creation timestamp for ordering, provenance and record lifecycle. | Expire | `2026-11-18T<time>` |

<details>
<summary>Redacted production row excerpt 1</summary>

```json
{
  "id": 1140856,
  "job_id": "<uuid 354>",
  "event_type": "job.created",
  "payload": {
    "stage": "extract_frames",
    "run_id": "<uuid 288>",
    "status": "queued",
    "asset_id": "<uuid 355>",
    "…": "<5 more keys>"
  }
}
```

</details>

### logs

Operational diagnostics with event context. Bound retention according to severity and debugging need.

**Decision** Expire. **Allocated** 6.39 GiB. **Estimated live rows** 2,055,542. **Redacted rows** 14 distinct examples from bounded probes.

**Schema and runtime** [schema.sql](../../Pelagia/storage/sql/schema.sql#L1073) · [append_log](../../Pelagia/storage/postgres.py#L10974) · [list_logs](../../Pelagia/storage/postgres.py#L11201) · [prune_operational_logs](../../Pelagia/storage/postgres.py#L11237)

**Primary key** `(id)`

<details>
<summary>PostgreSQL constraints</summary>

- `FOREIGN KEY (asset_id) REFERENCES raw_assets(id) ON DELETE SET NULL`
- `FOREIGN KEY (job_id) REFERENCES processing_jobs(id) ON DELETE SET NULL`
- `PRIMARY KEY (id)`
- `FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE RESTRICT`
- `FOREIGN KEY (run_id) REFERENCES runs(id) ON DELETE SET NULL`

</details>

| Column | Production type and default | Use and evidence | Decision | Production example |
| --- | --- | --- | --- | --- |
| `id` | `bigint` · required · `nextval('logs_id_seq'::regclass)` | Stable identity of this row, used for API references, relationships or idempotent writes. | Keep | `3777507` |
| `project_id` | `uuid` · required | Project ownership and isolation. Preserve the scoped join and lifecycle fence even where project membership can be inferred. | Keep | `<uuid 337>` |
| `created_at` | `timestamp with time zone` · required · `now()` | Creation timestamp for ordering, provenance and record lifecycle. | Expire | `2026-10-28T<time>` |
| `level` | `text` · required · `'info'::text` | Log severity used by diagnostic filtering and retention. | Expire | `info` |
| `logger` | `text` · required · `'pelagia'::text` | Log producer/category used to identify emitting subsystem. | Expire | `pelagia` |
| `event_type` | `text` · required | Machine-readable event discriminator supporting event filtering and interpretation. | Expire | `job.handler_completed` |
| `message` | `text` · nullable | Human-readable diagnostic paired with structured event and correlation fields. | Expire | `<text 28 chars>` |
| `run_id` | `uuid` · nullable | Binds the record to its acquisition run or, for externally registered model artifacts, the Oracle run. | Expire | `<uuid 235>` |
| `asset_id` | `uuid` · nullable | Binds the row to the input/raw asset for lookup, coverage or project scope. | Expire | `<uuid 336>` |
| `job_id` | `uuid` · nullable | Queue/job identity for traceability, status or join to initiating work. | Expire | `<uuid 369>` |
| `worker_id` | `text` · nullable | Identity or link for worker within this record’s owning contract. | Expire | `<text 19 chars>` |
| `request_id` | `text` · nullable | Correlates and deduplicates an incoming operation under its owning scope. | Expire | NULL in sample |
| `duration_ms` | `double precision` · nullable | Elapsed operation time in milliseconds used for runtime diagnostics. | Expire | `164593.7425517477` |
| `payload` | `jsonb` · required · `'{}'::jsonb` | Structured diagnostic context, including per-phase timings. Apply severity and operational retention policy. | Expire | `{"pid":"<integer identifier>","stage":"preprocess_frames","timings":{"total_ms":164563.362,"phases_ms":"<object with 15 keys>","unit_count":263,"measured_ms":16681.782,"…":"<6 more keys>"},"hostname":"<text 12 chars>","result_keys":["<text 8 chars>","<text 9 chars>","<text 11 chars>","…"]}` |

<details>
<summary>Redacted production row excerpt 1</summary>

```json
{
  "id": 3777507,
  "project_id": "<uuid 337>",
  "created_at": "2026-10-28T<time>",
  "level": "info",
  "payload": {
    "pid": "<integer identifier>",
    "stage": "preprocess_frames",
    "timings": "<object with 10 keys>",
    "hostname": "<text 12 chars>",
    "…": "<1 more keys>"
  }
}
```

</details>

### worker_sessions

Worker capabilities, heartbeat, lease and stop state. Retain current sessions and useful recent diagnostics.

**Decision** Expire. **Allocated** 552.00 KiB. **Estimated live rows** 1,181. **Redacted rows** 2 distinct examples from bounded probes.

**Schema and runtime** [schema.sql](../../Pelagia/storage/sql/schema.sql#L1031) · [Read · list_worker_sessions](../../Pelagia/storage/postgres.py#L2438) · [Write · touch_worker](../../Pelagia/storage/postgres.py#L11608)

**Primary key** `(worker_id)`

<details>
<summary>PostgreSQL constraints</summary>

- `FOREIGN KEY (leased_job_id) REFERENCES processing_jobs(id) ON DELETE SET NULL`
- `PRIMARY KEY (worker_id)`

</details>

| Column | Production type and default | Use and evidence | Decision | Production example |
| --- | --- | --- | --- | --- |
| `worker_id` | `text` · required | Identity or link for worker within this record’s owning contract. [read](../../Pelagia/storage/postgres.py#L2438) · [write](../../Pelagia/storage/postgres.py#L11608) | Expire | `<text 19 chars>` |
| `pid` | `integer` · nullable | Worker process identifier used for status and troubleshooting. [write](../../Pelagia/storage/postgres.py#L11608) | Expire | `<integer identifier>` |
| `status` | `text` · required · `'idle'::text` | Lifecycle state consulted by the module for eligibility, progress, history or display. [read](../../Pelagia/storage/postgres.py#L8956) · [write](../../Pelagia/storage/postgres.py#L11608) | Expire | `stopped` |
| `leased_job_id` | `uuid` · nullable | Identity or link for leased job within this record’s owning contract. [write](../../Pelagia/storage/postgres.py#L11608) | Expire | NULL in sample |
| `capabilities` | `jsonb` · required · `'[]'::jsonb` | Worker-advertised capabilities used in scheduling and status. [read](../../Pelagia/storage/postgres.py#L8956) · [write](../../Pelagia/storage/postgres.py#L11608) | Expire | `["<text 14 chars>","<text 16 chars>","<text 17 chars>","…"]` |
| `metadata` | `jsonb` · required · `'{}'::jsonb` | Extensible attributes interpreted by the owning code and archive/export paths. Inspect per-table sample keys before promoting or retiring any key. [write](../../Pelagia/storage/postgres.py#L11608) | Expire | `{"hostname":"<text 12 chars>","virtual_env":"","runtime_profile":"<text 3 chars>","python_executable":"<text 25 chars>"}` |
| `shutdown_requested` | `boolean` · required · `false` | Shutdown requested flag in the owning workflow. See table constraints and callers for transitions. [read](../../Pelagia/storage/postgres.py#L8956) · [write](../../Pelagia/storage/postgres.py#L11608) | Expire | `false` |
| `last_heartbeat` | `timestamp with time zone` · required · `now()` | Last worker contact used to determine activity or stale lease handling. [read](../../Pelagia/storage/postgres.py#L2438) · [write](../../Pelagia/storage/postgres.py#L11608) | Expire | `2026-12-10T<time>` |
| `updated_at` | `timestamp with time zone` · required · `now()` | Latest mutable state timestamp, used for freshness, version checks or listing. [read](../../Pelagia/storage/postgres.py#L2438) · [write](../../Pelagia/storage/postgres.py#L11678) | Expire | `2026-12-10T<time>` |

<details>
<summary>Redacted production row excerpt 1</summary>

```json
{
  "worker_id": "<text 19 chars>",
  "pid": "<integer identifier>",
  "status": "stopped",
  "leased_job_id": null,
  "capabilities": [
    "<text 14 chars>",
    "<text 16 chars>",
    "<text 17 chars>",
    "…"
  ],
  "metadata": {
    "hostname": "<text 12 chars>",
    "virtual_env": "",
    "runtime_profile": "<text 3 chars>",
    "python_executable": "<text 25 chars>"
  }
}
```

</details>

### processing_job_dispatches

Idempotent dispatch outbox and generated child job bindings. Reclaim terminal detail only after retry and dependency checks.

**Decision** Keep. **Allocated** 32.00 KiB. **Estimated live rows** 0. **Redacted rows** 0 distinct examples from bounded probes.

**Schema and runtime** [schema.sql](../../Pelagia/storage/sql/schema.sql#L1057) · [0023_job_retry_dispatch.sql](../../Pelagia/storage/sql/migrations/0023_job_retry_dispatch.sql#L14) · [Read · overview_backlog](../../Pelagia/storage/dashboard.py#L118) · [Write · cancel_processing_submission](../../Pelagia/storage/postgres.py#L9942)

**Primary key** `(id)`

<details>
<summary>PostgreSQL constraints</summary>

- `FOREIGN KEY (child_job_id) REFERENCES processing_jobs(id) ON DELETE SET NULL`
- `FOREIGN KEY (parent_job_id) REFERENCES processing_jobs(id) ON DELETE CASCADE`
- `PRIMARY KEY (id)`
- `FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE RESTRICT`
- `UNIQUE (project_id, idempotency_key)`

</details>

| Column | Production type and default | Use and evidence | Decision | Illustrative value |
| --- | --- | --- | --- | --- |
| `id` | `uuid` · required · `gen_random_uuid()` | Stable identity of this row, used for API references, relationships or idempotent writes. [read](../../Pelagia/services/processing_populations.py#L556) · [write](../../Pelagia/storage/postgres.py#L12359) | Keep | `<UUID>` |
| `project_id` | `uuid` · required | Project ownership and isolation. Preserve the scoped join and lifecycle fence even where project membership can be inferred. [read](../../Pelagia/services/asset_preparation.py#L310) · [write](../../Pelagia/storage/postgres.py#L12298) | Keep | `<UUID>` |
| `parent_job_id` | `uuid` · required | Owner job of the outbox dispatch or parent in the job graph. [read](../../Pelagia/services/asset_preparation.py#L310) · [write](../../Pelagia/storage/postgres.py#L9942) | Keep | `<UUID>` |
| `idempotency_key` | `text` · required | Uniqueness/retry key scoped to the initiating project or parent operation. [read](../../Pelagia/storage/postgres.py#L12308) · [write](../../Pelagia/storage/postgres.py#L12298) | Keep | `<reference key>` |
| `job_spec` | `jsonb` · required | Immutable child job specification used to materialize a queued dispatch. [write](../../Pelagia/storage/postgres.py#L12298) | Keep | `{"stage":"preprocess_frames","payload":{}}` |
| `status` | `text` · required · `'pending'::text` | Lifecycle state consulted by the module for eligibility, progress, history or display. [read](../../Pelagia/services/asset_preparation.py#L310) · [write](../../Pelagia/storage/postgres.py#L9942) | Keep | `pending` |
| `child_job_id` | `uuid` · nullable | Job materialized or launched on behalf of this request. [read](../../Pelagia/services/processing_populations.py#L329) · [write](../../Pelagia/storage/postgres.py#L12359) | Keep | `<UUID>` |
| `error_message` | `text` · nullable | Human-readable failure detail from the last failed operation. [read](../../Pelagia/storage/postgres.py#L12449) · [write](../../Pelagia/storage/postgres.py#L12359) | Keep | `<text>` |
| `available_at` | `timestamp with time zone` · required · `now()` | Earliest time a job or outbox item may be claimed. | Keep | `2026-01-01T12:00:00Z` |
| `materialized_at` | `timestamp with time zone` · nullable | Timestamp of materialized for ordering, freshness or audit. [write](../../Pelagia/storage/postgres.py#L12359) | Keep | `2026-01-01T12:00:00Z` |
| `created_at` | `timestamp with time zone` · required · `now()` | Creation timestamp for ordering, provenance and record lifecycle. [read](../../Pelagia/services/asset_preparation.py#L310) | Keep | `2026-01-01T12:00:00Z` |
| `updated_at` | `timestamp with time zone` · required · `now()` | Latest mutable state timestamp, used for freshness, version checks or listing. [write](../../Pelagia/storage/postgres.py#L12359) | Keep | `2026-01-01T12:00:00Z` |

The bounded live probe returned zero rows. The examples describe the column types or likely contract shapes.

### processing_job_dependencies

Dependencies that gate job claims. Prune only with the parent job lifecycle.

**Decision** Keep. **Allocated** 16.00 KiB. **Estimated live rows** 0. **Redacted rows** 0 distinct examples from bounded probes.

**Schema and runtime** [schema.sql](../../Pelagia/storage/sql/schema.sql#L873) · [Read · get_queue_status_snapshot](../../Pelagia/storage/postgres.py#L2163) · [Write · register_planned_run](../../Pelagia/storage/postgres.py#L2536)

**Primary key** `(job_id, depends_on_job_id)`

<details>
<summary>PostgreSQL constraints</summary>

- `FOREIGN KEY (depends_on_job_id) REFERENCES processing_jobs(id) ON DELETE CASCADE`
- `FOREIGN KEY (job_id) REFERENCES processing_jobs(id) ON DELETE CASCADE`
- `PRIMARY KEY (job_id, depends_on_job_id)`

</details>

| Column | Production type and default | Use and evidence | Decision | Illustrative value |
| --- | --- | --- | --- | --- |
| `job_id` | `uuid` · required | Queue/job identity for traceability, status or join to initiating work. [read](../../Pelagia/storage/postgres.py#L2163) · [write](../../Pelagia/storage/postgres.py#L2536) | Keep | `<UUID>` |
| `depends_on_job_id` | `uuid` · required | Required predecessor job that gates claim eligibility. [read](../../Pelagia/storage/postgres.py#L2163) · [write](../../Pelagia/storage/postgres.py#L2536) | Keep | `<UUID>` |

The bounded live probe returned zero rows. The examples describe the column types or likely contract shapes.

### processing_submissions

User request, idempotency digest, planning, claim and result state. Keep the accepted request and essential outcome.

**Decision** Compact. **Allocated** 34.37 MiB. **Estimated live rows** 8. **Redacted rows** 4 distinct examples from bounded probes.

**Schema and runtime** [schema.sql](../../Pelagia/storage/sql/schema.sql#L913) · [0031_processing_submissions.sql](../../Pelagia/storage/sql/migrations/0031_processing_submissions.sql#L2) · [Read · purge_project](../../Pelagia/storage/project_purge.py#L80) · [Write · _freeze_membership](../../Pelagia/services/processing_populations.py#L270)

**Primary key** `(id)`

**Referenced by** [`processing_population_assets`](#processing_population_assets), [`processing_series`](#processing_series), [`processing_submission_jobs`](#processing_submission_jobs), [`processing_submission_units`](#processing_submission_units).

<details>
<summary>PostgreSQL constraints</summary>

- `CHECK ((kind = ANY (ARRAY['queue'::text, 'series'::text, 'versioned_population'::text])))`
- `PRIMARY KEY (id)`
- `FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE RESTRICT`
- `UNIQUE (project_id, request_id)`
- `CHECK ((status = ANY (ARRAY['accepted'::text, 'planning'::text, 'processing'::text, 'succeeded'::text, 'failed'::text, 'cancelled'::text])))`

</details>

| Column | Production type and default | Use and evidence | Decision | Production example |
| --- | --- | --- | --- | --- |
| `id` | `uuid` · required · `gen_random_uuid()` | Stable identity of this row, used for API references, relationships or idempotent writes. [read](../../Pelagia/storage/dashboard.py#L838) · [write](../../Pelagia/services/processing_populations.py#L270) | Keep | `<uuid 740>` |
| `project_id` | `uuid` · required | Project ownership and isolation. Preserve the scoped join and lifecycle fence even where project membership can be inferred. [read](../../Pelagia/storage/dashboard.py#L118) · [write](../../Pelagia/services/processing_populations.py#L270) | Keep | `<uuid 337>` |
| `request_id` | `uuid` · required | Correlates and deduplicates an incoming operation under its owning scope. [read](../../Pelagia/services/processing_populations.py#L163) · [write](../../Pelagia/storage/postgres.py#L9388) | Keep | `<uuid 783>` |
| `kind` | `text` · required | Discriminator for row subtype or operation dispatch. Review cases before replacing the representation. [read](../../Pelagia/services/processing_populations.py#L163) · [write](../../Pelagia/storage/postgres.py#L9388) | Keep | `queue` |
| `request` | `jsonb` · required | Accepted request parameters, scope and options used by the planner. [read](../../Pelagia/services/processing_populations.py#L163) · [write](../../Pelagia/storage/postgres.py#L9388) | Keep | `{"stage":"preprocess_frames","dry_run":false,"filters":{"run_id":null,"asset_ids":[],"end_frame":null,"frame_ids":[],"…":"<6 more keys>"},"options":{"apply_mask":false,"crop_enabled":false,"max_field_value":255,"min_field_value":20},"priority":null}` |
| `request_hash` | `text` · required | Validates idempotent retries of accepted requests. [write](../../Pelagia/storage/postgres.py#L9388) | Keep | `<hex 64 chars>` |
| `status` | `text` · required · `'accepted'::text` | Lifecycle state consulted by the module for eligibility, progress, history or display. [read](../../Pelagia/storage/dashboard.py#L118) · [write](../../Pelagia/services/processing_populations.py#L270) | Keep | `succeeded` |
| `claim_token` | `uuid` · nullable | Planner ownership fence against stale concurrent claims. [read](../../Pelagia/storage/project_purge.py#L80) · [write](../../Pelagia/services/processing_populations.py#L270) | Keep | NULL in sample |
| `claim_expires_at` | `timestamp with time zone` · nullable | Planner claim expiry for retry/recovery. [read](../../Pelagia/storage/project_purge.py#L80) · [write](../../Pelagia/services/processing_populations.py#L270) | Keep | NULL in sample |
| `result` | `jsonb` · nullable | Planner outcome, job/series bindings and counts. Preserve durable bindings before trimming transient detail. [write](../../Pelagia/storage/postgres.py#L9580) | Compact | `{"unit":"<text 6 chars>","stage":"preprocess_frames","job_count":3285,"matched_count":863846,"max_units_per_job":1000,"max_input_bytes_per_job":1000000000}` |
| `error` | `text` · nullable | Structured failure state for diagnosis, UI and retry logic. [read](../../Pelagia/storage/postgres.py#L9529) · [write](../../Pelagia/services/processing_populations.py#L525) | Keep | `<text 53 chars>` |
| `submitted_by_user_id` | `text` · nullable | Stable submitting account used for ownership, fairness or audit. [write](../../Pelagia/storage/postgres.py#L9388) | Keep | `<uuid 367>` |
| `submitted_by_username` | `text` · nullable | Historical submitting actor label, also useful when a stable actor ID is unavailable. [write](../../Pelagia/storage/postgres.py#L9388) | Keep | `<text 6 chars>` |
| `created_at` | `timestamp with time zone` · required · `now()` | Creation timestamp for ordering, provenance and record lifecycle. [read](../../Pelagia/storage/postgres.py#L9371) · [write](../../Pelagia/storage/postgres.py#L9529) | Keep | `2026-10-28T<time>` |
| `updated_at` | `timestamp with time zone` · required · `now()` | Latest mutable state timestamp, used for freshness, version checks or listing. | Keep | `2026-10-28T<time>` |
| `finished_at` | `timestamp with time zone` · nullable | Terminal execution timestamp used in queue history and retention. [write](../../Pelagia/services/processing_populations.py#L270) | Keep | `2026-10-28T<time>` |
| `selection_boundary` | `jsonb` · required · `'{}'::jsonb` | Frozen bound preventing late-arriving rows from silently changing a submission's membership. [write](../../Pelagia/services/processing_populations.py#L270) | Keep | `{"frame_order":"<text 14 chars>","created_before":"2026-10-28T<time>"}` |
| `planning_cursor` | `jsonb` · required · `'{}'::jsonb` | Resumes incremental planning at the correct position. [write](../../Pelagia/services/processing_populations.py#L270) | Keep | `{"asset_id":"<uuid 336>","frame_id":"<uuid 784>","created_at":"2026-10-28T<time>","frame_index":863846}` |
| `progress` | `jsonb` · required · `'{"phase": "finding_eligible", "job_count": 0, "failed_count": 0, "paused_count": 0, "queued_count": 0, "running_count": 0, "cancelled_count": 0, "completed_count": 0, "scheduled_count": 0, "more_jobs_being_prepared": true}'::jsonb` | Planner-facing counts and progress displayed during an accepted submission. [read](../../Pelagia/storage/dashboard.py#L118) · [write](../../Pelagia/services/processing_populations.py#L270) | Expire | `{"phase":"complete","job_count":3285,"failed_count":0,"paused_count":0,"queued_count":0,"running_count":0,"cancelled_count":0,"completed_count":0,"…":"<3 more keys>"}` |
| `last_planned_at` | `timestamp with time zone` · nullable | Timestamp of last planned for ordering, freshness or audit. [read](../../Pelagia/storage/postgres.py#L9485) · [write](../../Pelagia/services/processing_populations.py#L270) | Keep | `2026-10-28T<time>` |
| `planning_finished_at` | `timestamp with time zone` · nullable | Timestamp of planning finished for ordering, freshness or audit. [read](../../Pelagia/storage/dashboard.py#L838) · [write](../../Pelagia/services/processing_populations.py#L270) | Keep | `2026-10-28T<time>` |
| `next_plan_at` | `timestamp with time zone` · nullable | Timestamp of next plan for ordering, freshness or audit. [read](../../Pelagia/storage/postgres.py#L9529) · [write](../../Pelagia/services/processing_populations.py#L270) | Keep | NULL in sample |
| `cancellation_reason` | `text` · nullable | Operator or service reason for cancellation, used in terminal history. [write](../../Pelagia/storage/postgres.py#L9913) | Keep | NULL in sample |

<details>
<summary>Redacted production row excerpt 1</summary>

```json
{
  "id": "<uuid 740>",
  "project_id": "<uuid 337>",
  "request_id": "<uuid 783>",
  "kind": "queue",
  "request": {
    "stage": "preprocess_frames",
    "dry_run": false,
    "filters": "<object with 10 keys>",
    "options": "<object with 4 keys>",
    "…": "<1 more keys>"
  },
  "result": {
    "unit": "<text 6 chars>",
    "stage": "preprocess_frames",
    "job_count": 3285,
    "matched_count": 863846,
    "…": "<2 more keys>"
  },
  "selection_boundary": {
    "frame_order": "<text 14 chars>",
    "created_before": "2026-10-28T<time>"
  },
  "planning_cursor": {
    "asset_id": "<uuid 336>",
    "frame_id": "<uuid 784>",
    "created_at": "2026-10-28T<time>",
    "frame_index": 863846
  }
}
```

</details>

### processing_submission_units

Submission-stage/unit/job ownership and release state. Review indexes and lifecycle of released allocation history.

**Decision** Compact. **Allocated** 7.14 GiB. **Estimated live rows** 22,989,352. **Redacted rows** 14 distinct examples from bounded probes.

**Schema and runtime** [schema.sql](../../Pelagia/storage/sql/schema.sql#L934) · [0032_incremental_processing_submissions.sql](../../Pelagia/storage/sql/migrations/0032_incremental_processing_submissions.sql#L31) · [Read · overview_backlog](../../Pelagia/storage/dashboard.py#L118) · [Write · checkpoint_processing_submission](../../Pelagia/storage/postgres.py#L9607)

**Primary key** `(id)`

<details>
<summary>PostgreSQL constraints</summary>

- `FOREIGN KEY (job_id) REFERENCES processing_jobs(id) ON DELETE CASCADE`
- `PRIMARY KEY (id)`
- `FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE`
- `CHECK ((stage = ANY (ARRAY['preprocess_frames'::text, 'segment'::text, 'roi_refinement'::text])))`
- `FOREIGN KEY (step_id) REFERENCES processing_series_steps(id) ON DELETE CASCADE`
- `FOREIGN KEY (submission_id) REFERENCES processing_submissions(id) ON DELETE CASCADE`
- `UNIQUE (submission_id, stage, unit_id)`

</details>

| Column | Production type and default | Use and evidence | Decision | Production example |
| --- | --- | --- | --- | --- |
| `id` | `uuid` · required · `gen_random_uuid()` | Stable identity of this row, used for API references, relationships or idempotent writes. [read](../../Pelagia/storage/postgres.py#L9886) · [write](../../Pelagia/storage/postgres.py#L9886) | Keep | `<uuid 750>` |
| `submission_id` | `uuid` · required | Identity or link for submission within this record’s owning contract. [read](../../Pelagia/storage/postgres.py#L9886) · [write](../../Pelagia/storage/postgres.py#L9886) | Keep | `<uuid 740>` |
| `project_id` | `uuid` · required | Project ownership and isolation. Preserve the scoped join and lifecycle fence even where project membership can be inferred. [read](../../Pelagia/storage/dashboard.py#L118) · [write](../../Pelagia/storage/postgres.py#L9607) | Keep | `<uuid 337>` |
| `stage` | `text` · required | Processing stage selector for routing, admission and dependency checks. [read](../../Pelagia/storage/dashboard.py#L838) · [write](../../Pelagia/storage/postgres.py#L9607) | Keep | `preprocess_frames` |
| `step_id` | `uuid` · nullable | Identity or link for step within this record’s owning contract. [write](../../Pelagia/storage/postgres.py#L9607) | Keep | NULL in sample |
| `unit_id` | `uuid` · required | Identity or link for unit within this record’s owning contract. [read](../../Pelagia/storage/dashboard.py#L838) · [write](../../Pelagia/storage/postgres.py#L9607) | Keep | `<uuid 752>` |
| `job_id` | `uuid` · required | Queue/job identity for traceability, status or join to initiating work. [read](../../Pelagia/storage/dashboard.py#L118) · [write](../../Pelagia/storage/postgres.py#L9607) | Keep | `<uuid 751>` |
| `created_at` | `timestamp with time zone` · required · `now()` | Creation timestamp for ordering, provenance and record lifecycle. [read](../../Pelagia/storage/postgres.py#L9886) · [write](../../Pelagia/storage/postgres.py#L9886) | Keep | `2026-10-28T<time>` |
| `released_at` | `timestamp with time zone` · nullable | Releases the current unit claim. Retain until retry, ownership and historical coverage requirements are met. [read](../../Pelagia/storage/dashboard.py#L118) · [write](../../Pelagia/storage/postgres.py#L9886) | Keep until expired | `2026-10-28T<time>` |

<details>
<summary>Redacted production row excerpt 1</summary>

```json
{
  "id": "<uuid 750>",
  "submission_id": "<uuid 740>",
  "project_id": "<uuid 337>",
  "stage": "preprocess_frames"
}
```

</details>

### processing_submission_jobs

Submission-to-job and step membership. Retain lineage or replace with a verified terminal summary.

**Decision** Keep. **Allocated** 6.21 MiB. **Estimated live rows** 27,718. **Redacted rows** 10 distinct examples from bounded probes.

**Schema and runtime** [schema.sql](../../Pelagia/storage/sql/schema.sql#L945) · [0032_incremental_processing_submissions.sql](../../Pelagia/storage/sql/migrations/0032_incremental_processing_submissions.sql#L44) · [Read · _checkpoint_page](../../Pelagia/services/processing_populations.py#L511) · [Write · _checkpoint_page](../../Pelagia/services/processing_populations.py#L494)

**Primary key** `(submission_id, job_id)`

<details>
<summary>PostgreSQL constraints</summary>

- `FOREIGN KEY (job_id) REFERENCES processing_jobs(id) ON DELETE CASCADE`
- `PRIMARY KEY (submission_id, job_id)`
- `FOREIGN KEY (step_id) REFERENCES processing_series_steps(id) ON DELETE CASCADE`
- `FOREIGN KEY (submission_id) REFERENCES processing_submissions(id) ON DELETE CASCADE`

</details>

| Column | Production type and default | Use and evidence | Decision | Production example |
| --- | --- | --- | --- | --- |
| `submission_id` | `uuid` · required | Identity or link for submission within this record’s owning contract. [read](../../Pelagia/storage/dashboard.py#L838) · [write](../../Pelagia/services/processing_populations.py#L494) | Keep | `<uuid 740>` |
| `job_id` | `uuid` · required | Queue/job identity for traceability, status or join to initiating work. [read](../../Pelagia/storage/dashboard.py#L838) · [write](../../Pelagia/services/processing_populations.py#L494) | Keep | `<uuid 739>` |
| `step_id` | `uuid` · nullable | Identity or link for step within this record’s owning contract. [read](../../Pelagia/storage/dashboard.py#L838) · [write](../../Pelagia/storage/postgres.py#L9602) | Keep | NULL in sample |
| `created_at` | `timestamp with time zone` · required · `now()` | Creation timestamp for ordering, provenance and record lifecycle. [read](../../Pelagia/storage/dashboard.py#L838) | Keep | `2026-10-28T<time>` |

<details>
<summary>Redacted production row excerpt 1</summary>

```json
{
  "submission_id": "<uuid 740>",
  "job_id": "<uuid 739>",
  "step_id": null,
  "created_at": "2026-10-28T<time>"
}
```

</details>

### processing_population_assets

Frozen source population and child execution outcomes. Needed to audit the cohort.

**Decision** Keep. **Allocated** 30.84 MiB. **Estimated live rows** 16,464. **Redacted rows** 10 distinct examples from bounded probes.

**Schema and runtime** [0047_versioned_processing_populations.sql](../../Pelagia/storage/sql/migrations/0047_versioned_processing_populations.sql#L12) · [Read · overview_backlog](../../Pelagia/storage/dashboard.py#L118) · [Write · _freeze_membership](../../Pelagia/services/processing_populations.py#L216)

**Primary key** `(submission_id, asset_id)`

<details>
<summary>PostgreSQL constraints</summary>

- `FOREIGN KEY (asset_id) REFERENCES raw_assets(id) ON DELETE RESTRICT`
- `FOREIGN KEY (asset_id, project_id, acquisition_run_id) REFERENCES raw_assets(id, project_id, run_id) ON DELETE RESTRICT`
- `FOREIGN KEY (child_job_id, project_id) REFERENCES processing_jobs(id, project_id) ON DELETE RESTRICT`
- `FOREIGN KEY (child_run_id, project_id) REFERENCES processing_runs(id, project_id) ON DELETE RESTRICT`
- `PRIMARY KEY (submission_id, asset_id)`
- `CHECK (("position" > 0))`
- `FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE RESTRICT`
- `CHECK ((source_size_bytes >= 0))`
- `CHECK ((state = ANY (ARRAY['pending'::text, 'planned'::text, 'blocked'::text])))`
- `FOREIGN KEY (submission_id) REFERENCES processing_submissions(id) ON DELETE CASCADE`
- `UNIQUE (submission_id, "position")`

</details>

| Column | Production type and default | Use and evidence | Decision | Production example |
| --- | --- | --- | --- | --- |
| `submission_id` | `uuid` · required | Identity or link for submission within this record’s owning contract. [read](../../Pelagia/storage/dashboard.py#L118) · [write](../../Pelagia/services/processing_populations.py#L216) | Keep | `<uuid 599>` |
| `project_id` | `uuid` · required | Project ownership and isolation. Preserve the scoped join and lifecycle fence even where project membership can be inferred. [read](../../Pelagia/services/processing_populations.py#L302) · [write](../../Pelagia/services/processing_populations.py#L216) | Keep | `<uuid 2>` |
| `position` | `bigint` · required | Stable ordered position for pagination, replay or exported membership. [read](../../Pelagia/services/processing_populations.py#L302) · [write](../../Pelagia/services/processing_populations.py#L216) | Keep | `2973` |
| `asset_id` | `uuid` · required | Binds the row to the input/raw asset for lookup, coverage or project scope. [read](../../Pelagia/services/processing_populations.py#L302) · [write](../../Pelagia/services/processing_populations.py#L216) | Keep | `<uuid 598>` |
| `acquisition_run_id` | `uuid` · required | Binds the selected asset/observation to the original acquisition rather than the processing run. [read](../../Pelagia/services/processing_populations.py#L302) · [write](../../Pelagia/services/processing_populations.py#L216) | Keep | `<uuid 600>` |
| `source_checksum` | `text` · required | Frozen checksum/version of the input asset at the time it was selected. [read](../../Pelagia/services/processing_populations.py#L302) · [write](../../Pelagia/services/processing_populations.py#L216) | Keep | `<text 95 chars>` |
| `source_size_bytes` | `bigint` · required | Frozen source length, used with the checksum when validating acquisition or transfer identity. [read](../../Pelagia/services/processing_populations.py#L302) · [write](../../Pelagia/services/processing_populations.py#L216) | Keep | `4248842240` |
| `filename` | `text` · required | Source basename surfaced in asset selection and exports and recorded in provenance. [read](../../Pelagia/services/processing_populations.py#L302) · [write](../../Pelagia/services/processing_populations.py#L216) | Keep | `<text 44 chars>` |
| `asset_kind` | `text` · required | Media class used in source planning and decoder selection. [write](../../Pelagia/services/processing_populations.py#L216) | Keep | `<text 5 chars>` |
| `state` | `text` · required · `'pending'::text` | Lifecycle or publication state used to gate the owning workflow. [read](../../Pelagia/storage/dashboard.py#L118) · [write](../../Pelagia/services/processing_populations.py#L484) | Keep | `planned` |
| `child_run_id` | `uuid` · nullable | Identity or link for child run within this record’s owning contract. [read](../../Pelagia/services/processing_populations.py#L556) · [write](../../Pelagia/services/processing_populations.py#L484) | Keep | NULL in sample |
| `child_job_id` | `uuid` · nullable | Job materialized or launched on behalf of this request. [read](../../Pelagia/services/processing_populations.py#L329) · [write](../../Pelagia/services/processing_populations.py#L484) | Keep | `<uuid 597>` |
| `outcome` | `jsonb` · required · `'{}'::jsonb` | Per-source planning/child outcome and diagnostic record. Keep reproducible source/outcome and prune duplicated diagnostics. [read](../../Pelagia/services/processing_populations.py#L302) · [write](../../Pelagia/services/processing_populations.py#L216) | Compact | `{"reuse":null,"job_id":"<uuid 597>","execution_contract":"<text 35 chars>","preset_revision_id":"<uuid 577>"}` |
| `planned_at` | `timestamp with time zone` · nullable | Timestamp of planned for ordering, freshness or audit. [write](../../Pelagia/services/processing_populations.py#L484) | Keep | `2026-12-10T<time>` |
| `created_at` | `timestamp with time zone` · required · `now()` | Creation timestamp for ordering, provenance and record lifecycle. | Keep | `2026-12-09T<time>` |

<details>
<summary>Redacted production row excerpt 1</summary>

```json
{
  "submission_id": "<uuid 599>",
  "project_id": "<uuid 2>",
  "position": 2973,
  "asset_id": "<uuid 598>",
  "outcome": {
    "reuse": null,
    "job_id": "<uuid 597>",
    "execution_contract": "<text 35 chars>",
    "preset_revision_id": "<uuid 577>"
  }
}
```

</details>

### processing_series

Orchestration series policy, selection and preset snapshot.

**Decision** Keep. **Allocated** 32.00 KiB. **Estimated live rows** 0. **Redacted rows** 0 distinct examples from bounded probes.

**Schema and runtime** [schema.sql](../../Pelagia/storage/sql/schema.sql#L879) · [0016_processing_series.sql](../../Pelagia/storage/sql/migrations/0016_processing_series.sql#L2) · [Read · _processing_submission_projection](../../Pelagia/storage/postgres.py#L9464) · [Write · checkpoint_processing_series_step](../../Pelagia/storage/postgres.py#L9684)

**Primary key** `(id)`

**Referenced by** [`processing_series_steps`](#processing_series_steps), [`processing_work_units`](#processing_work_units).

<details>
<summary>PostgreSQL constraints</summary>

- `CHECK ((failure_policy = ANY (ARRAY['fail_fast'::text, 'continue'::text])))`
- `PRIMARY KEY (id)`
- `FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE RESTRICT`
- `CHECK ((status = ANY (ARRAY['queued'::text, 'active'::text, 'paused'::text, 'succeeded'::text, 'failed'::text, 'cancelled'::text])))`
- `FOREIGN KEY (submission_id) REFERENCES processing_submissions(id) ON DELETE SET NULL`

</details>

| Column | Production type and default | Use and evidence | Decision | Illustrative value |
| --- | --- | --- | --- | --- |
| `id` | `uuid` · required · `gen_random_uuid()` | Stable identity of this row, used for API references, relationships or idempotent writes. [read](../../Pelagia/storage/postgres.py#L9464) · [write](../../Pelagia/storage/postgres.py#L9684) | Keep | `<UUID>` |
| `project_id` | `uuid` · required | Project ownership and isolation. Preserve the scoped join and lifecycle fence even where project membership can be inferred. [read](../../Pelagia/storage/postgres.py#L10199) · [write](../../Pelagia/storage/postgres.py#L10100) | Keep | `<UUID>` |
| `status` | `text` · required · `'queued'::text` | Lifecycle state consulted by the module for eligibility, progress, history or display. [read](../../Pelagia/storage/postgres.py#L9464) · [write](../../Pelagia/storage/postgres.py#L9684) | Keep | `queued` |
| `failure_policy` | `text` · required · `'fail_fast'::text` | Controls whether failures halt or allow later work. [read](../../Pelagia/storage/postgres.py#L10324) · [write](../../Pelagia/storage/postgres.py#L10100) | Keep | `fail_fast` |
| `priority` | `integer` · required · `100` | Scheduling order or stream tie-breaking priority. [read](../../Pelagia/storage/postgres.py#L10199) · [write](../../Pelagia/storage/postgres.py#L10100) | Keep | `1` |
| `submitted_by_user_id` | `text` · nullable | Stable submitting account used for ownership, fairness or audit. [read](../../Pelagia/storage/postgres.py#L10199) · [write](../../Pelagia/storage/postgres.py#L10100) | Keep | `<external ID>` |
| `submitted_by_username` | `text` · nullable | Historical submitting actor label, also useful when a stable actor ID is unavailable. [read](../../Pelagia/storage/postgres.py#L10199) · [write](../../Pelagia/storage/postgres.py#L10100) | Keep | `example-user` |
| `selection` | `jsonb` · required · `'{}'::jsonb` | Accepted selection controls which units may enter the series. [write](../../Pelagia/storage/postgres.py#L10100) | Keep | `{"asset_ids":["<asset UUID>"]}` |
| `preset_snapshot` | `jsonb` · required · `'{}'::jsonb` | Freezes preset inputs across steps and retries. [write](../../Pelagia/storage/postgres.py#L10100) | Keep | `{"preprocessing":{"invert_intensity":true}}` |
| `control_reason` | `text` · nullable | Recorded explanation for an explicit scheduling/pause/cancellation control. [write](../../Pelagia/storage/postgres.py#L9990) | Keep | `<text>` |
| `created_at` | `timestamp with time zone` · required · `now()` | Creation timestamp for ordering, provenance and record lifecycle. [read](../../Pelagia/storage/postgres.py#L10187) | Keep | `2026-01-01T12:00:00Z` |
| `updated_at` | `timestamp with time zone` · required · `now()` | Latest mutable state timestamp, used for freshness, version checks or listing. [write](../../Pelagia/storage/postgres.py#L9684) | Keep | `2026-01-01T12:00:00Z` |
| `finished_at` | `timestamp with time zone` · nullable | Terminal execution timestamp used in queue history and retention. [write](../../Pelagia/storage/postgres.py#L9714) | Keep | `2026-01-01T12:00:00Z` |
| `submission_id` | `uuid` · nullable | Identity or link for submission within this record’s owning contract. [read](../../Pelagia/storage/postgres.py#L9464) · [write](../../Pelagia/storage/postgres.py#L9990) | Keep | `<UUID>` |

The bounded live probe returned zero rows. The examples describe the column types or likely contract shapes.

### processing_series_steps

Series step filters, state and planning cursor.

**Decision** Keep. **Allocated** 32.00 KiB. **Estimated live rows** 0. **Redacted rows** 0 distinct examples from bounded probes.

**Schema and runtime** [schema.sql](../../Pelagia/storage/sql/schema.sql#L892) · [0016_processing_series.sql](../../Pelagia/storage/sql/migrations/0016_processing_series.sql#L16) · [Read · _processing_submission_projection](../../Pelagia/storage/postgres.py#L9464) · [Write · checkpoint_processing_series_step](../../Pelagia/storage/postgres.py#L9664)

**Primary key** `(id)`

**Referenced by** [`processing_submission_jobs`](#processing_submission_jobs), [`processing_submission_units`](#processing_submission_units), [`processing_work_units`](#processing_work_units).

<details>
<summary>PostgreSQL constraints</summary>

- `CHECK ((failure_policy = ANY (ARRAY['fail_fast'::text, 'continue'::text])))`
- `PRIMARY KEY (id)`
- `FOREIGN KEY (series_id) REFERENCES processing_series(id) ON DELETE CASCADE`
- `UNIQUE (series_id, step_index)`
- `CHECK ((status = ANY (ARRAY['queued'::text, 'planning'::text, 'active'::text, 'skipped'::text, 'succeeded'::text, 'failed'::text, 'cancelled'::text])))`
- `CHECK ((step_index >= 0))`

</details>

| Column | Production type and default | Use and evidence | Decision | Illustrative value |
| --- | --- | --- | --- | --- |
| `id` | `uuid` · required · `gen_random_uuid()` | Stable identity of this row, used for API references, relationships or idempotent writes. [read](../../Pelagia/storage/postgres.py#L9858) · [write](../../Pelagia/storage/postgres.py#L10224) | Keep | `<UUID>` |
| `series_id` | `uuid` · required | Identity or link for series within this record’s owning contract. [read](../../Pelagia/storage/postgres.py#L9464) · [write](../../Pelagia/storage/postgres.py#L9996) | Keep | `<UUID>` |
| `step_index` | `integer` · required | Stable execution order within an orchestration series. [read](../../Pelagia/storage/postgres.py#L10199) · [write](../../Pelagia/storage/postgres.py#L10224) | Keep | `1` |
| `stage` | `stage_name` · required | Processing stage selector for routing, admission and dependency checks. [write](../../Pelagia/storage/postgres.py#L10111) | Keep | `<stage_name>` |
| `filters` | `jsonb` · required · `'{}'::jsonb` | Stage-specific selector evaluated while planning the series. [write](../../Pelagia/storage/postgres.py#L10111) | Keep | `{"asset_ids":["<asset UUID>"]}` |
| `options` | `jsonb` · required · `'{}'::jsonb` | Stage-specific worker options used by series dispatch. [write](../../Pelagia/storage/postgres.py#L10111) | Keep | `{"batch_size":100}` |
| `status` | `text` · required · `'queued'::text` | Lifecycle state consulted by the module for eligibility, progress, history or display. [read](../../Pelagia/storage/postgres.py#L9464) · [write](../../Pelagia/storage/postgres.py#L9996) | Keep | `queued` |
| `matched_count` | `bigint` · required · `0` | Matched count for coverage, progress or reconciliation. The underlying rows remain the source where the count is derived. [write](../../Pelagia/storage/postgres.py#L9664) | Keep | `1` |
| `job_count` | `bigint` · required · `0` | Job count for coverage, progress or reconciliation. The underlying rows remain the source where the count is derived. [write](../../Pelagia/storage/postgres.py#L9664) | Keep | `1` |
| `failure_policy` | `text` · nullable | Controls whether failures halt or allow later work. [write](../../Pelagia/storage/postgres.py#L10111) | Keep | `fail_fast` |
| `skip_reason` | `text` · nullable | Explains why a planned stage ran zero work or was bypassed. [write](../../Pelagia/storage/postgres.py#L9664) | Keep | `<text>` |
| `started_at` | `timestamp with time zone` · nullable | Execution start timestamp used to measure progress and maintain lifecycle history. [read](../../Pelagia/storage/postgres.py#L10264) · [write](../../Pelagia/storage/postgres.py#L10264) | Keep | `2026-01-01T12:00:00Z` |
| `updated_at` | `timestamp with time zone` · required · `now()` | Latest mutable state timestamp, used for freshness, version checks or listing. [read](../../Pelagia/storage/postgres.py#L10264) · [write](../../Pelagia/storage/postgres.py#L10264) | Keep | `2026-01-01T12:00:00Z` |
| `finished_at` | `timestamp with time zone` · nullable | Terminal execution timestamp used in queue history and retention. [write](../../Pelagia/storage/postgres.py#L9664) | Keep | `2026-01-01T12:00:00Z` |
| `planning_complete` | `boolean` · required · `false` | Planning complete flag in the owning workflow. See table constraints and callers for transitions. [read](../../Pelagia/storage/postgres.py#L9858) · [write](../../Pelagia/storage/postgres.py#L9664) | Keep | `true` |
| `selection_boundary` | `jsonb` · required · `'{}'::jsonb` | Freezes step planning scope across batches. [write](../../Pelagia/storage/postgres.py#L9664) | Keep | `{"frame_index":1000}` |
| `planning_cursor` | `jsonb` · required · `'{}'::jsonb` | Restores progress within a rescheduled series step. [write](../../Pelagia/storage/postgres.py#L9664) | Keep | `{"frame_index":200}` |

The bounded live probe returned zero rows. The examples describe the column types or likely contract shapes.

### processing_work_units

Series unit-to-step/job binding needed for resume and coverage.

**Decision** Keep. **Allocated** 32.00 KiB. **Estimated live rows** 0. **Redacted rows** 0 distinct examples from bounded probes.

**Schema and runtime** [schema.sql](../../Pelagia/storage/sql/schema.sql#L907) · [0016_processing_series.sql](../../Pelagia/storage/sql/migrations/0016_processing_series.sql#L32) · [Read · checkpoint_processing_series_step](../../Pelagia/storage/postgres.py#L9690) · [Write · checkpoint_processing_series_step](../../Pelagia/storage/postgres.py#L9659)

**Primary key** `(id)`

<details>
<summary>PostgreSQL constraints</summary>

- `FOREIGN KEY (job_id) REFERENCES processing_jobs(id) ON DELETE CASCADE`
- `UNIQUE (job_id)`
- `PRIMARY KEY (id)`
- `FOREIGN KEY (series_id) REFERENCES processing_series(id) ON DELETE CASCADE`
- `FOREIGN KEY (step_id) REFERENCES processing_series_steps(id) ON DELETE CASCADE`
- `UNIQUE (step_id, job_id)`

</details>

| Column | Production type and default | Use and evidence | Decision | Illustrative value |
| --- | --- | --- | --- | --- |
| `id` | `uuid` · required · `gen_random_uuid()` | Stable identity of this row, used for API references, relationships or idempotent writes. [read](../../Pelagia/storage/postgres.py#L9858) | Keep | `<UUID>` |
| `series_id` | `uuid` · required | Identity or link for series within this record’s owning contract. [read](../../Pelagia/storage/postgres.py#L10211) · [write](../../Pelagia/storage/postgres.py#L9659) | Keep | `<UUID>` |
| `step_id` | `uuid` · required | Identity or link for step within this record’s owning contract. [read](../../Pelagia/storage/postgres.py#L9690) · [write](../../Pelagia/storage/postgres.py#L9659) | Keep | `<UUID>` |
| `job_id` | `uuid` · required | Queue/job identity for traceability, status or join to initiating work. [read](../../Pelagia/storage/postgres.py#L9690) · [write](../../Pelagia/storage/postgres.py#L9659) | Keep | `<UUID>` |
| `created_at` | `timestamp with time zone` · required · `now()` | Creation timestamp for ordering, provenance and record lifecycle. [read](../../Pelagia/storage/postgres.py#L9858) | Keep | `2026-01-01T12:00:00Z` |

The bounded live probe returned zero rows. The examples describe the column types or likely contract shapes.

### job_claim_project_turns

Per-project fairness cursor for general work.

**Decision** Rebuildable. **Allocated** 72.00 KiB. **Estimated live rows** 2. **Redacted rows** 2 distinct examples from bounded probes.

**Schema and runtime** [0075_job_claim_rotation.sql](../../Pelagia/storage/sql/migrations/0075_job_claim_rotation.sql#L3) · [fairness lookup](../../Pelagia/storage/postgres.py#L11865) · [fairness cursor upsert](../../Pelagia/storage/postgres.py#L11878)

**Primary key** `(project_id, priority)`

**Referenced by** [`job_claim_user_turns`](#job_claim_user_turns).

<details>
<summary>PostgreSQL constraints</summary>

- `PRIMARY KEY (project_id, priority)`
- `FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE`

</details>

| Column | Production type and default | Use and evidence | Decision | Production example |
| --- | --- | --- | --- | --- |
| `project_id` | `uuid` · required | Project ownership and isolation. Preserve the scoped join and lifecycle fence even where project membership can be inferred. | Keep projection | `<uuid 2>` |
| `priority` | `integer` · required | Scheduling order or stream tie-breaking priority. | Keep projection | `1` |
| `last_turn` | `bigint` · required | Scheduler sequence cursor used to rotate fairly among eligible projects/submitters. | Keep projection | `31190` |

<details>
<summary>Redacted production row excerpt 1</summary>

```json
{
  "project_id": "<uuid 2>",
  "priority": 1,
  "last_turn": 31190
}
```

</details>

### job_claim_user_turns

Per-submitter fairness cursor for general work.

**Decision** Rebuildable. **Allocated** 88.00 KiB. **Estimated live rows** 3. **Redacted rows** 3 distinct examples from bounded probes.

**Schema and runtime** [0075_job_claim_rotation.sql](../../Pelagia/storage/sql/migrations/0075_job_claim_rotation.sql#L10) · [fairness lookup](../../Pelagia/storage/postgres.py#L11865) · [fairness cursor upsert](../../Pelagia/storage/postgres.py#L11878)

**Primary key** `(project_id, priority, submitter_key)`

<details>
<summary>PostgreSQL constraints</summary>

- `PRIMARY KEY (project_id, priority, submitter_key)`
- `FOREIGN KEY (project_id, priority) REFERENCES job_claim_project_turns(project_id, priority) ON DELETE CASCADE`

</details>

| Column | Production type and default | Use and evidence | Decision | Production example |
| --- | --- | --- | --- | --- |
| `project_id` | `uuid` · required | Project ownership and isolation. Preserve the scoped join and lifecycle fence even where project membership can be inferred. | Keep projection | `<uuid 2>` |
| `priority` | `integer` · required | Scheduling order or stream tie-breaking priority. | Keep projection | `100` |
| `submitter_key` | `text` · required | Scheduler bucket for a user or unowned submission. | Keep projection | `<text 6 chars>` |
| `last_turn` | `bigint` · required | Scheduler sequence cursor used to rotate fairly among eligible projects/submitters. | Keep projection | `32445` |

<details>
<summary>Redacted production row excerpt 1</summary>

```json
{
  "project_id": "<uuid 2>",
  "priority": 100,
  "submitter_key": "<text 6 chars>",
  "last_turn": 32445
}
```

</details>

### job_claim_ml_project_turns

Per-project fairness cursor for ML work.

**Decision** Rebuildable. **Allocated** 1.96 MiB. **Estimated live rows** 1. **Redacted rows** 1 distinct examples from bounded probes.

**Schema and runtime** [0080_ml_claim_rotation.sql](../../Pelagia/storage/sql/migrations/0080_ml_claim_rotation.sql#L2) · [fairness lookup](../../Pelagia/storage/postgres.py#L11865) · [fairness cursor upsert](../../Pelagia/storage/postgres.py#L11878)

**Primary key** `(project_id, priority)`

**Referenced by** [`job_claim_ml_user_turns`](#job_claim_ml_user_turns).

<details>
<summary>PostgreSQL constraints</summary>

- `PRIMARY KEY (project_id, priority)`
- `FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE`

</details>

| Column | Production type and default | Use and evidence | Decision | Production example |
| --- | --- | --- | --- | --- |
| `project_id` | `uuid` · required | Project ownership and isolation. Preserve the scoped join and lifecycle fence even where project membership can be inferred. | Keep projection | `<uuid 2>` |
| `priority` | `integer` · required | Scheduling order or stream tie-breaking priority. | Keep projection | `100` |
| `last_turn` | `bigint` · required | Scheduler sequence cursor used to rotate fairly among eligible projects/submitters. | Keep projection | `70303` |

<details>
<summary>Redacted production row excerpt 1</summary>

```json
{
  "project_id": "<uuid 2>",
  "priority": 100,
  "last_turn": 70303
}
```

</details>

### job_claim_ml_user_turns

Per-submitter fairness cursor for ML work.

**Decision** Rebuildable. **Allocated** 2.22 MiB. **Estimated live rows** 1. **Redacted rows** 1 distinct examples from bounded probes.

**Schema and runtime** [0080_ml_claim_rotation.sql](../../Pelagia/storage/sql/migrations/0080_ml_claim_rotation.sql#L9) · [fairness lookup](../../Pelagia/storage/postgres.py#L11865) · [fairness cursor upsert](../../Pelagia/storage/postgres.py#L11878)

**Primary key** `(project_id, priority, submitter_key)`

<details>
<summary>PostgreSQL constraints</summary>

- `PRIMARY KEY (project_id, priority, submitter_key)`
- `FOREIGN KEY (project_id, priority) REFERENCES job_claim_ml_project_turns(project_id, priority) ON DELETE CASCADE`

</details>

| Column | Production type and default | Use and evidence | Decision | Production example |
| --- | --- | --- | --- | --- |
| `project_id` | `uuid` · required | Project ownership and isolation. Preserve the scoped join and lifecycle fence even where project membership can be inferred. | Keep projection | `<uuid 2>` |
| `priority` | `integer` · required | Scheduling order or stream tie-breaking priority. | Keep projection | `100` |
| `submitter_key` | `text` · required | Scheduler bucket for a user or unowned submission. | Keep projection | `<text 6 chars>` |
| `last_turn` | `bigint` · required | Scheduler sequence cursor used to rotate fairly among eligible projects/submitters. | Keep projection | `70303` |

<details>
<summary>Redacted production row excerpt 1</summary>

```json
{
  "project_id": "<uuid 2>",
  "priority": 100,
  "submitter_key": "<text 6 chars>",
  "last_turn": 70303
}
```

</details>

### frame_processing_status

Frame readiness and counts projected from durable scientific artifacts and jobs. Benchmark narrower indexes or a rebuild policy.

**Decision** Rebuildable. **Allocated** 2.38 GiB. **Estimated live rows** 3,228,527. **Redacted rows** 14 distinct examples from bounded probes.

**Schema and runtime** [schema.sql](../../Pelagia/storage/sql/schema.sql#L977) · [0001_processing_status.sql](../../Pelagia/storage/sql/migrations/0001_processing_status.sql#L25) · [Read · _plans](../../Pelagia/services/asset_preparation.py#L288) · [Write · update](../../Pelagia/services/asset_registrations.py#L436)

**Primary key** `(project_id, frame_id)`

<details>
<summary>PostgreSQL constraints</summary>

- `FOREIGN KEY (asset_id) REFERENCES raw_assets(id) ON DELETE CASCADE`
- `FOREIGN KEY (candidate_detection_job_id) REFERENCES processing_jobs(id) ON DELETE SET NULL`
- `CHECK ((candidate_detection_status = ANY (ARRAY['unknown'::text, 'queued'::text, 'leased'::text, 'working'::text, 'succeeded'::text, 'failed'::text, 'cancelled'::text, 'dead_lettered'::text])))`
- `FOREIGN KEY (frame_id) REFERENCES frames(id) ON DELETE CASCADE`
- `PRIMARY KEY (project_id, frame_id)`
- `FOREIGN KEY (preprocessing_job_id) REFERENCES processing_jobs(id) ON DELETE SET NULL`
- `CHECK ((preprocessing_status = ANY (ARRAY['unknown'::text, 'queued'::text, 'leased'::text, 'working'::text, 'succeeded'::text, 'failed'::text, 'cancelled'::text, 'dead_lettered'::text])))`
- `FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE`
- `FOREIGN KEY (roi_refinement_job_id) REFERENCES processing_jobs(id) ON DELETE SET NULL`
- `CHECK ((roi_refinement_status = ANY (ARRAY['unknown'::text, 'queued'::text, 'leased'::text, 'working'::text, 'succeeded'::text, 'failed'::text, 'cancelled'::text, 'dead_lettered'::text])))`
- `FOREIGN KEY (run_id) REFERENCES runs(id) ON DELETE CASCADE`

</details>

| Column | Production type and default | Use and evidence | Decision | Production example |
| --- | --- | --- | --- | --- |
| `project_id` | `uuid` · required | Project ownership and isolation. Preserve the scoped join and lifecycle fence even where project membership can be inferred. [read](../../Pelagia/services/asset_preparation.py#L288) · [write](../../Pelagia/storage/dashboard.py#L637) | Keep projection | `<uuid 291>` |
| `frame_id` | `uuid` · required | Binds scientific results or status to their source frame. [read](../../Pelagia/services/asset_preparation.py#L288) · [write](../../Pelagia/storage/postgres.py#L4008) | Keep projection | `<uuid 290>` |
| `asset_id` | `uuid` · required | Binds the row to the input/raw asset for lookup, coverage or project scope. [read](../../Pelagia/storage/postgres.py#L5757) · [write](../../Pelagia/storage/dashboard.py#L637) | Keep projection | `<uuid 289>` |
| `run_id` | `uuid` · nullable | Binds the record to its acquisition run or, for externally registered model artifacts, the Oracle run. [read](../../Pelagia/storage/postgres.py#L10506) · [write](../../Pelagia/storage/postgres.py#L3998) | Keep projection | `<uuid 288>` |
| `frame_index` | `integer` · required | Frame position within the acquisition asset, used for lookup and deterministic ordering. [read](../../Pelagia/storage/postgres.py#L5757) · [write](../../Pelagia/storage/postgres.py#L3998) | Keep projection | `415` |
| `collections` | `text[]` · required · `ARRAY[]::text[]` | Source collection identifiers used for organization and workload filters. [read](../../Pelagia/storage/postgres.py#L5982) · [write](../../Pelagia/services/asset_registrations.py#L436) | Keep projection | `["<text 7 chars>"]` |
| `preprocessing_status` | `text` · required · `'unknown'::text` | Preprocessing status in the frame readiness projection used for orchestration and Status reads. [read](../../Pelagia/storage/postgres.py#L5550) | Keep projection | `succeeded` |
| `preprocessing_job_id` | `uuid` · nullable | Preprocessing job id in the frame readiness projection used for orchestration and Status reads. | Keep projection | `<uuid 292>` |
| `preprocessing_completed_at` | `timestamp with time zone` · nullable | Preprocessing completed at in the frame readiness projection used for orchestration and Status reads. | Keep projection | `2026-11-20T<time>` |
| `candidate_detection_status` | `text` · required · `'unknown'::text` | Candidate detection status in the frame readiness projection used for orchestration and Status reads. [read](../../Pelagia/services/asset_preparation.py#L288) | Keep projection | `unknown` |
| `candidate_detection_job_id` | `uuid` · nullable | Candidate detection job id in the frame readiness projection used for orchestration and Status reads. | Keep projection | NULL in sample |
| `candidate_detection_completed_at` | `timestamp with time zone` · nullable | Candidate detection completed at in the frame readiness projection used for orchestration and Status reads. | Keep projection | NULL in sample |
| `candidate_detection_count` | `integer` · required · `0` | Candidate detection count in the frame readiness projection used for orchestration and Status reads. [read](../../Pelagia/services/asset_preparation.py#L288) | Keep projection | `0` |
| `roi_refinement_status` | `text` · required · `'unknown'::text` | Roi refinement status in the frame readiness projection used for orchestration and Status reads. [read](../../Pelagia/storage/postgres.py#L5550) | Keep projection | `unknown` |
| `roi_refinement_job_id` | `uuid` · nullable | Roi refinement job id in the frame readiness projection used for orchestration and Status reads. | Keep projection | NULL in sample |
| `roi_refinement_completed_at` | `timestamp with time zone` · nullable | Roi refinement completed at in the frame readiness projection used for orchestration and Status reads. | Keep projection | NULL in sample |
| `refined_detection_count` | `integer` · required · `0` | Refined detection count for coverage, progress or reconciliation. The underlying rows remain the source where the count is derived. [read](../../Pelagia/storage/postgres.py#L5982) | Keep projection | `0` |
| `unrefined_candidate_count` | `integer` · required · `0` | Unrefined candidate count for coverage, progress or reconciliation. The underlying rows remain the source where the count is derived. [read](../../Pelagia/storage/postgres.py#L5982) | Keep projection | `0` |
| `updated_at` | `timestamp with time zone` · required · `now()` | Latest mutable state timestamp, used for freshness, version checks or listing. [read](../../Pelagia/storage/postgres.py#L5982) · [write](../../Pelagia/services/asset_registrations.py#L436) | Keep projection | `2026-11-20T<time>` |
| `refinement_queue_candidate_count` | `integer` · nullable | Refinement queue candidate count for coverage, progress or reconciliation. The underlying rows remain the source where the count is derived. [read](../../Pelagia/storage/postgres.py#L5876) · [write](../../Pelagia/storage/postgres.py#L5296) | Keep projection | `0` |
| `refinement_queue_refined_candidate_count` | `integer` · nullable | Refinement queue refined candidate count for coverage, progress or reconciliation. The underlying rows remain the source where the count is derived. [read](../../Pelagia/storage/postgres.py#L5876) · [write](../../Pelagia/storage/postgres.py#L5296) | Keep projection | `0` |

<details>
<summary>Redacted production row excerpt 1</summary>

```json
{
  "project_id": "<uuid 291>",
  "frame_id": "<uuid 290>",
  "asset_id": "<uuid 289>",
  "run_id": "<uuid 288>",
  "collections": [
    "<text 7 chars>"
  ]
}
```

</details>

### project_processing_status_snapshots

Cached project status summaries for the UI. Bound age and preserve last valid generation only as needed.

**Decision** Rebuildable. **Allocated** 1.86 MiB. **Estimated live rows** 3. **Redacted rows** 3 distinct examples from bounded probes.

**Schema and runtime** [schema.sql](../../Pelagia/storage/sql/schema.sql#L960) · [0001_processing_status.sql](../../Pelagia/storage/sql/migrations/0001_processing_status.sql#L8) · [Read · get_processing_status_snapshot](../../Pelagia/storage/postgres.py#L6063) · [Write · touch_processing_status_snapshot](../../Pelagia/storage/postgres.py#L5681)

**Primary key** `(id)`

<details>
<summary>PostgreSQL constraints</summary>

- `PRIMARY KEY (id)`
- `FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE`
- `FOREIGN KEY (session_id) REFERENCES user_sessions(id) ON DELETE CASCADE`

</details>

| Column | Production type and default | Use and evidence | Decision | Production example |
| --- | --- | --- | --- | --- |
| `id` | `uuid` · required · `gen_random_uuid()` | Stable identity of this row, used for API references, relationships or idempotent writes. [write](../../Pelagia/storage/postgres.py#L8700) | Keep projection | `<uuid 796>` |
| `project_id` | `uuid` · required | Project ownership and isolation. Preserve the scoped join and lifecycle fence even where project membership can be inferred. [read](../../Pelagia/storage/postgres.py#L6063) · [write](../../Pelagia/storage/postgres.py#L5681) | Keep projection | `<uuid 2>` |
| `session_id` | `uuid` · nullable | Identity or link for session within this record’s owning contract. [read](../../Pelagia/storage/postgres.py#L6063) · [write](../../Pelagia/storage/postgres.py#L5681) | Keep projection | NULL in sample |
| `status_version` | `bigint` · required · `0` | Invalidation/version token for serving UI readiness views. [write](../../Pelagia/storage/postgres.py#L5681) | Keep projection | `21603` |
| `generated_at` | `timestamp with time zone` · nullable | Timestamp of generated for ordering, freshness or audit. [write](../../Pelagia/storage/postgres.py#L6086) | Keep projection | `2026-11-02T<time>` |
| `updated_at` | `timestamp with time zone` · required · `now()` | Latest mutable state timestamp, used for freshness, version checks or listing. [write](../../Pelagia/storage/postgres.py#L5681) | Keep projection | `2026-12-18T<time>` |
| `summary` | `jsonb` · required · `'{}'::jsonb` | Rebuildable dashboard summary keyed to session and status version. Bound stale snapshots. [write](../../Pelagia/storage/postgres.py#L5706) | Keep projection | `{"by_status":{"preprocessing":"<object with 1 keys>","roi_refinement":"<object with 1 keys>","candidate_detection":"<object with 1 keys>"},"updated_at":"2026-10-30T<time>","total_frame_count":863846,"refined_detection_count":0,"candidate_detection_count":26493525,"unrefined_candidate_count":26493525,"frames_with_candidates_count":862519,"preprocessing_succeeded_count":863846,"…":"<3 more keys>"}` |

<details>
<summary>Redacted production row excerpt 1</summary>

```json
{
  "id": "<uuid 796>",
  "project_id": "<uuid 2>",
  "session_id": null,
  "status_version": 21603,
  "summary": {}
}
```

</details>

### object_gc_candidates

Potentially detached content hashes awaiting authoritative reference checks. Clear resolved entries through a verified consumer.

**Decision** Keep. **Allocated** 1.35 GiB. **Estimated live rows** 7,095,900. **Redacted rows** 2 distinct examples from bounded probes.

**Schema and runtime** [0038_object_gc_candidates.sql](../../Pelagia/storage/sql/migrations/0038_object_gc_candidates.sql#L2) · [Write · _record_payload_query](../../Pelagia/storage/project_purge.py#L496)

**Primary key** `(hash)`

<details>
<summary>PostgreSQL constraints</summary>

- `PRIMARY KEY (hash)`

</details>

| Column | Production type and default | Use and evidence | Decision | Production example |
| --- | --- | --- | --- | --- |
| `hash` | `text` · required | Payload reclaim candidate, checked against remaining live and archive references before physical deletion. [write](../../Pelagia/storage/project_purge.py#L496) | Keep | `<hex 64 chars>` |
| `enqueued_at` | `timestamp with time zone` · required · `now()` | When a candidate entered the GC queue for reference-checked cleanup. | Keep | `2026-10-29T<time>` |

<details>
<summary>Redacted production row excerpt 1</summary>

```json
{
  "hash": "<hex 64 chars>",
  "enqueued_at": "2026-10-29T<time>"
}
```

</details>

## Model evidence, inference, and labels detail

### model_artifacts

Pinned Oracle artifact identity, fingerprint, version and metadata. Keep catalog/provenance and inspect large metadata fields before moving them.

**Decision** Compact. **Allocated** 80.00 KiB. **Estimated live rows** 1. **Redacted rows** 1 distinct examples from bounded probes.

**Schema and runtime** [0005_roi_curation.sql](../../Pelagia/storage/sql/migrations/0005_roi_curation.sql#L22) · [Read · sync_used_model_labels](../../Pelagia/services/model_labels.py#L33) · [Write · register_model_label_catalog](../../Pelagia/storage/model_labels.py#L138)

**Primary key** `(id)`

**Referenced by** [`classification_inference_runs`](#classification_inference_runs), [`clustering_evidence`](#clustering_evidence), [`embedding_evidence`](#embedding_evidence), [`model_class_mappings`](#model_class_mappings).

<details>
<summary>PostgreSQL constraints</summary>

- `PRIMARY KEY (id)`
- `UNIQUE (project_id, artifact_id)`
- `FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE`

</details>

| Column | Production type and default | Use and evidence | Decision | Production example |
| --- | --- | --- | --- | --- |
| `id` | `uuid` · required · `gen_random_uuid()` | Stable identity of this row, used for API references, relationships or idempotent writes. [read](../../Pelagia/services/model_labels.py#L33) · [write](../../Pelagia/storage/model_labels.py#L138) | Keep | `<uuid 198>` |
| `project_id` | `uuid` · required | Project ownership and isolation. Preserve the scoped join and lifecycle fence even where project membership can be inferred. [read](../../Pelagia/services/model_labels.py#L33) · [write](../../Pelagia/storage/model_labels.py#L138) | Keep | `<uuid 2>` |
| `artifact_id` | `text` · required | External immutable artifact identity, used with a fingerprint where supported. [read](../../Pelagia/services/model_labels.py#L33) · [write](../../Pelagia/storage/postgres.py#L7928) | Keep | `<uuid 4>` |
| `run_id` | `uuid` · nullable | Binds the record to its acquisition run or, for externally registered model artifacts, the Oracle run. [read](../../Pelagia/services/registry_generation.py#L131) · [write](../../Pelagia/storage/postgres.py#L7928) | Keep | NULL in sample |
| `artifact_fingerprint` | `text` · nullable | Pins artifact content/catalog identity independently from display name and service ID. [read](../../Pelagia/services/model_labels.py#L33) · [write](../../Pelagia/storage/postgres.py#L7928) | Keep | `<hex 64 chars>` |
| `task` | `text` · required | Model, export, or interchange task that selects the intended processing contract. [read](../../Pelagia/services/model_labels.py#L33) · [write](../../Pelagia/storage/postgres.py#L7928) | Keep | `classification` |
| `architecture` | `text` · nullable | Model architecture identifier captured from the external artifact contract. [read](../../Pelagia/storage/scientific_selections.py#L315) · [write](../../Pelagia/storage/postgres.py#L7928) | Keep | NULL in sample |
| `contract_version` | `text` · nullable | Version that determines which artifact/metadata contract is interpreted. [read](../../Pelagia/storage/scientific_selections.py#L315) · [write](../../Pelagia/storage/postgres.py#L7928) | Keep | NULL in sample |
| `metadata` | `jsonb` · required · `'{}'::jsonb` | Oracle capabilities, supported inputs/outputs and label catalog registration. Reuse a pinned immutable catalog only after mapping and artifact lookup parity. [read](../../Pelagia/services/model_labels.py#L33) · [write](../../Pelagia/storage/model_labels.py#L138) | Compact | `{"name":"<text 17 chars>","task":"classification","status":"complete","artifact_id":"<uuid 4>","capabilities":{"labels":"<array excerpt>","model_task":"<text 14 chars>","input_shape":[128,128,3],"request_task":"<text 14 chars>","…":"<7 more keys>"},"fingerprint_sha256":"<hex 64 chars>","artifact_fingerprint":"<hex 64 chars>","label_catalog_registration":{"digest":"<hex 64 chars>","labels":"<array excerpt>","schema":"<text 30 chars>","label_count":101}}` |
| `created_at` | `timestamp with time zone` · required · `now()` | Creation timestamp for ordering, provenance and record lifecycle. | Keep | `2026-12-17T<time>` |

<details>
<summary>Redacted production row excerpt 1</summary>

```json
{
  "id": "<uuid 198>",
  "project_id": "<uuid 2>",
  "artifact_id": "<uuid 4>",
  "run_id": null,
  "metadata": {
    "name": "<text 17 chars>",
    "task": "classification",
    "status": "complete",
    "artifact_id": "<uuid 4>",
    "…": "<4 more keys>"
  }
}
```

</details>

### models

Legacy model catalog with labels and external artifact location.

**Decision** Compatibility. **Allocated** 32.00 KiB. **Estimated live rows** 0. **Redacted rows** 0 distinct examples from bounded probes.

**Schema and runtime** [schema.sql](../../Pelagia/storage/sql/schema.sql#L703) · [Read · ](../../Pelagia/storage/project_archive_inventory.py#L435) · [Write · register_model](../../Pelagia/storage/postgres.py#L6150)

**Primary key** `(id)`

**Referenced by** [`classification_results`](#classification_results).

<details>
<summary>PostgreSQL constraints</summary>

- `UNIQUE (model_key)`
- `PRIMARY KEY (id)`
- `FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE RESTRICT`

</details>

| Column | Production type and default | Use and evidence | Decision | Illustrative value |
| --- | --- | --- | --- | --- |
| `id` | `uuid` · required · `gen_random_uuid()` | Stable identity of this row, used for API references, relationships or idempotent writes. [read](../../Pelagia/storage/project_archive_inventory.py#L435) | Keep compatibility | `<UUID>` |
| `project_id` | `uuid` · required | Project ownership and isolation. Preserve the scoped join and lifecycle fence even where project membership can be inferred. [read](../../Pelagia/storage/project_archive_inventory.py#L435) · [write](../../Pelagia/storage/postgres.py#L6150) | Keep compatibility | `<UUID>` |
| `model_key` | `text` · required | Lookup/deduplication key for model within the owning scope. [write](../../Pelagia/storage/postgres.py#L6150) | Keep compatibility | `<reference key>` |
| `model_name` | `text` · required | Human-readable model catalog name used for selection and evidence display. [write](../../Pelagia/storage/postgres.py#L6150) | Keep compatibility | `<text>` |
| `version` | `text` · required | Version recorded for the named model. [write](../../Pelagia/storage/postgres.py#L6150) | Keep compatibility | `<text>` |
| `task` | `text` · required · `'classification'::text` | Model, export, or interchange task that selects the intended processing contract. [write](../../Pelagia/storage/postgres.py#L6150) | Keep compatibility | `classification` |
| `artifact_uri` | `text` · nullable | Legacy registered artifact locator for model access. [read](../../Pelagia/storage/project_archive_inventory.py#L435) · [write](../../Pelagia/storage/postgres.py#L6150) | Keep compatibility | `<locator>` |
| `labels` | `jsonb` · required · `'[]'::jsonb` | Legacy model output-class list and ordering for interpreting prediction scores. [write](../../Pelagia/storage/postgres.py#L6150) | Keep compatibility | `["other","target"]` |
| `metadata` | `jsonb` · required · `'{}'::jsonb` | Extensible attributes interpreted by the owning code and archive/export paths. Inspect per-table sample keys before promoting or retiring any key. [write](../../Pelagia/storage/postgres.py#L6150) | Keep compatibility | `{}` |
| `created_at` | `timestamp with time zone` · required · `now()` | Creation timestamp for ordering, provenance and record lifecycle. [read](../../Pelagia/storage/postgres.py#L6215) | Keep compatibility | `2026-01-01T12:00:00Z` |

The bounded live probe returned zero rows. The examples describe the column types or likely contract shapes.

### model_class_mappings

Artifact class index to Oracle/project label mapping. Reuse immutable class catalog for typed vectors.

**Decision** Keep. **Allocated** 80.00 KiB. **Estimated live rows** 101. **Redacted rows** 6 distinct examples from bounded probes.

**Schema and runtime** [0005_roi_curation.sql](../../Pelagia/storage/sql/migrations/0005_roi_curation.sql#L36) · [Read · register_model_label_catalog](../../Pelagia/storage/model_labels.py#L102) · [Write · register_model_label_catalog](../../Pelagia/storage/model_labels.py#L217)

**Primary key** `(model_artifact_id, class_index)`

<details>
<summary>PostgreSQL constraints</summary>

- `FOREIGN KEY (model_artifact_id) REFERENCES model_artifacts(id) ON DELETE CASCADE`
- `PRIMARY KEY (model_artifact_id, class_index)`
- `FOREIGN KEY (project_label_id) REFERENCES classification_labels(id) ON DELETE SET NULL`

</details>

| Column | Production type and default | Use and evidence | Decision | Production example |
| --- | --- | --- | --- | --- |
| `model_artifact_id` | `uuid` · required | Pinned local record of the model artifact used by this result. [read](../../Pelagia/storage/model_labels.py#L102) · [write](../../Pelagia/storage/model_labels.py#L217) | Keep | `<uuid 198>` |
| `class_index` | `integer` · required | Class ordinal in the owning model or workspace catalog. [read](../../Pelagia/storage/model_labels.py#L102) · [write](../../Pelagia/storage/model_labels.py#L217) | Keep | `0` |
| `oracle_label_id` | `text` · nullable | Identity or link for oracle label within this record’s owning contract. [read](../../Pelagia/storage/model_labels.py#L102) · [write](../../Pelagia/storage/model_labels.py#L217) | Keep | `<uuid 378>` |
| `oracle_label_name` | `text` · nullable | Oracle label spelling captured when mapping its output class to a project label. [read](../../Pelagia/storage/model_labels.py#L102) · [write](../../Pelagia/storage/model_labels.py#L217) | Keep | `<text 29 chars>` |
| `project_label_id` | `uuid` · nullable | Identity or link for project label within this record’s owning contract. [read](../../Pelagia/storage/model_labels.py#L102) · [write](../../Pelagia/storage/model_labels.py#L217) | Keep | `<uuid 228>` |
| `metadata` | `jsonb` · required · `'{}'::jsonb` | Preserves class-to-label mapping and auxiliary concept context for the pinned artifact. [read](../../Pelagia/storage/model_labels.py#L102) · [write](../../Pelagia/storage/model_labels.py#L217) | Keep | `{"sealed_catalog":{"concept_id":"<uuid 377>","concept_node_id":"<text 29 chars>","concept_relationship":"<text 5 chars>"}}` |

<details>
<summary>Redacted production row excerpt 1</summary>

```json
{
  "model_artifact_id": "<uuid 198>",
  "class_index": 0,
  "oracle_label_id": "<uuid 378>",
  "oracle_label_name": "<text 29 chars>",
  "metadata": {
    "sealed_catalog": "<object with 3 keys>"
  }
}
```

</details>

### classification_labels

Project label hierarchy and stable concept mapping.

**Decision** Keep. **Allocated** 104.00 KiB. **Estimated live rows** 101. **Redacted rows** 6 distinct examples from bounded probes.

**Schema and runtime** [0005_roi_curation.sql](../../Pelagia/storage/sql/migrations/0005_roi_curation.sql#L4) · [Read · list_labels](../../Pelagia/storage/observation_annotations.py#L25) · [Write · register_model_label_catalog](../../Pelagia/storage/model_labels.py#L171)

**Primary key** `(id)`

**Referenced by** [`classification_evidence`](#classification_evidence), [`classification_labels`](#classification_labels), [`model_class_mappings`](#model_class_mappings), [`roi_label_annotations`](#roi_label_annotations).

<details>
<summary>PostgreSQL constraints</summary>

- `FOREIGN KEY (parent_label_id) REFERENCES classification_labels(id) ON DELETE RESTRICT`
- `PRIMARY KEY (id)`
- `FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE`
- `UNIQUE (project_id, name)`

</details>

| Column | Production type and default | Use and evidence | Decision | Production example |
| --- | --- | --- | --- | --- |
| `id` | `uuid` · required · `gen_random_uuid()` | Stable identity of this row, used for API references, relationships or idempotent writes. [read](../../Pelagia/storage/model_labels.py#L102) · [write](../../Pelagia/storage/model_labels.py#L171) | Keep | `<uuid 228>` |
| `project_id` | `uuid` · required | Project ownership and isolation. Preserve the scoped join and lifecycle fence even where project membership can be inferred. [read](../../Pelagia/storage/model_labels.py#L102) · [write](../../Pelagia/storage/model_labels.py#L171) | Keep | `<uuid 2>` |
| `name` | `text` · required | Human-readable or contract-local name used for selection, display and export. [read](../../Pelagia/storage/model_labels.py#L102) · [write](../../Pelagia/storage/model_labels.py#L171) | Keep | `<text 29 chars>` |
| `display_name` | `text` · nullable | Human-readable text independent of the stable key. [read](../../Pelagia/storage/scientific_selections.py#L397) · [write](../../Pelagia/storage/model_labels.py#L171) | Keep | `<text 29 chars>` |
| `parent_label_id` | `uuid` · nullable | Identity or link for parent label within this record’s owning contract. [read](../../Pelagia/services/roi_interchange.py#L141) · [write](../../Pelagia/storage/review_vocabularies.py#L449) | Keep | NULL in sample |
| `rank` | `text` · nullable | Order within a taxonomy or ranked evidence list. [write](../../Pelagia/services/roi_interchange.py#L600) | Keep | NULL in sample |
| `description` | `text` · nullable | Free-form human-readable description of the entity or field. [write](../../Pelagia/services/roi_interchange.py#L600) | Keep | NULL in sample |
| `stable_concept_id` | `text` · nullable | Identity or link for stable concept within this record’s owning contract. [read](../../Pelagia/storage/observation_annotations.py#L25) · [write](../../Pelagia/storage/review_vocabularies.py#L439) | Keep | NULL in sample |
| `metadata` | `jsonb` · required · `'{}'::jsonb` | Extensible attributes interpreted by the owning code and archive/export paths. Inspect per-table sample keys before promoting or retiring any key. [read](../../Pelagia/storage/model_labels.py#L159) · [write](../../Pelagia/storage/model_labels.py#L171) | Keep | `{"source":"<text 28 chars>"}` |
| `created_at` | `timestamp with time zone` · required · `now()` | Creation timestamp for ordering, provenance and record lifecycle. | Keep | `2026-12-17T<time>` |
| `deprecated_at` | `timestamp with time zone` · nullable | Timestamp of deprecated for ordering, freshness or audit. [read](../../Pelagia/storage/observation_annotations.py#L25) · [write](../../Pelagia/storage/model_labels.py#L171) | Keep | NULL in sample |

<details>
<summary>Redacted production row excerpt 1</summary>

```json
{
  "id": "<uuid 228>",
  "project_id": "<uuid 2>",
  "name": "<text 29 chars>",
  "display_name": "<text 29 chars>",
  "metadata": {
    "source": "<text 28 chars>"
  }
}
```

</details>

### classification_results

Legacy per-candidate classification scores and embeddings. Preserve dependent annotations and exports until verified migration.

**Decision** Legacy writer and dependent paths warrant a compatibility audit before retirement. **Allocated** 32.00 KiB. **Estimated live rows** 0. **Redacted rows** 0 distinct examples from bounded probes.

**Schema and runtime** [schema.sql](../../Pelagia/storage/sql/schema.sql#L740) · [Write · replace_classification_results](../../Pelagia/storage/postgres.py#L6258)

**Primary key** `(id)`

<details>
<summary>PostgreSQL constraints</summary>

- `FOREIGN KEY (detection_id) REFERENCES detection_candidate(id) ON DELETE CASCADE`
- `UNIQUE (detection_id, model_id)`
- `FOREIGN KEY (model_id) REFERENCES models(id) ON DELETE CASCADE`
- `PRIMARY KEY (id)`

</details>

| Column | Production type and default | Use and evidence | Decision | Illustrative value |
| --- | --- | --- | --- | --- |
| `id` | `uuid` · required · `gen_random_uuid()` | Stable identity of this row, used for API references, relationships or idempotent writes. | Keep compatibility | `<UUID>` |
| `detection_id` | `uuid` · required | Identity or link for detection within this record’s owning contract. [write](../../Pelagia/storage/postgres.py#L6258) | Keep compatibility | `<UUID>` |
| `model_id` | `uuid` · required | Legacy model catalog identity used by candidate-level classifications. [write](../../Pelagia/storage/postgres.py#L6258) | Keep compatibility | `<UUID>` |
| `label` | `text` · nullable | Predicted label recorded with the legacy classification. [write](../../Pelagia/storage/postgres.py#L6267) | Keep compatibility | `<text>` |
| `score` | `double precision` · nullable | Numeric score used by the owning evidence or continuity decision. [write](../../Pelagia/storage/postgres.py#L6267) | Keep compatibility | `1` |
| `scores` | `jsonb` · required · `'{}'::jsonb` | Per-class score document for the legacy classification result. [write](../../Pelagia/storage/postgres.py#L6267) | Keep compatibility | `{"other":0.2,"target":0.8}` |
| `embedding` | `jsonb` · nullable | Numeric embedding carried with the legacy classification, used for scientific evidence. [write](../../Pelagia/storage/postgres.py#L6267) | Keep compatibility | `[0.12,-0.03]` |
| `metadata` | `jsonb` · required · `'{}'::jsonb` | Extensible attributes interpreted by the owning code and archive/export paths. Inspect per-table sample keys before promoting or retiring any key. [write](../../Pelagia/storage/postgres.py#L6267) | Keep compatibility | `{}` |
| `created_at` | `timestamp with time zone` · required · `now()` | Creation timestamp for ordering, provenance and record lifecycle. | Keep compatibility | `2026-01-01T12:00:00Z` |

The bounded live probe returned zero rows. The examples describe the column types or likely contract shapes.

### classification_evidence

Versioned predictions, scalar filters, probability/evidence JSON and Oracle result or chunk pointer. Prioritize lossless legacy compaction.

**Decision** Keep typed Review signals. Finish existing historical compaction for eligible raw envelopes, then assess the retained full probability and packet copies independently. **Allocated** 492.35 GiB. **Estimated live rows** 41,876,446. **Redacted rows** 14 distinct examples from bounded probes.

**Schema and runtime** [0005_roi_curation.sql](../../Pelagia/storage/sql/migrations/0005_roi_curation.sql#L60) · [Read · _freeze_history_in_cursor](../../Pelagia/storage/scientific_selections.py#L61) · [Write · compact_batch](../../Pelagia/storage/project_evidence_compaction.py#L163)

**Primary key** `(id)`

**Referenced by** [`classification_evidence_neighbors`](#classification_evidence_neighbors), [`preset_ml_historical_result_archive_members`](#preset_ml_historical_result_archive_members), [`project_finalization_evidence`](#project_finalization_evidence), [`roi_label_annotations`](#roi_label_annotations).

<details>
<summary>PostgreSQL constraints</summary>

- `FOREIGN KEY (inference_run_id) REFERENCES classification_inference_runs(id) ON DELETE CASCADE`
- `UNIQUE (inference_run_id, refined_detection_id)`
- `FOREIGN KEY (versioned_observation_id, project_id) REFERENCES versioned_refined_rois(id, project_id) ON DELETE RESTRICT`
- `CHECK (((refined_detection_id IS NULL) <> (versioned_observation_id IS NULL)))`
- `PRIMARY KEY (id)`
- `FOREIGN KEY (predicted_label_id) REFERENCES classification_labels(id) ON DELETE SET NULL`
- `FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE`
- `FOREIGN KEY (refined_detection_id) REFERENCES detections_refined(id) ON DELETE CASCADE`

</details>

| Column | Production type and default | Use and evidence | Decision | Production example |
| --- | --- | --- | --- | --- |
| `id` | `uuid` · required · `gen_random_uuid()` | Stable identity of this row, used for API references, relationships or idempotent writes. [read](../../Pelagia/storage/scientific_selections.py#L61) · [write](../../Pelagia/storage/project_evidence_compaction.py#L163) | Keep | `<uuid 1>` |
| `project_id` | `uuid` · required | Project ownership and isolation. Preserve the scoped join and lifecycle fence even where project membership can be inferred. [read](../../Pelagia/storage/scientific_selections.py#L61) · [write](../../Pelagia/storage/project_evidence_compaction.py#L163) | Keep | `<uuid 2>` |
| `refined_detection_id` | `uuid` · nullable | Legacy refined-detection identity. Keep while legacy evidence and annotation paths exist. [read](../../Pelagia/services/registry_generation.py#L131) · [write](../../Pelagia/services/roi_interchange.py#L791) | Keep | NULL in sample |
| `inference_run_id` | `uuid` · required | Pinned inference execution and model/result contract binding. [read](../../Pelagia/storage/scientific_selections.py#L61) · [write](../../Pelagia/services/roi_interchange.py#L791) | Keep | `<uuid 21>` |
| `predicted_label_id` | `uuid` · nullable | Identity or link for predicted label within this record’s owning contract. [read](../../Pelagia/storage/project_finalization.py#L544) · [write](../../Pelagia/services/roi_interchange.py#L791) | Keep | `<uuid 22>` |
| `predicted_class_index` | `integer` · nullable | Predicted class index from the inference result, available for typed filtering, evidence display or export. [read](../../Pelagia/storage/project_finalization.py#L544) · [write](../../Pelagia/services/roi_interchange.py#L839) | Keep | `44` |
| `predicted_label_name` | `text` · nullable | Display label carried with the result. Replacing it with mutable label catalog text can change historical interpretation. [read](../../Pelagia/storage/project_finalization.py#L544) · [write](../../Pelagia/services/roi_interchange.py#L791) | Keep historical | `<text 27 chars>` |
| `confidence` | `double precision` · nullable | Legacy/full-precision confidence. Review coalesces a typed real projection with this value. Keep current fallback until precision and historical readers are proven. [read](../../Pelagia/storage/project_finalization.py#L544) · [write](../../Pelagia/services/roi_interchange.py#L791) | Keep compatibility | `0.6925888061523438` |
| `entropy` | `double precision` · nullable | Entropy from the inference result, available for typed filtering, evidence display or export. [write](../../Pelagia/services/roi_interchange.py#L839) | Keep | NULL in sample |
| `probability_margin` | `double precision` · nullable | Probability margin from the inference result, available for typed filtering, evidence display or export. [write](../../Pelagia/services/roi_interchange.py#L839) | Keep | `0.626425251364708` |
| `prototype_class_index` | `integer` · nullable | Prototype class index from the inference result, available for typed filtering, evidence display or export. [read](../../Pelagia/storage/project_finalization.py#L544) · [write](../../Pelagia/services/roi_interchange.py#L839) | Keep | `44` |
| `prototype_similarity` | `double precision` · nullable | Prototype similarity from the inference result, available for typed filtering, evidence display or export. [read](../../Pelagia/storage/project_finalization.py#L544) · [write](../../Pelagia/services/roi_interchange.py#L791) | Keep | `0.5725281238555908` |
| `prototype_margin` | `double precision` · nullable | Prototype margin from the inference result, available for typed filtering, evidence display or export. [write](../../Pelagia/services/roi_interchange.py#L839) | Keep | `0.21946` |
| `knn_class_index` | `integer` · nullable | Knn class index from the inference result, available for typed filtering, evidence display or export. [write](../../Pelagia/services/roi_interchange.py#L839) | Keep | NULL in sample |
| `knn_agreement` | `double precision` · nullable | Knn agreement from the inference result, available for typed filtering, evidence display or export. [write](../../Pelagia/services/roi_interchange.py#L791) | Keep | NULL in sample |
| `knn_weighted_support` | `double precision` · nullable | Knn weighted support from the inference result, available for typed filtering, evidence display or export. [write](../../Pelagia/services/roi_interchange.py#L791) | Keep | NULL in sample |
| `knn_margin` | `double precision` · nullable | Knn margin from the inference result, available for typed filtering, evidence display or export. [write](../../Pelagia/services/roi_interchange.py#L791) | Keep | NULL in sample |
| `embedding_payload_ref` | `text` · nullable | Optional referenced embedding output. Distinct from the archived Oracle result and used by payload inventory. [read](../../Pelagia/storage/project_archive_inventory.py#L364) · [write](../../Pelagia/services/roi_interchange.py#L791) | Keep | NULL in sample |
| `embedding_dtype` | `text` · nullable | Embedding plane/output. Numerical element type required to interpret a typed payload. [read](../../Pelagia/storage/project_finalization.py#L544) · [write](../../Pelagia/services/roi_interchange.py#L791) | Keep | NULL in sample |
| `embedding_shape` | `jsonb` · nullable | Embedding plane/output. Array dimensions required to reconstruct or validate the payload. [read](../../Pelagia/storage/project_finalization.py#L544) · [write](../../Pelagia/services/roi_interchange.py#L791) | Keep | NULL in sample |
| `embedding_sha256` | `text` · nullable | Embedding plane/output. Integrity digest of the bound content or manifest. [read](../../Pelagia/storage/project_finalization.py#L544) · [write](../../Pelagia/services/roi_interchange.py#L791) | Keep | NULL in sample |
| `probabilities` | `jsonb` · required · `'[]'::jsonb` | Per-class scores used in Review and evidence consumers. Claim-backed writes retain a compact subset. Historical archival still leaves the original column in place. [read](../../Pelagia/storage/refinement_generations.py#L1431) · [write](../../Pelagia/services/roi_interchange.py#L839) | Compact | `[{"label":"<text 27 chars>","label_id":"<uuid 6>","concept_id":"<uuid 7>","label_name":"<text 27 chars>","…":"<5 more keys>"},{"label":"<text 31 chars>","label_id":"<uuid 13>","concept_id":"<uuid 14>","label_name":"<text 31 chars>","…":"<5 more keys>"},{"label":"<text 23 chars>","label_id":"<uuid 15>","concept_id":"<uuid 16>","label_name":"<text 23 chars>","…":"<5 more keys>"},"…"]` |
| `evidence_packet` | `jsonb` · required · `'{}'::jsonb` | Consumer-facing decision/prototype/kNN evidence. Preserve packet semantics on replay and inspect which fields Review needs inline. [read](../../Pelagia/storage/refinement_generations.py#L1431) · [write](../../Pelagia/services/roi_interchange.py#L791) | Compact | `{"decision":{"label":"<text 27 chars>","label_id":"<uuid 6>","abstained":false,"concept_id":"<uuid 7>","…":"<5 more keys>"},"evidence":{"knn":"<object with 13 keys>","prototype":"<object with 7 keys>"},"embedding":{"dtype":"float32","l2_norm":1.0,"dimension":256,"normalized":true},"clustering_evidence":null,"recipe_product_sha256":"<hex 64 chars>"}` |
| `oracle_result` | `jsonb` · required · `'{}'::jsonb` | Raw Oracle envelope, claim chunk pointer or historical archive pointer. Retain full reconstructible envelope and original run identity. [read](../../Pelagia/storage/refinement_generations.py#L1431) · [write](../../Pelagia/services/roi_interchange.py#L791) | Compact | `{"error":null,"model":{"task":"classification","run_id":"<uuid 3>","artifact_id":"<uuid 4>","architecture":"<text 6 chars>","…":"<2 more keys>"},"output":{"knn":"<object with 13 keys>","type":"<text 14 chars>","embedding":"<object with 6 keys>","model_task":"<text 14 chars>","…":"<9 more keys>"},"source":{"system":"<text 7 chars>","<extension key 1>":"<uuid 8>","<extension key 2>":"<text 21 chars>"},"status":"ok","item_id":"<uuid 9>","warnings":[],"execution":{"duration_ms":2039.6756120026112,"<extension key 1>":"2026-12-17T<time>","completed_at":"2026-12-17T<time>"},"…":"<7 more keys>"}` |
| `created_at` | `timestamp with time zone` · required · `now()` | Creation timestamp for ordering, provenance and record lifecycle. [read](../../Pelagia/storage/scientific_selections.py#L61) · [write](../../Pelagia/services/roi_interchange.py#L791) | Keep | `2026-12-17T<time>` |
| `versioned_observation_id` | `uuid` · nullable | Stable canonical observation identity for scoped Review, evidence or annotations. [read](../../Pelagia/storage/scientific_selections.py#L61) · [write](../../Pelagia/services/roi_interchange.py#L791) | Keep | `<uuid 8>` |
| `ml_claim_id` | `uuid` · nullable | Identifies the claim-backed evidence generation path and exact owning result. [read](../../Pelagia/storage/project_finalization.py#L79) · [write](../../Pelagia/storage/preset_ml_evidence.py#L1149) | Keep | NULL in sample |
| `ml_confidence_real` | `real` · nullable | Typed compact Review value for confidence. Verify precision and historical fallback before combining with the original field. [read](../../Pelagia/storage/project_finalization.py#L544) · [write](../../Pelagia/storage/preset_ml_evidence.py#L1149) | Keep projection | NULL in sample |
| `ml_probability_margin_real` | `real` · nullable | Typed compact Review value for probability margin. Verify precision and historical fallback before combining with the original field. [write](../../Pelagia/storage/preset_ml_evidence.py#L1149) | Keep projection | NULL in sample |
| `ml_prototype_similarity_real` | `real` · nullable | Typed compact Review value for prototype similarity. Verify precision and historical fallback before combining with the original field. [read](../../Pelagia/storage/project_finalization.py#L544) · [write](../../Pelagia/storage/preset_ml_evidence.py#L1149) | Keep projection | NULL in sample |
| `ml_prototype_margin_real` | `real` · nullable | Typed compact Review value for prototype margin. Verify precision and historical fallback before combining with the original field. [write](../../Pelagia/storage/preset_ml_evidence.py#L1149) | Keep projection | NULL in sample |
| `ml_knn_agreement_real` | `real` · nullable | Typed compact Review value for knn agreement. Verify precision and historical fallback before combining with the original field. [write](../../Pelagia/storage/preset_ml_evidence.py#L1149) | Keep projection | NULL in sample |
| `ml_knn_weighted_support_real` | `real` · nullable | Typed compact Review value for knn weighted support. Verify precision and historical fallback before combining with the original field. [write](../../Pelagia/storage/preset_ml_evidence.py#L1149) | Keep projection | NULL in sample |
| `ml_knn_margin_real` | `real` · nullable | Typed compact Review value for knn margin. Verify precision and historical fallback before combining with the original field. [write](../../Pelagia/storage/preset_ml_evidence.py#L1149) | Keep projection | NULL in sample |

<details>
<summary>Redacted production row excerpt 1</summary>

```json
{
  "id": "<uuid 1>",
  "project_id": "<uuid 2>",
  "refined_detection_id": null,
  "inference_run_id": "<uuid 21>",
  "probabilities": [
    "<object with 9 keys>",
    "<object with 9 keys>",
    "<object with 9 keys>",
    "…"
  ],
  "evidence_packet": {
    "decision": "<object with 9 keys>",
    "evidence": "<object with 2 keys>",
    "embedding": "<object with 4 keys>",
    "clustering_evidence": null,
    "…": "<1 more keys>"
  },
  "oracle_result": {
    "error": null,
    "model": "<object with 6 keys>",
    "output": "<object with 13 keys>",
    "source": "<object with 3 keys>",
    "…": "<11 more keys>"
  }
}
```

</details>

<details>
<summary>Redacted production row excerpt 2</summary>

```json
{
  "id": "<uuid 88>",
  "project_id": "<uuid 2>",
  "refined_detection_id": null,
  "inference_run_id": "<uuid 71>",
  "probabilities": [
    "<object with 9 keys>",
    "<object with 9 keys>",
    "<object with 9 keys>",
    "…"
  ],
  "evidence_packet": {
    "decision": "<object with 9 keys>",
    "evidence": "<object with 2 keys>",
    "embedding": "<object with 4 keys>",
    "clustering_evidence": null,
    "…": "<1 more keys>"
  },
  "oracle_result": {
    "pelagia_historical_raw_archive": "<object with 3 keys>"
  }
}
```

</details>

### classification_evidence_neighbors

Ranked exemplar evidence and scores. Preserve source identity when packing neighbors.

**Decision** Compact. **Allocated** 16.00 KiB. **Estimated live rows** 0. **Redacted rows** 0 distinct examples from bounded probes.

**Schema and runtime** [0005_roi_curation.sql](../../Pelagia/storage/sql/migrations/0005_roi_curation.sql#L94) · [Read · get_curation_roi](../../Pelagia/storage/postgres.py#L6671) · [Write · store_classification_evidence_batch](../../Pelagia/storage/postgres.py#L8401)

**Primary key** `(evidence_id, rank)`

<details>
<summary>PostgreSQL constraints</summary>

- `FOREIGN KEY (evidence_id) REFERENCES classification_evidence(id) ON DELETE CASCADE`
- `PRIMARY KEY (evidence_id, rank)`

</details>

| Column | Production type and default | Use and evidence | Decision | Illustrative value |
| --- | --- | --- | --- | --- |
| `evidence_id` | `uuid` · required | Identity or link for evidence within this record’s owning contract. [read](../../Pelagia/storage/postgres.py#L6671) · [write](../../Pelagia/storage/postgres.py#L8401) | Keep | `<UUID>` |
| `rank` | `integer` · required | Order within a taxonomy or ranked evidence list. [read](../../Pelagia/storage/postgres.py#L6671) · [write](../../Pelagia/storage/postgres.py#L8415) | Keep | `1` |
| `exemplar_id` | `text` · required | Identity or link for exemplar within this record’s owning contract. [write](../../Pelagia/storage/postgres.py#L8415) | Keep | `<external ID>` |
| `class_index` | `integer` · nullable | Class ordinal in the owning model or workspace catalog. [write](../../Pelagia/storage/postgres.py#L8415) | Keep | `1` |
| `label_name` | `text` · nullable | Label display text preserved with this exact evidence record. [write](../../Pelagia/storage/postgres.py#L8415) | Keep | `<text>` |
| `similarity` | `double precision` · required | Similarity between the input and evidence reference or candidate cluster. [write](../../Pelagia/storage/postgres.py#L8415) | Keep | `1` |
| `metadata` | `jsonb` · required · `'{}'::jsonb` | Extensible attributes interpreted by the owning code and archive/export paths. Inspect per-table sample keys before promoting or retiring any key. | Keep | `{}` |

The bounded live probe returned zero rows. The examples describe the column types or likely contract shapes.

### clustering_evidence

Cluster decision, similarity, evidence output and embedding reference. Keep lineage, narrow duplicate envelopes.

**Decision** Compact. **Allocated** 40.00 KiB. **Estimated live rows** 0. **Redacted rows** 0 distinct examples from bounded probes.

**Schema and runtime** [0018_roi_clustering_evidence.sql](../../Pelagia/storage/sql/migrations/0018_roi_clustering_evidence.sql#L21) · [Read · ](../../Pelagia/storage/project_archive_inventory.py#L368) · [Write · store_clustering_evidence_batch](../../Pelagia/storage/postgres.py#L8180)

**Primary key** `(id)`

<details>
<summary>PostgreSQL constraints</summary>

- `FOREIGN KEY (inference_run_id) REFERENCES classification_inference_runs(id) ON DELETE CASCADE`
- `UNIQUE (inference_run_id, refined_detection_id)`
- `FOREIGN KEY (model_artifact_id) REFERENCES model_artifacts(id) ON DELETE RESTRICT`
- `PRIMARY KEY (id)`
- `FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE`
- `FOREIGN KEY (refined_detection_id) REFERENCES detections_refined(id) ON DELETE CASCADE`

</details>

| Column | Production type and default | Use and evidence | Decision | Illustrative value |
| --- | --- | --- | --- | --- |
| `id` | `uuid` · required · `gen_random_uuid()` | Stable identity of this row, used for API references, relationships or idempotent writes. [read](../../Pelagia/storage/postgres.py#L6545) · [write](../../Pelagia/storage/postgres.py#L8180) | Keep | `<UUID>` |
| `project_id` | `uuid` · required | Project ownership and isolation. Preserve the scoped join and lifecycle fence even where project membership can be inferred. [read](../../Pelagia/storage/project_archive_inventory.py#L368) | Keep | `<UUID>` |
| `refined_detection_id` | `uuid` · required | Legacy refined-detection identity. Keep while legacy evidence and annotation paths exist. [read](../../Pelagia/storage/postgres.py#L6545) · [write](../../Pelagia/storage/postgres.py#L8180) | Keep | `<UUID>` |
| `inference_run_id` | `uuid` · required | Pinned inference execution and model/result contract binding. [read](../../Pelagia/storage/postgres.py#L6693) · [write](../../Pelagia/storage/postgres.py#L8180) | Keep | `<UUID>` |
| `model_artifact_id` | `uuid` · nullable | Pinned local record of the model artifact used by this result. [read](../../Pelagia/storage/postgres.py#L6693) | Keep | `<UUID>` |
| `embedding_payload_ref` | `text` · nullable | Embedding plane/output. Stored payload locator used for loading, archive inventory and reference-aware cleanup. [read](../../Pelagia/storage/project_archive_inventory.py#L368) | Keep | `<reference key>` |
| `embedding_dtype` | `text` · nullable | Embedding plane/output. Numerical element type required to interpret a typed payload. | Keep | `<text>` |
| `embedding_shape` | `jsonb` · nullable | Embedding plane/output. Array dimensions required to reconstruct or validate the payload. [read](../../Pelagia/storage/postgres.py#L6738) | Keep | `[96,128]` |
| `embedding_sha256` | `text` · nullable | Embedding plane/output. Integrity digest of the bound content or manifest. | Keep | `<hex digest>` |
| `cluster_index` | `integer` · nullable | Cluster ordinal under the pinned clustering contract. [read](../../Pelagia/storage/postgres.py#L7067) | Keep | `1` |
| `cluster_id` | `text` · nullable | Identity or link for cluster within this record’s owning contract. [read](../../Pelagia/storage/postgres.py#L7067) | Keep | `<external ID>` |
| `similarity` | `double precision` · nullable | Similarity between the input and evidence reference or candidate cluster. [read](../../Pelagia/storage/postgres.py#L7067) | Keep | `1` |
| `similarity_floor` | `double precision` · nullable | Configured minimum similarity needed to accept cluster evidence. | Keep | `1` |
| `novelty_similarity_threshold` | `double precision` · nullable | Threshold used to mark the observation novel under the pinned method. | Keep | `1` |
| `novel` | `boolean` · nullable | Novel flag in the owning workflow. See table constraints and callers for transitions. [read](../../Pelagia/storage/postgres.py#L7067) | Keep | `true` |
| `abstained` | `boolean` · nullable | Abstained flag in the owning workflow. See table constraints and callers for transitions. [read](../../Pelagia/storage/postgres.py#L7067) | Keep | `true` |
| `candidate_clusters` | `jsonb` · required · `'[]'::jsonb` | Candidate cluster identities/scores that explain the assignment. | Keep | `[{"cluster_index":1,"similarity":0.8}]` |
| `nearest_neighbors` | `jsonb` · required · `'[]'::jsonb` | Ranked neighbor evidence and similarities used to support the prediction or cluster. | Keep | `[{"rank":0,"similarity":0.79}]` |
| `evidence_packet` | `jsonb` · required · `'{}'::jsonb` | Structured inference decision, signals and model evidence as consumed by downstream views. | Keep | `{"decision":{"cluster_index":1}}` |
| `oracle_result` | `jsonb` · required · `'{}'::jsonb` | Oracle response or compact pointer used to reconstruct original evidence. | Keep | `{"status":"ok","output":{"cluster_evidence":{}}}` |
| `created_at` | `timestamp with time zone` · required · `now()` | Creation timestamp for ordering, provenance and record lifecycle. [read](../../Pelagia/storage/postgres.py#L6545) | Keep | `2026-01-01T12:00:00Z` |

The bounded live probe returned zero rows. The examples describe the column types or likely contract shapes.

### embedding_evidence

Embedding provenance, dimensions, payload hash/reference and Oracle output. Keep the reusable vector and remove copies only after reader checks.

**Decision** Compact. **Allocated** 32.00 KiB. **Estimated live rows** 0. **Redacted rows** 0 distinct examples from bounded probes.

**Schema and runtime** [0020_roi_embedding_evidence.sql](../../Pelagia/storage/sql/migrations/0020_roi_embedding_evidence.sql#L12) · [Read · ](../../Pelagia/storage/project_archive_inventory.py#L372) · [Write · store_embedding_evidence_batch](../../Pelagia/storage/postgres.py#L8263)

**Primary key** `(id)`

<details>
<summary>PostgreSQL constraints</summary>

- `FOREIGN KEY (inference_run_id) REFERENCES classification_inference_runs(id) ON DELETE CASCADE`
- `UNIQUE (inference_run_id, refined_detection_id)`
- `FOREIGN KEY (model_artifact_id) REFERENCES model_artifacts(id) ON DELETE RESTRICT`
- `PRIMARY KEY (id)`
- `FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE`
- `FOREIGN KEY (refined_detection_id) REFERENCES detections_refined(id) ON DELETE CASCADE`

</details>

| Column | Production type and default | Use and evidence | Decision | Illustrative value |
| --- | --- | --- | --- | --- |
| `id` | `uuid` · required · `gen_random_uuid()` | Stable identity of this row, used for API references, relationships or idempotent writes. [read](../../Pelagia/storage/postgres.py#L6545) · [write](../../Pelagia/storage/postgres.py#L8263) | Keep | `<UUID>` |
| `project_id` | `uuid` · required | Project ownership and isolation. Preserve the scoped join and lifecycle fence even where project membership can be inferred. [read](../../Pelagia/storage/project_archive_inventory.py#L372) | Keep | `<UUID>` |
| `refined_detection_id` | `uuid` · required | Legacy refined-detection identity. Keep while legacy evidence and annotation paths exist. [read](../../Pelagia/storage/postgres.py#L6545) · [write](../../Pelagia/storage/postgres.py#L8263) | Keep | `<UUID>` |
| `inference_run_id` | `uuid` · required | Pinned inference execution and model/result contract binding. [read](../../Pelagia/storage/postgres.py#L6545) · [write](../../Pelagia/storage/postgres.py#L8263) | Keep | `<UUID>` |
| `model_artifact_id` | `uuid` · nullable | Pinned local record of the model artifact used by this result. [read](../../Pelagia/storage/postgres.py#L6545) | Keep | `<UUID>` |
| `embedding_payload_ref` | `text` · required | Embedding plane/output. Stored payload locator used for loading, archive inventory and reference-aware cleanup. [read](../../Pelagia/storage/project_archive_inventory.py#L372) | Keep | `<reference key>` |
| `embedding_dtype` | `text` · required | Embedding plane/output. Numerical element type required to interpret a typed payload. | Keep | `<text>` |
| `embedding_shape` | `jsonb` · required | Embedding plane/output. Array dimensions required to reconstruct or validate the payload. [read](../../Pelagia/storage/postgres.py#L6738) | Keep | `[96,128]` |
| `embedding_sha256` | `text` · required | Embedding plane/output. Integrity digest of the bound content or manifest. | Keep | `<hex digest>` |
| `embedding_normalized` | `boolean` · required | Embedding normalized flag in the owning workflow. See table constraints and callers for transitions. [read](../../Pelagia/storage/postgres.py#L6545) | Keep | `true` |
| `output` | `jsonb` · required · `'{}'::jsonb` | Structured embedding result consumed independently of the raw Oracle envelope. | Keep | `{"embedding":{"dimension":128,"dtype":"float32"}}` |
| `oracle_result` | `jsonb` · required · `'{}'::jsonb` | Oracle response or compact pointer used to reconstruct original evidence. | Keep | `{"status":"ok","output":{"embedding":{}}}` |
| `created_at` | `timestamp with time zone` · required · `now()` | Creation timestamp for ordering, provenance and record lifecycle. [read](../../Pelagia/storage/postgres.py#L6545) | Keep | `2026-01-01T12:00:00Z` |

The bounded live probe returned zero rows. The examples describe the column types or likely contract shapes.

### classification_inference_runs

Model, input selection, fingerprint, result contract and inference status.

**Decision** Keep. **Allocated** 24.49 MiB. **Estimated live rows** 675. **Redacted rows** 7 distinct examples from bounded probes.

**Schema and runtime** [0005_roi_curation.sql](../../Pelagia/storage/sql/migrations/0005_roi_curation.sql#L46) · [Read · sync_used_model_labels](../../Pelagia/services/model_labels.py#L33) · [Write · _reopen_damaged_completion_in_transaction](../../Pelagia/storage/preset_ml_handoffs.py#L238)

**Primary key** `(id)`

**Referenced by** [`classification_evidence`](#classification_evidence), [`classification_inference_batch_items`](#classification_inference_batch_items), [`classification_inference_batches`](#classification_inference_batches), [`clustering_evidence`](#clustering_evidence), [`embedding_evidence`](#embedding_evidence), [`preset_ml_handoff_units`](#preset_ml_handoff_units), [`preset_ml_handoffs`](#preset_ml_handoffs), [`project_finalization_evidence`](#project_finalization_evidence), [`recipe_analysis_reuse_consumers`](#recipe_analysis_reuse_consumers).

<details>
<summary>PostgreSQL constraints</summary>

- `CHECK ((evidence_kind = ANY (ARRAY['classification'::text, 'clustering'::text, 'embedding'::text, 'unattested_zero'::text])))`
- `FOREIGN KEY (job_id) REFERENCES processing_jobs(id) ON DELETE SET NULL`
- `FOREIGN KEY (model_artifact_id) REFERENCES model_artifacts(id) ON DELETE RESTRICT`
- `PRIMARY KEY (id)`
- `FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE`
- `CHECK ((status = ANY (ARRAY['running'::text, 'complete'::text, 'failed'::text, 'cancelled'::text])))`

</details>

| Column | Production type and default | Use and evidence | Decision | Production example |
| --- | --- | --- | --- | --- |
| `id` | `uuid` · required · `gen_random_uuid()` | Stable identity of this row, used for API references, relationships or idempotent writes. [read](../../Pelagia/storage/scientific_selections.py#L61) · [write](../../Pelagia/storage/preset_ml_handoffs.py#L238) | Keep | `<uuid 192>` |
| `project_id` | `uuid` · required | Project ownership and isolation. Preserve the scoped join and lifecycle fence even where project membership can be inferred. [read](../../Pelagia/services/model_labels.py#L33) · [write](../../Pelagia/storage/preset_ml_handoffs.py#L238) | Keep | `<uuid 2>` |
| `job_id` | `uuid` · nullable | Queue/job identity for traceability, status or join to initiating work. [read](../../Pelagia/storage/recipe_stage_reuse.py#L110) · [write](../../Pelagia/storage/preset_ml_handoffs.py#L392) | Keep | `<uuid 193>` |
| `model_artifact_id` | `uuid` · nullable | Pinned local record of the model artifact used by this result. [read](../../Pelagia/services/model_labels.py#L33) · [write](../../Pelagia/storage/preset_ml_evidence.py#L243) | Keep | `<uuid 198>` |
| `model_selector` | `text` · required | Original model-selection form used to initialize or explain an inference run. [read](../../Pelagia/services/registry_generation.py#L131) · [write](../../Pelagia/services/roi_interchange.py#L748) | Keep | `<uuid 4>` |
| `status` | `text` · required · `'running'::text` | Lifecycle state consulted by the module for eligibility, progress, history or display. [read](../../Pelagia/storage/project_finalization.py#L79) · [write](../../Pelagia/storage/preset_ml_handoffs.py#L238) | Keep | `complete` |
| `parameters` | `jsonb` · required · `'{}'::jsonb` | Producer settings retained for exact interpretation of computed output. [read](../../Pelagia/services/registry_generation.py#L131) · [write](../../Pelagia/services/roi_interchange.py#L748) | Keep | `{"model_ref":"<uuid 4>","model_task":"<text 14 chars>","recipe_hash":"<hex 64 chars>","input_crop_policy":"<text 25 chars>","preset_ml_evidence":true,"preset_revision_id":"<uuid 197>","model_fingerprint_sha256":"<hex 64 chars>"}` |
| `metadata` | `jsonb` · required · `'{}'::jsonb` | Extensible attributes interpreted by the owning code and archive/export paths. Inspect per-table sample keys before promoting or retiring any key. [read](../../Pelagia/services/registry_generation.py#L131) · [write](../../Pelagia/storage/preset_ml_handoffs.py#L238) | Keep | `{"recipe_ml_evidence":{"handoff":"<object with 22 keys>","complete":true,"handoff_id":"<uuid 194>","request_job_id":"<uuid 195>","…":"<2 more keys>"}}` |
| `created_at` | `timestamp with time zone` · required · `now()` | Creation timestamp for ordering, provenance and record lifecycle. [read](../../Pelagia/services/registry_generation.py#L131) · [write](../../Pelagia/services/roi_interchange.py#L748) | Keep | `2026-12-18T<time>` |
| `completed_at` | `timestamp with time zone` · nullable | Time the work unit or record reached its completed state. [read](../../Pelagia/storage/project_finalization.py#L79) · [write](../../Pelagia/storage/preset_ml_handoffs.py#L238) | Keep | `2026-12-18T<time>` |
| `evidence_kind` | `text` · required · `'classification'::text` | Discriminator between classification, clustering, and embedding outputs. [read](../../Pelagia/storage/project_finalization.py#L79) · [write](../../Pelagia/storage/postgres.py#L7652) | Keep | `classification` |
| `oracle_artifact_id` | `text` · nullable | Identity or link for oracle artifact within this record’s owning contract. [read](../../Pelagia/services/preset_ml_evidence.py#L481) · [write](../../Pelagia/services/roi_interchange.py#L748) | Keep | `<uuid 4>` |
| `oracle_artifact_fingerprint_sha256` | `text` · nullable | Integrity digest of oracle artifact fingerprint for equality and verification. [read](../../Pelagia/storage/project_finalization.py#L79) · [write](../../Pelagia/services/roi_interchange.py#L748) | Keep | `<hex 64 chars>` |
| `oracle_output_schema_version` | `text` · nullable | Oracle output contract pinned to the inference run for correct hydration. [write](../../Pelagia/services/roi_interchange.py#L748) | Keep | `<text 5 chars>` |

<details>
<summary>Redacted production row excerpt 1</summary>

```json
{
  "id": "<uuid 192>",
  "project_id": "<uuid 2>",
  "job_id": "<uuid 193>",
  "model_artifact_id": "<uuid 198>",
  "parameters": {
    "model_ref": "<uuid 4>",
    "model_task": "<text 14 chars>",
    "recipe_hash": "<hex 64 chars>",
    "input_crop_policy": "<text 25 chars>",
    "…": "<3 more keys>"
  },
  "metadata": {
    "recipe_ml_evidence": "<object with 6 keys>"
  }
}
```

</details>

### classification_inference_batches

Request/batch correlation, ordering, state and retry evidence.

**Decision** Keep. **Allocated** 13.68 MiB. **Estimated live rows** 37,602. **Redacted rows** 10 distinct examples from bounded probes.

**Schema and runtime** [0028_oracle_v2_inference_provenance.sql](../../Pelagia/storage/sql/migrations/0028_oracle_v2_inference_provenance.sql#L13) · [Read · completed_observation_ids](../../Pelagia/storage/preset_ml_evidence.py#L131) · [Write · reserve_observation](../../Pelagia/storage/preset_ml_evidence.py#L313)

**Primary key** `(id)`

**Referenced by** [`classification_inference_batch_items`](#classification_inference_batch_items).

<details>
<summary>PostgreSQL constraints</summary>

- `UNIQUE (inference_run_id, batch_index)`
- `UNIQUE (inference_run_id, request_id)`
- `CHECK ((batch_index >= 0))`
- `FOREIGN KEY (inference_run_id) REFERENCES classification_inference_runs(id) ON DELETE CASCADE`
- `PRIMARY KEY (id)`
- `FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE`
- `FOREIGN KEY (recipe_checkpoint_id, project_id) REFERENCES processing_recipe_checkpoints(id, project_id) ON DELETE RESTRICT`
- `CHECK ((status = ANY (ARRAY['reserved'::text, 'complete'::text, 'failed'::text])))`

</details>

| Column | Production type and default | Use and evidence | Decision | Production example |
| --- | --- | --- | --- | --- |
| `id` | `uuid` · required · `gen_random_uuid()` | Stable identity of this row, used for API references, relationships or idempotent writes. [read](../../Pelagia/storage/preset_ml_evidence.py#L131) · [write](../../Pelagia/storage/preset_ml_evidence.py#L563) | Keep | `<uuid 168>` |
| `project_id` | `uuid` · required | Project ownership and isolation. Preserve the scoped join and lifecycle fence even where project membership can be inferred. [read](../../Pelagia/storage/preset_ml_evidence.py#L131) · [write](../../Pelagia/storage/preset_ml_evidence.py#L313) | Keep | `<uuid 2>` |
| `inference_run_id` | `uuid` · required | Pinned inference execution and model/result contract binding. [read](../../Pelagia/storage/preset_ml_evidence.py#L285) · [write](../../Pelagia/storage/preset_ml_evidence.py#L313) | Keep | `<uuid 103>` |
| `request_id` | `text` · required | Correlates and deduplicates an incoming operation under its owning scope. [read](../../Pelagia/storage/preset_ml_evidence.py#L285) · [write](../../Pelagia/storage/preset_ml_evidence.py#L313) | Keep | `<uuid 169>` |
| `batch_index` | `integer` · required | Inference batch position for request correlation and deterministic traversal. [read](../../Pelagia/storage/preset_ml_evidence.py#L306) · [write](../../Pelagia/storage/preset_ml_evidence.py#L313) | Keep | `39` |
| `status` | `text` · required · `'reserved'::text` | Lifecycle state consulted by the module for eligibility, progress, history or display. [read](../../Pelagia/storage/recipe_stage_reuse.py#L309) · [write](../../Pelagia/storage/preset_ml_evidence.py#L563) | Keep | `complete` |
| `error_detail` | `text` · nullable | Detailed diagnostic for a failed unit, claim or inference batch. [write](../../Pelagia/storage/preset_ml_evidence.py#L563) | Keep | NULL in sample |
| `created_at` | `timestamp with time zone` · required · `now()` | Creation timestamp for ordering, provenance and record lifecycle. [read](../../Pelagia/storage/postgres.py#L7891) | Keep | `2026-12-17T<time>` |
| `completed_at` | `timestamp with time zone` · nullable | Time the work unit or record reached its completed state. [write](../../Pelagia/storage/preset_ml_evidence.py#L563) | Keep | `2026-12-17T<time>` |
| `recipe_checkpoint_id` | `uuid` · nullable | Checkpoint-level inference batching or input correlation. [read](../../Pelagia/storage/preset_ml_evidence.py#L131) · [write](../../Pelagia/storage/preset_ml_evidence.py#L313) | Keep | NULL in sample |

<details>
<summary>Redacted production row excerpt 1</summary>

```json
{
  "id": "<uuid 168>",
  "project_id": "<uuid 2>",
  "inference_run_id": "<uuid 103>",
  "request_id": "<uuid 169>"
}
```

</details>

### classification_inference_batch_items

Item-level input digest, target identity, result and completion ledger. Retain exact evidence binding, compact terminal detail.

**Decision** Compact. **Allocated** 4.53 GiB. **Estimated live rows** 9,443,838. **Redacted rows** 14 distinct examples from bounded probes.

**Schema and runtime** [0028_oracle_v2_inference_provenance.sql](../../Pelagia/storage/sql/migrations/0028_oracle_v2_inference_provenance.sql#L28) · [Read · _ml_evidence_readiness](../../Pelagia/storage/project_finalization.py#L79) · [Write · reserve_observation](../../Pelagia/storage/preset_ml_evidence.py#L321)

**Primary key** `(id)`

<details>
<summary>PostgreSQL constraints</summary>

- `UNIQUE (inference_run_id, refined_detection_id)`
- `UNIQUE (inference_run_id, item_id)`
- `FOREIGN KEY (batch_id) REFERENCES classification_inference_batches(id) ON DELETE CASCADE`
- `FOREIGN KEY (recipe_checkpoint_id, project_id) REFERENCES processing_recipe_checkpoints(id, project_id) ON DELETE RESTRICT`
- `FOREIGN KEY (inference_run_id) REFERENCES classification_inference_runs(id) ON DELETE CASCADE`
- `FOREIGN KEY (versioned_observation_id, project_id) REFERENCES versioned_refined_rois(id, project_id) ON DELETE RESTRICT`
- `CHECK (((refined_detection_id IS NULL) <> (versioned_observation_id IS NULL)))`
- `PRIMARY KEY (id)`
- `FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE`
- `FOREIGN KEY (refined_detection_id) REFERENCES detections_refined(id) ON DELETE CASCADE`
- `CHECK ((status = ANY (ARRAY['reserved'::text, 'succeeded'::text, 'failed'::text])))`

</details>

| Column | Production type and default | Use and evidence | Decision | Production example |
| --- | --- | --- | --- | --- |
| `id` | `uuid` · required · `gen_random_uuid()` | Stable identity of this row, used for API references, relationships or idempotent writes. [read](../../Pelagia/storage/refinement_generations.py#L984) | Keep | `<uuid 117>` |
| `project_id` | `uuid` · required | Project ownership and isolation. Preserve the scoped join and lifecycle fence even where project membership can be inferred. [read](../../Pelagia/storage/project_finalization.py#L79) · [write](../../Pelagia/storage/preset_ml_evidence.py#L321) | Keep | `<uuid 2>` |
| `inference_run_id` | `uuid` · required | Pinned inference execution and model/result contract binding. [read](../../Pelagia/storage/project_finalization.py#L79) · [write](../../Pelagia/storage/preset_ml_evidence.py#L321) | Keep | `<uuid 120>` |
| `batch_id` | `uuid` · required | Inference batch that owns the item and its retry/completion evidence. [read](../../Pelagia/storage/preset_ml_evidence.py#L131) · [write](../../Pelagia/storage/preset_ml_evidence.py#L644) | Keep | `<uuid 119>` |
| `refined_detection_id` | `uuid` · nullable | Legacy refined-detection identity. Keep while legacy evidence and annotation paths exist. [read](../../Pelagia/storage/postgres.py#L7891) · [write](../../Pelagia/storage/postgres.py#L7757) | Keep | NULL in sample |
| `item_id` | `text` · required | Dataset item or inference item identity, scoped by its parent workspace/batch. [read](../../Pelagia/storage/preset_ml_evidence.py#L285) · [write](../../Pelagia/storage/preset_ml_evidence.py#L644) | Keep | `<uuid 118>` |
| `input_sha256` | `text` · required | Integrity digest of input for equality and verification. [read](../../Pelagia/storage/preset_ml_evidence.py#L285) · [write](../../Pelagia/storage/preset_ml_evidence.py#L644) | Keep | `<hex 64 chars>` |
| `status` | `text` · required · `'reserved'::text` | Lifecycle state consulted by the module for eligibility, progress, history or display. [read](../../Pelagia/storage/project_finalization.py#L79) · [write](../../Pelagia/storage/preset_ml_evidence.py#L644) | Keep | `succeeded` |
| `detail` | `jsonb` · required · `'{}'::jsonb` | Workflow-specific item outcome or diagnostic beyond its typed status. [read](../../Pelagia/storage/postgres.py#L7891) · [write](../../Pelagia/storage/preset_ml_evidence.py#L536) | Keep | `{}` |
| `completed_at` | `timestamp with time zone` · nullable | Time the work unit or record reached its completed state. [read](../../Pelagia/storage/project_finalization.py#L79) · [write](../../Pelagia/storage/preset_ml_evidence.py#L536) | Keep | `2026-12-17T<time>` |
| `versioned_observation_id` | `uuid` · nullable | Stable canonical observation identity for scoped Review, evidence or annotations. [read](../../Pelagia/storage/project_finalization.py#L79) · [write](../../Pelagia/storage/preset_ml_evidence.py#L644) | Keep | `<uuid 122>` |
| `recipe_checkpoint_id` | `uuid` · nullable | Checkpoint-level inference batching or input correlation. [read](../../Pelagia/storage/preset_ml_evidence.py#L131) · [write](../../Pelagia/storage/preset_ml_evidence.py#L478) | Keep | `<uuid 121>` |

<details>
<summary>Redacted production row excerpt 1</summary>

```json
{
  "id": "<uuid 117>",
  "project_id": "<uuid 2>",
  "inference_run_id": "<uuid 120>",
  "batch_id": "<uuid 119>",
  "detail": {}
}
```

</details>

### preset_ml_handoffs

Producer/consumer binding, pinned target and coverage totals.

**Decision** Keep. **Allocated** 39.79 MiB. **Estimated live rows** 675. **Redacted rows** 7 distinct examples from bounded probes.

**Schema and runtime** [0072_preset_ml_handoffs.sql](../../Pelagia/storage/sql/migrations/0072_preset_ml_handoffs.sql#L3) · [Read · jobs](../../Pelagia/storage/preset_ml_status.py#L17) · [Write · open_handoff](../../Pelagia/storage/preset_ml_handoffs.py#L154)

**Primary key** `(id)`

**Referenced by** [`preset_ml_handoff_requests`](#preset_ml_handoff_requests), [`preset_ml_handoff_units`](#preset_ml_handoff_units).

<details>
<summary>PostgreSQL constraints</summary>

- `CHECK (((status = 'open'::text) = (producer_closed_at IS NULL)))`
- `CHECK (((status = 'complete'::text) = (completed_at IS NOT NULL)))`
- `CHECK ((completed_checkpoint_count <= checkpoint_count))`
- `CHECK ((completed_observation_count <= observation_count))`
- `CHECK ((checkpoint_count >= 0))`
- `CHECK ((completed_checkpoint_count >= 0))`
- `CHECK ((completed_observation_count >= 0))`
- `FOREIGN KEY (consumer_job_id, project_id) REFERENCES processing_jobs(id, project_id) ON DELETE RESTRICT`
- `CHECK ((expected_checkpoint_count >= 0))`
- `CHECK ((expected_observation_count >= 0))`
- `UNIQUE (id, project_id)`
- `FOREIGN KEY (inference_run_id, project_id) REFERENCES classification_inference_runs(id, project_id) ON DELETE RESTRICT`
- `CHECK ((observation_count >= 0))`
- `CHECK ((jsonb_typeof(pinned_target) = 'object'::text))`
- `PRIMARY KEY (id)`
- `FOREIGN KEY (producer_job_id, project_id) REFERENCES processing_jobs(id, project_id) ON DELETE RESTRICT`
- `FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE RESTRICT`
- `UNIQUE (project_id, producer_job_id, target_key)`
- `FOREIGN KEY (request_job_id, project_id) REFERENCES processing_jobs(id, project_id) ON DELETE RESTRICT`
- `CHECK ((status = ANY (ARRAY['open'::text, 'closed'::text, 'complete'::text, 'cancelled'::text])))`
- `CHECK ((target_key ~ '^[0-9a-f]{64}$'::text))`

</details>

| Column | Production type and default | Use and evidence | Decision | Production example |
| --- | --- | --- | --- | --- |
| `id` | `uuid` · required | Stable identity of this row, used for API references, relationships or idempotent writes. [read](../../Pelagia/storage/preset_ml_status.py#L17) · [write](../../Pelagia/storage/preset_ml_handoffs.py#L284) | Keep | `<uuid 466>` |
| `project_id` | `uuid` · required | Project ownership and isolation. Preserve the scoped join and lifecycle fence even where project membership can be inferred. [read](../../Pelagia/storage/preset_ml_status.py#L17) · [write](../../Pelagia/storage/preset_ml_handoffs.py#L284) | Keep | `<uuid 2>` |
| `producer_job_id` | `uuid` · required | Identifies the job that owns the reused source products. [read](../../Pelagia/storage/preset_ml_status.py#L17) · [write](../../Pelagia/storage/preset_ml_handoffs.py#L154) | Keep | `<uuid 469>` |
| `request_job_id` | `uuid` · required | Job representing a particular request, distinct from the shared producer or consumer. [read](../../Pelagia/storage/preset_ml_status.py#L17) · [write](../../Pelagia/storage/preset_ml_handoffs.py#L154) | Keep | `<uuid 467>` |
| `consumer_job_id` | `uuid` · nullable | Identifies the downstream execution consuming the products or handoff. [read](../../Pelagia/storage/preset_ml_status.py#L17) · [write](../../Pelagia/storage/preset_ml_handoffs.py#L183) | Keep | `<uuid 468>` |
| `target_key` | `text` · required | Lookup/deduplication key for target within the owning scope. [read](../../Pelagia/storage/preset_ml_handoffs.py#L128) · [write](../../Pelagia/storage/preset_ml_handoffs.py#L154) | Keep | `<hex 64 chars>` |
| `pinned_target` | `jsonb` · required | Freezes model artifact, inference contract and optional evidence for a producer/consumer handoff. [read](../../Pelagia/storage/preset_ml_status.py#L41) · [write](../../Pelagia/storage/preset_ml_handoffs.py#L154) | Keep | `{"settings":{"ml_evidence":"<object with 3 keys>","segmentation":"<object with 33 keys>","preprocessing":"<object with 11 keys>","roi_refinement":"<object with 33 keys>"},"model_ref":"<uuid 4>","crop_policy":"<text 25 chars>","recipe_hash":"<hex 64 chars>","preset_revision_id":"<uuid 197>","model_fingerprint_sha256":"<hex 64 chars>"}` |
| `status` | `text` · required · `'open'::text` | Lifecycle state consulted by the module for eligibility, progress, history or display. [read](../../Pelagia/storage/recipe_observation_projection.py#L458) · [write](../../Pelagia/storage/preset_ml_handoffs.py#L320) | Keep | `complete` |
| `checkpoint_count` | `bigint` · required · `0` | Checkpoint count for coverage, progress or reconciliation. The underlying rows remain the source where the count is derived. [write](../../Pelagia/storage/preset_ml_handoffs.py#L461) | Keep | `1013` |
| `observation_count` | `bigint` · required · `0` | Observation count for coverage, progress or reconciliation. The underlying rows remain the source where the count is derived. [read](../../Pelagia/storage/preset_ml_capacity.py#L23) · [write](../../Pelagia/storage/preset_ml_handoffs.py#L461) | Keep | `32443` |
| `completed_checkpoint_count` | `bigint` · required · `0` | Completed checkpoint count for coverage, progress or reconciliation. The underlying rows remain the source where the count is derived. | Keep | `1013` |
| `completed_observation_count` | `bigint` · required · `0` | Completed observation count for coverage, progress or reconciliation. The underlying rows remain the source where the count is derived. [read](../../Pelagia/storage/preset_ml_capacity.py#L23) | Keep | `32443` |
| `expected_checkpoint_count` | `bigint` · nullable | Expected checkpoint count for coverage, progress or reconciliation. The underlying rows remain the source where the count is derived. [write](../../Pelagia/storage/preset_ml_handoffs.py#L320) | Keep | `1013` |
| `expected_observation_count` | `bigint` · nullable | Expected observation count for coverage, progress or reconciliation. The underlying rows remain the source where the count is derived. [write](../../Pelagia/storage/preset_ml_handoffs.py#L320) | Keep | `32443` |
| `inference_run_id` | `uuid` · nullable | Pinned inference execution and model/result contract binding. [read](../../Pelagia/storage/recipe_observation_projection.py#L458) · [write](../../Pelagia/storage/preset_ml_handoffs.py#L400) | Keep | `<uuid 470>` |
| `producer_closed_at` | `timestamp with time zone` · nullable | Timestamp of producer closed for ordering, freshness or audit. [read](../../Pelagia/storage/recipe_observation_projection.py#L458) · [write](../../Pelagia/storage/preset_ml_handoffs.py#L320) | Keep | `2026-12-17T<time>` |
| `completed_at` | `timestamp with time zone` · nullable | Time the work unit or record reached its completed state. [write](../../Pelagia/storage/preset_ml_handoffs.py#L320) | Keep | `2026-12-18T<time>` |
| `created_at` | `timestamp with time zone` · required · `now()` | Creation timestamp for ordering, provenance and record lifecycle. [read](../../Pelagia/storage/preset_ml_status.py#L17) | Keep | `2026-12-17T<time>` |
| `updated_at` | `timestamp with time zone` · required · `now()` | Latest mutable state timestamp, used for freshness, version checks or listing. [write](../../Pelagia/storage/preset_ml_handoffs.py#L183) | Keep | `2026-12-18T<time>` |

<details>
<summary>Redacted production row excerpt 1</summary>

```json
{
  "id": "<uuid 466>",
  "project_id": "<uuid 2>",
  "producer_job_id": "<uuid 469>",
  "request_job_id": "<uuid 467>",
  "pinned_target": {
    "settings": "<object with 4 keys>",
    "model_ref": "<uuid 4>",
    "crop_policy": "<text 25 chars>",
    "recipe_hash": "<hex 64 chars>",
    "…": "<2 more keys>"
  }
}
```

</details>

### preset_ml_handoff_requests

Request provenance and cancellation linkage for reused ML handoffs.

**Decision** Keep. **Allocated** 1.79 MiB. **Estimated live rows** 675. **Redacted rows** 6 distinct examples from bounded probes.

**Schema and runtime** [0072_preset_ml_handoffs.sql](../../Pelagia/storage/sql/migrations/0072_preset_ml_handoffs.sql#L35) · [Read · jobs](../../Pelagia/storage/preset_ml_status.py#L17) · [Write · open_handoff](../../Pelagia/storage/preset_ml_handoffs.py#L113)

**Primary key** `(project_id, request_job_id)`

<details>
<summary>PostgreSQL constraints</summary>

- `FOREIGN KEY (handoff_id, project_id) REFERENCES preset_ml_handoffs(id, project_id) ON DELETE RESTRICT`
- `PRIMARY KEY (project_id, request_job_id)`
- `FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE RESTRICT`
- `FOREIGN KEY (request_job_id, project_id) REFERENCES processing_jobs(id, project_id) ON DELETE RESTRICT`
- `CHECK ((jsonb_typeof(request_provenance) = 'object'::text))`

</details>

| Column | Production type and default | Use and evidence | Decision | Production example |
| --- | --- | --- | --- | --- |
| `project_id` | `uuid` · required | Project ownership and isolation. Preserve the scoped join and lifecycle fence even where project membership can be inferred. [read](../../Pelagia/storage/preset_ml_status.py#L17) · [write](../../Pelagia/storage/preset_ml_handoffs.py#L113) | Keep | `<uuid 2>` |
| `handoff_id` | `uuid` · required | Binds a request or checkpoint unit to the shared ML handoff. [read](../../Pelagia/storage/preset_ml_status.py#L17) · [write](../../Pelagia/storage/preset_ml_handoffs.py#L146) | Keep | `<uuid 401>` |
| `request_job_id` | `uuid` · required | Job representing a particular request, distinct from the shared producer or consumer. [read](../../Pelagia/storage/preset_ml_status.py#L17) · [write](../../Pelagia/storage/preset_ml_handoffs.py#L113) | Keep | `<uuid 402>` |
| `request_provenance` | `jsonb` · required · `'{}'::jsonb` | Records independent request origin for shared handoffs and request-aware cancellation. [write](../../Pelagia/storage/preset_ml_handoffs.py#L146) | Keep | `{"settings":{"ml_evidence":"<object with 3 keys>","segmentation":"<object with 33 keys>","preprocessing":"<object with 11 keys>","roi_refinement":"<object with 33 keys>"},"model_ref":"<uuid 4>","crop_policy":"<text 25 chars>","recipe_hash":"<hex 64 chars>","preset_revision_id":"<uuid 197>","model_fingerprint_sha256":"<hex 64 chars>"}` |
| `cancelled_at` | `timestamp with time zone` · nullable | Timestamp of cancelled for ordering, freshness or audit. [read](../../Pelagia/storage/preset_ml_handoffs.py#L89) · [write](../../Pelagia/storage/preset_ml_handoffs.py#L113) | Keep | NULL in sample |
| `cancel_reason` | `text` · nullable | Records why this request or shared handoff child was cancelled. [write](../../Pelagia/storage/preset_ml_handoffs.py#L113) | Keep | NULL in sample |
| `created_at` | `timestamp with time zone` · required · `now()` | Creation timestamp for ordering, provenance and record lifecycle. | Keep | `2026-12-17T<time>` |

<details>
<summary>Redacted production row excerpt 1</summary>

```json
{
  "project_id": "<uuid 2>",
  "handoff_id": "<uuid 401>",
  "request_job_id": "<uuid 402>",
  "request_provenance": {
    "settings": "<object with 4 keys>",
    "model_ref": "<uuid 4>",
    "crop_policy": "<text 25 chars>",
    "recipe_hash": "<hex 64 chars>",
    "…": "<2 more keys>"
  }
}
```

</details>

### preset_ml_handoff_units

Checkpoint work units, claim state, outcome and coverage. Keep zero-output and retry proof.

**Decision** Compact. **Allocated** 593.74 MiB. **Estimated live rows** 634,398. **Redacted rows** 14 distinct examples from bounded probes.

**Schema and runtime** [0072_preset_ml_handoffs.sql](../../Pelagia/storage/sql/migrations/0072_preset_ml_handoffs.sql#L51) · [Read · assets](../../Pelagia/storage/preset_ml_status.py#L41) · [Write · _reopen_damaged_completion_in_transaction](../../Pelagia/storage/preset_ml_handoffs.py#L230)

**Primary key** `(id)`

<details>
<summary>PostgreSQL constraints</summary>

- `CHECK ((attempt_count >= 0))`
- `CHECK (((status = 'working'::text) = (lease_token IS NOT NULL)))`
- `CHECK (((status = 'complete'::text) = (completed_at IS NOT NULL)))`
- `FOREIGN KEY (checkpoint_id, project_id) REFERENCES processing_recipe_checkpoints(id, project_id) ON DELETE RESTRICT`
- `FOREIGN KEY (consumer_job_id, project_id) REFERENCES processing_jobs(id, project_id) ON DELETE RESTRICT`
- `FOREIGN KEY (generation_id, project_id) REFERENCES refinement_generations(id, project_id) ON DELETE RESTRICT`
- `FOREIGN KEY (handoff_id, project_id) REFERENCES preset_ml_handoffs(id, project_id) ON DELETE RESTRICT`
- `FOREIGN KEY (inference_run_id, project_id) REFERENCES classification_inference_runs(id, project_id) ON DELETE RESTRICT`
- `CHECK ((observation_count >= 0))`
- `PRIMARY KEY (id)`
- `FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE RESTRICT`
- `UNIQUE (project_id, handoff_id, checkpoint_id)`
- `CHECK ((status = ANY (ARRAY['pending'::text, 'working'::text, 'complete'::text])))`

</details>

| Column | Production type and default | Use and evidence | Decision | Production example |
| --- | --- | --- | --- | --- |
| `id` | `uuid` · required | Stable identity of this row, used for API references, relationships or idempotent writes. [read](../../Pelagia/storage/preset_ml_handoffs.py#L216) · [write](../../Pelagia/storage/preset_ml_handoffs.py#L566) | Keep | `<uuid 413>` |
| `project_id` | `uuid` · required | Project ownership and isolation. Preserve the scoped join and lifecycle fence even where project membership can be inferred. [read](../../Pelagia/storage/preset_ml_status.py#L41) · [write](../../Pelagia/storage/preset_ml_handoffs.py#L230) | Keep | `<uuid 2>` |
| `handoff_id` | `uuid` · required | Binds a request or checkpoint unit to the shared ML handoff. [read](../../Pelagia/storage/preset_ml_status.py#L41) · [write](../../Pelagia/storage/preset_ml_handoffs.py#L230) | Keep | `<uuid 414>` |
| `checkpoint_id` | `uuid` · required | Which immutable work-unit checkpoint owns the output or completion marker. [read](../../Pelagia/storage/project_finalization.py#L79) · [write](../../Pelagia/storage/preset_ml_handoffs.py#L440) | Keep | `<uuid 415>` |
| `generation_id` | `uuid` · required | Which immutable refinement generation produced or owns the record. [read](../../Pelagia/storage/preset_ml_status.py#L41) · [write](../../Pelagia/storage/preset_ml_handoffs.py#L440) | Keep | `<uuid 416>` |
| `observation_count` | `bigint` · required | Observation count for coverage, progress or reconciliation. The underlying rows remain the source where the count is derived. [read](../../Pelagia/storage/project_finalization.py#L79) · [write](../../Pelagia/storage/preset_ml_handoffs.py#L440) | Keep | `3` |
| `status` | `text` · required · `'pending'::text` | Lifecycle state consulted by the module for eligibility, progress, history or display. [read](../../Pelagia/storage/project_finalization.py#L79) · [write](../../Pelagia/storage/preset_ml_handoffs.py#L566) | Keep | `complete` |
| `consumer_job_id` | `uuid` · nullable | Identifies the downstream execution consuming the products or handoff. [read](../../Pelagia/storage/preset_ml_handoffs.py#L566) · [write](../../Pelagia/storage/preset_ml_handoffs.py#L230) | Keep | `<uuid 417>` |
| `lease_token` | `uuid` · nullable | Lease ownership fence. The current claimant needs this value to commit updates. [read](../../Pelagia/storage/preset_ml_handoffs.py#L566) · [write](../../Pelagia/storage/preset_ml_handoffs.py#L230) | Keep | NULL in sample |
| `attempt_count` | `integer` · required · `0` | Retry/lease attempt counter used for policy and diagnosis. [read](../../Pelagia/storage/preset_ml_handoffs.py#L566) · [write](../../Pelagia/storage/preset_ml_handoffs.py#L566) | Keep | `1` |
| `inference_run_id` | `uuid` · nullable | Pinned inference execution and model/result contract binding. [read](../../Pelagia/storage/project_finalization.py#L79) · [write](../../Pelagia/storage/preset_ml_handoffs.py#L230) | Keep | `<uuid 418>` |
| `error_detail` | `text` · nullable | Detailed diagnostic for a failed unit, claim or inference batch. [read](../../Pelagia/storage/preset_ml_handoffs.py#L566) · [write](../../Pelagia/storage/preset_ml_handoffs.py#L230) | Keep | NULL in sample |
| `leased_at` | `timestamp with time zone` · nullable | Timestamp of leased for ordering, freshness or audit. [read](../../Pelagia/storage/preset_ml_handoffs.py#L566) · [write](../../Pelagia/storage/preset_ml_handoffs.py#L230) | Keep | `2026-12-17T<time>` |
| `completed_at` | `timestamp with time zone` · nullable | Time the work unit or record reached its completed state. [read](../../Pelagia/storage/dashboard.py#L204) · [write](../../Pelagia/storage/preset_ml_handoffs.py#L230) | Keep | `2026-12-17T<time>` |
| `created_at` | `timestamp with time zone` · required · `now()` | Creation timestamp for ordering, provenance and record lifecycle. [read](../../Pelagia/storage/preset_ml_handoffs.py#L566) · [write](../../Pelagia/storage/preset_ml_handoffs.py#L566) | Keep | `2026-12-17T<time>` |
| `updated_at` | `timestamp with time zone` · required · `now()` | Latest mutable state timestamp, used for freshness, version checks or listing. [read](../../Pelagia/storage/preset_ml_handoffs.py#L566) · [write](../../Pelagia/storage/preset_ml_handoffs.py#L230) | Keep | `2026-12-17T<time>` |
| `claim_group_id` | `uuid` · nullable | Groups checkpoint units into the inference claim needed to bind resumable results. [read](../../Pelagia/storage/project_finalization.py#L79) · [write](../../Pelagia/storage/preset_ml_handoffs.py#L566) | Keep | `<uuid 425>` |

<details>
<summary>Redacted production row excerpt 1</summary>

```json
{
  "id": "<uuid 413>",
  "project_id": "<uuid 2>",
  "handoff_id": "<uuid 414>",
  "checkpoint_id": "<uuid 415>"
}
```

</details>

### preset_ml_result_chunks

Compressed typed Oracle result payloads used to restore full evidence in portable snapshots. Move only with verified durable references.

**Decision** Tier. **Allocated** 83.93 GiB. **Estimated live rows** 787,276. **Redacted rows** 14 distinct examples from bounded probes.

**Schema and runtime** [0082_preset_ml_claim_results.sql](../../Pelagia/storage/sql/migrations/0082_preset_ml_claim_results.sql#L4) · [Read · restore_raw_results](../../Pelagia/storage/preset_ml_result_spool.py#L320) · [claim result publication](../../Pelagia/storage/preset_ml_evidence.py#L1069)

**Primary key** `(id)`

<details>
<summary>PostgreSQL constraints</summary>

- `PRIMARY KEY (id)`
- `FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE`
- `CHECK ((raw_bytes > 0))`

</details>

| Column | Production type and default | Use and evidence | Decision | Production example |
| --- | --- | --- | --- | --- |
| `id` | `uuid` · required | Stable identity of this row, used for API references, relationships or idempotent writes. [read](../../Pelagia/storage/preset_ml_result_spool.py#L320) | Keep | `<uuid 526>` |
| `project_id` | `uuid` · required | Project ownership and isolation. Preserve the scoped join and lifecycle fence even where project membership can be inferred. [read](../../Pelagia/storage/preset_ml_result_spool.py#L320) | Keep | `<uuid 2>` |
| `inference_run_id` | `uuid` · required | Pinned inference execution and model/result contract binding. [read](../../Pelagia/storage/preset_ml_result_spool.py#L320) | Keep | `<uuid 528>` |
| `claim_id` | `uuid` · required | Lease claim whose result chunk is needed for exact evidence hydration. [read](../../Pelagia/storage/preset_ml_result_spool.py#L320) | Keep | `<uuid 527>` |
| `raw_bytes` | `integer` · required | Uncompressed length supplied to the bounded decoder. [read](../../Pelagia/storage/preset_ml_result_spool.py#L320) | Keep | `1584572` |
| `payload_zstd` | `bytea` · required | Compressed full claim-backed result rows. Review can show projections and hydrate deep/export evidence from the chunk. [read](../../Pelagia/storage/preset_ml_result_spool.py#L320) | Tier candidate | `<binary; 628200 stored B>` |

<details>
<summary>Redacted production row excerpt 1</summary>

```json
{
  "id": "<uuid 526>",
  "project_id": "<uuid 2>",
  "inference_run_id": "<uuid 528>",
  "claim_id": "<uuid 527>"
}
```

</details>

### preset_ml_historical_result_archives

One compressed historical evidence packet containing exact JSON values for a batch without a claim.

**Decision** Tier. **Allocated** 71.62 GiB. **Estimated live rows** 17,439. **Redacted rows** 10 distinct examples from bounded probes.

**Schema and runtime** [0087_historical_ml_evidence_archives.sql](../../Pelagia/storage/sql/migrations/0087_historical_ml_evidence_archives.sql#L6) · [Read · restore_raw_results](../../Pelagia/storage/preset_ml_result_spool.py#L332) · [Write · compact_batch](../../Pelagia/storage/project_evidence_compaction.py#L149)

**Primary key** `(id)`

**Referenced by** [`preset_ml_historical_result_archive_members`](#preset_ml_historical_result_archive_members).

<details>
<summary>PostgreSQL constraints</summary>

- `CHECK ((format = 'historical-json-v1'::text))`
- `PRIMARY KEY (id)`
- `FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE`
- `CHECK ((raw_bytes > 0))`

</details>

| Column | Production type and default | Use and evidence | Decision | Production example |
| --- | --- | --- | --- | --- |
| `id` | `uuid` · required | Stable identity of this row, used for API references, relationships or idempotent writes. [read](../../Pelagia/storage/preset_ml_result_spool.py#L332) · [write](../../Pelagia/storage/project_evidence_compaction.py#L149) | Keep | `<uuid 516>` |
| `project_id` | `uuid` · required | Project ownership and isolation. Preserve the scoped join and lifecycle fence even where project membership can be inferred. [read](../../Pelagia/storage/preset_ml_result_spool.py#L332) · [write](../../Pelagia/storage/project_evidence_compaction.py#L149) | Keep | `<uuid 2>` |
| `raw_bytes` | `integer` · required | Uncompressed length used by the result unpacker. [read](../../Pelagia/storage/preset_ml_result_spool.py#L332) · [write](../../Pelagia/storage/project_evidence_compaction.py#L149) | Keep | `19924282` |
| `payload_zstd` | `bytea` · required | Losslessly compressed historical JSON documents. Keep reconstructible exact values and verification before moving the bytes. [read](../../Pelagia/storage/preset_ml_result_spool.py#L332) · [write](../../Pelagia/storage/project_evidence_compaction.py#L149) | Tier candidate | `<binary; 2273042 stored B>` |
| `format` | `text` · required | Versioned on-disk or interchange representation needed for decoding. [write](../../Pelagia/storage/project_evidence_compaction.py#L149) | Keep | `historical-json-v1` |
| `created_at` | `timestamp with time zone` · required · `now()` | Creation timestamp for ordering, provenance and record lifecycle. | Keep | `2026-12-19T<time>` |

<details>
<summary>Redacted production row excerpt 1</summary>

```json
{
  "id": "<uuid 516>",
  "project_id": "<uuid 2>",
  "raw_bytes": 19924282,
  "payload_zstd": "<binary; 2273042 stored B>"
}
```

</details>

### preset_ml_historical_result_archive_members

One binding of an evidence row to its position in a historical result archive.

**Decision** Keep. **Allocated** 2.33 GiB. **Estimated live rows** 8,159,590. **Redacted rows** 14 distinct examples from bounded probes.

**Schema and runtime** [0087_historical_ml_evidence_archives.sql](../../Pelagia/storage/sql/migrations/0087_historical_ml_evidence_archives.sql#L18) · [Read · compact_batch](../../Pelagia/storage/project_evidence_compaction.py#L163) · [COPY members](../../Pelagia/storage/project_evidence_compaction.py#L153)

**Primary key** `(archive_id, evidence_id)`

<details>
<summary>PostgreSQL constraints</summary>

- `UNIQUE (project_id, evidence_id)`
- `FOREIGN KEY (evidence_id, project_id) REFERENCES classification_evidence(id, project_id) ON DELETE CASCADE`
- `UNIQUE (archive_id, row_index)`
- `FOREIGN KEY (archive_id) REFERENCES preset_ml_historical_result_archives(id) ON DELETE CASCADE`
- `PRIMARY KEY (archive_id, evidence_id)`
- `FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE`
- `CHECK ((row_index >= 0))`

</details>

| Column | Production type and default | Use and evidence | Decision | Production example |
| --- | --- | --- | --- | --- |
| `archive_id` | `uuid` · required | Identity or link for archive within this record’s owning contract. [read](../../Pelagia/storage/project_evidence_compaction.py#L163) | Keep | `<uuid 499>` |
| `project_id` | `uuid` · required | Project ownership and isolation. Preserve the scoped join and lifecycle fence even where project membership can be inferred. [read](../../Pelagia/storage/project_evidence_compaction.py#L163) | Keep | `<uuid 2>` |
| `evidence_id` | `uuid` · required | Identity or link for evidence within this record’s owning contract. [read](../../Pelagia/storage/project_evidence_compaction.py#L163) | Keep | `<uuid 500>` |
| `row_index` | `integer` · required | Ordinal into the compressed archive, unique within it. [read](../../Pelagia/storage/project_evidence_compaction.py#L163) | Keep | `59` |

<details>
<summary>Redacted production row excerpt 1</summary>

```json
{
  "archive_id": "<uuid 499>",
  "project_id": "<uuid 2>",
  "evidence_id": "<uuid 500>",
  "row_index": 59
}
```

</details>

## Human review, scientific selection, and release detail

### roi_label_annotations

Human label assertions and revision lineage, with optional model suggestion provenance.

**Decision** Keep. **Allocated** 56.00 KiB. **Estimated live rows** 0. **Redacted rows** 0 distinct examples from bounded probes.

**Schema and runtime** [0005_roi_curation.sql](../../Pelagia/storage/sql/migrations/0005_roi_curation.sql#L105) · [Read · list_for_observation](../../Pelagia/storage/observation_annotations.py#L45) · [Write · _assign](../../Pelagia/storage/observation_annotations.py#L141)

**Primary key** `(id)`

**Referenced by** [`roi_annotation_reviews`](#roi_annotation_reviews), [`roi_label_annotations`](#roi_label_annotations), [`scientific_selection_observations`](#scientific_selection_observations).

<details>
<summary>PostgreSQL constraints</summary>

- `FOREIGN KEY (actor_user_id) REFERENCES users(id) ON DELETE SET NULL`
- `UNIQUE (id, project_id)`
- `FOREIGN KEY (label_id) REFERENCES classification_labels(id) ON DELETE RESTRICT`
- `CHECK (((label_snapshot IS NULL) OR (jsonb_typeof(label_snapshot) = 'object'::text)))`
- `CHECK ((num_nonnulls(refined_detection_id, versioned_observation_id) = 1))`
- `FOREIGN KEY (parent_annotation_id) REFERENCES roi_label_annotations(id) ON DELETE RESTRICT`
- `PRIMARY KEY (id)`
- `FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE`
- `FOREIGN KEY (refined_detection_id) REFERENCES detections_refined(id) ON DELETE CASCADE`
- `CHECK ((status = ANY (ARRAY['accepted'::text, 'ambiguous'::text, 'deprecated'::text])))`
- `FOREIGN KEY (suggested_by_evidence_id) REFERENCES classification_evidence(id) ON DELETE SET NULL`
- `FOREIGN KEY (versioned_observation_id, project_id) REFERENCES versioned_refined_rois(id, project_id) ON DELETE RESTRICT`

</details>

| Column | Production type and default | Use and evidence | Decision | Illustrative value |
| --- | --- | --- | --- | --- |
| `id` | `uuid` · required · `gen_random_uuid()` | Stable identity of this row, used for API references, relationships or idempotent writes. [read](../../Pelagia/storage/observation_annotations.py#L45) · [write](../../Pelagia/storage/observation_annotations.py#L141) | Keep | `<UUID>` |
| `project_id` | `uuid` · required | Project ownership and isolation. Preserve the scoped join and lifecycle fence even where project membership can be inferred. [read](../../Pelagia/storage/observation_annotations.py#L45) · [write](../../Pelagia/storage/observation_annotations.py#L146) | Keep | `<UUID>` |
| `refined_detection_id` | `uuid` · nullable | Legacy refined-detection identity. Keep while legacy evidence and annotation paths exist. [read](../../Pelagia/services/registry_generation.py#L131) · [write](../../Pelagia/storage/postgres.py#L7289) | Keep | `<UUID>` |
| `label_id` | `uuid` · required | Classification/curation label identity used by Review, Registry or interchange. [read](../../Pelagia/storage/scientific_selections.py#L397) · [write](../../Pelagia/storage/observation_annotations.py#L146) | Keep | `<UUID>` |
| `actor_user_id` | `uuid` · nullable | Stable asserting or review actor. Retain attribution alongside the record. [read](../../Pelagia/storage/scientific_selections.py#L397) · [write](../../Pelagia/storage/observation_annotations.py#L146) | Keep | `<UUID>` |
| `actor_username` | `text` · required | Historical actor identity shown with the recorded assertion. [read](../../Pelagia/storage/scientific_selections.py#L397) · [write](../../Pelagia/storage/observation_annotations.py#L146) | Keep | `example-user` |
| `method` | `text` · required · `'human'::text` | Producer method or algorithm used to interpret the scientific output or human assertion. [read](../../Pelagia/storage/scientific_selections.py#L397) · [write](../../Pelagia/services/roi_interchange.py#L613) | Keep | `human` |
| `status` | `text` · required · `'accepted'::text` | Lifecycle state consulted by the module for eligibility, progress, history or display. [read](../../Pelagia/storage/scientific_selections.py#L397) · [write](../../Pelagia/services/roi_interchange.py#L613) | Keep | `accepted` |
| `is_current` | `boolean` · required · `true` | Current-row marker allowing historical rows to remain queryable. [read](../../Pelagia/services/registry_generation.py#L131) · [write](../../Pelagia/storage/observation_annotations.py#L141) | Keep | `true` |
| `parent_annotation_id` | `uuid` · nullable | Previous annotation assertion in version history. [read](../../Pelagia/storage/scientific_selections.py#L397) · [write](../../Pelagia/storage/observation_annotations.py#L146) | Keep | `<UUID>` |
| `suggested_by_evidence_id` | `uuid` · nullable | Identity or link for suggested by evidence within this record’s owning contract. [write](../../Pelagia/storage/postgres.py#L7289) | Keep | `<UUID>` |
| `notes` | `text` · nullable | Operator or curator commentary preserved with the associated revision or decision. [read](../../Pelagia/storage/scientific_selections.py#L397) · [write](../../Pelagia/storage/observation_annotations.py#L146) | Keep | `<text>` |
| `metadata` | `jsonb` · required · `'{}'::jsonb` | Extensible attributes interpreted by the owning code and archive/export paths. Inspect per-table sample keys before promoting or retiring any key. [write](../../Pelagia/services/roi_interchange.py#L613) | Keep | `{}` |
| `created_at` | `timestamp with time zone` · required · `now()` | Creation timestamp for ordering, provenance and record lifecycle. [read](../../Pelagia/storage/observation_annotations.py#L45) · [write](../../Pelagia/services/roi_interchange.py#L613) | Keep | `2026-01-01T12:00:00Z` |
| `versioned_observation_id` | `uuid` · nullable | Stable canonical observation identity for scoped Review, evidence or annotations. [read](../../Pelagia/storage/observation_annotations.py#L45) · [write](../../Pelagia/storage/observation_annotations.py#L146) | Keep | `<UUID>` |
| `label_snapshot` | `jsonb` · nullable | Frozen label values for reproducible historical reads. [read](../../Pelagia/storage/scientific_selections.py#L397) | Keep historical | `{"label_id":"<label UUID>","name":"example label"}` |

The bounded live probe returned zero rows. The examples describe the column types or likely contract shapes.

### roi_annotation_reviews

Review decisions and notes tied to annotation identities.

**Decision** Keep. **Allocated** 24.00 KiB. **Estimated live rows** 0. **Redacted rows** 0 distinct examples from bounded probes.

**Schema and runtime** [0005_roi_curation.sql](../../Pelagia/storage/sql/migrations/0005_roi_curation.sql#L128) · [Read · _selection_sql](../../Pelagia/services/registry_generation.py#L131) · [Write · review_curation_annotations](../../Pelagia/storage/postgres.py#L7337)

**Primary key** `(id)`

<details>
<summary>PostgreSQL constraints</summary>

- `FOREIGN KEY (annotation_id) REFERENCES roi_label_annotations(id) ON DELETE CASCADE`
- `CHECK ((decision = ANY (ARRAY['verified'::text, 'rejected'::text, 'needs_review'::text])))`
- `PRIMARY KEY (id)`
- `FOREIGN KEY (reviewer_user_id) REFERENCES users(id) ON DELETE SET NULL`

</details>

| Column | Production type and default | Use and evidence | Decision | Illustrative value |
| --- | --- | --- | --- | --- |
| `id` | `uuid` · required · `gen_random_uuid()` | Stable identity of this row, used for API references, relationships or idempotent writes. [read](../../Pelagia/services/registry_generation.py#L131) | Keep | `<UUID>` |
| `annotation_id` | `uuid` · required | Stable annotation identity or link to the exact reviewed/frozen assertion. [read](../../Pelagia/services/registry_generation.py#L131) · [write](../../Pelagia/storage/postgres.py#L7337) | Keep | `<UUID>` |
| `reviewer_user_id` | `uuid` · nullable | Identity or link for reviewer user within this record’s owning contract. [write](../../Pelagia/storage/postgres.py#L7337) | Keep | `<UUID>` |
| `reviewer_username` | `text` · required | Historical reviewer actor label attached to the recorded curation decision. [write](../../Pelagia/storage/postgres.py#L7337) | Keep | `example-user` |
| `decision` | `text` · required | Human review outcome attached to the exact annotation/assertion revision. [write](../../Pelagia/storage/postgres.py#L7337) | Keep | `verified` |
| `notes` | `text` · nullable | Operator or curator commentary preserved with the associated revision or decision. [write](../../Pelagia/storage/postgres.py#L7337) | Keep | `<text>` |
| `metadata` | `jsonb` · required · `'{}'::jsonb` | Extensible attributes interpreted by the owning code and archive/export paths. Inspect per-table sample keys before promoting or retiring any key. | Keep | `{}` |
| `created_at` | `timestamp with time zone` · required · `now()` | Creation timestamp for ordering, provenance and record lifecycle. [read](../../Pelagia/services/registry_generation.py#L131) | Keep | `2026-01-01T12:00:00Z` |

The bounded live probe returned zero rows. The examples describe the column types or likely contract shapes.

### observation_review_assertions

Observation review history and current assertion.

**Decision** Keep. **Allocated** 32.00 KiB. **Estimated live rows** 0. **Redacted rows** 0 distinct examples from bounded probes.

**Schema and runtime** [0062_review_vocabulary_and_selection_operations.sql](../../Pelagia/storage/sql/migrations/0062_review_vocabulary_and_selection_operations.sql#L68) · [Read · get](../../Pelagia/storage/observation_reviews.py#L24) · [Write · _assign](../../Pelagia/storage/observation_reviews.py#L102)

**Primary key** `(id)`

**Referenced by** [`observation_review_assertions`](#observation_review_assertions).

<details>
<summary>PostgreSQL constraints</summary>

- `FOREIGN KEY (actor_user_id) REFERENCES users(id) ON DELETE RESTRICT`
- `UNIQUE (id, project_id)`
- `FOREIGN KEY (parent_review_id) REFERENCES observation_review_assertions(id) ON DELETE RESTRICT`
- `PRIMARY KEY (id)`
- `FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE RESTRICT`
- `CHECK ((status = ANY (ARRAY['verified'::text, 'rejected'::text, 'needs_review'::text])))`
- `FOREIGN KEY (versioned_observation_id, project_id) REFERENCES versioned_refined_rois(id, project_id) ON DELETE RESTRICT`

</details>

| Column | Production type and default | Use and evidence | Decision | Illustrative value |
| --- | --- | --- | --- | --- |
| `id` | `uuid` · required · `gen_random_uuid()` | Stable identity of this row, used for API references, relationships or idempotent writes. [read](../../Pelagia/storage/scientific_selections.py#L61) · [write](../../Pelagia/storage/observation_reviews.py#L102) | Keep | `<UUID>` |
| `project_id` | `uuid` · required | Project ownership and isolation. Preserve the scoped join and lifecycle fence even where project membership can be inferred. [read](../../Pelagia/storage/scientific_selections.py#L61) · [write](../../Pelagia/storage/observation_reviews.py#L106) | Keep | `<UUID>` |
| `versioned_observation_id` | `uuid` · required | Stable canonical observation identity for scoped Review, evidence or annotations. [read](../../Pelagia/storage/scientific_selections.py#L61) · [write](../../Pelagia/storage/observation_reviews.py#L106) | Keep | `<UUID>` |
| `actor_user_id` | `uuid` · nullable | Stable asserting or review actor. Retain attribution alongside the record. [read](../../Pelagia/storage/scientific_selections.py#L397) · [write](../../Pelagia/storage/observation_reviews.py#L106) | Keep | `<UUID>` |
| `actor_username` | `text` · required | Historical actor identity shown with the recorded assertion. [read](../../Pelagia/storage/scientific_selections.py#L397) · [write](../../Pelagia/storage/observation_reviews.py#L106) | Keep | `example-user` |
| `status` | `text` · required | Lifecycle state consulted by the module for eligibility, progress, history or display. [read](../../Pelagia/storage/scientific_selections.py#L397) · [write](../../Pelagia/storage/observation_reviews.py#L106) | Keep | `verified` |
| `parent_review_id` | `uuid` · nullable | Identity or link for parent review within this record’s owning contract. [read](../../Pelagia/storage/scientific_selections.py#L397) · [write](../../Pelagia/storage/observation_reviews.py#L106) | Keep | `<UUID>` |
| `is_current` | `boolean` · required · `true` | Current-row marker allowing historical rows to remain queryable. [read](../../Pelagia/storage/scientific_selections.py#L397) · [write](../../Pelagia/storage/observation_reviews.py#L102) | Keep | `true` |
| `created_at` | `timestamp with time zone` · required · `now()` | Creation timestamp for ordering, provenance and record lifecycle. [read](../../Pelagia/storage/scientific_selections.py#L61) · [write](../../Pelagia/services/roi_interchange.py#L631) | Keep | `2026-01-01T12:00:00Z` |

The bounded live probe returned zero rows. The examples describe the column types or likely contract shapes.

### observation_tag_assertions

Observation tag history, current state and operation attribution.

**Decision** Keep. **Allocated** 40.00 KiB. **Estimated live rows** 0. **Redacted rows** 0 distinct examples from bounded probes.

**Schema and runtime** [0062_review_vocabulary_and_selection_operations.sql](../../Pelagia/storage/sql/migrations/0062_review_vocabulary_and_selection_operations.sql#L43) · [Read · _freeze_history_in_cursor](../../Pelagia/storage/scientific_selections.py#L61) · [Write · _restore_extension_assertions](../../Pelagia/services/roi_interchange.py#L691)

**Primary key** `(id)`

**Referenced by** [`observation_tag_assertions`](#observation_tag_assertions).

<details>
<summary>PostgreSQL constraints</summary>

- `FOREIGN KEY (actor_user_id) REFERENCES users(id) ON DELETE RESTRICT`
- `FOREIGN KEY (concept_id, project_id) REFERENCES vocabulary_concepts(id, project_id) ON DELETE RESTRICT`
- `UNIQUE (id, project_id)`
- `FOREIGN KEY (parent_assertion_id) REFERENCES observation_tag_assertions(id) ON DELETE RESTRICT`
- `PRIMARY KEY (id)`
- `FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE RESTRICT`
- `FOREIGN KEY (versioned_observation_id, project_id) REFERENCES versioned_refined_rois(id, project_id) ON DELETE RESTRICT`

</details>

| Column | Production type and default | Use and evidence | Decision | Illustrative value |
| --- | --- | --- | --- | --- |
| `id` | `uuid` · required · `gen_random_uuid()` | Stable identity of this row, used for API references, relationships or idempotent writes. [read](../../Pelagia/storage/scientific_selections.py#L61) · [write](../../Pelagia/services/roi_interchange.py#L691) | Keep | `<UUID>` |
| `project_id` | `uuid` · required | Project ownership and isolation. Preserve the scoped join and lifecycle fence even where project membership can be inferred. [read](../../Pelagia/storage/scientific_selections.py#L61) · [write](../../Pelagia/storage/review_vocabularies.py#L873) | Keep | `<UUID>` |
| `versioned_observation_id` | `uuid` · required | Stable canonical observation identity for scoped Review, evidence or annotations. [read](../../Pelagia/storage/scientific_selections.py#L61) · [write](../../Pelagia/storage/review_vocabularies.py#L873) | Keep | `<UUID>` |
| `concept_id` | `uuid` · required | Scientific taxonomy or descriptor concept referenced by the record. [read](../../Pelagia/storage/scientific_selections.py#L61) · [write](../../Pelagia/storage/review_vocabularies.py#L873) | Keep | `<UUID>` |
| `actor_user_id` | `uuid` · nullable | Stable asserting or review actor. Retain attribution alongside the record. [read](../../Pelagia/storage/scientific_selections.py#L397) · [write](../../Pelagia/services/roi_interchange.py#L691) | Keep | `<UUID>` |
| `actor_username` | `text` · required | Historical actor identity shown with the recorded assertion. [read](../../Pelagia/storage/scientific_selections.py#L397) · [write](../../Pelagia/services/roi_interchange.py#L691) | Keep | `example-user` |
| `parent_assertion_id` | `uuid` · nullable | Identity or link for parent assertion within this record’s owning contract. [read](../../Pelagia/storage/scientific_selections.py#L397) · [write](../../Pelagia/services/roi_interchange.py#L691) | Keep | `<UUID>` |
| `operation_id` | `uuid` · nullable | Binds the outcome/tag assertion to the auditable selection or lifecycle operation. [read](../../Pelagia/storage/scientific_selections.py#L397) · [write](../../Pelagia/storage/review_vocabularies.py#L894) | Keep | `<UUID>` |
| `is_current` | `boolean` · required · `true` | Current-row marker allowing historical rows to remain queryable. [read](../../Pelagia/storage/scientific_selections.py#L397) · [write](../../Pelagia/storage/review_vocabularies.py#L873) | Keep | `true` |
| `created_at` | `timestamp with time zone` · required · `now()` | Creation timestamp for ordering, provenance and record lifecycle. [read](../../Pelagia/storage/scientific_selections.py#L61) · [write](../../Pelagia/services/roi_interchange.py#L691) | Keep | `2026-01-01T12:00:00Z` |

The bounded live probe returned zero rows. The examples describe the column types or likely contract shapes.

### review_collections

Named Review collections and membership revision.

**Decision** Keep. **Allocated** 80.00 KiB. **Estimated live rows** 12. **Redacted rows** 6 distinct examples from bounded probes.

**Schema and runtime** [0065_review_collections.sql](../../Pelagia/storage/sql/migrations/0065_review_collections.sql#L3) · [Read · _catalog_select](../../Pelagia/storage/review_collections.py#L26) · [Write · create_imported_in_cursor](../../Pelagia/storage/review_collections.py#L21)

**Primary key** `(id)`

**Referenced by** [`review_collection_members`](#review_collection_members), [`roi_interchange_imports`](#roi_interchange_imports).

<details>
<summary>PostgreSQL constraints</summary>

- `FOREIGN KEY (created_by_user_id) REFERENCES users(id) ON DELETE RESTRICT`
- `UNIQUE (id, project_id)`
- `CHECK (((length(btrim(name)) >= 1) AND (length(btrim(name)) <= 160)))`
- `PRIMARY KEY (id)`
- `FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE RESTRICT`

</details>

| Column | Production type and default | Use and evidence | Decision | Production example |
| --- | --- | --- | --- | --- |
| `id` | `uuid` · required · `gen_random_uuid()` | Stable identity of this row, used for API references, relationships or idempotent writes. [read](../../Pelagia/storage/review_collections.py#L26) · [write](../../Pelagia/storage/review_collections.py#L99) | Keep | `<uuid 997>` |
| `project_id` | `uuid` · required | Project ownership and isolation. Preserve the scoped join and lifecycle fence even where project membership can be inferred. [read](../../Pelagia/storage/review_collections.py#L26) · [write](../../Pelagia/storage/review_collections.py#L21) | Keep | `<uuid 337>` |
| `name` | `text` · required | Human-readable or contract-local name used for selection, display and export. [read](../../Pelagia/storage/review_collections.py#L26) · [write](../../Pelagia/storage/review_collections.py#L21) | Keep | `<text 26 chars>` |
| `created_by_user_id` | `uuid` · nullable | Stable creation actor, where known, for audit and authorization history. [write](../../Pelagia/storage/review_collections.py#L21) | Keep | NULL in sample |
| `created_by_username` | `text` · required | Human-readable creation actor at write time, retained for historical interpretation. [write](../../Pelagia/storage/review_collections.py#L21) | Keep | `<text 23 chars>` |
| `created_at` | `timestamp with time zone` · required · `now()` | Creation timestamp for ordering, provenance and record lifecycle. | Keep | `2026-12-08T<time>` |
| `roi_member_count` | `bigint` · required · `0` | Roi member count for coverage, progress or reconciliation. The underlying rows remain the source where the count is derived. [read](../../Pelagia/storage/review_collections.py#L26) | Keep | `0` |
| `membership_revision` | `bigint` · required · `0` | Version of the Review collection membership used as a consistency boundary. [read](../../Pelagia/storage/review_collections.py#L26) | Keep | `0` |

<details>
<summary>Redacted production row excerpt 1</summary>

```json
{
  "id": "<uuid 997>",
  "project_id": "<uuid 337>",
  "name": "<text 26 chars>",
  "created_by_user_id": null
}
```

</details>

### review_collection_members

Observation membership and ordering.

**Decision** Keep. **Allocated** 32.00 KiB. **Estimated live rows** 0. **Redacted rows** 0 distinct examples from bounded probes.

**Schema and runtime** [0065_review_collections.sql](../../Pelagia/storage/sql/migrations/0065_review_collections.sql#L21) · [Read · change_observation_collection](../../Pelagia/api/routes/v2_collections.py#L97) · [Write · delete](../../Pelagia/storage/review_collections.py#L149)

**Primary key** `(collection_id, versioned_observation_id)`

<details>
<summary>PostgreSQL constraints</summary>

- `FOREIGN KEY (added_by_user_id) REFERENCES users(id) ON DELETE RESTRICT`
- `UNIQUE (collection_id, "position")`
- `FOREIGN KEY (collection_id, project_id) REFERENCES review_collections(id, project_id) ON DELETE RESTRICT`
- `PRIMARY KEY (collection_id, versioned_observation_id)`
- `FOREIGN KEY (versioned_observation_id, project_id) REFERENCES versioned_refined_rois(id, project_id) ON DELETE RESTRICT`

</details>

| Column | Production type and default | Use and evidence | Decision | Illustrative value |
| --- | --- | --- | --- | --- |
| `collection_id` | `uuid` · required | Binds membership or import to the named Review collection. [read](../../Pelagia/storage/review_collections.py#L271) · [write](../../Pelagia/storage/review_collections.py#L149) | Keep | `<UUID>` |
| `project_id` | `uuid` · required | Project ownership and isolation. Preserve the scoped join and lifecycle fence even where project membership can be inferred. [read](../../Pelagia/storage/review_collections.py#L271) · [write](../../Pelagia/storage/review_collections.py#L149) | Keep | `<UUID>` |
| `versioned_observation_id` | `uuid` · required | Stable canonical observation identity for scoped Review, evidence or annotations. [read](../../Pelagia/storage/review_collections.py#L271) · [write](../../Pelagia/storage/review_collections.py#L191) | Keep | `<UUID>` |
| `position` | `bigint` · required | Stable ordered position for pagination, replay or exported membership. [write](../../Pelagia/storage/review_collections.py#L191) | Keep | `1` |
| `added_by_user_id` | `uuid` · nullable | Identity or link for added by user within this record’s owning contract. [write](../../Pelagia/storage/review_collections.py#L191) | Keep | `<UUID>` |
| `added_by_username` | `text` · required | Text snapshot of the actor who added collection membership. [write](../../Pelagia/storage/review_collections.py#L191) | Keep | `example-user` |
| `added_at` | `timestamp with time zone` · required · `now()` | Timestamp of added for ordering, freshness or audit. | Keep | `2026-01-01T12:00:00Z` |

The bounded live probe returned zero rows. The examples describe the column types or likely contract shapes.

### project_vocabulary_revisions

Versioned scientific vocabulary manifest and publication state.

**Decision** Keep. **Allocated** 40.00 KiB. **Estimated live rows** 0. **Redacted rows** 0 distinct examples from bounded probes.

**Schema and runtime** [0062_review_vocabulary_and_selection_operations.sql](../../Pelagia/storage/sql/migrations/0062_review_vocabulary_and_selection_operations.sql#L4) · [Read · list_revisions](../../Pelagia/storage/review_vocabularies.py#L27) · [Write · create_revision](../../Pelagia/storage/review_vocabularies.py#L75)

**Primary key** `(id)`

**Referenced by** [`project_vocabulary_revisions`](#project_vocabulary_revisions), [`vocabulary_concepts`](#vocabulary_concepts).

<details>
<summary>PostgreSQL constraints</summary>

- `FOREIGN KEY (created_by_user_id) REFERENCES users(id) ON DELETE RESTRICT`
- `FOREIGN KEY (parent_id) REFERENCES project_vocabulary_revisions(id) ON DELETE RESTRICT`
- `PRIMARY KEY (id)`
- `FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE RESTRICT`
- `UNIQUE (project_id, revision)`
- `CHECK ((state = ANY (ARRAY['draft'::text, 'published'::text, 'deprecated'::text, 'local'::text])))`

</details>

| Column | Production type and default | Use and evidence | Decision | Illustrative value |
| --- | --- | --- | --- | --- |
| `id` | `uuid` · required · `gen_random_uuid()` | Stable identity of this row, used for API references, relationships or idempotent writes. [read](../../Pelagia/storage/review_vocabularies.py#L517) · [write](../../Pelagia/storage/review_vocabularies.py#L500) | Keep | `<UUID>` |
| `project_id` | `uuid` · required | Project ownership and isolation. Preserve the scoped join and lifecycle fence even where project membership can be inferred. [read](../../Pelagia/storage/review_vocabularies.py#L517) · [write](../../Pelagia/storage/review_vocabularies.py#L75) | Keep | `<UUID>` |
| `parent_id` | `uuid` · nullable | Parent lineage or revision link inside the same domain. | Keep | `<UUID>` |
| `source_key` | `text` · nullable | Stable origin/reuse key, used for deduplication or source correspondence. [read](../../Pelagia/services/roi_interchange.py#L664) · [write](../../Pelagia/storage/review_vocabularies.py#L75) | Keep | `<reference key>` |
| `name` | `text` · required | Human-readable or contract-local name used for selection, display and export. [write](../../Pelagia/storage/review_vocabularies.py#L75) | Keep | `<text>` |
| `state` | `text` · required | Lifecycle or publication state used to gate the owning workflow. [read](../../Pelagia/storage/review_vocabularies.py#L517) · [write](../../Pelagia/storage/review_vocabularies.py#L75) | Keep | `draft` |
| `revision` | `integer` · required | Recorded version used for optimistic concurrency, lifecycle checks or durable history. [read](../../Pelagia/storage/review_vocabularies.py#L27) · [write](../../Pelagia/storage/review_vocabularies.py#L75) | Keep | `1` |
| `manifest` | `jsonb` · required · `'{}'::jsonb` | Versioned description of content, contract and provenance for the owning output. [write](../../Pelagia/storage/review_vocabularies.py#L75) | Keep | `{"concepts":[{"name":"example concept"}]}` |
| `created_by_user_id` | `uuid` · nullable | Stable creation actor, where known, for audit and authorization history. [write](../../Pelagia/storage/review_vocabularies.py#L75) | Keep | `<UUID>` |
| `created_by_username` | `text` · required | Human-readable creation actor at write time, retained for historical interpretation. [write](../../Pelagia/storage/review_vocabularies.py#L75) | Keep | `example-user` |
| `created_at` | `timestamp with time zone` · required · `now()` | Creation timestamp for ordering, provenance and record lifecycle. | Keep | `2026-01-01T12:00:00Z` |
| `published_at` | `timestamp with time zone` · nullable | Timestamp of published for ordering, freshness or audit. [write](../../Pelagia/storage/review_vocabularies.py#L500) | Keep | `2026-01-01T12:00:00Z` |

The bounded live probe returned zero rows. The examples describe the column types or likely contract shapes.

### vocabulary_concepts

Stable concepts and hierarchy within a vocabulary revision.

**Decision** Keep. **Allocated** 48.00 KiB. **Estimated live rows** 0. **Redacted rows** 0 distinct examples from bounded probes.

**Schema and runtime** [0062_review_vocabulary_and_selection_operations.sql](../../Pelagia/storage/sql/migrations/0062_review_vocabulary_and_selection_operations.sql#L23) · [Read · get_revision](../../Pelagia/storage/review_vocabularies.py#L44) · [Write · create_revision_with_concepts](../../Pelagia/storage/review_vocabularies.py#L145)

**Primary key** `(id)`

**Referenced by** [`observation_tag_assertions`](#observation_tag_assertions), [`vocabulary_concepts`](#vocabulary_concepts).

<details>
<summary>PostgreSQL constraints</summary>

- `UNIQUE (id, project_id)`
- `CHECK ((kind = ANY (ARRAY['taxonomy'::text, 'target_tag'::text, 'image_tag'::text])))`
- `FOREIGN KEY (parent_concept_id) REFERENCES vocabulary_concepts(id) ON DELETE RESTRICT`
- `PRIMARY KEY (id)`
- `FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE RESTRICT`
- `FOREIGN KEY (vocabulary_revision_id) REFERENCES project_vocabulary_revisions(id) ON DELETE RESTRICT`
- `UNIQUE (vocabulary_revision_id, stable_concept_id)`

</details>

| Column | Production type and default | Use and evidence | Decision | Illustrative value |
| --- | --- | --- | --- | --- |
| `id` | `uuid` · required · `gen_random_uuid()` | Stable identity of this row, used for API references, relationships or idempotent writes. [read](../../Pelagia/storage/scientific_selections.py#L61) · [write](../../Pelagia/storage/review_vocabularies.py#L318) | Keep | `<UUID>` |
| `project_id` | `uuid` · required | Project ownership and isolation. Preserve the scoped join and lifecycle fence even where project membership can be inferred. [read](../../Pelagia/storage/scientific_selections.py#L61) · [write](../../Pelagia/storage/review_vocabularies.py#L145) | Keep | `<UUID>` |
| `vocabulary_revision_id` | `uuid` · required | Identity or link for vocabulary revision within this record’s owning contract. [read](../../Pelagia/storage/review_vocabularies.py#L517) · [write](../../Pelagia/storage/review_vocabularies.py#L145) | Keep | `<UUID>` |
| `stable_concept_id` | `text` · required | Identity or link for stable concept within this record’s owning contract. [read](../../Pelagia/storage/scientific_selections.py#L397) · [write](../../Pelagia/storage/review_vocabularies.py#L145) | Keep | `<external ID>` |
| `kind` | `text` · required | Discriminator for row subtype or operation dispatch. Review cases before replacing the representation. [read](../../Pelagia/storage/scientific_selections.py#L397) · [write](../../Pelagia/storage/review_vocabularies.py#L145) | Keep | `taxonomy` |
| `name` | `text` · required | Human-readable or contract-local name used for selection, display and export. [read](../../Pelagia/storage/scientific_selections.py#L397) · [write](../../Pelagia/storage/review_vocabularies.py#L145) | Keep | `<text>` |
| `display_name` | `text` · nullable | Human-readable text independent of the stable key. [read](../../Pelagia/storage/scientific_selections.py#L397) · [write](../../Pelagia/storage/review_vocabularies.py#L145) | Keep | `<text>` |
| `parent_concept_id` | `uuid` · nullable | Identity or link for parent concept within this record’s owning contract. [read](../../Pelagia/storage/scientific_selections.py#L61) · [write](../../Pelagia/storage/review_vocabularies.py#L145) | Keep | `<UUID>` |
| `selectable` | `boolean` · required · `true` | Selectable flag in the owning workflow. See table constraints and callers for transitions. [read](../../Pelagia/storage/review_vocabularies.py#L565) · [write](../../Pelagia/storage/review_vocabularies.py#L145) | Keep | `true` |
| `exclusive_within_parent` | `boolean` · required · `false` | Exclusive within parent flag in the owning workflow. See table constraints and callers for transitions. [read](../../Pelagia/storage/review_vocabularies.py#L565) · [write](../../Pelagia/storage/review_vocabularies.py#L145) | Keep | `true` |
| `metadata` | `jsonb` · required · `'{}'::jsonb` | Extensible attributes interpreted by the owning code and archive/export paths. Inspect per-table sample keys before promoting or retiring any key. [read](../../Pelagia/storage/review_vocabularies.py#L565) · [write](../../Pelagia/storage/review_vocabularies.py#L145) | Keep | `{}` |
| `deprecated_at` | `timestamp with time zone` · nullable | Timestamp of deprecated for ordering, freshness or audit. [read](../../Pelagia/storage/review_vocabularies.py#L565) | Keep | `2026-01-01T12:00:00Z` |
| `normalized_name` | `text` · nullable | Normalized concept lookup/uniqueness key used alongside the preserved display spelling. [write](../../Pelagia/storage/review_vocabularies.py#L737) | Keep | `<text>` |

The bounded live probe returned zero rows. The examples describe the column types or likely contract shapes.

### scientific_selections

Frozen selection intent, scope digest, count and provenance.

**Decision** Keep. **Allocated** 40.00 KiB. **Estimated live rows** 0. **Redacted rows** 0 distinct examples from bounded probes.

**Schema and runtime** [0046_scientific_selections.sql](../../Pelagia/storage/sql/migrations/0046_scientific_selections.sql#L3) · [Read · submit_geometry](../../Pelagia/storage/selection_exports.py#L32) · [Write · freeze_observations](../../Pelagia/storage/scientific_selections.py#L290)

**Primary key** `(id)`

**Referenced by** [`project_finalizations`](#project_finalizations), [`roi_interchange_exports`](#roi_interchange_exports), [`scientific_selection_freeze_requests`](#scientific_selection_freeze_requests), [`scientific_selection_observations`](#scientific_selection_observations), [`scientific_selection_source_extension_records`](#scientific_selection_source_extension_records), [`scientific_selection_source_payloads`](#scientific_selection_source_payloads), [`selection_operations`](#selection_operations).

<details>
<summary>PostgreSQL constraints</summary>

- `CHECK ((entity_type = 'observation'::text))`
- `UNIQUE (id, project_id)`
- `CHECK ((member_count >= 0))`
- `FOREIGN KEY (owner_user_id) REFERENCES users(id) ON DELETE RESTRICT`
- `PRIMARY KEY (id)`
- `FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE RESTRICT`
- `UNIQUE NULLS NOT DISTINCT (project_id, owner_user_id, request_id)`
- `CHECK ((requested_exclusion_count >= 0))`
- `CHECK ((selection_mode = ANY (ARRAY['matching'::text, 'explicit'::text])))`

</details>

| Column | Production type and default | Use and evidence | Decision | Illustrative value |
| --- | --- | --- | --- | --- |
| `id` | `uuid` · required · `gen_random_uuid()` | Stable identity of this row, used for API references, relationships or idempotent writes. [read](../../Pelagia/workers/stages/registry_transfer.py#L178) · [write](../../Pelagia/storage/scientific_selections.py#L290) | Keep | `<UUID>` |
| `project_id` | `uuid` · required | Project ownership and isolation. Preserve the scoped join and lifecycle fence even where project membership can be inferred. [read](../../Pelagia/workers/stages/registry_transfer.py#L178) · [write](../../Pelagia/storage/scientific_selections.py#L290) | Keep | `<UUID>` |
| `owner_user_id` | `uuid` · nullable | Stable owner identity used for request authorization and history. [read](../../Pelagia/storage/selection_exports.py#L32) · [write](../../Pelagia/storage/scientific_selections.py#L290) | Keep | `<UUID>` |
| `request_id` | `uuid` · required | Correlates and deduplicates an incoming operation under its owning scope. [read](../../Pelagia/storage/scientific_selections.py#L299) · [write](../../Pelagia/storage/scientific_selections.py#L290) | Keep | `<UUID>` |
| `entity_type` | `text` · required | Grain/type of entities targeted by the frozen selection. [write](../../Pelagia/storage/scientific_selections.py#L290) | Keep | `observation` |
| `scope` | `jsonb` · required | Original query scope for frozen selection intent and replay interpretation. [read](../../Pelagia/services/roi_interchange.py#L1518) · [write](../../Pelagia/storage/scientific_selections.py#L290) | Keep | `{"asset_id":"<asset UUID>"}` |
| `requested_excluded_observation_ids` | `jsonb` · required · `'[]'::jsonb` | Explicit observation exclusions preserved with the frozen selection intent. [write](../../Pelagia/storage/scientific_selections.py#L290) | Keep | `[]` |
| `requested_exclusion_count` | `integer` · required · `0` | Requested exclusion count for coverage, progress or reconciliation. The underlying rows remain the source where the count is derived. [write](../../Pelagia/storage/scientific_selections.py#L290) | Keep | `1` |
| `scope_digest` | `text` · required | Identity of a resolved scope, used for replay and idempotence. [read](../../Pelagia/storage/roi_interchange.py#L137) · [write](../../Pelagia/storage/scientific_selections.py#L290) | Keep | `<hex digest>` |
| `selection_mode` | `text` · required | How the requested selection scope is materialized and interpreted. [write](../../Pelagia/storage/scientific_selections.py#L290) | Keep | `matching` |
| `member_count` | `bigint` · required · `0` | Member count for coverage, progress or reconciliation. The underlying rows remain the source where the count is derived. [read](../../Pelagia/workers/stages/registry_transfer.py#L178) | Keep | `1` |
| `created_at` | `timestamp with time zone` · required · `now()` | Creation timestamp for ordering, provenance and record lifecycle. [read](../../Pelagia/services/roi_interchange.py#L1518) | Keep | `2026-01-01T12:00:00Z` |
| `provenance_snapshot` | `jsonb` · required · `'{}'::jsonb` | Captured scope and versioned product/enrichment context used after live state changes. [read](../../Pelagia/services/roi_interchange.py#L1518) · [write](../../Pelagia/storage/scientific_selections.py#L383) | Keep historical | `{"generation_id":"<generation UUID>"}` |

The bounded live probe returned zero rows. The examples describe the column types or likely contract shapes.

### scientific_selection_observations

Ordered frozen membership and annotation/review/tag snapshots. Preserve historical interpretation through immutable references or lossless packaging.

**Decision** Compact. **Allocated** 40.00 KiB. **Estimated live rows** 0. **Redacted rows** 0 distinct examples from bounded probes.

**Schema and runtime** [0046_scientific_selections.sql](../../Pelagia/storage/sql/migrations/0046_scientific_selections.sql#L21) · [Read · _summary](../../Pelagia/services/selection_products.py#L31) · [Write · _freeze_history_in_cursor](../../Pelagia/storage/scientific_selections.py#L111)

**Primary key** `(selection_id, observation_id)`

**Referenced by** [`scientific_selection_observation_history`](#scientific_selection_observation_history).

<details>
<summary>PostgreSQL constraints</summary>

- `FOREIGN KEY (annotation_id, project_id) REFERENCES roi_label_annotations(id, project_id) ON DELETE RESTRICT`
- `FOREIGN KEY (observation_id, project_id, generation_id) REFERENCES versioned_refined_rois(id, project_id, generation_id) ON DELETE RESTRICT`
- `FOREIGN KEY (selection_id, project_id) REFERENCES scientific_selections(id, project_id) ON DELETE RESTRICT`
- `UNIQUE (selection_id, project_id, observation_id)`
- `PRIMARY KEY (selection_id, observation_id)`
- `CHECK (("position" >= 0))`
- `FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE RESTRICT`
- `UNIQUE (selection_id, "position")`

</details>

| Column | Production type and default | Use and evidence | Decision | Illustrative value |
| --- | --- | --- | --- | --- |
| `selection_id` | `uuid` · required | Binds an export, operation or frozen member to its scientific selection. [read](../../Pelagia/services/selection_products.py#L31) · [write](../../Pelagia/storage/scientific_selections.py#L111) | Keep | `<UUID>` |
| `project_id` | `uuid` · required | Project ownership and isolation. Preserve the scoped join and lifecycle fence even where project membership can be inferred. [read](../../Pelagia/services/selection_products.py#L31) · [write](../../Pelagia/storage/scientific_selections.py#L111) | Keep | `<UUID>` |
| `position` | `bigint` · required | Stable ordered position for pagination, replay or exported membership. [read](../../Pelagia/services/selection_products.py#L61) · [write](../../Pelagia/storage/scientific_selections.py#L397) | Keep | `1` |
| `observation_id` | `uuid` · required | Observation identity used for downstream selection, release or result binding. [read](../../Pelagia/services/selection_products.py#L31) · [write](../../Pelagia/storage/scientific_selections.py#L111) | Keep | `<UUID>` |
| `generation_id` | `uuid` · required | Which immutable refinement generation produced or owns the record. [read](../../Pelagia/services/selection_products.py#L31) · [write](../../Pelagia/storage/scientific_selections.py#L397) | Keep | `<UUID>` |
| `annotation_id` | `uuid` · nullable | Stable annotation identity or link to the exact reviewed/frozen assertion. [read](../../Pelagia/services/selection_products.py#L61) · [write](../../Pelagia/storage/scientific_selections.py#L397) | Keep | `<UUID>` |
| `annotation_snapshot` | `jsonb` · nullable | Exact annotation at the freeze/seal boundary. [read](../../Pelagia/services/selection_products.py#L61) · [write](../../Pelagia/storage/scientific_selections.py#L397) | Keep historical | `{"label_id":"<label UUID>"}` |
| `review_id` | `uuid` · nullable | Stable review identity or a binding to the exact frozen review. [read](../../Pelagia/services/selection_products.py#L61) · [write](../../Pelagia/storage/scientific_selections.py#L397) | Keep | `<UUID>` |
| `review_snapshot` | `jsonb` · nullable | Exact review at the selection freeze boundary. [read](../../Pelagia/services/selection_products.py#L61) · [write](../../Pelagia/storage/scientific_selections.py#L397) | Keep historical | `{"status":"accepted"}` |
| `tag_assertion_ids` | `jsonb` · required · `'[]'::jsonb` | Stable set of exact tag assertions at freeze time. [read](../../Pelagia/services/selection_products.py#L61) · [write](../../Pelagia/storage/scientific_selections.py#L397) | Keep | `[]` |
| `tag_assertion_snapshots` | `jsonb` · required · `'[]'::jsonb` | Frozen tag assertion content, including actor/concept context. [read](../../Pelagia/services/selection_products.py#L61) · [write](../../Pelagia/storage/scientific_selections.py#L397) | Keep historical | `[{"concept_id":"<concept UUID>"}]` |
| `collection_membership_snapshot` | `jsonb` · nullable | Preserves membership at selection freeze, independent of later collection edits. [read](../../Pelagia/services/roi_interchange.py#L1310) · [write](../../Pelagia/storage/scientific_selections.py#L397) | Keep historical | `[]` |
| `history_snapshot_version` | `text` · nullable | Version of history snapshot used to interpret or validate recorded inputs and outputs. [read](../../Pelagia/storage/scientific_selections.py#L599) | Keep | `<text>` |
| `payload_snapshot` | `jsonb` · nullable | Frozen payload and scientific access information. Deduplicate against immutable records only with a proven exact archive round trip. [read](../../Pelagia/storage/scientific_selections.py#L599) | Keep historical | `{"roi_payload_ref":"<content key>"}` |

The bounded live probe returned zero rows. The examples describe the column types or likely contract shapes.

### scientific_selection_observation_history

Versioned record snapshots necessary to reconstruct past selection context.

**Decision** Compact. **Allocated** 32.00 KiB. **Estimated live rows** 0. **Redacted rows** 0 distinct examples from bounded probes.

**Schema and runtime** [0068_frozen_roi_history.sql](../../Pelagia/storage/sql/migrations/0068_frozen_roi_history.sql#L14) · [Read · export_training_dataset](../../Pelagia/services/roi_interchange.py#L1527) · [Write · _freeze_history_in_cursor](../../Pelagia/storage/scientific_selections.py#L61)

**Primary key** `(selection_id, observation_id, kind, "position")`

<details>
<summary>PostgreSQL constraints</summary>

- `UNIQUE (selection_id, observation_id, kind, record_id)`
- `FOREIGN KEY (selection_id, project_id, observation_id) REFERENCES scientific_selection_observations(selection_id, project_id, observation_id) ON DELETE RESTRICT`
- `CHECK ((kind = ANY (ARRAY['annotation'::text, 'review'::text, 'tag'::text, 'evidence'::text])))`
- `PRIMARY KEY (selection_id, observation_id, kind, "position")`
- `CHECK (("position" >= 0))`
- `CHECK ((jsonb_typeof(record_snapshot) = 'object'::text))`

</details>

| Column | Production type and default | Use and evidence | Decision | Illustrative value |
| --- | --- | --- | --- | --- |
| `selection_id` | `uuid` · required | Binds an export, operation or frozen member to its scientific selection. [read](../../Pelagia/services/roi_interchange.py#L1527) · [write](../../Pelagia/storage/scientific_selections.py#L61) | Keep | `<UUID>` |
| `project_id` | `uuid` · required | Project ownership and isolation. Preserve the scoped join and lifecycle fence even where project membership can be inferred. [read](../../Pelagia/services/roi_interchange.py#L1527) · [write](../../Pelagia/storage/scientific_selections.py#L61) | Keep | `<UUID>` |
| `observation_id` | `uuid` · required | Observation identity used for downstream selection, release or result binding. [read](../../Pelagia/services/roi_interchange.py#L1527) · [write](../../Pelagia/storage/scientific_selections.py#L61) | Keep | `<UUID>` |
| `kind` | `text` · required | Discriminator for row subtype or operation dispatch. Review cases before replacing the representation. [read](../../Pelagia/services/roi_interchange.py#L1527) · [write](../../Pelagia/storage/scientific_selections.py#L61) | Keep | `annotation` |
| `position` | `bigint` · required | Stable ordered position for pagination, replay or exported membership. [read](../../Pelagia/services/roi_interchange.py#L1527) · [write](../../Pelagia/storage/scientific_selections.py#L61) | Keep | `1` |
| `record_id` | `uuid` · required | Identity or link for record within this record’s owning contract. [write](../../Pelagia/storage/scientific_selections.py#L61) | Keep | `<UUID>` |
| `record_snapshot` | `jsonb` · required | Versioned frozen record needed to reproduce selection history. [read](../../Pelagia/services/roi_interchange.py#L1527) · [write](../../Pelagia/storage/scientific_selections.py#L61) | Keep historical | `{"id":"<assertion UUID>","status":"accepted"}` |

The bounded live probe returned zero rows. The examples describe the column types or likely contract shapes.

### scientific_selection_source_extension_records

Frozen selection binding to imported extension record digests.

**Decision** Keep. **Allocated** 24.00 KiB. **Estimated live rows** 0. **Redacted rows** 0 distinct examples from bounded probes.

**Schema and runtime** [0068_frozen_roi_history.sql](../../Pelagia/storage/sql/migrations/0068_frozen_roi_history.sql#L82) · [Read · export_training_dataset](../../Pelagia/services/roi_interchange.py#L1709) · [Write · _freeze_history_in_cursor](../../Pelagia/storage/scientific_selections.py#L150)

**Primary key** `(selection_id, import_id, "position")`

<details>
<summary>PostgreSQL constraints</summary>

- `FOREIGN KEY (import_id, project_id, "position") REFERENCES roi_interchange_extension_records(import_id, project_id, "position") ON DELETE RESTRICT`
- `FOREIGN KEY (selection_id, project_id) REFERENCES scientific_selections(id, project_id) ON DELETE RESTRICT`
- `CHECK ((record_sha256 ~ '^[0-9a-f]{64}$'::text))`
- `PRIMARY KEY (selection_id, import_id, "position")`

</details>

| Column | Production type and default | Use and evidence | Decision | Illustrative value |
| --- | --- | --- | --- | --- |
| `selection_id` | `uuid` · required | Binds an export, operation or frozen member to its scientific selection. [read](../../Pelagia/services/roi_interchange.py#L1709) · [write](../../Pelagia/storage/scientific_selections.py#L150) | Keep | `<UUID>` |
| `project_id` | `uuid` · required | Project ownership and isolation. Preserve the scoped join and lifecycle fence even where project membership can be inferred. [read](../../Pelagia/services/roi_interchange.py#L1709) · [write](../../Pelagia/storage/scientific_selections.py#L150) | Keep | `<UUID>` |
| `import_id` | `uuid` · required | Identity or link for import within this record’s owning contract. [read](../../Pelagia/services/roi_interchange.py#L1709) · [write](../../Pelagia/storage/scientific_selections.py#L150) | Keep | `<UUID>` |
| `position` | `bigint` · required | Stable ordered position for pagination, replay or exported membership. [read](../../Pelagia/services/roi_interchange.py#L1709) · [write](../../Pelagia/storage/scientific_selections.py#L150) | Keep | `1` |
| `record_sha256` | `text` · required | Integrity digest of record for equality and verification. [read](../../Pelagia/services/roi_interchange.py#L1709) · [write](../../Pelagia/storage/scientific_selections.py#L150) | Keep | `<hex digest>` |

The bounded live probe returned zero rows. The examples describe the column types or likely contract shapes.

### scientific_selection_source_payloads

Frozen selection binding to imported payload hashes.

**Decision** Keep. **Allocated** 24.00 KiB. **Estimated live rows** 0. **Redacted rows** 0 distinct examples from bounded probes.

**Schema and runtime** [0068_frozen_roi_history.sql](../../Pelagia/storage/sql/migrations/0068_frozen_roi_history.sql#L95) · [Read · export_training_dataset](../../Pelagia/services/roi_interchange.py#L1728) · [Write · _freeze_history_in_cursor](../../Pelagia/storage/scientific_selections.py#L173)

**Primary key** `(selection_id, import_id, source_asset_id)`

<details>
<summary>PostgreSQL constraints</summary>

- `FOREIGN KEY (import_id, project_id, source_asset_id) REFERENCES roi_interchange_payloads(import_id, project_id, source_asset_id) ON DELETE RESTRICT`
- `FOREIGN KEY (selection_id, project_id) REFERENCES scientific_selections(id, project_id) ON DELETE RESTRICT`
- `CHECK ((payload_sha256 ~ '^[0-9a-f]{64}$'::text))`
- `PRIMARY KEY (selection_id, import_id, source_asset_id)`

</details>

| Column | Production type and default | Use and evidence | Decision | Illustrative value |
| --- | --- | --- | --- | --- |
| `selection_id` | `uuid` · required | Binds an export, operation or frozen member to its scientific selection. [read](../../Pelagia/services/roi_interchange.py#L1728) · [write](../../Pelagia/storage/scientific_selections.py#L173) | Keep | `<UUID>` |
| `project_id` | `uuid` · required | Project ownership and isolation. Preserve the scoped join and lifecycle fence even where project membership can be inferred. [read](../../Pelagia/services/roi_interchange.py#L1728) · [write](../../Pelagia/storage/scientific_selections.py#L173) | Keep | `<UUID>` |
| `import_id` | `uuid` · required | Identity or link for import within this record’s owning contract. [read](../../Pelagia/services/roi_interchange.py#L1728) · [write](../../Pelagia/storage/scientific_selections.py#L173) | Keep | `<UUID>` |
| `source_asset_id` | `text` · required | Original interchange asset identity used to map and deduplicate exported payloads. [read](../../Pelagia/services/roi_interchange.py#L1728) · [write](../../Pelagia/storage/scientific_selections.py#L173) | Keep | `<external ID>` |
| `payload_sha256` | `text` · required | Payload plane/output. Integrity digest of the bound content or manifest. [read](../../Pelagia/services/roi_interchange.py#L1728) · [write](../../Pelagia/storage/scientific_selections.py#L173) | Keep | `<hex digest>` |

The bounded live probe returned zero rows. The examples describe the column types or likely contract shapes.

### scientific_selection_freeze_requests

Freeze request, idempotency, job and progress. Bound terminal operational detail.

**Decision** Compact. **Allocated** 24.00 KiB. **Estimated live rows** 0. **Redacted rows** 0 distinct examples from bounded probes.

**Schema and runtime** [0062_review_vocabulary_and_selection_operations.sql](../../Pelagia/storage/sql/migrations/0062_review_vocabulary_and_selection_operations.sql#L133) · [Read · handle](../../Pelagia/workers/stages/selection_freeze.py#L46) · [Write · handle](../../Pelagia/workers/stages/selection_freeze.py#L59)

**Primary key** `(id)`

<details>
<summary>PostgreSQL constraints</summary>

- `UNIQUE NULLS NOT DISTINCT (project_id, owner_user_id, request_id)`
- `CHECK ((((backend_pid IS NULL) AND (backend_started_at IS NULL) AND (backend_application_name IS NULL)) OR ((backend_pid IS NOT NULL) AND (backend_started_at IS NOT NULL) AND (backend_application_name IS NOT NULL))))`
- `FOREIGN KEY (owner_user_id) REFERENCES users(id) ON DELETE RESTRICT`
- `PRIMARY KEY (id)`
- `FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE RESTRICT`
- `FOREIGN KEY (selection_id) REFERENCES scientific_selections(id) ON DELETE RESTRICT`
- `CHECK ((status = ANY (ARRAY['queued'::text, 'running'::text, 'completed'::text, 'cancelled'::text, 'failed'::text])))`

</details>

| Column | Production type and default | Use and evidence | Decision | Illustrative value |
| --- | --- | --- | --- | --- |
| `id` | `uuid` · required · `gen_random_uuid()` | Stable identity of this row, used for API references, relationships or idempotent writes. [read](../../Pelagia/workers/stages/selection_freeze.py#L46) · [write](../../Pelagia/workers/stages/selection_freeze.py#L59) | Keep | `<UUID>` |
| `project_id` | `uuid` · required | Project ownership and isolation. Preserve the scoped join and lifecycle fence even where project membership can be inferred. [read](../../Pelagia/workers/stages/selection_freeze.py#L46) · [write](../../Pelagia/api/routes/v2_selections.py#L149) | Keep | `<UUID>` |
| `owner_user_id` | `uuid` · nullable | Stable owner identity used for request authorization and history. [read](../../Pelagia/api/routes/v2_selections.py#L134) · [write](../../Pelagia/api/routes/v2_selections.py#L149) | Keep | `<UUID>` |
| `request_id` | `uuid` · required | Correlates and deduplicates an incoming operation under its owning scope. [read](../../Pelagia/storage/scientific_selections.py#L209) · [write](../../Pelagia/storage/scientific_selections.py#L204) | Keep | `<UUID>` |
| `request` | `jsonb` · required | Accepted request body or declared selection intent, used for replay/idempotency. [read](../../Pelagia/workers/stages/selection_freeze.py#L46) · [write](../../Pelagia/storage/scientific_selections.py#L204) | Keep | `{"entity_type":"observation","scope":{}}` |
| `request_digest` | `text` · required | Confirms an idempotency key is reused with equivalent request contents. [write](../../Pelagia/storage/scientific_selections.py#L204) | Keep | `<hex digest>` |
| `status` | `text` · required | Lifecycle state consulted by the module for eligibility, progress, history or display. [read](../../Pelagia/workers/stages/selection_freeze.py#L88) · [write](../../Pelagia/workers/stages/selection_freeze.py#L59) | Keep | `queued` |
| `selection_id` | `uuid` · nullable | Binds an export, operation or frozen member to its scientific selection. [write](../../Pelagia/workers/stages/selection_freeze.py#L144) | Keep | `<UUID>` |
| `job_id` | `uuid` · nullable | Queue/job identity for traceability, status or join to initiating work. [read](../../Pelagia/workers/stages/selection_freeze.py#L88) · [write](../../Pelagia/api/routes/v2_selections.py#L121) | Keep | `<UUID>` |
| `backend_pid` | `integer` · nullable | PostgreSQL backend identity recorded for detecting abandoned freeze requests. [read](../../Pelagia/workers/stages/selection_freeze.py#L128) · [write](../../Pelagia/workers/stages/selection_freeze.py#L59) | Keep | `1` |
| `backend_started_at` | `timestamp with time zone` · nullable | Timestamp of backend started for ordering, freshness or audit. [write](../../Pelagia/workers/stages/selection_freeze.py#L59) | Keep | `2026-01-01T12:00:00Z` |
| `backend_application_name` | `text` · nullable | Identifies the backend doing the freeze for cancellation and recovery correlation. [read](../../Pelagia/workers/stages/selection_freeze.py#L128) · [write](../../Pelagia/workers/stages/selection_freeze.py#L59) | Keep | `<text>` |
| `error` | `text` · nullable | Structured failure state for diagnosis, UI and retry logic. [write](../../Pelagia/workers/stages/selection_freeze.py#L59) | Keep | `<text>` |
| `created_at` | `timestamp with time zone` · required · `now()` | Creation timestamp for ordering, provenance and record lifecycle. | Keep | `2026-01-01T12:00:00Z` |
| `completed_at` | `timestamp with time zone` · nullable | Time the work unit or record reached its completed state. [write](../../Pelagia/workers/stages/selection_freeze.py#L59) | Keep | `2026-01-01T12:00:00Z` |

The bounded live probe returned zero rows. The examples describe the column types or likely contract shapes.

### selection_operations

Auditable action, target selection, retry and completion state.

**Decision** Keep. **Allocated** 32.00 KiB. **Estimated live rows** 0. **Redacted rows** 0 distinct examples from bounded probes.

**Schema and runtime** [0062_review_vocabulary_and_selection_operations.sql](../../Pelagia/storage/sql/migrations/0062_review_vocabulary_and_selection_operations.sql#L94) · [Read · submit](../../Pelagia/storage/selection_operations.py#L52) · [Write · submit](../../Pelagia/storage/selection_operations.py#L63)

**Primary key** `(id)`

**Referenced by** [`selection_operation_results`](#selection_operation_results), [`selection_operations`](#selection_operations).

<details>
<summary>PostgreSQL constraints</summary>

- `FOREIGN KEY (created_by_user_id) REFERENCES users(id) ON DELETE RESTRICT`
- `CHECK ((kind = ANY (ARRAY['assign_label'::text, 'add_tags'::text, 'remove_tags'::text, 'set_review_status'::text, 'collection_add'::text, 'collection_remove'::text, 'collection_copy'::text, 'collection_move'::text, 'undo'::text])))`
- `PRIMARY KEY (id)`
- `FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE RESTRICT`
- `UNIQUE (project_id, request_id)`
- `FOREIGN KEY (selection_id, project_id) REFERENCES scientific_selections(id, project_id) ON DELETE RESTRICT`
- `FOREIGN KEY (source_operation_id) REFERENCES selection_operations(id) ON DELETE RESTRICT`
- `CHECK ((status = ANY (ARRAY['queued'::text, 'running'::text, 'completed'::text, 'cancelled'::text, 'failed'::text])))`

</details>

| Column | Production type and default | Use and evidence | Decision | Illustrative value |
| --- | --- | --- | --- | --- |
| `id` | `uuid` · required · `gen_random_uuid()` | Stable identity of this row, used for API references, relationships or idempotent writes. [read](../../Pelagia/storage/selection_operations.py#L195) · [write](../../Pelagia/storage/selection_operations.py#L119) | Keep | `<UUID>` |
| `project_id` | `uuid` · required | Project ownership and isolation. Preserve the scoped join and lifecycle fence even where project membership can be inferred. [read](../../Pelagia/storage/selection_operations.py#L195) · [write](../../Pelagia/storage/selection_operations.py#L63) | Keep | `<UUID>` |
| `selection_id` | `uuid` · required | Binds an export, operation or frozen member to its scientific selection. [read](../../Pelagia/storage/selection_operations.py#L195) · [write](../../Pelagia/storage/selection_operations.py#L63) | Keep | `<UUID>` |
| `request_id` | `uuid` · required | Correlates and deduplicates an incoming operation under its owning scope. [read](../../Pelagia/storage/selection_operations.py#L82) · [write](../../Pelagia/storage/selection_operations.py#L63) | Keep | `<UUID>` |
| `kind` | `text` · required | Discriminator for row subtype or operation dispatch. Review cases before replacing the representation. [write](../../Pelagia/storage/selection_operations.py#L63) | Keep | `assign_label` |
| `request` | `jsonb` · required | Accepted request body or declared selection intent, used for replay/idempotency. [write](../../Pelagia/storage/selection_operations.py#L63) | Keep | `{"concept_id":"<concept UUID>"}` |
| `request_digest` | `text` · required | Confirms an idempotency key is reused with equivalent request contents. [write](../../Pelagia/storage/selection_operations.py#L63) | Keep | `<hex digest>` |
| `source_operation_id` | `uuid` · nullable | Identity or link for source operation within this record’s owning contract. [read](../../Pelagia/storage/selection_operations.py#L294) · [write](../../Pelagia/storage/selection_operations.py#L63) | Keep | `<UUID>` |
| `job_id` | `uuid` · nullable | Queue/job identity for traceability, status or join to initiating work. [write](../../Pelagia/storage/selection_operations.py#L119) | Keep | `<UUID>` |
| `status` | `text` · required | Lifecycle state consulted by the module for eligibility, progress, history or display. [read](../../Pelagia/storage/selection_operations.py#L223) · [write](../../Pelagia/storage/selection_operations.py#L63) | Keep | `queued` |
| `total_count` | `bigint` · required · `0` | Total count for coverage, progress or reconciliation. The underlying rows remain the source where the count is derived. [write](../../Pelagia/storage/selection_operations.py#L63) | Keep | `1` |
| `processed_count` | `bigint` · required · `0` | Processed count for coverage, progress or reconciliation. The underlying rows remain the source where the count is derived. [write](../../Pelagia/storage/selection_operations.py#L357) | Keep | `1` |
| `applied_count` | `bigint` · required · `0` | Applied count for coverage, progress or reconciliation. The underlying rows remain the source where the count is derived. [write](../../Pelagia/storage/selection_operations.py#L357) | Keep | `1` |
| `conflict_count` | `bigint` · required · `0` | Conflict count for coverage, progress or reconciliation. The underlying rows remain the source where the count is derived. [write](../../Pelagia/storage/selection_operations.py#L357) | Keep | `1` |
| `failed_count` | `bigint` · required · `0` | Failed count for coverage, progress or reconciliation. The underlying rows remain the source where the count is derived. [write](../../Pelagia/storage/selection_operations.py#L357) | Keep | `1` |
| `created_by_user_id` | `uuid` · nullable | Stable creation actor, where known, for audit and authorization history. [read](../../Pelagia/storage/selection_operations.py#L223) · [write](../../Pelagia/storage/selection_operations.py#L63) | Keep | `<UUID>` |
| `created_by_username` | `text` · required | Human-readable creation actor at write time, retained for historical interpretation. [write](../../Pelagia/storage/selection_operations.py#L63) | Keep | `example-user` |
| `created_at` | `timestamp with time zone` · required · `now()` | Creation timestamp for ordering, provenance and record lifecycle. | Keep | `2026-01-01T12:00:00Z` |
| `started_at` | `timestamp with time zone` · nullable | Execution start timestamp used to measure progress and maintain lifecycle history. [write](../../Pelagia/storage/selection_operations.py#L175) | Keep | `2026-01-01T12:00:00Z` |
| `completed_at` | `timestamp with time zone` · nullable | Time the work unit or record reached its completed state. [write](../../Pelagia/storage/selection_operations.py#L407) | Keep | `2026-01-01T12:00:00Z` |

The bounded live probe returned zero rows. The examples describe the column types or likely contract shapes.

### selection_operation_results

Per-member operation outcome and detail. Keep conflicts and the ability to audit or resume.

**Decision** Compact. **Allocated** 16.00 KiB. **Estimated live rows** 0. **Redacted rows** 0 distinct examples from bounded probes.

**Schema and runtime** [0062_review_vocabulary_and_selection_operations.sql](../../Pelagia/storage/sql/migrations/0062_review_vocabulary_and_selection_operations.sql#L120) · [Read · list_results](../../Pelagia/storage/selection_operations.py#L140) · [Write · _record](../../Pelagia/storage/selection_operations.py#L347)

**Primary key** `(operation_id, "position")`

<details>
<summary>PostgreSQL constraints</summary>

- `FOREIGN KEY (operation_id) REFERENCES selection_operations(id) ON DELETE RESTRICT`
- `PRIMARY KEY (operation_id, "position")`
- `CHECK ((status = ANY (ARRAY['applied'::text, 'unchanged'::text, 'conflict'::text, 'failed'::text, 'undone'::text])))`

</details>

| Column | Production type and default | Use and evidence | Decision | Illustrative value |
| --- | --- | --- | --- | --- |
| `operation_id` | `uuid` · required | Binds the outcome/tag assertion to the auditable selection or lifecycle operation. [read](../../Pelagia/storage/selection_operations.py#L195) · [write](../../Pelagia/storage/selection_operations.py#L347) | Keep | `<UUID>` |
| `position` | `bigint` · required | Stable ordered position for pagination, replay or exported membership. [read](../../Pelagia/storage/selection_operations.py#L195) · [write](../../Pelagia/storage/selection_operations.py#L347) | Keep | `1` |
| `observation_id` | `uuid` · required | Observation identity used for downstream selection, release or result binding. [write](../../Pelagia/storage/selection_operations.py#L347) | Keep | `<UUID>` |
| `status` | `text` · required | Lifecycle state consulted by the module for eligibility, progress, history or display. [read](../../Pelagia/storage/selection_operations.py#L393) · [write](../../Pelagia/storage/selection_operations.py#L347) | Keep | `applied` |
| `detail` | `jsonb` · required · `'{}'::jsonb` | Workflow-specific item outcome or diagnostic beyond its typed status. [write](../../Pelagia/storage/selection_operations.py#L347) | Keep | `{"reason":"changed after freeze"}` |
| `created_at` | `timestamp with time zone` · required · `now()` | Creation timestamp for ordering, provenance and record lifecycle. | Keep | `2026-01-01T12:00:00Z` |

The bounded live probe returned zero rows. The examples describe the column types or likely contract shapes.

### project_finalizations

Release/finalization identity, manifest, lifecycle revision and coverage.

**Decision** Keep. **Allocated** 48.00 KiB. **Estimated live rows** 0. **Redacted rows** 0 distinct examples from bounded probes.

**Schema and runtime** [0061_project_asset_finalization.sql](../../Pelagia/storage/sql/migrations/0061_project_asset_finalization.sql#L18) · [Read · validate_observation_scope](../../Pelagia/api/routes/_v2_observation_scope.py#L166) · [Write · seal](../../Pelagia/storage/project_finalization.py#L396)

**Primary key** `(id)`

**Referenced by** [`project_analysis_products`](#project_analysis_products), [`project_asset_lifecycle`](#project_asset_lifecycle), [`project_finalization_observations`](#project_finalization_observations).

<details>
<summary>PostgreSQL constraints</summary>

- `CHECK ((asset_count >= 0))`
- `CHECK ((evidence_count >= 0))`
- `UNIQUE (id, project_id)`
- `FOREIGN KEY (job_id, project_id) REFERENCES processing_jobs(id, project_id) ON DELETE RESTRICT`
- `CHECK ((lifecycle_revision > 0))`
- `CHECK ((jsonb_typeof(manifest) = 'object'::text))`
- `CHECK ((observation_count >= 0))`
- `PRIMARY KEY (id)`
- `FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE RESTRICT`
- `UNIQUE (project_id, lifecycle_revision)`
- `UNIQUE (project_id, request_id)`
- `FOREIGN KEY (selection_id) REFERENCES scientific_selections(id) ON DELETE RESTRICT`
- `CHECK ((status = ANY (ARRAY['sealing'::text, 'postprocessing'::text, 'ready'::text, 'failed'::text, 'cancelled'::text, 'archived'::text])))`

</details>

| Column | Production type and default | Use and evidence | Decision | Illustrative value |
| --- | --- | --- | --- | --- |
| `id` | `uuid` · required · `gen_random_uuid()` | Stable identity of this row, used for API references, relationships or idempotent writes. [read](../../Pelagia/api/routes/_v2_observation_scope.py#L166) · [write](../../Pelagia/storage/project_finalization.py#L425) | Keep | `<UUID>` |
| `project_id` | `uuid` · required | Project ownership and isolation. Preserve the scoped join and lifecycle fence even where project membership can be inferred. [read](../../Pelagia/api/routes/_v2_observation_scope.py#L166) · [write](../../Pelagia/storage/project_finalization.py#L396) | Keep | `<UUID>` |
| `request_id` | `uuid` · required | Correlates and deduplicates an incoming operation under its owning scope. [read](../../Pelagia/storage/project_finalization.py#L314) · [write](../../Pelagia/storage/project_finalization.py#L396) | Keep | `<UUID>` |
| `lifecycle_revision` | `bigint` · required | Fences an operation to the exact project lifecycle version it was admitted against. [read](../../Pelagia/storage/scientific_selections.py#L366) · [write](../../Pelagia/storage/project_finalization.py#L396) | Keep | `1` |
| `status` | `text` · required | Lifecycle state consulted by the module for eligibility, progress, history or display. [read](../../Pelagia/api/routes/_v2_observation_scope.py#L166) · [write](../../Pelagia/storage/project_finalization.py#L396) | Keep | `sealing` |
| `selection_id` | `uuid` · nullable | Binds an export, operation or frozen member to its scientific selection. | Keep | `<UUID>` |
| `job_id` | `uuid` · nullable | Queue/job identity for traceability, status or join to initiating work. [read](../../Pelagia/storage/project_finalization.py#L222) · [write](../../Pelagia/storage/project_finalization.py#L425) | Keep | `<UUID>` |
| `manifest` | `jsonb` · required · `'{}'::jsonb` | Sealed release policy and manifest describing finalization coverage. [read](../../Pelagia/storage/scientific_selections.py#L366) · [write](../../Pelagia/storage/project_finalization.py#L396) | Keep historical | `{"observation_count":12,"evidence_count":12}` |
| `observation_count` | `bigint` · required · `0` | Observation count for coverage, progress or reconciliation. The underlying rows remain the source where the count is derived. [read](../../Pelagia/storage/project_finalization.py#L222) · [write](../../Pelagia/storage/project_finalization.py#L764) | Keep | `1` |
| `asset_count` | `bigint` · required · `0` | Asset count for coverage, progress or reconciliation. The underlying rows remain the source where the count is derived. [read](../../Pelagia/storage/project_finalization.py#L222) · [write](../../Pelagia/storage/project_finalization.py#L764) | Keep | `1` |
| `evidence_count` | `bigint` · required · `0` | Evidence count for coverage, progress or reconciliation. The underlying rows remain the source where the count is derived. [read](../../Pelagia/storage/project_finalization.py#L222) · [write](../../Pelagia/storage/project_finalization.py#L764) | Keep | `1` |
| `requested_by_user_id` | `text` · nullable | Stable requesting actor used for authorization and operation provenance. [write](../../Pelagia/storage/project_finalization.py#L396) | Keep | `<external ID>` |
| `requested_by_username` | `text` · required | Historical request actor label for display and audit. [write](../../Pelagia/storage/project_finalization.py#L396) | Keep | `example-user` |
| `failure_message` | `text` · nullable | Human-readable reason the operation failed. [write](../../Pelagia/storage/project_finalization.py#L1039) | Keep | `<text>` |
| `created_at` | `timestamp with time zone` · required · `now()` | Creation timestamp for ordering, provenance and record lifecycle. | Keep | `2026-01-01T12:00:00Z` |
| `sealed_at` | `timestamp with time zone` · nullable | Timestamp of sealed for ordering, freshness or audit. [write](../../Pelagia/storage/project_finalization.py#L764) | Keep | `2026-01-01T12:00:00Z` |
| `ready_at` | `timestamp with time zone` · nullable | Timestamp of ready for ordering, freshness or audit. [write](../../Pelagia/storage/project_finalization.py#L1482) | Keep | `2026-01-01T12:00:00Z` |
| `archived_at` | `timestamp with time zone` · nullable | Recorded archive timestamp and visibility/retention boundary. [write](../../Pelagia/storage/project_finalization.py#L960) | Keep | `2026-01-01T12:00:00Z` |
| `updated_at` | `timestamp with time zone` · required · `now()` | Latest mutable state timestamp, used for freshness, version checks or listing. [write](../../Pelagia/storage/project_finalization.py#L425) | Keep | `2026-01-01T12:00:00Z` |

The bounded live probe returned zero rows. The examples describe the column types or likely contract shapes.

### project_finalization_observations

Frozen release observation and annotation snapshots. Preserve exact published state.

**Decision** Compact. **Allocated** 48.00 KiB. **Estimated live rows** 0. **Redacted rows** 0 distinct examples from bounded probes.

**Schema and runtime** [0061_project_asset_finalization.sql](../../Pelagia/storage/sql/migrations/0061_project_asset_finalization.sql#L57) · [Read · ](../../Pelagia/storage/project_archive_inventory.py#L394) · [Write · capture_snapshot](../../Pelagia/storage/project_finalization.py#L485)

**Primary key** `(finalization_id, "position")`

**Referenced by** [`project_analysis_points`](#project_analysis_points), [`project_finalization_evidence`](#project_finalization_evidence).

<details>
<summary>PostgreSQL constraints</summary>

- `UNIQUE (finalization_id, observation_id, project_id)`
- `UNIQUE (finalization_id, observation_id)`
- `FOREIGN KEY (finalization_id, project_id) REFERENCES project_finalizations(id, project_id) ON DELETE RESTRICT`
- `FOREIGN KEY (observation_id, project_id) REFERENCES versioned_refined_rois(id, project_id) ON DELETE RESTRICT`
- `PRIMARY KEY (finalization_id, "position")`
- `CHECK (("position" >= 0))`
- `CHECK ((jsonb_typeof(scientific_snapshot) = 'object'::text))`

</details>

| Column | Production type and default | Use and evidence | Decision | Illustrative value |
| --- | --- | --- | --- | --- |
| `finalization_id` | `uuid` · required | Binds a frozen record or analysis product to its exact sealed project release. [read](../../Pelagia/storage/project_finalization.py#L544) · [write](../../Pelagia/storage/project_finalization.py#L485) | Keep | `<UUID>` |
| `project_id` | `uuid` · required | Project ownership and isolation. Preserve the scoped join and lifecycle fence even where project membership can be inferred. [read](../../Pelagia/storage/project_archive_inventory.py#L394) · [write](../../Pelagia/storage/project_finalization.py#L485) | Keep | `<UUID>` |
| `position` | `bigint` · required | Stable ordered position for pagination, replay or exported membership. [write](../../Pelagia/storage/project_finalization.py#L485) | Keep | `1` |
| `observation_id` | `uuid` · required | Observation identity used for downstream selection, release or result binding. [read](../../Pelagia/storage/project_finalization.py#L544) · [write](../../Pelagia/storage/project_finalization.py#L485) | Keep | `<UUID>` |
| `generation_id` | `uuid` · required | Which immutable refinement generation produced or owns the record. [write](../../Pelagia/storage/project_finalization.py#L485) | Keep | `<UUID>` |
| `asset_id` | `uuid` · nullable | Binds the row to the input/raw asset for lookup, coverage or project scope. [read](../../Pelagia/storage/project_finalization.py#L621) · [write](../../Pelagia/storage/project_finalization.py#L485) | Keep | `<UUID>` |
| `scientific_snapshot` | `jsonb` · required | Frozen observation, payload and lineage values at release time. [read](../../Pelagia/storage/project_archive_inventory.py#L394) · [write](../../Pelagia/storage/project_finalization.py#L485) | Keep historical | `{"bbox":[10,20,35,46],"generation_id":"<generation UUID>"}` |
| `annotation_id` | `uuid` · nullable | Stable annotation identity or link to the exact reviewed/frozen assertion. [write](../../Pelagia/storage/project_finalization.py#L485) | Keep | `<UUID>` |
| `annotation_snapshot` | `jsonb` · nullable | Exact annotation at the freeze/seal boundary. [write](../../Pelagia/storage/project_finalization.py#L485) | Keep historical | `{"label_id":"<label UUID>"}` |
| `created_at` | `timestamp with time zone` · required · `now()` | Creation timestamp for ordering, provenance and record lifecycle. | Keep | `2026-01-01T12:00:00Z` |

The bounded live probe returned zero rows. The examples describe the column types or likely contract shapes.

### project_finalization_evidence

Frozen release evidence and inference links. Dedup only by immutable snapshot identity.

**Decision** Compact. **Allocated** 24.00 KiB. **Estimated live rows** 0. **Redacted rows** 0 distinct examples from bounded probes.

**Schema and runtime** [0061_project_asset_finalization.sql](../../Pelagia/storage/sql/migrations/0061_project_asset_finalization.sql#L86) · [Read · ](../../Pelagia/storage/project_archive_inventory.py#L403) · [Write · capture_snapshot](../../Pelagia/storage/project_finalization.py#L544)

**Primary key** `(finalization_id, evidence_id)`

<details>
<summary>PostgreSQL constraints</summary>

- `FOREIGN KEY (evidence_id, project_id) REFERENCES classification_evidence(id, project_id) ON DELETE RESTRICT`
- `CHECK ((jsonb_typeof(evidence_snapshot) = 'object'::text))`
- `FOREIGN KEY (finalization_id, observation_id, project_id) REFERENCES project_finalization_observations(finalization_id, observation_id, project_id) ON DELETE RESTRICT`
- `FOREIGN KEY (inference_run_id, project_id) REFERENCES classification_inference_runs(id, project_id) ON DELETE RESTRICT`
- `PRIMARY KEY (finalization_id, evidence_id)`

</details>

| Column | Production type and default | Use and evidence | Decision | Illustrative value |
| --- | --- | --- | --- | --- |
| `finalization_id` | `uuid` · required | Binds a frozen record or analysis product to its exact sealed project release. [read](../../Pelagia/storage/project_finalization.py#L584) · [write](../../Pelagia/storage/project_finalization.py#L544) | Keep | `<UUID>` |
| `project_id` | `uuid` · required | Project ownership and isolation. Preserve the scoped join and lifecycle fence even where project membership can be inferred. [read](../../Pelagia/storage/project_archive_inventory.py#L403) · [write](../../Pelagia/storage/project_finalization.py#L544) | Keep | `<UUID>` |
| `observation_id` | `uuid` · required | Observation identity used for downstream selection, release or result binding. [read](../../Pelagia/storage/project_finalization.py#L1249) · [write](../../Pelagia/storage/project_finalization.py#L544) | Keep | `<UUID>` |
| `evidence_id` | `uuid` · required | Identity or link for evidence within this record’s owning contract. [read](../../Pelagia/storage/project_finalization.py#L584) · [write](../../Pelagia/storage/project_finalization.py#L544) | Keep | `<UUID>` |
| `inference_run_id` | `uuid` · required | Pinned inference execution and model/result contract binding. [read](../../Pelagia/storage/project_finalization.py#L584) · [write](../../Pelagia/storage/project_finalization.py#L544) | Keep | `<UUID>` |
| `evidence_snapshot` | `jsonb` · required | Frozen model evidence binding and data at release time, including full-evidence access. [read](../../Pelagia/storage/project_archive_inventory.py#L403) · [write](../../Pelagia/storage/project_finalization.py#L544) | Keep historical | `{"inference_run_id":"<run UUID>","confidence":0.81}` |
| `created_at` | `timestamp with time zone` · required · `now()` | Creation timestamp for ordering, provenance and record lifecycle. | Keep | `2026-01-01T12:00:00Z` |

The bounded live probe returned zero rows. The examples describe the column types or likely contract shapes.

### project_analysis_products

Scientific analysis product manifest and lifecycle tied to a finalization.

**Decision** Keep. **Allocated** 40.00 KiB. **Estimated live rows** 0. **Redacted rows** 0 distinct examples from bounded probes.

**Schema and runtime** [0061_project_asset_finalization.sql](../../Pelagia/storage/sql/migrations/0061_project_asset_finalization.sql#L110) · [Read · validate_observation_scope](../../Pelagia/api/routes/_v2_observation_scope.py#L166) · [Write · capture_snapshot](../../Pelagia/storage/project_finalization.py#L630)

**Primary key** `(id)`

**Referenced by** [`project_analysis_artifact_batches`](#project_analysis_artifact_batches), [`project_analysis_points`](#project_analysis_points).

<details>
<summary>PostgreSQL constraints</summary>

- `UNIQUE (finalization_id, product_key)`
- `FOREIGN KEY (finalization_id, project_id) REFERENCES project_finalizations(id, project_id) ON DELETE RESTRICT`
- `UNIQUE (id, finalization_id, project_id)`
- `UNIQUE (id, project_id)`
- `CHECK ((kind = ANY (ARRAY['geometry_pca'::text, 'embedding_umap_hdbscan'::text, 'model_embedding_pca'::text, 'model_neighbor_graph'::text])))`
- `CHECK ((jsonb_typeof(manifest) = 'object'::text))`
- `PRIMARY KEY (id)`
- `CHECK ((point_count >= 0))`
- `CHECK (((length(TRIM(BOTH FROM product_key)) >= 1) AND (length(TRIM(BOTH FROM product_key)) <= 128)))`
- `CHECK ((status = ANY (ARRAY['queued'::text, 'working'::text, 'ready'::text, 'unavailable'::text, 'failed'::text, 'archived'::text])))`

</details>

| Column | Production type and default | Use and evidence | Decision | Illustrative value |
| --- | --- | --- | --- | --- |
| `id` | `uuid` · required · `gen_random_uuid()` | Stable identity of this row, used for API references, relationships or idempotent writes. [read](../../Pelagia/api/routes/_v2_observation_scope.py#L166) · [write](../../Pelagia/storage/project_finalization.py#L1192) | Keep | `<UUID>` |
| `finalization_id` | `uuid` · required | Binds a frozen record or analysis product to its exact sealed project release. [read](../../Pelagia/api/routes/_v2_observation_scope.py#L166) · [write](../../Pelagia/storage/project_finalization.py#L630) | Keep | `<UUID>` |
| `project_id` | `uuid` · required | Project ownership and isolation. Preserve the scoped join and lifecycle fence even where project membership can be inferred. [read](../../Pelagia/api/routes/_v2_observation_scope.py#L166) · [write](../../Pelagia/storage/project_finalization.py#L630) | Keep | `<UUID>` |
| `product_key` | `text` · required | Lookup/deduplication key for product within the owning scope. [read](../../Pelagia/storage/scientific_selections.py#L366) · [write](../../Pelagia/storage/project_finalization.py#L630) | Keep | `<reference key>` |
| `kind` | `text` · required | Discriminator for row subtype or operation dispatch. Review cases before replacing the representation. [read](../../Pelagia/storage/scientific_selections.py#L366) · [write](../../Pelagia/storage/project_finalization.py#L630) | Keep | `geometry_pca` |
| `status` | `text` · required | Lifecycle state consulted by the module for eligibility, progress, history or display. [read](../../Pelagia/api/routes/_v2_observation_scope.py#L166) · [write](../../Pelagia/storage/project_finalization.py#L630) | Keep | `queued` |
| `manifest` | `jsonb` · required · `'{}'::jsonb` | Analysis format, parameters and pinned input provenance for a released analysis product. [read](../../Pelagia/storage/scientific_selections.py#L366) · [write](../../Pelagia/storage/project_finalization.py#L630) | Keep historical | `{"algorithm":"pca","dimensions":2}` |
| `point_count` | `bigint` · required · `0` | Point count for coverage, progress or reconciliation. The underlying rows remain the source where the count is derived. [write](../../Pelagia/storage/project_finalization.py#L1192) | Keep | `1` |
| `created_at` | `timestamp with time zone` · required · `now()` | Creation timestamp for ordering, provenance and record lifecycle. | Keep | `2026-01-01T12:00:00Z` |
| `completed_at` | `timestamp with time zone` · nullable | Time the work unit or record reached its completed state. [write](../../Pelagia/storage/project_finalization.py#L1032) | Keep | `2026-01-01T12:00:00Z` |
| `archived_at` | `timestamp with time zone` · nullable | Recorded archive timestamp and visibility/retention boundary. [write](../../Pelagia/storage/project_finalization.py#L954) | Keep | `2026-01-01T12:00:00Z` |

The bounded live probe returned zero rows. The examples describe the column types or likely contract shapes.

### project_analysis_artifact_batches

Indexed descriptors and hashes for analysis payload batches, with payloads in the configured store.

**Decision** Tier. **Allocated** 32.00 KiB. **Estimated live rows** 0. **Redacted rows** 0 distinct examples from bounded probes.

**Schema and runtime** [0069_model_embedding_artifacts.sql](../../Pelagia/storage/sql/migrations/0069_model_embedding_artifacts.sql#L14) · [Read · ](../../Pelagia/storage/project_archive_inventory.py#L382) · [Write · publish_analysis_artifact](../../Pelagia/storage/project_finalization.py#L1352)

**Primary key** `(id)`

<details>
<summary>PostgreSQL constraints</summary>

- `FOREIGN KEY (product_id, finalization_id, project_id) REFERENCES project_analysis_products(id, finalization_id, project_id) ON DELETE RESTRICT`
- `CHECK ((byte_count >= 0))`
- `CHECK ((length(TRIM(BOTH FROM format)) > 0))`
- `CHECK ((item_count >= 0))`
- `CHECK ((jsonb_typeof(metadata) = 'object'::text))`
- `CHECK ((ordinal >= 0))`
- `CHECK ((length(TRIM(BOTH FROM payload_ref)) > 0))`
- `PRIMARY KEY (id)`
- `UNIQUE (product_id, ordinal)`
- `CHECK ((sha256 ~ '^[0-9a-f]{64}$'::text))`

</details>

| Column | Production type and default | Use and evidence | Decision | Illustrative value |
| --- | --- | --- | --- | --- |
| `id` | `uuid` · required · `gen_random_uuid()` | Stable identity of this row, used for API references, relationships or idempotent writes. [read](../../Pelagia/storage/project_finalization.py#L880) | Keep | `<UUID>` |
| `product_id` | `uuid` · required | Binds the descriptor or point to its owning analysis/canonical product. [read](../../Pelagia/storage/project_finalization.py#L880) · [write](../../Pelagia/storage/project_finalization.py#L1352) | Keep | `<UUID>` |
| `finalization_id` | `uuid` · required | Binds a frozen record or analysis product to its exact sealed project release. [read](../../Pelagia/storage/project_finalization.py#L880) · [write](../../Pelagia/storage/project_finalization.py#L1352) | Keep | `<UUID>` |
| `project_id` | `uuid` · required | Project ownership and isolation. Preserve the scoped join and lifecycle fence even where project membership can be inferred. [read](../../Pelagia/storage/project_archive_inventory.py#L382) · [write](../../Pelagia/storage/project_finalization.py#L1352) | Keep | `<UUID>` |
| `ordinal` | `integer` · required | Stable sequence position within the parent record or artifact. [read](../../Pelagia/storage/project_finalization.py#L880) · [write](../../Pelagia/storage/project_finalization.py#L1352) | Keep | `1` |
| `payload_ref` | `text` · required | Payload plane/output. Stored payload locator used for loading, archive inventory and reference-aware cleanup. [read](../../Pelagia/storage/project_archive_inventory.py#L382) · [write](../../Pelagia/storage/project_finalization.py#L1352) | Keep | `<reference key>` |
| `format` | `text` · required | Versioned on-disk or interchange representation needed for decoding. [read](../../Pelagia/storage/project_finalization.py#L880) · [write](../../Pelagia/storage/project_finalization.py#L1352) | Keep | `zstd` |
| `dtype` | `text` · nullable | Numerical element type required to interpret a typed payload. [read](../../Pelagia/storage/project_finalization.py#L880) · [write](../../Pelagia/storage/project_finalization.py#L1352) | Keep | `float32` |
| `shape` | `jsonb` · nullable | Array dimensions required to reconstruct or validate the payload. [read](../../Pelagia/storage/project_finalization.py#L880) · [write](../../Pelagia/storage/project_finalization.py#L1352) | Keep | `[64,2]` |
| `item_count` | `bigint` · required | Item count for coverage, progress or reconciliation. The underlying rows remain the source where the count is derived. [read](../../Pelagia/storage/project_finalization.py#L880) · [write](../../Pelagia/storage/project_finalization.py#L1352) | Keep | `1` |
| `byte_count` | `bigint` · required | Declared payload length used for validation, decoding or accounting. [read](../../Pelagia/storage/project_archive_inventory.py#L382) · [write](../../Pelagia/storage/project_finalization.py#L1352) | Keep | `1` |
| `sha256` | `text` · required | Integrity digest of the bound content or manifest. [read](../../Pelagia/storage/project_finalization.py#L880) · [write](../../Pelagia/storage/project_finalization.py#L1352) | Keep | `<hex digest>` |
| `metadata` | `jsonb` · required · `'{}'::jsonb` | Batch-specific analysis metadata adjacent to typed array descriptor and content identity. [read](../../Pelagia/storage/project_finalization.py#L880) · [write](../../Pelagia/storage/project_finalization.py#L1352) | Keep | `{}` |
| `created_at` | `timestamp with time zone` · required · `now()` | Creation timestamp for ordering, provenance and record lifecycle. [read](../../Pelagia/storage/project_finalization.py#L880) | Keep | `2026-01-01T12:00:00Z` |

The bounded live probe returned zero rows. The examples describe the column types or likely contract shapes.

### project_analysis_points

Query-ready analysis coordinates and cluster attributes. Keep searchable access or verify a compact equivalent.

**Decision** Compact. **Allocated** 24.00 KiB. **Estimated live rows** 0. **Redacted rows** 0 distinct examples from bounded probes.

**Schema and runtime** [0061_project_asset_finalization.sql](../../Pelagia/storage/sql/migrations/0061_project_asset_finalization.sql#L129) · [Read · list_points](../../Pelagia/storage/project_finalization.py#L841) · [Write · publish_geometry_pca](../../Pelagia/storage/project_finalization.py#L1180)

**Primary key** `(product_id, observation_id)`

<details>
<summary>PostgreSQL constraints</summary>

- `CHECK ((cardinality(coordinates) > 0))`
- `FOREIGN KEY (finalization_id, observation_id, project_id) REFERENCES project_finalization_observations(finalization_id, observation_id, project_id) ON DELETE RESTRICT`
- `CHECK (((membership_strength IS NULL) OR ((membership_strength >= (0.0)::double precision) AND (membership_strength <= (1.0)::double precision))))`
- `PRIMARY KEY (product_id, observation_id)`
- `FOREIGN KEY (product_id, finalization_id, project_id) REFERENCES project_analysis_products(id, finalization_id, project_id) ON DELETE RESTRICT`

</details>

| Column | Production type and default | Use and evidence | Decision | Illustrative value |
| --- | --- | --- | --- | --- |
| `product_id` | `uuid` · required | Binds the descriptor or point to its owning analysis/canonical product. [read](../../Pelagia/storage/project_finalization.py#L841) · [write](../../Pelagia/storage/project_finalization.py#L1180) | Keep | `<UUID>` |
| `finalization_id` | `uuid` · required | Binds a frozen record or analysis product to its exact sealed project release. [write](../../Pelagia/storage/project_finalization.py#L1180) | Keep | `<UUID>` |
| `project_id` | `uuid` · required | Project ownership and isolation. Preserve the scoped join and lifecycle fence even where project membership can be inferred. [read](../../Pelagia/storage/project_finalization.py#L841) · [write](../../Pelagia/storage/project_finalization.py#L1180) | Keep | `<UUID>` |
| `observation_id` | `uuid` · required | Observation identity used for downstream selection, release or result binding. [read](../../Pelagia/storage/project_finalization.py#L841) · [write](../../Pelagia/storage/project_finalization.py#L1180) | Keep | `<UUID>` |
| `coordinates` | `double precision[]` · required | Coordinates in the analysis product's declared embedding/projection. [read](../../Pelagia/storage/project_finalization.py#L841) · [write](../../Pelagia/storage/project_finalization.py#L1180) | Keep | `[]` |
| `cluster_label` | `integer` · nullable | Assigned cluster labels for Review/analysis filtering in a released product. [read](../../Pelagia/storage/project_finalization.py#L841) · [write](../../Pelagia/storage/project_finalization.py#L1391) | Keep | `1` |
| `membership_strength` | `double precision` · nullable | Numeric confidence or strength attached to an analysis point’s cluster membership. [read](../../Pelagia/storage/project_finalization.py#L841) · [write](../../Pelagia/storage/project_finalization.py#L1391) | Keep | `1` |
| `created_at` | `timestamp with time zone` · required · `now()` | Creation timestamp for ordering, provenance and record lifecycle. | Keep | `2026-01-01T12:00:00Z` |

The bounded live probe returned zero rows. The examples describe the column types or likely contract shapes.

### explorer_experiments

Saved experiment identity and active revision.

**Decision** Keep. **Allocated** 32.00 KiB. **Estimated live rows** 0. **Redacted rows** 0 distinct examples from bounded probes.

**Schema and runtime** [schema.sql](../../Pelagia/storage/sql/schema.sql#L1114) · [0050_explorer_experiment_revisions.sql](../../Pelagia/storage/sql/migrations/0050_explorer_experiment_revisions.sql#L3) · [Read · add_revision](../../Pelagia/storage/explorer_experiments.py#L159) · [Write · create](../../Pelagia/storage/explorer_experiments.py#L109)

**Primary key** `(id)`

**Referenced by** [`explorer_experiment_revisions`](#explorer_experiment_revisions).

<details>
<summary>PostgreSQL constraints</summary>

- `FOREIGN KEY (current_revision_id, id, project_id) REFERENCES explorer_experiment_revisions(id, experiment_id, project_id) ON DELETE RESTRICT`
- `UNIQUE (id, project_id)`
- `CHECK (((length(TRIM(BOTH FROM name)) >= 1) AND (length(TRIM(BOTH FROM name)) <= 120)))`
- `PRIMARY KEY (id)`
- `FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE RESTRICT`
- `UNIQUE (project_id, name)`

</details>

| Column | Production type and default | Use and evidence | Decision | Illustrative value |
| --- | --- | --- | --- | --- |
| `id` | `uuid` · required · `gen_random_uuid()` | Stable identity of this row, used for API references, relationships or idempotent writes. [read](../../Pelagia/storage/explorer_experiments.py#L228) · [write](../../Pelagia/storage/explorer_experiments.py#L121) | Keep | `<UUID>` |
| `project_id` | `uuid` · required | Project ownership and isolation. Preserve the scoped join and lifecycle fence even where project membership can be inferred. [read](../../Pelagia/storage/explorer_experiments.py#L228) · [write](../../Pelagia/storage/explorer_experiments.py#L109) | Keep | `<UUID>` |
| `name` | `text` · required | Human-readable or contract-local name used for selection, display and export. [read](../../Pelagia/storage/explorer_experiments.py#L228) · [write](../../Pelagia/storage/explorer_experiments.py#L109) | Keep | `<text>` |
| `notes` | `text` · nullable | Operator or curator commentary preserved with the associated revision or decision. [read](../../Pelagia/storage/explorer_experiments.py#L310) · [write](../../Pelagia/storage/explorer_experiments.py#L109) | Keep | `<text>` |
| `current_revision_id` | `uuid` · nullable | Pointer to the active immutable revision, used directly by workflow reads. [read](../../Pelagia/storage/explorer_experiments.py#L281) · [write](../../Pelagia/storage/explorer_experiments.py#L121) | Keep | `<UUID>` |
| `created_by_user_id` | `text` · nullable | Stable creation actor, where known, for audit and authorization history. [write](../../Pelagia/storage/explorer_experiments.py#L109) | Keep | `<external ID>` |
| `created_by_username` | `text` · required | Human-readable creation actor at write time, retained for historical interpretation. [write](../../Pelagia/storage/explorer_experiments.py#L109) | Keep | `example-user` |
| `created_at` | `timestamp with time zone` · required · `now()` | Creation timestamp for ordering, provenance and record lifecycle. [read](../../Pelagia/storage/explorer_experiments.py#L270) | Keep | `2026-01-01T12:00:00Z` |
| `updated_at` | `timestamp with time zone` · required · `now()` | Latest mutable state timestamp, used for freshness, version checks or listing. [read](../../Pelagia/storage/explorer_experiments.py#L270) · [write](../../Pelagia/storage/explorer_experiments.py#L121) | Keep | `2026-01-01T12:00:00Z` |

The bounded live probe returned zero rows. The examples describe the column types or likely contract shapes.

### explorer_experiment_revisions

Versioned experiment definition, view state and provenance.

**Decision** Keep. **Allocated** 72.00 KiB. **Estimated live rows** 0. **Redacted rows** 0 distinct examples from bounded probes.

**Schema and runtime** [schema.sql](../../Pelagia/storage/sql/schema.sql#L1128) · [0050_explorer_experiment_revisions.sql](../../Pelagia/storage/sql/migrations/0050_explorer_experiment_revisions.sql#L17) · [Read · add_revision](../../Pelagia/storage/explorer_experiments.py#L166) · [Write · _insert_revision](../../Pelagia/storage/explorer_experiments.py#L257)

**Primary key** `(id)`

**Referenced by** [`explorer_experiments`](#explorer_experiments).

<details>
<summary>PostgreSQL constraints</summary>

- `CHECK ((jsonb_typeof(definition) = 'object'::text))`
- `CHECK ((definition_hash ~ '^[0-9a-f]{64}$'::text))`
- `FOREIGN KEY (experiment_id, project_id) REFERENCES explorer_experiments(id, project_id) ON DELETE RESTRICT`
- `UNIQUE (experiment_id, request_id)`
- `UNIQUE (experiment_id, revision_number)`
- `UNIQUE (id, experiment_id, project_id)`
- `PRIMARY KEY (id)`
- `CHECK (((request_id IS NULL) OR ((length(TRIM(BOTH FROM request_id)) >= 1) AND (length(TRIM(BOTH FROM request_id)) <= 128))))`
- `CHECK ((revision_number >= 1))`
- `CHECK ((jsonb_typeof(view_state) = 'object'::text))`

</details>

| Column | Production type and default | Use and evidence | Decision | Illustrative value |
| --- | --- | --- | --- | --- |
| `id` | `uuid` · required · `gen_random_uuid()` | Stable identity of this row, used for API references, relationships or idempotent writes. [read](../../Pelagia/storage/explorer_experiments.py#L281) | Keep | `<UUID>` |
| `experiment_id` | `uuid` · required | Identity or link for experiment within this record’s owning contract. [read](../../Pelagia/storage/explorer_experiments.py#L228) · [write](../../Pelagia/storage/explorer_experiments.py#L257) | Keep | `<UUID>` |
| `project_id` | `uuid` · required | Project ownership and isolation. Preserve the scoped join and lifecycle fence even where project membership can be inferred. [read](../../Pelagia/storage/explorer_experiments.py#L228) · [write](../../Pelagia/storage/explorer_experiments.py#L257) | Keep | `<UUID>` |
| `revision_number` | `integer` · required | Monotonically ordered revision within the parent entity. [read](../../Pelagia/storage/explorer_experiments.py#L228) · [write](../../Pelagia/storage/explorer_experiments.py#L257) | Keep | `1` |
| `definition` | `jsonb` · required | Definition for the experiment, vocabulary entry or parameter under review. [read](../../Pelagia/storage/explorer_experiments.py#L228) · [write](../../Pelagia/storage/explorer_experiments.py#L257) | Keep | `{"stages":["preprocessing","segmentation"]}` |
| `view_state` | `jsonb` · required · `'{}'::jsonb` | Saved Explorer presentation state needed to restore the experiment view. [read](../../Pelagia/storage/explorer_experiments.py#L228) · [write](../../Pelagia/storage/explorer_experiments.py#L257) | Keep | `{"active_stage":"segmentation"}` |
| `definition_hash` | `text` · required | Identity of the saved experiment definition used to compare revisions. [read](../../Pelagia/storage/explorer_experiments.py#L228) · [write](../../Pelagia/storage/explorer_experiments.py#L257) | Keep | `<text>` |
| `request_id` | `text` · nullable | Correlates and deduplicates an incoming operation under its owning scope. [read](../../Pelagia/storage/explorer_experiments.py#L228) · [write](../../Pelagia/storage/explorer_experiments.py#L257) | Keep | `<external ID>` |
| `created_by_user_id` | `text` · nullable | Stable creation actor, where known, for audit and authorization history. [read](../../Pelagia/storage/explorer_experiments.py#L228) · [write](../../Pelagia/storage/explorer_experiments.py#L257) | Keep | `<external ID>` |
| `created_by_username` | `text` · required | Human-readable creation actor at write time, retained for historical interpretation. [read](../../Pelagia/storage/explorer_experiments.py#L281) · [write](../../Pelagia/storage/explorer_experiments.py#L257) | Keep | `example-user` |
| `created_at` | `timestamp with time zone` · required · `now()` | Creation timestamp for ordering, provenance and record lifecycle. [read](../../Pelagia/storage/explorer_experiments.py#L281) | Keep | `2026-01-01T12:00:00Z` |

The bounded live probe returned zero rows. The examples describe the column types or likely contract shapes.

### export_artifacts

Export request, manifest, integrity, expiry and filesystem location. Expire generated files independently of scientific inputs.

**Decision** Expire. **Allocated** 48.00 KiB. **Estimated live rows** 0. **Redacted rows** 0 distinct examples from bounded probes.

**Schema and runtime** [0024_export_bundles.sql](../../Pelagia/storage/sql/migrations/0024_export_bundles.sql#L4) · [Read · submit_geometry](../../Pelagia/storage/selection_exports.py#L67) · [Write · submit_geometry](../../Pelagia/storage/selection_exports.py#L50)

**Primary key** `(id)`

<details>
<summary>PostgreSQL constraints</summary>

- `FOREIGN KEY (job_id) REFERENCES processing_jobs(id) ON DELETE SET NULL`
- `UNIQUE (job_id)`
- `PRIMARY KEY (id)`
- `FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE RESTRICT`
- `FOREIGN KEY (requested_by_user_id) REFERENCES users(id) ON DELETE SET NULL`
- `CHECK (((size_bytes IS NULL) OR (size_bytes >= 0)))`
- `CHECK ((status = ANY (ARRAY['queued'::text, 'working'::text, 'succeeded'::text, 'failed'::text, 'cancelled'::text, 'expired'::text])))`

</details>

| Column | Production type and default | Use and evidence | Decision | Illustrative value |
| --- | --- | --- | --- | --- |
| `id` | `uuid` · required · `uuidv7()` | Stable identity of this row, used for API references, relationships or idempotent writes. [read](../../Pelagia/storage/project_archive_inventory.py#L457) · [write](../../Pelagia/storage/selection_exports.py#L93) | Keep | `<UUID>` |
| `project_id` | `uuid` · required | Project ownership and isolation. Preserve the scoped join and lifecycle fence even where project membership can be inferred. [read](../../Pelagia/storage/project_archive_inventory.py#L457) · [write](../../Pelagia/storage/selection_exports.py#L50) | Keep | `<UUID>` |
| `job_id` | `uuid` · nullable | Queue/job identity for traceability, status or join to initiating work. [read](../../Pelagia/storage/postgres.py#L13521) · [write](../../Pelagia/storage/selection_exports.py#L93) | Keep | `<UUID>` |
| `requested_by_user_id` | `uuid` · nullable | Stable requesting actor used for authorization and operation provenance. [read](../../Pelagia/storage/postgres.py#L13521) · [write](../../Pelagia/storage/selection_exports.py#L50) | Keep | `<UUID>` |
| `requested_by_username` | `text` · nullable | Historical request actor label for display and audit. [read](../../Pelagia/storage/postgres.py#L13521) · [write](../../Pelagia/storage/selection_exports.py#L50) | Keep | `example-user` |
| `status` | `text` · required · `'queued'::text` | Lifecycle state consulted by the module for eligibility, progress, history or display. [read](../../Pelagia/storage/postgres.py#L13521) | Keep | `queued` |
| `request` | `jsonb` · required · `'{}'::jsonb` | Accepted request body or declared selection intent, used for replay/idempotency. [read](../../Pelagia/storage/selection_exports.py#L67) · [write](../../Pelagia/storage/selection_exports.py#L50) | Keep | `{"format":"zip"}` |
| `manifest` | `jsonb` · nullable | Versioned description of content, contract and provenance for the owning output. | Keep | `{"files":[]}` |
| `snapshot_at` | `timestamp with time zone` · nullable | Timestamp of snapshot for ordering, freshness or audit. [read](../../Pelagia/storage/postgres.py#L13521) | Keep | `2026-01-01T12:00:00Z` |
| `artifact_path` | `text` · nullable | Generated or registered artifact locator used for downloads and housekeeping. [read](../../Pelagia/storage/project_archive_inventory.py#L457) | Keep | `<locator>` |
| `artifact_sha256` | `text` · nullable | Content digest used to verify the artifact at its registered location. [read](../../Pelagia/storage/project_archive_inventory.py#L457) | Keep | `<hex digest>` |
| `size_bytes` | `bigint` · nullable | Source/artifact byte length used for integrity, transport or operator display. [read](../../Pelagia/storage/project_archive_inventory.py#L457) | Keep | `1` |
| `expires_at` | `timestamp with time zone` · nullable | Time boundary after which the session or generated artifact is unusable. [read](../../Pelagia/storage/postgres.py#L13521) · [write](../../Pelagia/storage/postgres.py#L13468) | Keep | `2026-01-01T12:00:00Z` |
| `failure_message` | `text` · nullable | Human-readable reason the operation failed. [read](../../Pelagia/storage/postgres.py#L13521) | Keep | `<text>` |
| `created_at` | `timestamp with time zone` · required · `now()` | Creation timestamp for ordering, provenance and record lifecycle. [read](../../Pelagia/storage/postgres.py#L13521) | Keep | `2026-01-01T12:00:00Z` |
| `started_at` | `timestamp with time zone` · nullable | Execution start timestamp used to measure progress and maintain lifecycle history. [read](../../Pelagia/storage/postgres.py#L13521) | Keep | `2026-01-01T12:00:00Z` |
| `completed_at` | `timestamp with time zone` · nullable | Time the work unit or record reached its completed state. [read](../../Pelagia/storage/postgres.py#L13521) | Keep | `2026-01-01T12:00:00Z` |
| `updated_at` | `timestamp with time zone` · required · `now()` | Latest mutable state timestamp, used for freshness, version checks or listing. [read](../../Pelagia/storage/postgres.py#L13521) | Keep | `2026-01-01T12:00:00Z` |
| `input_snapshot` | `jsonb` · nullable | Frozen input values for reproducible historical reads. [write](../../Pelagia/storage/postgres.py#L13468) | Keep historical | `{"selection_id":"<selection UUID>"}` |
| `estimate` | `jsonb` · nullable | Preflight export size/coverage estimates for operator feedback. [write](../../Pelagia/storage/selection_exports.py#L50) | Keep | `{"byte_count":120000}` |
| `progress` | `jsonb` · required · `'{}'::jsonb` | Mutable operator-facing progress, counters or wait context. | Keep | `{"completed":1,"total":4}` |
| `attempts` | `jsonb` · required · `'[]'::jsonb` | Recorded export attempt history for recovery and diagnosis. | Keep | `[]` |

The bounded live probe returned zero rows. The examples describe the column types or likely contract shapes.

## Registry and interchange detail

### registry_workspaces

Workspace/dataset revision identity and contract metadata.

**Decision** Keep. **Allocated** 96.00 KiB. **Estimated live rows** 1. **Redacted rows** 2 distinct examples from bounded probes.

**Schema and runtime** [0006_registry_workspaces.sql](../../Pelagia/storage/sql/migrations/0006_registry_workspaces.sql#L6) · [Read · snapshot_sqlite_workspace](../../Pelagia/services/registry_download.py#L17) · [Write · create_blank_workspace](../../Pelagia/services/registry_workspace_transfer.py#L97)

**Primary key** `(id)`

**Referenced by** [`registry_annotations`](#registry_annotations), [`registry_assets`](#registry_assets), [`registry_contract_records`](#registry_contract_records), [`registry_dataset_events`](#registry_dataset_events), [`registry_descriptor_annotations`](#registry_descriptor_annotations), [`registry_descriptors`](#registry_descriptors), [`registry_evidence_arrays`](#registry_evidence_arrays), [`registry_inference_runs`](#registry_inference_runs), [`registry_items`](#registry_items), [`registry_labels`](#registry_labels), [`registry_mask_annotations`](#registry_mask_annotations), [`registry_model_evidence`](#registry_model_evidence), [`registry_reviews`](#registry_reviews).

<details>
<summary>PostgreSQL constraints</summary>

- `CHECK ((dataset_type = ANY (ARRAY['classification'::text, 'mask_refinement'::text])))`
- `PRIMARY KEY (id)`
- `FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE`
- `UNIQUE (project_id, owner_username, dataset_id, revision_id)`
- `CHECK ((status = ANY (ARRAY['loading'::text, 'loaded'::text, 'exporting'::text, 'failed'::text, 'purged'::text])))`

</details>

| Column | Production type and default | Use and evidence | Decision | Production example |
| --- | --- | --- | --- | --- |
| `id` | `uuid` · required · `gen_random_uuid()` | Stable identity of this row, used for API references, relationships or idempotent writes. [read](../../Pelagia/services/registry_workspace_transfer.py#L64) · [write](../../Pelagia/services/registry_workspace_transfer.py#L101) | Keep | `<uuid 932>` |
| `project_id` | `uuid` · required | Project ownership and isolation. Preserve the scoped join and lifecycle fence even where project membership can be inferred. [read](../../Pelagia/services/registry_workspace.py#L147) · [write](../../Pelagia/services/registry_workspace_transfer.py#L97) | Keep | `<uuid 337>` |
| `owner_username` | `text` · required | Workspace owner attribution as recorded by the Registry. [read](../../Pelagia/services/registry_workspace.py#L181) · [write](../../Pelagia/services/registry_workspace_transfer.py#L97) | Keep | `<text 6 chars>` |
| `dataset_id` | `text` · required | Portable dataset identity, separate from the local workspace. [read](../../Pelagia/services/registry_workspace_transfer.py#L64) · [write](../../Pelagia/services/registry_workspace_transfer.py#L101) | Keep | `<uuid 963>` |
| `revision_id` | `text` · required | Portable dataset revision identity. [read](../../Pelagia/services/registry_workspace_transfer.py#L64) · [write](../../Pelagia/services/registry_workspace_transfer.py#L101) | Keep | `<uuid 964>` |
| `parent_revision_id` | `text` · nullable | Identity or link for parent revision within this record’s owning contract. [read](../../Pelagia/services/registry_workspace_transfer.py#L64) · [write](../../Pelagia/services/registry_workspace_transfer.py#L101) | Keep | NULL in sample |
| `dataset_type` | `text` · required | Portable dataset category used to route Registry/interchange validation. [read](../../Pelagia/services/registry_workspace_transfer.py#L64) · [write](../../Pelagia/services/registry_workspace_transfer.py#L101) | Keep | `classification` |
| `name` | `text` · required | Human-readable or contract-local name used for selection, display and export. [read](../../Pelagia/services/registry_workspace_transfer.py#L64) · [write](../../Pelagia/services/registry_workspace_transfer.py#L101) | Keep | `<text 23 chars>` |
| `title` | `text` · nullable | Portable display title from the dataset contract. [read](../../Pelagia/services/registry_workspace_transfer.py#L64) · [write](../../Pelagia/services/registry_workspace_transfer.py#L101) | Keep | NULL in sample |
| `description` | `text` · nullable | Free-form human-readable description of the entity or field. [read](../../Pelagia/services/registry_workspace_transfer.py#L64) · [write](../../Pelagia/services/registry_workspace_transfer.py#L101) | Keep | NULL in sample |
| `dataset_version` | `text` · nullable | Version of dataset used to interpret or validate recorded inputs and outputs. [read](../../Pelagia/services/registry_workspace_transfer.py#L64) · [write](../../Pelagia/services/registry_workspace_transfer.py#L101) | Keep | NULL in sample |
| `dataset_lifecycle` | `text` · required | Publication lifecycle value from the original portable dataset. [read](../../Pelagia/services/registry_workspace_transfer.py#L64) · [write](../../Pelagia/services/registry_workspace_transfer.py#L101) | Keep | `working` |
| `contract_schema_name` | `text` · required | Portable contract identifier used with the schema version for decoding. [write](../../Pelagia/services/registry_workspace_transfer.py#L101) | Keep | `<text 22 chars>` |
| `contract_schema_version` | `text` · required | Version of contract schema used to interpret or validate recorded inputs and outputs. [read](../../Pelagia/services/registry_workspace_transfer.py#L64) · [write](../../Pelagia/services/registry_workspace_transfer.py#L101) | Keep | `<text 5 chars>` |
| `source_path` | `text` · required | Original source locator used for registration/import and reconstruction where available. [read](../../Pelagia/services/registry_workspace_transfer.py#L64) · [write](../../Pelagia/services/registry_workspace_transfer.py#L101) | Keep | `<text 68 chars>` |
| `source_sha256` | `text` · required | Integrity digest of source for equality and verification. [read](../../Pelagia/storage/project_archive_inventory.py#L440) · [write](../../Pelagia/services/registry_workspace_transfer.py#L101) | Keep | `<hex 64 chars>` |
| `source_size_bytes` | `bigint` · required | Frozen source length, used with the checksum when validating acquisition or transfer identity. [read](../../Pelagia/services/registry_workspace_transfer.py#L64) · [write](../../Pelagia/services/registry_workspace_transfer.py#L101) | Keep | `168665088` |
| `status` | `text` · required · `'loaded'::text` | Lifecycle state consulted by the module for eligibility, progress, history or display. [read](../../Pelagia/services/registry_workspace_transfer.py#L64) · [write](../../Pelagia/services/registry_workspace_transfer.py#L101) | Keep | `loaded` |
| `is_active` | `boolean` · required · `true` | Is active flag in the owning workflow. See table constraints and callers for transitions. [read](../../Pelagia/services/registry_workspace_transfer.py#L64) · [write](../../Pelagia/services/registry_workspace_transfer.py#L97) | Keep | `true` |
| `dirty_at` | `timestamp with time zone` · nullable | Timestamp of dirty for ordering, freshness or audit. [read](../../Pelagia/services/registry_workspace_transfer.py#L64) · [write](../../Pelagia/services/registry_workspace_transfer.py#L101) | Keep | `2026-11-20T<time>` |
| `loaded_at` | `timestamp with time zone` · required · `now()` | Timestamp of loaded for ordering, freshness or audit. [read](../../Pelagia/services/registry_workspace_transfer.py#L64) | Keep | `2026-11-02T<time>` |
| `exported_at` | `timestamp with time zone` · nullable | Timestamp of exported for ordering, freshness or audit. [read](../../Pelagia/services/registry_workspace_transfer.py#L64) · [write](../../Pelagia/services/registry_transfer.py#L1299) | Keep | NULL in sample |
| `last_export_path` | `text` · nullable | Most recent export location recorded by the workspace. [read](../../Pelagia/services/registry_workspace_transfer.py#L64) · [write](../../Pelagia/services/registry_transfer.py#L1299) | Keep | NULL in sample |
| `last_export_sha256` | `text` · nullable | Integrity digest of last export for equality and verification. [read](../../Pelagia/storage/project_archive_inventory.py#L445) · [write](../../Pelagia/services/registry_transfer.py#L1299) | Keep | NULL in sample |
| `last_export_operation_id` | `text` · nullable | Identity or link for last export operation within this record’s owning contract. [write](../../Pelagia/services/registry_transfer.py#L1299) | Keep | NULL in sample |
| `metadata` | `jsonb` · required · `'{}'::jsonb` | Extensible attributes interpreted by the owning code and archive/export paths. Inspect per-table sample keys before promoting or retiring any key. [write](../../Pelagia/services/registry_workspace_transfer.py#L101) | Keep | `{"<extension key 1>":{"<extension key 1>":"<object with 5 keys>"}}` |

<details>
<summary>Redacted production row excerpt 1</summary>

```json
{
  "id": "<uuid 932>",
  "project_id": "<uuid 337>",
  "owner_username": "<text 6 chars>",
  "dataset_id": "<uuid 963>",
  "metadata": {
    "<extension key 1>": "<object with 1 keys>"
  }
}
```

</details>

### registry_assets

Asset identity and provenance with inline legacy payload or external/store reference. Prefer one authoritative byte location.

**Decision** Tier. **Allocated** 19.01 MiB. **Estimated live rows** 27,934. **Redacted rows** 10 distinct examples from bounded probes.

**Schema and runtime** [0006_registry_workspaces.sql](../../Pelagia/storage/sql/migrations/0006_registry_workspaces.sql#L42) · [Read · _selected_source_items](../../Pelagia/services/registry_workspace_transfer.py#L127) · [Write · migrate_asset_payloads_to_hot_storage](../../Pelagia/services/registry_workspace.py#L167)

**Primary key** `(workspace_id, asset_id)`

<details>
<summary>PostgreSQL constraints</summary>

- `PRIMARY KEY (workspace_id, asset_id)`
- `FOREIGN KEY (workspace_id) REFERENCES registry_workspaces(id) ON DELETE CASCADE`

</details>

| Column | Production type and default | Use and evidence | Decision | Production example |
| --- | --- | --- | --- | --- |
| `workspace_id` | `uuid` · required | Binds a Registry record to its workspace/dataset revision and project through the parent. [read](../../Pelagia/services/registry_workspace_transfer.py#L127) · [write](../../Pelagia/services/registry_workspace.py#L167) | Keep | `<uuid 932>` |
| `asset_id` | `text` · required | Binds the row to the input/raw asset for lookup, coverage or project scope. [read](../../Pelagia/services/registry_workspace_transfer.py#L127) · [write](../../Pelagia/services/registry_workspace.py#L167) | Keep | `<uuid 953>` |
| `content_sha256` | `text` · required | Digest of exact archived or portable payload bytes for integrity and lookup. [read](../../Pelagia/services/registry_workspace_transfer.py#L127) · [write](../../Pelagia/services/registry_transfer.py#L233) | Keep | `<hex 64 chars>` |
| `payload` | `bytea` · nullable | Legacy inline image or mask bytes. Verify external and content-addressed paths preserve portability before retiring inline storage. [read](../../Pelagia/services/registry_workspace.py#L147) · [write](../../Pelagia/services/registry_workspace.py#L167) | Tier candidate | NULL in sample |
| `external_uri` | `text` · nullable | External or historical asset reference. Preserve availability and checksum semantics when moving to managed payload storage. [read](../../Pelagia/storage/project_archive_inventory.py#L450) · [write](../../Pelagia/services/registry_transfer.py#L233) | Keep compatibility | NULL in sample |
| `encoding` | `text` · required | Codec used to encode/decode the underlying bytes. [read](../../Pelagia/services/registry_workspace.py#L753) · [write](../../Pelagia/services/registry_transfer.py#L233) | Keep | `png` |
| `media_type` | `text` · nullable | MIME type associated with an asset/evidence payload. [read](../../Pelagia/services/registry_workspace.py#L753) · [write](../../Pelagia/services/registry_transfer.py#L233) | Keep | `<text 9 chars>` |
| `shape` | `jsonb` · nullable | Array dimensions required to reconstruct or validate the payload. [read](../../Pelagia/services/registry_workspace_transfer.py#L127) · [write](../../Pelagia/services/registry_transfer.py#L233) | Keep | `[128,128]` |
| `dtype` | `text` · nullable | Numerical element type required to interpret a typed payload. [read](../../Pelagia/services/registry_workspace.py#L911) · [write](../../Pelagia/services/registry_transfer.py#L233) | Keep | NULL in sample |
| `original_filename` | `text` · nullable | Original display filename preserved across portable storage and re-export. [write](../../Pelagia/services/registry_transfer.py#L233) | Keep | `<text 63 chars>` |
| `metadata` | `jsonb` · required · `'{}'::jsonb` | Extensible attributes interpreted by the owning code and archive/export paths. Inspect per-table sample keys before promoting or retiring any key. [write](../../Pelagia/services/registry_transfer.py#L233) | Keep | `{"<extension key 1>":"<text 1 chars>"}` |
| `created_at` | `text` · required | Creation timestamp for ordering, provenance and record lifecycle. [write](../../Pelagia/services/registry_transfer.py#L233) | Keep | `2026-10-15T<time>` |
| `payload_ref` | `text` · nullable | Content-addressed managed asset bytes separate from the original external locator. [read](../../Pelagia/services/registry_workspace.py#L147) · [write](../../Pelagia/services/registry_workspace.py#L167) | Keep | `<hex 64 chars>` |
| `payload_bytes` | `bigint` · nullable | Payload plane/output. Encoded byte length used for integrity, transfer or storage accounting. [read](../../Pelagia/storage/project_archive_inventory.py#L352) · [write](../../Pelagia/services/registry_workspace.py#L167) | Keep | `4647` |

<details>
<summary>Redacted production row excerpt 1</summary>

```json
{
  "workspace_id": "<uuid 932>",
  "asset_id": "<uuid 953>",
  "content_sha256": "<hex 64 chars>",
  "payload": null,
  "shape": [
    128,
    128
  ],
  "metadata": {
    "<extension key 1>": "<text 1 chars>"
  }
}
```

</details>

### registry_items

Dataset item order, source key, weight, assets and coordinate metadata.

**Decision** Keep. **Allocated** 50.38 MiB. **Estimated live rows** 27,934. **Redacted rows** 10 distinct examples from bounded probes.

**Schema and runtime** [0006_registry_workspaces.sql](../../Pelagia/storage/sql/migrations/0006_registry_workspaces.sql#L58) · [Read · _workspace_response](../../Pelagia/services/registry_workspace_transfer.py#L64) · [Write · _load_items](../../Pelagia/services/registry_transfer.py#L275)

**Primary key** `(workspace_id, item_id)`

<details>
<summary>PostgreSQL constraints</summary>

- `CHECK (((bbox_x IS NULL) OR ((bbox_x >= crop_bbox_x) AND (bbox_y >= crop_bbox_y) AND ((bbox_x + bbox_w) <= (crop_bbox_x + crop_bbox_w)) AND ((bbox_y + bbox_h) <= (crop_bbox_y + crop_bbox_h)))))`
- `CHECK ((((bbox_x IS NULL) AND (bbox_y IS NULL) AND (bbox_w IS NULL) AND (bbox_h IS NULL) AND (crop_bbox_x IS NULL) AND (crop_bbox_y IS NULL) AND (crop_bbox_w IS NULL) AND (crop_bbox_h IS NULL)) OR ((bbox_x IS NOT NULL) AND (bbox_y IS NOT NULL) AND (bbox_w > 0) AND (bbox_h > 0) AND (crop_bbox_x IS NOT NULL) AND (crop_bbox_y IS NOT NULL) AND (crop_bbox_w > 0) AND (crop_bbox_h > 0))))`
- `PRIMARY KEY (workspace_id, item_id)`
- `FOREIGN KEY (workspace_id) REFERENCES registry_workspaces(id) ON DELETE CASCADE`
- `UNIQUE (workspace_id, source_key)`

</details>

| Column | Production type and default | Use and evidence | Decision | Production example |
| --- | --- | --- | --- | --- |
| `workspace_id` | `uuid` · required | Binds a Registry record to its workspace/dataset revision and project through the parent. [read](../../Pelagia/services/registry_workspace_transfer.py#L64) · [write](../../Pelagia/services/registry_transfer.py#L275) | Keep | `<uuid 932>` |
| `item_id` | `text` · required | Dataset item or inference item identity, scoped by its parent workspace/batch. [read](../../Pelagia/services/registry_generation.py#L81) · [write](../../Pelagia/services/registry_transfer.py#L275) | Keep | `<uuid 973>` |
| `ordinal` | `bigint` · required | Stable sequence position within the parent record or artifact. [read](../../Pelagia/services/registry_workspace_transfer.py#L127) · [write](../../Pelagia/services/registry_transfer.py#L275) | Keep | `736` |
| `sample_weight` | `double precision` · nullable | Registry item weight consumed by dataset export/training contracts. [write](../../Pelagia/services/registry_transfer.py#L275) | Keep | NULL in sample |
| `source_key` | `text` · nullable | Stable origin/reuse key, used for deduplication or source correspondence. [read](../../Pelagia/services/registry_generation.py#L81) · [write](../../Pelagia/services/registry_transfer.py#L275) | Keep | `<text 79 chars>` |
| `image_asset_id` | `text` · required | Identity or link for image asset within this record’s owning contract. [read](../../Pelagia/services/registry_workspace_transfer.py#L127) · [write](../../Pelagia/services/registry_transfer.py#L275) | Keep | `<uuid 974>` |
| `candidate_mask_asset_id` | `text` · nullable | Identity or link for candidate mask asset within this record’s owning contract. [read](../../Pelagia/services/registry_workspace.py#L855) · [write](../../Pelagia/services/registry_transfer.py#L275) | Keep | NULL in sample |
| `metadata` | `jsonb` · required · `'{}'::jsonb` | Extensible attributes interpreted by the owning code and archive/export paths. Inspect per-table sample keys before promoting or retiring any key. [read](../../Pelagia/services/registry_transfer.py#L493) · [write](../../Pelagia/services/registry_transfer.py#L275) | Keep | `{"import_id":"<uuid 931>","class_name":"<text 14 chars>","class_index":2,"<extension key 1>":"<text 1 chars>","<extension key 2>":[44,44],"<extension key 3>":"<text 8 chars>","content_sha256":"<hex 64 chars>","source_encoding":"png","…":"<2 more keys>"}` |
| `created_at` | `text` · required | Creation timestamp for ordering, provenance and record lifecycle. [write](../../Pelagia/services/registry_transfer.py#L275) | Keep | `2026-10-15T<time>` |
| `updated_at` | `text` · required | Latest mutable state timestamp, used for freshness, version checks or listing. [write](../../Pelagia/services/registry_transfer.py#L275) | Keep | `2026-10-15T<time>` |
| `coordinate_space` | `text` · nullable | Declares whether geometry is expressed relative to the source frame, ROI crop or another coordinate system. [write](../../Pelagia/services/registry_transfer.py#L275) | Keep | `image_pixels` |
| `bbox_x` | `integer` · nullable | Pixel left x coordinate of the object bounding box. Keep separate coordinate and geometry semantics. [write](../../Pelagia/services/registry_transfer.py#L275) | Keep | `0` |
| `bbox_y` | `integer` · nullable | Pixel top y coordinate of the object bounding box. Keep separate coordinate and geometry semantics. [write](../../Pelagia/services/registry_transfer.py#L275) | Keep | `0` |
| `bbox_w` | `integer` · nullable | Pixel width of the object bounding box. Keep separate coordinate and geometry semantics. [write](../../Pelagia/services/registry_transfer.py#L275) | Keep | `44` |
| `bbox_h` | `integer` · nullable | Pixel height of the object bounding box. Keep separate coordinate and geometry semantics. [write](../../Pelagia/services/registry_transfer.py#L275) | Keep | `44` |
| `crop_bbox_x` | `integer` · nullable | Pixel left x coordinate of the actual stored crop. Keep separate coordinate and geometry semantics. [write](../../Pelagia/services/registry_transfer.py#L275) | Keep | `0` |
| `crop_bbox_y` | `integer` · nullable | Pixel top y coordinate of the actual stored crop. Keep separate coordinate and geometry semantics. [write](../../Pelagia/services/registry_transfer.py#L275) | Keep | `0` |
| `crop_bbox_w` | `integer` · nullable | Pixel width of the actual stored crop. Keep separate coordinate and geometry semantics. [write](../../Pelagia/services/registry_transfer.py#L275) | Keep | `44` |
| `crop_bbox_h` | `integer` · nullable | Pixel height of the actual stored crop. Keep separate coordinate and geometry semantics. [write](../../Pelagia/services/registry_transfer.py#L275) | Keep | `44` |
| `spatial_metadata` | `jsonb` · required · `'{}'::jsonb` | Additional coordinate-space and provenance fields used for workspace round trips. [write](../../Pelagia/services/registry_transfer.py#L275) | Keep | `{"fallback":"<text 31 chars>","<extension key 1>":"<text 38 chars>","<extension key 2>":true}` |

<details>
<summary>Redacted production row excerpt 1</summary>

```json
{
  "workspace_id": "<uuid 932>",
  "item_id": "<uuid 973>",
  "ordinal": 736,
  "sample_weight": null,
  "metadata": {
    "import_id": "<uuid 931>",
    "class_name": "<text 14 chars>",
    "class_index": 2,
    "<extension key 1>": "<text 1 chars>",
    "…": "<6 more keys>"
  },
  "spatial_metadata": {
    "fallback": "<text 31 chars>",
    "<extension key 1>": "<text 38 chars>",
    "<extension key 2>": true
  }
}
```

</details>

### registry_labels

Workspace label hierarchy and class index.

**Decision** Keep. **Allocated** 200.00 KiB. **Estimated live rows** 170. **Redacted rows** 6 distinct examples from bounded probes.

**Schema and runtime** [0006_registry_workspaces.sql](../../Pelagia/storage/sql/migrations/0006_registry_workspaces.sql#L73) · [Read · states](../../Pelagia/services/registry_workspace_transfer.py#L156) · [Write · _load_labels_and_annotations](../../Pelagia/services/registry_transfer.py#L308)

**Primary key** `(workspace_id, label_id)`

<details>
<summary>PostgreSQL constraints</summary>

- `CHECK ((origin = ANY (ARRAY['classification'::text, 'workspace'::text])))`
- `PRIMARY KEY (workspace_id, label_id)`
- `FOREIGN KEY (workspace_id) REFERENCES registry_workspaces(id) ON DELETE CASCADE`
- `UNIQUE (workspace_id, origin, name)`

</details>

| Column | Production type and default | Use and evidence | Decision | Production example |
| --- | --- | --- | --- | --- |
| `workspace_id` | `uuid` · required | Binds a Registry record to its workspace/dataset revision and project through the parent. [read](../../Pelagia/services/registry_workspace_transfer.py#L156) · [write](../../Pelagia/services/registry_transfer.py#L308) | Keep | `<uuid 932>` |
| `label_id` | `text` · required | Classification/curation label identity used by Review, Registry or interchange. [read](../../Pelagia/services/registry_workspace_transfer.py#L156) · [write](../../Pelagia/services/registry_transfer.py#L308) | Keep | `<uuid 945>` |
| `origin` | `text` · required | Producer/source category explaining how a portable record or assertion was created. [read](../../Pelagia/services/registry_workspace_transfer.py#L156) · [write](../../Pelagia/services/registry_transfer.py#L308) | Keep | `classification` |
| `class_index` | `integer` · nullable | Class ordinal in the owning model or workspace catalog. [read](../../Pelagia/services/registry_workspace.py#L374) · [write](../../Pelagia/services/registry_transfer.py#L308) | Keep | `0` |
| `name` | `text` · required | Human-readable or contract-local name used for selection, display and export. [read](../../Pelagia/services/registry_workspace_transfer.py#L156) · [write](../../Pelagia/services/registry_transfer.py#L308) | Keep | `<text 9 chars>` |
| `display_name` | `text` · nullable | Human-readable text independent of the stable key. [read](../../Pelagia/services/registry_workspace.py#L248) · [write](../../Pelagia/services/registry_transfer.py#L308) | Keep | NULL in sample |
| `parent_label_id` | `text` · nullable | Identity or link for parent label within this record’s owning contract. [write](../../Pelagia/services/registry_transfer.py#L308) | Keep | NULL in sample |
| `rank` | `text` · nullable | Order within a taxonomy or ranked evidence list. [write](../../Pelagia/services/registry_transfer.py#L308) | Keep | NULL in sample |
| `description` | `text` · nullable | Free-form human-readable description of the entity or field. [write](../../Pelagia/services/registry_transfer.py#L308) | Keep | NULL in sample |
| `metadata` | `jsonb` · required · `'{}'::jsonb` | Extensible attributes interpreted by the owning code and archive/export paths. Inspect per-table sample keys before promoting or retiring any key. [read](../../Pelagia/services/registry_workspace.py#L738) · [write](../../Pelagia/services/registry_transfer.py#L308) | Keep | `{}` |
| `created_at` | `text` · nullable | Creation timestamp for ordering, provenance and record lifecycle. [write](../../Pelagia/services/registry_transfer.py#L308) | Keep | NULL in sample |
| `deprecated_at` | `text` · nullable | Timestamp of deprecated for ordering, freshness or audit. [read](../../Pelagia/services/registry_workspace.py#L341) · [write](../../Pelagia/services/registry_transfer.py#L308) | Keep | NULL in sample |

<details>
<summary>Redacted production row excerpt 1</summary>

```json
{
  "workspace_id": "<uuid 932>",
  "label_id": "<uuid 945>",
  "origin": "classification",
  "class_index": 0,
  "metadata": {}
}
```

</details>

### registry_annotations

Versioned workspace annotation and current-state lineage.

**Decision** Keep. **Allocated** 25.86 MiB. **Estimated live rows** 27,938. **Redacted rows** 10 distinct examples from bounded probes.

**Schema and runtime** [0006_registry_workspaces.sql](../../Pelagia/storage/sql/migrations/0006_registry_workspaces.sql#L90) · [Read · _workspace_response](../../Pelagia/services/registry_workspace_transfer.py#L64) · [Write · _load_labels_and_annotations](../../Pelagia/services/registry_transfer.py#L325)

**Primary key** `(workspace_id, annotation_id)`

<details>
<summary>PostgreSQL constraints</summary>

- `CHECK ((origin = ANY (ARRAY['classification'::text, 'workspace'::text])))`
- `PRIMARY KEY (workspace_id, annotation_id)`
- `FOREIGN KEY (workspace_id) REFERENCES registry_workspaces(id) ON DELETE CASCADE`

</details>

| Column | Production type and default | Use and evidence | Decision | Production example |
| --- | --- | --- | --- | --- |
| `workspace_id` | `uuid` · required | Binds a Registry record to its workspace/dataset revision and project through the parent. [read](../../Pelagia/services/registry_workspace_transfer.py#L64) · [write](../../Pelagia/services/registry_transfer.py#L325) | Keep | `<uuid 932>` |
| `annotation_id` | `text` · required | Stable annotation identity or link to the exact reviewed/frozen assertion. [read](../../Pelagia/services/registry_workspace_transfer.py#L156) · [write](../../Pelagia/services/registry_transfer.py#L325) | Keep | `<uuid 933>` |
| `item_id` | `text` · required | Dataset item or inference item identity, scoped by its parent workspace/batch. [read](../../Pelagia/services/registry_workspace_transfer.py#L64) · [write](../../Pelagia/services/registry_transfer.py#L325) | Keep | `<uuid 929>` |
| `label_id` | `text` · required | Classification/curation label identity used by Review, Registry or interchange. [read](../../Pelagia/services/registry_workspace_transfer.py#L156) · [write](../../Pelagia/services/registry_transfer.py#L325) | Keep | `<uuid 930>` |
| `origin` | `text` · required | Producer/source category explaining how a portable record or assertion was created. [read](../../Pelagia/services/registry_transfer.py#L1037) · [write](../../Pelagia/services/registry_transfer.py#L325) | Keep | `classification` |
| `created_at` | `text` · required | Creation timestamp for ordering, provenance and record lifecycle. [read](../../Pelagia/services/registry_workspace.py#L738) · [write](../../Pelagia/services/registry_transfer.py#L325) | Keep | `2026-10-15T<time>` |
| `annotator` | `text` · nullable | Original annotator identity preserved in the imported or exported contract. [write](../../Pelagia/services/registry_transfer.py#L325) | Keep | NULL in sample |
| `method` | `text` · nullable | Producer method or algorithm used to interpret the scientific output or human assertion. [write](../../Pelagia/services/registry_transfer.py#L325) | Keep | `<text 13 chars>` |
| `confidence` | `double precision` · nullable | Confidence from the inference result, available for typed filtering, evidence display or export. [write](../../Pelagia/services/registry_transfer.py#L325) | Keep | NULL in sample |
| `status` | `text` · required | Lifecycle state consulted by the module for eligibility, progress, history or display. [read](../../Pelagia/services/registry_workspace_transfer.py#L64) · [write](../../Pelagia/services/registry_transfer.py#L325) | Keep | `accepted` |
| `is_current` | `boolean` · required | Current-row marker allowing historical rows to remain queryable. [read](../../Pelagia/services/registry_workspace_transfer.py#L64) · [write](../../Pelagia/services/registry_transfer.py#L325) | Keep | `true` |
| `parent_annotation_id` | `text` · nullable | Previous annotation assertion in version history. [write](../../Pelagia/services/registry_transfer.py#L325) | Keep | NULL in sample |
| `parameters` | `jsonb` · required · `'{}'::jsonb` | Method settings for creating the annotation or importing its original provenance. [write](../../Pelagia/services/registry_transfer.py#L325) | Keep | `{}` |
| `notes` | `text` · nullable | Operator or curator commentary preserved with the associated revision or decision. [write](../../Pelagia/services/registry_transfer.py#L325) | Keep | NULL in sample |
| `metadata` | `jsonb` · required · `'{}'::jsonb` | Extensible attributes interpreted by the owning code and archive/export paths. Inspect per-table sample keys before promoting or retiring any key. [read](../../Pelagia/services/registry_workspace.py#L1102) · [write](../../Pelagia/services/registry_transfer.py#L325) | Keep | `{"import_id":"<uuid 931>"}` |

<details>
<summary>Redacted production row excerpt 1</summary>

```json
{
  "workspace_id": "<uuid 932>",
  "annotation_id": "<uuid 933>",
  "item_id": "<uuid 929>",
  "label_id": "<uuid 930>",
  "parameters": {},
  "metadata": {
    "import_id": "<uuid 931>"
  }
}
```

</details>

### registry_descriptor_annotations

Versioned descriptor assignments with actor and lineage.

**Decision** Keep. **Allocated** 48.00 KiB. **Estimated live rows** 2. **Redacted rows** 2 distinct examples from bounded probes.

**Schema and runtime** [0006_registry_workspaces.sql](../../Pelagia/storage/sql/migrations/0006_registry_workspaces.sql#L142) · [Read · _selection_sql](../../Pelagia/services/registry_generation.py#L81) · [Write · _load_descriptors](../../Pelagia/services/registry_transfer.py#L362)

**Primary key** `(workspace_id, annotation_id)`

<details>
<summary>PostgreSQL constraints</summary>

- `PRIMARY KEY (workspace_id, annotation_id)`
- `FOREIGN KEY (workspace_id) REFERENCES registry_workspaces(id) ON DELETE CASCADE`

</details>

| Column | Production type and default | Use and evidence | Decision | Production example |
| --- | --- | --- | --- | --- |
| `workspace_id` | `uuid` · required | Binds a Registry record to its workspace/dataset revision and project through the parent. [read](../../Pelagia/services/registry_generation.py#L81) · [write](../../Pelagia/services/registry_transfer.py#L362) | Keep | `<uuid 966>` |
| `annotation_id` | `text` · required | Stable annotation identity or link to the exact reviewed/frozen assertion. [read](../../Pelagia/services/registry_workspace.py#L447) · [write](../../Pelagia/services/registry_transfer.py#L362) | Keep | `<uuid 969>` |
| `item_id` | `text` · required | Dataset item or inference item identity, scoped by its parent workspace/batch. [read](../../Pelagia/services/registry_generation.py#L81) · [write](../../Pelagia/services/registry_transfer.py#L362) | Keep | `<uuid 968>` |
| `descriptor_id` | `text` · required | Identity or link for descriptor within this record’s owning contract. [read](../../Pelagia/services/registry_generation.py#L81) · [write](../../Pelagia/services/registry_transfer.py#L362) | Keep | `<uuid 970>` |
| `created_at` | `text` · required | Creation timestamp for ordering, provenance and record lifecycle. [read](../../Pelagia/services/registry_workspace.py#L742) · [write](../../Pelagia/services/registry_transfer.py#L362) | Keep | `2026-11-20T<time>` |
| `annotator` | `text` · nullable | Original annotator identity preserved in the imported or exported contract. [read](../../Pelagia/services/registry_workspace.py#L742) · [write](../../Pelagia/services/registry_transfer.py#L362) | Keep | `<text 7 chars>` |
| `status` | `text` · required | Lifecycle state consulted by the module for eligibility, progress, history or display. [read](../../Pelagia/services/registry_generation.py#L81) · [write](../../Pelagia/services/registry_transfer.py#L362) | Keep | `accepted` |
| `is_current` | `boolean` · required | Current-row marker allowing historical rows to remain queryable. [read](../../Pelagia/services/registry_generation.py#L81) · [write](../../Pelagia/services/registry_transfer.py#L362) | Keep | `true` |
| `parent_annotation_id` | `text` · nullable | Previous annotation assertion in version history. [write](../../Pelagia/services/registry_transfer.py#L362) | Keep | NULL in sample |
| `notes` | `text` · nullable | Operator or curator commentary preserved with the associated revision or decision. [write](../../Pelagia/services/registry_transfer.py#L362) | Keep | NULL in sample |
| `metadata` | `jsonb` · required · `'{}'::jsonb` | Extensible attributes interpreted by the owning code and archive/export paths. Inspect per-table sample keys before promoting or retiring any key. [write](../../Pelagia/services/registry_transfer.py#L362) | Keep | `{}` |

<details>
<summary>Redacted production row excerpt 1</summary>

```json
{
  "workspace_id": "<uuid 966>",
  "annotation_id": "<uuid 969>",
  "item_id": "<uuid 968>",
  "descriptor_id": "<uuid 970>",
  "metadata": {}
}
```

</details>

### registry_descriptors

Workspace descriptor definitions and hierarchy.

**Decision** Keep. **Allocated** 48.00 KiB. **Estimated live rows** 1. **Redacted rows** 1 distinct examples from bounded probes.

**Schema and runtime** [0006_registry_workspaces.sql](../../Pelagia/storage/sql/migrations/0006_registry_workspaces.sql#L124) · [Read · states](../../Pelagia/services/registry_workspace_transfer.py#L168) · [Write · _load_descriptors](../../Pelagia/services/registry_transfer.py#L352)

**Primary key** `(workspace_id, descriptor_id)`

<details>
<summary>PostgreSQL constraints</summary>

- `PRIMARY KEY (workspace_id, descriptor_id)`
- `CHECK ((scope = ANY (ARRAY['target'::text, 'image'::text])))`
- `FOREIGN KEY (workspace_id) REFERENCES registry_workspaces(id) ON DELETE CASCADE`
- `UNIQUE (workspace_id, scope, name)`

</details>

| Column | Production type and default | Use and evidence | Decision | Production example |
| --- | --- | --- | --- | --- |
| `workspace_id` | `uuid` · required | Binds a Registry record to its workspace/dataset revision and project through the parent. [read](../../Pelagia/services/registry_workspace_transfer.py#L168) · [write](../../Pelagia/services/registry_transfer.py#L352) | Keep | `<uuid 966>` |
| `descriptor_id` | `text` · required | Identity or link for descriptor within this record’s owning contract. [read](../../Pelagia/services/registry_workspace_transfer.py#L168) · [write](../../Pelagia/services/registry_transfer.py#L352) | Keep | `<uuid 970>` |
| `scope` | `text` · required | Bounded project/domain query selection stored with the operation. [read](../../Pelagia/services/registry_workspace_transfer.py#L168) · [write](../../Pelagia/services/registry_transfer.py#L352) | Keep | `<text 5 chars>` |
| `name` | `text` · required | Human-readable or contract-local name used for selection, display and export. [read](../../Pelagia/services/registry_workspace_transfer.py#L168) · [write](../../Pelagia/services/registry_transfer.py#L352) | Keep | `<text 6 chars>` |
| `parent_descriptor_id` | `text` · nullable | Identity or link for parent descriptor within this record’s owning contract. [read](../../Pelagia/services/registry_workspace.py#L447) · [write](../../Pelagia/services/registry_transfer.py#L352) | Keep | NULL in sample |
| `concept_id` | `text` · nullable | Scientific taxonomy or descriptor concept referenced by the record. [read](../../Pelagia/services/registry_workspace.py#L447) · [write](../../Pelagia/services/registry_transfer.py#L352) | Keep | NULL in sample |
| `concept_type` | `text` · nullable | Semantic descriptor type governing interpretation in Registry. [read](../../Pelagia/services/registry_workspace.py#L447) · [write](../../Pelagia/services/registry_transfer.py#L352) | Keep | `<text 6 chars>` |
| `selectable` | `boolean` · required | Selectable flag in the owning workflow. See table constraints and callers for transitions. [read](../../Pelagia/services/registry_workspace.py#L447) · [write](../../Pelagia/services/registry_transfer.py#L352) | Keep | `true` |
| `exclusive_within_parent` | `boolean` · required | Exclusive within parent flag in the owning workflow. See table constraints and callers for transitions. [read](../../Pelagia/services/registry_workspace.py#L447) · [write](../../Pelagia/services/registry_transfer.py#L352) | Keep | `false` |
| `preferred` | `boolean` · required | Preferred flag in the owning workflow. See table constraints and callers for transitions. [read](../../Pelagia/services/registry_workspace.py#L447) · [write](../../Pelagia/services/registry_transfer.py#L352) | Keep | `false` |
| `metadata` | `jsonb` · required · `'{}'::jsonb` | Extensible attributes interpreted by the owning code and archive/export paths. Inspect per-table sample keys before promoting or retiring any key. [read](../../Pelagia/services/registry_workspace.py#L447) · [write](../../Pelagia/services/registry_transfer.py#L352) | Keep | `{"registry":{"origin":"user"}}` |
| `created_at` | `text` · required | Creation timestamp for ordering, provenance and record lifecycle. [read](../../Pelagia/services/registry_workspace.py#L447) · [write](../../Pelagia/services/registry_transfer.py#L352) | Keep | `2026-11-20T<time>` |
| `deprecated_at` | `text` · nullable | Timestamp of deprecated for ordering, freshness or audit. [read](../../Pelagia/services/registry_workspace.py#L447) · [write](../../Pelagia/services/registry_transfer.py#L352) | Keep | NULL in sample |

<details>
<summary>Redacted production row excerpt 1</summary>

```json
{
  "workspace_id": "<uuid 966>",
  "descriptor_id": "<uuid 970>",
  "scope": "<text 5 chars>",
  "name": "<text 6 chars>",
  "metadata": {
    "registry": "<object with 1 keys>"
  }
}
```

</details>

### registry_mask_annotations

Mask asset references, provenance and reviewable revision history.

**Decision** Keep. **Allocated** 24.00 KiB. **Estimated live rows** 0. **Redacted rows** 0 distinct examples from bounded probes.

**Schema and runtime** [0006_registry_workspaces.sql](../../Pelagia/storage/sql/migrations/0006_registry_workspaces.sql#L159) · [Read · mask_layers](../../Pelagia/services/registry_workspace.py#L855) · [Write · _load_masks](../../Pelagia/services/registry_transfer.py#L375)

**Primary key** `(workspace_id, annotation_id)`

<details>
<summary>PostgreSQL constraints</summary>

- `PRIMARY KEY (workspace_id, annotation_id)`
- `FOREIGN KEY (workspace_id) REFERENCES registry_workspaces(id) ON DELETE CASCADE`

</details>

| Column | Production type and default | Use and evidence | Decision | Illustrative value |
| --- | --- | --- | --- | --- |
| `workspace_id` | `uuid` · required | Binds a Registry record to its workspace/dataset revision and project through the parent. [read](../../Pelagia/services/registry_workspace.py#L855) · [write](../../Pelagia/services/registry_transfer.py#L375) | Keep | `<UUID>` |
| `annotation_id` | `text` · required | Stable annotation identity or link to the exact reviewed/frozen assertion. [read](../../Pelagia/services/registry_workspace.py#L855) · [write](../../Pelagia/services/registry_transfer.py#L375) | Keep | `<external ID>` |
| `item_id` | `text` · required | Dataset item or inference item identity, scoped by its parent workspace/batch. [read](../../Pelagia/services/registry_workspace.py#L855) · [write](../../Pelagia/services/registry_transfer.py#L375) | Keep | `<external ID>` |
| `mask_asset_id` | `text` · required | Identity or link for mask asset within this record’s owning contract. [read](../../Pelagia/services/registry_workspace.py#L922) · [write](../../Pelagia/services/registry_transfer.py#L375) | Keep | `<external ID>` |
| `created_at` | `text` · required | Creation timestamp for ordering, provenance and record lifecycle. [read](../../Pelagia/services/registry_workspace.py#L855) · [write](../../Pelagia/services/registry_transfer.py#L375) | Keep | `<text>` |
| `annotator` | `text` · nullable | Original annotator identity preserved in the imported or exported contract. [write](../../Pelagia/services/registry_transfer.py#L375) | Keep | `example-user` |
| `method` | `text` · nullable | Producer method or algorithm used to interpret the scientific output or human assertion. [write](../../Pelagia/services/registry_transfer.py#L375) | Keep | `<text>` |
| `parameters` | `jsonb` · required · `'{}'::jsonb` | Producer settings retained for exact interpretation of computed output. [write](../../Pelagia/services/registry_transfer.py#L375) | Keep | `{"method":"manual"}` |
| `validation` | `jsonb` · required · `'{}'::jsonb` | Mask geometry and contract checks attached to the exact annotation revision. [write](../../Pelagia/services/registry_transfer.py#L375) | Keep | `{"shape":[96,128],"valid":true}` |
| `status` | `text` · required | Lifecycle state consulted by the module for eligibility, progress, history or display. [write](../../Pelagia/services/registry_transfer.py#L375) | Keep | `<text>` |
| `is_current` | `boolean` · required | Current-row marker allowing historical rows to remain queryable. [read](../../Pelagia/services/registry_workspace.py#L855) · [write](../../Pelagia/services/registry_transfer.py#L375) | Keep | `true` |
| `parent_annotation_id` | `text` · nullable | Previous annotation assertion in version history. [write](../../Pelagia/services/registry_transfer.py#L375) | Keep | `<external ID>` |
| `notes` | `text` · nullable | Operator or curator commentary preserved with the associated revision or decision. [write](../../Pelagia/services/registry_transfer.py#L375) | Keep | `<text>` |

The bounded live probe returned zero rows. The examples describe the column types or likely contract shapes.

### registry_reviews

Review decisions tied to workspace annotations.

**Decision** Keep. **Allocated** 32.00 KiB. **Estimated live rows** 4. **Redacted rows** 4 distinct examples from bounded probes.

**Schema and runtime** [0006_registry_workspaces.sql](../../Pelagia/storage/sql/migrations/0006_registry_workspaces.sql#L111) · [Read · states](../../Pelagia/services/registry_workspace_transfer.py#L156) · [Write · _load_labels_and_annotations](../../Pelagia/services/registry_transfer.py#L341)

**Primary key** `(workspace_id, review_id)`

<details>
<summary>PostgreSQL constraints</summary>

- `CHECK ((decision = ANY (ARRAY['verified'::text, 'rejected'::text, 'needs_review'::text])))`
- `CHECK ((origin = ANY (ARRAY['classification'::text, 'workspace'::text])))`
- `PRIMARY KEY (workspace_id, review_id)`
- `FOREIGN KEY (workspace_id) REFERENCES registry_workspaces(id) ON DELETE CASCADE`

</details>

| Column | Production type and default | Use and evidence | Decision | Production example |
| --- | --- | --- | --- | --- |
| `workspace_id` | `uuid` · required | Binds a Registry record to its workspace/dataset revision and project through the parent. [read](../../Pelagia/services/registry_workspace_transfer.py#L156) · [write](../../Pelagia/services/registry_transfer.py#L341) | Keep | `<uuid 966>` |
| `review_id` | `text` · required | Stable review identity or a binding to the exact frozen review. [write](../../Pelagia/services/registry_transfer.py#L341) | Keep | `<uuid 989>` |
| `annotation_id` | `text` · required | Stable annotation identity or link to the exact reviewed/frozen assertion. [read](../../Pelagia/services/registry_workspace_transfer.py#L156) · [write](../../Pelagia/services/registry_transfer.py#L341) | Keep | `<uuid 990>` |
| `origin` | `text` · required | Producer/source category explaining how a portable record or assertion was created. [write](../../Pelagia/services/registry_transfer.py#L341) | Keep | `classification` |
| `reviewer` | `text` · required | Original reviewer identity as represented by the portable contract. [write](../../Pelagia/services/registry_transfer.py#L341) | Keep | `<text 7 chars>` |
| `decision` | `text` · required | Human review outcome attached to the exact annotation/assertion revision. [write](../../Pelagia/services/registry_transfer.py#L341) | Keep | `<text 12 chars>` |
| `created_at` | `text` · required | Creation timestamp for ordering, provenance and record lifecycle. [read](../../Pelagia/services/registry_workspace.py#L226) · [write](../../Pelagia/services/registry_transfer.py#L341) | Keep | `2026-11-20T<time>` |
| `notes` | `text` · nullable | Operator or curator commentary preserved with the associated revision or decision. [write](../../Pelagia/services/registry_transfer.py#L341) | Keep | NULL in sample |
| `metadata` | `jsonb` · required · `'{}'::jsonb` | Extensible attributes interpreted by the owning code and archive/export paths. Inspect per-table sample keys before promoting or retiring any key. [write](../../Pelagia/services/registry_transfer.py#L341) | Keep | `{}` |

<details>
<summary>Redacted production row excerpt 1</summary>

```json
{
  "workspace_id": "<uuid 966>",
  "review_id": "<uuid 989>",
  "annotation_id": "<uuid 990>",
  "origin": "classification",
  "metadata": {}
}
```

</details>

### registry_dataset_events

Auditable dataset-revision events.

**Decision** Keep. **Allocated** 32.00 KiB. **Estimated live rows** 1. **Redacted rows** 2 distinct examples from bounded probes.

**Schema and runtime** [0006_registry_workspaces.sql](../../Pelagia/storage/sql/migrations/0006_registry_workspaces.sql#L230) · [Read · details](../../Pelagia/services/registry_workspace.py#L287) · [Write · create_blank_workspace](../../Pelagia/services/registry_workspace_transfer.py#L112)

**Primary key** `(workspace_id, event_id)`

<details>
<summary>PostgreSQL constraints</summary>

- `PRIMARY KEY (workspace_id, event_id)`
- `FOREIGN KEY (workspace_id) REFERENCES registry_workspaces(id) ON DELETE CASCADE`

</details>

| Column | Production type and default | Use and evidence | Decision | Production example |
| --- | --- | --- | --- | --- |
| `workspace_id` | `uuid` · required | Binds a Registry record to its workspace/dataset revision and project through the parent. [read](../../Pelagia/services/registry_workspace.py#L287) · [write](../../Pelagia/services/registry_workspace_transfer.py#L112) | Keep | `<uuid 932>` |
| `event_id` | `text` · required | Identity or link for event within this record’s owning contract. [read](../../Pelagia/services/registry_workspace_transfer.py#L738) · [write](../../Pelagia/services/registry_workspace_transfer.py#L112) | Keep | `<uuid 967>` |
| `revision_id` | `text` · required | Portable dataset revision identity. [read](../../Pelagia/services/registry_workspace_transfer.py#L738) · [write](../../Pelagia/services/registry_workspace_transfer.py#L112) | Keep | `<uuid 964>` |
| `event_type` | `text` · required | Machine-readable event discriminator supporting event filtering and interpretation. [read](../../Pelagia/services/registry_workspace_transfer.py#L738) · [write](../../Pelagia/services/registry_workspace_transfer.py#L112) | Keep | `created` |
| `created_at` | `text` · required | Creation timestamp for ordering, provenance and record lifecycle. [read](../../Pelagia/services/registry_workspace.py#L287) · [write](../../Pelagia/services/registry_workspace_transfer.py#L112) | Keep | `2026-10-15T<time>` |
| `actor` | `text` · nullable | Attribution recorded in the audit trail or contract event. [read](../../Pelagia/services/registry_workspace_transfer.py#L738) · [write](../../Pelagia/services/registry_workspace_transfer.py#L112) | Keep | NULL in sample |
| `details` | `jsonb` · required · `'{}'::jsonb` | Event-specific payload kept with dataset revision history. [read](../../Pelagia/services/registry_workspace_transfer.py#L738) · [write](../../Pelagia/services/registry_workspace_transfer.py#L112) | Keep | `{"schema_version":"<text 5 chars>"}` |

<details>
<summary>Redacted production row excerpt 1</summary>

```json
{
  "workspace_id": "<uuid 932>",
  "event_id": "<uuid 967>",
  "revision_id": "<uuid 964>",
  "event_type": "created",
  "details": {
    "schema_version": "<text 5 chars>"
  }
}
```

</details>

### registry_contract_records

Portable contract extension records. Keep unknown extension semantics and avoid duplicate serialization when lossless.

**Decision** Compact. **Allocated** 104.00 KiB. **Estimated live rows** 2. **Redacted rows** 4 distinct examples from bounded probes.

**Schema and runtime** [0006_registry_workspaces.sql](../../Pelagia/storage/sql/migrations/0006_registry_workspaces.sql#L245) · [Read · _copy_taxonomy_links](../../Pelagia/services/registry_workspace_transfer.py#L361) · [Write · _load_auxiliary_records](../../Pelagia/services/registry_transfer.py#L442)

**Primary key** `(workspace_id, relation, ordinal)`

<details>
<summary>PostgreSQL constraints</summary>

- `PRIMARY KEY (workspace_id, relation, ordinal)`
- `FOREIGN KEY (workspace_id) REFERENCES registry_workspaces(id) ON DELETE CASCADE`

</details>

| Column | Production type and default | Use and evidence | Decision | Production example |
| --- | --- | --- | --- | --- |
| `workspace_id` | `uuid` · required | Binds a Registry record to its workspace/dataset revision and project through the parent. [read](../../Pelagia/services/registry_workspace_transfer.py#L361) · [write](../../Pelagia/services/registry_transfer.py#L442) | Keep | `<uuid 932>` |
| `relation` | `text` · required | Portable extension relation name used to group records when re-exporting. [read](../../Pelagia/services/registry_workspace_transfer.py#L361) · [write](../../Pelagia/services/registry_transfer.py#L442) | Keep | `import_events` |
| `ordinal` | `bigint` · required | Stable sequence position within the parent record or artifact. [read](../../Pelagia/services/registry_workspace_transfer.py#L361) · [write](../../Pelagia/services/registry_transfer.py#L442) | Keep | `0` |
| `record` | `jsonb` · required | Opaque extension-side record needed for contract fidelity and re-export. [read](../../Pelagia/services/registry_workspace_transfer.py#L361) · [write](../../Pelagia/services/registry_transfer.py#L442) | Keep | `{"<extension key 1>":"<text 22 chars>","import_id":"<uuid 931>","created_at":"2026-10-15T<time>","dataset_id":"<uuid 963>","<extension key 2>":"<text 48 chars>","revision_id":"<uuid 964>","<extension key 3>":"<text 807 chars>","<extension key 4>":"<text 9354 chars>"}` |

<details>
<summary>Redacted production row excerpt 1</summary>

```json
{
  "workspace_id": "<uuid 932>",
  "relation": "import_events",
  "ordinal": 0,
  "record": {
    "<extension key 1>": "<text 22 chars>",
    "import_id": "<uuid 931>",
    "created_at": "2026-10-15T<time>",
    "dataset_id": "<uuid 963>",
    "…": "<4 more keys>"
  }
}
```

</details>

### registry_inference_runs

Workspace inference identity, fingerprint and input contract.

**Decision** Keep. **Allocated** 16.00 KiB. **Estimated live rows** 0. **Redacted rows** 0 distinct examples from bounded probes.

**Schema and runtime** [0006_registry_workspaces.sql](../../Pelagia/storage/sql/migrations/0006_registry_workspaces.sql#L176) · [Read · details](../../Pelagia/services/registry_workspace.py#L292) · [Write · _load_evidence](../../Pelagia/services/registry_transfer.py#L388)

**Primary key** `(workspace_id, inference_run_id)`

<details>
<summary>PostgreSQL constraints</summary>

- `PRIMARY KEY (workspace_id, inference_run_id)`
- `FOREIGN KEY (workspace_id) REFERENCES registry_workspaces(id) ON DELETE CASCADE`

</details>

| Column | Production type and default | Use and evidence | Decision | Illustrative value |
| --- | --- | --- | --- | --- |
| `workspace_id` | `uuid` · required | Binds a Registry record to its workspace/dataset revision and project through the parent. [read](../../Pelagia/services/registry_workspace.py#L1133) · [write](../../Pelagia/services/registry_transfer.py#L388) | Keep | `<UUID>` |
| `inference_run_id` | `text` · required | Pinned inference execution and model/result contract binding. [read](../../Pelagia/services/registry_workspace.py#L1133) · [write](../../Pelagia/services/registry_transfer.py#L388) | Keep | `<external ID>` |
| `dataset_fingerprint_sha256` | `text` · required | Integrity digest of dataset fingerprint for equality and verification. [write](../../Pelagia/services/registry_transfer.py#L388) | Keep | `<hex digest>` |
| `model_artifact_id` | `text` · nullable | Pinned local record of the model artifact used by this result. [read](../../Pelagia/services/registry_workspace.py#L1133) · [write](../../Pelagia/services/registry_transfer.py#L388) | Keep | `<external ID>` |
| `model_run_id` | `text` · nullable | Identity or link for model run within this record’s owning contract. [write](../../Pelagia/services/registry_transfer.py#L388) | Keep | `<external ID>` |
| `model_artifact_fingerprint_sha256` | `text` · nullable | Integrity digest of model artifact fingerprint for equality and verification. [write](../../Pelagia/services/registry_transfer.py#L388) | Keep | `<hex digest>` |
| `name` | `text` · nullable | Human-readable or contract-local name used for selection, display and export. [read](../../Pelagia/services/registry_workspace.py#L1133) · [write](../../Pelagia/services/registry_transfer.py#L388) | Keep | `<text>` |
| `status` | `text` · required | Lifecycle state consulted by the module for eligibility, progress, history or display. [write](../../Pelagia/services/registry_transfer.py#L388) | Keep | `<text>` |
| `created_at` | `text` · required | Creation timestamp for ordering, provenance and record lifecycle. [read](../../Pelagia/services/registry_workspace.py#L292) · [write](../../Pelagia/services/registry_transfer.py#L388) | Keep | `<text>` |
| `completed_at` | `text` · nullable | Time the work unit or record reached its completed state. [write](../../Pelagia/services/registry_transfer.py#L388) | Keep | `<text>` |
| `input_contract` | `jsonb` · required · `'{}'::jsonb` | Pinned inference input semantics for reproducibility. [write](../../Pelagia/services/registry_transfer.py#L388) | Keep | `{"inputs":["image"]}` |
| `parameters` | `jsonb` · required · `'{}'::jsonb` | Producer settings retained for exact interpretation of computed output. [write](../../Pelagia/services/registry_transfer.py#L388) | Keep | `{"batch_size":32}` |
| `software_environment` | `jsonb` · required · `'{}'::jsonb` | Engine and version details for interpretation of recorded outputs. [write](../../Pelagia/services/registry_transfer.py#L388) | Keep | `{"runtime":"<runtime version>"}` |
| `metadata` | `jsonb` · required · `'{}'::jsonb` | Extensible attributes interpreted by the owning code and archive/export paths. Inspect per-table sample keys before promoting or retiring any key. [write](../../Pelagia/services/registry_transfer.py#L388) | Keep | `{}` |

The bounded live probe returned zero rows. The examples describe the column types or likely contract shapes.

### registry_model_evidence

Workspace item prediction and links to logits, embeddings or other arrays.

**Decision** Compact. **Allocated** 24.00 KiB. **Estimated live rows** 0. **Redacted rows** 0 distinct examples from bounded probes.

**Schema and runtime** [0006_registry_workspaces.sql](../../Pelagia/storage/sql/migrations/0006_registry_workspaces.sql#L209) · [Read · details](../../Pelagia/services/registry_workspace.py#L307) · [Write · _load_evidence](../../Pelagia/services/registry_transfer.py#L408)

**Primary key** `(workspace_id, evidence_id)`

<details>
<summary>PostgreSQL constraints</summary>

- `PRIMARY KEY (workspace_id, evidence_id)`
- `FOREIGN KEY (workspace_id) REFERENCES registry_workspaces(id) ON DELETE CASCADE`
- `UNIQUE (workspace_id, inference_run_id, item_id)`

</details>

| Column | Production type and default | Use and evidence | Decision | Illustrative value |
| --- | --- | --- | --- | --- |
| `workspace_id` | `uuid` · required | Binds a Registry record to its workspace/dataset revision and project through the parent. [read](../../Pelagia/services/registry_workspace.py#L341) · [write](../../Pelagia/services/registry_transfer.py#L408) | Keep | `<UUID>` |
| `evidence_id` | `text` · required | Identity or link for evidence within this record’s owning contract. [read](../../Pelagia/services/registry_workspace.py#L1133) · [write](../../Pelagia/services/registry_transfer.py#L408) | Keep | `<external ID>` |
| `inference_run_id` | `text` · required | Pinned inference execution and model/result contract binding. [read](../../Pelagia/services/registry_workspace.py#L596) · [write](../../Pelagia/services/registry_transfer.py#L408) | Keep | `<external ID>` |
| `item_id` | `text` · required | Dataset item or inference item identity, scoped by its parent workspace/batch. [read](../../Pelagia/services/registry_workspace.py#L596) · [write](../../Pelagia/services/registry_transfer.py#L408) | Keep | `<external ID>` |
| `predicted_label_id` | `text` · nullable | Identity or link for predicted label within this record’s owning contract. [read](../../Pelagia/services/registry_workspace.py#L341) · [write](../../Pelagia/services/registry_transfer.py#L408) | Keep | `<external ID>` |
| `prediction_confidence` | `double precision` · nullable | Primary prediction probability/confidence exposed as a typed evidence field. [read](../../Pelagia/services/registry_workspace.py#L651) · [write](../../Pelagia/services/registry_transfer.py#L408) | Keep | `1` |
| `nearest_neighbor_similarity` | `double precision` · nullable | Typed nearest-exemplar similarity used by evidence review. [read](../../Pelagia/services/registry_workspace.py#L307) · [write](../../Pelagia/services/registry_transfer.py#L408) | Keep | `1` |
| `top_k_label_agreement` | `double precision` · nullable | Agreement across the top returned neighbor labels. [read](../../Pelagia/services/registry_workspace.py#L307) · [write](../../Pelagia/services/registry_transfer.py#L408) | Keep | `1` |
| `weighted_label_support` | `double precision` · nullable | Weighted support for the selected label among returned neighbors. [read](../../Pelagia/services/registry_workspace.py#L307) · [write](../../Pelagia/services/registry_transfer.py#L408) | Keep | `1` |
| `label_margin` | `double precision` · nullable | Difference in support between the leading alternatives. [read](../../Pelagia/services/registry_workspace.py#L307) · [write](../../Pelagia/services/registry_transfer.py#L408) | Keep | `1` |
| `logits_array_id` | `text` · nullable | Identity or link for logits array within this record’s owning contract. [write](../../Pelagia/services/registry_transfer.py#L408) | Keep | `<external ID>` |
| `embedding_array_id` | `text` · nullable | Identity or link for embedding array within this record’s owning contract. [read](../../Pelagia/services/registry_workspace.py#L1133) · [write](../../Pelagia/services/registry_transfer.py#L408) | Keep | `<external ID>` |
| `output_array_id` | `text` · nullable | Identity or link for output array within this record’s owning contract. [write](../../Pelagia/services/registry_transfer.py#L408) | Keep | `<external ID>` |
| `packet` | `jsonb` · required · `'{}'::jsonb` | Portable structured evidence envelope attached to the item and run. [read](../../Pelagia/services/registry_workspace.py#L1133) · [write](../../Pelagia/services/registry_transfer.py#L408) | Keep | `{"decision":{"class_index":4},"confidence":0.81}` |
| `metadata` | `jsonb` · required · `'{}'::jsonb` | Extensible attributes interpreted by the owning code and archive/export paths. Inspect per-table sample keys before promoting or retiring any key. [write](../../Pelagia/services/registry_transfer.py#L408) | Keep | `{}` |
| `created_at` | `text` · required | Creation timestamp for ordering, provenance and record lifecycle. [write](../../Pelagia/services/registry_transfer.py#L408) | Keep | `<text>` |

The bounded live probe returned zero rows. The examples describe the column types or likely contract shapes.

### registry_evidence_arrays

Numeric payloads can be inline with hash, shape and type. Move large arrays only through verified content-addressed references.

**Decision** Tier. **Allocated** 24.00 KiB. **Estimated live rows** 0. **Redacted rows** 0 distinct examples from bounded probes.

**Schema and runtime** [0006_registry_workspaces.sql](../../Pelagia/storage/sql/migrations/0006_registry_workspaces.sql#L194) · [Read · _copy_item_records](../../Pelagia/services/registry_workspace_transfer.py#L639) · [Write · _load_evidence](../../Pelagia/services/registry_transfer.py#L400)

**Primary key** `(workspace_id, array_id)`

<details>
<summary>PostgreSQL constraints</summary>

- `PRIMARY KEY (workspace_id, array_id)`
- `UNIQUE (workspace_id, content_sha256)`
- `FOREIGN KEY (workspace_id) REFERENCES registry_workspaces(id) ON DELETE CASCADE`

</details>

| Column | Production type and default | Use and evidence | Decision | Illustrative value |
| --- | --- | --- | --- | --- |
| `workspace_id` | `uuid` · required | Binds a Registry record to its workspace/dataset revision and project through the parent. [read](../../Pelagia/services/registry_workspace.py#L1176) · [write](../../Pelagia/services/registry_transfer.py#L400) | Keep | `<UUID>` |
| `array_id` | `text` · required | Identity or link for array within this record’s owning contract. [read](../../Pelagia/services/registry_workspace.py#L1176) · [write](../../Pelagia/services/registry_transfer.py#L400) | Keep | `<external ID>` |
| `content_sha256` | `text` · required | Digest of exact archived or portable payload bytes for integrity and lookup. [read](../../Pelagia/services/registry_transfer.py#L1145) · [write](../../Pelagia/services/registry_transfer.py#L400) | Keep | `<hex digest>` |
| `payload` | `bytea` · required | Inline numeric array bytes with format, shape, dtype and content identity. [read](../../Pelagia/services/registry_workspace.py#L1176) · [write](../../Pelagia/services/registry_transfer.py#L400) | Tier candidate | `<bytes>` |
| `encoding` | `text` · required | Codec used to encode/decode the underlying bytes. [write](../../Pelagia/services/registry_transfer.py#L400) | Keep | `zstd` |
| `media_type` | `text` · required | MIME type associated with an asset/evidence payload. [write](../../Pelagia/services/registry_transfer.py#L400) | Keep | `application/octet-stream` |
| `shape` | `jsonb` · required | Array dimensions required to reconstruct or validate the payload. [write](../../Pelagia/services/registry_transfer.py#L400) | Keep | `[128]` |
| `dtype` | `text` · required | Numerical element type required to interpret a typed payload. [write](../../Pelagia/services/registry_transfer.py#L400) | Keep | `float32` |
| `created_at` | `text` · required | Creation timestamp for ordering, provenance and record lifecycle. [write](../../Pelagia/services/registry_transfer.py#L400) | Keep | `<text>` |
| `metadata` | `jsonb` · required · `'{}'::jsonb` | Extensible attributes interpreted by the owning code and archive/export paths. Inspect per-table sample keys before promoting or retiring any key. [write](../../Pelagia/services/registry_transfer.py#L400) | Keep | `{}` |

The bounded live probe returned zero rows. The examples describe the column types or likely contract shapes.

### roi_interchange_imports

Import source identity, integrity, request and outcome.

**Decision** Keep. **Allocated** 40.00 KiB. **Estimated live rows** 0. **Redacted rows** 0 distinct examples from bounded probes.

**Schema and runtime** [0066_roi_interchange.sql](../../Pelagia/storage/sql/migrations/0066_roi_interchange.sql#L18) · [Read · submit_import](../../Pelagia/storage/roi_interchange.py#L86) · [Write · submit_import](../../Pelagia/storage/roi_interchange.py#L74)

**Primary key** `(id)`

**Referenced by** [`roi_interchange_extension_records`](#roi_interchange_extension_records), [`roi_interchange_generations`](#roi_interchange_generations), [`roi_interchange_items`](#roi_interchange_items), [`roi_interchange_payloads`](#roi_interchange_payloads).

<details>
<summary>PostgreSQL constraints</summary>

- `CHECK ((((mask_policy = 'preserve'::text) AND (mask_preset_revision_id IS NULL) AND (mask_derivation_manifest IS NULL)) OR ((mask_policy = 'derive_missing'::text) AND (mask_preset_revision_id IS NOT NULL))))`
- `FOREIGN KEY (collection_id, project_id) REFERENCES review_collections(id, project_id) ON DELETE RESTRICT`
- `UNIQUE (id, project_id)`
- `CHECK ((imported_count >= 0))`
- `FOREIGN KEY (job_id, project_id) REFERENCES processing_jobs(id, project_id) ON DELETE RESTRICT`
- `CHECK ((mask_policy = ANY (ARRAY['preserve'::text, 'derive_missing'::text])))`
- `FOREIGN KEY (mask_preset_revision_id, project_id) REFERENCES processing_preset_revisions(id, project_id) ON DELETE RESTRICT`
- `CHECK (((oracle_dataset_type IS NULL) OR (oracle_dataset_type = ANY (ARRAY['classification'::text, 'mask_refinement'::text]))))`
- `PRIMARY KEY (id)`
- `FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE RESTRICT`
- `UNIQUE (project_id, request_id)`
- `FOREIGN KEY (requested_by_user_id) REFERENCES users(id) ON DELETE RESTRICT`
- `CHECK ((reused_count >= 0))`
- `CHECK (((source_kind IS NULL) OR (source_kind = ANY (ARRAY['oracle_sqlite'::text, 'oracle_portable'::text, 'pelagia_archive'::text]))))`
- `CHECK (((source_size_bytes IS NULL) OR (source_size_bytes >= 0)))`
- `CHECK ((status = ANY (ARRAY['queued'::text, 'running'::text, 'completed'::text, 'cancelled'::text, 'failed'::text])))`

</details>

| Column | Production type and default | Use and evidence | Decision | Illustrative value |
| --- | --- | --- | --- | --- |
| `id` | `uuid` · required · `gen_random_uuid()` | Stable identity of this row, used for API references, relationships or idempotent writes. [read](../../Pelagia/storage/project_archive_inventory.py#L462) · [write](../../Pelagia/storage/roi_interchange.py#L103) | Keep | `<UUID>` |
| `project_id` | `uuid` · required | Project ownership and isolation. Preserve the scoped join and lifecycle fence even where project membership can be inferred. [read](../../Pelagia/storage/project_archive_inventory.py#L462) · [write](../../Pelagia/workers/stages/registry_transfer.py#L149) | Keep | `<UUID>` |
| `request_id` | `uuid` · required | Correlates and deduplicates an incoming operation under its owning scope. [read](../../Pelagia/storage/roi_interchange.py#L86) · [write](../../Pelagia/storage/roi_interchange.py#L74) | Keep | `<UUID>` |
| `request_digest` | `text` · required | Confirms an idempotency key is reused with equivalent request contents. [write](../../Pelagia/storage/roi_interchange.py#L74) | Keep | `<hex digest>` |
| `requested_by_user_id` | `uuid` · nullable | Stable requesting actor used for authorization and operation provenance. [write](../../Pelagia/storage/roi_interchange.py#L74) | Keep | `<UUID>` |
| `requested_by_username` | `text` · required | Historical request actor label for display and audit. [write](../../Pelagia/storage/roi_interchange.py#L74) | Keep | `example-user` |
| `source_path` | `text` · required | Original source locator used for registration/import and reconstruction where available. [read](../../Pelagia/storage/project_archive_inventory.py#L462) · [write](../../Pelagia/storage/roi_interchange.py#L74) | Keep | `<locator>` |
| `source_sha256` | `text` · nullable | Integrity digest of source for equality and verification. [read](../../Pelagia/storage/project_archive_inventory.py#L462) · [write](../../Pelagia/services/roi_interchange.py#L961) | Keep | `<hex digest>` |
| `source_size_bytes` | `bigint` · nullable | Frozen source length, used with the checksum when validating acquisition or transfer identity. [read](../../Pelagia/storage/project_archive_inventory.py#L462) · [write](../../Pelagia/services/roi_interchange.py#L961) | Keep | `1` |
| `source_kind` | `text` · nullable | Kind of inbound source determining the import and validation path. [write](../../Pelagia/services/roi_interchange.py#L961) | Keep | `oracle_sqlite` |
| `oracle_dataset_id` | `text` · nullable | Identity or link for oracle dataset within this record’s owning contract. [write](../../Pelagia/services/roi_interchange.py#L961) | Keep | `<external ID>` |
| `oracle_revision_id` | `text` · nullable | Identity or link for oracle revision within this record’s owning contract. [write](../../Pelagia/services/roi_interchange.py#L961) | Keep | `<external ID>` |
| `oracle_dataset_type` | `text` · nullable | Original Oracle dataset kind retained for import lineage and round trips. [write](../../Pelagia/services/roi_interchange.py#L961) | Keep | `classification` |
| `oracle_schema_version` | `text` · nullable | Version of oracle schema used to interpret or validate recorded inputs and outputs. [write](../../Pelagia/services/roi_interchange.py#L961) | Keep | `<text>` |
| `collection_id` | `uuid` · nullable | Binds membership or import to the named Review collection. [write](../../Pelagia/services/roi_interchange.py#L981) | Keep | `<UUID>` |
| `mask_policy` | `text` · required · `'preserve'::text` | Policy selecting source-mask reuse or computed mask derivation during import. [read](../../Pelagia/services/roi_interchange.py#L966) · [write](../../Pelagia/storage/roi_interchange.py#L74) | Keep | `preserve` |
| `mask_preset_revision_id` | `uuid` · nullable | Identity or link for mask preset revision within this record’s owning contract. [read](../../Pelagia/services/roi_interchange.py#L966) · [write](../../Pelagia/storage/roi_interchange.py#L74) | Keep | `<UUID>` |
| `mask_derivation_manifest` | `jsonb` · nullable | Pins the recipe and provenance for an imported or regenerated mask. [write](../../Pelagia/services/roi_interchange.py#L1018) | Keep | `{"preset_revision_id":"<preset UUID>"}` |
| `job_id` | `uuid` · nullable | Queue/job identity for traceability, status or join to initiating work. [write](../../Pelagia/workers/stages/registry_transfer.py#L149) | Keep | `<UUID>` |
| `status` | `text` · required · `'queued'::text` | Lifecycle state consulted by the module for eligibility, progress, history or display. [read](../../Pelagia/services/roi_interchange.py#L966) · [write](../../Pelagia/workers/stages/registry_transfer.py#L149) | Keep | `queued` |
| `imported_count` | `bigint` · required · `0` | Imported count for coverage, progress or reconciliation. The underlying rows remain the source where the count is derived. [write](../../Pelagia/services/roi_interchange.py#L1280) | Keep | `1` |
| `reused_count` | `bigint` · required · `0` | Reused count for coverage, progress or reconciliation. The underlying rows remain the source where the count is derived. [write](../../Pelagia/services/roi_interchange.py#L981) | Keep | `1` |
| `report` | `jsonb` · required · `'{}'::jsonb` | Structured workflow output for operator review, usually includes coverage and failure details. [read](../../Pelagia/services/roi_interchange.py#L966) · [write](../../Pelagia/services/roi_interchange.py#L981) | Keep | `{"imported_count":12,"reused_count":0}` |
| `error` | `text` · nullable | Structured failure state for diagnosis, UI and retry logic. [write](../../Pelagia/services/roi_interchange.py#L961) | Keep | `<text>` |
| `created_at` | `timestamp with time zone` · required · `now()` | Creation timestamp for ordering, provenance and record lifecycle. | Keep | `2026-01-01T12:00:00Z` |
| `started_at` | `timestamp with time zone` · nullable | Execution start timestamp used to measure progress and maintain lifecycle history. [write](../../Pelagia/services/roi_interchange.py#L961) | Keep | `2026-01-01T12:00:00Z` |
| `completed_at` | `timestamp with time zone` · nullable | Time the work unit or record reached its completed state. [read](../../Pelagia/services/roi_interchange.py#L966) · [write](../../Pelagia/services/roi_interchange.py#L981) | Keep | `2026-01-01T12:00:00Z` |

The bounded live probe returned zero rows. The examples describe the column types or likely contract shapes.

### roi_interchange_generations

Imported generation identity, source contract and manifest.

**Decision** Keep. **Allocated** 32.00 KiB. **Estimated live rows** 0. **Redacted rows** 0 distinct examples from bounded probes.

**Schema and runtime** [0066_roi_interchange.sql](../../Pelagia/storage/sql/migrations/0066_roi_interchange.sql#L62) · [Read · visible_observation_sql](../../Pelagia/storage/observation_visibility.py#L12) · [Write · import_roi_dataset](../../Pelagia/services/roi_interchange.py#L1020)

**Primary key** `(id)`

**Referenced by** [`versioned_refined_rois`](#versioned_refined_rois).

<details>
<summary>PostgreSQL constraints</summary>

- `UNIQUE (id, project_id)`
- `FOREIGN KEY (import_id, project_id) REFERENCES roi_interchange_imports(id, project_id) ON DELETE RESTRICT`
- `FOREIGN KEY (job_id, project_id) REFERENCES processing_jobs(id, project_id) ON DELETE RESTRICT`
- `PRIMARY KEY (id)`
- `FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE RESTRICT`
- `UNIQUE (project_id, import_id)`
- `CHECK ((source_dataset_type = ANY (ARRAY['classification'::text, 'mask_refinement'::text])))`

</details>

| Column | Production type and default | Use and evidence | Decision | Illustrative value |
| --- | --- | --- | --- | --- |
| `id` | `uuid` · required · `gen_random_uuid()` | Stable identity of this row, used for API references, relationships or idempotent writes. [read](../../Pelagia/storage/observation_visibility.py#L12) · [write](../../Pelagia/services/roi_interchange.py#L1020) | Keep | `<UUID>` |
| `project_id` | `uuid` · required | Project ownership and isolation. Preserve the scoped join and lifecycle fence even where project membership can be inferred. [read](../../Pelagia/storage/observation_visibility.py#L12) · [write](../../Pelagia/services/roi_interchange.py#L1020) | Keep | `<UUID>` |
| `import_id` | `uuid` · required | Identity or link for import within this record’s owning contract. [read](../../Pelagia/services/roi_interchange.py#L1026) · [write](../../Pelagia/services/roi_interchange.py#L1020) | Keep | `<UUID>` |
| `source_sha256` | `text` · required | Integrity digest of source for equality and verification. [write](../../Pelagia/services/roi_interchange.py#L1020) | Keep | `<hex digest>` |
| `source_dataset_id` | `text` · required | Identity or link for source dataset within this record’s owning contract. [write](../../Pelagia/services/roi_interchange.py#L1020) | Keep | `<external ID>` |
| `source_revision_id` | `text` · required | Identity or link for source revision within this record’s owning contract. [write](../../Pelagia/services/roi_interchange.py#L1020) | Keep | `<external ID>` |
| `source_dataset_type` | `text` · required | Dataset format/type recorded with original import provenance. [write](../../Pelagia/services/roi_interchange.py#L1020) | Keep | `classification` |
| `source_schema_name` | `text` · required | Original import contract identifier, interpreted with the source schema version. [write](../../Pelagia/services/roi_interchange.py#L1020) | Keep | `<text>` |
| `source_schema_version` | `text` · required | Version of the original format required for interoperable import and export. [write](../../Pelagia/services/roi_interchange.py#L1020) | Keep | `<text>` |
| `job_id` | `uuid` · nullable | Queue/job identity for traceability, status or join to initiating work. [read](../../Pelagia/storage/refinement_generations.py#L78) · [write](../../Pelagia/services/roi_interchange.py#L1020) | Keep | `<UUID>` |
| `fingerprint` | `text` · required | Stable equivalence signature for versioned inputs, rules or scientific output. [read](../../Pelagia/services/selection_products.py#L78) · [write](../../Pelagia/services/roi_interchange.py#L1020) | Keep | `<hex digest>` |
| `manifest` | `jsonb` · required · `'{}'::jsonb` | Versioned description of content, contract and provenance for the owning output. [read](../../Pelagia/services/selection_products.py#L78) · [write](../../Pelagia/services/roi_interchange.py#L1020) | Keep | `{"source_dataset_id":"<dataset ID>","items":[]}` |
| `created_at` | `timestamp with time zone` · required · `now()` | Creation timestamp for ordering, provenance and record lifecycle. | Keep | `2026-01-01T12:00:00Z` |
| `completed_at` | `timestamp with time zone` · nullable | Time the work unit or record reached its completed state. [read](../../Pelagia/storage/observation_visibility.py#L12) · [write](../../Pelagia/services/roi_interchange.py#L1272) | Keep | `2026-01-01T12:00:00Z` |
| `extension_stage_count` | `bigint` · nullable | Extension stage count for coverage, progress or reconciliation. The underlying rows remain the source where the count is derived. [read](../../Pelagia/services/roi_interchange.py#L1266) · [write](../../Pelagia/services/roi_interchange.py#L1260) | Keep | `1` |
| `extension_stage_digest` | `text` · nullable | Checksum of staged extension records used to validate complete staged import. [read](../../Pelagia/services/roi_interchange.py#L1266) · [write](../../Pelagia/services/roi_interchange.py#L1260) | Keep | `<hex digest>` |
| `extension_staged_at` | `timestamp with time zone` · nullable | Timestamp of extension staged for ordering, freshness or audit. [read](../../Pelagia/services/roi_interchange.py#L1266) · [write](../../Pelagia/services/roi_interchange.py#L1260) | Keep | `2026-01-01T12:00:00Z` |

The bounded live probe returned zero rows. The examples describe the column types or likely contract shapes.

### roi_interchange_items

Imported item and asset IDs mapped to Pelagia observations.

**Decision** Keep. **Allocated** 32.00 KiB. **Estimated live rows** 0. **Redacted rows** 0 distinct examples from bounded probes.

**Schema and runtime** [0066_roi_interchange.sql](../../Pelagia/storage/sql/migrations/0066_roi_interchange.sql#L180) · [Read · _freeze_history_in_cursor](../../Pelagia/storage/scientific_selections.py#L111) · [Write · import_roi_dataset](../../Pelagia/services/roi_interchange.py#L1233)

**Primary key** `(import_id, source_item_id)`

<details>
<summary>PostgreSQL constraints</summary>

- `UNIQUE (import_id, observation_id)`
- `FOREIGN KEY (import_id, project_id) REFERENCES roi_interchange_imports(id, project_id) ON DELETE RESTRICT`
- `FOREIGN KEY (observation_id, project_id) REFERENCES versioned_refined_rois(id, project_id) ON DELETE RESTRICT`
- `PRIMARY KEY (import_id, source_item_id)`
- `FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE RESTRICT`

</details>

| Column | Production type and default | Use and evidence | Decision | Illustrative value |
| --- | --- | --- | --- | --- |
| `import_id` | `uuid` · required | Identity or link for import within this record’s owning contract. [read](../../Pelagia/storage/scientific_selections.py#L111) · [write](../../Pelagia/services/roi_interchange.py#L1233) | Keep | `<UUID>` |
| `project_id` | `uuid` · required | Project ownership and isolation. Preserve the scoped join and lifecycle fence even where project membership can be inferred. [read](../../Pelagia/storage/scientific_selections.py#L111) · [write](../../Pelagia/services/roi_interchange.py#L1233) | Keep | `<UUID>` |
| `source_item_id` | `text` · required | Original interchange item ID used for extension and round-trip identity. [read](../../Pelagia/storage/scientific_selections.py#L150) · [write](../../Pelagia/services/roi_interchange.py#L1233) | Keep | `<external ID>` |
| `source_observation_id` | `text` · nullable | Identity or link for source observation within this record’s owning contract. [read](../../Pelagia/services/roi_interchange.py#L1527) · [write](../../Pelagia/services/roi_interchange.py#L1233) | Keep | `<external ID>` |
| `source_image_asset_id` | `text` · required | Identity or link for source image asset within this record’s owning contract. [write](../../Pelagia/services/roi_interchange.py#L1233) | Keep | `<external ID>` |
| `source_candidate_mask_asset_id` | `text` · nullable | Identity or link for source candidate mask asset within this record’s owning contract. [read](../../Pelagia/storage/scientific_selections.py#L111) · [write](../../Pelagia/services/roi_interchange.py#L1233) | Keep | `<external ID>` |
| `source_mask_asset_id` | `text` · nullable | Identity or link for source mask asset within this record’s owning contract. [write](../../Pelagia/services/roi_interchange.py#L1233) | Keep | `<external ID>` |
| `observation_id` | `uuid` · required | Observation identity used for downstream selection, release or result binding. [read](../../Pelagia/storage/scientific_selections.py#L111) · [write](../../Pelagia/services/roi_interchange.py#L1233) | Keep | `<UUID>` |
| `identity_map` | `jsonb` · required · `'{}'::jsonb` | Maps portable source IDs to local observation/asset identities for import idempotence and export. [write](../../Pelagia/services/roi_interchange.py#L1233) | Keep | `{"observation_id":"<observation UUID>"}` |
| `source_extensions` | `jsonb` · required · `'{}'::jsonb` | Preserves original extension context when the item is re-emitted. [read](../../Pelagia/services/roi_interchange.py#L1275) · [write](../../Pelagia/services/roi_interchange.py#L1233) | Keep historical | `{"restored_collection_names":["example collection"]}` |
| `created_at` | `timestamp with time zone` · required · `now()` | Creation timestamp for ordering, provenance and record lifecycle. | Keep | `2026-01-01T12:00:00Z` |

The bounded live probe returned zero rows. The examples describe the column types or likely contract shapes.

### roi_interchange_extension_records

Retained source extensions for fidelity and round trips.

**Decision** Compact. **Allocated** 24.00 KiB. **Estimated live rows** 0. **Redacted rows** 0 distinct examples from bounded probes.

**Schema and runtime** [0066_roi_interchange.sql](../../Pelagia/storage/sql/migrations/0066_roi_interchange.sql#L227) · [Read · _freeze_history_in_cursor](../../Pelagia/storage/scientific_selections.py#L150) · [Write · import_roi_dataset](../../Pelagia/services/roi_interchange.py#L1097)

**Primary key** `(import_id, "position")`

**Referenced by** [`scientific_selection_source_extension_records`](#scientific_selection_source_extension_records).

<details>
<summary>PostgreSQL constraints</summary>

- `CHECK ((graph_scope = ANY (ARRAY['item'::text, 'dataset'::text, 'opaque_unscoped'::text])))`
- `FOREIGN KEY (import_id, project_id) REFERENCES roi_interchange_imports(id, project_id) ON DELETE RESTRICT`
- `PRIMARY KEY (import_id, "position")`
- `CHECK (("position" >= 0))`
- `FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE RESTRICT`
- `UNIQUE (import_id, project_id, "position")`
- `CHECK ((jsonb_typeof(record) = 'object'::text))`

</details>

| Column | Production type and default | Use and evidence | Decision | Illustrative value |
| --- | --- | --- | --- | --- |
| `import_id` | `uuid` · required | Identity or link for import within this record’s owning contract. [read](../../Pelagia/storage/scientific_selections.py#L150) · [write](../../Pelagia/services/roi_interchange.py#L1097) | Keep | `<UUID>` |
| `project_id` | `uuid` · required | Project ownership and isolation. Preserve the scoped join and lifecycle fence even where project membership can be inferred. [read](../../Pelagia/storage/scientific_selections.py#L150) · [write](../../Pelagia/services/roi_interchange.py#L1097) | Keep | `<UUID>` |
| `position` | `bigint` · required | Stable ordered position for pagination, replay or exported membership. [read](../../Pelagia/storage/scientific_selections.py#L150) · [write](../../Pelagia/services/roi_interchange.py#L1097) | Keep | `1` |
| `record_type` | `text` · required | Type discriminator for a preserved source extension record. [read](../../Pelagia/services/roi_interchange.py#L1709) · [write](../../Pelagia/services/roi_interchange.py#L1097) | Keep | `<text>` |
| `source_id` | `text` · nullable | Identity or link for source within this record’s owning contract. [read](../../Pelagia/services/roi_interchange.py#L1709) · [write](../../Pelagia/services/roi_interchange.py#L1097) | Keep | `<external ID>` |
| `record` | `jsonb` · required | Vendor/contract extension record retained losslessly at the declared graph scope. [read](../../Pelagia/storage/scientific_selections.py#L150) · [write](../../Pelagia/services/roi_interchange.py#L1097) | Keep | `{"kind":"extension","data":{"comment":"example"}}` |
| `source_item_id` | `text` · nullable | Original interchange item ID used for extension and round-trip identity. [read](../../Pelagia/storage/scientific_selections.py#L150) · [write](../../Pelagia/services/roi_interchange.py#L1097) | Keep | `<external ID>` |
| `graph_scope` | `text` · required · `'opaque_unscoped'::text` | Distinguishes source graph/item-scoped extension or payload references for correct re-export. [read](../../Pelagia/storage/scientific_selections.py#L150) · [write](../../Pelagia/services/roi_interchange.py#L1097) | Keep | `opaque_unscoped` |

The bounded live probe returned zero rows. The examples describe the column types or likely contract shapes.

### roi_interchange_payloads

Import-side payload descriptors and content hashes. Check shared references before cleanup.

**Decision** Tier. **Allocated** 24.00 KiB. **Estimated live rows** 0. **Redacted rows** 0 distinct examples from bounded probes.

**Schema and runtime** [0066_roi_interchange.sql](../../Pelagia/storage/sql/migrations/0066_roi_interchange.sql#L206) · [Read · _freeze_history_in_cursor](../../Pelagia/storage/scientific_selections.py#L111) · [Write · _import_oracle_evidence](../../Pelagia/services/roi_interchange.py#L779)

**Primary key** `(import_id, source_asset_id)`

**Referenced by** [`scientific_selection_source_payloads`](#scientific_selection_source_payloads).

<details>
<summary>PostgreSQL constraints</summary>

- `CHECK ((graph_scope = ANY (ARRAY['item'::text, 'dataset'::text, 'opaque_unscoped'::text])))`
- `FOREIGN KEY (import_id, project_id) REFERENCES roi_interchange_imports(id, project_id) ON DELETE RESTRICT`
- `CHECK ((payload_bytes >= 0))`
- `CHECK ((payload_sha256 ~ '^[0-9a-f]{64}$'::text))`
- `PRIMARY KEY (import_id, source_asset_id)`
- `FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE RESTRICT`
- `UNIQUE (import_id, project_id, source_asset_id)`

</details>

| Column | Production type and default | Use and evidence | Decision | Illustrative value |
| --- | --- | --- | --- | --- |
| `import_id` | `uuid` · required | Identity or link for import within this record’s owning contract. [read](../../Pelagia/storage/scientific_selections.py#L111) · [write](../../Pelagia/services/roi_interchange.py#L779) | Keep | `<UUID>` |
| `project_id` | `uuid` · required | Project ownership and isolation. Preserve the scoped join and lifecycle fence even where project membership can be inferred. [read](../../Pelagia/storage/scientific_selections.py#L111) · [write](../../Pelagia/services/roi_interchange.py#L779) | Keep | `<UUID>` |
| `source_asset_id` | `text` · required | Original interchange asset identity used to map and deduplicate exported payloads. [read](../../Pelagia/storage/scientific_selections.py#L111) · [write](../../Pelagia/services/roi_interchange.py#L779) | Keep | `<external ID>` |
| `payload_ref` | `text` · required | Payload plane/output. Stored payload locator used for loading, archive inventory and reference-aware cleanup. [read](../../Pelagia/storage/scientific_selections.py#L111) · [write](../../Pelagia/services/roi_interchange.py#L779) | Keep | `<reference key>` |
| `payload_sha256` | `text` · required | Payload plane/output. Integrity digest of the bound content or manifest. [read](../../Pelagia/storage/scientific_selections.py#L173) · [write](../../Pelagia/services/roi_interchange.py#L779) | Keep | `<hex digest>` |
| `payload_bytes` | `bigint` · required | Payload plane/output. Encoded byte length used for integrity, transfer or storage accounting. [read](../../Pelagia/storage/project_archive_inventory.py#L386) · [write](../../Pelagia/services/roi_interchange.py#L779) | Keep | `1` |
| `encoding` | `text` · required | Codec used to encode/decode the underlying bytes. [read](../../Pelagia/services/roi_interchange.py#L1527) · [write](../../Pelagia/services/roi_interchange.py#L779) | Keep | `zstd` |
| `media_type` | `text` · nullable | MIME type associated with an asset/evidence payload. [write](../../Pelagia/services/roi_interchange.py#L779) | Keep | `application/octet-stream` |
| `shape` | `jsonb` · nullable | Array dimensions required to reconstruct or validate the payload. [read](../../Pelagia/services/roi_interchange.py#L1527) · [write](../../Pelagia/services/roi_interchange.py#L779) | Keep | `[96,128]` |
| `dtype` | `text` · nullable | Numerical element type required to interpret a typed payload. [read](../../Pelagia/services/roi_interchange.py#L1527) · [write](../../Pelagia/services/roi_interchange.py#L779) | Keep | `float32` |
| `original_filename` | `text` · nullable | Original display filename preserved across portable storage and re-export. [write](../../Pelagia/services/roi_interchange.py#L1238) | Keep | `<text>` |
| `metadata` | `jsonb` · required · `'{}'::jsonb` | Extensions and provenance carried with an imported payload descriptor. [write](../../Pelagia/services/roi_interchange.py#L779) | Keep | `{}` |
| `source_item_id` | `text` · nullable | Original interchange item ID used for extension and round-trip identity. [read](../../Pelagia/storage/scientific_selections.py#L173) · [write](../../Pelagia/services/roi_interchange.py#L779) | Keep | `<external ID>` |
| `graph_scope` | `text` · required · `'opaque_unscoped'::text` | Distinguishes source graph/item-scoped extension or payload references for correct re-export. [read](../../Pelagia/storage/scientific_selections.py#L173) · [write](../../Pelagia/services/roi_interchange.py#L779) | Keep | `opaque_unscoped` |

The bounded live probe returned zero rows. The examples describe the column types or likely contract shapes.

### roi_interchange_exports

Export request, target selection, artifact status and filesystem reference. Apply artifact lifecycle separately from audit record.

**Decision** Expire. **Allocated** 40.00 KiB. **Estimated live rows** 0. **Redacted rows** 0 distinct examples from bounded probes.

**Schema and runtime** [0066_roi_interchange.sql](../../Pelagia/storage/sql/migrations/0066_roi_interchange.sql#L239) · [Read · submit_export](../../Pelagia/storage/roi_interchange.py#L155) · [Write · submit_export](../../Pelagia/storage/roi_interchange.py#L145)

**Primary key** `(id)`

<details>
<summary>PostgreSQL constraints</summary>

- `CHECK (((artifact_size_bytes IS NULL) OR (artifact_size_bytes >= 0)))`
- `UNIQUE (id, project_id)`
- `FOREIGN KEY (job_id, project_id) REFERENCES processing_jobs(id, project_id) ON DELETE RESTRICT`
- `FOREIGN KEY (owner_user_id) REFERENCES users(id) ON DELETE RESTRICT`
- `PRIMARY KEY (id)`
- `FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE RESTRICT`
- `UNIQUE NULLS NOT DISTINCT (project_id, owner_user_id, request_id)`
- `FOREIGN KEY (selection_id, project_id) REFERENCES scientific_selections(id, project_id) ON DELETE RESTRICT`
- `CHECK ((status = ANY (ARRAY['queued'::text, 'running'::text, 'completed'::text, 'cancelled'::text, 'failed'::text])))`
- `CHECK ((task = ANY (ARRAY['classification'::text, 'mask_refinement'::text])))`

</details>

| Column | Production type and default | Use and evidence | Decision | Illustrative value |
| --- | --- | --- | --- | --- |
| `id` | `uuid` · required · `gen_random_uuid()` | Stable identity of this row, used for API references, relationships or idempotent writes. [read](../../Pelagia/workers/stages/registry_transfer.py#L178) · [write](../../Pelagia/storage/roi_interchange.py#L172) | Keep | `<UUID>` |
| `project_id` | `uuid` · required | Project ownership and isolation. Preserve the scoped join and lifecycle fence even where project membership can be inferred. [read](../../Pelagia/workers/stages/registry_transfer.py#L178) · [write](../../Pelagia/workers/stages/registry_transfer.py#L211) | Keep | `<UUID>` |
| `owner_user_id` | `uuid` · nullable | Stable owner identity used for request authorization and history. [read](../../Pelagia/storage/roi_interchange.py#L155) · [write](../../Pelagia/storage/roi_interchange.py#L145) | Keep | `<UUID>` |
| `request_id` | `uuid` · required | Correlates and deduplicates an incoming operation under its owning scope. [read](../../Pelagia/storage/roi_interchange.py#L155) · [write](../../Pelagia/storage/roi_interchange.py#L145) | Keep | `<UUID>` |
| `request_digest` | `text` · required | Confirms an idempotency key is reused with equivalent request contents. [write](../../Pelagia/storage/roi_interchange.py#L145) | Keep | `<hex digest>` |
| `selection_id` | `uuid` · required | Binds an export, operation or frozen member to its scientific selection. [read](../../Pelagia/workers/stages/registry_transfer.py#L178) · [write](../../Pelagia/storage/roi_interchange.py#L145) | Keep | `<UUID>` |
| `task` | `text` · required | Model, export, or interchange task that selects the intended processing contract. [write](../../Pelagia/storage/roi_interchange.py#L145) | Keep | `classification` |
| `name` | `text` · required | Human-readable or contract-local name used for selection, display and export. [write](../../Pelagia/storage/roi_interchange.py#L145) | Keep | `<text>` |
| `require_verified` | `boolean` · required · `true` | Require verified flag in the owning workflow. See table constraints and callers for transitions. [write](../../Pelagia/storage/roi_interchange.py#L145) | Keep | `true` |
| `job_id` | `uuid` · nullable | Queue/job identity for traceability, status or join to initiating work. [write](../../Pelagia/workers/stages/registry_transfer.py#L211) | Keep | `<UUID>` |
| `status` | `text` · required · `'queued'::text` | Lifecycle state consulted by the module for eligibility, progress, history or display. [write](../../Pelagia/workers/stages/registry_transfer.py#L211) | Keep | `queued` |
| `artifact_path` | `text` · nullable | Generated or registered artifact locator used for downloads and housekeeping. [read](../../Pelagia/storage/project_archive_inventory.py#L467) · [write](../../Pelagia/services/roi_interchange.py#L1756) | Keep | `<locator>` |
| `artifact_sha256` | `text` · nullable | Content digest used to verify the artifact at its registered location. [read](../../Pelagia/storage/project_archive_inventory.py#L467) · [write](../../Pelagia/services/roi_interchange.py#L1756) | Keep | `<hex digest>` |
| `artifact_size_bytes` | `bigint` · nullable | Export artifact byte length for integrity, coverage and download metadata. [read](../../Pelagia/storage/project_archive_inventory.py#L467) · [write](../../Pelagia/services/roi_interchange.py#L1756) | Keep | `1` |
| `report` | `jsonb` · required · `'{}'::jsonb` | Structured workflow output for operator review, usually includes coverage and failure details. [write](../../Pelagia/services/roi_interchange.py#L1756) | Keep | `{"exported_count":12}` |
| `error` | `text` · nullable | Structured failure state for diagnosis, UI and retry logic. [write](../../Pelagia/services/roi_interchange.py#L1511) | Keep | `<text>` |
| `created_at` | `timestamp with time zone` · required · `now()` | Creation timestamp for ordering, provenance and record lifecycle. | Keep | `2026-01-01T12:00:00Z` |
| `started_at` | `timestamp with time zone` · nullable | Execution start timestamp used to measure progress and maintain lifecycle history. [write](../../Pelagia/services/roi_interchange.py#L1511) | Keep | `2026-01-01T12:00:00Z` |
| `completed_at` | `timestamp with time zone` · nullable | Time the work unit or record reached its completed state. [write](../../Pelagia/services/roi_interchange.py#L1756) | Keep | `2026-01-01T12:00:00Z` |

The bounded live probe returned zero rows. The examples describe the column types or likely contract shapes.

## Telemetry, timelines, archives, and storage migration detail

### telemetry_parameters

Scientific parameter meaning and canonical unit.

**Decision** Keep. **Allocated** 32.00 KiB. **Estimated live rows** 0. **Redacted rows** 0 distinct examples from bounded probes.

**Schema and runtime** [0010_telemetry.sql](../../Pelagia/storage/sql/migrations/0010_telemetry.sql#L63) · [Read · _telemetry_filter_clauses](../../Pelagia/storage/postgres.py#L4313) · [Write · ingest_telemetry](../../Pelagia/storage/postgres.py#L12814)

**Primary key** `(id)`

**Referenced by** [`telemetry_streams`](#telemetry_streams).

<details>
<summary>PostgreSQL constraints</summary>

- `UNIQUE (id, project_id)`
- `PRIMARY KEY (id)`
- `FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE`
- `UNIQUE (project_id, parameter_key)`

</details>

| Column | Production type and default | Use and evidence | Decision | Illustrative value |
| --- | --- | --- | --- | --- |
| `id` | `uuid` · required · `gen_random_uuid()` | Stable identity of this row, used for API references, relationships or idempotent writes. [read](../../Pelagia/storage/postgres.py#L4313) · [write](../../Pelagia/storage/postgres.py#L12814) | Keep | `<UUID>` |
| `project_id` | `uuid` · required | Project ownership and isolation. Preserve the scoped join and lifecycle fence even where project membership can be inferred. [read](../../Pelagia/storage/postgres.py#L12831) · [write](../../Pelagia/storage/postgres.py#L12814) | Keep | `<UUID>` |
| `parameter_key` | `text` · required | Lookup/deduplication key for parameter within the owning scope. [read](../../Pelagia/storage/postgres.py#L4313) · [write](../../Pelagia/storage/postgres.py#L12814) | Keep | `<reference key>` |
| `display_name` | `text` · nullable | Human-readable text independent of the stable key. [write](../../Pelagia/storage/postgres.py#L12814) | Keep | `<text>` |
| `definition` | `text` · nullable | Definition for the experiment, vocabulary entry or parameter under review. [read](../../Pelagia/storage/postgres.py#L12831) · [write](../../Pelagia/storage/postgres.py#L12814) | Keep | `<text>` |
| `standard_name` | `text` · nullable | External scientific standard parameter identifier where defined. [read](../../Pelagia/storage/postgres.py#L12831) · [write](../../Pelagia/storage/postgres.py#L12814) | Keep | `<text>` |
| `canonical_unit` | `text` · required | Authoritative scientific unit for the mapped physical parameter. [read](../../Pelagia/storage/postgres.py#L13084) · [write](../../Pelagia/storage/postgres.py#L12814) | Keep | `<text>` |
| `metadata` | `jsonb` · required · `'{}'::jsonb` | Extensible attributes interpreted by the owning code and archive/export paths. Inspect per-table sample keys before promoting or retiring any key. [write](../../Pelagia/storage/postgres.py#L12814) | Keep | `{}` |
| `created_at` | `timestamp with time zone` · required · `now()` | Creation timestamp for ordering, provenance and record lifecycle. | Keep | `2026-01-01T12:00:00Z` |
| `updated_at` | `timestamp with time zone` · required · `now()` | Latest mutable state timestamp, used for freshness, version checks or listing. | Keep | `2026-01-01T12:00:00Z` |

The bounded live probe returned zero rows. The examples describe the column types or likely contract shapes.

### telemetry_sensors

Sensor identity and instrument metadata.

**Decision** Keep. **Allocated** 32.00 KiB. **Estimated live rows** 0. **Redacted rows** 0 distinct examples from bounded probes.

**Schema and runtime** [0010_telemetry.sql](../../Pelagia/storage/sql/migrations/0010_telemetry.sql#L48) · [Read · ingest_telemetry](../../Pelagia/storage/postgres.py#L12868) · [Write · ingest_telemetry](../../Pelagia/storage/postgres.py#L12852)

**Primary key** `(id)`

**Referenced by** [`telemetry_streams`](#telemetry_streams).

<details>
<summary>PostgreSQL constraints</summary>

- `UNIQUE (id, project_id)`
- `PRIMARY KEY (id)`
- `FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE`
- `UNIQUE (project_id, sensor_key)`

</details>

| Column | Production type and default | Use and evidence | Decision | Illustrative value |
| --- | --- | --- | --- | --- |
| `id` | `uuid` · required · `gen_random_uuid()` | Stable identity of this row, used for API references, relationships or idempotent writes. [read](../../Pelagia/storage/postgres.py#L13084) · [write](../../Pelagia/storage/postgres.py#L12852) | Keep | `<UUID>` |
| `project_id` | `uuid` · required | Project ownership and isolation. Preserve the scoped join and lifecycle fence even where project membership can be inferred. [read](../../Pelagia/storage/postgres.py#L12868) · [write](../../Pelagia/storage/postgres.py#L12852) | Keep | `<UUID>` |
| `sensor_key` | `text` · required | Lookup/deduplication key for sensor within the owning scope. [read](../../Pelagia/storage/postgres.py#L13084) · [write](../../Pelagia/storage/postgres.py#L12852) | Keep | `<reference key>` |
| `display_name` | `text` · nullable | Human-readable text independent of the stable key. [read](../../Pelagia/storage/postgres.py#L13084) · [write](../../Pelagia/storage/postgres.py#L12852) | Keep | `<text>` |
| `manufacturer` | `text` · nullable | Sensor maker recorded for scientific instrument provenance. [read](../../Pelagia/storage/postgres.py#L12868) · [write](../../Pelagia/storage/postgres.py#L12852) | Keep | `<text>` |
| `model` | `text` · nullable | Sensor model recorded for scientific instrument provenance. [read](../../Pelagia/storage/postgres.py#L12868) · [write](../../Pelagia/storage/postgres.py#L12852) | Keep | `<text>` |
| `serial_number` | `text` · nullable | Physical sensor serial identity used to distinguish instruments. [read](../../Pelagia/storage/postgres.py#L12868) · [write](../../Pelagia/storage/postgres.py#L12852) | Keep | `<text>` |
| `metadata` | `jsonb` · required · `'{}'::jsonb` | Extensible attributes interpreted by the owning code and archive/export paths. Inspect per-table sample keys before promoting or retiring any key. [write](../../Pelagia/storage/postgres.py#L12852) | Keep | `{}` |
| `created_at` | `timestamp with time zone` · required · `now()` | Creation timestamp for ordering, provenance and record lifecycle. | Keep | `2026-01-01T12:00:00Z` |
| `updated_at` | `timestamp with time zone` · required · `now()` | Latest mutable state timestamp, used for freshness, version checks or listing. | Keep | `2026-01-01T12:00:00Z` |

The bounded live probe returned zero rows. The examples describe the column types or likely contract shapes.

### telemetry_sources

Source, parser version, observation coverage and source payload identity.

**Decision** Keep. **Allocated** 48.00 KiB. **Estimated live rows** 0. **Redacted rows** 0 distinct examples from bounded probes.

**Schema and runtime** [0010_telemetry.sql](../../Pelagia/storage/sql/migrations/0010_telemetry.sql#L22) · [Read · migrate_project](../../Pelagia/services/migrate_cold_storage.py#L45) · [Write · ingest_telemetry](../../Pelagia/storage/postgres.py#L12931)

**Primary key** `(id)`

**Referenced by** [`telemetry_streams`](#telemetry_streams), [`timeline_events`](#timeline_events).

<details>
<summary>PostgreSQL constraints</summary>

- `UNIQUE (id, project_id, run_id)`
- `CHECK ((import_status = ANY (ARRAY['importing'::text, 'ready'::text, 'failed'::text])))`
- `CHECK ((observation_count >= 0))`
- `PRIMARY KEY (id)`
- `FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE`
- `UNIQUE (raw_asset_id)`
- `FOREIGN KEY (raw_asset_id, project_id, run_id) REFERENCES raw_assets(id, project_id, run_id) ON DELETE RESTRICT`
- `FOREIGN KEY (run_id, project_id) REFERENCES runs(id, project_id) ON DELETE CASCADE`

</details>

| Column | Production type and default | Use and evidence | Decision | Illustrative value |
| --- | --- | --- | --- | --- |
| `id` | `uuid` · required · `gen_random_uuid()` | Stable identity of this row, used for API references, relationships or idempotent writes. [read](../../Pelagia/services/migrate_cold_storage.py#L45) · [write](../../Pelagia/storage/postgres.py#L13000) | Keep | `<UUID>` |
| `project_id` | `uuid` · required | Project ownership and isolation. Preserve the scoped join and lifecycle fence even where project membership can be inferred. [read](../../Pelagia/storage/project_archive_inventory.py#L376) · [write](../../Pelagia/storage/postgres.py#L12931) | Keep | `<UUID>` |
| `run_id` | `uuid` · required | Binds the record to its acquisition run or, for externally registered model artifacts, the Oracle run. [read](../../Pelagia/storage/postgres.py#L13260) · [write](../../Pelagia/storage/postgres.py#L12931) | Keep | `<UUID>` |
| `raw_asset_id` | `uuid` · required | Identity or link for raw asset within this record’s owning contract. [read](../../Pelagia/storage/project_archive_inventory.py#L376) · [write](../../Pelagia/storage/postgres.py#L12931) | Keep | `<UUID>` |
| `format` | `text` · required | Versioned on-disk or interchange representation needed for decoding. [write](../../Pelagia/storage/postgres.py#L12931) | Keep | `zstd` |
| `parser_name` | `text` · required | Ingestion parser implementation used to interpret source telemetry. [write](../../Pelagia/storage/postgres.py#L12931) | Keep | `<text>` |
| `parser_version` | `text` · required | Version of parser used to interpret or validate recorded inputs and outputs. [write](../../Pelagia/storage/postgres.py#L12931) | Keep | `<text>` |
| `import_status` | `text` · required · `'importing'::text` | Ingestion lifecycle state used to publish and expose completed telemetry. [read](../../Pelagia/storage/postgres.py#L13020) · [write](../../Pelagia/storage/postgres.py#L12931) | Keep | `importing` |
| `observed_start_at` | `timestamp with time zone` · nullable | Timestamp of observed start for ordering, freshness or audit. [write](../../Pelagia/storage/postgres.py#L13000) | Keep | `2026-01-01T12:00:00Z` |
| `observed_end_at` | `timestamp with time zone` · nullable | Timestamp of observed end for ordering, freshness or audit. [write](../../Pelagia/storage/postgres.py#L13000) | Keep | `2026-01-01T12:00:00Z` |
| `observation_count` | `bigint` · required · `0` | Observation count for coverage, progress or reconciliation. The underlying rows remain the source where the count is derived. [write](../../Pelagia/storage/postgres.py#L13000) | Keep | `1` |
| `metadata` | `jsonb` · required · `'{}'::jsonb` | Extensible attributes interpreted by the owning code and archive/export paths. Inspect per-table sample keys before promoting or retiring any key. [write](../../Pelagia/storage/postgres.py#L12931) | Keep | `{}` |
| `imported_at` | `timestamp with time zone` · nullable | Timestamp of imported for ordering, freshness or audit. [write](../../Pelagia/storage/postgres.py#L13000) | Keep | `2026-01-01T12:00:00Z` |
| `created_at` | `timestamp with time zone` · required · `now()` | Creation timestamp for ordering, provenance and record lifecycle. [read](../../Pelagia/storage/postgres.py#L13047) | Keep | `2026-01-01T12:00:00Z` |
| `import_key` | `text` · nullable | Lookup/deduplication key for import within the owning scope. [read](../../Pelagia/storage/postgres.py#L12771) · [write](../../Pelagia/storage/postgres.py#L12931) | Keep | `<reference key>` |
| `source_payload_key` | `text` · nullable | Lookup/deduplication key for source payload within the owning scope. [read](../../Pelagia/storage/project_archive_inventory.py#L376) · [write](../../Pelagia/storage/postgres.py#L12931) | Keep | `<reference key>` |

The bounded live probe returned zero rows. The examples describe the column types or likely contract shapes.

### telemetry_streams

Project/run source and sensor binding, sampling, interpolation and QC configuration.

**Decision** Keep. **Allocated** 104.00 KiB. **Estimated live rows** 0. **Redacted rows** 0 distinct examples from bounded probes.

**Schema and runtime** [0010_telemetry.sql](../../Pelagia/storage/sql/migrations/0010_telemetry.sql#L78) · [Read · _telemetry_filter_clauses](../../Pelagia/storage/postgres.py#L4313) · [Write · ingest_telemetry](../../Pelagia/storage/postgres.py#L12951)

**Primary key** `(id)`

**Referenced by** [`telemetry_observations`](#telemetry_observations).

<details>
<summary>PostgreSQL constraints</summary>

- `UNIQUE (id, project_id)`
- `CHECK ((interpolation = ANY (ARRAY['linear'::text, 'nearest'::text, 'previous'::text, 'none'::text])))`
- `CHECK (((interpolation = 'none'::text) OR (max_gap IS NOT NULL)))`
- `CHECK (((max_gap IS NULL) OR (max_gap > '00:00:00'::interval)))`
- `FOREIGN KEY (parameter_id, project_id) REFERENCES telemetry_parameters(id, project_id) ON DELETE RESTRICT`
- `PRIMARY KEY (id)`
- `UNIQUE (public_id)`
- `CHECK (((sampling_rate_hz IS NULL) OR (sampling_rate_hz > (0)::double precision)))`
- `FOREIGN KEY (sensor_id, project_id) REFERENCES telemetry_sensors(id, project_id) ON DELETE RESTRICT`
- `FOREIGN KEY (source_id, project_id, run_id) REFERENCES telemetry_sources(id, project_id, run_id) ON DELETE CASCADE`
- `UNIQUE (source_id, stream_key)`

</details>

| Column | Production type and default | Use and evidence | Decision | Illustrative value |
| --- | --- | --- | --- | --- |
| `id` | `bigint` · required | Stable identity of this row, used for API references, relationships or idempotent writes. [read](../../Pelagia/storage/postgres.py#L4313) | Keep | `1` |
| `public_id` | `uuid` · required · `gen_random_uuid()` | Identity or link for public within this record’s owning contract. | Keep | `<UUID>` |
| `project_id` | `uuid` · required | Project ownership and isolation. Preserve the scoped join and lifecycle fence even where project membership can be inferred. [read](../../Pelagia/storage/postgres.py#L4313) · [write](../../Pelagia/storage/postgres.py#L12951) | Keep | `<UUID>` |
| `run_id` | `uuid` · required | Binds the record to its acquisition run or, for externally registered model artifacts, the Oracle run. [read](../../Pelagia/storage/postgres.py#L4313) · [write](../../Pelagia/storage/postgres.py#L12951) | Keep | `<UUID>` |
| `source_id` | `uuid` · required | Identity or link for source within this record’s owning contract. [read](../../Pelagia/storage/postgres.py#L12783) · [write](../../Pelagia/storage/postgres.py#L12951) | Keep | `<UUID>` |
| `sensor_id` | `uuid` · required | Identity or link for sensor within this record’s owning contract. [read](../../Pelagia/storage/postgres.py#L13084) · [write](../../Pelagia/storage/postgres.py#L12951) | Keep | `<UUID>` |
| `parameter_id` | `uuid` · required | Identity or link for parameter within this record’s owning contract. [read](../../Pelagia/storage/postgres.py#L4313) · [write](../../Pelagia/storage/postgres.py#L12951) | Keep | `<UUID>` |
| `stream_key` | `text` · required | Lookup/deduplication key for stream within the owning scope. [read](../../Pelagia/storage/postgres.py#L13084) · [write](../../Pelagia/storage/postgres.py#L12951) | Keep | `<reference key>` |
| `native_unit` | `text` · required | Unit of observed values before canonical conversion. [write](../../Pelagia/storage/postgres.py#L12951) | Keep | `<text>` |
| `sampling_rate_hz` | `double precision` · nullable | Declared sample frequency used to characterize the stream. [write](../../Pelagia/storage/postgres.py#L12951) | Keep | `1` |
| `interpolation` | `text` · required · `'none'::text` | Method for aligning measurements to query or frame times. [read](../../Pelagia/storage/postgres.py#L4313) · [write](../../Pelagia/storage/postgres.py#L12951) | Keep | `none` |
| `max_gap` | `interval` · nullable | Bounds interpolation when joining sensor readings onto frames and timelines. [read](../../Pelagia/storage/postgres.py#L4313) · [write](../../Pelagia/storage/postgres.py#L12951) | Keep | `00:00:05` |
| `priority` | `integer` · required · `100` | Scheduling order or stream tie-breaking priority. [read](../../Pelagia/storage/postgres.py#L4313) · [write](../../Pelagia/storage/postgres.py#L12951) | Keep | `1` |
| `is_default` | `boolean` · required · `false` | Is default flag in the owning workflow. See table constraints and callers for transitions. [read](../../Pelagia/storage/postgres.py#L4313) · [write](../../Pelagia/storage/postgres.py#L12951) | Keep | `true` |
| `qc_scheme` | `text` · nullable | Defines interpretation of QC flags and optionally their mapping for a stream. [write](../../Pelagia/storage/postgres.py#L12951) | Keep | `example-qc-v1` |
| `metadata` | `jsonb` · required · `'{}'::jsonb` | Extensible attributes interpreted by the owning code and archive/export paths. Inspect per-table sample keys before promoting or retiring any key. [read](../../Pelagia/storage/postgres.py#L4313) · [write](../../Pelagia/storage/postgres.py#L12951) | Keep | `{}` |
| `created_at` | `timestamp with time zone` · required · `now()` | Creation timestamp for ordering, provenance and record lifecycle. | Keep | `2026-01-01T12:00:00Z` |

The bounded live probe returned zero rows. The examples describe the column types or likely contract shapes.

### telemetry_observations

Timestamped value/QC facts, physically partitioned. Evaluate compression only with exact numerical and time fidelity.

**Decision** Keep. **Allocated** 64.00 KiB. **Estimated live rows** 0. **Redacted rows** 0 distinct examples from bounded probes.

**Schema and runtime** [0010_telemetry.sql](../../Pelagia/storage/sql/migrations/0010_telemetry.sql#L115) · [Read · _telemetry_filter_clauses](../../Pelagia/storage/postgres.py#L4313) · [COPY ingestion](../../Pelagia/storage/postgres.py#L12985)

**Primary key** `(stream_id, observed_at)`

<details>
<summary>PostgreSQL constraints</summary>

- `PRIMARY KEY (stream_id, observed_at)`
- `FOREIGN KEY (stream_id) REFERENCES telemetry_streams(id) ON DELETE CASCADE`
- `CHECK (((value > '-Infinity'::double precision) AND (value < 'Infinity'::double precision)))`

</details>

| Column | Production type and default | Use and evidence | Decision | Illustrative value |
| --- | --- | --- | --- | --- |
| `stream_id` | `bigint` · required | Identity or link for stream within this record’s owning contract. [read](../../Pelagia/storage/postgres.py#L4313) | Keep | `1` |
| `observed_at` | `timestamp with time zone` · required | Timestamp of a telemetry measurement in the stream's observation timebase. [read](../../Pelagia/storage/postgres.py#L4313) | Keep | `2026-01-01T12:00:00Z` |
| `value` | `double precision` · required | Scientific reading or event value. Interpret under the linked parameter/event contract. [read](../../Pelagia/storage/postgres.py#L4313) | Keep | `1` |
| `qc_flag` | `smallint` · nullable | Observation QC indicator interpreted using the parent stream's QC scheme. [read](../../Pelagia/storage/postgres.py#L4313) | Keep | `1` |

The bounded live probe returned zero rows. The examples describe the column types or likely contract shapes.

### timeline_event_types

Project vocabulary for timed events.

**Decision** Keep. **Allocated** 32.00 KiB. **Estimated live rows** 0. **Redacted rows** 0 distinct examples from bounded probes.

**Schema and runtime** [0010_telemetry.sql](../../Pelagia/storage/sql/migrations/0010_telemetry.sql#L134) · [Read · create_timeline_event_type](../../Pelagia/storage/postgres.py#L13218) · [Write · create_timeline_event_type](../../Pelagia/storage/postgres.py#L13208)

**Primary key** `(id)`

**Referenced by** [`timeline_events`](#timeline_events).

<details>
<summary>PostgreSQL constraints</summary>

- `UNIQUE (id, project_id)`
- `PRIMARY KEY (id)`
- `UNIQUE (project_id, event_type_key)`
- `FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE`

</details>

| Column | Production type and default | Use and evidence | Decision | Illustrative value |
| --- | --- | --- | --- | --- |
| `id` | `uuid` · required · `gen_random_uuid()` | Stable identity of this row, used for API references, relationships or idempotent writes. [read](../../Pelagia/storage/postgres.py#L13260) | Keep | `<UUID>` |
| `project_id` | `uuid` · required | Project ownership and isolation. Preserve the scoped join and lifecycle fence even where project membership can be inferred. [read](../../Pelagia/storage/postgres.py#L13260) · [write](../../Pelagia/storage/postgres.py#L13208) | Keep | `<UUID>` |
| `event_type_key` | `text` · required | Lookup/deduplication key for event type within the owning scope. [read](../../Pelagia/storage/postgres.py#L13287) · [write](../../Pelagia/storage/postgres.py#L13208) | Keep | `<reference key>` |
| `display_name` | `text` · nullable | Human-readable text independent of the stable key. [read](../../Pelagia/storage/postgres.py#L13287) · [write](../../Pelagia/storage/postgres.py#L13208) | Keep | `<text>` |
| `description` | `text` · nullable | Free-form human-readable description of the entity or field. [write](../../Pelagia/storage/postgres.py#L13208) | Keep | `<text>` |
| `metadata` | `jsonb` · required · `'{}'::jsonb` | Extensible attributes interpreted by the owning code and archive/export paths. Inspect per-table sample keys before promoting or retiring any key. [write](../../Pelagia/storage/postgres.py#L13208) | Keep | `{}` |
| `created_at` | `timestamp with time zone` · required · `now()` | Creation timestamp for ordering, provenance and record lifecycle. | Keep | `2026-01-01T12:00:00Z` |
| `updated_at` | `timestamp with time zone` · required · `now()` | Latest mutable state timestamp, used for freshness, version checks or listing. | Keep | `2026-01-01T12:00:00Z` |

The bounded live probe returned zero rows. The examples describe the column types or likely contract shapes.

### timeline_events

Time intervals, source, event value and actor.

**Decision** Keep. **Allocated** 64.00 KiB. **Estimated live rows** 0. **Redacted rows** 0 distinct examples from bounded probes.

**Schema and runtime** [0010_telemetry.sql](../../Pelagia/storage/sql/migrations/0010_telemetry.sql#L147) · [Read · get_timeline_event](../../Pelagia/storage/postgres.py#L13287) · [Write · create_timeline_event](../../Pelagia/storage/postgres.py#L13260)

**Primary key** `(id)`

<details>
<summary>PostgreSQL constraints</summary>

- `FOREIGN KEY (created_by) REFERENCES users(id) ON DELETE SET NULL`
- `FOREIGN KEY (event_type_id, project_id) REFERENCES timeline_event_types(id, project_id) ON DELETE RESTRICT`
- `PRIMARY KEY (id)`
- `FOREIGN KEY (run_id, project_id) REFERENCES runs(id, project_id) ON DELETE CASCADE`
- `FOREIGN KEY (source_id, project_id, run_id) REFERENCES telemetry_sources(id, project_id, run_id) ON DELETE RESTRICT`
- `CHECK (((end_at IS NULL) OR (end_at >= start_at)))`

</details>

| Column | Production type and default | Use and evidence | Decision | Illustrative value |
| --- | --- | --- | --- | --- |
| `id` | `uuid` · required · `gen_random_uuid()` | Stable identity of this row, used for API references, relationships or idempotent writes. [read](../../Pelagia/storage/postgres.py#L13287) · [write](../../Pelagia/storage/postgres.py#L13398) | Keep | `<UUID>` |
| `project_id` | `uuid` · required | Project ownership and isolation. Preserve the scoped join and lifecycle fence even where project membership can be inferred. [read](../../Pelagia/storage/postgres.py#L13287) · [write](../../Pelagia/storage/postgres.py#L13260) | Keep | `<UUID>` |
| `run_id` | `uuid` · required | Binds the record to its acquisition run or, for externally registered model artifacts, the Oracle run. [read](../../Pelagia/storage/postgres.py#L13287) · [write](../../Pelagia/storage/postgres.py#L13260) | Keep | `<UUID>` |
| `event_type_id` | `uuid` · required | Identity or link for event type within this record’s owning contract. [read](../../Pelagia/storage/postgres.py#L13287) · [write](../../Pelagia/storage/postgres.py#L13260) | Keep | `<UUID>` |
| `source_id` | `uuid` · nullable | Identity or link for source within this record’s owning contract. [write](../../Pelagia/storage/postgres.py#L13260) | Keep | `<UUID>` |
| `start_at` | `timestamp with time zone` · required | Timestamp of start for ordering, freshness or audit. [read](../../Pelagia/storage/postgres.py#L13328) · [write](../../Pelagia/storage/postgres.py#L13260) | Keep | `2026-01-01T12:00:00Z` |
| `end_at` | `timestamp with time zone` · nullable | Timestamp of end for ordering, freshness or audit. [read](../../Pelagia/storage/postgres.py#L13427) · [write](../../Pelagia/storage/postgres.py#L13260) | Keep | `2026-01-01T12:00:00Z` |
| `value` | `text` · nullable | Event-type-dependent scientific value or attributes attached to the time interval. [write](../../Pelagia/storage/postgres.py#L13260) | Keep | `{"note":"station start"}` |
| `created_by` | `uuid` · nullable | Original event author identifier carried as timeline provenance. [write](../../Pelagia/storage/postgres.py#L13260) | Keep | `<UUID>` |
| `metadata` | `jsonb` · required · `'{}'::jsonb` | Extensible attributes interpreted by the owning code and archive/export paths. Inspect per-table sample keys before promoting or retiring any key. [write](../../Pelagia/storage/postgres.py#L13260) | Keep | `{}` |
| `created_at` | `timestamp with time zone` · required · `now()` | Creation timestamp for ordering, provenance and record lifecycle. | Keep | `2026-01-01T12:00:00Z` |
| `updated_at` | `timestamp with time zone` · required · `now()` | Latest mutable state timestamp, used for freshness, version checks or listing. | Keep | `2026-01-01T12:00:00Z` |

The bounded live probe returned zero rows. The examples describe the column types or likely contract shapes.

### project_archives

Archive registration identity and catalog hash.

**Decision** Keep. **Allocated** 24.00 KiB. **Estimated live rows** 0. **Redacted rows** 0 distinct examples from bounded probes.

**Schema and runtime** [0079_project_archive_locations.sql](../../Pelagia/storage/sql/migrations/0079_project_archive_locations.sql#L3) · [Read · lookup_archives](../../Pelagia/storage/project_search.py#L69) · [Write · _register_verified_location](../../Pelagia/services/project_archive_locations.py#L113)

**Primary key** `(id)`

**Referenced by** [`project_archive_locations`](#project_archive_locations), [`project_archive_restore_receipts`](#project_archive_restore_receipts).

<details>
<summary>PostgreSQL constraints</summary>

- `CHECK ((catalog_sha256 ~ '^[a-f0-9]{64}$'::text))`
- `PRIMARY KEY (id)`
- `FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE RESTRICT`

</details>

| Column | Production type and default | Use and evidence | Decision | Illustrative value |
| --- | --- | --- | --- | --- |
| `id` | `uuid` · required | Stable identity of this row, used for API references, relationships or idempotent writes. [read](../../Pelagia/storage/project_search.py#L69) · [write](../../Pelagia/services/project_archive_locations.py#L113) | Keep | `<UUID>` |
| `project_id` | `uuid` · required | Project ownership and isolation. Preserve the scoped join and lifecycle fence even where project membership can be inferred. [read](../../Pelagia/storage/project_search.py#L69) · [write](../../Pelagia/services/project_archive_locations.py#L113) | Keep | `<UUID>` |
| `catalog_sha256` | `text` · required | Integrity digest of catalog for equality and verification. [read](../../Pelagia/services/project_archive_locations.py#L196) · [write](../../Pelagia/services/project_archive_locations.py#L113) | Keep | `<hex digest>` |
| `exported_at` | `timestamp with time zone` · required | Timestamp of exported for ordering, freshness or audit. [read](../../Pelagia/storage/project_search.py#L69) · [write](../../Pelagia/services/project_archive_locations.py#L113) | Keep | `2026-01-01T12:00:00Z` |
| `registered_at` | `timestamp with time zone` · required · `now()` | Timestamp of registered for ordering, freshness or audit. | Keep | `2026-01-01T12:00:00Z` |

The bounded live probe returned zero rows. The examples describe the column types or likely contract shapes.

### project_archive_locations

Archive replica locator, integrity and availability.

**Decision** Keep. **Allocated** 32.00 KiB. **Estimated live rows** 0. **Redacted rows** 0 distinct examples from bounded probes.

**Schema and runtime** [0079_project_archive_locations.sql](../../Pelagia/storage/sql/migrations/0079_project_archive_locations.sql#L14) · [Read · lookup_archives](../../Pelagia/storage/project_search.py#L69) · [Write · _register_verified_location](../../Pelagia/services/project_archive_locations.py#L121)

**Primary key** `(id)`

<details>
<summary>PostgreSQL constraints</summary>

- `FOREIGN KEY (archive_id) REFERENCES project_archives(id) ON DELETE RESTRICT`
- `CHECK ((artifact_kind = ANY (ARRAY['file'::text, 'directory'::text])))`
- `CHECK ((artifact_sha256 ~ '^[a-f0-9]{64}$'::text))`
- `CHECK ((availability = ANY (ARRAY['unknown'::text, 'available'::text, 'offline'::text])))`
- `UNIQUE (locator)`
- `PRIMARY KEY (id)`

</details>

| Column | Production type and default | Use and evidence | Decision | Illustrative value |
| --- | --- | --- | --- | --- |
| `id` | `uuid` · required · `gen_random_uuid()` | Stable identity of this row, used for API references, relationships or idempotent writes. [read](../../Pelagia/storage/project_search.py#L69) · [write](../../Pelagia/services/project_archive_locations.py#L180) | Keep | `<UUID>` |
| `archive_id` | `uuid` · required | Identity or link for archive within this record’s owning contract. [read](../../Pelagia/storage/project_search.py#L69) · [write](../../Pelagia/services/project_archive_locations.py#L121) | Keep | `<UUID>` |
| `locator` | `text` · required | Archive replica location used for retrieval and availability verification. [read](../../Pelagia/storage/project_search.py#L69) · [write](../../Pelagia/services/project_archive_locations.py#L121) | Keep | `<locator>` |
| `artifact_kind` | `text` · required · `'file'::text` | Archive representation type used to select the appropriate reader. [read](../../Pelagia/storage/project_search.py#L69) · [write](../../Pelagia/services/project_archive_locations.py#L121) | Keep | `file` |
| `artifact_sha256` | `text` · required | Content digest used to verify the artifact at its registered location. [read](../../Pelagia/services/project_archive_locations.py#L196) · [write](../../Pelagia/services/project_archive_locations.py#L121) | Keep | `<hex digest>` |
| `availability` | `text` · required · `'unknown'::text` | Archive locator status based on the most recent availability check. [read](../../Pelagia/storage/project_search.py#L69) · [write](../../Pelagia/services/project_archive_locations.py#L129) | Keep | `unknown` |
| `checked_at` | `timestamp with time zone` · nullable | Timestamp of checked for ordering, freshness or audit. [read](../../Pelagia/storage/project_search.py#L69) · [write](../../Pelagia/services/project_archive_locations.py#L129) | Keep | `2026-01-01T12:00:00Z` |
| `registered_at` | `timestamp with time zone` · required · `now()` | Timestamp of registered for ordering, freshness or audit. | Keep | `2026-01-01T12:00:00Z` |

The bounded live probe returned zero rows. The examples describe the column types or likely contract shapes.

### project_payload_migration

Migration operation gate and verified completion state. Retire only when the migration contract allows.

**Decision** Keep. **Allocated** 16.00 KiB. **Estimated live rows** 0. **Redacted rows** 0 distinct examples from bounded probes.

**Schema and runtime** [0078_project_payload_stores.sql](../../Pelagia/storage/sql/migrations/0078_project_payload_stores.sql#L11) · [Read · _initialize](../../Pelagia/services/project_storage_migration.py#L205) · [Write · _initialize](../../Pelagia/services/project_storage_migration.py#L230)

**Primary key** `(singleton)`

<details>
<summary>PostgreSQL constraints</summary>

- `PRIMARY KEY (singleton)`
- `CHECK (singleton)`

</details>

| Column | Production type and default | Use and evidence | Decision | Illustrative value |
| --- | --- | --- | --- | --- |
| `singleton` | `boolean` · required · `true` | Singleton flag in the owning workflow. See table constraints and callers for transitions. [read](../../Pelagia/storage/postgres.py#L546) | Keep | `true` |
| `cold_endpoint` | `text` · required | Source cold namespace locator for offline storage migration. [write](../../Pelagia/services/project_storage_migration.py#L230) | Keep | `<locator>` |
| `hot_endpoint` | `text` · required | Source hot namespace locator for offline storage migration. [write](../../Pelagia/services/project_storage_migration.py#L230) | Keep | `<locator>` |
| `release_source` | `boolean` · required | Release source flag in the owning workflow. See table constraints and callers for transitions. [write](../../Pelagia/services/project_storage_migration.py#L230) | Keep | `true` |
| `source_markers` | `jsonb` · required · `'{}'::jsonb` | Verified source store markers that bind the migration inventory to the original stores. [read](../../Pelagia/services/project_storage_migration.py#L367) · [write](../../Pelagia/services/project_storage_migration.py#L230) | Keep | `{"shared":"<marker>"}` |
| `inventory_ready` | `boolean` · required · `false` | Inventory ready flag in the owning workflow. See table constraints and callers for transitions. [write](../../Pelagia/services/project_storage_migration.py#L249) | Keep | `true` |
| `verified_objects` | `bigint` · nullable | Tracked number of objects whose copies passed verification. [write](../../Pelagia/services/project_storage_migration.py#L346) | Keep | `1` |
| `completed_at` | `timestamp with time zone` · nullable | Time the work unit or record reached its completed state. [read](../../Pelagia/services/project_storage_migration.py#L367) · [write](../../Pelagia/services/project_storage_migration.py#L346) | Keep | `2026-01-01T12:00:00Z` |

The bounded live probe returned zero rows. The examples describe the column types or likely contract shapes.

### project_payload_migration_objects

Per-object verification, ordering and release state for a migration. Bound after verified completion.

**Decision** Expire. **Allocated** 32.00 KiB. **Estimated live rows** 0. **Redacted rows** 0 distinct examples from bounded probes.

**Schema and runtime** [0078_project_payload_stores.sql](../../Pelagia/storage/sql/migrations/0078_project_payload_stores.sql#L22) · [Read · _release_verified](../../Pelagia/services/project_storage_migration.py#L176) · [Write · _build_inventory](../../Pelagia/services/project_storage_migration.py#L74)

**Primary key** `(object_key)`

**Referenced by** [`project_payload_migration_refs`](#project_payload_migration_refs).

<details>
<summary>PostgreSQL constraints</summary>

- `PRIMARY KEY (object_key)`

</details>

| Column | Production type and default | Use and evidence | Decision | Illustrative value |
| --- | --- | --- | --- | --- |
| `object_key` | `text` · required | Content-addressed key tracked by storage migration and reference checks. [write](../../Pelagia/services/project_storage_migration.py#L74) | Keep | `<reference key>` |
| `segment_order` | `bigint` · nullable | Orders objects by source segment so verified segments can be released safely. [write](../../Pelagia/services/project_storage_migration.py#L115) | Keep | `1` |
| `verified` | `boolean` · required · `false` | Verified flag in the owning workflow. See table constraints and callers for transitions. [write](../../Pelagia/services/project_storage_migration.py#L321) | Keep | `true` |
| `released` | `boolean` · required · `false` | Released flag in the owning workflow. See table constraints and callers for transitions. [write](../../Pelagia/services/project_storage_migration.py#L192) | Keep | `true` |

The bounded live probe returned zero rows. The examples describe the column types or likely contract shapes.

### project_payload_migration_refs

Migration inventory of project-object bindings. Protect until migration and reference-check obligations are complete.

**Decision** Expire. **Allocated** 16.00 KiB. **Estimated live rows** 0. **Redacted rows** 0 distinct examples from bounded probes.

**Schema and runtime** [0078_project_payload_stores.sql](../../Pelagia/storage/sql/migrations/0078_project_payload_stores.sql#L29) · [Read · _build_inventory](../../Pelagia/services/project_storage_migration.py#L74) · [Write · _build_inventory](../../Pelagia/services/project_storage_migration.py#L69)

**Primary key** `(object_key, project_id)`

<details>
<summary>PostgreSQL constraints</summary>

- `FOREIGN KEY (object_key) REFERENCES project_payload_migration_objects(object_key) DEFERRABLE INITIALLY DEFERRED`
- `PRIMARY KEY (object_key, project_id)`
- `FOREIGN KEY (project_id) REFERENCES project_payload_stores(project_id)`

</details>

| Column | Production type and default | Use and evidence | Decision | Illustrative value |
| --- | --- | --- | --- | --- |
| `object_key` | `text` · required | Content-addressed key tracked by storage migration and reference checks. [write](../../Pelagia/services/project_storage_migration.py#L69) | Keep | `<reference key>` |
| `project_id` | `uuid` · required | Project ownership and isolation. Preserve the scoped join and lifecycle fence even where project membership can be inferred. [read](../../Pelagia/services/project_storage_migration.py#L176) · [write](../../Pelagia/services/project_storage_migration.py#L69) | Keep | `<UUID>` |

The bounded live probe returned zero rows. The examples describe the column types or likely contract shapes.

### project_archive_fences

One active freeze token per project binding lifecycle revision and update version for a consistent archive.

**Decision** Keep. **Allocated** 16.00 KiB. **Estimated live rows** 0. **Redacted rows** 0 distinct examples from bounded probes.

**Schema and runtime** [0085_project_archive_restore_receipts.sql](../../Pelagia/storage/sql/migrations/0085_project_archive_restore_receipts.sql#L2) · [Read · write_project_archive_snapshot](../../Pelagia/services/project_archive_snapshot.py#L111) · [Write · freeze_project_for_archive](../../Pelagia/storage/project_purge.py#L180)

**Primary key** `(project_id)`

<details>
<summary>PostgreSQL constraints</summary>

- `UNIQUE (id)`
- `PRIMARY KEY (project_id)`
- `FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE RESTRICT`

</details>

| Column | Production type and default | Use and evidence | Decision | Illustrative value |
| --- | --- | --- | --- | --- |
| `project_id` | `uuid` · required | Project ownership and isolation. Preserve the scoped join and lifecycle fence even where project membership can be inferred. [read](../../Pelagia/services/project_archive_locations.py#L196) · [write](../../Pelagia/storage/project_purge.py#L180) | Keep | `<UUID>` |
| `id` | `uuid` · required | Stable identity of this row, used for API references, relationships or idempotent writes. [read](../../Pelagia/services/project_archive_locations.py#L196) · [write](../../Pelagia/storage/project_purge.py#L180) | Keep | `<UUID>` |
| `project_updated_at` | `timestamp with time zone` · required | Timestamp of project updated for ordering, freshness or audit. [read](../../Pelagia/services/project_archive_locations.py#L196) · [write](../../Pelagia/storage/project_purge.py#L180) | Keep | `2026-01-01T12:00:00Z` |
| `lifecycle_revision` | `bigint` · required | Fences an operation to the exact project lifecycle version it was admitted against. [read](../../Pelagia/services/project_archive_locations.py#L196) · [write](../../Pelagia/storage/project_purge.py#L180) | Keep | `1` |
| `created_at` | `timestamp with time zone` · required · `now()` | Creation timestamp for ordering, provenance and record lifecycle. | Keep | `2026-01-01T12:00:00Z` |

The bounded live probe returned zero rows. The examples describe the column types or likely contract shapes.

### project_archive_restore_receipts

One verified restore receipt tying an archive and fence to content and UUID catalog verification.

**Decision** Keep. **Allocated** 16.00 KiB. **Estimated live rows** 0. **Redacted rows** 0 distinct examples from bounded probes.

**Schema and runtime** [0085_project_archive_restore_receipts.sql](../../Pelagia/storage/sql/migrations/0085_project_archive_restore_receipts.sql#L10) · [Read · _require_verified_archive](../../Pelagia/storage/project_purge.py#L317) · [Write · record_project_archive_restore](../../Pelagia/services/project_archive_locations.py#L196)

**Primary key** `(archive_id)`

<details>
<summary>PostgreSQL constraints</summary>

- `FOREIGN KEY (archive_id) REFERENCES project_archives(id) ON DELETE RESTRICT`
- `CHECK ((catalog_entries_sha256 ~ '^[a-f0-9]{64}$'::text))`
- `CHECK ((catalog_entry_count >= 0))`
- `CHECK ((catalog_sha256 ~ '^[a-f0-9]{64}$'::text))`
- `CHECK ((content_sha256 ~ '^[a-f0-9]{64}$'::text))`
- `CHECK ((manifest_sha256 ~ '^[a-f0-9]{64}$'::text))`
- `PRIMARY KEY (archive_id)`
- `FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE RESTRICT`

</details>

| Column | Production type and default | Use and evidence | Decision | Illustrative value |
| --- | --- | --- | --- | --- |
| `archive_id` | `uuid` · required | Identity or link for archive within this record’s owning contract. [read](../../Pelagia/storage/project_purge.py#L317) · [write](../../Pelagia/services/project_archive_locations.py#L196) | Keep | `<UUID>` |
| `project_id` | `uuid` · required | Project ownership and isolation. Preserve the scoped join and lifecycle fence even where project membership can be inferred. [read](../../Pelagia/storage/project_purge.py#L317) · [write](../../Pelagia/services/project_archive_locations.py#L196) | Keep | `<UUID>` |
| `fence_id` | `uuid` · required | Identity or link for fence within this record’s owning contract. [read](../../Pelagia/storage/project_purge.py#L317) · [write](../../Pelagia/services/project_archive_locations.py#L196) | Keep | `<UUID>` |
| `lifecycle_revision` | `bigint` · required | Fences an operation to the exact project lifecycle version it was admitted against. [read](../../Pelagia/storage/project_purge.py#L317) · [write](../../Pelagia/services/project_archive_locations.py#L196) | Keep | `1` |
| `project_updated_at` | `timestamp with time zone` · required | Timestamp of project updated for ordering, freshness or audit. [read](../../Pelagia/storage/project_purge.py#L317) · [write](../../Pelagia/services/project_archive_locations.py#L196) | Keep | `2026-01-01T12:00:00Z` |
| `manifest_sha256` | `text` · required | Integrity digest of manifest for equality and verification. [read](../../Pelagia/storage/project_purge.py#L317) · [write](../../Pelagia/services/project_archive_locations.py#L196) | Keep | `<hex digest>` |
| `content_sha256` | `text` · required | Digest of exact archived or portable payload bytes for integrity and lookup. [write](../../Pelagia/services/project_archive_locations.py#L196) | Keep | `<hex digest>` |
| `catalog_sha256` | `text` · required | Integrity digest of catalog for equality and verification. [read](../../Pelagia/storage/project_purge.py#L317) · [write](../../Pelagia/services/project_archive_locations.py#L196) | Keep | `<hex digest>` |
| `catalog_entry_count` | `bigint` · required | Catalog entry count for coverage, progress or reconciliation. The underlying rows remain the source where the count is derived. [write](../../Pelagia/services/project_archive_locations.py#L196) | Keep | `1` |
| `catalog_entries_sha256` | `text` · required | Integrity digest of catalog entries for equality and verification. [write](../../Pelagia/services/project_archive_locations.py#L196) | Keep | `<hex digest>` |
| `restored_at` | `timestamp with time zone` · required · `now()` | Timestamp of restored for ordering, freshness or audit. | Keep | `2026-01-01T12:00:00Z` |
| `verifier_version` | `text` · required | Version of verifier used to interpret or validate recorded inputs and outputs. [write](../../Pelagia/services/project_archive_locations.py#L196) | Keep | `<text>` |

The bounded live probe returned zero rows. The examples describe the column types or likely contract shapes.

### project_removal_operations

One persistent administrative deletion or detachment operation with a resumable table and payload cursor.

**Decision** Keep the resumable, fenced lifecycle operation state. Archive terminal reporting only if ops recovery can still prove completion. **Allocated** 400.00 KiB. **Estimated live rows** 2. **Redacted rows** 2 distinct examples from bounded probes.

**Schema and runtime** [0084_project_removal.sql](../../Pelagia/storage/sql/migrations/0084_project_removal.sql#L2) · [Read · get_project_removal](../../Pelagia/storage/project_purge.py#L141) · [Write · start_project_removal](../../Pelagia/storage/project_purge.py#L294)

**Primary key** `(id)`

<details>
<summary>PostgreSQL constraints</summary>

- `CHECK (((mode = 'detach'::text) = (archive_id IS NOT NULL)))`
- `CHECK (((store_endpoint IS NULL) = (store_marker IS NULL)))`
- `CHECK ((mode = ANY (ARRAY['delete'::text, 'detach'::text])))`
- `CHECK ((payload_phase >= 0))`
- `CHECK ((phase >= 0))`
- `PRIMARY KEY (id)`
- `UNIQUE (project_id)`
- `CHECK ((status = ANY (ARRAY['deleting'::text, 'complete'::text])))`

</details>

| Column | Production type and default | Use and evidence | Decision | Production example |
| --- | --- | --- | --- | --- |
| `id` | `uuid` · required | Stable identity of this row, used for API references, relationships or idempotent writes. [write](../../Pelagia/storage/project_purge.py#L294) | Keep | `<uuid 799>` |
| `project_id` | `uuid` · required | Project ownership and isolation. Preserve the scoped join and lifecycle fence even where project membership can be inferred. [read](../../Pelagia/storage/processing_recipe_products.py#L544) · [write](../../Pelagia/storage/project_purge.py#L294) | Keep | `<uuid 794>` |
| `project_key` | `text` · required | Lookup/deduplication key for project within the owning scope. [write](../../Pelagia/storage/project_purge.py#L294) | Keep | `<text 8 chars>` |
| `mode` | `text` · required | Removal mode controlling whether verified archival is required or permanent deletion was requested. [write](../../Pelagia/storage/project_purge.py#L294) | Keep | `delete` |
| `archive_id` | `uuid` · nullable | Identity or link for archive within this record’s owning contract. [write](../../Pelagia/storage/project_purge.py#L294) | Keep | NULL in sample |
| `actor_id` | `text` · required | Identity or link for actor within this record’s owning contract. [write](../../Pelagia/storage/project_purge.py#L294) | Keep | `<text 12 chars>` |
| `reason` | `text` · required | Human or machine explanation of a decision, transition or operation. [write](../../Pelagia/storage/project_purge.py#L294) | Keep | `<text 45 chars>` |
| `status` | `text` · required · `'deleting'::text` | Lifecycle state consulted by the module for eligibility, progress, history or display. [write](../../Pelagia/storage/project_purge.py#L432) | Keep | `deleting` |
| `phase` | `integer` · required · `0` | Cursor into the stable table deletion order. [write](../../Pelagia/storage/project_purge.py#L432) | Keep | `109` |
| `table_order` | `jsonb` · required | Frozen dependency-safe delete order used to resume the operation. [write](../../Pelagia/storage/project_purge.py#L294) | Keep | `["<text 33 chars>","<text 43 chars>","<text 29 chars>","…"]` |
| `deleted_rows` | `jsonb` · required · `jsonb_build_object()` | Per-table committed delete counters for resumption and operator audit. [write](../../Pelagia/storage/project_purge.py#L432) | Keep | `{"logs":27249,"frames":1413138,"job_events":309313,"user_sessions":7,"project_memberships":1,"frame_processing_status":1413138,"project_processing_status_snapshots":1}` |
| `new_payload_candidates` | `bigint` · required · `0` | Tracks newly enqueued shared payload references for the removal operation. [write](../../Pelagia/storage/project_purge.py#L400) | Keep | `1413138` |
| `store_endpoint` | `text` · nullable | Identifies the project’s dedicated payload store used by the removal operation. [write](../../Pelagia/storage/project_purge.py#L294) | Keep | NULL in sample |
| `store_marker` | `text` · nullable | Identity marker checked before retiring a dedicated store. [write](../../Pelagia/storage/project_purge.py#L294) | Keep | NULL in sample |
| `started_at` | `timestamp with time zone` · required · `now()` | Execution start timestamp used to measure progress and maintain lifecycle history. | Keep | `2026-12-19T<time>` |
| `updated_at` | `timestamp with time zone` · required · `now()` | Latest mutable state timestamp, used for freshness, version checks or listing. [write](../../Pelagia/storage/project_purge.py#L400) | Keep | `2026-12-19T<time>` |
| `payload_phase` | `integer` · required · `0` | Cursor through post-row-deletion payload cleanup. [write](../../Pelagia/storage/project_purge.py#L400) | Keep | `17` |
| `batch_after` | `jsonb` · nullable | Resumable keyset cursor within the current table. [write](../../Pelagia/storage/project_purge.py#L432) | Keep | NULL in sample |

<details>
<summary>Redacted production row excerpt 1</summary>

```json
{
  "id": "<uuid 799>",
  "project_id": "<uuid 794>",
  "project_key": "<text 8 chars>",
  "mode": "delete",
  "table_order": [
    "<text 33 chars>",
    "<text 43 chars>",
    "<text 29 chars>",
    "…"
  ],
  "deleted_rows": {
    "logs": 27249,
    "frames": 1413138,
    "job_events": 309313,
    "user_sessions": 7,
    "…": "<3 more keys>"
  }
}
```

</details>

