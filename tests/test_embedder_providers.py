"""Unit tests for turnkey embedding providers and shorthand resolution."""

import json
import sys
import types
from unittest.mock import MagicMock
import pytest

from predictive_semantic_cache import (
    OpenAIEmbedder,
    OllamaEmbedder,
    HuggingFaceEmbedder,
    PredictiveCache,
    InMemoryVectorConnector,
)
from predictive_semantic_cache.embedder.providers import resolve_embedder


def test_resolve_embedder_shorthands():
    assert resolve_embedder(None) is None

    fn = lambda texts: [[0.1, 0.2] for _ in texts]
    assert resolve_embedder(fn) is fn

    oai = resolve_embedder("openai")
    assert isinstance(oai, OpenAIEmbedder)
    assert oai.model == "text-embedding-3-small"

    oai_custom = resolve_embedder("openai:text-embedding-3-large")
    assert isinstance(oai_custom, OpenAIEmbedder)
    assert oai_custom.model == "text-embedding-3-large"

    oll = resolve_embedder("ollama:mxbai-embed-large")
    assert isinstance(oll, OllamaEmbedder)
    assert oll.model == "mxbai-embed-large"

    hf = resolve_embedder("hf:all-MiniLM-L6-v2")
    assert isinstance(hf, HuggingFaceEmbedder)
    assert hf.model_name == "all-MiniLM-L6-v2"

    with pytest.raises(ValueError):
        resolve_embedder("unknown_provider")


def test_openai_embedder_mock(monkeypatch):
    fake_client = MagicMock()
    fake_client.embeddings.create.return_value = types.SimpleNamespace(
        data=[
            types.SimpleNamespace(embedding=[0.1, 0.2]),
            types.SimpleNamespace(embedding=[0.3, 0.4]),
        ]
    )
    fake_openai_mod = types.SimpleNamespace(OpenAI=MagicMock(return_value=fake_client))
    monkeypatch.setitem(sys.modules, "openai", fake_openai_mod)

    embedder = OpenAIEmbedder(api_key="test-key")
    vecs = embedder(["def a(): pass", "def b(): pass"])
    assert vecs == [[0.1, 0.2], [0.3, 0.4]]
    fake_client.embeddings.create.assert_called_once()


def test_ollama_embedder_mock(monkeypatch):
    class FakeResponse:
        def __init__(self, payload):
            self._payload = payload

        def read(self):
            return json.dumps(self._payload).encode("utf-8")

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def fake_urlopen(req, timeout=30.0):
        assert req.full_url.endswith("/api/embed")
        return FakeResponse({"embeddings": [[0.5, 0.6]]})

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)

    embedder = OllamaEmbedder(model="nomic-embed-text")
    vecs = embedder.encode(["def x(): return 1"])
    assert vecs == [[0.5, 0.6]]


def test_huggingface_embedder_mock(monkeypatch):
    import numpy as np

    fake_st_instance = MagicMock()
    fake_st_instance.encode.return_value = np.array([[0.7, 0.8]], dtype=np.float32)
    fake_st_mod = types.SimpleNamespace(
        SentenceTransformer=MagicMock(return_value=fake_st_instance)
    )
    monkeypatch.setitem(sys.modules, "sentence_transformers", fake_st_mod)

    embedder = HuggingFaceEmbedder(model_name="BAAI/bge-small-en-v1.5")
    vecs = embedder(["def y(): return 2"])
    assert len(vecs) == 1
    assert pytest.approx(vecs[0], 0.001) == [0.7, 0.8]


def test_sync_vector_store_with_embedder_shorthand(tmp_path, monkeypatch):
    import subprocess

    repo_dir = tmp_path / "ollama_sync_repo"
    repo_dir.mkdir()
    subprocess.run(["git", "init"], cwd=repo_dir, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Tester"], cwd=repo_dir, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo_dir, check=True, capture_output=True)

    f1 = repo_dir / "app.py"
    f1.write_text("def greet():\n    return 'hi'\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo_dir, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo_dir, check=True, capture_output=True)
    c1 = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo_dir, check=True, capture_output=True, text=True).stdout.strip()

    f1.write_text("def greet():\n    return 'hello world'\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo_dir, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "update"], cwd=repo_dir, check=True, capture_output=True)
    c2 = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo_dir, check=True, capture_output=True, text=True).stdout.strip()

    monkeypatch.setattr(OllamaEmbedder, "encode", lambda self, texts: [[0.25, 0.75] for _ in texts])

    cache = PredictiveCache(repo_path=repo_dir, strategy="changed_only")
    connector = InMemoryVectorConnector()
    result = cache.sync_vector_store(
        connector=connector,
        from_commit=c1,
        to_commit=c2,
        embedder="ollama:nomic-embed-text",
    )
    assert result.stale_upserted_count == 1
    assert connector.count() == 1
