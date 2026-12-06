"""Bounded scientific transforms and ID-only graphs for frozen model cohorts."""

from __future__ import annotations

import hashlib
import io
import json
from pathlib import Path
import random
from typing import Any, Callable, Iterable, Iterator
from uuid import UUID

import numpy as np

DIMENSIONS = 32
BATCH_SIZE = 4096
EXACT_GRAPH_LIMIT = 10_000
MAX_INPUT_DIMENSION = 8192


class EmbeddingAnalysisUnavailable(ValueError):
    """The frozen cohort cannot support the requested scientific product."""


def decode_embedding(store, row: dict[str, Any], dimension: int | None = None) -> np.ndarray:
    payload = store.get_store(row["embedding_payload_ref"])
    if len(payload) > 32 * 1024 * 1024:
        raise ValueError("Embedding payload exceeds the supported size.")
    digest = row.get("embedding_sha256")
    if digest and hashlib.sha256(payload).hexdigest() != digest:
        raise ValueError("Frozen embedding checksum does not match its payload.")
    values = np.load(io.BytesIO(payload), allow_pickle=False)
    if not isinstance(values, np.ndarray) or values.dtype.kind not in "fiu":
        raise ValueError("Embedding must be a numeric NPY array.")
    shape = row.get("embedding_shape")
    if isinstance(shape, str):
        shape = json.loads(shape)
    if shape is not None and tuple(shape) != values.shape:
        raise ValueError("Frozen embedding shape does not match its payload.")
    dtype = row.get("embedding_dtype")
    if dtype and np.dtype(dtype) != values.dtype:
        raise ValueError("Frozen embedding dtype does not match its payload.")
    if values.ndim == 2 and values.shape[0] == 1:
        values = values[0]
    if values.ndim != 1 or not DIMENSIONS <= values.size <= MAX_INPUT_DIMENSION:
        raise EmbeddingAnalysisUnavailable("A 32-D projection requires embeddings with at least 32 dimensions.")
    if dimension is not None and values.size != dimension:
        raise ValueError("One model cohort contains incompatible embedding dimensions.")
    if not np.isfinite(values).all():
        raise ValueError("Frozen embedding contains nonfinite values.")
    return values.astype(np.float64, copy=False)


def reservoir_sample(rows: Iterable[dict[str, Any]], count: int, seed: int,
                     checkpoint: Callable[[], None]) -> tuple[list[dict[str, Any]], int]:
    """Uniform sample without replacement; only metadata enters the reservoir."""
    generator = random.Random(seed)
    sample: list[dict[str, Any]] = []
    total = 0
    for total, row in enumerate(rows, 1):
        if total % BATCH_SIZE == 1:
            checkpoint()
        if total <= count:
            sample.append(row)
        else:
            index = generator.randrange(total)
            if index < count:
                sample[index] = row
    return sorted(sample, key=lambda item: str(item["observation_id"])), total


