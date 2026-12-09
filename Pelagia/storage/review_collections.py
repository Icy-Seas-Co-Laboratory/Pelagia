"""Canonical Review collection catalog and explicit immutable-ROI membership."""
from __future__ import annotations
from typing import Any, Iterable
from .observation_visibility import visible_observation_sql


class CollectionRenameConflict(ValueError):
    """The displayed collection name is stale or the requested name is taken."""

class ReviewCollectionRepository:
    def __init__(self, repository): self.repository = repository

    def create(self, *, project_id: str, name: str, actor_user_id: str | None, actor_username: str) -> dict[str, Any]:
        with self.repository.connect() as connection, connection.cursor() as cursor:
            row = self.create_imported_in_cursor(cursor, project_id=project_id, name=name, actor_user_id=actor_user_id, actor_username=actor_username)
            connection.commit(); return row

    def create_imported_in_cursor(self, cursor, *, project_id: str, name: str, actor_user_id: str | None = None, actor_username: str = "archive") -> dict[str, Any]:
        name = name.strip()
        if not name: raise ValueError("Collection name is required.")
        cursor.execute(f"""INSERT INTO {self.repository.schema}.review_collections (project_id,name,created_by_user_id,created_by_username)
            VALUES (%s,%s,%s,%s) ON CONFLICT (project_id, lower(name)) DO UPDATE SET name=review_collections.name RETURNING *""", (project_id,name,actor_user_id,actor_username))
        return cursor.fetchone()

    def _catalog_select(self) -> str:
        return f"""SELECT canonical.id, canonical.name,
              stats.asset_count, stats.source_frame_count, stats.source_size_bytes,
              stats.source_duration_seconds, stats.source_duration_asset_count,
              stats.asset_count > 0 AS source_preview_available,
              canonical.roi_member_count AS roi_count, canonical.membership_revision
            FROM {self.repository.schema}.review_collections canonical
            CROSS JOIN LATERAL (
              SELECT count(*)::bigint AS asset_count,
                coalesce(sum(a.media_count), 0)::bigint AS source_frame_count,
                coalesce(sum(a.size_bytes), 0)::bigint AS source_size_bytes,
                coalesce(sum(duration.seconds) FILTER (WHERE duration.seconds > 0), 0)::double precision AS source_duration_seconds,
                count(*) FILTER (WHERE duration.seconds > 0)::bigint AS source_duration_asset_count
              FROM {self.repository.schema}.raw_assets a
              CROSS JOIN LATERAL (
                SELECT CASE WHEN jsonb_typeof(a.metadata->'duration_seconds') = 'number'
                    THEN (a.metadata->>'duration_seconds')::numeric END AS seconds
              ) duration
              WHERE a.project_id=canonical.project_id AND canonical.name = ANY(a.collections)
                AND NOT (a.metadata ? 'asset_archive')
            ) stats"""

    def get(self, *, project_id: str, collection_id: str) -> dict[str, Any] | None:
        with self.repository.connect() as connection:
            return connection.execute(
                self._catalog_select() + " WHERE canonical.id=%s AND canonical.project_id=%s",
                (collection_id, project_id),
            ).fetchone()

    def rename(self, *, project_id: str, collection_id: str, expected_name: str, name: str) -> dict[str, Any]:
        """Rename the stable catalog row and its legacy source tags atomically.

        `raw_assets.collections` remains the v1-compatible source of the asset
        catalog.  Updating archived rows too prevents a restored registration
        from silently recreating the old catalog name.
        """
        name = name.strip()
        expected_name = expected_name.strip()
        if not name:
            raise ValueError("Collection name is required.")
        with self.repository.connect() as connection, connection.cursor() as cursor:
            # Serialize catalog name changes for one project.  Besides producing a
            # deterministic 409 for a competing rename, this avoids taking two
            # catalog-row locks in opposite orders.
            cursor.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (f"review-collection-rename:{project_id}",))
            cursor.execute(
                f"SELECT id,name FROM {self.repository.schema}.review_collections WHERE id=%s AND project_id=%s FOR UPDATE",
                (collection_id, project_id),
            )
            row = cursor.fetchone()
            if row is None:
                raise KeyError(collection_id)
            if row["name"] != expected_name:
                connection.rollback()
                raise CollectionRenameConflict("Collection changed; refresh before renaming.")
            cursor.execute(
                f"SELECT id FROM {self.repository.schema}.review_collections WHERE project_id=%s AND lower(name)=lower(%s) AND id<>%s FOR UPDATE",
                (project_id, name, collection_id),
            )
            if cursor.fetchone() is not None:
                connection.rollback()
                raise CollectionRenameConflict("A collection with that name already exists.")
            cursor.execute(
                f"""UPDATE {self.repository.schema}.raw_assets AS asset
                    SET collections = ARRAY(
                        SELECT CASE WHEN lower(btrim(tag)) = lower(%s) THEN %s ELSE tag END
                        FROM unnest(asset.collections) WITH ORDINALITY AS values(tag, position)
                        ORDER BY position
                    )
                    WHERE asset.project_id=%s
                      AND EXISTS (SELECT 1 FROM unnest(asset.collections) tag WHERE lower(btrim(tag))=lower(%s))""",
                (expected_name, name, project_id, expected_name),
            )
            cursor.execute(
                f"UPDATE {self.repository.schema}.review_collections SET name=%s WHERE id=%s AND project_id=%s",
                (name, collection_id, project_id),
            )
            # Read the new projection before releasing the lock on the collection.
            cursor.execute(
                self._catalog_select() + " WHERE canonical.id=%s AND canonical.project_id=%s",
                (collection_id, project_id),
            )
            updated = cursor.fetchone()
            connection.commit()
            return updated

    def delete(self, *, project_id: str, collection_id: str, expected_name: str) -> dict[str, int]:
        """Remove a collection's catalog row, ROI membership, and source tag.

        Source assets and ROI records are deliberately retained.  Any asset
        whose last tag is removed receives the v1-compatible ``none`` tag, so
        the raw-assets invariant and registration provenance remain intact.
        """
        expected_name = expected_name.strip()
        with self.repository.connect() as connection, connection.cursor() as cursor:
            # Share rename's project-level lock: both operations rewrite the
            # same legacy tag arrays and catalog rows.
            cursor.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (f"review-collection-rename:{project_id}",))
            cursor.execute(
                f"SELECT id,name FROM {self.repository.schema}.review_collections WHERE id=%s AND project_id=%s FOR UPDATE",
                (collection_id, project_id),
            )
            row = cursor.fetchone()
            if row is None:
                raise KeyError(collection_id)
            if row["name"] != expected_name:
                connection.rollback()
                raise CollectionRenameConflict("Collection changed; refresh before deleting.")
            cursor.execute(
                f"""WITH updated AS (
                    UPDATE {self.repository.schema}.raw_assets AS asset
                    SET collections = coalesce(
                        (SELECT array_agg(tag ORDER BY position)
                         FROM unnest(asset.collections) WITH ORDINALITY AS values(tag, position)
                         WHERE lower(btrim(tag)) <> lower(%s)),
                        ARRAY['none']::text[])
                    WHERE asset.project_id=%s
                      AND EXISTS (SELECT 1 FROM unnest(asset.collections) tag WHERE lower(btrim(tag))=lower(%s))
                    RETURNING id
                ) SELECT count(*)::bigint AS count FROM updated""",
                (row["name"], project_id, row["name"]),
            )
            asset_count = int(cursor.fetchone()["count"])
            cursor.execute(
                f"DELETE FROM {self.repository.schema}.review_collection_members WHERE project_id=%s AND collection_id=%s",
                (project_id, collection_id),
            )
            roi_count = cursor.rowcount
            cursor.execute(
                f"DELETE FROM {self.repository.schema}.review_collections WHERE id=%s AND project_id=%s",
                (collection_id, project_id),
            )
            connection.commit()
            return {"removed_source_asset_count": asset_count, "removed_roi_member_count": roi_count}

    def list(self, *, project_id: str, query: str | None = None, after_name: str | None = None, after_id: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        self.sync_asset_catalog(project_id=project_id)
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                self._catalog_select() + """
                WHERE canonical.project_id=%s
                  AND (%s::text IS NULL OR canonical.name ILIKE %s || '%%')
                  AND (%s::text IS NULL OR (canonical.name, canonical.id) > (%s, %s::uuid))
                ORDER BY canonical.name, canonical.id LIMIT %s""",
                (project_id, query, query, after_name, after_name, after_id, limit),
            )
            return cursor.fetchall()

    def sync_asset_catalog(self, *, project_id: str) -> None:
        """Reconcile new v1 source tags into stable catalog IDs; no ROI membership."""
        with self.repository.connect() as connection, connection.cursor() as cursor:
            # Read tags only after any concurrent rename or delete commits.
            cursor.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (f"review-collection-rename:{project_id}",))
            cursor.execute(f"""INSERT INTO {self.repository.schema}.review_collections (project_id,name,created_by_username)
                SELECT %s,btrim(tag),'legacy asset collection' FROM {self.repository.schema}.raw_assets a CROSS JOIN LATERAL unnest(a.collections) tag
                WHERE a.project_id=%s AND NOT (a.metadata ? 'asset_archive') AND btrim(tag) <> '' AND btrim(tag) <> 'none'
                ON CONFLICT (project_id, lower(name)) DO NOTHING""", (project_id,project_id))
            connection.commit()

    def attach_members_in_cursor(self, cursor, *, project_id: str, collection_id: str, observation_ids: Iterable[str], actor_user_id: str | None = None, actor_username: str = "archive") -> dict[str, int]:
        ids = list(observation_ids)
        if not ids: return {"applied": 0, "unchanged": 0}
        # Serialize append-position allocation for a collection while preserving
        # the frozen selection/archive input order.
        cursor.execute(f"SELECT 1 FROM {self.repository.schema}.review_collections WHERE id=%s AND project_id=%s FOR UPDATE", (collection_id,project_id))
        if cursor.fetchone() is None: raise KeyError(collection_id)
        cursor.execute(f"""WITH candidate AS (SELECT id, ordinal FROM unnest(%s::uuid[]) WITH ORDINALITY AS input(id, ordinal)), valid AS (
          SELECT c.id,c.ordinal FROM candidate c JOIN {self.repository.schema}.versioned_refined_rois r ON r.id=c.id AND r.project_id=%s WHERE {visible_observation_sql(self.repository.schema, "r")}), seed AS (
          SELECT coalesce(max(position), -1) AS position FROM {self.repository.schema}.review_collection_members WHERE project_id=%s AND collection_id=%s), next AS (
          SELECT seed.position + row_number() over (ORDER BY valid.ordinal) AS position, valid.id FROM valid CROSS JOIN seed)
          INSERT INTO {self.repository.schema}.review_collection_members (collection_id,project_id,versioned_observation_id,position,added_by_user_id,added_by_username)
          SELECT %s,%s,id,position,%s,%s FROM next ON CONFLICT (collection_id,versioned_observation_id) DO NOTHING RETURNING versioned_observation_id""", (ids,project_id,project_id,collection_id,collection_id,project_id,actor_user_id,actor_username))
        applied=len(cursor.fetchall()); return {"applied": applied, "unchanged": len(ids)-applied}

    def apply_member_in_cursor(self, cursor, *, project_id: str, collection_id: str, observation_id: str, action: str, source_collection_id: str | None, actor_user_id: str | None, actor_username: str) -> bool:
        if action == "remove":
            cursor.execute(f"DELETE FROM {self.repository.schema}.review_collection_members WHERE project_id=%s AND collection_id=%s AND versioned_observation_id=%s", (project_id,collection_id,observation_id)); return cursor.rowcount > 0
        if action == "move":
            if not source_collection_id: raise ValueError("Move requires source_collection_id.")
            # Acquire both collection rows in one global order before membership
            # locks, preventing opposite-direction moves from deadlocking.
            cursor.execute(f"SELECT id FROM {self.repository.schema}.review_collections WHERE project_id=%s AND id = ANY(%s::uuid[]) ORDER BY id FOR UPDATE", (project_id, [collection_id, source_collection_id]))
            if len(cursor.fetchall()) != len({collection_id, source_collection_id}): raise KeyError(collection_id)
            cursor.execute(f"SELECT 1 FROM {self.repository.schema}.review_collection_members WHERE project_id=%s AND collection_id=%s AND versioned_observation_id=%s FOR SHARE", (project_id,collection_id,observation_id))
            already_target = cursor.fetchone() is not None
            cursor.execute(f"DELETE FROM {self.repository.schema}.review_collection_members WHERE project_id=%s AND collection_id=%s AND versioned_observation_id=%s", (project_id,source_collection_id,observation_id))
            if not cursor.rowcount: return False
            if already_target: return True
        return self.attach_members_in_cursor(cursor, project_id=project_id, collection_id=collection_id, observation_ids=[observation_id], actor_user_id=actor_user_id, actor_username=actor_username)["applied"] > 0

    def list_member_assets(self, *, project_id: str, collection_id: str, after_position: int | None, limit: int) -> list[dict[str, Any]]:
        with self.repository.connect() as connection, connection.cursor() as cursor:
            # Source assets remain v1-compatible name tags; their deterministic
            # filename/id order is independent of (and never implies) ROI membership.
            # Match the active asset browser and source-preview availability;
            # archived registrations retain provenance, not browse membership.
            cursor.execute(f"""WITH collection AS (SELECT name FROM {self.repository.schema}.review_collections WHERE id=%s AND project_id=%s), ordered AS (
              SELECT row_number() over (ORDER BY a.filename, a.id) - 1 AS position, a.id AS asset_id, a.filename AS asset_filename, a.media_count::bigint AS frame_count
              FROM {self.repository.schema}.raw_assets a CROSS JOIN collection c WHERE a.project_id=%s AND c.name = ANY(a.collections) AND NOT (a.metadata ? 'asset_archive'))
              SELECT * FROM ordered WHERE (%s::bigint IS NULL OR position>%s) ORDER BY position LIMIT %s""", (collection_id,project_id,project_id,after_position,after_position,limit))
            return cursor.fetchall()

    def list_source_frames(self, *, project_id: str, collection_id: str, offset: int, limit: int) -> list[dict[str, Any]]:
        """Bounded logical source-frame window; global positions are stable tag order."""
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(f"""WITH collection AS (SELECT name FROM {self.repository.schema}.review_collections WHERE id=%s AND project_id=%s), assets AS (
              SELECT a.id,a.filename,a.media_count,coalesce(sum(a.media_count) over (ORDER BY a.filename,a.id ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING),0)::bigint AS base
              FROM {self.repository.schema}.raw_assets a CROSS JOIN collection c WHERE a.project_id=%s AND c.name=ANY(a.collections) AND NOT (a.metadata ? 'asset_archive'))
              SELECT %s::bigint + row_number() OVER (ORDER BY assets.base + f.frame_index) - 1 AS position,assets.id AS asset_id,assets.filename AS asset_filename,f.frame_index
              FROM assets CROSS JOIN LATERAL generate_series(
                greatest(0::bigint, %s::bigint-assets.base),
                least(assets.media_count-1, %s::bigint+%s::bigint-1-assets.base)
              ) AS f(frame_index)
              WHERE assets.base < %s::bigint+%s::bigint
                AND assets.base + assets.media_count > %s::bigint
              ORDER BY assets.base + f.frame_index LIMIT %s""",
              (collection_id,project_id,project_id,offset,offset,offset,limit,offset,limit,offset,limit))
            return cursor.fetchall()

    def source_frame_count(self, *, project_id: str, collection_id: str) -> int | None:
        """Return the virtual source-frame cardinality without expanding frames.

        A collection's source timeline is the ordered concatenation of its
        active member assets.  `raw_assets.media_count` is recorded at
        registration, so this aggregate remains constant-cost with respect to
        the number of frames.  ``None`` means that the collection does not
        belong to this project; an existing empty collection has cardinality
        zero.
        """
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(f"""WITH collection AS (
                SELECT id, name FROM {self.repository.schema}.review_collections
                WHERE id=%s AND project_id=%s
            )
            SELECT coalesce(sum(a.media_count), 0)::bigint AS frame_count
            FROM collection c
            LEFT JOIN {self.repository.schema}.raw_assets a
              ON a.project_id=%s
             AND c.name = ANY(a.collections)
             AND NOT (a.metadata ? 'asset_archive')
            GROUP BY c.id""", (collection_id, project_id, project_id))
            row = cursor.fetchone()
            return None if row is None else int(row["frame_count"])

    def observation_collections(self, *, project_id: str, observation_id: str) -> list[dict[str, Any]]:
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(f"SELECT c.id,c.name FROM {self.repository.schema}.review_collection_members m JOIN {self.repository.schema}.review_collections c ON c.id=m.collection_id AND c.project_id=m.project_id WHERE m.project_id=%s AND m.versioned_observation_id=%s ORDER BY c.name", (project_id, observation_id)); return cursor.fetchall()
