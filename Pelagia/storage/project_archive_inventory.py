"""Declarative, read-only inventory for a future native project archive.

This module deliberately stops at previewing known ownership and dependencies.
It does not assert that the inventory is complete, write an archive, or make a
project eligible for detachment.  Keeping the selectors in one allowlist makes
schema additions visible as ``unknown_ownership`` instead of silently omitting
new scientific records.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID


INVENTORY_FORMAT = "pelagia.project-archive-inventory.v1"


@dataclass(frozen=True)
class TableRule:
    table: str
    ownership: str = "direct_project_id"
    joins: str = ""
    predicate: str = "item.project_id = %s"

    def from_sql(self, schema: str) -> str:
        return f"{schema}.{self.table} item {self.joins.format(schema=schema)}"


def _direct(*tables: str) -> tuple[TableRule, ...]:
    return tuple(TableRule(table) for table in tables)


# These are durable project records. Rebuildable operational projections and
# global administration records are intentionally excluded below.
_TABLE_RULES = (
    TableRule("projects", "project_identity", predicate="item.id = %s"),
    *_direct(
        "classification_evidence",
        "classification_inference_batch_items",
        "classification_inference_batches",
        "classification_inference_runs",
        "classification_labels",
        "clustering_evidence",
        "embedding_evidence",
        "explorer_experiment_revisions",
        "explorer_experiments",
        "export_artifacts",
        "model_artifacts",
        "models",
        "observation_review_assertions",
        "observation_tag_assertions",
        "preferred_refinement_revisions",
        "preset_ml_handoff_requests",
        "preset_ml_handoff_units",
        "preset_ml_historical_result_archives",
        "preset_ml_historical_result_archive_members",
        "preset_ml_result_chunks",
        "preset_ml_handoffs",
        "processing_job_dispatches",
        "processing_jobs",
        "processing_population_assets",
        "processing_preset_revisions",
        "processing_presets",
        "processing_recipe_checkpoints",
        "processing_recipe_products",
        "processing_recipe_product_pairs",
        "processing_recipe_roi_products",
        "processing_run_targets",
        "processing_runs",
        "processing_series",
        "processing_submission_units",
        "processing_submissions",
        "project_analysis_artifact_batches",
        "project_analysis_points",
        "project_analysis_products",
        "project_asset_lifecycle",
        "project_finalization_evidence",
        "project_finalization_observations",
        "project_finalizations",
        "project_preset_target_history",
        "project_preset_targets",
        "project_vocabulary_revisions",
        "raw_assets",
        "recipe_analysis_reuse_consumers",
        "recipe_analysis_reuse_index",
        "recipe_observation_projection_checkpoints",
        "refinement_generation_inputs",
        "refinement_generations",
        "refinement_run_results",
        "registry_workspaces",
        "review_collection_members",
        "review_collections",
        "roi_continuity_runs",
        "roi_interchange_exports",
        "roi_interchange_extension_records",
        "roi_interchange_generations",
        "roi_interchange_imports",
        "roi_interchange_items",
        "roi_interchange_payloads",
        "roi_label_annotations",
        "runs",
        "scientific_selection_freeze_requests",
        "scientific_selection_observation_history",
        "scientific_selection_observations",
        "scientific_selection_source_extension_records",
        "scientific_selection_source_payloads",
        "scientific_selections",
        "selection_operations",
        "telemetry_parameters",
        "telemetry_sensors",
        "telemetry_sources",
        "telemetry_streams",
        "timeline_event_types",
        "timeline_events",
        "versioned_refined_rois",
        "vocabulary_concepts",
    ),
    TableRule(
        "frames", "via_raw_asset",
        joins="JOIN {schema}.raw_assets owner ON owner.id = item.asset_id",
        predicate="owner.project_id = %s",
    ),
    TableRule(
        "detection_candidate", "via_frame_raw_asset",
        joins=("JOIN {schema}.frames frame ON frame.id = item.frame_id "
               "JOIN {schema}.raw_assets owner ON owner.id = frame.asset_id"),
        predicate="owner.project_id = %s",
    ),
    TableRule(
        "detections_refined", "via_frame_raw_asset",
        joins=("JOIN {schema}.frames frame ON frame.id = item.frame_id "
               "JOIN {schema}.raw_assets owner ON owner.id = frame.asset_id"),
        predicate="owner.project_id = %s",
    ),
    TableRule(
        "classification_results", "via_detection_frame_raw_asset",
        joins=("JOIN {schema}.detection_candidate detection ON detection.id = item.detection_id "
               "JOIN {schema}.frames frame ON frame.id = detection.frame_id "
               "JOIN {schema}.raw_assets owner ON owner.id = frame.asset_id"),
        predicate="owner.project_id = %s",
    ),
    TableRule(
        "classification_evidence_neighbors", "via_classification_evidence",
        joins="JOIN {schema}.classification_evidence owner ON owner.id = item.evidence_id",
        predicate="owner.project_id = %s",
    ),
    TableRule(
        "job_events", "via_processing_job",
        joins="JOIN {schema}.processing_jobs owner ON owner.id = item.job_id",
        predicate="owner.project_id = %s",
    ),
    TableRule(
        "model_class_mappings", "via_model_artifact",
        joins="JOIN {schema}.model_artifacts owner ON owner.id = item.model_artifact_id",
        predicate="owner.project_id = %s",
    ),
    TableRule(
        "processing_job_dependencies", "via_processing_job",
        joins="JOIN {schema}.processing_jobs owner ON owner.id = item.job_id",
        predicate="owner.project_id = %s",
    ),
    TableRule(
        "processing_series_steps", "via_processing_series",
        joins="JOIN {schema}.processing_series owner ON owner.id = item.series_id",
        predicate="owner.project_id = %s",
    ),
    TableRule(
        "processing_work_units", "via_processing_series",
        joins="JOIN {schema}.processing_series owner ON owner.id = item.series_id",
        predicate="owner.project_id = %s",
    ),
    TableRule(
        "processing_submission_jobs", "via_processing_submission",
        joins="JOIN {schema}.processing_submissions owner ON owner.id = item.submission_id",
        predicate="owner.project_id = %s",
    ),
    TableRule(
        "registry_annotations", "via_registry_workspace",
        joins="JOIN {schema}.registry_workspaces owner ON owner.id = item.workspace_id",
        predicate="owner.project_id = %s",
    ),
    TableRule(
        "registry_assets", "via_registry_workspace",
        joins="JOIN {schema}.registry_workspaces owner ON owner.id = item.workspace_id",
        predicate="owner.project_id = %s",
    ),
    TableRule(
        "registry_contract_records", "via_registry_workspace",
        joins="JOIN {schema}.registry_workspaces owner ON owner.id = item.workspace_id",
        predicate="owner.project_id = %s",
    ),
    TableRule(
        "registry_dataset_events", "via_registry_workspace",
        joins="JOIN {schema}.registry_workspaces owner ON owner.id = item.workspace_id",
        predicate="owner.project_id = %s",
    ),
    TableRule(
        "registry_descriptor_annotations", "via_registry_workspace",
        joins="JOIN {schema}.registry_workspaces owner ON owner.id = item.workspace_id",
        predicate="owner.project_id = %s",
    ),
    TableRule(
        "registry_descriptors", "via_registry_workspace",
        joins="JOIN {schema}.registry_workspaces owner ON owner.id = item.workspace_id",
        predicate="owner.project_id = %s",
    ),
    TableRule(
        "registry_evidence_arrays", "via_registry_workspace",
        joins="JOIN {schema}.registry_workspaces owner ON owner.id = item.workspace_id",
        predicate="owner.project_id = %s",
    ),
    TableRule(
        "registry_inference_runs", "via_registry_workspace",
        joins="JOIN {schema}.registry_workspaces owner ON owner.id = item.workspace_id",
        predicate="owner.project_id = %s",
    ),
    TableRule(
        "registry_items", "via_registry_workspace",
        joins="JOIN {schema}.registry_workspaces owner ON owner.id = item.workspace_id",
        predicate="owner.project_id = %s",
    ),
    TableRule(
        "registry_labels", "via_registry_workspace",
        joins="JOIN {schema}.registry_workspaces owner ON owner.id = item.workspace_id",
        predicate="owner.project_id = %s",
    ),
    TableRule(
        "registry_mask_annotations", "via_registry_workspace",
        joins="JOIN {schema}.registry_workspaces owner ON owner.id = item.workspace_id",
        predicate="owner.project_id = %s",
    ),
    TableRule(
        "registry_model_evidence", "via_registry_workspace",
        joins="JOIN {schema}.registry_workspaces owner ON owner.id = item.workspace_id",
        predicate="owner.project_id = %s",
    ),
    TableRule(
        "registry_reviews", "via_registry_workspace",
        joins="JOIN {schema}.registry_workspaces owner ON owner.id = item.workspace_id",
        predicate="owner.project_id = %s",
    ),
    TableRule(
        "roi_annotation_reviews", "via_roi_label_annotation",
        joins="JOIN {schema}.roi_label_annotations owner ON owner.id = item.annotation_id",
        predicate="owner.project_id = %s",
    ),
    TableRule(
        "roi_continuity_assemblies", "via_roi_continuity_run",
        joins="JOIN {schema}.roi_continuity_runs owner ON owner.id = item.continuity_run_id",
        predicate="owner.project_id = %s",
    ),
    TableRule(
        "roi_continuity_links", "via_roi_continuity_run",
        joins="JOIN {schema}.roi_continuity_runs owner ON owner.id = item.continuity_run_id",
        predicate="owner.project_id = %s",
    ),
    TableRule(
        "selection_operation_results", "via_selection_operation",
        joins="JOIN {schema}.selection_operations owner ON owner.id = item.operation_id",
        predicate="owner.project_id = %s",
    ),
    TableRule(
        "telemetry_observations", "via_telemetry_stream",
        joins="JOIN {schema}.telemetry_streams owner ON owner.id = item.stream_id",
        predicate="owner.project_id = %s",
    ),
)


_EXCLUDED_TABLES = {
    "frame_processing_status": "rebuildable operational projection",
    "job_claim_project_turns": "ephemeral scheduler state",
    "job_claim_user_turns": "ephemeral scheduler state",
    "job_claim_ml_project_turns": "ephemeral scheduler state",
    "job_claim_ml_user_turns": "ephemeral scheduler state",
    "logs": "operational logs can contain deployment-sensitive diagnostic data",
    "object_gc_candidates": "deployment-wide garbage-collection state",
    "project_archives": "online archive registry retained by Pelagia",
    "project_archive_fences": "deployment archive writer fence",
    "project_archive_restore_receipts": "deployment restore verification receipts",
    "project_archive_locations": "online archive registry retained by Pelagia",
    "project_memberships": "online authorization state retained by Pelagia",
    "project_payload_migration": "deployment migration checkpoint",
    "project_payload_migration_objects": "deployment migration checkpoint",
    "project_payload_migration_refs": "deployment migration checkpoint",
    "project_payload_stores": "deployment routing and endpoint state",
    "project_processing_status_snapshots": "rebuildable operational projection",
    "project_removal_operations": "deployment removal audit and resume state",
    "schema_migrations": "deployment schema ledger recorded separately by an archive writer",
    "user_sessions": "authentication secrets and session state",
    "users": "global identities and password credentials",
    "worker_sessions": "deployment worker state",
    **{
        f"telemetry_observations_p{partition}": "physical partition counted through telemetry_observations"
        for partition in range(8)
    },
}


@dataclass(frozen=True)
class PayloadRule:
    source: str
    required_tables: tuple[str, ...]
    query: str


_PAYLOAD_RULES = (
    PayloadRule("frames", ("frames", "raw_assets"), """
        SELECT ref.object_key, NULL::bigint AS declared_bytes
        FROM {schema}.frames item
        JOIN {schema}.raw_assets owner ON owner.id=item.asset_id
        CROSS JOIN LATERAL (VALUES
          (item.payload_ref), (item.kvstore_hash),
          (item.preprocessed_payload_ref), (item.preprocessed_kvstore_hash),
          (item.background_payload_ref), (item.background_kvstore_hash)
        ) ref(object_key)
        WHERE owner.project_id=%s
    """),
    PayloadRule("candidate_rois", ("detection_candidate", "frames", "raw_assets"), """
        SELECT ref.object_key, ref.declared_bytes
        FROM {schema}.detection_candidate item
        JOIN {schema}.frames frame ON frame.id=item.frame_id
        JOIN {schema}.raw_assets owner ON owner.id=frame.asset_id
        CROSS JOIN LATERAL (VALUES
          (item.roi_payload_ref, item.roi_payload_bytes),
          (item.mask_payload_ref, item.mask_payload_bytes)
        ) ref(object_key, declared_bytes)
        WHERE owner.project_id=%s
    """),
    PayloadRule("refined_rois", ("detections_refined", "frames", "raw_assets"), """
        SELECT ref.object_key, ref.declared_bytes
        FROM {schema}.detections_refined item
        JOIN {schema}.frames frame ON frame.id=item.frame_id
        JOIN {schema}.raw_assets owner ON owner.id=frame.asset_id
        CROSS JOIN LATERAL (VALUES
          (item.roi_payload_ref, item.roi_payload_bytes),
          (item.mask_payload_ref, item.mask_payload_bytes)
        ) ref(object_key, declared_bytes)
        WHERE owner.project_id=%s
    """),
    PayloadRule("versioned_observations", ("versioned_refined_rois",), """
        SELECT ref.object_key, ref.declared_bytes
        FROM {schema}.versioned_refined_rois item
        CROSS JOIN LATERAL (VALUES
          (item.roi_payload_ref, item.roi_payload_bytes),
          (item.mask_payload_ref, item.mask_payload_bytes)
        ) ref(object_key, declared_bytes)
        WHERE item.project_id=%s
    """),
    PayloadRule("registry_assets", ("registry_assets", "registry_workspaces"), """
        SELECT item.payload_ref AS object_key, item.payload_bytes AS declared_bytes
        FROM {schema}.registry_assets item
        JOIN {schema}.registry_workspaces owner ON owner.id=item.workspace_id
        WHERE owner.project_id=%s
    """),
    PayloadRule("refinement_inputs", ("refinement_generation_inputs",), """
        SELECT ref.object_key, NULL::bigint AS declared_bytes
        FROM {schema}.refinement_generation_inputs item
        CROSS JOIN LATERAL (VALUES (item.roi_payload_ref), (item.mask_payload_ref)) ref(object_key)
        WHERE item.project_id=%s
    """),
    PayloadRule("classification_evidence", ("classification_evidence",), """
        SELECT item.embedding_payload_ref AS object_key, NULL::bigint AS declared_bytes
        FROM {schema}.classification_evidence item WHERE item.project_id=%s
    """),
    PayloadRule("clustering_evidence", ("clustering_evidence",), """
        SELECT item.embedding_payload_ref AS object_key, NULL::bigint AS declared_bytes
        FROM {schema}.clustering_evidence item WHERE item.project_id=%s
    """),
    PayloadRule("embedding_evidence", ("embedding_evidence",), """
        SELECT item.embedding_payload_ref AS object_key, NULL::bigint AS declared_bytes
        FROM {schema}.embedding_evidence item WHERE item.project_id=%s
    """),
    PayloadRule("telemetry_sources", ("telemetry_sources", "raw_assets"), """
        SELECT item.source_payload_key AS object_key, asset.size_bytes AS declared_bytes
        FROM {schema}.telemetry_sources item
        JOIN {schema}.raw_assets asset ON asset.id=item.raw_asset_id
        WHERE item.project_id=%s
    """),
    PayloadRule("analysis_artifacts", ("project_analysis_artifact_batches",), """
        SELECT item.payload_ref AS object_key, item.byte_count AS declared_bytes
        FROM {schema}.project_analysis_artifact_batches item WHERE item.project_id=%s
    """),
    PayloadRule("roi_interchange", ("roi_interchange_payloads",), """
        SELECT item.payload_ref AS object_key, item.payload_bytes AS declared_bytes
        FROM {schema}.roi_interchange_payloads item WHERE item.project_id=%s
    """),
    PayloadRule("recipe_products", ("processing_recipe_products",), """
        SELECT item.descriptor->>'payload_ref' AS object_key, NULL::bigint AS declared_bytes
        FROM {schema}.processing_recipe_products item WHERE item.project_id=%s
    """),
    PayloadRule("recipe_roi_products", ("processing_recipe_roi_products",), """
        SELECT ref.object_key, NULL::bigint AS declared_bytes
        FROM {schema}.processing_recipe_roi_products item
        CROSS JOIN LATERAL (VALUES
          (item.image_descriptor->>'payload_ref'),
          (item.mask_descriptor->>'payload_ref')
        ) ref(object_key)
        WHERE item.project_id=%s
    """),
    PayloadRule("finalization_observations", ("project_finalization_observations",), """
        SELECT ref.object_key, NULL::bigint AS declared_bytes
        FROM {schema}.project_finalization_observations item
        CROSS JOIN LATERAL (VALUES
          (item.scientific_snapshot->>'roi_payload_ref'),
          (item.scientific_snapshot->>'mask_payload_ref')
        ) ref(object_key)
        WHERE item.project_id=%s
    """),
    PayloadRule("finalization_evidence", ("project_finalization_evidence",), """
        SELECT item.evidence_snapshot->>'embedding_payload_ref' AS object_key,
               NULL::bigint AS declared_bytes
        FROM {schema}.project_finalization_evidence item WHERE item.project_id=%s
    """),
    PayloadRule("analysis_manifests", ("project_analysis_products",), """
        SELECT item.manifest->'transform'->>'payload_ref' AS object_key,
               NULL::bigint AS declared_bytes
        FROM {schema}.project_analysis_products item WHERE item.project_id=%s
    """),
)


@dataclass(frozen=True)
class DependencyRule:
    kind: str
    role: str
    required_tables: tuple[str, ...]
    query: str


_DEPENDENCY_RULES = (
    DependencyRule("acquisition_source", "source_input", ("runs",), """
        SELECT item.id::text AS record_id, item.source_path AS locator,
               NULL::bigint AS declared_bytes, NULL::text AS checksum
        FROM {schema}.runs item WHERE item.project_id=%s
    """),
    DependencyRule("raw_asset", "source_input", ("raw_assets",), """
        SELECT item.id::text AS record_id, item.path AS locator,
               item.size_bytes AS declared_bytes, item.checksum
        FROM {schema}.raw_assets item WHERE item.project_id=%s
    """),
    DependencyRule("model_artifact", "scientific_dependency", ("models",), """
        SELECT item.id::text AS record_id, item.artifact_uri AS locator,
               NULL::bigint AS declared_bytes, NULL::text AS checksum
        FROM {schema}.models item WHERE item.project_id=%s
    """),
    DependencyRule("registry_source", "import_source", ("registry_workspaces",), """
        SELECT item.id::text AS record_id, item.source_path AS locator,
               item.source_size_bytes AS declared_bytes, item.source_sha256 AS checksum
        FROM {schema}.registry_workspaces item WHERE item.project_id=%s
    """),
    DependencyRule("registry_export", "generated_artifact", ("registry_workspaces",), """
        SELECT item.id::text AS record_id, item.last_export_path AS locator,
               NULL::bigint AS declared_bytes, item.last_export_sha256 AS checksum
        FROM {schema}.registry_workspaces item WHERE item.project_id=%s
    """),
    DependencyRule("registry_external_asset", "scientific_dependency", ("registry_assets", "registry_workspaces"), """
        SELECT item.asset_id AS record_id, item.external_uri AS locator,
               NULL::bigint AS declared_bytes, item.content_sha256 AS checksum
        FROM {schema}.registry_assets item
        JOIN {schema}.registry_workspaces owner ON owner.id=item.workspace_id
        WHERE owner.project_id=%s
    """),
    DependencyRule("export_artifact", "generated_artifact", ("export_artifacts",), """
        SELECT item.id::text AS record_id, item.artifact_path AS locator,
               item.size_bytes AS declared_bytes, item.artifact_sha256 AS checksum
        FROM {schema}.export_artifacts item WHERE item.project_id=%s
    """),
    DependencyRule("roi_interchange_source", "import_source", ("roi_interchange_imports",), """
        SELECT item.id::text AS record_id, item.source_path AS locator,
               item.source_size_bytes AS declared_bytes, item.source_sha256 AS checksum
        FROM {schema}.roi_interchange_imports item WHERE item.project_id=%s
    """),
    DependencyRule("roi_interchange_export", "generated_artifact", ("roi_interchange_exports",), """
        SELECT item.id::text AS record_id, item.artifact_path AS locator,
               item.artifact_size_bytes AS declared_bytes, item.artifact_sha256 AS checksum
        FROM {schema}.roi_interchange_exports item WHERE item.project_id=%s
    """),
)


_INLINE_FIELDS = {
    "frames": ("preview_thumbhash", "preprocessed_preview_thumbhash"),
    "detection_candidate": ("roi_payload", "mask_payload"),
    "detections_refined": ("roi_payload", "mask_payload"),
    "registry_assets": ("payload",),
    "registry_evidence_arrays": ("payload",),
}


_LIMITATIONS = (
    "This is a declarative preview of known ownership, not a complete or verified archive manifest.",
    "External locators are recorded dependencies; their files are not opened, admitted, or checksummed by this preview.",
    "Recorded payload bytes are logical reference sizes and may double-count content-addressed objects.",
    "Payload references without a recorded byte length are included in object counts but not byte estimates.",
    "PostgreSQL row and index disk usage is not inferred from row counts.",
    "Opaque JSON may contain additional locators; arbitrary metadata is not interpreted as trusted ownership.",
    "Users, sessions, memberships, worker state, credentials, and deployment routing are not archive content.",
)


def build_project_archive_inventory(
    repository: Any,
    project_id: UUID | str,
    *,
    dependency_sample_limit: int = 20,
) -> dict[str, Any]:
    """Return a consistent, project-scoped preview for future archive planning.

    The function performs only PostgreSQL reads. ``dependency_sample_limit`` is
    bounded so a preview cannot return an unbounded list of local paths or URIs.
    """

    project = str(UUID(str(project_id)))
    sample_limit = int(dependency_sample_limit)
    if not 0 <= sample_limit <= 100:
        raise ValueError("dependency_sample_limit must be between 0 and 100.")
    schema = repository.schema

    with repository.connect() as connection, connection.cursor() as cursor:
        cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        return build_project_archive_inventory_in_cursor(
            repository, cursor, project, dependency_sample_limit=sample_limit,
        )


def build_project_archive_inventory_in_cursor(
    repository: Any,
    cursor: Any,
    project_id: UUID | str,
    *,
    dependency_sample_limit: int = 20,
) -> dict[str, Any]:
    """Build the preview inside a caller-owned consistent read transaction."""

    project = str(UUID(str(project_id)))
    sample_limit = int(dependency_sample_limit)
    if not 0 <= sample_limit <= 100:
        raise ValueError("dependency_sample_limit must be between 0 and 100.")
    schema = repository.schema
    cursor.execute(
        f"""SELECT id, project_key, project_name, is_active
            FROM {schema}.projects WHERE id=%s""",
        (project,),
    )
    project_row = cursor.fetchone()
    if project_row is None:
        raise KeyError(f"Project {project!r} was not found.")

    columns = _schema_columns(cursor, schema)
    existing = set(columns)
    active_rules = [rule for rule in _TABLE_RULES if rule.table in existing]
    table_rows = _count_tables(cursor, schema, project, active_rules)
    payloads = _payload_inventory(cursor, schema, project, existing)
    inline = _inline_inventory(cursor, schema, project, columns)
    dependencies = _dependency_inventory(
        cursor, schema, project, existing, sample_limit=sample_limit,
    )

    known_names = {rule.table for rule in _TABLE_RULES}
    excluded_names = set(_EXCLUDED_TABLES)
    unknown = sorted(existing - known_names - excluded_names)
    absent = sorted(known_names - existing)
    excluded = [
        {"table": table, "reason": _EXCLUDED_TABLES[table]}
        for table in sorted(existing & excluded_names)
    ]
    known = [
        {
            "table": rule.table,
            "ownership": rule.ownership,
            "row_count": int(table_rows.get(rule.table, 0)),
        }
        for rule in active_rules
    ]
    return {
        "format": INVENTORY_FORMAT,
        "generated_at": datetime.now(UTC).isoformat(),
        "project": {
            "id": str(project_row["id"]),
            "project_key": project_row["project_key"],
            "project_name": project_row["project_name"],
            "is_active": bool(project_row["is_active"]),
        },
        "coverage": {
            "complete": False,
            "archive_ready": False,
            "known_ownership_complete": not unknown,
            "limitations": list(_LIMITATIONS),
        },
        "tables": {
            "known": known,
            "known_row_count": sum(row["row_count"] for row in known),
            "unknown_ownership": [
                {"table": table, "reason": "no declared project ownership rule"}
                for table in unknown
            ],
            "excluded": excluded,
            "declared_not_present": absent,
        },
        "payloads": payloads,
        "inline_binary": inline,
        "external_dependencies": dependencies,
    }


def _schema_columns(cursor: Any, schema: str) -> dict[str, set[str]]:
    cursor.execute(
        """SELECT columns.table_name, columns.column_name
           FROM information_schema.columns columns
           JOIN information_schema.tables tables
             ON tables.table_schema=columns.table_schema
            AND tables.table_name=columns.table_name
           WHERE columns.table_schema=%s AND tables.table_type='BASE TABLE'
           ORDER BY columns.table_name, columns.ordinal_position""",
        (schema,),
    )
    result: dict[str, set[str]] = {}
    for row in cursor.fetchall():
        result.setdefault(str(row["table_name"]), set()).add(str(row["column_name"]))
    return result


def _count_tables(
    cursor: Any, schema: str, project_id: str, rules: list[TableRule],
) -> dict[str, int]:
    if not rules:
        return {}
    queries = [
        (f"SELECT '{rule.table}'::text AS table_name, count(*)::bigint AS row_count "
         f"FROM {rule.from_sql(schema)} WHERE {rule.predicate}")
        for rule in rules
    ]
    cursor.execute(" UNION ALL ".join(queries), tuple(project_id for _ in rules))
    return {str(row["table_name"]): int(row["row_count"]) for row in cursor.fetchall()}


def _payload_inventory(
    cursor: Any, schema: str, project_id: str, existing: set[str],
) -> dict[str, Any]:
    rules = [rule for rule in _PAYLOAD_RULES if set(rule.required_tables) <= existing]
    if not rules:
        return _empty_payload_inventory()
    refs = " UNION ALL ".join(
        f"SELECT '{rule.source}'::text AS source, payload.object_key, payload.declared_bytes "
        f"FROM ({rule.query.format(schema=schema)}) payload"
        for rule in rules
    )
    cursor.execute(
        f"""WITH refs AS ({refs}), normalized AS (
                 SELECT source, btrim(object_key) AS object_key, declared_bytes
                 FROM refs WHERE nullif(btrim(object_key), '') IS NOT NULL
             ), summary AS (
                 SELECT source, count(*)::bigint AS reference_count,
                        count(DISTINCT object_key)::bigint AS distinct_object_count,
                        count(declared_bytes)::bigint AS references_with_recorded_bytes,
                        coalesce(sum(declared_bytes), 0)::bigint AS recorded_reference_bytes
                 FROM normalized GROUP BY source
                 UNION ALL
                 SELECT '__all__', count(*)::bigint, count(DISTINCT object_key)::bigint,
                        count(declared_bytes)::bigint,
                        coalesce(sum(declared_bytes), 0)::bigint
                 FROM normalized
             ) SELECT * FROM summary ORDER BY source""",
        tuple(project_id for _ in rules),
    )
    rows = cursor.fetchall()
    total = next((row for row in rows if row["source"] == "__all__"), None)
    sources = [_reference_summary(row) for row in rows if row["source"] != "__all__"]
    if total is None:
        return _empty_payload_inventory()
    return {
        **_reference_summary(total, include_source=False),
        "sources": sources,
        "size_is_logical_and_may_double_count": True,
    }


def _reference_summary(row: Any, *, include_source: bool = True) -> dict[str, Any]:
    references = int(row["reference_count"])
    with_bytes = int(row["references_with_recorded_bytes"])
    result = {
        "reference_count": references,
        "distinct_object_count": int(row["distinct_object_count"]),
        "references_with_recorded_bytes": with_bytes,
        "references_without_recorded_bytes": references - with_bytes,
        "recorded_reference_bytes": int(row["recorded_reference_bytes"]),
    }
    if include_source:
        result = {"source": str(row["source"]), **result}
    return result


def _empty_payload_inventory() -> dict[str, Any]:
    return {
        "reference_count": 0,
        "distinct_object_count": 0,
        "references_with_recorded_bytes": 0,
        "references_without_recorded_bytes": 0,
        "recorded_reference_bytes": 0,
        "sources": [],
        "size_is_logical_and_may_double_count": True,
    }


def _inline_inventory(
    cursor: Any, schema: str, project_id: str, columns: dict[str, set[str]],
) -> dict[str, Any]:
    rules_by_table = {rule.table: rule for rule in _TABLE_RULES}
    queries: list[str] = []
    params: list[str] = []
    for table, fields in _INLINE_FIELDS.items():
        rule = rules_by_table.get(table)
        if rule is None or table not in columns:
            continue
        for field in fields:
            if field not in columns[table]:
                continue
            source = f"{table}.{field}"
            queries.append(
                f"SELECT '{source}'::text AS source, octet_length(item.{field})::bigint AS byte_count "
                f"FROM {rule.from_sql(schema)} WHERE {rule.predicate} AND item.{field} IS NOT NULL"
            )
            params.append(project_id)
    if not queries:
        return {"value_count": 0, "logical_bytes": 0, "sources": []}
    cursor.execute(
        f"""WITH inline_values AS ({' UNION ALL '.join(queries)})
            SELECT source, count(*)::bigint AS value_count,
                   coalesce(sum(byte_count), 0)::bigint AS logical_bytes
            FROM inline_values GROUP BY source ORDER BY source""",
        tuple(params),
    )
    sources = [
        {
            "source": str(row["source"]),
            "value_count": int(row["value_count"]),
            "logical_bytes": int(row["logical_bytes"]),
        }
        for row in cursor.fetchall()
    ]
    return {
        "value_count": sum(row["value_count"] for row in sources),
        "logical_bytes": sum(row["logical_bytes"] for row in sources),
        "sources": sources,
    }


def _dependency_inventory(
    cursor: Any,
    schema: str,
    project_id: str,
    existing: set[str],
    *,
    sample_limit: int,
) -> dict[str, Any]:
    rules = [rule for rule in _DEPENDENCY_RULES if set(rule.required_tables) <= existing]
    if not rules:
        return {"reference_count": 0, "declared_bytes": 0, "sources": []}
    dependencies = " UNION ALL ".join(
        (f"SELECT '{rule.kind}'::text AS kind, '{rule.role}'::text AS role, "
         f"dependency.record_id, dependency.locator, dependency.declared_bytes, dependency.checksum "
         f"FROM ({rule.query.format(schema=schema)}) dependency")
        for rule in rules
    )
    cursor.execute(
        f"""WITH dependencies AS ({dependencies}), normalized AS (
                 SELECT *, row_number() OVER (
                     PARTITION BY kind ORDER BY locator, record_id
                 ) AS sample_number
                 FROM dependencies WHERE nullif(btrim(locator), '') IS NOT NULL
             )
             SELECT kind, min(role) AS role, count(*)::bigint AS reference_count,
                    count(DISTINCT locator)::bigint AS distinct_locator_count,
                    coalesce(sum(declared_bytes), 0)::bigint AS declared_bytes,
                    coalesce(jsonb_agg(
                      jsonb_strip_nulls(jsonb_build_object(
                        'record_id', record_id, 'locator', locator,
                        'declared_bytes', declared_bytes, 'checksum', checksum
                      )) ORDER BY sample_number
                    ) FILTER (WHERE sample_number <= %s), '[]'::jsonb) AS samples
             FROM normalized GROUP BY kind ORDER BY kind""",
        (*tuple(project_id for _ in rules), sample_limit),
    )
    sources = [
        {
            "kind": str(row["kind"]),
            "role": str(row["role"]),
            "reference_count": int(row["reference_count"]),
            "distinct_locator_count": int(row["distinct_locator_count"]),
            "declared_bytes": int(row["declared_bytes"]),
            "samples": list(row["samples"] or ()),
        }
        for row in cursor.fetchall()
    ]
    return {
        "reference_count": sum(row["reference_count"] for row in sources),
        "declared_bytes": sum(row["declared_bytes"] for row in sources),
        "sources": sources,
    }