def fit_pca(rows: list[dict[str, Any]], store, checkpoint: Callable[[], None]) -> tuple[np.ndarray, np.ndarray, dict[str, Any]]:
    if len(rows) <= DIMENSIONS:
        raise EmbeddingAnalysisUnavailable("Project PCA requires at least 33 compatible ROI embeddings.")
    mean = scatter = None
    count = 0
    dimension = None
    for offset in range(0, len(rows), 256):
        checkpoint()
        vectors = []
        for row in rows[offset:offset + 256]:
            vector = decode_embedding(store, row, dimension)
            dimension = vector.size
            vectors.append(vector)
        batch = np.stack(vectors)
        size = len(batch)
        batch_mean = batch.mean(axis=0)
        centered = batch - batch_mean
        batch_scatter = centered.T @ centered
        if mean is None:
            mean, scatter = batch_mean, batch_scatter
        else:
            delta = batch_mean - mean
            scatter += batch_scatter + np.outer(delta, delta) * (count * size / (count + size))
            mean += delta * (size / (count + size))
        count += size
    covariance = scatter / (count - 1)
    variance, vectors = np.linalg.eigh((covariance + covariance.T) / 2)
    order = np.argsort(variance)[::-1][:DIMENSIONS]
    components = vectors[:, order].T.copy()
    pivots = np.argmax(np.abs(components), axis=1)
    components *= np.where(components[np.arange(DIMENSIONS), pivots] < 0, -1, 1)[:, None]
    selected_variance = np.maximum(variance[order], 0)
    total_variance = max(float(np.trace(covariance)), 0)
    membership = hashlib.sha256()
    for row in rows:
        membership.update((json.dumps(str(row["observation_id"])) + "\n").encode())
    return mean, components, {
        "source": "project_sample", "fit_sample_count": count,
        "sample_ids_sha256": membership.hexdigest(),
        "explained_variance": selected_variance.tolist(),
        "explained_variance_ratio": (selected_variance / total_variance if total_variance else selected_variance).tolist(),
        "solver": "float64_centered_covariance_eigh", "numpy_version": np.__version__,
        "centered": True, "scaled": False, "whiten": False,
        "component_sign_convention": "largest-absolute-loading is nonnegative",
    }


def encode_batch(store, ordinal: int, arrays: dict[str, np.ndarray], metadata: dict[str, Any]) -> dict[str, Any]:
    stream = io.BytesIO()
    np.savez(stream, **arrays)
    payload = stream.getvalue()
    reference = store.put_store(payload)
    values = arrays.get("coordinates", arrays.get("neighbors"))
    return {"ordinal": ordinal, "payload_ref": reference, "format": "npz",
            "dtype": str(values.dtype), "shape": list(values.shape),
            "item_count": len(arrays["observation_ids"]), "byte_count": len(payload),
            "sha256": hashlib.sha256(payload).hexdigest(), "metadata": metadata}


def uuid_bytes(value: Any) -> np.ndarray:
    return np.frombuffer(UUID(str(value)).bytes, dtype=np.uint8)


def project_batches(rows: Iterable[dict[str, Any]], store, mean: np.ndarray,
                    components: np.ndarray, vectors: np.ndarray, ids: np.ndarray,
                    checkpoint: Callable[[], None]) -> list[dict[str, Any]]:
    descriptors = []
    batch_rows = []
    offset = 0

    def write_batch(batch):
        nonlocal offset
        checkpoint()
        source = np.stack([decode_embedding(store, row, len(mean)) for row in batch])
        projected = ((source - mean) @ components.T).astype(np.float32)
        if not np.isfinite(projected).all():
            raise ValueError("PCA projection overflowed float32 storage.")
        identifiers = np.stack([uuid_bytes(row["observation_id"]) for row in batch])
        vectors[offset:offset + len(batch)] = projected
        ids[offset:offset + len(batch)] = identifiers
        descriptors.append(encode_batch(store, len(descriptors), {
            "observation_ids": identifiers, "coordinates": projected,
        }, {"row_offset": offset, "first_observation_id": str(batch[0]["observation_id"]),
            "last_observation_id": str(batch[-1]["observation_id"]), "uuid_encoding": "rfc4122_uint8"}))
        offset += len(batch)

    for row in rows:
        batch_rows.append(row)
        if len(batch_rows) == BATCH_SIZE:
            write_batch(batch_rows)
            batch_rows = []
    if batch_rows:
        write_batch(batch_rows)
    if offset != len(vectors):
        raise ValueError("Frozen embedding cohort changed while projecting.")
    vectors.flush()
    ids.flush()
    return descriptors


