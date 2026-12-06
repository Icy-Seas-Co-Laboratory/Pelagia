"""Scientific and storage contracts for project PCA and ID-only adjacency."""

import hashlib
import io
from uuid import UUID

import numpy as np
import pytest

from Pelagia.processing import embedding_postprocessing as analysis
from Pelagia.processing.model_artifact_analysis import build_model_artifacts


class Store:
    def __init__(self):
        self.payloads = {}

    def put_store(self, payload):
        key = hashlib.sha256(payload).hexdigest()
        self.payloads[key] = payload
        return key

    def get_store(self, key):
        return self.payloads[key]


def corpus(count=80, dimension=40):
    store = Store()
    values = np.random.default_rng(7).normal(size=(count, dimension)).astype(np.float32)
    rows = []
    for index, vector in enumerate(values):
        stream = io.BytesIO()
        np.save(stream, vector)
        payload = stream.getvalue()
        rows.append({"observation_id": str(UUID(int=index + 1)),
                     "embedding_payload_ref": store.put_store(payload),
                     "embedding_sha256": hashlib.sha256(payload).hexdigest(),
                     "embedding_shape": [dimension], "embedding_dtype": "float32"})
    return store, rows, values


def test_project_pca_matches_centered_numpy_and_sampling_is_repeatable():
    store, rows, values = corpus()
    sample, total = analysis.reservoir_sample(iter(rows), 50, 42, lambda: None)
    repeated, _ = analysis.reservoir_sample(iter(rows), 50, 42, lambda: None)
    assert sample == repeated and total == 80 and len(sample) == 50
    mean, components, manifest = analysis.fit_pca(rows, store, lambda: None)
    np.testing.assert_allclose(mean, values.astype(np.float64).mean(axis=0), atol=1e-12)
    variance = np.linalg.eigvalsh(np.cov(values.astype(np.float64), rowvar=False))[::-1][:32]
    np.testing.assert_allclose(manifest["explained_variance"], variance, atol=1e-12)
    np.testing.assert_allclose(components @ components.T, np.eye(32), atol=1e-12)
    assert manifest["fit_sample_count"] == 80
    with pytest.raises(analysis.EmbeddingAnalysisUnavailable):
        analysis.fit_pca(rows[:32], store, lambda: None)
    with pytest.raises(ValueError, match="checksum"):
        analysis.decode_embedding(store, {**rows[0], "embedding_sha256": "0" * 64})


def test_exact_graph_excludes_self_and_orders_duplicate_ties(tmp_path):
    vectors = np.zeros((5, 32), dtype=np.float32)
    vectors[3, 0] = 1
    vectors[4, 0] = 3
    batches, manifest = analysis.neighbor_batches(vectors, 15, 42, tmp_path, lambda: None)
    indices = np.concatenate([batch for _, batch in batches])
    assert indices.shape == (5, 4)
    assert indices[0].tolist() == [1, 2, 3, 4]
    assert indices[3].tolist() == [0, 1, 2, 4]
    assert all(index not in indices[index] for index in range(5))
    assert manifest["distances_stored"] is False and manifest["exact"]


def test_disk_ivf_uses_all_cohort_and_returns_valid_neighbors(monkeypatch, tmp_path):
    faiss = pytest.importorskip("faiss")
    previous = faiss.omp_get_max_threads()
    faiss.omp_set_num_threads(1)
    try:
        monkeypatch.setattr(analysis, "EXACT_GRAPH_LIMIT", 20)
        vectors = np.random.default_rng(8).normal(size=(300, 32)).astype(np.float32)
        batches, manifest = analysis.neighbor_batches(vectors, 15, 42, tmp_path, lambda: None)
        indices = np.concatenate([batch for _, batch in batches])
        assert indices.shape == (300, 15)
        assert (indices >= 0).all() and (indices < 300).all()
        assert all(index not in indices[index] and len(set(indices[index])) == 15 for index in range(300))
        distances = ((vectors[:, None] - vectors[None]) ** 2).sum(axis=2)
        np.fill_diagonal(distances, np.inf)
        np.testing.assert_array_equal(indices, np.argsort(distances, axis=1)[:, :15])
        assert manifest["algorithm"] == "faiss_ondisk_ivf_flat"
        assert not manifest["exact"]
    finally:
        faiss.omp_set_num_threads(previous)


