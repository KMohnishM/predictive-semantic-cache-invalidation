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
