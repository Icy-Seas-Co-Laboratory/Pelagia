"""The durable queue rotates eligible claims across projects and submitters."""

from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

import pytest

from Pelagia.domain import PipelineStage
from test_postgres import postgres_repo  # noqa: F401


def _queue(repo, project, submitter=None, **options):
    return repo.create_job(
        PipelineStage.SEGMENT, project_id=project, submitted_by_user_id=submitter, **options,
    )["id"]


def test_claims_rotate_projects_and_users_with_fifo_inside_a_lane(postgres_repo):
    repo = postgres_repo
    project_a = str(repo.create_project("rotation-a")["id"])
    project_b = str(repo.create_project("rotation-b")["id"])
    user, other_user = str(uuid4()), str(uuid4())
    first = _queue(repo, project_a, user, submitted_by_username="old-name")
    second = _queue(repo, project_a, user, submitted_by_username="new-name")
    colleague = _queue(repo, project_a, other_user)
    other_project_first = _queue(repo, project_b, user)
    other_project_second = _queue(repo, project_b, user)
    urgent = _queue(repo, project_a, user, priority=20)

    # An urgent turn must leave the ordering within the normal priority intact.
    assert [row["id"] for row in repo.claim_jobs("worker-one", limit=4)] == [
        urgent, first, other_project_first, colleague,
    ]
    assert [row["id"] for row in repo.claim_jobs("worker-two", limit=4)] == [
        other_project_second, second,
    ]


def test_concurrent_claims_take_distinct_project_and_user_turns(postgres_repo):
    repo = postgres_repo
    same_user_jobs, colleague_jobs = set(), set()
    for index in range(2):
        project = str(repo.create_project(f"concurrent-rotation-{index}")["id"])
        # Include legacy rows without a durable user ID and many system jobs.
        same_user_jobs.update(_queue(repo, project) for _ in range(5))
        colleague_jobs.add(_queue(repo, project, submitted_by_username="legacy-user"))

    barrier = Barrier(4)

    def claim(index):
        barrier.wait(timeout=10)
        [job] = repo.claim_jobs(f"concurrent-worker-{index}", limit=1)
        return job

    with ThreadPoolExecutor(max_workers=4) as pool:
        claims = list(pool.map(claim, range(4)))
    assert len({row["id"] for row in claims}) == len({row["lease_token"] for row in claims}) == 4
    assert {row["id"] for row in claims} & colleague_jobs == colleague_jobs
    assert len({row["id"] for row in claims} & same_user_jobs) == 2
    assert sorted(Counter(row["project_id"] for row in claims).values()) == [2, 2]


def test_rotation_skips_blocked_candidates_and_fifo_can_be_selected(postgres_repo):
    repo = postgres_repo
    project_a = str(repo.create_project("blocked-rotation-a")["id"])
    project_b = str(repo.create_project("blocked-rotation-b")["id"])
    upstream = repo.create_job(PipelineStage.EXTRACT_FRAMES, project_id=project_a)["id"]
    blocked = _queue(repo, project_a, depends_on=[str(upstream)], priority=10)
    first = _queue(repo, project_a)
    second = _queue(repo, project_a)
    peer = _queue(repo, project_b)

    with repo.connect() as connection:
        connection.execute(
            f"SELECT id FROM {repo.schema}.processing_jobs WHERE id = %s FOR UPDATE", (first,),
        )
        assert [row["id"] for row in repo.claim_jobs("segment", stages=[PipelineStage.SEGMENT])] == [second]
    repo.config.queue.scheduling_policy = "fifo"
    assert [row["id"] for row in repo.claim_jobs("fifo", stages=[PipelineStage.SEGMENT], limit=3)] == [
        first, peer,
    ]
    assert repo.get_job(str(blocked))["status"] == "queued"


def test_claim_and_rotation_rollback_together(postgres_repo, monkeypatch):
    repo = postgres_repo
    project_a = str(repo.create_project("rollback-rotation-a")["id"])
    project_b = str(repo.create_project("rollback-rotation-b")["id"])
    first = _queue(repo, project_a)
    peer = _queue(repo, project_b)

    def fail_event(*_args, **_kwargs):
        raise RuntimeError("test lease event failure")

    with monkeypatch.context() as patch:
        patch.setattr(repo, "_append_job_event", fail_event)
        with pytest.raises(RuntimeError, match="test lease event failure"):
            repo.claim_jobs("failing-worker")

    assert repo.get_job(str(first))["attempt_count"] == 0
    assert [row["id"] for row in repo.claim_jobs("next-worker", limit=2)] == [first, peer]
