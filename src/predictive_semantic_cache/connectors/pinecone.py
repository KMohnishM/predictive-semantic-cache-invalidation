"""Pinecone vector database connector."""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional, Sequence

from ..parser.tree_sitter_repo_parser import Entity
from .base import BaseVectorConnector

logger = logging.getLogger(__name__)

COMMIT_TRACKER_ID = "__psc_last_synced_commit__"


def _entity_metadata(ent: Entity, extra: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    meta: Dict[str, Any] = {
        "entity_id": ent.entity_id,
        "file_path": ent.file_path,
        "entity_type": ent.entity_type,
        "lineno": int(ent.lineno),
        "end_lineno": int(ent.end_lineno),
        "complexity": float(ent.cyclomatic_complexity),
        "source_code": ent.source_code,
    }
    if extra:
        meta.update(extra)
    return meta


class PineconeConnector(BaseVectorConnector):
    """Direct connector for Pinecone indexes."""

    connector_name = "pinecone"

    def __init__(
        self,
        index: Any,
        namespace: str = "",
        dimension: Optional[int] = None,
    ) -> None:
        """Initialize PineconeConnector.

        Args:
            index: A Pinecone Index instance (e.g. ``pc.Index("my-index")``).
            namespace: Optional Pinecone namespace to isolate vectors.
            dimension: Optional embedding dimension for commit-tracker dummy vectors.
        """
        self.index = index
        self.namespace = namespace
        self._dimension = dimension

    def _resolve_dimension(self) -> int:
        if self._dimension is not None:
            return self._dimension
        try:
            stats = self.index.describe_index_stats()
            dim = getattr(stats, "dimension", None)
            if dim is None and isinstance(stats, dict):
                dim = stats.get("dimension")
            if dim:
                self._dimension = int(dim)
                return self._dimension
        except Exception:
            pass
        return 384

    def upsert(
        self,
        entities: Sequence[Entity],
        embeddings: Sequence[Sequence[float]],
        metadata: Optional[Sequence[Dict[str, Any]]] = None,
    ) -> int:
        if not entities:
            return 0

        vectors = []
        for idx, (ent, vec) in enumerate(zip(entities, embeddings)):
            vec_list = [float(x) for x in vec]
            if self._dimension is None and vec_list:
                self._dimension = len(vec_list)
            extra = metadata[idx] if metadata and idx < len(metadata) else None
            vectors.append({
                "id": ent.entity_id,
                "values": vec_list,
                "metadata": _entity_metadata(ent, extra),
            })

        kwargs: Dict[str, Any] = {"vectors": vectors}
        if self.namespace:
            kwargs["namespace"] = self.namespace
        self.index.upsert(**kwargs)
        return len(vectors)

    def delete(self, entity_ids: Sequence[str]) -> int:
        if not entity_ids:
            return 0
        clean_ids = list(entity_ids)
        try:
            kwargs: Dict[str, Any] = {"ids": clean_ids}
            if self.namespace:
                kwargs["namespace"] = self.namespace
            self.index.delete(**kwargs)
            return len(clean_ids)
        except Exception as e:
            logger.warning(f"Error deleting entities from Pinecone: {e}")
            return 0

    def get_last_synced_commit(self) -> Optional[str]:
        try:
            kwargs: Dict[str, Any] = {"ids": [COMMIT_TRACKER_ID]}
            if self.namespace:
                kwargs["namespace"] = self.namespace
            res = self.index.fetch(**kwargs)
            vectors = getattr(res, "vectors", None)
            if vectors is None and isinstance(res, dict):
                vectors = res.get("vectors", {})
            if vectors and COMMIT_TRACKER_ID in vectors:
                record = vectors[COMMIT_TRACKER_ID]
                meta = getattr(record, "metadata", None)
                if meta is None and isinstance(record, dict):
                    meta = record.get("metadata", {})
                if meta:
                    return meta.get("commit_hash")
        except Exception:
            pass
        return None

    def set_last_synced_commit(self, commit_hash: str) -> None:
        try:
            dim = self._resolve_dimension()
            # Pinecone rejects all-zero dense vectors on cosine indexes; use small unit-first fallback.
            tracker_vec = [1e-6] + [0.0] * max(0, dim - 1)
            kwargs: Dict[str, Any] = {
                "vectors": [{
                    "id": COMMIT_TRACKER_ID,
                    "values": tracker_vec,
                    "metadata": {"commit_hash": commit_hash},
                }]
            }
            if self.namespace:
                kwargs["namespace"] = self.namespace
            self.index.upsert(**kwargs)
        except Exception as e:
            logger.warning(f"Could not save commit tracker to Pinecone: {e}")

    def count(self) -> int:
        try:
            stats = self.index.describe_index_stats()
            if self.namespace:
                namespaces = getattr(stats, "namespaces", None)
                if namespaces is None and isinstance(stats, dict):
                    namespaces = stats.get("namespaces", {})
                ns_info = (namespaces or {}).get(self.namespace)
                total = getattr(ns_info, "vector_count", None)
                if total is None and isinstance(ns_info, dict):
                    total = ns_info.get("vector_count", 0)
                total = int(total or 0)
            else:
                total = getattr(stats, "total_vector_count", None)
                if total is None and isinstance(stats, dict):
                    total = stats.get("total_vector_count", 0)
                total = int(total or 0)

            if total > 0 and self.get_last_synced_commit() is not None:
                return max(0, total - 1)
            return total
        except Exception:
            return 0

    def query(
        self,
        query_vector: Sequence[float],
        top_k: int = 5,
    ) -> List[Dict[str, Any]]:
        kwargs: Dict[str, Any] = {
            "vector": [float(x) for x in query_vector],
            "top_k": top_k,
            "include_metadata": True,
        }
        if self.namespace:
            kwargs["namespace"] = self.namespace
        res = self.index.query(**kwargs)
        matches = getattr(res, "matches", None)
        if matches is None and isinstance(res, dict):
            matches = res.get("matches", [])

        results: List[Dict[str, Any]] = []
        for m in matches or []:
            eid = getattr(m, "id", None) if not isinstance(m, dict) else m.get("id")
            if eid == COMMIT_TRACKER_ID:
                continue
            score = getattr(m, "score", 0.0) if not isinstance(m, dict) else m.get("score", 0.0)
            meta = getattr(m, "metadata", {}) if not isinstance(m, dict) else m.get("metadata", {})
            results.append({
                "entity_id": eid,
                "score": float(score or 0.0),
                "metadata": meta or {},
                "source_code": (meta or {}).get("source_code", ""),
            })
        return results
