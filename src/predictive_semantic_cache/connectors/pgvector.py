"""PostgreSQL + pgvector connector."""

from __future__ import annotations

import json
import logging
from typing import Any, Dict, List, Optional, Sequence

from ..parser.tree_sitter_repo_parser import Entity
from .base import BaseVectorConnector

logger = logging.getLogger(__name__)

COMMIT_TRACKER_ID = "__psc_last_synced_commit__"


class PGVectorConnector(BaseVectorConnector):
    """Direct connector for PostgreSQL tables backed by the ``pgvector`` extension."""

    connector_name = "pgvector"

    def __init__(
        self,
        connection: Any,
        table_name: str = "psc_code_entities",
    ) -> None:
        """Initialize PGVectorConnector.

        Args:
            connection: An open DB-API 2.0 connection (e.g. ``psycopg.connect(...)``)
                        with ``pgvector`` enabled on the target database.
            table_name: Table name storing entity embeddings and commit state.
        """
        if not table_name.replace("_", "").isalnum():
            raise ValueError(f"Invalid SQL table name: {table_name!r}")
        self.connection = connection
        self.table_name = table_name
        self._meta_table = f"{table_name}_sync_meta"

    def ensure_schema(self, dimension: int = 384) -> None:
        """Create the pgvector tables if they do not exist."""
        with self.connection.cursor() as cur:
            cur.execute("CREATE EXTENSION IF NOT EXISTS vector")
            cur.execute(
                f"""
                CREATE TABLE IF NOT EXISTS {self.table_name} (
                    entity_id TEXT PRIMARY KEY,
                    embedding vector({int(dimension)}),
                    source_code TEXT,
                    metadata JSONB
                )
                """
            )
            cur.execute(
                f"""
                CREATE TABLE IF NOT EXISTS {self._meta_table} (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                )
                """
            )
        self.connection.commit()

    def upsert(
        self,
        entities: Sequence[Entity],
        embeddings: Sequence[Sequence[float]],
        metadata: Optional[Sequence[Dict[str, Any]]] = None,
    ) -> int:
        if not entities:
            return 0

        sql = (
            f"INSERT INTO {self.table_name} (entity_id, embedding, source_code, metadata) "
            f"VALUES (%s, %s, %s, %s) "
            f"ON CONFLICT (entity_id) DO UPDATE SET "
            f"embedding = EXCLUDED.embedding, "
            f"source_code = EXCLUDED.source_code, "
            f"metadata = EXCLUDED.metadata"
        )
        with self.connection.cursor() as cur:
            for idx, (ent, vec) in enumerate(zip(entities, embeddings)):
                meta = {
                    "file_path": ent.file_path,
                    "entity_type": ent.entity_type,
                    "lineno": int(ent.lineno),
                    "end_lineno": int(ent.end_lineno),
                    "complexity": float(ent.cyclomatic_complexity),
                }
                if metadata and idx < len(metadata):
                    meta.update(metadata[idx])
                vec_literal = "[" + ",".join(str(float(x)) for x in vec) + "]"
                cur.execute(sql, (ent.entity_id, vec_literal, ent.source_code, json.dumps(meta)))
        self.connection.commit()
        return len(entities)

    def delete(self, entity_ids: Sequence[str]) -> int:
        if not entity_ids:
            return 0
        clean_ids = list(entity_ids)
        with self.connection.cursor() as cur:
            cur.execute(
                f"DELETE FROM {self.table_name} WHERE entity_id = ANY(%s)",
                (clean_ids,),
            )
            raw_count = cur.rowcount
            deleted = raw_count if isinstance(raw_count, int) and raw_count >= 0 else len(clean_ids)
        self.connection.commit()
        return int(deleted)

    def get_last_synced_commit(self) -> Optional[str]:
        try:
            with self.connection.cursor() as cur:
                cur.execute(
                    f"SELECT value FROM {self._meta_table} WHERE key = %s",
                    (COMMIT_TRACKER_ID,),
                )
                row = cur.fetchone()
                return row[0] if row else None
        except Exception:
            return None

    def set_last_synced_commit(self, commit_hash: str) -> None:
        try:
            with self.connection.cursor() as cur:
                cur.execute(
                    f"INSERT INTO {self._meta_table} (key, value) VALUES (%s, %s) "
                    f"ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value",
                    (COMMIT_TRACKER_ID, commit_hash),
                )
            self.connection.commit()
        except Exception as e:
            logger.warning(f"Could not save commit tracker to pgvector: {e}")

    def count(self) -> int:
        try:
            with self.connection.cursor() as cur:
                cur.execute(f"SELECT COUNT(*) FROM {self.table_name}")
                row = cur.fetchone()
                return int(row[0]) if row else 0
        except Exception:
            return 0

    def query(
        self,
        query_vector: Sequence[float],
        top_k: int = 5,
    ) -> List[Dict[str, Any]]:
        vec_literal = "[" + ",".join(str(float(x)) for x in query_vector) + "]"
        with self.connection.cursor() as cur:
            cur.execute(
                f"SELECT entity_id, 1 - (embedding <=> %s::vector) AS score, metadata, source_code "
                f"FROM {self.table_name} "
                f"ORDER BY embedding <=> %s::vector LIMIT %s",
                (vec_literal, vec_literal, int(top_k)),
            )
            rows = cur.fetchall()

        results: List[Dict[str, Any]] = []
        for eid, score, meta, source_code in rows or []:
            parsed_meta = json.loads(meta) if isinstance(meta, str) else (meta or {})
            results.append({
                "entity_id": eid,
                "score": float(score or 0.0),
                "metadata": parsed_meta,
                "source_code": source_code or "",
            })
        return results
