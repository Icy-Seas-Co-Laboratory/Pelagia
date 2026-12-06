"""Immutable model catalogs populate project labels without changing human state."""

from uuid import uuid4

import pytest

from Pelagia.storage.model_labels import register_model_label_catalog
from test_postgres import postgres_repo  # noqa: F401


def _artifact(
    repository, project_id, *, key, fingerprint="a" * 64, task="classification",
):
    with repository.connect() as connection:
        row = connection.execute(
            f"""INSERT INTO {repository.schema}.model_artifacts
            (project_id,artifact_id,artifact_fingerprint,task,contract_version)
            VALUES (%s,%s,%s,%s,'oracle-v2') RETURNING id""",
            (project_id, key, fingerprint, task),
        ).fetchone()
        connection.commit()
    return str(row["id"])


def _register(repository, project_id, artifact_id, labels):
    with repository.connect() as connection:
        try:
            with connection.cursor() as cursor:
                result = register_model_label_catalog(
                    cursor, schema=repository.schema, project_id=str(project_id),
                    model_artifact_id=artifact_id, labels=labels,
                )
            connection.commit()
            return result
        except Exception:
            connection.rollback()
            raise


def test_full_catalog_is_idempotent_reuses_exact_human_label_and_is_project_scoped(postgres_repo):
    project = postgres_repo.create_project(f"model-labels-{uuid4().hex}")["id"]
    other_project = postgres_repo.create_project(f"model-labels-other-{uuid4().hex}")["id"]
    with postgres_repo.connect() as connection:
        human = connection.execute(
            f"""INSERT INTO {postgres_repo.schema}.classification_labels
            (project_id,name,display_name,metadata,deprecated_at)
            VALUES (%s,'Shared','Human display','{{"owner":"human"}}'::jsonb,NOW())
            RETURNING *""",
            (project,),
        ).fetchone()
        connection.commit()

    first_artifact = _artifact(postgres_repo, project, key="classifier-a")
    second_artifact = _artifact(postgres_repo, project, key="classifier-b", fingerprint="b" * 64)
    other_artifact = _artifact(postgres_repo, other_project, key="classifier-a")
    catalog = [
        {"class_index": 0, "label_id": "shared", "name": "Shared",
         "concept_id": "concept-shared", "concept_node_id": "node-shared",
         "concept_relationship": "exact"},
        {"class_index": 1, "label_id": "never-predicted", "name": "Never predicted"},
    ]
    first = _register(postgres_repo, project, first_artifact, catalog)
    repeated = _register(postgres_repo, project, first_artifact, catalog)
    second = _register(postgres_repo, project, second_artifact, [
        {"class_index": 0, "label_id": "shared-b", "name": "Shared"},
    ])
    other = _register(postgres_repo, other_project, other_artifact, catalog)

    assert first["created_label_count"] == 1
    assert repeated["created_label_count"] == 0
    assert repeated["catalog_digest"] == first["catalog_digest"]
    assert second["mappings"][0] == str(human["id"])
    assert other["mappings"][0] != str(human["id"])
    with postgres_repo.connect() as connection:
        labels = connection.execute(
            f"""SELECT name,display_name,metadata,deprecated_at
            FROM {postgres_repo.schema}.classification_labels
            WHERE project_id=%s ORDER BY name""",
            (project,),
        ).fetchall()
        artifact = connection.execute(
            f"SELECT metadata FROM {postgres_repo.schema}.model_artifacts WHERE id=%s",
            (first_artifact,),
        ).fetchone()
        mapping = connection.execute(
            f"SELECT metadata FROM {postgres_repo.schema}.model_class_mappings "
            "WHERE model_artifact_id=%s AND class_index=0",
            (first_artifact,),
        ).fetchone()
    assert [row["name"] for row in labels] == ["Never predicted", "Shared"]
    shared = next(row for row in labels if row["name"] == "Shared")
    assert shared["display_name"] == "Human display"
    assert shared["metadata"] == {"owner": "human"}
    assert shared["deprecated_at"] is not None
    registration = artifact["metadata"]["label_catalog_registration"]
    assert registration["digest"] == first["catalog_digest"]
    assert registration["labels"] == catalog
    assert mapping["metadata"]["sealed_catalog"] == {
        "concept_id": "concept-shared", "concept_node_id": "node-shared",
        "concept_relationship": "exact",
    }


