"""Read-only retained-payload verification against real generation storage."""

from hashlib import sha256
from uuid import uuid4

import pytest

from Pelagia.domain import PipelineStage
from Pelagia.services.refinement_payload_verification import verify_retained_generation_payloads
from Pelagia.services.refinement_runs import RefinementRunService
from Pelagia.storage.refinement_generations import RefinementGenerationRepository
from test_refinement_generations import _candidate, _worker
from test_postgres import postgres_repo  # noqa: F401 -- real isolated PostgreSQL fixture


class _ReadOnlyStore:
    def __init__(self, source, *, missing: set[str] | None = None, replacements: dict[str, bytes] | None = None):
        self.source = source
        self.missing = missing or set()
        self.replacements = replacements or {}
        self.reads: list[str] = []
        self.write_attempts = 0

    def get_store(self, reference: str) -> bytes:
        self.reads.append(reference)
        if reference in self.missing:
            raise KeyError(reference)
        return self.replacements.get(reference, self.source.get_store(reference))

    def put_store(self, _payload):
        self.write_attempts += 1
        raise AssertionError("verification must not write payloads")


def _completed_generation(repository):
    project, asset, _candidate_id, _record = _candidate(repository)
    run = RefinementRunService(repository).submit(
        project_id=project, request_id=uuid4(), asset_ids=[asset],
    )
    assert _worker(repository).run_once(stages=[PipelineStage.VERSIONED_ROI_REFINEMENT]) == 1
    [generation] = RefinementGenerationRepository(repository).list_for_run(run, project_id=project)
    return project, generation


def test_verification_reads_each_reference_once_without_writing(postgres_repo):
    project, generation = _completed_generation(postgres_repo)
    original = postgres_repo.hot_store
    guarded = _ReadOnlyStore(original)
    postgres_repo.hot_store = guarded

    report = verify_retained_generation_payloads(
        postgres_repo, project_id=project, generation_id=generation["id"],
    )

    assert report["checked_payload_count"] > 0
    assert report["present_count"] == report["checked_payload_count"]
    assert report["missing_count"] == report["size_conflict_count"] == 0
    assert len(guarded.reads) == len(set(guarded.reads)) == report["checked_payload_count"]
    assert guarded.write_attempts == 0
    for payload in report["payloads"]:
        assert payload["observed_sha256"] == sha256(original.get_store(payload["reference"])).hexdigest()


def test_verification_reports_missing_and_size_conflicts_without_cross_project_reads(postgres_repo):
    project, generation = _completed_generation(postgres_repo)
    products = RefinementGenerationRepository(postgres_repo)
    [output] = products.list_outputs(generation["id"], project_id=project)
    original = postgres_repo.hot_store
    guarded = _ReadOnlyStore(
        original,
        missing={output["roi_payload_ref"]},
        replacements={str(output["mask_payload_ref"]): b"mismatch"},
    )
    postgres_repo.hot_store = guarded

    report = verify_retained_generation_payloads(
        postgres_repo, project_id=project, generation_id=generation["id"],
    )
    statuses = {item["reference"]: item["status"] for item in report["payloads"]}
    assert statuses[output["roi_payload_ref"]] == "missing"
    assert statuses[output["mask_payload_ref"]] == "size_conflict"
    assert report["missing_count"] >= 1
    assert report["size_conflict_count"] >= 1
    assert guarded.write_attempts == 0

    other = postgres_repo.create_project("payload-verification-other")["id"]
    guarded.reads.clear()
    with pytest.raises(KeyError):
        verify_retained_generation_payloads(postgres_repo, project_id=other, generation_id=generation["id"])
    assert guarded.reads == []
