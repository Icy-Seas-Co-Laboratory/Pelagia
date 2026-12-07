from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

pytest.importorskip("typer")
from typer.testing import CliRunner

import Pelagia.cli.app as cli_module
from Pelagia.config import CoreConfig
from Pelagia.storage.output import OutputStore
from Pelagia.storage.postgres import PostgresRepository


def test_worker_resume_explicitly_clears_only_named_session_shutdown(monkeypatch):
    calls = []
    closed = []

    class Repository:
        def touch_worker(self, worker_id, **kwargs):
            calls.append((worker_id, kwargs))
            return {"worker_id": worker_id, **kwargs}

    context = SimpleNamespace(repository=Repository(), close=lambda: closed.append(True))
    monkeypatch.setattr(CoreConfig, "load", lambda: CoreConfig())
    monkeypatch.setattr(cli_module.AppContext, "from_config", lambda _config: context)

    result = CliRunner().invoke(cli_module.app, [
        "worker_resume", "fixed-cpu", "--stages", "preprocess_frames",
    ])

    assert result.exit_code == 0, result.output
    assert calls == [("fixed-cpu", {
        "status": "starting",
        "capabilities": ["preprocess_frames"],
        "shutdown_requested": False,
    })]
    assert closed == [True]


def test_cleanup_output_compresses_without_connecting_to_postgres(tmp_path, monkeypatch):
    config = CoreConfig()
    config.logging.log_path = tmp_path
    config.logging.max_bytes = 200
    store = OutputStore(config.logging)
    for index in range(3):
        store.append({"event_type": "message", "message": str(index), "project_id": "p1"})
    monkeypatch.setattr(cli_module, "_config_from_options", lambda *args: config)

    def no_database(*args, **kwargs):
        raise AssertionError("output maintenance must not open PostgreSQL")

    monkeypatch.setattr(PostgresRepository, "connect", no_database)
    runner = CliRunner()
    preview = runner.invoke(cli_module.app, ["cleanup-logs", "--dry-run"])
    assert preview.exit_code == 0, preview.output
    assert json.loads(preview.stdout)["dry_run"] is True
    assert not list(tmp_path.glob("*.zst"))
    result = runner.invoke(cli_module.app, ["cleanup-logs", "--no-dry-run"])
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)["compressed"] > 0
    assert len(store.list_logs(project_id="p1")) == 3


def test_cli_rejects_retired_input_frame_tiling():
    with pytest.raises(cli_module.typer.BadParameter, match="input-frame tiling has been retired"):
        cli_module._require_full_frame_ingest(2)


@pytest.mark.parametrize("first_page_fails", [False, True])
def test_recipe_observation_migration_advances_every_page_and_reports_failures(monkeypatch, first_page_fails):
    from types import SimpleNamespace
    from Pelagia.services import recipe_observation_projection

    calls = []
    closed = []
    repository = object()
    context = SimpleNamespace(repository=repository, close=lambda: closed.append(True))
    monkeypatch.setattr(CoreConfig, "load", lambda: CoreConfig())
    monkeypatch.setattr(cli_module.AppContext, "from_config", lambda config: context)

    class Service:
        def __init__(self, actual):
            assert actual is repository

        def backfill(self, **kwargs):
            calls.append(kwargs)
            return {
                "examined_jobs": 1,
                "projected_jobs": 0 if first_page_fails and len(calls) == 1 else 1,
                "completed_jobs": 0 if first_page_fails and len(calls) == 1 else 1,
                "failures": [{"job_id": "failed-first-page", "error": "retained source mismatch"}]
                if first_page_fails and len(calls) == 1 else [],
                "next_cursor": "next-page" if len(calls) == 1 else None,
            }

    monkeypatch.setattr(recipe_observation_projection, "RecipeObservationProjectionService", Service)
    result = CliRunner().invoke(cli_module.app, ["migrate-recipe-observations", "--batch-size", "1"])
    assert result.exit_code == int(first_page_fails), result.output
    assert calls == [
        {"project_id": None, "limit": 1, "cursor": None},
        {"project_id": None, "limit": 1, "cursor": "next-page"},
    ]
    assert closed == [True]
    assert '"examined_jobs": 2' in result.output
    assert f'"failed_jobs": {int(first_page_fails)}' in result.output

    assert cli_module._require_full_frame_ingest(None) == 1
