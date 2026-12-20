"""Base interfaces and data schemas for vector database connectors."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, asdict
from typing import Any, Dict, List, Optional, Sequence
import logging

from ..parser.tree_sitter_repo_parser import Entity

logger = logging.getLogger(__name__)


@dataclass
class SyncResult:
    """Summary of a vector database synchronization operation."""
    from_commit: str
    to_commit: str
    total_entities: int
    stale_upserted_count: int
    fresh_preserved_count: int
    deleted_count: int
    estimated_tokens_saved: int
    estimated_cost_saved_usd: float
    reembed_ratio: float
    connector_name: str

    def to_dict(self) -> Dict[str, Any]:
        """Convert SyncResult to dictionary."""
        return asdict(self)


class BaseVectorConnector(ABC):
    """Abstract connector for communicating directly with a vector database."""

    connector_name: str = "base"

    @abstractmethod
    def upsert(
        self,
        entities: Sequence[Entity],
        embeddings: Sequence[Sequence[float]],
        metadata: Optional[Sequence[Dict[str, Any]]] = None,
    ) -> int:
        """Upsert entities and their vector embeddings into the vector store.

        Args:
            entities: Code entity objects to upsert.
            embeddings: Float vector embeddings matching each entity.
            metadata: Optional additional metadata dict per entity.

        Returns:
            Number of points successfully upserted.
        """
        pass

    @abstractmethod
    def delete(self, entity_ids: Sequence[str]) -> int:
        """Delete points from the vector store by entity IDs.

        Args:
            entity_ids: Unique entity IDs to remove (e.g. 'auth.py::verify_token').

        Returns:
            Number of points deleted.
        """
        pass

    @abstractmethod
    def get_last_synced_commit(self) -> Optional[str]:
        """Retrieve the commit hash that was last synchronized to this vector store."""
        pass

    @abstractmethod
    def set_last_synced_commit(self, commit_hash: str) -> None:
        """Save the commit hash that was last synchronized to this vector store."""
        pass

    @abstractmethod
    def count(self) -> int:
        """Return the total number of vectors in the collection."""
        pass

    def query(
        self,
        query_vector: Sequence[float],
        top_k: int = 5,
    ) -> List[Dict[str, Any]]:
        """Optional similarity search query against the vector store."""
        raise NotImplementedError(f"{self.__class__.__name__} does not implement query()")
