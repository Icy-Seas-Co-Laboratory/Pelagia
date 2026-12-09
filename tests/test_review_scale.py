"""Opt-in, isolated PostgreSQL scale evidence for the Review browse query.

This is deliberately not part of the ordinary test suite.  It creates a fresh
``postgres_repo`` fixture schema, seeds synthetic derived observations with
server-side ``generate_series``, and drops that schema through the fixture.
It never reads application configuration or a production schema.

Run, for example::

    PELAGIA_RUN_REVIEW_SCALE=1 PELAGIA_REVIEW_SCALE_ROWS=1000000 \\
      PELAGIA_REVIEW_SCALE_OUTPUT=/tmp/review-1m.json \\
      .venv/bin/pytest tests/test_review_scale.py -q -s

For larger runs, estimate fixture relation, PostgreSQL WAL, and temporary file
space on the database host before choosing a row count.
"""

from __future__ import annotations

import json
import os
import platform
import statistics
import subprocess
import time
import tracemalloc
from datetime import datetime, timezone
from math import ceil
from pathlib import Path
from tempfile import gettempdir
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from Pelagia.api.routes.v2 import router
from Pelagia.domain import PipelineStage
from Pelagia.services.context import AppContext
from test_api_v2 import _authorization
from test_postgres import postgres_repo  # noqa: F401 -- managed isolated schema
from test_refinement_generations import _candidate, _worker


_ENABLED = os.getenv("PELAGIA_RUN_REVIEW_SCALE") == "1"
_ROWS = int(os.getenv("PELAGIA_REVIEW_SCALE_ROWS", "1000000"))
_SAMPLES = int(os.getenv("PELAGIA_REVIEW_SCALE_SAMPLES", "30"))
_PAGE_SIZE = int(os.getenv("PELAGIA_REVIEW_SCALE_PAGE_SIZE", "250"))
_ARTIFACT = Path(os.getenv(
    "PELAGIA_REVIEW_SCALE_OUTPUT", str(Path(gettempdir()) / f"pelagia-review-scale-{_ROWS}.json"),
))

pytestmark = pytest.mark.skipif(
    not _ENABLED,
    reason="set PELAGIA_RUN_REVIEW_SCALE=1 to run the synthetic PostgreSQL scale benchmark",
)


def _percentile(values: list[float], percentile: float) -> float:
    """Nearest-rank percentile keeps the reported method explicit and portable."""
    return sorted(values)[max(0, min(len(values) - 1, ceil(len(values) * percentile) - 1))]


def _timed_post(client: TestClient, headers: dict[str, str], body: dict) -> tuple[float, object]:
    started = time.perf_counter()
    response = client.post("/v2/query/observations", headers=headers, json=body)
    elapsed_ms = (time.perf_counter() - started) * 1000
    assert response.status_code == 200, response.text
    return elapsed_ms, response


def _summary(first_ms: float, samples: list[float], payload_bytes: int) -> dict[str, float | int]:
    return {
        "first_use_ms": round(first_ms, 3),
        "p50_ms": round(_percentile(samples, 0.50), 3),
        "p95_ms": round(_percentile(samples, 0.95), 3),
        "p99_ms": round(_percentile(samples, 0.99), 3),
        "mean_ms": round(statistics.fmean(samples), 3),
        "samples": len(samples),
        "payload_bytes": payload_bytes,
    }


