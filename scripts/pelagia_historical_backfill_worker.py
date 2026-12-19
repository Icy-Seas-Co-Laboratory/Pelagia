#!/usr/bin/env python3
"""Run one resumable, non-overlapping range of the Pelagia historical backfill."""

from __future__ import annotations

import argparse
import fcntl
import json
import shutil
import time
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID

from psycopg.errors import DeadlockDetected, LockNotAvailable, QueryCanceled

from Pelagia.config import CoreConfig
from Pelagia.services.context import AppContext
from Pelagia.storage.processing_recipe_products import ProcessingRecipeProductRepository
from Pelagia.storage.project_evidence_compaction import HistoricalClassificationEvidenceCompactor
from Pelagia.storage.recipe_observation_projection import RecipeObservationProjectionRepository

UUID_SPACE = 1 << 128
TASKS = ("recipe_pairs", "observation_descriptors", "classification_evidence")


def run_batch(repository, project, task, first, stop, after, limit):
    if task == "recipe_pairs":
        return ProcessingRecipeProductRepository(repository).normalize_pair_metadata(
            project_id=project, batch_size=limit, checkpoint_start=first, checkpoint_stop=stop,
            after=(UUID(after[0]), after[1]) if after else None,
        )
    if task == "observation_descriptors":
        start = UUID(after).int + 1 if after else first.int
        last = (stop.int if stop is not None else UUID_SPACE) - 1
        if start > last:
            return {"compacted": 0, "next_key": None}
        return RecipeObservationProjectionRepository(repository).compact_projected_descriptor_metadata(
            project_id=project, batch_size=limit, observation_start=UUID(int=start), observation_last=UUID(int=last),
        )
    return asdict(HistoricalClassificationEvidenceCompactor(repository).compact_batch(
        project_id=str(project), limit=limit, evidence_start=first, evidence_stop=stop,
        after=UUID(after) if after else None,
    ))


def check_project(repository, project):
    with repository.connect() as connection, connection.cursor() as cursor:
        cursor.execute(
            f"""SELECT 1 FROM {repository.schema}.projects p
            WHERE p.id = %s AND p.is_active
              AND NOT EXISTS (SELECT 1 FROM {repository.schema}.project_archive_fences f WHERE f.project_id = p.id)
              AND NOT EXISTS (
                  SELECT 1 FROM {repository.schema}.project_removal_operations o WHERE o.project_id = p.id
              )""",
            (project,),
        )
        if cursor.fetchone() is None:
            raise ValueError("Backfill project is no longer active or is fenced.")


def save_state(path, state):
    state["updated_at"] = datetime.now(timezone.utc).isoformat()
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(state, indent=2) + "\n")
    temporary.replace(path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", type=UUID)
    parser.add_argument("task", choices=TASKS)
    parser.add_argument("worker_index", type=int)
    parser.add_argument("worker_count", type=int)
    parser.add_argument("--state-dir", type=Path, required=True)
    parser.add_argument("--disk-reserve-gib", type=int, required=True)
    parser.add_argument("--batch-size", type=int, default=500)
    args = parser.parse_args()
    if not 0 <= args.worker_index < args.worker_count:
        parser.error("worker_index must identify a worker in the range.")
    if args.disk_reserve_gib < 0 or not 1 <= args.batch_size <= 2000:
        parser.error("The disk reserve must be nonnegative and batch size must be between 1 and 2000.")

    first = UUID(int=args.worker_index * UUID_SPACE // args.worker_count)
    stop_index = (args.worker_index + 1) * UUID_SPACE // args.worker_count
    stop = UUID(int=stop_index) if stop_index < UUID_SPACE else None
    args.state_dir.mkdir(parents=True, exist_ok=True)
    path = args.state_dir / f"{args.task}-{args.worker_index}.json"
    identity = {"project": str(args.project), "task": args.task, "first": str(first), "stop": str(stop) if stop else None}
    with path.with_suffix(".lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        state = json.loads(path.read_text()) if path.exists() else {
            **identity, "after": None, "status": "running", "totals": {},
        }
        if any(state.get(key) != value for key, value in identity.items()):
            raise ValueError("Backfill cursor belongs to a different project or range.")
        if state["status"] == "complete":
            return

        context = AppContext.from_config(CoreConfig.load())
        try:
            repository = context.repository
            if repository is None:
                raise RuntimeError("The backfill requires PostgreSQL.")
            retries = 0
            state["status"] = "running"
            save_state(path, state)
            while True:
                if shutil.disk_usage(args.state_dir).free < args.disk_reserve_gib * 1024**3:
                    state["status"] = "paused: disk reserve"
                    save_state(path, state)
                    return
                check_project(repository, args.project)
                try:
                    result = run_batch(repository, args.project, args.task, first, stop, state["after"], args.batch_size)
                except (DeadlockDetected, LockNotAvailable, QueryCanceled) as exc:
                    retries += 1
                    state["status"] = f"retrying: {type(exc).__name__}"
                    save_state(path, state)
                    if retries >= 5:
                        raise
                    time.sleep(5 * retries)
                    continue
                retries = 0
                state["status"] = "running"
                state["after"] = result["next_key"]
                for key in ("pairs", "products", "compacted", "compacted_rows", "raw_bytes", "compressed_bytes"):
                    if key in result:
                        state["totals"][key] = state["totals"].get(key, 0) + result[key]
                if state["after"] is None:
                    state["status"] = "complete"
                save_state(path, state)
                if state["status"] == "complete":
                    return
        except Exception as exc:
            state["status"] = f"failed: {type(exc).__name__}"
            save_state(path, state)
            raise
        finally:
            context.close()


if __name__ == "__main__":
    main()
