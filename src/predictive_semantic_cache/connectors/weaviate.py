"""Weaviate vector database connector."""

from __future__ import annotations

import logging
import uuid
from typing import Any, Dict, List, Optional, Sequence

from ..parser.tree_sitter_repo_parser import Entity
from .base import BaseVectorConnector

logger = logging.getLogger(__name__)

COMMIT_TRACKER_ID = "__psc_last_synced_commit__"


def _entity_id_to_uuid(entity_id: str) -> str:
    """Convert an arbitrary entity_id string to a deterministic RFC 4122 UUID."""
    return str(uuid.uuid5(uuid.NAMESPACE_DNS, entity_id))


class WeaviateConnector(BaseVectorConnector):
    """Direct connector for Weaviate v4 collections."""

    connector_name = "weaviate"

    def __init__(self, collection: Any) -> None:
        """Initialize WeaviateConnector.

        Args:
            collection: A Weaviate v4 Collection instance (e.g. ``client.collections.get("CodeEntity")``).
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

        try:
            from weaviate.classes.data import DataObject
            use_data_object = True
        except ImportError:
            DataObject = None  # type: ignore[assignment]
            use_data_object = False

        objects = []
        for idx, (ent, vec) in enumerate(zip(entities, embeddings)):
            props: Dict[str, Any] = {
                "entity_id": ent.entity_id,
                "file_path": ent.file_path,
                "entity_type": ent.entity_type,
                "lineno": int(ent.lineno),
                "end_lineno": int(ent.end_lineno),
                "complexity": float(ent.cyclomatic_complexity),
                "source_code": ent.source_code,
            }
            if metadata and idx < len(metadata):
                props.update(metadata[idx])

            uid = _entity_id_to_uuid(ent.entity_id)
            vec_list = [float(x) for x in vec]
            if use_data_object and DataObject is not None:
                objects.append(DataObject(uuid=uid, properties=props, vector=vec_list))
            else:
                objects.append({"uuid": uid, "properties": props, "vector": vec_list})

        # Support batch.dynamic() or data.insert_many()
        if hasattr(self.collection, "data") and hasattr(self.collection.data, "insert_many"):
            # Replace existing objects cleanly by deleting old UUIDs first when supported
            try:
                from weaviate.classes.query import Filter
                self.collection.data.delete_many(
                    where=Filter.by_id().contains_any([_entity_id_to_uuid(e.entity_id) for e in entities])
                )
            except Exception:
                for ent in entities:
                    try:
                        self.collection.data.delete_by_id(_entity_id_to_uuid(ent.entity_id))
                    except Exception:
                        pass
            self.collection.data.insert_many(objects)
        return len(objects)

    def delete(self, entity_ids: Sequence[str]) -> int:
        if not entity_ids:
            return 0
        uuids = [_entity_id_to_uuid(eid) for eid in entity_ids]
        deleted = 0
        try:
            for uid in uuids:
                self.collection.data.delete_by_id(uid)
                deleted += 1
        except Exception as e:
            logger.warning(f"Error deleting entities from Weaviate: {e}")
        return deleted

    def get_last_synced_commit(self) -> Optional[str]:
        tracker_uuid = _entity_id_to_uuid(COMMIT_TRACKER_ID)
        try:
            obj = self.collection.query.fetch_object_by_id(tracker_uuid)
            if obj is not None:
                props = getattr(obj, "properties", None)
                if props is None and isinstance(obj, dict):
                    props = obj.get("properties", {})
                if props:
                    return props.get("commit_hash")
        except Exception:
            pass
        return None

    def set_last_synced_commit(self, commit_hash: str) -> None:
        tracker_uuid = _entity_id_to_uuid(COMMIT_TRACKER_ID)
        props = {"entity_id": COMMIT_TRACKER_ID, "commit_hash": commit_hash}
        try:
            try:
                self.collection.data.delete_by_id(tracker_uuid)
            except Exception:
                pass
            self.collection.data.insert(uuid=tracker_uuid, properties=props)
        except Exception as e:
            logger.warning(f"Could not save commit tracker to Weaviate: {e}")

    def count(self) -> int:
        try:
            agg = self.collection.aggregate.over_all(total_count=True)
            total = int(getattr(agg, "total_count", 0) or 0)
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
        res = self.collection.query.near_vector(
            near_vector=[float(x) for x in query_vector],
            limit=top_k,
        )
        objs = getattr(res, "objects", None) or []
        results: List[Dict[str, Any]] = []
        for obj in objs:
            props = getattr(obj, "properties", {}) or {}
            eid = props.get("entity_id")
            if eid == COMMIT_TRACKER_ID:
                continue
            meta_obj = getattr(obj, "metadata", None)
            certainty = getattr(meta_obj, "certainty", None) if meta_obj else None
            distance = getattr(meta_obj, "distance", None) if meta_obj else None
            score = float(certainty) if certainty is not None else (1.0 - float(distance or 0.0))
            results.append({
                "entity_id": eid,
                "score": score,
                "metadata": props,
                "source_code": props.get("source_code", ""),
            })
        return results
