"""Transactional removal of an inactive project's PostgreSQL records."""

from __future__ import annotations

from graphlib import CycleError, TopologicalSorter
from typing import Any
from uuid import UUID

from psycopg import sql

from ..services.project_storage_migration import _inventory_queries
from .project_archive_inventory import TableRule, _EXCLUDED_TABLES, _TABLE_RULES, _schema_columns


_OPERATIONAL_TABLES = (
    "frame_processing_status", "job_claim_project_turns", "job_claim_user_turns",
    "job_claim_ml_project_turns", "job_claim_ml_user_turns", "logs", "project_memberships",
    "project_payload_stores", "project_processing_status_snapshots", "user_sessions",
)
_REVISION_POINTERS = {
    "processing_presets": "processing_presets_current_revision_fkey",
    "explorer_experiments": "explorer_experiments_current_revision_fkey",
}


def purge_project(
    repository: Any, project_id: UUID, *, expected_key: str, online: bool = False,
) -> dict[str, Any]:
    """Remove scoped database rows, rolling back on unplanned FK or trigger effects."""
    schema = repository.schema
    with repository.connect() as connection, connection.cursor() as cursor:
        cursor.execute("SET LOCAL lock_timeout = '5s'")
        if not online:
            cursor.execute("LOCK TABLE {}.projects IN SHARE ROW EXCLUSIVE MODE".format(schema))
        cursor.execute(
            f"SELECT project_key, is_active FROM {schema}.projects WHERE id=%s FOR UPDATE",
            (project_id,),
        )
        project = cursor.fetchone()
        if project is None or project["project_key"] != expected_key:
            raise ValueError("Project UUID and confirmation key must identify the same project.")
        if project["is_active"]:
            raise ValueError("Deactivate the project before permanently deleting its records.")

        columns = _schema_columns(cursor, schema)
        rules = {rule.table: rule for rule in _TABLE_RULES if rule.table in columns}
        rules.update({
            table: TableRule(table) for table in _OPERATIONAL_TABLES
            if table in columns and "project_id" in columns[table]
        })
        unknown = set(columns) - rules.keys() - _EXCLUDED_TABLES.keys()
        if unknown:
            raise ValueError(f"Project ownership is undefined for tables: {', '.join(sorted(unknown))}.")

        if online:
            # Project row locks exclude activation and new scoped claims.
            cursor.execute(
                f"""SELECT 1 FROM {schema}.processing_jobs
                    WHERE project_id=%s AND status IN ('leased','working') LIMIT 1""",
                (project_id,),
            )
        else:
            cursor.execute(sql.SQL("LOCK TABLE {} IN SHARE ROW EXCLUSIVE MODE").format(
                sql.SQL(", ").join(sql.Identifier(schema, table) for table in sorted(columns) if table != "projects"),
            ))
            cursor.execute(f"SELECT 1 FROM {schema}.processing_jobs WHERE status IN ('leased','working') LIMIT 1")
        if cursor.fetchone() is not None:
            raise ValueError("Drain active worker leases before running a project purge.")
        cursor.execute(
            f"""SELECT 1 FROM {schema}.processing_submissions
                WHERE project_id=%s AND claim_token IS NOT NULL
                  AND claim_expires_at > statement_timestamp() LIMIT 1""",
            (project_id,),
        )
        if cursor.fetchone() is not None:
            raise ValueError("Wait for claimed project submissions to finish or expire before purging.")
        cursor.execute(f"SELECT 1 FROM {schema}.project_archives WHERE project_id=%s LIMIT 1", (project_id,))
        if cursor.fetchone() is not None:
            raise ValueError("The project has registered archives that still reference its identity.")
        cursor.execute(f"SELECT 1 FROM {schema}.project_payload_migration_refs WHERE project_id=%s LIMIT 1", (project_id,))
        if cursor.fetchone() is not None:
            raise ValueError("The project is bound to a payload migration.")
        cursor.execute(
            f"""SELECT state, active_finalization_id FROM {schema}.project_asset_lifecycle
                WHERE project_id=%s FOR UPDATE""",
            (project_id,),
        )
        lifecycle = cursor.fetchone()
        if lifecycle is None or lifecycle["state"] != "open" or lifecycle["active_finalization_id"] is not None:
            raise ValueError("The project's scientific data must be open before purging its records.")

        order = _deletion_order(cursor, schema, rules)
        before = _write_counts(cursor)
        candidates = _record_payload_candidates(cursor, schema, project_id)
        updated: dict[str, int] = {}
        for table in _REVISION_POINTERS.keys() & rules.keys():
            cursor.execute(f"""
                UPDATE {schema}.{table} SET current_revision_id=NULL
                WHERE project_id=%s AND current_revision_id IS NOT NULL
            """, (project_id,))
            updated[table] = cursor.rowcount

        deleted: dict[str, int] = {}
        for table in order:
            rule = rules[table]
            if rule.joins:
                cursor.execute(f"""
                    DELETE FROM {schema}.{table} target
                    USING (SELECT item.tableoid, item.ctid FROM {rule.from_sql(schema)}
                           WHERE {rule.predicate}) owned
                    WHERE target.tableoid=owned.tableoid AND target.ctid=owned.ctid
                """, (project_id,))
            else:
                cursor.execute(f"DELETE FROM {schema}.{table} item WHERE {rule.predicate}", (project_id,))
            deleted[table] = cursor.rowcount
        if deleted["projects"] != 1:
            raise RuntimeError("The selected project record was not removed.")
        _check_side_effects(cursor, schema, before, deleted, updated)
        connection.commit()
    return {
        "project_id": str(project_id), "project_key": expected_key,
        "deleted_rows": {table: count for table, count in deleted.items() if count},
        "new_payload_candidates": candidates,
        "payload_reclamation": "requires_reference_checked_cleanup",
    }


