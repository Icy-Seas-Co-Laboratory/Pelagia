"""Durability and fencing regressions for generalized recipe products."""

from __future__ import annotations

import json
from uuid import uuid4, uuid5

import psycopg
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


def test_worker_checkpoint_metadata_does_not_hydrate_products(postgres_repo, monkeypatch):
    project_id, _asset_id, claimed, binding = _claimed_frame_job(postgres_repo)
    repository = ProcessingRecipeProductRepository(postgres_repo)

    def fail_if_hydrated(*args, **kwargs):
        pytest.fail("Metadata-only checkpoint reads must not hydrate product descriptors.")

    with monkeypatch.context() as patch:
        patch.setattr(ProcessingRecipeProductRepository, "_hydrate", fail_if_hydrated)
        created = _publish(postgres_repo, project_id, claimed, binding, include_products=False)
        replay = _publish(postgres_repo, project_id, claimed, binding, include_products=False)
        resumed = repository.get_for_job_unit(
            claimed["id"], f"frame:{binding['frame_id']}", project_id=project_id, include_products=False,
        )
        assert created == replay == resumed
        assert created["product_count"] == 1

    assert len(repository.get(created["id"], project_id=project_id)["products"]) == 1


def test_roi_mask_is_owned_by_image_row_without_changing_read_contract(postgres_repo):
    project_id, _asset_id, claimed, binding = _claimed_frame_job(postgres_repo)
    metadata = {"roi_index": 4, "bbox": [10, 20, 4, 4], "operation_key": "refine.v1"}
    image = _product(
        product_key="refined/4/image", payload_ref="staged/refined-image", sha256="b" * 64,
    )
    image["role"] = "refined_roi_image"
    image["metadata"] = metadata
    mask = _product(
        product_key="refined/4/mask", payload_ref="staged/refined-mask", sha256="c" * 64,
    )
    mask["role"] = "refined_roi_mask"
    mask["metadata"] = metadata

    saved = _publish(postgres_repo, project_id, claimed, binding, products=[image, mask])
    assert saved["product_count"] == 2
    assert [item["metadata"] for item in saved["products"]] == [metadata, metadata]
    logical_image, logical_mask = saved["products"]
    assert logical_image["id"] == uuid5(saved["id"], image["product_key"])
    assert logical_mask["id"] == uuid5(saved["id"], mask["product_key"])

    with postgres_repo.connect() as connection, connection.cursor() as cursor:
        cursor.execute(
            f"""SELECT id, mask_id, metadata, image_descriptor, mask_descriptor
                FROM {postgres_repo.schema}.processing_recipe_roi_products
                WHERE checkpoint_id = %s""",
            (saved["id"],),
        )
        [row] = cursor.fetchall()
        assert row == {
            "id": logical_image["id"],
            "mask_id": logical_mask["id"],
            "metadata": metadata,
            "image_descriptor": image["descriptor"],
            "mask_descriptor": mask["descriptor"],
        }
        for table in ("processing_recipe_products", "processing_recipe_product_pairs"):
            cursor.execute(
                f"SELECT count(*) AS count FROM {postgres_repo.schema}.{table} WHERE checkpoint_id = %s",
                (saved["id"],),
            )
            assert cursor.fetchone()["count"] == 0

    repository = ProcessingRecipeProductRepository(postgres_repo)
    assert repository.get_product(saved["id"], mask["product_key"], project_id=project_id) == logical_mask
    assert repository.get_product(saved["id"], mask["product_key"], project_id=uuid4()) is None
    assert repository.list_products(
        saved["id"], project_id=project_id, after_key=image["product_key"], limit=1,
    ) == [logical_mask]
    assert repository.list_products(
        saved["id"], project_id=project_id, role=mask["role"],
    ) == [logical_mask]
    assert postgres_repo.count_frame_payload_references(mask["descriptor"]["payload_ref"]) == 1
    with postgres_repo.connect() as connection, pytest.raises(psycopg.errors.RaiseException, match="immutable"):
        connection.execute(
            f"DELETE FROM {postgres_repo.schema}.processing_recipe_roi_products WHERE id = %s",
            (row["id"],),
        )

    replay = _publish(postgres_repo, project_id, claimed, binding, products=[image, mask])
    assert replay["publication_fingerprint"] == saved["publication_fingerprint"]
    assert replay["products"] == saved["products"]
    summary = _publish(postgres_repo, project_id, claimed, binding, products=[image, mask], include_products=False)
    assert summary["product_count"] == 2


