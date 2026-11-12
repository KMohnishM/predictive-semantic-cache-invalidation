"""In-memory vector connector with zero external dependencies."""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence
import numpy as np

from ..parser.tree_sitter_repo_parser import Entity
from .base import BaseVectorConnector


class InMemoryVectorConnector(BaseVectorConnector):
    """In-memory vector store connector for testing, local evaluation, and dry-runs."""

    connector_name = "in_memory"

    def __init__(self) -> None:
        self.vectors: Dict[str, np.ndarray] = {}
        self.entities: Dict[str, Entity] = {}
        self.metadata: Dict[str, Dict[str, Any]] = {}
        self._last_synced_commit: Optional[str] = None

    def upsert(
        self,
        entities: Sequence[Entity],
        embeddings: Sequence[Sequence[float]],
        metadata: Optional[Sequence[Dict[str, Any]]] = None,
    ) -> int:
        count = 0
        for idx, (ent, vec) in enumerate(zip(entities, embeddings)):
            self.entities[ent.entity_id] = ent
            self.vectors[ent.entity_id] = np.array(vec, dtype=np.float32)
            meta = {
                "file_path": ent.file_path,
                "entity_type": ent.entity_type,
                "lineno": ent.lineno,
                "end_lineno": ent.end_lineno,
                "complexity": ent.cyclomatic_complexity,
            }
            if metadata and idx < len(metadata):
                meta.update(metadata[idx])
            self.metadata[ent.entity_id] = meta
            count += 1
        return count

    def delete(self, entity_ids: Sequence[str]) -> int:
        count = 0
        for eid in entity_ids:
            self.vectors.pop(eid, None)
            self.entities.pop(eid, None)
            self.metadata.pop(eid, None)
            count += 1
        return count

    def get_last_synced_commit(self) -> Optional[str]:
        return self._last_synced_commit

    def set_last_synced_commit(self, commit_hash: str) -> None:
        self._last_synced_commit = commit_hash

    def count(self) -> int:
        return len(self.vectors)

    def query(
        self,
        query_vector: Sequence[float],
        top_k: int = 5,
    ) -> List[Dict[str, Any]]:
        if not self.vectors:
            return []

        q = np.array(query_vector, dtype=np.float32)
        q_norm = np.linalg.norm(q)
        if q_norm == 0:
            return []

        results = []
        for eid, vec in self.vectors.items():
            vec_norm = np.linalg.norm(vec)
            if vec_norm == 0:
                sim = 0.0
            else:
                sim = float(np.dot(q, vec) / (q_norm * vec_norm))

            results.append({
                "entity_id": eid,
                "score": sim,
                "metadata": self.metadata.get(eid, {}),
                "source_code": self.entities[eid].source_code if eid in self.entities else "",
            })

        results.sort(key=lambda x: x["score"], reverse=True)
        return results[:top_k]