def neighbor_batches(vectors: np.ndarray, neighbors: int, seed: int, scratch: Path,
                     checkpoint: Callable[[], None]) -> tuple[Iterator[tuple[int, np.ndarray]], dict[str, Any]]:
    """Exact blocked search for small cohorts; bounded disk IVF for larger ones."""
    size, dimension = vectors.shape
    k = min(neighbors, max(0, size - 1))
    manifest: dict[str, Any] = {"metric": "euclidean", "space": "32d_pca_projection",
                              "requested_neighbors": neighbors, "neighbors": k,
                              "directed": True, "self_links": False, "distances_stored": False}
    if size <= EXACT_GRAPH_LIMIT:
        from scipy.spatial.distance import cdist

        manifest.update({"algorithm": "scipy_blocked_exact", "exact": True,
                         "tie_break": "observation_uuid_ascending"})
        def exact():
            for start in range(0, size, 128):
                checkpoint()
                stop = min(start + 128, size)
                distances = cdist(vectors[start:stop], vectors, metric="sqeuclidean")
                distances[np.arange(stop - start), np.arange(start, stop)] = np.inf
                # Stable sorting makes equal-distance IDs deterministic in UUID row order.
                indices = np.argsort(distances, axis=1, kind="stable")[:, :k]
                yield start, indices
        return exact(), manifest

    try:
        import faiss
        from faiss.contrib.ondisk import merge_ondisk
    except ImportError as exc:
        raise RuntimeError("Large-cohort neighbor graphs require the worker-cpu FAISS dependency.") from exc
    checkpoint()
    rng = np.random.default_rng(seed)
    training_count = min(size, 100_000)
    training_ids = rng.choice(size, size=training_count, replace=False)
    training = np.ascontiguousarray(vectors[training_ids], dtype=np.float32)
    nlist = min(4096, max(1, size // 256), max(1, training_count // 39))
    quantizer = faiss.IndexFlatL2(dimension)
    trained = faiss.IndexIVFFlat(quantizer, dimension, nlist, faiss.METRIC_L2)
    trained.cp.seed = seed
    trained.train(training)
    del training
    blocks = []
    for start in range(0, size, 262_144):
        checkpoint()
        block = faiss.clone_index(trained)
        stop = min(start + 262_144, size)
        block.add_with_ids(np.ascontiguousarray(vectors[start:stop]), np.arange(start, stop, dtype=np.int64))
        path = scratch / f"ivf-{len(blocks)}.index"
        faiss.write_index(block, str(path))
        blocks.append(str(path))
        del block
    checkpoint()
    merge_ondisk(trained, blocks, str(scratch / "neighbors.ivfdata"))
    for path in blocks:
        Path(path).unlink()
    trained.nprobe = min(32, nlist)
    manifest.update({"algorithm": "faiss_ondisk_ivf_flat", "exact": False,
                     "faiss_version": faiss.__version__, "nlist": nlist,
                     "nprobe": trained.nprobe, "index_training_count": training_count,
                     "index_training_seed": seed, "tie_break": "distance_then_observation_uuid_within_candidates",
                     "approximation": "Searches a subset of IVF lists; exact global neighbors are not guaranteed."})

    def approximate():
        for start in range(0, size, 256):
            checkpoint()
            query = np.ascontiguousarray(vectors[start:start + 256])
            probe = min(32, nlist)
            while True:
                trained.nprobe = probe
                distances, candidates = trained.search(query, k + 1)
                if not np.isfinite(distances[candidates >= 0]).all():
                    raise ValueError("Neighbor distances overflowed the index precision.")
                result = np.empty((len(query), k), dtype=np.int64)
                complete = True
                for offset in range(len(query)):
                    valid = (candidates[offset] >= 0) & (candidates[offset] != start + offset)
                    choices = candidates[offset][valid]
                    order = np.lexsort((choices, distances[offset][valid]))
                    if len(choices) < k:
                        complete = False
                        break
                    result[offset] = choices[order[:k]]
                if complete:
                    break
                if probe == nlist:
                    raise ValueError("Neighbor index did not return enough distinct non-self ROIs.")
                probe = min(nlist, probe * 2)
            yield start, result
    return approximate(), manifest