def test_new_recipe_mask_requires_owning_image_and_shared_metadata(postgres_repo):
    project_id, _asset_id, claimed, binding = _claimed_frame_job(postgres_repo)
    image = {**_product(product_key="candidate/1/image"), "role": "candidate_roi_image"}
    mask = {**_product(product_key="candidate/1/mask"), "role": "candidate_roi_mask", "metadata": {}}

    with pytest.raises(ValueError, match="requires an owning image"):
        _publish(postgres_repo, project_id, claimed, binding, products=[mask])
    with pytest.raises(ValueError, match="shared metadata"):
        _publish(postgres_repo, project_id, claimed, binding, products=[image, mask])

    repository = ProcessingRecipeProductRepository(postgres_repo)
    assert repository.get_for_job_unit(
        claimed["id"], f"frame:{binding['frame_id']}", project_id=project_id,
    ) is None


def test_candidate_metadata_is_factored_and_round_trips_exactly(postgres_repo):
    project_id, _asset_id, claimed, binding = _claimed_frame_job(postgres_repo)
    results = {
        "counts": {"recorded_detection_count": 2, "refined_detection_count": 1},
        "settings": {"segmentation": {"padding": 50, "mask_augmentation_layers": [{"enabled": False}]}},
    }
    products = []
    for index in (1, 2):
        bbox = [index, 2, 3, 4]
        crop = [0, 0, 10, 10]
        metadata = {
            "frame_id": binding["frame_id"], "roi_index": index,
            "bbox": bbox, "crop_bbox": crop, "measurements": {"area": index + 2},
            "record_metadata": {
                "object_bbox": bbox,
                "roi_bbox": crop,
                "parent_frame_id": binding["frame_id"],
                "padding": 50,
                "mask_augmentation_layers": [{"enabled": False}],
                "stage_counts": {"recorded_detection_count": 2},
                "candidate_generation_threshold": 80.0,
                "component_label": index + 10,
            },
        }
        for plane in ("image", "mask"):
            products.append({
                **_product(product_key=f"candidate/{index}/{plane}"),
                "role": f"candidate_roi_{plane}",
                "metadata": metadata,
            })
    saved = _publish(postgres_repo, project_id, claimed, binding, products=products, result_metadata=results)
    assert saved["result_metadata"]["candidate_metadata_context"] == {"candidate_generation_threshold": 80.0}
    assert [p["metadata"] for p in saved["products"]] == [p["metadata"] for p in products]
    with postgres_repo.connect() as connection:
        rows = connection.execute(
            f"""SELECT metadata FROM {postgres_repo.schema}.processing_recipe_roi_products
                WHERE checkpoint_id=%s ORDER BY roi_key""", (saved["id"],),
        ).fetchall()
    assert [r["metadata"]["record_metadata"] for r in rows] == [
        {"component_label": 11}, {"component_label": 12},
    ]
    assert all("frame_id" not in r["metadata"] and "roi_index" not in r["metadata"] for r in rows)
    replay = _publish(postgres_repo, project_id, claimed, binding, products=products, result_metadata=results)
    assert replay == saved


def test_historical_candidate_metadata_compaction_preserves_logical_rows(postgres_repo):
    project_id, _asset_id, claimed, binding = _claimed_frame_job(postgres_repo)
    saved = _publish(postgres_repo, project_id, claimed, binding, products=[])
    schema = postgres_repo.schema
    pair_id = uuid4()
    metadata = {
        "frame_id": binding["frame_id"], "roi_index": 8,
        "bbox": [1, 2, 3, 4], "crop_bbox": [0, 0, 10, 10],
        "record_metadata": {"object_bbox": [1, 2, 3, 4], "roi_bbox": [0, 0, 10, 10], "padding": 50},
    }
    with postgres_repo.connect() as connection:
        connection.execute(
            f"""INSERT INTO {schema}.processing_recipe_product_pairs
                (id, project_id, checkpoint_id, pair_key, metadata)
                VALUES (%s,%s,%s,'candidate/8',%s::jsonb)""",
            (pair_id, project_id, saved["id"], json.dumps(metadata)),
        )
        for plane in ("image", "mask"):
            connection.execute(
                f"""INSERT INTO {schema}.processing_recipe_products
                    (id, project_id, checkpoint_id, product_key, role, descriptor, pair_id)
                    VALUES (%s,%s,%s,%s,%s,'{{}}',%s)""",
                (uuid4(), project_id, saved["id"], f"candidate/8/{plane}", f"candidate_roi_{plane}", pair_id),
            )
        connection.commit()
    repository = ProcessingRecipeProductRepository(postgres_repo)
    before = repository.list_products(saved["id"], project_id=project_id)
    assert repository.compact_candidate_pair_metadata(project_id=uuid4())["compacted"] == 0
    compacted = repository.compact_candidate_pair_metadata(project_id=project_id, batch_size=1)
    assert compacted["compacted"] == 1
    assert compacted["next_key"] == str(pair_id)
    assert repository.list_products(saved["id"], project_id=project_id) == before
    assert repository.compact_candidate_pair_metadata(project_id=project_id, after=pair_id)["scanned"] == 0
    assert repository.compact_candidate_pair_metadata(project_id=project_id)["compacted"] == 0


