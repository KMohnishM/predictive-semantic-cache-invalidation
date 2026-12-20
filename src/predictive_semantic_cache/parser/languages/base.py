"""Abstract base class for language-specific Tree-Sitter AST adapters."""

from __future__ import annotations
from abc import ABC, abstractmethod
from typing import Dict, List, Optional, Set, Tuple, Any
import logging

logger = logging.getLogger(__name__)


class LanguageAdapter(ABC):
    """Abstract base class for programming language parsing and call-graph resolution."""

    language_name: str = "generic"
    file_extensions: Set[str] = set()

    def __init__(self) -> None:
        self._parser: Any = None

    @abstractmethod
    def get_parser_language_name(self, file_path: Optional[str] = None) -> str:
        """Return tree_sitter_language_pack grammar name for this language or file."""
        return self.language_name

    def get_entity_id(
        self,
        file_path: str,
        container_name: Optional[str],
        entity_name: str
    ) -> str:
        """Generate standardized unique entity ID.

        Format:
          - Function/Class: 'rel/path.ext::name'
          - Method: 'rel/path.ext::Container::method'
        """
        clean_path = file_path.replace("\\", "/")
        if container_name:
            return f"{clean_path}::{container_name}::{entity_name}"
        return f"{clean_path}::{entity_name}"

    @abstractmethod
    def extract_entities(
        self,
        root_node: Any,
        rel_path: str,
        source_bytes: bytes
    ) -> Tuple[List[Any], Dict[str, str]]:
        """Extract code entities and file import symbol table.

        Args:
            root_node: Tree-sitter root AST node.
            rel_path: File path relative to repo root.
            source_bytes: Raw bytes of the source file.

        Returns:
            Tuple of (entities_list, symbol_table_dict).
        """
        pass

    @abstractmethod
    def extract_edges(
        self,
        root_node: Any,
        rel_path: str,
        local_entities: Dict[str, Any],
        symbol_table: Dict[str, str],
        source_bytes: bytes
    ) -> List[Tuple[str, str]]:
        """Extract caller -> callee dependency edges.

        Args:
            root_node: Tree-sitter root AST node.
            rel_path: File path relative to repo root.
            local_entities: Global dictionary of entity_id -> Entity.
            symbol_table: Symbol table extracted for this file.
            source_bytes: Raw bytes of the source file.

        Returns:
            List of (caller_entity_id, callee_entity_id) tuples.
        """
        pass

    @abstractmethod
    def analyze_metrics(self, node: Any) -> Dict[str, float]:
        """Extract code complexity metrics directly from an AST entity node.

        Returns dictionary with keys:
            - 'cyclomatic_complexity'
            - 'ast_node_count'
            - 'max_nesting_depth'
            - 'param_count'
            - 'return_count'
        """
        pass

    def resolve_call_target(
        self,
        call_name: str,
        local_entities: Dict[str, Any],
        symbol_table: Dict[str, str],
        file_path: str,
        current_container: Optional[str] = None
    ) -> Optional[str]:
        """Resolve a function or method call to a target entity ID.

        Default resolution looks up in current container, current file, symbol table,
        and finally unique suffix matching.
        """
        if not call_name:
            return None

        # 1. Container-level call (e.g. this.method() or self.method())
        if current_container:
            local_method_id = self.get_entity_id(file_path, current_container, call_name)
            if local_method_id in local_entities:
                return local_method_id

        # 2. File-level function call
        local_func_id = self.get_entity_id(file_path, None, call_name)
        if local_func_id in local_entities:
            return local_func_id

        # 3. Check symbol table imports
        if call_name in symbol_table:
            import_target = symbol_table[call_name]
            resolved = self.resolve_import_target(import_target, local_entities)
            if resolved:
                return resolved

        # 4. Suffix matching across known entities in the same or related directories
        matches = [
            eid for eid, ent in local_entities.items()
            if ent.entity_type in ("method", "function") and eid.endswith(f"::{call_name}")
        ]
        if len(matches) == 1:
            return matches[0]
        elif len(matches) > 1:
            # Prefer match within same directory
            dir_prefix = "/".join(file_path.split("/")[:-1])
            dir_matches = [m for m in matches if m.startswith(dir_prefix)]
            if len(dir_matches) == 1:
                return dir_matches[0]

        return None

    def resolve_import_target(
        self,
        import_target: str,
        local_entities: Dict[str, Any]
    ) -> Optional[str]:
        """Resolve import string specification to an existing entity ID."""
        return None
