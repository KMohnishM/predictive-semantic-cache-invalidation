"""High-level client facade for predictive semantic cache invalidation."""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Set, Union

import numpy as np
import pandas as pd

from .parser.git_helper import GitHelper
from .parser.tree_sitter_repo_parser import TreeSitterRepoParser, Entity
from .parser.languages import LanguageRegistry
from .extractor.feature_extractor import FeatureExtractor
from .extractor.semantic_modification import compute_source_changed_entities
from .predictor.predictor import DriftPredictor, positive_class_proba
from .connectors.base import BaseVectorConnector, SyncResult
from .embedder.providers import resolve_embedder

logger = logging.getLogger(__name__)

# Built-in bundled default model path
DEFAULT_MODEL_PATH = Path(__file__).resolve().parent / "models" / "default_drift_predictor.pkl"

# Calibrated decision thresholds per language
DEFAULT_LANGUAGE_THRESHOLDS: Dict[str, float] = {
    "python": 0.50,
    "typescript": 0.48,
    "javascript": 0.48,
    "go": 0.52,
    "java": 0.50,
}


class PredictiveCache:
    """High-level facade for predictive semantic cache invalidation across Git revisions.

    Provides a clean, unified API for detecting which code entities (functions, classes)
    experience semantic drift after Git commits and require vector re-indexing.

    Supports:
      1. Default ML (Zero-Config): Auto-loads the bundled pre-trained 50 KB model.
      2. Custom ML: Loads user-supplied .pkl artifact trained on custom commit history.
      3. Graph Heuristics: Deterministic call-graph traversal (changed_only, fixed_hop).
      4. Polyglot / Multi-Language: Supports Python, TypeScript, JavaScript, Go, and Java.
      5. Direct Vector DB Sync: Automatically syncs Qdrant, ChromaDB, or in-memory vector stores.

    Example:
        >>> from predictive_semantic_cache import PredictiveCache
        >>> cache = PredictiveCache(repo_path=".")
        >>> stale = cache.get_stale_entities("HEAD~1", "HEAD")
        >>> print(f"Re-embed {len(stale)} entities")
    """

    def __init__(
        self,
        repo_path: Union[str, Path] = ".",
        model_path: Optional[Union[str, Path]] = None,
        strategy: str = "predictive_ml",
        hop_k: int = 1,
        threshold: Optional[float] = None,
        languages: Optional[Union[str, List[str]]] = None,
    ) -> None:
        """Initialize PredictiveCache.

        Args:
            repo_path: Path to the target Git repository root.
            model_path: Path to custom trained DriftPredictor .pkl artifact.
                If None and strategy is 'predictive_ml', loads the default bundled model.
            strategy: Invalidation strategy: 'predictive_ml', 'changed_only', or 'fixed_hop'.
            hop_k: Maximum hops in the call graph for 'fixed_hop' strategy (default: 1).
            threshold: Probability threshold for marking an entity as stale. If None,
                uses the language-calibrated decision threshold.
            languages: Explicit programming language(s) to process (e.g. 'python',
                ['python', 'typescript']). If None, auto-detects from repository files.
        """
        self.repo_path = Path(repo_path).resolve()
        if not self.repo_path.exists():
            raise FileNotFoundError(f"Repository path does not exist: {self.repo_path}")

        # Language selection: explicit or auto-detect
        if languages is not None:
            if isinstance(languages, str):
                self.languages = [languages.lower()]
            else:
                self.languages = [l.lower() for l in languages]
        else:
            self.languages = LanguageRegistry.detect_languages_in_directory(self.repo_path)

        self.strategy = strategy.lower()
        self.hop_k = hop_k
        self.threshold = threshold
        self.git_helper = GitHelper(str(self.repo_path))

        # Model initialization
        self.predictor: Optional[DriftPredictor] = None
        self.model_path = model_path

        if self.strategy == "predictive_ml":
            self._init_predictor(model_path)

    def _init_predictor(self, model_path: Optional[Union[str, Path]]) -> None:
        """Load default or custom DriftPredictor artifact."""
        target_path: Path
        if model_path is not None:
            target_path = Path(model_path).resolve()
            if not target_path.exists():
                raise FileNotFoundError(f"Custom model artifact not found at: {target_path}")
            logger.info(f"Loading custom DriftPredictor from {target_path}")
        else:
            target_path = DEFAULT_MODEL_PATH
            if not target_path.exists():
                raise FileNotFoundError(
                    f"Default bundled model not found at {DEFAULT_MODEL_PATH}. "
                    "Ensure package was installed with package data."
                )
            logger.info(f"Loading default bundled DriftPredictor from {target_path}")

        self.predictor = DriftPredictor.load_artifact(str(target_path))
        self.model_path = target_path

    def _get_effective_threshold(self) -> float:
        """Calculate effective decision threshold, using language calibration when applicable."""
        if self.threshold is not None:
            return self.threshold

        primary_lang = self.languages[0] if self.languages else "python"
        base_threshold = getattr(self.predictor, "decision_threshold", 0.5)

        if primary_lang in DEFAULT_LANGUAGE_THRESHOLDS:
            return DEFAULT_LANGUAGE_THRESHOLDS[primary_lang]

        return base_threshold

    def get_stale_entities(
        self,
        from_commit: str,
        to_commit: str,
    ) -> List[Entity]:
        """Detect entities that experienced semantic drift between two commits.

        Args:
            from_commit: Base Git commit hash or ref (e.g. 'main~1', 'HEAD~1').
            to_commit: Target Git commit hash or ref (e.g. 'main', 'HEAD').

        Returns:
            List of Entity instances requiring re-embedding in the vector store.
        """
        stale_ids = self.get_stale_entity_ids(from_commit, to_commit)
        curr_parser = TreeSitterRepoParser(str(self.repo_path), language=self.languages)
        curr_parser.parse_directory(str(self.repo_path))

        result: List[Entity] = []
        for eid in stale_ids:
            ent = curr_parser.get_entity(eid)
            if ent is not None:
                result.append(ent)
        return result

    def get_stale_entity_ids(
        self,
        from_commit: str,
        to_commit: str,
    ) -> List[str]:
        """Detect entity IDs that experienced semantic drift between two commits.

        Args:
            from_commit: Base Git commit hash or ref.
            to_commit: Target Git commit hash or ref.

        Returns:
            List of unique entity IDs requiring re-indexing.
        """
        modified_files = self.git_helper.get_modified_files(from_commit, to_commit)
        if not modified_files:
            logger.info("No files modified between commits. Zero entities stale.")
            return []

        curr_parser = TreeSitterRepoParser(str(self.repo_path), language=self.languages)
        curr_parser.parse_directory(str(self.repo_path))
        all_entity_ids = list(curr_parser.entities.keys())

        if not all_entity_ids:
            return []

        prev_parser = self._build_parser_at_commit(from_commit, modified_files)
        directly_changed = compute_source_changed_entities(
            parser_prev=prev_parser,
            parser_curr=curr_parser,
            modified_files=modified_files,
        )

        if self.strategy == "changed_only":
            return sorted(directly_changed)

        if self.strategy == "fixed_hop":
            expanded = set(directly_changed)
            for eid in directly_changed:
                try:
                    expanded.update(curr_parser.get_dependents(eid, max_hops=self.hop_k))
                except Exception as e:
                    logger.debug(f"Could not get dependents for {eid}: {e}")
            return sorted(expanded)

        # Strategy: predictive_ml
        if self.predictor is None:
            raise RuntimeError("Predictor model is not loaded for predictive_ml strategy.")

        candidates = set(directly_changed)
        for eid in directly_changed:
            try:
                candidates.update(curr_parser.get_dependents(eid, max_hops=2))
            except Exception:
                pass

        if not candidates:
            for eid, ent in curr_parser.entities.items():
                if ent.file_path in modified_files:
                    candidates.add(eid)

        if not candidates:
            return sorted(directly_changed)

        extractor = FeatureExtractor(curr_parser, parser_a=prev_parser)
        features: Dict[str, Dict[str, float]] = {}
        candidate_list = list(candidates)

        for eid in candidate_list:
            feats = extractor.extract_features(eid, modified_entities=directly_changed)
            features[eid] = feats

        features_df = pd.DataFrame.from_dict(features, orient="index")

        if hasattr(self.predictor, "feature_names") and self.predictor.feature_names:
            features_df = features_df.reindex(columns=self.predictor.feature_names, fill_value=0.0)

        X = features_df.values

        if hasattr(self.predictor, "predict_proba"):
            raw_probs = self.predictor.predict_proba(X)
            if raw_probs is not None:
                probs = positive_class_proba(getattr(self.predictor, "model", None), raw_probs)
            else:
                probs = self.predictor.predict(X)
        else:
            probs = self.predictor.predict(X)

        effective_threshold = self._get_effective_threshold()

        stale: Set[str] = set(directly_changed)
        for eid, prob in zip(candidate_list, probs):
            if prob >= effective_threshold:
                stale.add(eid)

        return sorted(stale)

    def get_stale_summary(
        self,
        from_commit: str,
        to_commit: str,
    ) -> Dict[str, Any]:
        """Return a structured summary of invalidation results."""
        curr_parser = TreeSitterRepoParser(str(self.repo_path), language=self.languages)
        curr_parser.parse_directory(str(self.repo_path))
        total = len(curr_parser.entities)

        stale_ids = self.get_stale_entity_ids(from_commit, to_commit)
        stale_count = len(stale_ids)
        ratio = (stale_count / total) if total > 0 else 0.0

        return {
            "from_commit": from_commit,
            "to_commit": to_commit,
            "total_entities": total,
            "stale_count": stale_count,
            "reembed_ratio": ratio,
            "strategy": self.strategy,
            "languages": self.languages,
            "model_path": str(self.model_path) if self.model_path else None,
            "stale_entity_ids": stale_ids,
        }

    def sync_vector_store(
        self,
        connector: BaseVectorConnector,
        from_commit: Optional[str] = None,
        to_commit: str = "HEAD",
        embedder: Optional[Union[Callable[[Sequence[str]], Sequence[Sequence[float]]], Any]] = None,
        cost_per_1k_tokens: float = 0.0001,
        avg_tokens_per_entity: int = 250,
    ) -> SyncResult:
        """Synchronize a vector store directly with Git revision changes.

        - Automatically detects deleted entities between commits and purges them.
        - Automatically detects drifted/stale entities, embeds them, and upserts them.
        - Preserves fresh entities in the vector store without re-embedding.
        - Saves the latest synchronized commit hash in the connector.

        Args:
            connector: Target BaseVectorConnector instance (ChromaConnector, QdrantConnector, InMemoryVectorConnector).
            from_commit: Base Git commit hash or ref. If None, retrieves the last synced commit from
                         the connector, or falls back to 'HEAD~1'.
            to_commit: Target Git commit hash or ref (default: 'HEAD').
            embedder: Provider shorthand (``"openai"``, ``"ollama:nomic-embed-text"``,
                      ``"huggingface:BAAI/bge-small-en-v1.5"``), a callable taking a
                      sequence of strings, or an object with ``.encode()`` (e.g.
                      ``OpenAIEmbedder``, ``SentenceTransformer``). If None, uses a
                      deterministic fallback.
            cost_per_1k_tokens: Embedding token price in USD for savings reporting.
            avg_tokens_per_entity: Average token estimate per function/class.

        Returns:
            SyncResult summary object.
        """
        actual_from = from_commit or connector.get_last_synced_commit() or "HEAD~1"

        logger.info(
            f"Synchronizing vector store [{connector.connector_name}] "
            f"from {actual_from[:8]} to {to_commit[:8]}..."
        )

        # 1. Parse current directory state
        curr_parser = TreeSitterRepoParser(str(self.repo_path), language=self.languages)
        curr_parser.parse_directory(str(self.repo_path))
        total_entities = len(curr_parser.entities)

        # 2. Identify deleted entities
        modified_files = self.git_helper.get_modified_files(actual_from, to_commit)
        prev_parser = self._build_parser_at_commit(actual_from, modified_files)

        deleted_ids: List[str] = []
        if prev_parser:
            for eid in prev_parser.entities:
                if eid not in curr_parser.entities:
                    deleted_ids.append(eid)

        deleted_count = 0
        if deleted_ids:
            deleted_count = connector.delete(deleted_ids)
            logger.info(f"Purged {deleted_count} deleted entities from {connector.connector_name}.")

        # 3. Identify and embed stale entities
        stale_entities = self.get_stale_entities(actual_from, to_commit)
        stale_count = len(stale_entities)
        fresh_count = max(0, total_entities - stale_count)

        upserted_count = 0
        if stale_entities:
            texts = [ent.source_code for ent in stale_entities]

            resolved_embedder = resolve_embedder(embedder)

            if resolved_embedder is not None:
                if callable(resolved_embedder):
                    embeddings = resolved_embedder(texts)
                elif hasattr(resolved_embedder, "encode"):
                    embeddings = resolved_embedder.encode(texts)
                else:
                    raise TypeError(f"Unsupported embedder object: {type(resolved_embedder)}")
            else:
                # Deterministic normalized unit-vector fallback
                embeddings = []
                for ent in stale_entities:
                    seed = hash(ent.entity_id) & 0xFFFFFFFF
                    rng = np.random.RandomState(seed)
                    vec = rng.randn(128).astype(np.float32)
                    vec /= np.linalg.norm(vec)
                    embeddings.append(vec.tolist())

            upserted_count = connector.upsert(stale_entities, embeddings)
            logger.info(f"Upserted {upserted_count} drifted entities to {connector.connector_name}.")

        # 4. Update the sync tracker in the connector
        connector.set_last_synced_commit(to_commit)

        # 5. Compute token and dollar savings
        tokens_full = total_entities * avg_tokens_per_entity
        tokens_selective = stale_count * avg_tokens_per_entity
        tokens_saved = max(0, tokens_full - tokens_selective)

        cost_full = (tokens_full / 1000.0) * cost_per_1k_tokens
        cost_selective = (tokens_selective / 1000.0) * cost_per_1k_tokens
        cost_saved = max(0.0, cost_full - cost_selective)
        ratio = (stale_count / total_entities) if total_entities > 0 else 0.0

        return SyncResult(
            from_commit=actual_from,
            to_commit=to_commit,
            total_entities=total_entities,
            stale_upserted_count=upserted_count,
            fresh_preserved_count=fresh_count,
            deleted_count=deleted_count,
            estimated_tokens_saved=tokens_saved,
            estimated_cost_saved_usd=cost_saved,
            reembed_ratio=ratio,
            connector_name=connector.connector_name,
        )

    def _build_parser_at_commit(
        self,
        commit_hash: str,
        modified_files: List[str],
    ) -> Optional[TreeSitterRepoParser]:
        """Construct a lightweight TreeSitterRepoParser for files at an earlier commit."""
        try:
            parser = TreeSitterRepoParser(str(self.repo_path), language=self.languages)
            supported_exts = LanguageRegistry.get_all_supported_extensions(set(self.languages))

            for fpath in modified_files:
                ext = Path(fpath).suffix.lower()
                if ext not in supported_exts:
                    continue
                content = self.git_helper.get_file_content_at_commit(commit_hash, fpath)
                if content is not None:
                    parser.parse_file_content(fpath, content)
            return parser
        except Exception as e:
            logger.debug(f"Could not build parser at commit {commit_hash}: {e}")
            return None
