"""Durability and fencing regressions for generalized recipe products."""

from __future__ import annotations

from uuid import uuid4

import pytest

from Pelagia.domain import PipelineStage
from Pelagia.storage.postgres import RefinementPublicationLeaseLost
from Pelagia.storage.processing_recipe_products import (
    ProcessingRecipeConflict,
    ProcessingRecipeProductRepository,
)
from test_incremental_processing_submissions import _project_with_frames
from test_postgres import postgres_repo  # noqa: F401 -- shared isolated PostgreSQL fixture


def _claimed_frame_job(repository, *, worker_id="recipe-product-test"):
    project_id, asset_id = _project_with_frames(repository, count=1)
    [frame] = repository.list_frames(asset_id)
    job = repository.create_job(
        PipelineStage.SEGMENT,
        project_id=project_id,
        run_id=str(frame["run_id"]),
        asset_id=asset_id,
        payload={"frame_id": str(frame["id"])},
    )
    [claimed] = repository.claim_jobs(
        worker_id, stages=[PipelineStage.SEGMENT], limit=1,
    )
    assert claimed["id"] == job["id"]
    binding = {
        "frame_id": str(frame["id"]),
        "asset_id": asset_id,
        "run_id": str(frame["run_id"]),
        "payload_ref": frame["payload_ref"],
        "encoding": frame["payload_encoding"],
        "format": frame["payload_format"],
        "dtype": frame["payload_dtype"],
        "shape": list(frame["payload_shape"]),
        "source_metadata": dict(frame["metadata"] or {}),
    }
    return project_id, asset_id, claimed, binding


def _product(*, product_key="preprocessed", payload_ref="staged/preview", sha256="a" * 64):
    return {
        "product_key": product_key,
        "role": "preprocessed_frame",
        "descriptor": {
            "payload_ref": payload_ref,
            "encoding": "jpg",
            "format": "jpg",
            "dtype": "|u1",
            "shape": [4, 4],
            "byte_count": 16,
            "sha256": sha256,
            "quality": 95,
            "payload_byte_count": 12,
        },
        "metadata": {"operation_key": "preprocess.v1"},
    }


def _publish(repository, project_id, claimed, binding, **overrides):
    arguments = {
        "project_id": project_id,
        "job_id": claimed["id"],
        "worker_id": claimed["worker_id"],
        "lease_token": claimed["lease_token"],
        "unit_key": f"frame:{binding['frame_id']}",
        "recipe_hash": "b" * 64,
        "input_binding": binding,
        "storage_policy": {
            "project_id": project_id,
            "frame_encoding": "jpg", "frame_quality": 95, "mask_encoding": "zstd",
        },
        "products": [_product()],
        "result_metadata": {"candidate_count": 2},
    }
    arguments.update(overrides)
    return ProcessingRecipeProductRepository(repository).publish(**arguments)


def test_publish_registers_complete_unit_and_exact_replay_is_idempotent(postgres_repo):
    project_id, _asset_id, claimed, binding = _claimed_frame_job(postgres_repo)

    first = _publish(postgres_repo, project_id, claimed, binding)
    replay = _publish(postgres_repo, project_id, claimed, binding)

    assert replay["id"] == first["id"]
    assert replay["publication_fingerprint"] == first["publication_fingerprint"]
    assert replay["product_count"] == 1
    assert len(replay["products"]) == 1
    assert replay["products"][0]["id"] == first["products"][0]["id"]
    assert replay["products"][0]["descriptor"]["sha256"] == "a" * 64
    stored = ProcessingRecipeProductRepository(postgres_repo).get_for_job_unit(
        claimed["id"], f"frame:{binding['frame_id']}", project_id=project_id,
    )
    assert stored["id"] == first["id"]


def test_publish_batches_product_inserts_by_bounded_chunk(postgres_repo, monkeypatch):
    project_id, _asset_id, claimed, binding = _claimed_frame_job(postgres_repo)
    executed: list[str] = []
    original_connect = postgres_repo.connect

    class CountingCursor:
        def __init__(self, cursor):
            self.cursor = cursor

        def __enter__(self):
            self.cursor.__enter__()
            return self

        def __exit__(self, *args):
            return self.cursor.__exit__(*args)

        def execute(self, query, *args, **kwargs):
            executed.append(str(query))
            return self.cursor.execute(query, *args, **kwargs)

        def __getattr__(self, name):
            return getattr(self.cursor, name)

    class CountingConnection:
        def __init__(self, manager):
            self.manager = manager
            self.connection = None

        def __enter__(self):
            self.connection = self.manager.__enter__()
            return self

        def __exit__(self, *args):
            return self.manager.__exit__(*args)

        def cursor(self, *args, **kwargs):
            return CountingCursor(self.connection.cursor(*args, **kwargs))

        def __getattr__(self, name):
            return getattr(self.connection, name)

    monkeypatch.setattr(
        postgres_repo, "connect", lambda: CountingConnection(original_connect())
    )
    products = [
        _product(
            product_key=f"product/{index:04d}",
            payload_ref=f"staged/product/{index:04d}",
            sha256=f"{index:064x}",
        )
        for index in range(513)
    ]
    saved = _publish(
        postgres_repo, project_id, claimed, binding, products=products,
    )

    product_inserts = [
        query for query in executed
        if f"INSERT INTO {postgres_repo.schema}.processing_recipe_products" in query
    ]
    assert len(product_inserts) == 3
    assert saved["product_count"] == len(saved["products"]) == 513
    assert saved["products"][0]["product_key"] == "product/0000"
    assert saved["products"][-1]["product_key"] == "product/0512"


