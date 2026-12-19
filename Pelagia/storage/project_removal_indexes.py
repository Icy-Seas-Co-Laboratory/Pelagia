"""Inspect and prepare foreign-key probes used by project removal."""

from __future__ import annotations

from hashlib import sha256
from typing import Any

import psycopg
from psycopg import sql


def inspect_removal_indexes(repository: Any, *, min_relation_bytes: int = 32 * 1024 * 1024) -> list[dict]:
    if min_relation_bytes < 0:
        raise ValueError("The minimum relation size cannot be negative.")
    with repository.connect() as connection:
        rows = connection.execute("""
            SELECT child.relname AS child, parent.relname AS parent, c.conname AS constraint_name,
                   ARRAY(SELECT a.attname FROM unnest(c.conkey) WITH ORDINALITY k(attnum,pos)
                         JOIN pg_attribute a ON a.attrelid=child.oid AND a.attnum=k.attnum
                         ORDER BY k.pos) AS columns,
                   pg_relation_size(child.oid) AS heap_bytes, child.relkind='r' AS buildable
            FROM pg_constraint c JOIN pg_class child ON child.oid=c.conrelid
            JOIN pg_class parent ON parent.oid=c.confrelid
            JOIN pg_namespace n ON n.oid=child.relnamespace
            WHERE n.nspname=%s AND c.contype='f' AND c.conparentid=0
              AND parent.relnamespace=child.relnamespace
              AND (pg_relation_size(child.oid)>=%s OR child.relkind='p')
              AND NOT EXISTS (
                SELECT 1 FROM pg_index i JOIN pg_class idx ON idx.oid=i.indexrelid
                JOIN pg_am am ON am.oid=idx.relam
                WHERE i.indrelid=child.oid AND i.indisvalid AND i.indisready
                  AND i.indpred IS NULL AND am.amname='btree' AND i.indnkeyatts>=cardinality(c.conkey)
                  AND (i.indkey::smallint[])[0:cardinality(c.conkey)-1] @> c.conkey
              )
            ORDER BY heap_bytes DESC,child.relname,c.conname
        """, (repository.schema, min_relation_bytes)).fetchall()
    return rows


def build_removal_indexes(repository: Any, constraints: list[str]) -> list[dict]:
    """Build operator-selected child indexes concurrently outside migrations."""
    if not constraints:
        raise ValueError("Select one or more table.constraint names from the removal index inventory.")
    schema = repository.schema
    candidates = {f"{item['child']}.{item['constraint_name']}": item for item in
                  inspect_removal_indexes(repository, min_relation_bytes=0)}
    requested = list(dict.fromkeys(constraints))
    for name in requested:
        if name not in candidates or not candidates[name]["buildable"]:
            raise ValueError(f"{name!r} is not a supported missing index. Review the inventory again.")
    built = []
    with psycopg.connect(repository.config.database.dsn, autocommit=True) as connection:
        connection.execute("SET lock_timeout='30s'")
        for name in requested:
            candidate = candidates[name]
            digest = sha256(name.encode()).hexdigest()[:16]
            index = f"project_removal_fk_{digest}"
            existing = connection.execute("""
                SELECT i.indisvalid FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
                JOIN pg_index i ON i.indexrelid=c.oid WHERE n.nspname=%s AND c.relname=%s
            """, (schema, index)).fetchone()
            if existing is not None:
                raise ValueError(f"Index {schema}.{index} already exists. Inspect it before retrying.")
            connection.execute(sql.SQL("CREATE INDEX CONCURRENTLY {} ON {} ({})").format(
                sql.Identifier(index), sql.Identifier(schema, candidate["child"]),
                sql.SQL(", ").join(map(sql.Identifier, candidate["columns"])),
            ))
            built.append({"constraint": name, "index": index})
    return built
