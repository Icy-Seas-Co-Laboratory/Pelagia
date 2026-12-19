"""Bounded staging for compact, recoverable Oracle claim results.

Archives are internal zstd payloads: repeated model-class metadata is factored
once and numerical model outputs are IEEE-754 little-endian float32.  The
public JSON shape is rebuilt when an archive is hydrated.
"""

from __future__ import annotations

import json
import struct
from collections.abc import Iterator
from copy import deepcopy
from dataclasses import dataclass
from tempfile import TemporaryFile
from uuid import uuid4

import numpy as np
import zstandard

from ..processing.oracle_evidence import json_image_output


RAW_CHUNK_TARGET_BYTES = 8 * 1024 * 1024
_MAGIC = b"PELAGIA_ML_ARCHIVE_V3\0"
HISTORICAL_RAW_ARCHIVE_FORMAT = "historical-json-v1"


@dataclass(frozen=True)
class _Chunk:
    id: str
    offset: int
    raw_bytes: int
    compressed_bytes: int
    projection_bytes: int


def _take_vector(value: object, blobs: bytearray) -> tuple[int, int]:
    vector = np.asarray(value, dtype="<f4")
    if vector.ndim != 1:
        raise ValueError("Archived Oracle results must contain one-dimensional vectors.")
    offset = len(blobs)
    blobs.extend(vector.tobytes())
    return offset, vector.size


def _get_vector(blob: memoryview, descriptor: list[int]) -> list[float]:
    offset, count = descriptor
    if offset < 0 or count < 0 or offset + count * 4 > len(blob):
        raise ValueError("Packed Oracle archive contains an invalid vector range.")
    return np.frombuffer(blob, dtype="<f4", count=count, offset=offset).tolist()


def _encoded_archive(catalog: list[dict], rows: list[dict], blobs: bytearray) -> bytes:
    metadata = json.dumps({"classes": catalog, "rows": rows}, separators=(",", ":"), allow_nan=False).encode()
    return _MAGIC + struct.pack("<I", len(metadata)) + metadata + blobs


def _take_output_vector(output: dict, field: str, key: str, value: object, target: dict, blobs: bytearray) -> None:
    if value is not None:
        target[field] = _take_vector(value, blobs)
        output[field][key] = None


def _pack_native_rows(rows: list[dict]) -> bytes:
    """Move SDK tensors straight into the archive without expanding class records."""
    first = rows[0]["_packed_archive"]
    catalog = [
        {"oracle": raw, "normalized": normalized}
        for raw, normalized in zip(first["catalog"], first["normalized_catalog"], strict=True)
    ]
    buffers = bytearray()
    packed_rows = []
    for source in rows:
        typed = source["_packed_archive"]["output"]
        output = json_image_output(typed["fields"])
        output["class_probabilities"] = dict(typed["class_probabilities_meta"])
        embedding = typed.get("embedding_meta")
        output["embedding"] = None if embedding is None else {**embedding, "values": {
            "dtype": "float32", "shape": [int(typed["embedding_values"].size)], "values": None,
        }}
        prototype = typed.get("prototype_similarity_meta")
        output.setdefault("prototype_similarity", None if prototype is None else dict(prototype))
        diagnostics = typed.get("diagnostics_meta")
        output["diagnostics"] = None if diagnostics is None else {**diagnostics, "class_logits": None}
        raw = {**source["oracle_result"], "output": output}
        vectors = {"probabilities": _take_vector(typed["class_probabilities"], buffers)}
        _take_output_vector(output, "diagnostics", "class_logits", typed.get("class_logits"), vectors, buffers)
        _take_output_vector(output, "prototype_similarity", "similarities",
                            typed.get("prototype_similarity_values"), vectors, buffers)
        if embedding is not None:
            vectors["embedding"] = _take_vector(typed["embedding_values"], buffers)
        packed_rows.append({"oracle_result": raw, "vectors": vectors})
    return _encoded_archive(catalog, packed_rows, buffers)