def test_zero_product_unit_is_a_durable_completed_checkpoint(postgres_repo):
    project_id, _asset_id, claimed, binding = _claimed_frame_job(postgres_repo)

    checkpoint = _publish(
        postgres_repo,
        project_id,
        claimed,
        binding,
        products=[],
        result_metadata={"candidate_count": 0},
    )

    assert checkpoint["product_count"] == 0
    assert checkpoint["products"] == []
    assert checkpoint["completed_at"] is not None


@pytest.mark.parametrize(
    ("field", "replacement"),
    [
        ("storage_policy", {"frame_encoding": "png", "mask_encoding": "zstd"}),
        ("recipe_hash", "c" * 64),
        ("products", [_product(payload_ref="staged/different", sha256="d" * 64)]),
        ("result_metadata", {"candidate_count": 3}),
    ],
)
def test_replay_with_changed_scientific_content_conflicts_without_overwrite(
    postgres_repo, field, replacement,
):
    project_id, _asset_id, claimed, binding = _claimed_frame_job(postgres_repo)
    original = _publish(postgres_repo, project_id, claimed, binding)
    if field == "storage_policy":
        replacement = {"project_id": project_id, **replacement}

    with pytest.raises(ProcessingRecipeConflict):
        _publish(
            postgres_repo, project_id, claimed, binding, **{field: replacement},
        )

    stored = ProcessingRecipeProductRepository(postgres_repo).get(
        original["id"], project_id=project_id,
    )
    assert stored["publication_fingerprint"] == original["publication_fingerprint"]
    assert stored["products"][0]["descriptor"]["payload_ref"] == "staged/preview"


def test_stale_lease_cannot_register_even_already_staged_products(postgres_repo):
    project_id, _asset_id, claimed, binding = _claimed_frame_job(postgres_repo)

    with pytest.raises(RefinementPublicationLeaseLost):
        _publish(
            postgres_repo, project_id, claimed, binding, lease_token=uuid4(),
        )

    with postgres_repo.connect() as connection:
        count = connection.execute(
            f"SELECT count(*) AS total FROM {postgres_repo.schema}.processing_recipe_checkpoints "
            "WHERE project_id = %s AND job_id = %s",
            (project_id, claimed["id"]),
        ).fetchone()["total"]
    assert count == 0


def test_frozen_frame_payload_identity_is_checked_before_publication(postgres_repo):
    project_id, _asset_id, claimed, binding = _claimed_frame_job(postgres_repo)
    binding = {**binding, "payload_ref": "not-the-registered-source"}

    with pytest.raises(ProcessingRecipeConflict, match="payload_ref"):
        _publish(postgres_repo, project_id, claimed, binding)


def test_changed_source_metadata_is_rejected(postgres_repo):
    project_id, _asset_id, claimed, binding = _claimed_frame_job(postgres_repo)
    with postgres_repo.connect() as connection:
        connection.execute(
            f"UPDATE {postgres_repo.schema}.frames SET metadata = %s::jsonb WHERE id = %s",
            ('{"calibration_revision":"changed"}', binding["frame_id"]),
        )
        connection.commit()

    with pytest.raises(ProcessingRecipeConflict, match="metadata"):
        _publish(postgres_repo, project_id, claimed, binding)


def test_cancelled_claim_cannot_publish(postgres_repo):
    project_id, _asset_id, claimed, binding = _claimed_frame_job(postgres_repo)
    cancelled = postgres_repo.cancel_jobs(
        project_id=project_id,
        job_ids=[str(claimed["id"])],
        reason="operator cancelled",
    )
    assert cancelled["cancelled_count"] == 1

    with pytest.raises(RefinementPublicationLeaseLost):
        _publish(postgres_repo, project_id, claimed, binding)


def test_checkpoint_reads_are_project_scoped(postgres_repo):
    project_id, _asset_id, claimed, binding = _claimed_frame_job(postgres_repo)
    checkpoint = _publish(postgres_repo, project_id, claimed, binding)
    other_project = postgres_repo.create_project(f"other-{uuid4().hex}")

    repository = ProcessingRecipeProductRepository(postgres_repo)
    assert repository.get(checkpoint["id"], project_id=other_project["id"]) is None
    assert repository.get_for_job_unit(
        claimed["id"], f"frame:{binding['frame_id']}", project_id=other_project["id"],
    ) is None

    with pytest.raises(ValueError, match="unavailable"):
        _publish(postgres_repo, str(other_project["id"]), claimed, binding)


