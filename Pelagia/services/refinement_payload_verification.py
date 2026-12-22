"""Read-only preflight verification for retained refinement-generation blobs."""

from __future__ import annotations

from ..storage.blob_store import project_hot_store, read_blobs

from dataclasses import asdict, dataclass
from hashlib import sha256
from typing import Any, Literal
from uuid import UUID

from ..storage.refinement_generations import RefinementGenerationRepository


MAX_VERIFIED_RECORDS = 1_000
MAX_VERIFIED_REFERENCES = MAX_VERIFIED_RECORDS * 4
MAX_RECORDED_REFERENCE_BYTES = 128 * 1024 * 1024
_Status = Literal["present", "missing", "size_conflict"]


@dataclass(frozen=True, slots=True)
class VerifiedPayload:
    """One deduplicated external blob check.

    ``observed_sha256`` describes bytes fetched during this verification.  It
    is deliberately not presented as an expected digest: storage reference
    algorithms are deployment-defined.
    """

    reference: str
    recorded_byte_lengths: list[int]
    status: _Status
    observed_byte_length: int | None
    observed_sha256: str | None


def verify_retained_generation_payloads(
    repository,
    *,
    project_id: UUID | str,
    generation_id: UUID | str,
) -> dict[str, Any]:
    """Fetch every retained input/output payload once without mutating storage."""
    generations = RefinementGenerationRepository(repository)
    generation = generations.get(generation_id, project_id=project_id)
    if generation is None:
        raise KeyError(generation_id)
    if generation["completed_at"] is None:
        raise ValueError("Payload verification requires a completed generation.")
    store = project_hot_store(repository, str(project_id))
    if store is None or not callable(getattr(store, "get_store", None)):
        raise RuntimeError("Retained payload verification requires configured hot object storage.")

    references: dict[str, set[int]] = {}

    def add(reference: object, byte_length: object) -> None:
        if reference is None:
            return
        if not isinstance(reference, str) or not reference:
            raise ValueError("Generation contains an invalid retained payload reference.")
        if isinstance(byte_length, bool) or not isinstance(byte_length, int) or byte_length < 0:
            raise ValueError("Generation contains an invalid recorded payload length.")
        references.setdefault(reference, set()).add(byte_length)
        if len(references) > MAX_VERIFIED_REFERENCES:
            raise ValueError(f"Payload verification is limited to {MAX_VERIFIED_REFERENCES} unique references.")

    inputs = generations.get_input_rows(generation_id, project_id=project_id)
    if len(inputs) > MAX_VERIFIED_RECORDS:
        raise ValueError(f"Payload verification is limited to {MAX_VERIFIED_RECORDS} retained inputs.")
    for row in inputs:
        record = row["record"]
        for plane, descriptor_key in (("roi", "candidate_descriptor"), ("mask", "candidate_mask_descriptor")):
            descriptor = record.get(descriptor_key) or {}
            add(row.get(f"{plane}_payload_ref"), descriptor.get("payload_byte_count", record.get(f"{plane}_payload_bytes")))

    output_count = 0
    after_id: UUID | str | None = None
    while True:
        page = generations.list_outputs(
            generation_id, project_id=project_id, after_id=after_id, limit=250, include_recipe_seeds=True,
        )
        if not page:
            break
        output_count += len(page)
        if output_count > MAX_VERIFIED_RECORDS:
            raise ValueError(f"Payload verification is limited to {MAX_VERIFIED_RECORDS} retained outputs.")
        for row in page:
            add(row.get("roi_payload_ref"), row.get("roi_payload_bytes"))
            add(row.get("mask_payload_ref"), row.get("mask_payload_bytes"))
            seed_ids = (row.get("metadata") or {}).get("recipe_seed_product_ids") or {}
            for plane in ("roi", "mask"):
                if seed_ids.get(plane) is None:
                    continue
                descriptor = row[f"seed_{plane}"]
                if descriptor is None:
                    raise ValueError("Generation contains an unavailable recipe seed product.")
                add(descriptor["payload_ref"], descriptor.get("payload_byte_count"))
        if len(page) < 250:
            break
        after_id = page[-1]["id"]

    # A reference may occur in more than one retained record.  Count it once
    # at its largest declared length before making any external read.
    declared_bytes = sum(max(lengths) for lengths in references.values())
    if declared_bytes > MAX_RECORDED_REFERENCE_BYTES:
        raise ValueError(
            f"Payload verification is limited to {MAX_RECORDED_REFERENCE_BYTES} recorded unique bytes."
        )

    verified: list[VerifiedPayload] = []
    ordered = sorted(references)
    payloads = read_blobs(
        store, ((reference, max(references[reference])) for reference in ordered),
        allow_size_mismatch=True,
    )
    for reference, payload in zip(ordered, payloads, strict=True):
        lengths = sorted(references[reference])
        if payload is None:
            verified.append(VerifiedPayload(reference, lengths, "missing", None, None))
            continue
        observed_length = len(payload)
        if any(recorded_length != observed_length for recorded_length in lengths):
            verified.append(VerifiedPayload(reference, lengths, "size_conflict", observed_length, None))
            continue
        verified.append(VerifiedPayload(
            reference, lengths, "present", observed_length, sha256(payload).hexdigest(),
        ))

    return {
        "generation_id": generation["id"],
        "checked_payload_count": len(verified),
        "present_count": sum(item.status == "present" for item in verified),
        "missing_count": sum(item.status == "missing" for item in verified),
        "size_conflict_count": sum(item.status == "size_conflict" for item in verified),
        "payloads": [asdict(item) for item in verified],
    }
