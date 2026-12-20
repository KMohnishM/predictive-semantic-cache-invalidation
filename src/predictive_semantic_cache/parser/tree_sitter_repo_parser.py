"""Tree-sitter based multi-language repository parser and dependency graph builder."""

from __future__ import annotations
import os
from pathlib import Path
from typing import Dict, List, Set, Tuple, Optional, Union, Any
import networkx as nx
import logging

from .languages import LanguageRegistry, LanguageAdapter

try:
    import tree_sitter_language_pack
except ImportError:
    tree_sitter_language_pack = None

try:
    import tree_sitter_python
    from tree_sitter import Language, Parser
except ImportError:
    tree_sitter_python = None

logger = logging.getLogger(__name__)


class Entity:
    """Represents a code entity (function, method, class, struct, interface)."""

    def __init__(self, entity_id: str, entity_type: str, file_path: str,
                 lineno: int, end_lineno: int, source_code: str,
                 cyclomatic_complexity: float = 1.0,
                 ast_node_count: float = 0.0,
                 max_nesting_depth: float = 0.0,
                 param_count: float = 0.0,
                 return_count: float = 0.0):
        """
        Initialize an entity.

        Args:
            entity_id: Unique identifier (e.g., "path::class::method")
            entity_type: Type of entity ("function", "method", "class", "interface", "struct")
            file_path: Path to the file containing this entity
            lineno: Starting line number
            end_lineno: Ending line number
            source_code: Source code of the entity
            cyclomatic_complexity: McCabe cyclomatic complexity
            ast_node_count: AST node count
            max_nesting_depth: Maximum control block nesting depth
            param_count: Parameter count
            return_count: Return statement count
        """
        self.entity_id = entity_id
        self.entity_type = entity_type
        self.file_path = file_path
        self.lineno = lineno
        self.end_lineno = end_lineno
        self.source_code = source_code
        self.cyclomatic_complexity = cyclomatic_complexity
        self.ast_node_count = ast_node_count
        self.max_nesting_depth = max_nesting_depth
        self.param_count = param_count
        self.return_count = return_count

    def __repr__(self):
        """Return string representation of Entity."""
        return f"Entity({self.entity_id}, {self.entity_type})"