def _explain(repository, statement: str, parameters: list[object]) -> dict:
    # JSON avoids locale-dependent parsing.  BUFFERS is recorded for planning
    # evidence; it is not a cache-clearing mechanism.
    with repository.connect() as connection, connection.cursor() as cursor:
        cursor.execute("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + statement, parameters)
        return cursor.fetchone()["QUERY PLAN"][0]


def _system_value(command: list[str]) -> str | None:
    """Read one non-secret host fact without invoking a shell."""
    try:
        completed = subprocess.run(command, check=True, capture_output=True, text=True, timeout=2)
    except (OSError, subprocess.SubprocessError):
        return None
    value = completed.stdout.strip()
    return value or None


def _benchmark_environment(repository) -> dict[str, object]:
    """Record enough same-host context to reproduce a benchmark comparison."""
    cpu_model = _system_value(["sysctl", "-n", "machdep.cpu.brand_string"])
    memory_bytes = _system_value(["sysctl", "-n", "hw.memsize"])
    with repository.connect() as connection, connection.cursor() as cursor:
        cursor.execute(
            """SELECT current_setting('server_version') AS server_version,
                      current_setting('shared_buffers') AS shared_buffers,
                      current_setting('work_mem') AS work_mem,
                      current_setting('max_parallel_workers') AS max_parallel_workers,
                      current_setting('max_parallel_workers_per_gather') AS max_parallel_workers_per_gather,
                      current_setting('max_worker_processes') AS max_worker_processes"""
        )
        postgres = dict(cursor.fetchone())
    return {
        "captured_at": datetime.now(timezone.utc).isoformat(),
        "platform": platform.platform(),
        "python": platform.python_version(),
        "cpu_model": cpu_model or platform.processor() or "unavailable",
        "cpu_logical_count": os.cpu_count(),
        "memory_bytes": int(memory_bytes) if memory_bytes and memory_bytes.isdigit() else None,
        "postgres": postgres,
        "transport": "local managed PostgreSQL fixture; DSN intentionally omitted",
    }


def _write_artifacts(result: dict) -> None:
    _ARTIFACT.parent.mkdir(parents=True, exist_ok=True)
    _ARTIFACT.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    lines = [
        "# Review query scale benchmark",
        "",
        f"Recorded: {result['recorded_at']}. Synthetic rows: {result['row_count']:,}.",
        "",
        "This uses an isolated PostgreSQL fixture schema. "
        "`first_use_ms` is the first timed request for each query shape, with no OS or database cache clearing.",
        "",
        "| Query | first use | p50 | p95 | p99 | payload |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for name, value in result["queries"].items():
        lines.append(
            f"| {name} | {value['first_use_ms']:.3f} ms | {value['p50_ms']:.3f} ms | "
            f"{value['p95_ms']:.3f} ms | {value['p99_ms']:.3f} ms | {value['payload_bytes']:,} B |"
        )
    lines.extend([
        "",
        f"Samples per warm query: {result['samples']}; page size: {result['page_size']}; "
        f"tracemalloc delta for the largest response: {result['python_memory_delta_bytes']:,} B.",
        f"Fixture load and analysis took {result['seed_seconds']:.2f} s. "
        f"Fixture relations including indexes and TOAST used {result['fixture_relation_bytes']:,} B.",
        "",
        "Representative `EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON)` plans are retained in the adjacent JSON artifact.",
        "",
        "## Environment",
        "",
        f"Collected separately at {result['environment']['captured_at']} on {result['environment']['cpu_model']} "
        f"({result['environment']['cpu_logical_count']} logical CPUs; {result['environment']['memory_bytes']:,} B RAM).",
        "",
        f"PostgreSQL {result['environment']['postgres']['server_version']}; "
        f"shared_buffers={result['environment']['postgres']['shared_buffers']}; "
        f"work_mem={result['environment']['postgres']['work_mem']}; "
        f"max_parallel_workers={result['environment']['postgres']['max_parallel_workers']}; "
        f"max_parallel_workers_per_gather={result['environment']['postgres']['max_parallel_workers_per_gather']}; "
        f"max_worker_processes={result['environment']['postgres']['max_worker_processes']}. "
        f"Transport: {result['environment']['transport']}.",
        "",
        "## Scope and limitations",
        "",
        "The synthetic cohort is one project, asset, and refinement generation with generated geometry and sparse tags. "
        "The test measures sequential metadata requests. "
        "Image/object-store throughput, concurrent production traffic, and multiple-project workloads are outside its scope.",
    ])
    _ARTIFACT.with_suffix(".md").write_text("\n".join(lines) + "\n")


def test_review_query_scale_uses_bounded_pages_and_records_plans(postgres_repo):
    """Exercise API pagination/count behavior on a configurable synthetic population."""
    assert _ROWS >= 1_000, "use at least 1,000 rows so the capped count path is exercised"
    assert _SAMPLES >= 5
    assert 1 <= _PAGE_SIZE <= 250

    project, asset, _, record = _candidate(postgres_repo)
    manager = _authorization(postgres_repo, project, "manager")
    viewer = _authorization(postgres_repo, project, "viewer")
    app = FastAPI()
    app.include_router(router)
    app.state.context = AppContext(config=postgres_repo.config, repository=postgres_repo)
    client = TestClient(app)
    accepted = client.post("/v2/processing-runs", headers=manager, json={
        "request_id": str(uuid4()), "asset_ids": [str(asset)], "policy": "experiment",
    })
    assert accepted.status_code == 202, accepted.text
    assert _worker(postgres_repo).run_once(stages=[PipelineStage.VERSIONED_ROI_REFINEMENT]) == 1
    [generation] = client.get(f"/v2/processing-runs/{accepted.json()['id']}", headers=viewer).json()["generations"]

    # The inputs table is intentionally sufficient for the FK: synthetic rows
    # do not pretend to be source detections or image payloads.  Server-side
    # generation bounds Python memory and makes the population configurable.
    seed_started = time.perf_counter()
    with postgres_repo.connect() as connection, connection.cursor() as cursor:
        cursor.execute(
            f"""INSERT INTO {postgres_repo.schema}.refinement_generation_inputs
                (generation_id, project_id, candidate_id, frame_id, record, roi_payload_ref)
                SELECT %s, %s, gen_random_uuid(), %s, '{{}}'::jsonb, 'synthetic-payload'
                FROM generate_series(1, %s)""",
            (generation["id"], project, record.frame_id, _ROWS - 1),
        )
        assert cursor.rowcount == _ROWS - 1
        cursor.execute(
            f"""INSERT INTO {postgres_repo.schema}.versioned_refined_rois
                (project_id, generation_id, asset_id, input_candidate_id, acquisition_run_id, frame_id,
                 roi_index, bbox_x, bbox_y, bbox_w, bbox_h, area, perimeter,
                 major_axis_length, minor_axis_length, mean_gray_value, refinement_method)
                SELECT %s, %s, %s, inputs.candidate_id, %s, %s,
                       inputs.n::integer, inputs.n %% 4096, (inputs.n * 17) %% 4096,
                       4 + inputs.n %% 97, 4 + inputs.n %% 89, (inputs.n %% 10000)::double precision,
                       (inputs.n %% 400)::double precision, (inputs.n %% 200)::double precision,
                       (inputs.n %% 100)::double precision, (inputs.n %% 256)::double precision, 'synthetic'
                FROM (
                    SELECT inputs.candidate_id, row_number() OVER () AS n
                    FROM {postgres_repo.schema}.refinement_generation_inputs inputs
                    LEFT JOIN {postgres_repo.schema}.versioned_refined_rois existing
                      ON existing.generation_id = inputs.generation_id
                     AND existing.project_id = inputs.project_id
                     AND existing.input_candidate_id = inputs.candidate_id
                    WHERE inputs.generation_id = %s AND inputs.project_id = %s
                      AND existing.id IS NULL
                ) inputs""",
            (project, generation["id"], asset, record.run_id, record.frame_id, generation["id"], project),
        )
        assert cursor.rowcount == _ROWS - 1
        # Make a sparse current descriptor assertion so the API's tag predicate
        # and compact tag projection are part of the measured query path.
        cursor.execute(
            f"""INSERT INTO {postgres_repo.schema}.project_vocabulary_revisions
                (project_id, name, state, revision, created_by_username)
                VALUES (%s, 'synthetic', 'published', 1, 'benchmark') RETURNING id""", (project,))
        vocabulary = cursor.fetchone()["id"]
        cursor.execute(
            f"""INSERT INTO {postgres_repo.schema}.vocabulary_concepts
                (project_id, vocabulary_revision_id, stable_concept_id, kind, name)
                VALUES (%s, %s, 'synthetic-sparse', 'target_tag', 'Synthetic sparse') RETURNING id""",
            (project, vocabulary),
        )
        tag_id = cursor.fetchone()["id"]
        cursor.execute(
            f"""INSERT INTO {postgres_repo.schema}.observation_tag_assertions
                (project_id, versioned_observation_id, concept_id, actor_username)
                SELECT %s, id, %s, 'benchmark'
                FROM {postgres_repo.schema}.versioned_refined_rois
                WHERE generation_id = %s AND roi_index > 0 AND roi_index %% 10000 = 0""",
            (project, tag_id, generation["id"]),
        )
        connection.commit()
        for table in ("refinement_generation_inputs", "versioned_refined_rois", "observation_tag_assertions"):
            cursor.execute(f"ANALYZE {postgres_repo.schema}.{table}")
        connection.commit()
        seed_seconds = time.perf_counter() - seed_started
        cursor.execute(
            """SELECT sum(pg_total_relation_size(c.oid)) AS bytes
               FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
               WHERE n.nspname = %s AND c.relkind = 'r'""", (postgres_repo.schema,),
        )
        fixture_relation_bytes = int(cursor.fetchone()["bytes"])

    base = {"generation_id": generation["id"], "asset_id": str(asset), "limit": _PAGE_SIZE}
    queries = {
        "recorded": {**base, "sort": "recorded"},
        "area": {**base, "sort": "area", "direction": "desc"},
        "random": {**base, "sort": "random", "random_seed": 1729},
        "sparse_rectangle_and_tag": {
            **base, "sort": "area", "direction": "desc", "tag_ids_any": [str(tag_id)],
            "plot_filters": [{"axis": "area_px2", "minimum": 0, "maximum": 1}],
        },
    }
    summaries: dict[str, dict] = {}
    largest_memory_delta = 0
    for name, body in queries.items():
        first_ms, first = _timed_post(client, viewer, body)
        payload = first.json()
        expected_count = (_ROWS - 1) // 10_000 if name == "sparse_rectangle_and_tag" else _ROWS
        assert len(payload["observations"]) == min(expected_count, _PAGE_SIZE)
        if expected_count <= 10_000:
            assert payload["matching_count"] == expected_count and payload["count_status"] == "exact"
        else:
            assert payload["matching_count"] == 10_000 and payload["count_status"] == "at_least"
        assert len(first.content) < 2_000_000, "a 250-row page must remain bounded"
        samples = [_timed_post(client, viewer, body)[0] for _ in range(_SAMPLES)]
        summaries[name] = _summary(first_ms, samples, len(first.content))
        if expected_count > _PAGE_SIZE:
            _, second = _timed_post(client, viewer, {**body, "cursor": payload["next_cursor"]})
            second_page = second.json()["observations"]
            assert len(second_page) == min(expected_count - _PAGE_SIZE, _PAGE_SIZE)
            assert {row["id"] for row in payload["observations"]}.isdisjoint(row["id"] for row in second_page)

        tracemalloc.start()
        try:
            before, _ = tracemalloc.get_traced_memory()
            _timed_post(client, viewer, body)
            _, after = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()
        largest_memory_delta = max(largest_memory_delta, after - before)

    # Explain representative equivalent indexable order paths.  The complete
    # API SQL also projects annotations/tags/evidence; its timing is above.
    explain = {
        "recorded": _explain(postgres_repo,
            f"SELECT id FROM {postgres_repo.schema}.versioned_refined_rois WHERE project_id = %s AND generation_id = %s ORDER BY created_at, id LIMIT %s",
            [project, generation["id"], _PAGE_SIZE]),
        "area": _explain(postgres_repo,
            f"SELECT id FROM {postgres_repo.schema}.versioned_refined_rois WHERE project_id = %s AND generation_id = %s ORDER BY area DESC NULLS LAST, id DESC LIMIT %s",
            [project, generation["id"], _PAGE_SIZE]),
        "random": _explain(postgres_repo,
            f"SELECT id FROM {postgres_repo.schema}.versioned_refined_rois WHERE project_id = %s AND generation_id = %s ORDER BY review_shuffle_key, id LIMIT %s",
            [project, generation["id"], _PAGE_SIZE]),
        "sparse_rectangle": _explain(postgres_repo,
            f"SELECT id FROM {postgres_repo.schema}.versioned_refined_rois WHERE project_id = %s AND generation_id = %s AND area BETWEEN 0 AND 1 ORDER BY area DESC NULLS LAST, id DESC LIMIT %s",
            [project, generation["id"], _PAGE_SIZE]),
    }
    result = {
        "recorded_at": datetime.now(timezone.utc).isoformat(), "row_count": _ROWS,
        "page_size": _PAGE_SIZE, "samples": _SAMPLES,
        "seed_seconds": round(seed_seconds, 3), "fixture_relation_bytes": fixture_relation_bytes,
        "environment": _benchmark_environment(postgres_repo),
        "python_memory_delta_bytes": largest_memory_delta, "queries": summaries, "explain_analyze_buffers": explain,
        "methodology": "First-use means first timed request for each query shape; OS/PostgreSQL caches were not cleared. Warm percentiles use nearest-rank over API requests.",
    }
    _write_artifacts(result)
