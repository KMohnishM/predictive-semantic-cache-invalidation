# Changelog

All notable changes to `predictive-semantic-cache-invalidation` are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.2.1] - 2026-12-20

### Added
- **Multi-Language AST & Call-Graph Support**: Added `LanguageAdapter` and `LanguageRegistry` with Tree-sitter parsing and two-pass call-graph resolution for **Python**, **TypeScript**, **JavaScript**, **Go**, and **Java**, with automatic repository language detection and explicit `languages=[...]` filtering.
- **In-Memory Git Snapshot Parsing**: Added `TreeSitterRepoParser.parse_file_content()` for parsing historical Git blobs in memory without checking out commits.
- **Direct Vector DB Connectors (`predictive_semantic_cache.connectors`)**:
  - `InMemoryVectorConnector` (zero-dependency local cosine search)
  - `ChromaConnector` (ChromaDB)
  - `QdrantConnector` (Qdrant with deterministic UUID5 IDs)
  - `PineconeConnector` (Pinecone indexes with optional namespaces)
  - `FAISSConnector` (local FAISS `IndexFlatIP` with optional disk persistence)
  - `PGVectorConnector` (PostgreSQL + `pgvector`)
  - `WeaviateConnector` (Weaviate v4 collections)
- **One-Line Vector Store Sync**: Added `PredictiveCache.sync_vector_store()` with selective re-embedding of drifted entities, automatic garbage collection of deleted/renamed entities, and commit-state tracking.
- **Turnkey Embedding Providers (`predictive_semantic_cache.embedder`)**: Added `OpenAIEmbedder`, `OllamaEmbedder` (zero extra dependencies), `HuggingFaceEmbedder`, and shorthand resolution (`"openai"`, `"ollama:nomic-embed-text"`, `"hf:BAAI/bge-small-en-v1.5"`).
- **CI/CD Cost-Guard PR Reporter**: Added `SemanticCacheReporter`, the `predictive-cache-report` CLI, and `.github/workflows/predictive_cache_pr.yml` to compute cache retention, token savings, and USD savings on pull requests.
- **Pre-commit Hook**: Added `.pre-commit-hooks.yaml` for `pre-push` and `post-commit` stages.
- **Polyglot Model Training Script**: Added `scripts/train_polyglot_model.py` for mining multi-language commit histories and training calibrated drift predictors.
- **Optional Dependency Extras**: Added `connectors` and `embeddings` extras (and updated `all`) in `pyproject.toml`.

### Changed
- Upgraded `CodeGraphNodeParser` and `build_predictive_ingestion_pipeline` in the LlamaIndex integration to support all 5 languages.
- Added `--languages` flag to the `predictive-cache-benchmark` CLI.
- Added language-calibrated default thresholds (`DEFAULT_LANGUAGE_THRESHOLDS`) in `PredictiveCache`.

### Fixed
- Normalized `\r\n` vs `\n` line endings in `semantic_modification.py` to prevent false-positive drift detections on Windows.

## [0.1.0] - 2026-11-04

### Added
- Initial PyPI release with Python Tree-sitter call-graph parsing, structural drift feature extraction, bundled `default_drift_predictor.pkl`, `PredictiveCache` facade, LlamaIndex integration, and retrieval benchmarking CLI.
