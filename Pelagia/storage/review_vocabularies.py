"""Versioned project vocabularies and append-only controlled tag assertions."""

from __future__ import annotations

import json
import hashlib
import unicodedata
from collections.abc import Mapping, Sequence
from typing import Any
from uuid import UUID

from .postgres import PostgresRepository
from .observation_visibility import visible_observation_sql


class VocabularyConflict(ValueError):
    pass


class ReviewVocabularyRepository:
    def __init__(self, repository: PostgresRepository) -> None:
        self.repository = repository

    def list_revisions(self, *, project_id: str) -> list[dict[str, Any]]:
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"SELECT * FROM {self.repository.schema}.project_vocabulary_revisions WHERE project_id = %s AND state <> 'local' ORDER BY revision DESC",
                (project_id,),
            )
            return cursor.fetchall()

    def get_revision(
        self, *, project_id: str, vocabulary_id: str
    ) -> dict[str, Any] | None:
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"SELECT * FROM {self.repository.schema}.project_vocabulary_revisions WHERE project_id = %s AND id = %s AND state <> 'local'",
                (project_id, vocabulary_id),
            )
            revision = cursor.fetchone()
            if revision is None:
                return None
            cursor.execute(
                f"SELECT * FROM {self.repository.schema}.vocabulary_concepts WHERE project_id = %s AND vocabulary_revision_id = %s ORDER BY kind, display_name NULLS LAST, name, id",
                (project_id, vocabulary_id),
            )
            revision["concepts"] = cursor.fetchall()
            return revision

    def create_revision(
        self,
        *,
        project_id: str,
        name: str,
        source_key: str | None,
        manifest: Mapping[str, Any],
        actor_user_id: str | None,
        actor_username: str,
    ) -> dict[str, Any]:
        with self.repository.connect() as connection, connection.cursor() as cursor:
            # Serialize revision allocation with the durable project row.  PostgreSQL
            # rejects locking an aggregate result, and a concurrent max()+1 is unsafe.
            cursor.execute(
                f"SELECT id FROM {self.repository.schema}.projects WHERE id = %s FOR UPDATE",
                (project_id,),
            )
            if cursor.fetchone() is None:
                raise KeyError(project_id)
            cursor.execute(
                f"SELECT coalesce(max(revision), 0) + 1 AS revision FROM {self.repository.schema}.project_vocabulary_revisions WHERE project_id = %s",
                (project_id,),
            )
            revision = cursor.fetchone()["revision"]
            cursor.execute(
                f"""INSERT INTO {self.repository.schema}.project_vocabulary_revisions
                (project_id, source_key, name, state, revision, manifest, created_by_user_id, created_by_username)
                VALUES (%s, %s, %s, 'draft', %s, %s::jsonb, %s, %s) RETURNING *""",
                (
                    project_id,
                    source_key,
                    name,
                    revision,
                    json.dumps(dict(manifest)),
                    actor_user_id,
                    actor_username,
                ),
            )
            row = cursor.fetchone()
            connection.commit()
            return row

    def create_revision_with_concepts(
        self,
        *,
        project_id: str,
        name: str,
        source_key: str | None,
        manifest: Mapping[str, Any],
        concepts: Sequence[Mapping[str, Any]],
        actor_user_id: str | None,
        actor_username: str,
    ) -> dict[str, Any]:
        """Create one draft and every imported concept atomically.

        Imported parents may name their sibling with ``parent_stable_concept_id``;
        this avoids exposing temporary UUIDs in a catalog file.
        """
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"SELECT id FROM {self.repository.schema}.projects WHERE id=%s FOR UPDATE",
                (project_id,),
            )
            if cursor.fetchone() is None:
                raise KeyError(project_id)
            cursor.execute(
                f"SELECT coalesce(max(revision),0)+1 AS revision FROM {self.repository.schema}.project_vocabulary_revisions WHERE project_id=%s",
                (project_id,),
            )
            revision = cursor.fetchone()["revision"]
            cursor.execute(
                f"INSERT INTO {self.repository.schema}.project_vocabulary_revisions (project_id,source_key,name,state,revision,manifest,created_by_user_id,created_by_username) VALUES (%s,%s,%s,'draft',%s,%s::jsonb,%s,%s) RETURNING *",
                (
                    project_id,
                    source_key,
                    name,
                    revision,
                    json.dumps(dict(manifest)),
                    actor_user_id,
                    actor_username,
                ),
            )
            created = cursor.fetchone()
            aliases = {}
            pending = list(concepts)
            while pending:
                progress = False
                for item in pending[:]:
                    parent_key = item.get("parent_stable_concept_id")
                    parent = item.get("parent_concept_id") or (
                        aliases.get(str(parent_key)) if parent_key else None
                    )
                    if parent_key and parent is None:
                        continue
                    cursor.execute(
                        f"INSERT INTO {self.repository.schema}.vocabulary_concepts (project_id,vocabulary_revision_id,stable_concept_id,kind,name,display_name,parent_concept_id,selectable,exclusive_within_parent,metadata) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb) RETURNING *",
                        (
                            project_id,
                            created["id"],
                            item["stable_concept_id"],
                            item["kind"],
                            item["name"],
                            item.get("display_name"),
                            parent,
                            item.get("selectable", True),
                            item.get("exclusive_within_parent", False),
                            json.dumps(dict(item.get("metadata") or {})),
                        ),
                    )
                    row = cursor.fetchone()
                    aliases[str(item["stable_concept_id"])] = row["id"]
                    pending.remove(item)
                    progress = True
                if not progress:
                    raise ValueError(
                        "Vocabulary contains an unknown or cyclic parent concept."
                    )
            connection.commit()
            return created

    def add_concept(
        self, *, project_id: str, vocabulary_id: str, concept: Mapping[str, Any]
    ) -> dict[str, Any]:
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"SELECT state FROM {self.repository.schema}.project_vocabulary_revisions WHERE id = %s AND project_id = %s FOR UPDATE",
                (vocabulary_id, project_id),
            )
            row = cursor.fetchone()
            if row is None:
                raise KeyError(vocabulary_id)
            if row["state"] != "draft":
                raise VocabularyConflict(
                    "Only draft vocabulary revisions may be edited."
                )
            parent = concept.get("parent_concept_id")
            parent_stable_id = concept.get("parent_stable_concept_id")
            if parent is None and parent_stable_id:
                cursor.execute(
                    f"""SELECT id FROM {self.repository.schema}.vocabulary_concepts
                    WHERE project_id=%s AND vocabulary_revision_id=%s
                      AND stable_concept_id=%s""",
                    (project_id, vocabulary_id, parent_stable_id),
                )
                parent_row = cursor.fetchone()
                if parent_row is None:
                    raise KeyError(parent_stable_id)
                parent = parent_row["id"]
            if parent:
                cursor.execute(
                    f"SELECT 1 FROM {self.repository.schema}.vocabulary_concepts WHERE id = %s AND project_id = %s AND vocabulary_revision_id = %s",
                    (parent, project_id, vocabulary_id),
                )
                if cursor.fetchone() is None:
                    raise KeyError(parent)
            cursor.execute(
                f"""INSERT INTO {self.repository.schema}.vocabulary_concepts
              (project_id, vocabulary_revision_id, stable_concept_id, kind, name, display_name, parent_concept_id, selectable, exclusive_within_parent, metadata)
              VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb) RETURNING *""",
                (
                    project_id,
                    vocabulary_id,
                    concept["stable_concept_id"],
                    concept["kind"],
                    concept["name"],
                    concept.get("display_name"),
                    parent,
                    concept.get("selectable", True),
                    concept.get("exclusive_within_parent", False),
                    json.dumps(dict(concept.get("metadata") or {})),
                ),
            )
            created = cursor.fetchone()
            connection.commit()
            return created

    def fork(
        self,
        *,
        project_id: str,
        vocabulary_id: str,
        name: str,
        actor_user_id: str | None,
        actor_username: str,
    ) -> dict[str, Any]:
        source = self.get_revision(project_id=project_id, vocabulary_id=vocabulary_id)
        if source is None:
            raise KeyError(vocabulary_id)
        draft = self.create_revision(
            project_id=project_id,
            name=name,
            source_key=source.get("source_key"),
            manifest={
                **dict(source.get("manifest") or {}),
                "forked_from": vocabulary_id,
            },
            actor_user_id=actor_user_id,
            actor_username=actor_username,
        )
        aliases: dict[str, str] = {}
        for concept in source["concepts"]:
            created = self.add_concept(
                project_id=project_id,
                vocabulary_id=str(draft["id"]),
                concept={
                    **concept,
                    "parent_concept_id": aliases.get(
                        str(concept.get("parent_concept_id"))
                    ),
                },
            )
            aliases[str(concept["id"])] = str(created["id"])
        return (
            self.get_revision(project_id=project_id, vocabulary_id=str(draft["id"]))
            or draft
        )

    def edit_concept(
        self,
        *,
        project_id: str,
        vocabulary_id: str,
        concept_id: str,
        changes: Mapping[str, Any],
    ) -> dict[str, Any]:
        allowed = {
            "stable_concept_id",
            "kind",
            "name",
            "display_name",
            "parent_concept_id",
            "selectable",
            "exclusive_within_parent",
            "metadata",
            "deprecated_at",
        }
        unexpected = set(changes).difference(allowed)
        if unexpected:
            raise ValueError(
                f"Unsupported concept fields: {', '.join(sorted(unexpected))}."
            )
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"SELECT state FROM {self.repository.schema}.project_vocabulary_revisions WHERE id=%s AND project_id=%s FOR UPDATE",
                (vocabulary_id, project_id),
            )
            revision = cursor.fetchone()
            if revision is None:
                raise KeyError(vocabulary_id)
            if revision["state"] != "draft":
                raise VocabularyConflict(
                    "Only draft vocabulary revisions may be edited."
                )
            if changes.get("parent_concept_id"):
                cursor.execute(
                    f"SELECT 1 FROM {self.repository.schema}.vocabulary_concepts WHERE id=%s AND project_id=%s AND vocabulary_revision_id=%s",
                    (changes["parent_concept_id"], project_id, vocabulary_id),
                )
                if cursor.fetchone() is None:
                    raise KeyError(changes["parent_concept_id"])
            columns = []
            params = []
            for key, value in changes.items():
                columns.append(f"{key} = %s" + ("::jsonb" if key == "metadata" else ""))
                params.append(json.dumps(value) if key == "metadata" else value)
            if not columns:
                raise ValueError("No concept changes were supplied.")
            cursor.execute(
                f"UPDATE {self.repository.schema}.vocabulary_concepts SET {', '.join(columns)} WHERE id=%s AND project_id=%s AND vocabulary_revision_id=%s RETURNING *",
                [*params, concept_id, project_id, vocabulary_id],
            )
            row = cursor.fetchone()
            connection.commit()
            if row is None:
                raise KeyError(concept_id)
            return row

    def publish(self, *, project_id: str, vocabulary_id: str) -> dict[str, Any]:
        with self.repository.connect() as connection, connection.cursor() as cursor:
            # A project lock serializes publication and stable-label
            # materialization.  classification_labels predates vocabulary
            # revisions and has no stable-concept uniqueness constraint.
            cursor.execute(
                f"SELECT id FROM {self.repository.schema}.projects WHERE id=%s FOR UPDATE",
                (project_id,),
            )
            if cursor.fetchone() is None:
                raise KeyError(project_id)
            cursor.execute(
                f"SELECT * FROM {self.repository.schema}.project_vocabulary_revisions WHERE id = %s AND project_id = %s FOR UPDATE",
                (vocabulary_id, project_id),
            )
            row = cursor.fetchone()
            if row is None:
                raise KeyError(vocabulary_id)
            if row["state"] == "published":
                return row
            if row["state"] != "draft":
                raise VocabularyConflict(
                    "Only draft vocabulary revisions may be published."
                )
            cursor.execute(
                f"SELECT count(*) AS count FROM {self.repository.schema}.vocabulary_concepts WHERE project_id=%s AND vocabulary_revision_id=%s AND selectable",
                (project_id, vocabulary_id),
            )
            if cursor.fetchone()["count"] == 0:
                raise VocabularyConflict(
                    "A published vocabulary requires at least one selectable concept."
                )
            cursor.execute(
                f"SELECT id, parent_concept_id FROM {self.repository.schema}.vocabulary_concepts WHERE project_id=%s AND vocabulary_revision_id=%s",
                (project_id, vocabulary_id),
            )
            parents = {
                str(row["id"]): None
                if row["parent_concept_id"] is None
                else str(row["parent_concept_id"])
                for row in cursor.fetchall()
            }
            for concept_id in parents:
                seen: set[str] = set()
                current = concept_id
                while current is not None:
                    if current in seen or current not in parents:
                        raise VocabularyConflict(
                            "Vocabulary contains an unknown or cyclic parent concept."
                        )
                    seen.add(current)
                    current = parents[current]
            # Classification labels remain the assignment contract for v1/v2.  A
            # vocabulary publication therefore materializes taxonomy concepts in
            # that table in the *same transaction* as the revision transition.
            # Stable concept IDs, rather than names, make a fork/revision safe.
            cursor.execute(
                f"""SELECT * FROM {self.repository.schema}.vocabulary_concepts
                WHERE project_id=%s AND vocabulary_revision_id=%s AND kind='taxonomy'
                ORDER BY id""",
                (project_id, vocabulary_id),
            )
            taxonomy = cursor.fetchall()
            stable_ids = [concept["stable_concept_id"] for concept in taxonomy]
            if len(stable_ids) != len(set(stable_ids)):
                raise VocabularyConflict(
                    "Taxonomy stable concept IDs must be unique within a revision."
                )
            labels_by_concept: dict[str, str] = {}
            pending = list(taxonomy)
            while pending:
                progressed = False
                for concept in pending[:]:
                    parent_concept = concept.get("parent_concept_id")
                    if parent_concept and str(parent_concept) not in labels_by_concept:
                        continue
                    cursor.execute(
                        f"""SELECT id FROM {self.repository.schema}.classification_labels
                        WHERE project_id=%s AND stable_concept_id=%s FOR UPDATE""",
                        (project_id, concept["stable_concept_id"]),
                    )
                    matches = cursor.fetchall()
                    if len(matches) > 1:
                        raise VocabularyConflict(
                            "Existing labels have ambiguous stable concept IDs."
                        )
                    existing = matches[0] if matches else None
                    parent_label_id = (
                        labels_by_concept.get(str(parent_concept))
                        if parent_concept
                        else None
                    )
                    label_metadata = {
                        "vocabulary_revision_id": str(vocabulary_id),
                        "vocabulary_concept_id": str(concept["id"]),
                    }
                    if existing is None:
                        cursor.execute(
                            f"""SELECT id, stable_concept_id FROM {self.repository.schema}.classification_labels
                            WHERE project_id=%s AND name=%s FOR UPDATE""",
                            (project_id, concept["name"]),
                        )
                        same_name = cursor.fetchone()
                        if same_name is not None:
                            if same_name["stable_concept_id"] not in (
                                None,
                                concept["stable_concept_id"],
                            ):
                                raise VocabularyConflict(
                                    "A label name is already assigned to another stable concept."
                                )
                            cursor.execute(
                                f"UPDATE {self.repository.schema}.classification_labels SET stable_concept_id=%s, metadata=metadata || %s::jsonb WHERE id=%s",
                                (
                                    concept["stable_concept_id"],
                                    json.dumps(label_metadata),
                                    same_name["id"],
                                ),
                            )
                            existing = same_name
                    if existing is None:
                        cursor.execute(
                            f"""INSERT INTO {self.repository.schema}.classification_labels
                            (project_id, name, display_name, parent_label_id,
                             stable_concept_id, metadata)
                            VALUES (%s,%s,%s,%s,%s,%s::jsonb) RETURNING id""",
                            (
                                project_id,
                                concept["name"],
                                concept.get("display_name"),
                                parent_label_id,
                                concept["stable_concept_id"],
                                json.dumps(label_metadata),
                            ),
                        )
                        label_id = str(cursor.fetchone()["id"])
                    else:
                        label_id = str(existing["id"])
                        cursor.execute(
                            f"""UPDATE {self.repository.schema}.classification_labels
                            SET name=%s, display_name=%s, parent_label_id=%s,
                                deprecated_at=NULL,
                                metadata=metadata || %s::jsonb
                            WHERE id=%s AND project_id=%s""",
                            (
                                concept["name"],
                                concept.get("display_name"),
                                parent_label_id,
                                json.dumps(label_metadata),
                                label_id,
                                project_id,
                            ),
                        )
                    labels_by_concept[str(concept["id"])] = label_id
                    pending.remove(concept)
                    progressed = True
                if not progressed:
                    raise VocabularyConflict(
                        "Taxonomy contains an unknown or cyclic parent concept."
                    )
            cursor.execute(
                f"""UPDATE {self.repository.schema}.classification_labels
                SET deprecated_at=now()
                WHERE project_id=%s AND deprecated_at IS NULL
                  AND metadata ? 'vocabulary_revision_id'
                  AND NOT (stable_concept_id = ANY(%s::text[]))""",
                (project_id, stable_ids),
            )
            cursor.execute(
                f"UPDATE {self.repository.schema}.project_vocabulary_revisions SET state='deprecated' WHERE project_id=%s AND state='published'",
                (project_id,),
            )
            cursor.execute(
                f"UPDATE {self.repository.schema}.project_vocabulary_revisions SET state='published', published_at=now() WHERE id=%s RETURNING *",
                (vocabulary_id,),
            )
            result = cursor.fetchone()
            connection.commit()
            return result

    def tags(self, *, project_id: str, observation_id: str) -> list[dict[str, Any]]:
        with self.repository.connect() as connection, connection.cursor() as cursor:
            return self._tags_in_cursor(
                cursor, project_id=project_id, observation_id=observation_id,
            )

    def _tags_in_cursor(
        self, cursor, *, project_id: str, observation_id: str,
    ) -> list[dict[str, Any]]:
        cursor.execute(
            f"""SELECT DISTINCT ON (concept.kind, concept.stable_concept_id)
              assertion.*, coalesce(canonical.id, concept.id) AS concept_id,
              concept.stable_concept_id, concept.kind,
              coalesce(canonical.name, concept.name) AS name,
              coalesce(canonical.display_name, concept.display_name) AS display_name
              FROM {self.repository.schema}.observation_tag_assertions assertion JOIN {self.repository.schema}.vocabulary_concepts concept ON concept.id=assertion.concept_id AND concept.project_id=assertion.project_id
              LEFT JOIN {self.repository.schema}.project_vocabulary_revisions published ON published.project_id=concept.project_id AND published.state='published'
              LEFT JOIN {self.repository.schema}.vocabulary_concepts canonical ON canonical.project_id=concept.project_id AND canonical.vocabulary_revision_id=published.id AND canonical.kind=concept.kind AND canonical.stable_concept_id=concept.stable_concept_id
              WHERE assertion.project_id=%s AND assertion.versioned_observation_id=%s AND assertion.is_current
              ORDER BY concept.kind, concept.stable_concept_id, assertion.created_at DESC, assertion.id DESC""",
            (project_id, observation_id),
        )
        return cursor.fetchall()

    @staticmethod
    def _descriptor_key(value: str) -> str:
        decomposed = unicodedata.normalize("NFKD", value).casefold()
        without_marks = "".join(
            character for character in decomposed
            if not unicodedata.combining(character)
        )
        return " ".join(without_marks.split())

    @classmethod
    def _descriptor_aliases(cls, metadata: Mapping[str, Any]) -> set[str]:
        values: list[Any] = []
        for key in ("aliases", "mappings"):
            candidate = metadata.get(key)
            if isinstance(candidate, Mapping):
                values.extend(candidate.values())
            elif isinstance(candidate, Sequence) and not isinstance(candidate, (str, bytes)):
                values.extend(candidate)
            elif candidate is not None:
                values.append(candidate)
        return {
            normalized
            for value in values
            if isinstance(value, str) and (normalized := cls._descriptor_key(value))
        }

    def _descriptor_concepts_in_cursor(
        self, cursor, *, project_id: str, kind: str | None = None,
    ) -> list[dict[str, Any]]:
        kind_clause = "" if kind is None else " AND concept.kind=%s"
        params: list[Any] = [project_id]
        if kind is not None:
            params.append(kind)
        cursor.execute(
            f"""SELECT concept.id, concept.project_id, concept.vocabulary_revision_id,
                       concept.stable_concept_id, concept.kind, concept.name,
                       concept.display_name, concept.selectable,
                       concept.exclusive_within_parent, concept.metadata,
                       revision.state AS source
                FROM {self.repository.schema}.vocabulary_concepts concept
                JOIN {self.repository.schema}.project_vocabulary_revisions revision
                  ON revision.id=concept.vocabulary_revision_id
                 AND revision.project_id=concept.project_id
                WHERE concept.project_id=%s
                  AND revision.state IN ('published','local')
                  AND concept.kind IN ('target_tag','image_tag')
                  AND concept.selectable AND concept.deprecated_at IS NULL
                  {kind_clause}
                ORDER BY concept.kind, coalesce(concept.display_name, concept.name), concept.id""",
            params,
        )
        return cursor.fetchall()

    def descriptor_choices(self, *, project_id: str) -> list[dict[str, Any]]:
        with self.repository.connect() as connection, connection.cursor() as cursor:
            return self._descriptor_concepts_in_cursor(cursor, project_id=project_id)

    def _resolve_descriptor_names(
        self, *, concepts: Sequence[Mapping[str, Any]], names: Sequence[str], kind: str,
    ) -> tuple[list[dict[str, Any]], list[tuple[str, str]]]:
        by_stable_id: dict[str, list[dict[str, Any]]] = {}
        by_name: dict[str, list[dict[str, Any]]] = {}
        for raw in concepts:
            concept = dict(raw)
            by_stable_id.setdefault(str(concept["stable_concept_id"]), []).append(concept)
            keys = {
                self._descriptor_key(str(concept["name"])),
                self._descriptor_key(str(concept.get("display_name") or "")),
                *self._descriptor_aliases(concept.get("metadata") or {}),
            }
            for key in keys - {""}:
                by_name.setdefault(key, []).append(concept)

        resolved: list[dict[str, Any]] = []
        unknown: list[tuple[str, str]] = []
        seen_concepts: set[str] = set()
        for name in names:
            stable_matches = by_stable_id.get(name, [])
            if len(stable_matches) > 1:
                raise VocabularyConflict(
                    f"Descriptor identifier {name!r} is ambiguous in this project."
                )
            if stable_matches:
                matches = stable_matches
                normalized = self._descriptor_key(name)
            else:
                normalized = self._descriptor_key(name)
                matches_by_id = {
                    str(concept["id"]): concept
                    for concept in by_name.get(normalized, [])
                }
                matches = list(matches_by_id.values())
                if len(matches) > 1:
                    raise VocabularyConflict(
                        f"Descriptor {name!r} matches multiple controlled terms; select a specific suggestion."
                    )
            if matches:
                concept = matches[0]
                if str(concept["id"]) not in seen_concepts:
                    resolved.append(concept)
                    seen_concepts.add(str(concept["id"]))
            elif normalized:
                unknown.append((name, normalized))
            else:
                raise ValueError("Descriptor names cannot be empty.")
        return resolved, unknown

    def add_descriptors(
        self,
        *,
        project_id: str,
        observation_id: str,
        kind: str,
        names: Sequence[str],
        actor_user_id: str | None,
        actor_username: str,
        expected_current_ids: Sequence[str] | None = None,
    ) -> dict[str, list[dict[str, Any]]]:
        if kind not in {"target_tag", "image_tag"}:
            raise ValueError("Descriptor kind must be target_tag or image_tag.")
        if not 1 <= len(names) <= 100:
            raise ValueError("Provide between 1 and 100 descriptor names.")
        prepared: list[str] = []
        seen_names: set[str] = set()
        for raw_name in names:
            name = str(raw_name).strip()
            if not name or len(name) > 200:
                raise ValueError("Descriptor names must contain 1 to 200 characters.")
            key = self._descriptor_key(name)
            if not key:
                raise ValueError("Descriptor names cannot be empty.")
            # Stable concept identifiers are exact and case-sensitive. Keep
            # distinct inputs here; folded duplicates converge during term
            # resolution/creation without collapsing two explicit identities.
            if name not in seen_names:
                prepared.append(name)
                seen_names.add(name)

        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"SELECT id FROM {self.repository.schema}.versioned_refined_rois rois WHERE id=%s AND project_id=%s AND {visible_observation_sql(self.repository.schema)} FOR NO KEY UPDATE",
                (observation_id, project_id),
            )
            if cursor.fetchone() is None:
                raise KeyError(observation_id)
            cursor.execute(
                f"SELECT id FROM {self.repository.schema}.observation_tag_assertions WHERE project_id=%s AND versioned_observation_id=%s AND is_current FOR UPDATE",
                (project_id, observation_id),
            )
            current_ids = {str(row["id"]) for row in cursor.fetchall()}
            if expected_current_ids is not None and current_ids != {
                str(item) for item in expected_current_ids
            }:
                raise VocabularyConflict("The current observation tags changed.")

            concepts = self._descriptor_concepts_in_cursor(
                cursor, project_id=project_id, kind=kind,
            )
            resolved, unknown = self._resolve_descriptor_names(
                concepts=concepts, names=prepared, kind=kind,
            )
            if unknown:
                # Only term-bank creation takes the project lock. Assigning an
                # already-known controlled term remains scoped to the ROI lock.
                cursor.execute(
                    f"SELECT id FROM {self.repository.schema}.projects WHERE id=%s FOR UPDATE",
                    (project_id,),
                )
                if cursor.fetchone() is None:
                    raise KeyError(project_id)
                concepts = self._descriptor_concepts_in_cursor(
                    cursor, project_id=project_id, kind=kind,
                )
                resolved, unknown = self._resolve_descriptor_names(
                    concepts=concepts, names=prepared, kind=kind,
                )
                if unknown:
                    cursor.execute(
                        f"SELECT id FROM {self.repository.schema}.project_vocabulary_revisions WHERE project_id=%s AND state='local'",
                        (project_id,),
                    )
                    local = cursor.fetchone()
                    if local is None:
                        cursor.execute(
                            f"SELECT coalesce(max(revision),0)+1 AS revision FROM {self.repository.schema}.project_vocabulary_revisions WHERE project_id=%s",
                            (project_id,),
                        )
                        revision = cursor.fetchone()["revision"]
                        cursor.execute(
                            f"""INSERT INTO {self.repository.schema}.project_vocabulary_revisions
                                (project_id,source_key,name,state,revision,manifest,
                                 created_by_user_id,created_by_username)
                                VALUES (%s,'project-local-descriptors','Project descriptors',
                                        'local',%s,%s::jsonb,%s,%s) RETURNING id""",
                            (
                                project_id,
                                revision,
                                json.dumps({"schema": "pelagia.project-local-descriptors.v1"}),
                                actor_user_id,
                                actor_username,
                            ),
                        )
                        local = cursor.fetchone()
                    for display_name, normalized in unknown:
                        stable_id = f"local:{kind}:{hashlib.sha256(normalized.encode('utf-8')).hexdigest()}"
                        cursor.execute(
                            f"""INSERT INTO {self.repository.schema}.vocabulary_concepts
                                (project_id,vocabulary_revision_id,stable_concept_id,kind,
                                 name,display_name,normalized_name,metadata)
                                VALUES (%s,%s,%s,%s,%s,%s,%s,%s::jsonb)
                                ON CONFLICT (vocabulary_revision_id,kind,normalized_name)
                                  WHERE normalized_name IS NOT NULL DO NOTHING""",
                            (
                                project_id,
                                local["id"],
                                stable_id,
                                kind,
                                display_name,
                                display_name,
                                normalized,
                                json.dumps({
                                    "source": "project_local_descriptor",
                                    "normalized_name": normalized,
                                }),
                            ),
                        )
                    concepts = self._descriptor_concepts_in_cursor(
                        cursor, project_id=project_id, kind=kind,
                    )
                    resolved, remaining = self._resolve_descriptor_names(
                        concepts=concepts, names=prepared, kind=kind,
                    )
                    if remaining:
                        raise VocabularyConflict("Descriptor terms could not be resolved atomically.")

            self.apply_tags_in_cursor(
                cursor,
                project_id=project_id,
                observation_id=observation_id,
                concept_ids=[str(concept["id"]) for concept in resolved],
                action="add",
                actor_user_id=actor_user_id,
                actor_username=actor_username,
                expected_current_ids=expected_current_ids,
            )
            result = {
                "tags": self._tags_in_cursor(
                    cursor, project_id=project_id, observation_id=observation_id,
                ),
                "concepts": self._descriptor_concepts_in_cursor(
                    cursor, project_id=project_id,
                ),
            }
            connection.commit()
            return result

    def apply_tags(
        self,
        *,
        project_id: str,
        observation_id: str,
        concept_ids: Sequence[str],
        action: str,
        actor_user_id: str | None,
        actor_username: str,
        operation_id: str | None = None,
        expected_current_ids: Sequence[str] | None = None,
    ) -> tuple[int, list[str]]:
        if action not in {"add", "remove"}:
            raise ValueError("tag action must be add or remove.")
        ids = list(dict.fromkeys(map(str, concept_ids)))
        if not ids:
            return 0, []
        with self.repository.connect() as connection, connection.cursor() as cursor:
            cursor.execute(
                f"SELECT id FROM {self.repository.schema}.versioned_refined_rois rois WHERE id=%s AND project_id=%s AND {visible_observation_sql(self.repository.schema)} FOR NO KEY UPDATE",
                (observation_id, project_id),
            )
            if cursor.fetchone() is None:
                raise KeyError(observation_id)
            cursor.execute(
                f"SELECT id FROM {self.repository.schema}.observation_tag_assertions WHERE project_id=%s AND versioned_observation_id=%s AND is_current FOR UPDATE",
                (project_id, observation_id),
            )
            current_ids = {str(row["id"]) for row in cursor.fetchall()}
            if expected_current_ids is not None and current_ids != {
                str(item) for item in expected_current_ids
            }:
                raise VocabularyConflict("The current observation tags changed.")
            if action == "add":
                cursor.execute(
                    f"""SELECT concept.*
                    FROM {self.repository.schema}.vocabulary_concepts concept
                    JOIN {self.repository.schema}.project_vocabulary_revisions revision
                      ON revision.id=concept.vocabulary_revision_id
                     AND revision.project_id=concept.project_id
                    WHERE concept.project_id=%s AND concept.id = ANY(%s::uuid[])
                      AND concept.selectable AND concept.deprecated_at IS NULL
                      AND revision.state IN ('published','local') FOR SHARE OF concept""",
                    (project_id, ids),
                )
            else:
                # Removal intentionally accepts deprecated concepts so projects can
                # clean up assignments after a vocabulary revision is retired.
                cursor.execute(
                    f"SELECT * FROM {self.repository.schema}.vocabulary_concepts WHERE project_id=%s AND id = ANY(%s::uuid[]) FOR SHARE",
                    (project_id, ids),
                )
            concepts = cursor.fetchall()
            if len(concepts) != len(ids):
                raise KeyError("One or more tag concepts are unavailable.")
            changed = 0
            applied = []
            for concept in concepts:
                cursor.execute(
                    f"""SELECT assertion.id FROM {self.repository.schema}.observation_tag_assertions assertion
                    JOIN {self.repository.schema}.vocabulary_concepts current_concept
                      ON current_concept.id=assertion.concept_id
                     AND current_concept.project_id=assertion.project_id
                    WHERE assertion.project_id=%s AND assertion.versioned_observation_id=%s
                      AND assertion.is_current AND current_concept.kind=%s
                      AND current_concept.stable_concept_id=%s FOR UPDATE OF assertion""",
                    (
                        project_id,
                        observation_id,
                        concept["kind"],
                        concept["stable_concept_id"],
                    ),
                )
                current = cursor.fetchone()
                if action == "add" and current is None:
                    if (
                        concept["exclusive_within_parent"]
                        and concept["parent_concept_id"]
                    ):
                        cursor.execute(
                            f"""SELECT stable_concept_id, kind FROM {self.repository.schema}.vocabulary_concepts
                            WHERE id=%s AND project_id=%s""",
                            (concept["parent_concept_id"], project_id),
                        )
                        parent = cursor.fetchone()
                        cursor.execute(
                            f"""UPDATE {self.repository.schema}.observation_tag_assertions assertion
                            SET is_current=false
                            FROM {self.repository.schema}.vocabulary_concepts sibling,
                                 {self.repository.schema}.vocabulary_concepts sibling_parent
                            WHERE assertion.project_id=%s
                              AND assertion.versioned_observation_id=%s
                              AND assertion.is_current
                              AND sibling.id=assertion.concept_id
                              AND sibling.project_id=assertion.project_id
                              AND sibling_parent.id=sibling.parent_concept_id
                              AND sibling_parent.project_id=sibling.project_id
                              AND sibling_parent.kind=%s
                              AND sibling_parent.stable_concept_id=%s""",
                            (
                                project_id,
                                observation_id,
                                parent["kind"],
                                parent["stable_concept_id"],
                            ),
                        )
                    cursor.execute(
                        f"INSERT INTO {self.repository.schema}.observation_tag_assertions (project_id, versioned_observation_id, concept_id, actor_user_id, actor_username, operation_id) VALUES (%s,%s,%s,%s,%s,%s)",
                        (
                            project_id,
                            observation_id,
                            concept["id"],
                            actor_user_id,
                            actor_username,
                            operation_id,
                        ),
                    )
                    changed += 1
                    applied.append(str(concept["id"]))
                elif action == "remove" and current is not None:
                    cursor.execute(
                        f"UPDATE {self.repository.schema}.observation_tag_assertions SET is_current=false WHERE id=%s",
                        (current["id"],),
                    )
                    changed += 1
                    applied.append(str(concept["id"]))
            connection.commit()
            return changed, applied

    def apply_tags_in_cursor(self, cursor, **kwargs) -> tuple[int, list[str]]:
        """Transactional variant used by durable selection operations."""
        project_id = kwargs["project_id"]
        observation_id = kwargs["observation_id"]
        action = kwargs["action"]
        ids = list(dict.fromkeys(map(str, kwargs["concept_ids"])))
        if action not in {"add", "remove"}:
            raise ValueError("tag action must be add or remove.")
        cursor.execute(
            f"SELECT id FROM {self.repository.schema}.versioned_refined_rois rois WHERE id=%s AND project_id=%s AND {visible_observation_sql(self.repository.schema)} FOR NO KEY UPDATE",
            (observation_id, project_id),
        )
        if cursor.fetchone() is None:
            raise KeyError(observation_id)
        cursor.execute(
            f"SELECT id FROM {self.repository.schema}.observation_tag_assertions WHERE project_id=%s AND versioned_observation_id=%s AND is_current FOR UPDATE",
            (project_id, observation_id),
        )
        current_ids = {str(row["id"]) for row in cursor.fetchall()}
        expected = kwargs.get("expected_current_ids")
        if expected is not None and current_ids != {str(item) for item in expected}:
            raise VocabularyConflict("The current observation tags changed.")
        if action == "add":
            cursor.execute(
                f"""SELECT concept.* FROM {self.repository.schema}.vocabulary_concepts concept JOIN {self.repository.schema}.project_vocabulary_revisions revision ON revision.id=concept.vocabulary_revision_id AND revision.project_id=concept.project_id WHERE concept.project_id=%s AND concept.id=ANY(%s::uuid[]) AND concept.selectable AND concept.deprecated_at IS NULL AND revision.state IN ('published','local') FOR SHARE OF concept""",
                (project_id, ids),
            )
        else:
            cursor.execute(
                f"SELECT * FROM {self.repository.schema}.vocabulary_concepts WHERE project_id=%s AND id=ANY(%s::uuid[]) FOR SHARE",
                (project_id, ids),
            )
        concepts = cursor.fetchall()
        if len(concepts) != len(ids):
            raise KeyError("One or more tag concepts are unavailable.")
        changed = 0
        applied = []
        for concept in concepts:
            cursor.execute(
                f"""SELECT assertion.id FROM {self.repository.schema}.observation_tag_assertions assertion JOIN {self.repository.schema}.vocabulary_concepts current_concept ON current_concept.id=assertion.concept_id AND current_concept.project_id=assertion.project_id WHERE assertion.project_id=%s AND assertion.versioned_observation_id=%s AND assertion.is_current AND current_concept.kind=%s AND current_concept.stable_concept_id=%s FOR UPDATE OF assertion""",
                (
                    project_id,
                    observation_id,
                    concept["kind"],
                    concept["stable_concept_id"],
                ),
            )
            current = cursor.fetchone()
            if action == "add" and current is None:
                if concept["exclusive_within_parent"] and concept["parent_concept_id"]:
                    cursor.execute(
                        f"SELECT stable_concept_id,kind FROM {self.repository.schema}.vocabulary_concepts WHERE id=%s AND project_id=%s",
                        (concept["parent_concept_id"], project_id),
                    )
                    parent = cursor.fetchone()
                    cursor.execute(
                        f"""UPDATE {self.repository.schema}.observation_tag_assertions assertion SET is_current=false FROM {self.repository.schema}.vocabulary_concepts sibling,{self.repository.schema}.vocabulary_concepts sibling_parent WHERE assertion.project_id=%s AND assertion.versioned_observation_id=%s AND assertion.is_current AND sibling.id=assertion.concept_id AND sibling.project_id=assertion.project_id AND sibling_parent.id=sibling.parent_concept_id AND sibling_parent.project_id=sibling.project_id AND sibling_parent.kind=%s AND sibling_parent.stable_concept_id=%s""",
                        (
                            project_id,
                            observation_id,
                            parent["kind"],
                            parent["stable_concept_id"],
                        ),
                    )
                cursor.execute(
                    f"INSERT INTO {self.repository.schema}.observation_tag_assertions (project_id,versioned_observation_id,concept_id,actor_user_id,actor_username,operation_id) VALUES (%s,%s,%s,%s,%s,%s)",
                    (
                        project_id,
                        observation_id,
                        concept["id"],
                        kwargs.get("actor_user_id"),
                        kwargs["actor_username"],
                        kwargs.get("operation_id"),
                    ),
                )
                changed += 1
                applied.append(str(concept["id"]))
            elif action == "remove" and current is not None:
                cursor.execute(
                    f"UPDATE {self.repository.schema}.observation_tag_assertions SET is_current=false WHERE id=%s",
                    (current["id"],),
                )
                changed += 1
                applied.append(str(concept["id"]))
        return changed, applied