class TreeSitterRepoParser:
    """Parses source files across multiple programming languages and builds dependency graphs."""

    def __init__(
        self,
        repo_path: Union[str, Path],
        language: Optional[Union[str, List[str]]] = None
    ):
        """
        Initialize repository parser.

        Args:
            repo_path: Path to the repository root
            language: Programming language(s) to parse (e.g. 'python', ['python', 'typescript']).
                      If None, automatically detected from the repository.
        """
        self.repo_path = Path(repo_path).resolve()

        if language is None:
            detected = LanguageRegistry.detect_languages_in_directory(self.repo_path)
            self.languages: Set[str] = set(detected)
            self.language_name: str = detected[0] if detected else "python"
        elif isinstance(language, str):
            self.languages = {language.lower()}
            self.language_name = language.lower()
        else:
            self.languages = {l.lower() for l in language}
            self.language_name = list(self.languages)[0] if self.languages else "python"

        self._parser_cache: Dict[str, Any] = {}
        # Backwards compatibility: self.parser provides a default parser instance
        default_adapter = LanguageRegistry.get_adapter(self.language_name)
        grammar_name = default_adapter.get_parser_language_name() if default_adapter else "python"
        self.parser = self._get_ts_parser(grammar_name)

        self.graph = nx.DiGraph()
        self.entities: Dict[str, Entity] = {}
        self.symbol_table: Dict[str, Dict[str, str]] = {}  # RelPath -> {ImportName: Target}

        # Derived-graph / distance caches, invalidated whenever self.graph mutates.
        self._reverse_graph_cache: Optional[nx.DiGraph] = None
        self._undirected_graph_cache: Optional[nx.Graph] = None
        self._nearest_modified_cache: Optional[Dict[str, int]] = None
        self._nearest_modified_seed: Optional[frozenset] = None

    def _get_ts_parser(self, grammar_name: str) -> Any:
        """Get or create cached tree-sitter Parser for grammar."""
        if grammar_name not in self._parser_cache:
            self._parser_cache[grammar_name] = LanguageRegistry.get_parser(grammar_name)
        return self._parser_cache[grammar_name]

    @staticmethod
    def _create_ts_parser(language_name: str):
        """Return a tree-sitter Parser for ``language_name`` (legacy helper)."""
        return LanguageRegistry.get_parser(language_name)

    def __getstate__(self):
        state = self.__dict__.copy()
        state["parser"] = None
        state["_parser_cache"] = {}
        return state

    def __setstate__(self, state):
        self.__dict__.update(state)
        self._parser_cache = {}
        default_adapter = LanguageRegistry.get_adapter(self.language_name)
        grammar_name = default_adapter.get_parser_language_name() if default_adapter else "python"
        self.parser = self._get_ts_parser(grammar_name)

    def _invalidate_graph_caches(self) -> None:
        """Clear cached derived graphs/distances after the graph is mutated."""
        self._reverse_graph_cache = None
        self._undirected_graph_cache = None
        self._nearest_modified_cache = None
        self._nearest_modified_seed = None

    def _get_entity_id(self, file_path: str, class_name: Optional[str],
                       func_name: str) -> str:
        """Generate unique entity ID."""
        clean_path = file_path.replace("\\", "/")
        if class_name:
            return f"{clean_path}::{class_name}::{func_name}"
        return f"{clean_path}::{func_name}"

    def _get_relative_path(self, absolute_path: str) -> str:
        """Convert absolute path to relative path from repo root."""
        return str(Path(absolute_path).relative_to(self.repo_path)).replace("\\", "/")

    def _analyze_tree_sitter_metrics(self, node) -> Dict[str, float]:
        """Legacy helper: analyze metrics using PythonAdapter."""
        py_adapter = LanguageRegistry.get_adapter("python")
        if py_adapter:
            return py_adapter.analyze_metrics(node)
        return {
            'cyclomatic_complexity': 1.0,
            'ast_node_count': 0.0,
            'max_nesting_depth': 0.0,
            'param_count': 0.0,
            'return_count': 0.0
        }

    def _build_symbol_table(self, root_node, file_path: str,
                             source_bytes: bytes) -> Dict[str, str]:
        """Legacy helper: build symbol table."""
        adapter = LanguageRegistry.get_adapter_for_file(file_path, self.languages)
        if adapter and hasattr(adapter, "_build_symbol_table"):
            return adapter._build_symbol_table(root_node, file_path, source_bytes)
        return {}

    def _parse_file(self, file_path: str) -> Tuple[List[Entity], Dict[str, str]]:
        """Parse source file using its corresponding language adapter."""
        adapter = LanguageRegistry.get_adapter_for_file(file_path, self.languages)
        if not adapter:
            return [], {}

        try:
            with open(file_path, 'rb') as f:
                source_bytes = f.read()
        except Exception as e:
            logger.error(f"Failed to read file {file_path}: {e}")
            return [], {}

        grammar_name = adapter.get_parser_language_name(file_path)
        parser = self._get_ts_parser(grammar_name)
        try:
            tree = parser.parse(source_bytes)
        except Exception as e:
            logger.error(f"Tree-sitter parse error in {file_path}: {e}")
            return [], {}

        rel_path = self._get_relative_path(file_path)
        return adapter.extract_entities(tree.root_node, rel_path, source_bytes)

    def _resolve_external_import(self, import_str: str, local_entities: Dict[str, Entity]) -> Optional[str]:
        """Legacy helper: resolve external import."""
        py_adapter = LanguageRegistry.get_adapter("python")
        if py_adapter:
            return py_adapter.resolve_import_target(import_str, local_entities)
        return None

    def _resolve_call_target(self, call_name: str, local_entities: Dict[str, Entity],
                             symbol_table: Dict[str, str], file_path: str,
                             current_class: Optional[str] = None) -> Optional[str]:
        """Legacy helper: resolve call target."""
        adapter = LanguageRegistry.get_adapter_for_file(file_path, self.languages)
        if adapter:
            return adapter.resolve_call_target(
                call_name, local_entities, symbol_table, file_path, current_class
            )
        return None

    def _extract_edges(self, root_node, file_path: str,
                       local_entities: Dict[str, Entity],
                       symbol_table: Dict[str, str],
                       source_bytes: bytes) -> List[Tuple[str, str]]:
        """Legacy helper: extract edges."""
        adapter = LanguageRegistry.get_adapter_for_file(file_path, self.languages)
        if adapter:
            return adapter.extract_edges(root_node, file_path, local_entities, symbol_table, source_bytes)
        return []

    def parse_file_content(self, file_path: str, content: Union[str, bytes]) -> None:
        """Parse file content in-memory (e.g. from a git commit) and add entities/symbol table."""
        adapter = LanguageRegistry.get_adapter_for_file(file_path, self.languages)
        if not adapter:
            return

        source_bytes = content.encode("utf-8") if isinstance(content, str) else content
        grammar_name = adapter.get_parser_language_name(file_path)
        parser = self._get_ts_parser(grammar_name)

        try:
            tree = parser.parse(source_bytes)
        except Exception as e:
            logger.error(f"Tree-sitter parse error for in-memory file {file_path}: {e}")
            return

        rel_path = file_path.replace("\\", "/")
        entities, symbol_table = adapter.extract_entities(tree.root_node, rel_path, source_bytes)

        for entity in entities:
            self.entities[entity.entity_id] = entity
            self.graph.add_node(entity.entity_id, **{
                'type': entity.entity_type,
                'file_path': entity.file_path,
                'lineno': entity.lineno,
                'end_lineno': entity.end_lineno,
                'source_code': entity.source_code
            })

        self.symbol_table[rel_path] = symbol_table
        self._invalidate_graph_caches()

    def parse_file(self, file_path: str) -> None:
        """Parse a single file and add entities/edges to graph."""
        adapter = LanguageRegistry.get_adapter_for_file(file_path, self.languages)
        if not adapter:
            return

        try:
            with open(file_path, 'rb') as f:
                source_bytes = f.read()
        except Exception as e:
            logger.error(f"Failed to read file {file_path}: {e}")
            return

        grammar_name = adapter.get_parser_language_name(file_path)
        parser = self._get_ts_parser(grammar_name)

        try:
            tree = parser.parse(source_bytes)
        except Exception as e:
            logger.error(f"Tree-sitter parse error in {file_path}: {e}")
            return

        rel_path = self._get_relative_path(file_path)
        entities, symbol_table = adapter.extract_entities(tree.root_node, rel_path, source_bytes)

        for entity in entities:
            self.entities[entity.entity_id] = entity
            self.graph.add_node(entity.entity_id, **{
                'type': entity.entity_type,
                'file_path': entity.file_path,
                'lineno': entity.lineno,
                'end_lineno': entity.end_lineno,
                'source_code': entity.source_code
            })

        self.symbol_table[rel_path] = symbol_table

        try:
            edges = adapter.extract_edges(tree.root_node, rel_path, self.entities, symbol_table, source_bytes)
            for caller_id, callee_id in edges:
                self.graph.add_edge(caller_id, callee_id, type='calls')
        except Exception as e:
            logger.error(f"Failed to extract edges from {file_path}: {e}")

        self._invalidate_graph_caches()

    def parse_directory(self, directory: str) -> None:
        """Parse all supported source files in a directory using two-pass resolution."""
        dir_path = Path(directory).resolve()
        source_files = []
        ignored_parts = {
            "venv", ".venv", "env", ".env", "__pycache__", ".git", "build", "dist",
            ".pytest_cache", ".eggs", "site-packages", ".tox", ".nox",
            "node_modules", ".next", ".nuxt", "target", "vendor"
        }
        supported_exts = LanguageRegistry.get_all_supported_extensions(self.languages)

        for f in dir_path.rglob("*"):
            if not f.is_file():
                continue
            if f.suffix.lower() not in supported_exts:
                continue
            parts = set(f.parts)
            if parts & ignored_parts:
                continue
            rel_p = str(f.relative_to(dir_path)).replace("\\", "/")
            if rel_p.startswith("tests/") or "/tests/" in rel_p or f.name.startswith("test_"):
                continue
            source_files.append(str(f.resolve()))

        # Pass 1: Parse entities and symbol tables
        file_ast_cache: Dict[str, Tuple[LanguageAdapter, Any, str, bytes]] = {}
        for file_path in source_files:
            adapter = LanguageRegistry.get_adapter_for_file(file_path, self.languages)
            if not adapter:
                continue
            try:
                with open(file_path, 'rb') as f:
                    source_bytes = f.read()
                grammar_name = adapter.get_parser_language_name(file_path)
                parser = self._get_ts_parser(grammar_name)
                tree = parser.parse(source_bytes)
                rel_path = self._get_relative_path(file_path)

                entities, symbol_table = adapter.extract_entities(tree.root_node, rel_path, source_bytes)
                for entity in entities:
                    self.entities[entity.entity_id] = entity
                    self.graph.add_node(entity.entity_id, **{
                        'type': entity.entity_type,
                        'file_path': entity.file_path,
                        'lineno': entity.lineno,
                        'end_lineno': entity.end_lineno,
                        'source_code': entity.source_code
                    })

                self.symbol_table[rel_path] = symbol_table
                file_ast_cache[file_path] = (adapter, tree, rel_path, source_bytes)
            except Exception as e:
                logger.error(f"Failed to parse entities in {file_path}: {e}")

        # Pass 2: Extract dependency edges
        for file_path, (adapter, tree, rel_path, source_bytes) in file_ast_cache.items():
            symbol_table = self.symbol_table.get(rel_path, {})
            try:
                edges = adapter.extract_edges(tree.root_node, rel_path, self.entities, symbol_table, source_bytes)
                for caller_id, callee_id in edges:
                    self.graph.add_edge(caller_id, callee_id, type='calls')
            except Exception as e:
                logger.error(f"Failed to extract edges from {file_path}: {e}")

        self._invalidate_graph_caches()

    def remove_file(self, file_path: str) -> None:
        """Remove entities and edges for a deleted file."""
        clean_path = file_path.replace("\\", "/")
        entities_to_remove = [
            entity_id for entity_id, entity in self.entities.items()
            if entity.file_path == clean_path
        ]

        for entity_id in entities_to_remove:
            if entity_id in self.graph:
                self.graph.remove_node(entity_id)
            if entity_id in self.entities:
                del self.entities[entity_id]

        if clean_path in self.symbol_table:
            del self.symbol_table[clean_path]

        self._invalidate_graph_caches()

    def update_file(self, file_path: str) -> None:
        """Update entities and edges for a modified file."""
        self.remove_file(file_path)
        absolute_path = self.repo_path / file_path
        if absolute_path.exists():
            self.parse_file(str(absolute_path))

    def get_entity(self, entity_id: str) -> Optional[Entity]:
        """Get entity by ID."""
        return self.entities.get(entity_id)

    def get_all_entities(self) -> List[Entity]:
        """Get list of all entities."""
        return list(self.entities.values())

    def get_code_metrics(self, entity_id: str) -> Dict[str, float]:
        """Get Tree-sitter extracted code complexity metrics for an entity."""
        entity = self.get_entity(entity_id)
        if not entity:
            return {
                "cyclomatic_complexity": 1.0,
                "ast_node_count": 0.0,
                "max_nesting_depth": 0.0,
                "param_count": 0.0,
                "return_count": 0.0
            }
        return {
            "cyclomatic_complexity": entity.cyclomatic_complexity,
            "ast_node_count": entity.ast_node_count,
            "max_nesting_depth": entity.max_nesting_depth,
            "param_count": entity.param_count,
            "return_count": entity.return_count
        }

    def get_graph(self) -> nx.DiGraph:
        """Get NetworkX directed dependency graph."""
        return self.graph

    def get_undirected_graph(self) -> nx.Graph:
        """Get NetworkX undirected graph (cached until the graph is next mutated)."""
        if self._undirected_graph_cache is None:
            self._undirected_graph_cache = self.graph.to_undirected()
        return self._undirected_graph_cache

    def get_dependents(self, entity_id: str, max_hops: Optional[int] = None) -> Set[str]:
        """Get all dependent entity IDs downstream."""
        if entity_id not in self.graph:
            return set()

        if self._reverse_graph_cache is None:
            self._reverse_graph_cache = self.graph.reverse()
        reverse_graph = self._reverse_graph_cache
        if max_hops is None:
            return nx.descendants(reverse_graph, entity_id)
        return set(nx.single_source_shortest_path_length(reverse_graph, entity_id, cutoff=max_hops))

    def get_dependencies(self, entity_id: str, max_hops: Optional[int] = None) -> Set[str]:
        """Get all dependency entity IDs upstream."""
        if entity_id not in self.graph:
            return set()

        if max_hops is None:
            return nx.descendants(self.graph, entity_id)
        return set(nx.single_source_shortest_path_length(self.graph, entity_id, cutoff=max_hops))

    def get_shortest_path_distance(self, source: str, target: str) -> Optional[int]:
        """Get shortest path distance between two entities."""
        try:
            return nx.shortest_path_length(self.graph, source, target)
        except nx.NetworkXNoPath:
            return None

    def get_nearest_modified_distance(self, entity_id: str,
                                       modified_entities: Set[str]) -> Optional[int]:
        """Get shortest (undirected) distance to the nearest modified entity."""
        if entity_id in modified_entities:
            return 0

        undirected_graph = self.get_undirected_graph()
        seed = frozenset(e for e in modified_entities if e in undirected_graph)

        if self._nearest_modified_seed != seed or self._nearest_modified_cache is None:
            self._nearest_modified_seed = seed
            if not seed:
                self._nearest_modified_cache = {}
            else:
                try:
                    self._nearest_modified_cache = dict(
                        nx.multi_source_dijkstra_path_length(undirected_graph, list(seed))
                    )
                except Exception as e:
                    logger.warning(f"Failed to compute nearest-modified distances: {e}")
                    self._nearest_modified_cache = {}

        return self._nearest_modified_cache.get(entity_id)
