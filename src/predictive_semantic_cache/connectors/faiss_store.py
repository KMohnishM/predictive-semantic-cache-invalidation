"""Local FAISS vector store connector with optional disk persistence."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Union

import numpy as np

from ..parser.tree_sitter_repo_parser import Entity
from .base import BaseVectorConnector

logger = logging.getLogger(__name__)


class FAISSConnector(BaseVectorConnector):
    """Direct connector for local FAISS indexes (with optional disk persistence)."""

    connector_name = "faiss"

    def __init__(
        self,
        dimension: Optional[int] = None,
        index_dir: Optional[Union[str, Path]] = None,
    ) -> None:
        """Initialize FAISSConnector.

        Args:
            dimension: Vector embedding dimension. Inferred on first upsert if omitted.
            index_dir: Optional directory to persist the FAISS index and metadata.
        """
        self.dimension = dimension
        self.index_dir = Path(index_dir) if index_dir else None
        self.index: Any = None
        self._id_to_pos: Dict[str, int] = {}
        self._pos_to_id: Dict[int, str] = {}
        self._vectors: Dict[str, np.ndarray] = {}
        self._metadata: Dict[str, Dict[str, Any]] = {}
        self._source_code: Dict[str, str] = {}
        self._last_synced_commit: Optional[str] = None

        if self.index_dir and (self.index_dir / "psc_meta.json").exists():
            self._load()

    def _ensure_index(self, dim: int) -> None:
        if self.index is not None:
            return
        try:
            import faiss
        except ImportError:
            raise ImportError("faiss-cpu is required to use FAISSConnector. Install with: pip install faiss-cpu")
        self.dimension = dim
        self.index = faiss.IndexFlatIP(dim)

    def _rebuild_index(self) -> None:
        if self.dimension is None:
            return
        import faiss

        self.index = faiss.IndexFlatIP(self.dimension)
        self._id_to_pos.clear()
        self._pos_to_id.clear()
        if not self._vectors:
            return

        ordered_ids = list(self._vectors.keys())
        mat = np.vstack([self._vectors[eid] for eid in ordered_ids]).astype(np.float32)
        norms = np.linalg.norm(mat, axis=1, keepdims=True)
        norms[norms == 0] = 1.0
        mat = mat / norms
        self.index.add(mat)
        for pos, eid in enumerate(ordered_ids):
            self._id_to_pos[eid] = pos
            self._pos_to_id[pos] = eid

    def _save(self) -> None:
        if not self.index_dir:
            return
        self.index_dir.mkdir(parents=True, exist_ok=True)
        if self.index is not None:
            import faiss
            faiss.write_index(self.index, str(self.index_dir / "index.faiss"))
        payload = {
            "dimension": self.dimension,
            "last_synced_commit": self._last_synced_commit,
            "ordered_ids": [self._pos_to_id[i] for i in sorted(self._pos_to_id)],
            "metadata": self._metadata,
            "source_code": self._source_code,
        }
        (self.index_dir / "psc_meta.json").write_text(json.dumps(payload), encoding="utf-8")

    def _load(self) -> None:
        try:
            import faiss
        except ImportError:
            return
        meta_path = self.index_dir / "psc_meta.json"
        if not meta_path.exists():
            return
        payload = json.loads(meta_path.read_text(encoding="utf-8"))
        self.dimension = payload.get("dimension")
        self._last_synced_commit = payload.get("last_synced_commit")
        self._metadata = payload.get("metadata", {})
        self._source_code = payload.get("source_code", {})
        ordered_ids = payload.get("ordered_ids", [])

        idx_path = self.index_dir / "index.faiss"
        if idx_path.exists():
            self.index = faiss.read_index(str(idx_path))
            for pos, eid in enumerate(ordered_ids):
                self._id_to_pos[eid] = pos
                self._pos_to_id[pos] = eid
                if pos < self.index.ntotal:
                    self._vectors[eid] = np.array(self.index.reconstruct(pos), dtype=np.float32)

    def upsert(
        self,
        entities: Sequence[Entity],
        embeddings: Sequence[Sequence[float]],
        metadata: Optional[Sequence[Dict[str, Any]]] = None,
    ) -> int:
        if not entities:
            return 0

        first_dim = len(embeddings[0])
        self._ensure_index(self.dimension or first_dim)

        needs_rebuild = any(ent.entity_id in self._vectors for ent in entities)
        added = 0
        for idx, (ent, vec) in enumerate(zip(entities, embeddings)):
            arr = np.array(vec, dtype=np.float32)
            self._vectors[ent.entity_id] = arr
            self._source_code[ent.entity_id] = ent.source_code
            meta = {
                "file_path": ent.file_path,
                "entity_type": ent.entity_type,
                "lineno": int(ent.lineno),
                "end_lineno": int(ent.end_lineno),
                "complexity": float(ent.cyclomatic_complexity),
            }
            if metadata and idx < len(metadata):
                meta.update(metadata[idx])
            self._metadata[ent.entity_id] = meta
            added += 1

        if needs_rebuild:
            self._rebuild_index()
        else:
            ordered_new = [ent.entity_id for ent in entities]
            mat = np.vstack([self._vectors[eid] for eid in ordered_new]).astype(np.float32)
            norms = np.linalg.norm(mat, axis=1, keepdims=True)
            norms[norms == 0] = 1.0
            mat = mat / norms
            start_pos = self.index.ntotal
            self.index.add(mat)
            for offset, eid in enumerate(ordered_new):
                pos = start_pos + offset
                self._id_to_pos[eid] = pos
                self._pos_to_id[pos] = eid

        self._save()
        return added

    def delete(self, entity_ids: Sequence[str]) -> int:
        removed = 0
        for eid in entity_ids:
            if eid in self._vectors:
                del self._vectors[eid]
                self._metadata.pop(eid, None)
                self._source_code.pop(eid, None)
                removed += 1
        if removed:
            self._rebuild_index()
            self._save()
        return removed

    def get_last_synced_commit(self) -> Optional[str]:
        return self._last_synced_commit

    def set_last_synced_commit(self, commit_hash: str) -> None:
        self._last_synced_commit = commit_hash
        self._save()

    def count(self) -> int:
        return len(self._vectors)

    def query(
        self,
        query_vector: Sequence[float],
        top_k: int = 5,
    ) -> List[Dict[str, Any]]:
        if self.index is None or self.count() == 0:
            return []
        q = np.array(query_vector, dtype=np.float32).reshape(1, -1)
        norm = np.linalg.norm(q)
        if norm == 0:
            return []
        q = q / norm
        k = min(top_k, self.count())
        scores, indices = self.index.search(q, k)

        results: List[Dict[str, Any]] = []
        for score, pos in zip(scores[0], indices[0]):
            if pos < 0:
                continue
            eid = self._pos_to_id.get(int(pos))
            if not eid:
                continue
            results.append({
                "entity_id": eid,
                "score": float(score),
                "metadata": self._metadata.get(eid, {}),
                "source_code": self._source_code.get(eid, ""),
            })
        return results
