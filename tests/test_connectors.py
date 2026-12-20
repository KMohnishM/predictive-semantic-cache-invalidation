"""Unit tests for direct vector DB connectors and PredictiveCache.sync_vector_store()."""

from pathlib import Path
import subprocess
from unittest.mock import MagicMock
import pytest

from predictive_semantic_cache import (
    PredictiveCache,
    InMemoryVectorConnector,
    ChromaConnector,
    QdrantConnector,
    PineconeConnector,
    FAISSConnector,
    PGVectorConnector,
    WeaviateConnector,
    SyncResult,
)
from predictive_semantic_cache.parser.tree_sitter_repo_parser import Entity


@pytest.fixture
def sample_git_repo(tmp_path):
    repo_dir = tmp_path / "sync_repo"
    repo_dir.mkdir()

    subprocess.run(["git", "init"], cwd=repo_dir, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Tester"], cwd=repo_dir, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo_dir, check=True, capture_output=True)

    f1 = repo_dir / "service.py"
    f1.write_text("def fetch_user():\n    return 'user1'\n\ndef fetch_orders():\n    return [1, 2]\n", encoding="utf-8")

    f2 = repo_dir / "helper.py"
    f2.write_text("def helper():\n    return 42\n", encoding="utf-8")

    subprocess.run(["git", "add", "."], cwd=repo_dir, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo_dir, check=True, capture_output=True)
    c1 = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo_dir, check=True, capture_output=True, text=True).stdout.strip()

    # Commit 2: Modify only fetch_user
    f1.write_text("def fetch_user():\n    return 'user_updated'\n\ndef fetch_orders():\n    return [1, 2]\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo_dir, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "modify user"], cwd=repo_dir, check=True, capture_output=True)
    c2 = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo_dir, check=True, capture_output=True, text=True).stdout.strip()

    # Commit 3: Delete fetch_orders, leaving fetch_user
    f1.write_text("def fetch_user():\n    return 'user_updated'\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo_dir, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "delete orders"], cwd=repo_dir, check=True, capture_output=True)
    c3 = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo_dir, check=True, capture_output=True, text=True).stdout.strip()

    return repo_dir, c1, c2, c3


def test_in_memory_connector_crud():
    connector = InMemoryVectorConnector()
    assert connector.count() == 0

    ent = Entity(
        entity_id="test.py::func",
        entity_type="function",
        file_path="test.py",
        lineno=1,
        end_lineno=5,
        source_code="def func(): pass",
    )
    vector = [0.1, 0.2, 0.3]

    upserted = connector.upsert([ent], [vector])
    assert upserted == 1
    assert connector.count() == 1

    # Query
    results = connector.query([0.1, 0.2, 0.3], top_k=1)
    assert len(results) == 1
    assert results[0]["entity_id"] == "test.py::func"
    assert pytest.approx(results[0]["score"], 0.001) == 1.0

    # Commit tracking
    assert connector.get_last_synced_commit() is None
    connector.set_last_synced_commit("abc1234")
    assert connector.get_last_synced_commit() == "abc1234"

    # Delete
    deleted = connector.delete(["test.py::func"])
    assert deleted == 1
    assert connector.count() == 0


def test_sync_vector_store_workflow(sample_git_repo):
    repo_dir, c1, c2, c3 = sample_git_repo
    cache = PredictiveCache(repo_path=repo_dir, strategy="changed_only")
    connector = InMemoryVectorConnector()

    # Step 1: Initial sync (c1 -> c2)
    result = cache.sync_vector_store(
        connector=connector,
        from_commit=c1,
        to_commit=c2,
    )

    assert isinstance(result, SyncResult)
    assert result.from_commit == c1
    assert result.to_commit == c2
    assert result.stale_upserted_count == 1  # Only fetch_user modified
    assert result.fresh_preserved_count >= 1  # helper.py and fetch_orders are fresh
    assert result.connector_name == "in_memory"
    assert connector.get_last_synced_commit() == c2
    assert connector.count() == 1
    assert "service.py::fetch_user" in connector.entities

    # Step 2: Incremental sync with automatic commit detection (from last synced c2 -> c3)
    result2 = cache.sync_vector_store(
        connector=connector,
        # from_commit omitted, should use connector.get_last_synced_commit() == c2
        to_commit=c3,
    )

    assert result2.from_commit == c2
    assert result2.to_commit == c3
    assert result2.deleted_count >= 1  # fetch_orders deleted in c3
    assert connector.get_last_synced_commit() == c3


def test_chroma_connector_with_mock():
    mock_collection = MagicMock()
    mock_collection.get.return_value = {"metadatas": [{"commit_hash": "commit_123"}]}

    connector = ChromaConnector(collection=mock_collection)

    ent = Entity(
        entity_id="app.py::main",
        entity_type="function",
        file_path="app.py",
        lineno=1,
        end_lineno=3,
        source_code="def main(): pass",
    )

    upserted = connector.upsert([ent], [[0.1, 0.2]])
    assert upserted == 1
    assert mock_collection.upsert.called

    assert connector.get_last_synced_commit() == "commit_123"
    connector.set_last_synced_commit("commit_456")
    assert mock_collection.upsert.call_count == 2