def test_absent_catalog_is_truthful_and_catalog_drift_rolls_back(postgres_repo):
    project = postgres_repo.create_project(f"model-labels-absent-{uuid4().hex}")["id"]
    absent_artifact = _artifact(postgres_repo, project, key="old-server")
    absent = _register(postgres_repo, project, absent_artifact, None)
    assert absent["catalog_digest"] is None and absent["mappings"] == {}

    artifact = _artifact(postgres_repo, project, key="catalog-drift", fingerprint="c" * 64)
    _register(postgres_repo, project, artifact, [
        {"class_index": 0, "label_id": "alpha", "name": "Alpha"},
    ])
    with pytest.raises(ValueError, match="different label catalog"):
        _register(postgres_repo, project, artifact, [
            {"class_index": 0, "label_id": "beta", "name": "Beta"},
        ])
    with postgres_repo.connect() as connection:
        labels = connection.execute(
            f"SELECT name FROM {postgres_repo.schema}.classification_labels "
            "WHERE project_id=%s ORDER BY name",
            (project,),
        ).fetchall()
        mappings = connection.execute(
            f"SELECT oracle_label_name FROM {postgres_repo.schema}.model_class_mappings "
            "WHERE model_artifact_id=%s",
            (artifact,),
        ).fetchall()
        absent_metadata = connection.execute(
            f"SELECT metadata FROM {postgres_repo.schema}.model_artifacts WHERE id=%s",
            (absent_artifact,),
        ).fetchone()["metadata"]
    assert [row["name"] for row in labels] == ["Alpha"]
    assert [row["oracle_label_name"] for row in mappings] == ["Alpha"]
    assert "label_catalog_registration" not in absent_metadata


def test_legacy_mapping_contradiction_is_not_overwritten(postgres_repo):
    project = postgres_repo.create_project(f"model-labels-conflict-{uuid4().hex}")["id"]
    artifact = _artifact(postgres_repo, project, key="legacy-conflict")
    old = postgres_repo.create_curation_label(project_id=str(project), name="Old")
    with postgres_repo.connect() as connection:
        connection.execute(
            f"""INSERT INTO {postgres_repo.schema}.model_class_mappings
            (model_artifact_id,class_index,oracle_label_id,oracle_label_name,project_label_id)
            VALUES (%s,0,'old','Old',%s)""",
            (artifact, old["id"]),
        )
        connection.commit()
    with pytest.raises(ValueError, match="sealed label identifier"):
        _register(postgres_repo, project, artifact, [
            {"class_index": 0, "label_id": "new", "name": "New"},
        ])
    with postgres_repo.connect() as connection:
        labels = connection.execute(
            f"SELECT name FROM {postgres_repo.schema}.classification_labels WHERE project_id=%s",
            (project,),
        ).fetchall()
        mapping = connection.execute(
            f"SELECT * FROM {postgres_repo.schema}.model_class_mappings "
            "WHERE model_artifact_id=%s AND class_index=0",
            (artifact,),
        ).fetchone()
    assert [row["name"] for row in labels] == ["Old"]
    assert mapping["oracle_label_id"] == "old"
    assert mapping["oracle_label_name"] == "Old"


def test_explicit_class_aware_embedding_catalog_registers_but_clusters_do_not(postgres_repo):
    project = postgres_repo.create_project(f"model-labels-embedding-{uuid4().hex}")["id"]
    embedding = _artifact(
        postgres_repo, project, key="class-aware-embedding", task="embedding",
    )
    registered = _register(postgres_repo, project, embedding, [
        {"class_index": 0, "label_id": "class-a", "name": "Class A"},
    ])
    assert registered["label_count"] == 1
    clustering = _artifact(
        postgres_repo, project, key="clusters", fingerprint="d" * 64, task="clustering",
    )
    with pytest.raises(ValueError, match="class-aware embedding"):
        _register(postgres_repo, project, clustering, [
            {"class_index": 0, "label_id": "cluster-0", "name": "Cluster 0"},
        ])
