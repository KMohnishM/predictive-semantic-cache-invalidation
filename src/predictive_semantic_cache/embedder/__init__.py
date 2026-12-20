"""Embedder submodule for semantic representations, providers, and drift computation."""

try:
    from .embedding_manager import EmbeddingManager
except ImportError:
    EmbeddingManager = None

from .providers import (
    OpenAIEmbedder,
    OllamaEmbedder,
    HuggingFaceEmbedder,
    resolve_embedder,
)

__all__ = [
    "EmbeddingManager",
    "OpenAIEmbedder",
    "OllamaEmbedder",
    "HuggingFaceEmbedder",
    "resolve_embedder",
]