def _record_payload_candidates(cursor: Any, schema: str, project_id: UUID) -> int:
    """Remember detached content addresses, with ownership checked again before removal."""
    inserted = 0
    for query in _inventory_queries(schema):
        cursor.execute(f"""
            INSERT INTO {schema}.object_gc_candidates (hash)
            SELECT object_key FROM ({query}) candidates
            WHERE project_id=%s AND object_key ~ '^[a-f0-9]{{64}}$'
            ON CONFLICT (hash) DO NOTHING
        """, (project_id,))
        inserted += cursor.rowcount
    return inserted


def _deletion_order(cursor: Any, schema: str, rules: dict[str, TableRule]) -> tuple[str, ...]:
    cursor.execute("""
        SELECT child.relname AS child, parent.relname AS parent, constraint_row.conname AS name
        FROM pg_constraint constraint_row
        JOIN pg_class child ON child.oid=constraint_row.conrelid
        JOIN pg_class parent ON parent.oid=constraint_row.confrelid
        JOIN pg_namespace namespace ON namespace.oid=child.relnamespace
        WHERE namespace.nspname=%s AND parent.relnamespace=child.relnamespace
          AND constraint_row.contype='f'
    """, (schema,))
    dependencies: dict[str, set[str]] = {table: set() for table in rules}
    for row in cursor.fetchall():
        child, parent = row["child"], row["parent"]
        if child == "project_asset_lifecycle" and row["name"] == "project_asset_lifecycle_active_finalization_fkey":
            continue  # Purge admission requires a null active-finalization pointer.
        if child != parent and child in rules and parent in rules and row["name"] != _REVISION_POINTERS.get(child):
            dependencies[parent].add(child)
    for table, rule in rules.items():
        for owner in rules:
            if f"JOIN {{schema}}.{owner} " in rule.joins:
                dependencies[owner].add(table)
        if table != "projects":
            dependencies["projects"].add(table)
    if "project_asset_lifecycle" in dependencies:
        dependencies["project_asset_lifecycle"].update(rules.keys() - {"projects", "project_asset_lifecycle"})
    try:
        return tuple(TopologicalSorter(dependencies).static_order())
    except CycleError as exc:
        raise ValueError(f"Project dependencies have an unsupported deletion cycle: {exc.args[1]}.") from exc


def _write_counts(cursor: Any) -> dict[tuple[str, str], tuple[int, int, int]]:
    cursor.execute("""
        SELECT namespace.nspname AS schema_name, root.relname AS table_name,
               sum(stats.n_tup_del) AS deleted, sum(stats.n_tup_upd) AS updated,
               sum(stats.n_tup_ins) AS inserted
        FROM pg_stat_xact_user_tables stats
        JOIN pg_class root ON root.oid=coalesce(pg_partition_root(stats.relid),stats.relid)
        JOIN pg_namespace namespace ON namespace.oid=root.relnamespace
        GROUP BY namespace.nspname, root.relname
    """)
    return {
        (row["schema_name"], row["table_name"]): (int(row["inserted"]), int(row["updated"]), int(row["deleted"]))
        for row in cursor.fetchall()
    }


def _check_side_effects(
    cursor: Any, schema: str, before: dict[tuple[str, str], tuple[int, int, int]],
    deleted: dict[str, int], updated: dict[str, int],
) -> None:
    # Child-first deletion leaves FK cascades with no work to do.
    cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
    after = _write_counts(cursor)
    for relation in before.keys() | after.keys() | {(schema, name) for name in deleted}:
        namespace, name = relation
        prior = before.get(relation, (0, 0, 0))
        current = after.get(relation, (0, 0, 0))
        changes = tuple(end - start for start, end in zip(prior, current, strict=True))
        if relation == (schema, "object_gc_candidates") and changes[2] == 0:
            continue
        expected = (0, updated.get(name, 0), deleted.get(name, 0)) if namespace == schema else (0, 0, 0)
        if changes != expected:
            raise RuntimeError(f"Project purge caused an unplanned write on {namespace}.{name}.")