def _legacy_classes(rows: list[dict]) -> tuple[list[dict], list[tuple[list[dict], list[dict]]]] | None:
    """Return canonical metadata and original row order for standard V2 replies."""
    catalog = None
    distributions = []
    for row in rows:
        raw = (((row.get("oracle_result") or {}).get("output") or {})
               .get("class_probabilities") or {}).get("classes")
        normalized = row["probabilities"]
        if not isinstance(raw, list) or not raw or len(raw) != len(normalized) or not all(
            isinstance(value, dict) and type(value.get("class_index")) is int
            and type(value.get("probability")) in (int, float)
            for value in (*raw, *normalized)
        ):
            return None
        left = {value["class_index"]: {key: val for key, val in value.items() if key != "probability"}
                for value in raw}
        right = {value["class_index"]: {key: val for key, val in value.items() if key != "probability"}
                 for value in normalized}
        if len(left) != len(raw) or left.keys() != right.keys():
            return None
        current = [{"oracle": left[index], "normalized": right[index]} for index in sorted(left)]
        if catalog is not None and catalog != current:
            return None
        catalog = current
        distributions.append((raw, normalized))
    return catalog or [], distributions


def _pack_rows(rows: list[dict]) -> bytes:
    if rows[0].get("_packed_archive") is not None:
        return _pack_native_rows(rows)
    probabilities = _legacy_classes(rows)
    if probabilities is None:
        return json.dumps([
            {"oracle_result": row["oracle_result"], "probabilities": row["probabilities"]} for row in rows
        ], separators=(",", ":"), allow_nan=False).encode()
    catalog, distributions = probabilities
    indices = [str(item["oracle"]["class_index"]) for item in catalog]
    buffers = bytearray()
    packed_rows = []
    for source, (original, normalized) in zip(rows, distributions, strict=True):
        raw = deepcopy(source["oracle_result"])
        output = raw["output"]
        output["class_probabilities"]["classes"] = None
        scores = sorted(original, key=lambda value: value["class_index"])
        normalized_scores = sorted(normalized, key=lambda value: value["class_index"])
        oracle_values = [value["probability"] for value in scores]
        normalized_values = [value["probability"] for value in normalized_scores]
        vectors = {"probabilities": _take_vector(oracle_values, buffers)}
        if oracle_values != normalized_values:
            vectors["normalized_probabilities"] = _take_vector(normalized_values, buffers)
        embedding = output.get("embedding")
        if isinstance(embedding, dict):
            value = embedding.get("values")
            target = value if isinstance(value, dict) else embedding
            values = target.get("values")
            if isinstance(values, list):
                vectors["embedding"] = _take_vector(values, buffers)
                target["values"] = None
        diagnostics = output.get("diagnostics")
        if isinstance(diagnostics, dict):
            _take_output_vector(output, "diagnostics", "class_logits", diagnostics.get("class_logits"), vectors, buffers)
        prototype = output.get("prototype_similarity")
        if isinstance(prototype, dict) and isinstance(similarities := prototype.get("similarities"), dict):
            if similarities.keys() == set(indices):
                _take_output_vector(output, "prototype_similarity", "similarities",
                                    [similarities[index] for index in indices], vectors, buffers)
        packed_rows.append({
            "oracle_result": raw, "vectors": vectors,
            "oracle_order": [value["class_index"] for value in original],
            "normalized_order": [value["class_index"] for value in normalized],
        })
    return _encoded_archive(catalog, packed_rows, buffers)


def _unpack_rows(packet: bytes) -> list[dict]:
    """Hydrate both binary and legacy JSON archive packets."""
    if not packet.startswith(_MAGIC):
        return json.loads(packet)
    position = len(_MAGIC)
    if len(packet) < position + 4:
        raise ValueError("Packed Oracle archive is truncated.")
    length = struct.unpack_from("<I", packet, position)[0]
    start, end = position + 4, position + 4 + length
    if end > len(packet):
        raise ValueError("Packed Oracle archive has an invalid metadata length.")
    metadata = json.loads(packet[start:end])
    blob = memoryview(packet)[end:]
    catalog = {item["oracle"]["class_index"]: item for item in metadata["classes"]}
    restored = []
    for item in metadata["rows"]:
        raw, vectors = item["oracle_result"], item["vectors"]
        output = raw["output"]
        scores = dict(zip(catalog, _get_vector(blob, vectors["probabilities"]), strict=True))
        normalized = (dict(zip(catalog, _get_vector(blob, vectors["normalized_probabilities"]), strict=True))
                      if "normalized_probabilities" in vectors else scores)
        oracle_order = item.get("oracle_order", catalog)
        normalized_order = item.get("normalized_order")
        if normalized_order is None:
            normalized_order = sorted(oracle_order, key=normalized.__getitem__, reverse=True)
        output["class_probabilities"]["classes"] = [
            {**catalog[index]["oracle"], "probability": scores[index]} for index in oracle_order
        ]
        probabilities = [
            {**catalog[index]["normalized"], "probability": normalized[index]} for index in normalized_order
        ]
        if "embedding" in vectors:
            embedding = output["embedding"]
            target = embedding["values"] if isinstance(embedding["values"], dict) else embedding
            target["values"] = _get_vector(blob, vectors["embedding"])
        if "diagnostics" in vectors:
            output["diagnostics"]["class_logits"] = _get_vector(blob, vectors["diagnostics"])
        if "prototype_similarity" in vectors:
            values = _get_vector(blob, vectors["prototype_similarity"])
            indices = catalog if "oracle_order" in item else range(len(values))
            output["prototype_similarity"]["similarities"] = {
                str(index): value for index, value in zip(indices, values, strict=True)
            }
        restored.append({"oracle_result": raw, "probabilities": probabilities})
    return restored