def test_product_descriptor_requires_verified_payload_identity(postgres_repo):
    project_id, _asset_id, claimed, binding = _claimed_frame_job(postgres_repo)
    invalid = _product()
    del invalid["descriptor"]["sha256"]

    with pytest.raises(ValueError, match="missing.*sha256"):
        _publish(postgres_repo, project_id, claimed, binding, products=[invalid])


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("format", "jpeg", "format does not match"),
        ("shape", [0, 4], "positive integers"),
        ("dtype", "|O", "cannot contain objects"),
    ],
)
def test_untrusted_product_descriptor_rejects_unsafe_array_metadata(
    postgres_repo, field, value, message,
):
    project_id, _asset_id, claimed, binding = _claimed_frame_job(postgres_repo)
    invalid = _product()
    invalid["descriptor"][field] = value

    with pytest.raises(ValueError, match=message):
        _publish(postgres_repo, project_id, claimed, binding, products=[invalid])


def test_recipe_checkpoint_payloads_remain_gc_references_after_live_frame_moves(
    postgres_repo,
):
    project_id, _asset_id, claimed, binding = _claimed_frame_job(postgres_repo)
    source_ref = binding["payload_ref"]
    product_ref = "immutable-recipe-product-ref"
    background_ref = "frozen-selected-background-ref"
    future_mask_ref = "frozen-future-mask-ref"
    _publish(
        postgres_repo,
        project_id,
        claimed,
        binding,
        products=[_product(payload_ref=product_ref, sha256="e" * 64)],
        result_metadata={
            "recipe_manifest": {
                "corrections": {
                    "background": {"payload_ref": background_ref},
                    "mask": {"payload_ref": future_mask_ref},
                },
            },
        },
    )

    # Excluding the mutable frame must not hide immutable checkpoint inputs.
    assert postgres_repo.count_frame_payload_references(
        source_ref, exclude_frame_id=binding["frame_id"],
    ) == 1
    assert postgres_repo.count_frame_payload_references(
        product_ref, exclude_frame_id=binding["frame_id"],
    ) == 1
    assert postgres_repo.count_frame_payload_references(background_ref) == 1
    assert postgres_repo.count_frame_payload_references(future_mask_ref) == 1

    with postgres_repo.connect() as connection:
        connection.execute(
            f"""UPDATE {postgres_repo.schema}.frames
            SET kvstore_hash = %s, payload_ref = %s WHERE id = %s""",
            ("replacement-live-hash", "replacement-live-ref", binding["frame_id"]),
        )
        connection.commit()

    assert postgres_repo.count_frame_payload_references(source_ref) == 1
    assert postgres_repo.count_frame_payload_references(product_ref) == 1
    assert postgres_repo.count_frame_payload_references("unreferenced-payload") == 0


def test_recipe_history_protects_its_job_from_bulk_deletion(postgres_repo):
    project_id, _asset_id, claimed, binding = _claimed_frame_job(postgres_repo)
    saved = _publish(postgres_repo, project_id, claimed, binding)

    with pytest.raises(ValueError, match="retained processing recipe history"):
        postgres_repo.delete_jobs(project_id=project_id, job_ids=[str(claimed["id"])])
    assert postgres_repo.get_job(str(claimed["id"]), project_id=project_id) is not None
    assert ProcessingRecipeProductRepository(postgres_repo).get(saved["id"], project_id=project_id) is not None


def test_job_archive_retains_exact_recipe_products_inputs_and_gc_references(postgres_repo):
    from Pelagia.storage.dashboard import DashboardRepository

    project_id, _asset_id, claimed, binding = _claimed_frame_job(postgres_repo)
    saved = _publish(postgres_repo, project_id, claimed, binding)
    products = ProcessingRecipeProductRepository(postgres_repo)
    before = products.get(saved["id"], project_id=project_id)
    postgres_repo.complete_job(
        str(claimed["id"]), result={"frame_count": 1},
        worker_id=claimed["worker_id"], lease_token=claimed["lease_token"],
    )
    dashboard = DashboardRepository(postgres_repo)
    for archived in (True, False):
        dashboard.set_job_archived(
            str(claimed["id"]), project_id=project_id, archived=archived,
            actor_user_id="archive-fixture", actor_username="archive-fixture",
            reason="Operational visibility only",
        )
        assert products.get(saved["id"], project_id=project_id) == before
        assert postgres_repo.count_frame_payload_references(
            binding["payload_ref"], exclude_frame_id=binding["frame_id"],
        ) == 1
        assert postgres_repo.count_frame_payload_references("staged/preview") == 1