def test_approximate_graph_has_high_recall_on_seeded_reference_cohort(tmp_path):
    faiss = pytest.importorskip("faiss")
    from scipy.spatial.distance import cdist
    previous = faiss.omp_get_max_threads()
    faiss.omp_set_num_threads(1)
    try:
        vectors = np.random.default_rng(19).normal(size=(12_000, 32)).astype(np.float32)
        batches, manifest = analysis.neighbor_batches(vectors, 15, 42, tmp_path, lambda: None)
        offset, indices = next(batches)
        assert offset == 0 and manifest["nprobe"] < manifest["nlist"]
        distances = cdist(vectors[:32], vectors, metric="sqeuclidean")
        distances[np.arange(32), np.arange(32)] = np.inf
        exact = np.argsort(distances, axis=1)[:, :15]
        recall = np.mean([len(set(found) & set(truth)) / 15 for found, truth in zip(indices[:32], exact)])
        assert recall >= .90
        batches.close()
    finally:
        faiss.omp_set_num_threads(previous)


@pytest.mark.parametrize("bundled,count", [(False, 40), (True, 5)])
def test_projection_retry_reuses_published_coordinates_without_oracle(tmp_path, bundled, count):
    store, rows, values = corpus(count)

    class Oracle:
        def get_pca(self, *args):
            if bundled:
                return {"schema": "oracle_builder_embedding_pca/v1", "mean": np.zeros(40).tolist(),
                        "components": np.eye(40)[:32].tolist(), "npz_sha256": "b" * 64,
                        "sample_count": 100}
            return None

    class Context:
        oracle = Oracle()

        def kvstore_for_project(self, *args, **kwargs):
            return store

    manifest = {"model_source_id": "source", "external_artifact_id": "model", "artifact_fingerprint": "a" * 64,
                "config": {"pca_sample_count": 40, "neighbors": 15, "seed": 42}}
    products = [{"id": name, "kind": kind, "manifest": dict(manifest), "status": "working"}
                for name, kind in [("pca", "model_embedding_pca"), ("graph", "model_neighbor_graph")]]

    class Repository:
        batches = {}

        def iter_model_embedding_rows(self, *args, **kwargs):
            yield rows

        def publish_analysis_artifact(self, product_id, **kwargs):
            self.batches[product_id] = kwargs["batches"]
            target = next(product for product in products if product["id"] == product_id)
            target.update(status="ready", manifest=kwargs["manifest"], point_count=kwargs["point_count"])

        def list_artifact_batches(self, product_id, **kwargs):
            return self.batches[product_id]

    repository = Repository()
    options = dict(products=products, project_id="project", finalization_id="finalization", lifecycle_revision=1, checkpoint=lambda: None)
    build_model_artifacts(repository, Context(), **options)
    assert len(repository.batches["pca"]) == len(repository.batches["graph"]) == 1
    assert products[0]["manifest"]["transform"]["source"] == ("oracle_artifact" if bundled else "project_sample")
    if bundled:
        with np.load(io.BytesIO(store.get_store(repository.batches["pca"][0]["payload_ref"])), allow_pickle=False) as projected:
            np.testing.assert_array_equal(projected["coordinates"], values[:, :32])
    graph_ref = repository.batches["graph"][0]["payload_ref"]
    with np.load(io.BytesIO(store.get_store(graph_ref)), allow_pickle=False) as graph:
        assert set(graph.files) == {"observation_ids", "neighbors"}
        assert graph["neighbors"].shape == (count, min(15, count - 1), 16)
        assert graph["neighbors"].dtype == np.uint8
    products[1]["status"] = "working"

    def no_refit(*args, **kwargs):
        raise AssertionError("A graph retry must use its published projection, not refit or reread embeddings")

    Context.oracle = None
    repository.iter_model_embedding_rows = no_refit
    build_model_artifacts(repository, Context(), **options)
    assert repository.batches["graph"][0]["payload_ref"] == graph_ref