def pack_historical_rows(rows: list[dict]) -> bytes:
    """Losslessly archive existing JSONB evidence without claim-path semantics.

    The native V3 format stores numerical vectors as float32, which is correct
    for newly attested Oracle responses but cannot prove round-trip equality
    for historical JSONB doubles.  Historical compaction therefore uses a
    canonical JSON packet under zstd instead of manufacturing a claim ID.
    """
    return json.dumps(
        {"format": HISTORICAL_RAW_ARCHIVE_FORMAT, "rows": rows},
        sort_keys=True, separators=(",", ":"), allow_nan=False,
    ).encode()


def unpack_historical_rows(packet: bytes) -> list[dict]:
    value = json.loads(packet)
    if not isinstance(value, dict) or value.get("format") != HISTORICAL_RAW_ARCHIVE_FORMAT:
        raise ValueError("Historical Oracle archive has an invalid format.")
    rows = value.get("rows")
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise ValueError("Historical Oracle archive has invalid rows.")
    return rows


class PresetMlResultSpool:
    """Keep at most one prepared Oracle response in memory while staging."""

    def __init__(self) -> None:
        self._file = TemporaryFile(prefix="pelagia-ml-results-")
        self._compressor = zstandard.ZstdCompressor(level=1, write_checksum=True)
        self._chunks: list[_Chunk] = []

    def __enter__(self) -> PresetMlResultSpool:
        return self

    def __exit__(self, *_exc: object) -> None:
        self._file.close()

    def write(self, rows: list[dict]) -> None:
        pending: list[dict] = []
        estimated = 0
        catalog = None
        for row in rows:
            typed = row.get("_packed_archive")
            current_catalog = typed["catalog"] if typed is not None else None
            size = len(json.dumps({"oracle_result": row["oracle_result"],
                                   "probabilities": row["probabilities"]}, separators=(",", ":"), allow_nan=False))
            if typed is not None:
                size += sum(value.nbytes for value in typed["output"].values() if isinstance(value, np.ndarray))
            if pending and (catalog is not current_catalog or estimated + size > RAW_CHUNK_TARGET_BYTES):
                self._write_chunk(pending)
                pending, estimated = [], 0
            pending.append(row)
            catalog = current_catalog
            estimated += size
        if pending:
            self._write_chunk(pending)

    def _write_chunk(self, rows: list[dict]) -> None:
        chunk, packet = str(uuid4()), _pack_rows(rows)
        compressed = self._compressor.compress(packet)
        for index, row in enumerate(rows):
            original = row["oracle_result"]
            # SDK-only typed material is represented in the archive; it must
            # never leak into JSONB projections (or force ndarray JSON work).
            row.pop("_packed_archive", None)
            row["oracle_result"] = {**{key: original[key] for key in ("input_sha256", "pelagia_batch_evidence_policy", "pelagia_classification_input") if key in original}, "pelagia_raw_archive": {"chunk_id": chunk, "index": index, "format": "v3-f32"}}
            prototype = ((row.get("evidence_packet") or {}).get("evidence") or {}).get("prototype")
            if isinstance(prototype, dict):
                prototype.pop("similarities", None)
            classes = {str(row[key]) for key in ("predicted_class", "prototype_class") if row[key] is not None}
            row["probabilities"] = [value for ordinal, value in enumerate(row["probabilities"]) if ordinal < 5 or str(value.get("class_index")) in classes]
        projected = json.dumps(rows, separators=(",", ":"), allow_nan=False).encode()
        offset = self._file.tell()
        self._file.write(compressed)
        self._file.write(projected)
        self._chunks.append(_Chunk(chunk, offset, len(packet), len(compressed), len(projected)))

    def archives(self) -> Iterator[tuple[str, int, bytes]]:
        for chunk in self._chunks:
            self._file.seek(chunk.offset)
            yield chunk.id, chunk.raw_bytes, self._file.read(chunk.compressed_bytes)

    def rows(self) -> Iterator[dict]:
        for chunk in self._chunks:
            self._file.seek(chunk.offset + chunk.compressed_bytes)
            yield from json.loads(self._file.read(chunk.projection_bytes))


