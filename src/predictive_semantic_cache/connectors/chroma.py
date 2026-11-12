"""ChromaDB vector store connector."""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence
import logging

from ..parser.tree_sitter_repo_parser import Entity
from .base import BaseVectorConnector

logger = logging.getLogger(__name__)

COMMIT_TRACKER_ID = "__psc_last_synced_commit__"


class ChromaConnector(BaseVectorConnector):
    """Direct connector for ChromaDB collections."""

    connector_name = "chromadb"

    def __init__(self, collection: Any) -> None:
        """Initialize ChromaConnector.

        Args:
            collection: A ChromaDB Collection instance (e.g. client.get_or_create_collection('code')).
        """
        self.collection = collection

    def upsert(
        self,
        entities: Sequence[Entity],
        embeddings: Sequence[Sequence[float]],
        metadata: Optional[Sequence[Dict[str, Any]]] = None,
    ) -> int:
        if not entities:
            return 0

        ids = [ent.entity_id for ent in entities]
        documents = [ent.source_code for ent in entities]
        metadatas = []

        for idx, ent in enumerate(entities):
            meta = {
                "file_path": ent.file_path,
                "entity_type": ent.entity_type,
                "lineno": ent.lineno,
                "end_lineno": ent.end_lineno,
                "complexity": float(ent.cyclomatic_complexity),
            }
            if metadata and idx < len(metadata):
                meta.update(metadata[idx])
            metadatas.append(meta)

        embeddings_list = [list(vec) for vec in embeddings]

        self.collection.upsert(
            ids=ids,
            embeddings=embeddings_list,
            documents=documents,
            metadatas=metadatas,
        )
        return len(ids)

    def delete(self, entity_ids: Sequence[str]) -> int:
        if not entity_ids:
            return 0

        clean_ids = list(entity_ids)
        try:
            self.collection.delete(ids=clean_ids)
            return len(clean_ids)
        except Exception as e:
            logger.warning(f"Error deleting entities from ChromaDB: {e}")
            return 0

    def get_last_synced_commit(self) -> Optional[str]:
        try:
            res = self.collection.get(ids=[COMMIT_TRACKER_ID])
            if res and res.get("metadatas") and len(res["metadatas"]) > 0:
                return res["metadatas"][0].get("commit_hash")
        except Exception:
            pass
        return None

    def set_last_synced_commit(self, commit_hash: str) -> None:
        try:
            self.collection.upsert(
                ids=[COMMIT_TRACKER_ID],
                embeddings=[[0.0] * 8],
                documents=["PSC Internal Commit Tracker"],
                metadatas=[{"commit_hash": commit_hash}],
            )
        except Exception as e:
            logger.warning(f"Could not save commit tracker to ChromaDB: {e}")

    def count(self) -> int:
        try:
            c = self.collection.count()
            # If commit tracker is stored as a document, adjust count
            if self.get_last_synced_commit() is not None:
                return max(0, c - 1)
            return c
        except Exception:
            return 0

    def query(
        self,
        query_vector: Sequence[float],
        top_k: int = 5,
    ) -> List[Dict[str, Any]]:
        res = self.collection.query(
            query_embeddings=[list(query_vector)],
            n_results=top_k,
        )
        results = []
        if res and res.get("ids") and len(res["ids"]) > 0:
            for i, eid in enumerate(res["ids"][0]):
                if eid == COMMIT_TRACKER_ID:
                    continue
                meta = res["metadatas"][0][i] if res.get("metadatas") else {}
                doc = res["documents"][0][i] if res.get("documents") else ""
                dist = res["distances"][0][i] if res.get("distances") else 0.0
                results.append({
                    "entity_id": eid,
                    "score": 1.0 - dist if dist is not None else 0.0,
                    "metadata": meta,
                    "source_code": doc,
                })
        return results
