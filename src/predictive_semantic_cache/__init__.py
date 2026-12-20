"""Predictive Semantic Cache Invalidation for LLM/RAG Indexing.

Predictive Semantic Cache Invalidation tracks semantic code drift across Git commits
using AST & call-graph feature extraction and machine learning, selectively re-embedding
only drifted entities while preserving fresh cache entries across multiple programming languages.
"""

__version__ = "0.2.1"

from .client import PredictiveCache, DEFAULT_MODEL_PATH
from .parser.tree_sitter_repo_parser import TreeSitterRepoParser, Entity
from .parser.languages import (
    LanguageAdapter,
    LanguageRegistry,
    PythonAdapter,
    TypeScriptAdapter,
    JavaScriptAdapter,
    GoAdapter,
    JavaAdapter,
)
from .extractor.feature_extractor import FeatureExtractor
from .predictor.predictor import DriftPredictor, positive_class_proba
from .integrations.llama_index import (
    CodeGraphNodeParser,
    PredictiveCacheFilter,
    build_predictive_ingestion_pipeline,
)
from .ci.reporter import SemanticCacheReporter
from .connectors import (
    BaseVectorConnector,
    SyncResult,
    InMemoryVectorConnector,
    ChromaConnector,
    QdrantConnector,
    PineconeConnector,
    FAISSConnector,
    PGVectorConnector,
    WeaviateConnector,
)
from .embedder import (
    OpenAIEmbedder,
    OllamaEmbedder,
    HuggingFaceEmbedder,
)

__all__ = [
    "__version__",
    "PredictiveCache",
    "DEFAULT_MODEL_PATH",
    "TreeSitterRepoParser",
    "Entity",
    "LanguageAdapter",
    "LanguageRegistry",
    "PythonAdapter",
    "TypeScriptAdapter",
    "JavaScriptAdapter",
    "GoAdapter",
    "JavaAdapter",
    "FeatureExtractor",
    "DriftPredictor",
    "positive_class_proba",
    "CodeGraphNodeParser",
    "PredictiveCacheFilter",
    "build_predictive_ingestion_pipeline",
    "SemanticCacheReporter",
    "BaseVectorConnector",
    "SyncResult",
    "InMemoryVectorConnector",
    "ChromaConnector",
    "QdrantConnector",
    "PineconeConnector",
    "FAISSConnector",
    "PGVectorConnector",
    "WeaviateConnector",
    "OpenAIEmbedder",
    "OllamaEmbedder",
    "HuggingFaceEmbedder",
]