def restore_raw_results(cursor, schema: str, project_id: str, rows: list[dict]) -> None:
    """Restore full Oracle output when making a portable evidence snapshot."""
    grouped: dict[str, list[tuple[dict, int]]] = {}
    historical: dict[str, list[tuple[dict, int]]] = {}
    for row in rows:
        pointer = (row.get("oracle_result") or {}).get("pelagia_raw_archive")
        if row.get("ml_claim_id") and pointer:
            grouped.setdefault(pointer["chunk_id"], []).append((row, int(pointer["index"])))
        pointer = (row.get("oracle_result") or {}).get("pelagia_historical_raw_archive")
        if pointer:
            historical.setdefault(pointer["archive_id"], []).append((row, int(pointer["index"])))
    for chunk, members in grouped.items():
        cursor.execute(f"""SELECT raw_bytes,payload_zstd FROM {schema}.preset_ml_result_chunks WHERE id=%s AND project_id=%s AND inference_run_id=%s AND claim_id=%s""", (chunk, project_id, members[0][0]["inference_run_id"], members[0][0]["ml_claim_id"]))
        archive = cursor.fetchone()
        if archive is None:
            raise ValueError(f"Archived Oracle output is missing for chunk {chunk}.")
        packet = zstandard.ZstdDecompressor().decompress(archive["payload_zstd"], max_output_size=archive["raw_bytes"])
        if len(packet) != archive["raw_bytes"]:
            raise ValueError(f"Archived Oracle output has an invalid size for chunk {chunk}.")
        raw = _unpack_rows(packet)
        for row, index in members:
            row.update(raw[index])
    for archive_id, members in historical.items():
        cursor.execute(
            f"""SELECT raw_bytes,payload_zstd FROM {schema}.preset_ml_historical_result_archives
                WHERE id=%s AND project_id=%s""",
            (archive_id, project_id),
        )
        archive = cursor.fetchone()
        if archive is None:
            raise ValueError(f"Archived historical Oracle output is missing for archive {archive_id}.")
        packet = zstandard.ZstdDecompressor().decompress(
            archive["payload_zstd"], max_output_size=archive["raw_bytes"],
        )
        if len(packet) != archive["raw_bytes"]:
            raise ValueError(f"Archived historical Oracle output has an invalid size for archive {archive_id}.")
        raw = unpack_historical_rows(packet)
        for row, index in members:
            if index < 0 or index >= len(raw):
                raise ValueError(f"Historical Oracle archive has an invalid row index for archive {archive_id}.")
            row.update(raw[index])


def checkpoint_evidence_sql(schema: str, *, project: str, checkpoint: str, run: str) -> str:
    return f"""SELECT count(*)::bigint AS evidence_count FROM {schema}.versioned_refined_rois roi
        JOIN {schema}.classification_evidence evidence ON evidence.versioned_observation_id=roi.id AND evidence.project_id=roi.project_id AND evidence.inference_run_id={run}
        WHERE roi.project_id={project} AND roi.metadata->>'recipe_checkpoint_id'={checkpoint}::text
          AND (evidence.ml_claim_id IS NOT NULL OR EXISTS (SELECT 1 FROM {schema}.classification_inference_batch_items item JOIN {schema}.classification_inference_batches batch ON batch.id=item.batch_id AND batch.project_id=item.project_id WHERE item.project_id=evidence.project_id AND item.inference_run_id=evidence.inference_run_id AND item.versioned_observation_id=roi.id AND item.status='succeeded' AND COALESCE(item.recipe_checkpoint_id,batch.recipe_checkpoint_id)={checkpoint}))"""
