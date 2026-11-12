"""Qdrant vector database connector."""

from __future__ import annotations

import uuid
from typing import Any, Dict, List, Optional, Sequence
import logging

from ..parser.tree_sitter_repo_parser import Entity
from .base import BaseVectorConnector

logger = logging.getLogger(__name__)

COMMIT_TRACKER_ID = "__psc_last_synced_commit__"


try:
    from qdrant_client.models import PointStruct, PointIdsList
except ImportError:
    from dataclasses import dataclass

    @dataclass
    class PointStruct:  # type: ignore[no-redef]
        id: Any
        vector: Any
        payload: Any

    @dataclass
    class PointIdsList:  # type: ignore[no-redef]
        points: Any


def _entity_id_to_uuid(entity_id: str) -> str:
    """Convert an arbitrary entity_id string to a deterministic RFC 4122 UUID string."""
    return str(uuid.uuid5(uuid.NAMESPACE_DNS, entity_id))


class QdrantConnector(BaseVectorConnector):
    """Direct connector for Qdrant vector database collections."""

    connector_name = "qdrant"

    def __init__(self, client: Any, collection_name: str) -> None:
        """Initialize QdrantConnector.

        Args:
            client: QdrantClient instance.
            collection_name: Name of target collection in Qdrant.
        """
        self.client = client
        self.collection_name = collection_name

    def upsert(
        self,
        entities: Sequence[Entity],
        embeddings: Sequence[Sequence[float]],
        metadata: Optional[Sequence[Dict[str, Any]]] = None,
    ) -> int:
        if not entities:
            return 0

        points = []
        for idx, (ent, vec) in enumerate(zip(entities, embeddings)):
            point_id = _entity_id_to_uuid(ent.entity_id)
            payload = {
                "entity_id": ent.entity_id,
                "file_path": ent.file_path,
                "entity_type": ent.entity_type,
                "lineno": ent.lineno,
                "end_lineno": ent.end_lineno,
                "complexity": float(ent.cyclomatic_complexity),
                "source_code": ent.source_code,
            }
            if metadata and idx < len(metadata):
                payload.update(metadata[idx])

            points.append(PointStruct(
                id=point_id,
                vector=list(vec),
                payload=payload,
            ))

        self.client.upsert(
            collection_name=self.collection_name,
            points=points,
        )
        return len(points)

    def delete(self, entity_ids: Sequence[str]) -> int:
        if not entity_ids:
            return 0

        uuid_ids = [_entity_id_to_uuid(eid) for eid in entity_ids]
        try:
            self.client.delete(
                collection_name=self.collection_name,
                points_selector=PointIdsList(points=uuid_ids),
            )
            return len(uuid_ids)
        except Exception as e:
            logger.warning(f"Error deleting entities from Qdrant: {e}")
            return 0

    def get_last_synced_commit(self) -> Optional[str]:
        tracker_uuid = _entity_id_to_uuid(COMMIT_TRACKER_ID)
        try:
            res = self.client.retrieve(
                collection_name=self.collection_name,
                ids=[tracker_uuid],
                with_payload=True,
            )
            if res and len(res) > 0 and res[0].payload:
                return res[0].payload.get("commit_hash")
        except Exception:
            pass
        return None

    def set_last_synced_commit(self, commit_hash: str) -> None:
        tracker_uuid = _entity_id_to_uuid(COMMIT_TRACKER_ID)
        try:
            dim = 384
            try:
                coll_info = self.client.get_collection(self.collection_name)
                vectors_cfg = getattr(getattr(coll_info, "config", None), "params", None)
                if vectors_cfg and hasattr(vectors_cfg, "vectors") and hasattr(vectors_cfg.vectors, "size"):
                    dim = vectors_cfg.vectors.size
            except Exception:
                dim = 384

            dummy_vec = [0.0] * dim

            self.client.upsert(
                collection_name=self.collection_name,
                points=[PointStruct(
                    id=tracker_uuid,
                    vector=dummy_vec,
                    payload={"entity_id": COMMIT_TRACKER_ID, "commit_hash": commit_hash},
                )],
            )
        except Exception as e:
            logger.warning(f"Could not save commit tracker to Qdrant: {e}")

    def count(self) -> int:
        try:
            res = self.client.count(collection_name=self.collection_name)
            return getattr(res, "count", 0)
        except Exception:
            return 0
