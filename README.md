# Predictive Semantic Cache Invalidation (`predictive-semantic-cache-invalidation`)

[![Documentation Status](https://readthedocs.org/projects/predictive-semantic-cache-invalidation/badge/?version=latest)](https://predictive-semantic-cache-invalidation.readthedocs.io/en/latest/)
[![CI Tests](https://github.com/KMohnishM/predictive-semantic-cache-invalidation/actions/workflows/ci.yml/badge.svg)](https://github.com/KMohnishM/predictive-semantic-cache-invalidation/actions/workflows/ci.yml)
[![License](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](LICENSE)
[![PyPI Version](https://img.shields.io/pypi/v/predictive-semantic-cache-invalidation.svg)](https://pypi.org/project/predictive-semantic-cache-invalidation/)
[![Python Versions](https://img.shields.io/pypi/pyversions/predictive-semantic-cache-invalidation.svg)](https://pypi.org/project/predictive-semantic-cache-invalidation/)

**Predictive Semantic Cache Invalidation** is an intelligent caching and re-indexing framework for Retrieval-Augmented Generation (RAG) and semantic code search systems.

When codebases evolve across Git commits, naively re-embedding every entity or file incurs prohibitive LLM and embedding API costs. Conversely, re-embedding only directly touched files ignores ripple effects in dependent call graphs. `predictive-semantic-cache-invalidation` solves this by using **Tree-Sitter AST call graphs**, **structural drift feature extraction**, and **calibrated machine learning** (LightGBM, Random Forest, HistGradientBoosting) to predict which code entities' semantic representations have drifted enough to require cache invalidation.

---

## Documentation

Comprehensive documentation, full API references, and step-by-step guides are available at **[Predictive Semantic Cache](https://predictive-semantic-cache-invalidation.readthedocs.io/en/latest/)**.

- **[Quickstart Guide](https://predictive-semantic-cache-invalidation.readthedocs.io/en/latest/quickstart/)**: Get up and running in under 5 minutes.
- **[Default ML vs Custom Model](https://predictive-semantic-cache-invalidation.readthedocs.io/en/latest/guides/default_vs_custom_model/)**: Learn how zero-config bundled prediction works vs. training on your own codebase.
- **[LlamaIndex Integration](https://predictive-semantic-cache-invalidation.readthedocs.io/en/latest/guides/llama_index/)**: Plug directly into LlamaIndex ingestion pipelines with `PredictiveCacheFilter`.
- **[GitHub Actions CI/CD](https://predictive-semantic-cache-invalidation.readthedocs.io/en/latest/guides/github_actions/)**: Automate selective cache invalidation in your CI/CD workflows.
- **[Python API Reference](https://predictive-semantic-cache-invalidation.readthedocs.io/en/latest/api/client/)**: Auto-generated docstrings and signatures for all core modules.

---

## System Architecture

![End-to-End Pipeline Architecture](assets/architecture.png)

The framework operates across three key phases:
1. **Offline Ground-Truth & Model Training**: Extracts call graphs, computes structural and semantic drift via leave-one-out rank displacement, and trains recall-calibrated ML models.
2. **Real-Time Git Commit Invalidation**: Processes git diffs, extracts lightweight static and evolutionary features, and evaluates code nodes through the trained predictor to identify stale entities.
3. **Production Vector-Store Refresh**: Selectively routes only stale nodes to neural embedding models, preserving fresh cached representations.

---

## Key Features

- **Tree-Sitter AST & Call-Graph Parser**: Multi-language parsing of classes, methods, functions, and call relationships across **Python**, **TypeScript**, **JavaScript**, **Go**, and **Java** without requiring full compiler environments.
- **Automatic Language Detection & Registry**: Pluggable `LanguageRegistry` architecture with per-file adapter routing and unified cross-language dependency graphs.
- **CI/CD Cost-Guard Reporting**: Dedicated `predictive-cache-report` CLI to measure cache retention rates, token savings, and generate formatted Markdown PR summaries.
- **Graph & Evolution Feature Extraction**: Computes structural metrics (centrality, degree, depth), evolutionary stats (churn, diff size, modification frequency), and Graph Transition Descriptors (GTD).
- **ML Drift Prediction**: Supports LightGBM, Random Forest, HistGradientBoosting, and ExtraTrees with recall-calibrated decision thresholds to ensure stale entities are never missed.
- **Drop-in LlamaIndex Integration**: Custom `CodeGraphNodeParser` and `PredictiveCacheFilter` transformation components that fit directly into standard LlamaIndex ingestion pipelines.
- **Comprehensive Benchmarking Suite**: CLI and reporting utilities to evaluate retrieval retention vs. full re-indexing and update cost.

---

## Installation

### Core (Lightweight)
```bash
pip install predictive-semantic-cache-invalidation
```

### With LlamaIndex Integration
```bash
pip install "predictive-semantic-cache-invalidation[llamaindex]"
```

### With LightGBM Support
```bash
pip install "predictive-semantic-cache-invalidation[lightgbm]"
```

### All Dependencies (Benchmarking, Evaluation & Embeddings)
```bash
pip install "predictive-semantic-cache-invalidation[all]"
```

---

## Quickstart

### 1. Zero-Config Predictive Invalidation (Default ML)

The easiest way to use the library. Automatically loads the bundled 50 KB pre-trained model:

```python
from predictive_semantic_cache import PredictiveCache

# Point to your repository (auto-detects Python, TypeScript, Go, Java, etc.)
cache = PredictiveCache(repo_path=".")

# Detect functions and classes requiring re-embedding between Git commits
stale_entities = cache.get_stale_entities(from_commit="HEAD~1", to_commit="HEAD")

print(f"Entities requiring re-indexing: {len(stale_entities)}")
for ent in stale_entities:
    print(f" -> {ent.name} in {ent.file_path}:{ent.lineno}")
```

---

### 2. Polyglot & Multi-Language Support

`PredictiveCache` supports multi-language codebases out of the box:
* **Python** (`.py`)
* **TypeScript** (`.ts`, `.tsx`)
* **JavaScript** (`.js`, `.jsx`, `.mjs`, `.cjs`)
* **Go** (`.go`)
* **Java** (`.java`)

```python
from predictive_semantic_cache import PredictiveCache

# Auto-detect all languages present in the repository:
cache = PredictiveCache(repo_path="./my-monorepo")

# Or explicitly restrict to specific languages:
cache = PredictiveCache(repo_path="./my-repo", languages=["typescript", "python"])
```

---

### 3. Custom Model Training & Inference

You can also train a custom `DriftPredictor` model tailored specifically to your codebase's architecture and Git history:

```python
from predictive_semantic_cache import PredictiveCache

# Point to your own fine-tuned .pkl artifact
cache = PredictiveCache(
    repo_path=".",
    model_path="models/custom_drift_predictor.pkl",
    threshold=0.55,  # Optional custom threshold
)
stale_entities = cache.get_stale_entities("HEAD~1", "HEAD")
```
*For complete instructions on extracting features and training your own model, see [examples/05_train_custom_model.py](examples/05_train_custom_model.py) or [scripts/train_polyglot_model.py](scripts/train_polyglot_model.py).*

---

### 4. LlamaIndex Ingestion Pipeline

Integrate predictive cache invalidation directly into your LlamaIndex RAG pipeline:

```python
from predictive_semantic_cache.integrations.llama_index import (
    build_predictive_ingestion_pipeline,
)

# Build pipeline (auto-detects languages and loads default model)
pipeline = build_predictive_ingestion_pipeline(
    repo_path="./my-repo",
    predictor_or_path=None,  # Or pass your custom model path
)

nodes = pipeline["node_parser"].parse_repository()
stale_nodes = pipeline["cache_filter"](nodes)

# Only stale nodes proceed to embedding and vector store upsert!
print(f"Total nodes: {len(nodes)} -> Re-embedding only: {len(stale_nodes)}")
```

---

## CI/CD Cost-Guard & PR Reporting CLI

Generate instant semantic cache invalidation and token cost-savings reports on pull requests or git diffs:

```bash
predictive-cache-report --from main --to HEAD --format markdown --output pr_report.md
```

Or write directly to GitHub Actions Step Summary (`$GITHUB_STEP_SUMMARY`):
```bash
predictive-cache-report --from ${{ github.event.pull_request.base.sha }} --to ${{ github.event.pull_request.head.sha }} --format github_step_summary
```

A complete, ready-to-use GitHub Actions workflow is provided at [`.github/workflows/predictive_cache_pr.yml`](.github/workflows/predictive_cache_pr.yml).

---

## Direct Vector Database Synchronization

Instead of writing manual glue code to embed drifted entities, purge deleted functions, and update your vector database, synchronize your vector store in a single call:

```python
from predictive_semantic_cache import PredictiveCache
from predictive_semantic_cache.connectors import ChromaConnector, QdrantConnector, InMemoryVectorConnector

cache = PredictiveCache(repo_path=".")

# 1. Connect to ChromaDB (or QdrantClient / InMemoryVectorConnector)
connector = ChromaConnector(collection=my_chroma_collection)

# 2. Sync from last known commit to HEAD (or specify from_commit / to_commit)
result = cache.sync_vector_store(
    connector=connector,
    from_commit="HEAD~1",
    to_commit="HEAD",
    # embedder=my_embed_fn  # Optional: custom embedding function or model
)

print(f"Upserted drifted entities: {result.stale_upserted_count}")
print(f"Purged deleted entities: {result.deleted_count}")
print(f"Estimated token savings: {result.estimated_tokens_saved} tokens")
```

---

## Pre-commit Hook Integration

Keep developer vector stores fresh automatically on local commits or pushes with pre-commit:

```yaml
# .pre-commit-config.yaml
repos:
  - repo: https://github.com/KMohnishM/predictive-semantic-cache-invalidation
    rev: v0.2.1
    hooks:
      - id: predictive-cache-report
        stages: [pre-push, post-commit]
```

---

## Examples & Tutorials

Check out the [`examples/`](examples/) directory for complete, copy-pasteable workflows:

- **[01_basic_usage.py](examples/01_basic_usage.py)**: Basic API, summary statistics, and graph heuristics.
- **[02_llama_index_pipeline.py](examples/02_llama_index_pipeline.py)**: End-to-end LlamaIndex RAG ingestion pipeline.
- **[03_github_actions/](examples/03_github_actions/)**: Ready-to-use GitHub Actions workflow and re-indexing script.
- **[04_benchmark_custom_repo.py](examples/04_benchmark_custom_repo.py)**: Running comparative benchmarks.
- **[05_train_custom_model.py](examples/05_train_custom_model.py)**: Training a custom `DriftPredictor` model on your commit history.

---

### Standalone Code Graph & AST Parsing

```python
from predictive_semantic_cache import TreeSitterRepoParser

# Initialize parser on a target repository (supports Python, TypeScript, Go, Java)
parser = TreeSitterRepoParser(repo_path="./my-repo")
parser.parse_directory("./my-repo")

# Access extracted entities (classes, functions, methods, structs)
for entity_id, entity in parser.entities.items():
    print(f"Entity: {entity_id} ({entity.entity_type}) at {entity.file_path}:{entity.lineno}")

# Query caller/callee relationships
graph = parser.get_graph()
callers = list(graph.predecessors("service.ts::runPipeline"))
callees = list(graph.successors("service.ts::runPipeline"))
```

---

## Benchmarking CLI

The package bundles a reproducible retrieval benchmark CLI to measure staleness cost and retrieval fidelity (Lost@k, MRR, NDCG):

```bash
predictive-cache-benchmark --repo-path ./my-repo --num-commits 10 --strategies predictive_ml,changed_only,full_reindex
```

To restrict to specific languages during benchmarking:
```bash
predictive-cache-benchmark --repo-path ./my-repo --languages typescript python
```

---

## Authors & Contributors

- **Kodukulla Mohnish Mythreya** ([@KMohnishM](https://github.com/KMohnishM) - `kmohnishm@gmail.com`)
- **Aditya Narayan Bhandari** ([@TheUnnamedOne-design](https://github.com/TheUnnamedOne-design) - `aditya07.11.04.12@gmail.com`)
- **Tarun Chebolu** ([@NonCompactdesign](https://github.com/NonCompactdesign) - `chebolutarun5@gmail.com`)

---

## License

This project is licensed under the Apache 2.0 License. See the [LICENSE](LICENSE) file for details.