def test_qdrant_connector_with_mock():
    mock_client = MagicMock()
    mock_point = MagicMock()
    mock_point.payload = {"commit_hash": "qdrant_commit_1"}
    mock_client.retrieve.return_value = [mock_point]

    connector = QdrantConnector(client=mock_client, collection_name="code_collection")

    assert connector.get_last_synced_commit() == "qdrant_commit_1"

    connector.set_last_synced_commit("qdrant_commit_2")
    assert mock_client.upsert.called


def test_pinecone_connector_with_mock():
    mock_index = MagicMock()
    mock_index.describe_index_stats.return_value = {"dimension": 4, "total_vector_count": 2}
    mock_index.fetch.return_value = {
        "vectors": {"__psc_last_synced_commit__": {"metadata": {"commit_hash": "pc_c1"}}}
    }
    mock_index.query.return_value = {
        "matches": [
            {"id": "app.py::main", "score": 0.95, "metadata": {"source_code": "def main(): pass"}}
        ]
    }

    connector = PineconeConnector(index=mock_index, namespace="prod")
    ent = Entity("app.py::main", "function", "app.py", 1, 3, "def main(): pass")

    assert connector.upsert([ent], [[0.1, 0.2, 0.3, 0.4]]) == 1
    mock_index.upsert.assert_called_once()
    assert connector.get_last_synced_commit() == "pc_c1"
    connector.set_last_synced_commit("pc_c2")
    assert mock_index.upsert.call_count == 2
    results = connector.query([0.1, 0.2, 0.3, 0.4], top_k=1)
    assert len(results) == 1 and results[0]["entity_id"] == "app.py::main"
    assert connector.delete(["app.py::main"]) == 1


def test_pgvector_connector_with_mock():
    mock_conn = MagicMock()
    mock_cur = MagicMock()
    mock_conn.cursor.return_value.__enter__.return_value = mock_cur
    mock_cur.fetchone.side_effect = [("pg_c1",), (1,)]
    mock_cur.fetchall.return_value = [("app.py::main", 0.91, {"file_path": "app.py"}, "def main(): pass")]

    connector = PGVectorConnector(connection=mock_conn, table_name="psc_entities")
    ent = Entity("app.py::main", "function", "app.py", 1, 3, "def main(): pass")

    assert connector.upsert([ent], [[0.1, 0.2]]) == 1
    assert mock_conn.commit.called
    assert connector.get_last_synced_commit() == "pg_c1"
    connector.set_last_synced_commit("pg_c2")
    assert connector.count() == 1
    results = connector.query([0.1, 0.2], top_k=1)
    assert results[0]["entity_id"] == "app.py::main"
    assert connector.delete(["app.py::main"]) >= 1


def test_weaviate_connector_with_mock():
    mock_collection = MagicMock()
    mock_obj = MagicMock()
    mock_obj.properties = {"commit_hash": "wv_c1"}
    mock_collection.query.fetch_object_by_id.return_value = mock_obj

    connector = WeaviateConnector(collection=mock_collection)
    ent = Entity("app.py::main", "function", "app.py", 1, 3, "def main(): pass")

    assert connector.upsert([ent], [[0.1, 0.2]]) == 1
    assert mock_collection.data.insert_many.called
    assert connector.get_last_synced_commit() == "wv_c1"
    connector.set_last_synced_commit("wv_c2")
    assert mock_collection.data.insert.called
    assert connector.delete(["app.py::main"]) == 1


def test_faiss_connector_with_fake_faiss(monkeypatch, tmp_path):
    import sys
    import types
    import numpy as np

    class FakeIndexFlatIP:
        def __init__(self, dim):
            self.d = dim
            self.rows = []

        @property
        def ntotal(self):
            return len(self.rows)

        def add(self, mat):
            for row in mat:
                self.rows.append(row.copy())

        def search(self, q, k):
            if not self.rows:
                return np.zeros((1, k), dtype=np.float32), -np.ones((1, k), dtype=np.int64)
            mat = np.vstack(self.rows)
            sims = (mat @ q[0]).tolist()
            ranked = sorted(enumerate(sims), key=lambda x: x[1], reverse=True)[:k]
            scores = np.array([[s for _, s in ranked]], dtype=np.float32)
            idxs = np.array([[i for i, _ in ranked]], dtype=np.int64)
            return scores, idxs

        def reconstruct(self, pos):
            return self.rows[pos]

    fake_faiss = types.SimpleNamespace(
        IndexFlatIP=FakeIndexFlatIP,
        write_index=lambda idx, path: Path(path).write_bytes(b"fake"),
        read_index=lambda path: FakeIndexFlatIP(3),
    )
    monkeypatch.setitem(sys.modules, "faiss", fake_faiss)

    connector = FAISSConnector(dimension=3, index_dir=tmp_path / "faiss_idx")
    e1 = Entity("a.py::f1", "function", "a.py", 1, 2, "def f1(): pass")
    e2 = Entity("a.py::f2", "function", "a.py", 3, 4, "def f2(): pass")

    assert connector.upsert([e1, e2], [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0]]) == 2
    assert connector.count() == 2
    res = connector.query([1.0, 0.0, 0.0], top_k=1)
    assert res[0]["entity_id"] == "a.py::f1"

    connector.set_last_synced_commit("faiss_c1")
    assert connector.get_last_synced_commit() == "faiss_c1"
    assert (tmp_path / "faiss_idx" / "psc_meta.json").exists()

    assert connector.delete(["a.py::f1"]) == 1
    assert connector.count() == 1