def test_pair_metadata_backfill_is_bounded_and_read_compatible(postgres_repo):
    project_id, _asset_id, claimed, binding = _claimed_frame_job(postgres_repo)
    checkpoint = _publish(postgres_repo, project_id, claimed, binding, products=[])
    metadata = {"roi_index": 8, "bbox": [1, 2, 3, 4]}
    with postgres_repo.connect() as connection, connection.cursor() as cursor:
        for product_key in ("refined/8/image", "refined/8/mask"):
            cursor.execute(
                f"""INSERT INTO {postgres_repo.schema}.processing_recipe_products
                    (id, project_id, checkpoint_id, product_key, role, descriptor, metadata)
                VALUES (%s, %s, %s, %s, %s, '{{}}'::jsonb, %s::jsonb)""",
                (
                    uuid4(), project_id, checkpoint["id"], product_key,
                    "legacy_roi_product", json.dumps(metadata),
                ),
            )
        connection.commit()

    repository = ProcessingRecipeProductRepository(postgres_repo)
    assert repository.normalize_pair_metadata(
        batch_size=1, project_id=project_id, checkpoint_start=checkpoint["id"],
        checkpoint_stop=checkpoint["id"],
    )["pairs"] == 0
    assert repository.normalize_pair_metadata(
        batch_size=1, project_id=project_id, checkpoint_start=checkpoint["id"],
        after=(checkpoint["id"], "refined/8/image"),
    )["pairs"] == 0
    assert repository.normalize_pair_metadata(
        batch_size=1, project_id=project_id, checkpoint_start=checkpoint["id"],
    ) == {
        "pairs": 1, "products": 2, "has_more": True,
        "next_key": (str(checkpoint["id"]), "refined/8/image"),
    }
    restored = repository.get_product(
        checkpoint["id"], "refined/8/image", project_id=project_id,
    )
    assert restored is not None
    assert restored["metadata"] == metadata
    with postgres_repo.connect() as connection:
        raw = connection.execute(
            f"""SELECT metadata, pair_id FROM {postgres_repo.schema}.processing_recipe_products
                WHERE id = %s""", (restored["id"],),
        ).fetchone()
    assert raw["metadata"] == {}
    assert raw["pair_id"] is not None
    assert repository.normalize_pair_metadata(batch_size=1) == {
        "pairs": 0, "products": 0, "has_more": False,
    }


def test_product_indexes_are_built_concurrently_and_report_ready(postgres_repo):
    result = ProcessingRecipeProductRepository(postgres_repo).consolidate_indexes_concurrently()

    assert result == {
        "scoped_unique_index": "ready", "pair_index": "ready", "legacy_dropped": False,
    }
    with postgres_repo.connect() as connection:
        rows = connection.execute(
            """SELECT relation.relname, index_row.indisvalid, index_row.indisready
               FROM pg_index index_row
               JOIN pg_class relation ON relation.oid = index_row.indexrelid
               JOIN pg_namespace namespace ON namespace.oid = relation.relnamespace
               WHERE namespace.nspname = %s
                 AND relation.relname = ANY(%s::text[])""",
            (postgres_repo.schema, [
                "idx_processing_recipe_products_project_checkpoint_key_unique",
                "idx_processing_recipe_products_pair",
            ]),
        ).fetchall()
    assert {row["relname"]: (row["indisvalid"], row["indisready"]) for row in rows} == {
        "idx_processing_recipe_products_project_checkpoint_key_unique": (True, True),
        "idx_processing_recipe_products_pair": (True, True),
    }


    result = ProcessingRecipeProductRepository(postgres_repo).consolidate_indexes_concurrently(
        drop_legacy_indexes=True,
    )
    assert result["legacy_dropped"] is True
    with postgres_repo.connect() as connection:
        row = connection.execute(
            "SELECT to_regclass(%s) AS old_unique, to_regclass(%s) AS old_lookup",
            (
                f"{postgres_repo.schema}.processing_recipe_products_checkpoint_id_product_key_key",
                f"{postgres_repo.schema}.idx_processing_recipe_products_project_checkpoint",
            ),
        ).fetchone()
    assert row == {"old_unique": None, "old_lookup": None}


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
