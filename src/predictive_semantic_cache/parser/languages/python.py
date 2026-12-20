"""Python language adapter using Tree-Sitter."""

from __future__ import annotations
import os
from typing import Dict, List, Optional, Set, Tuple, Any

from .base import LanguageAdapter

# Forward reference to Entity (avoid circular import with tree_sitter_repo_parser)
class EntityProxy:
    """Lightweight placeholder if Entity is imported dynamically."""
    pass


class PythonAdapter(LanguageAdapter):
    """Tree-sitter AST parser and dependency graph adapter for Python."""

    language_name = "python"
    file_extensions = {".py"}

    def get_parser_language_name(self, file_path: Optional[str] = None) -> str:
        return "python"

    def analyze_metrics(self, node: Any) -> Dict[str, float]:
        """Extract Python complexity metrics directly from Tree-sitter node."""
        decision_types = {
            'if_statement', 'for_statement', 'while_statement',
            'except_clause', 'boolean_operator', 'conditional_expression',
            'case_clause'
        }
        nesting_types = {
            'if_statement', 'for_statement', 'while_statement',
            'try_statement', 'with_statement'
        }

        branch_count = 0
        node_count = 0
        max_depth = 0
        return_count = 0

        def walk(n, current_depth):
            nonlocal branch_count, node_count, max_depth, return_count
            node_count += 1

            if n.type in decision_types:
                branch_count += 1
                if n.type == 'if_statement':
                    for c in n.children:
                        if c.type == 'elif_clause':
                            branch_count += 1

            if n.type == 'return_statement':
                return_count += 1

            next_depth = current_depth + 1 if n.type in nesting_types else current_depth
            max_depth = max(max_depth, current_depth)

            for c in n.children:
                walk(c, next_depth)

        walk(node, 0)

        # Count declared parameters (ignoring self / cls)
        param_count = 0
        params_node = node.child_by_field_name('parameters')
        if params_node:
            params = [c for c in params_node.named_children if c.type != 'comment']
            if params and params[0].type == 'identifier' and params[0].text in (b'self', b'cls'):
                params = params[1:]
            param_count = len(params)

        return {
            'cyclomatic_complexity': float(1 + branch_count),
            'ast_node_count': float(node_count),
            'max_nesting_depth': float(max_depth),
            'param_count': float(param_count),
            'return_count': float(return_count)
        }

    def _build_symbol_table(self, root_node: Any, file_path: str, source_bytes: bytes) -> Dict[str, str]:
        """Build symbol table for imports in a file using Tree-sitter."""
        symbol_table = {}

        def _traverse_imports(node):
            if node.type in ('import_statement', 'import_from_statement'):
                if node.type == 'import_statement':
                    for child in node.children:
                        if child.type in ('dotted_name', 'aliased_import'):
                            text = child.text.decode('utf-8', errors='ignore')
                            if ' as ' in text:
                                orig, alias = text.split(' as ')
                                symbol_table[alias.strip()] = f"import:{orig.strip()}"
                            else:
                                symbol_table[text.strip()] = f"import:{text.strip()}"

                elif node.type == 'import_from_statement':
                    module_name = ""
                    module_node = node.child_by_field_name('module_name')
                    if module_node:
                        module_name = module_node.text.decode('utf-8', errors='ignore')

                    for child in node.children:
                        if child.type == 'dotted_name' and child != module_node:
                            alias = child.text.decode('utf-8', errors='ignore')
                            full = f"{module_name}.{alias}" if module_name else alias
                            symbol_table[alias] = f"import:{full}"
                        elif child.type == 'aliased_import':
                            text = child.text.decode('utf-8', errors='ignore')
                            if ' as ' in text:
                                orig, alias = text.split(' as ')
                                full = f"{module_name}.{orig.strip()}" if module_name else orig.strip()
                                symbol_table[alias.strip()] = f"import:{full}"

            for child in node.children:
                _traverse_imports(child)

        _traverse_imports(root_node)
        return symbol_table

    def extract_entities(
        self,
        root_node: Any,
        rel_path: str,
        source_bytes: bytes
    ) -> Tuple[List[Any], Dict[str, str]]:
        """Extract classes, methods, and functions from Python AST."""
        from ..tree_sitter_repo_parser import Entity

        entities = []
        symbol_table = self._build_symbol_table(root_node, rel_path, source_bytes)

        def _traverse_nodes(node, current_class: Optional[str] = None):
            if node.type == 'class_definition':
                name_node = node.child_by_field_name('name')
                class_name = name_node.text.decode('utf-8', errors='ignore') if name_node else "UnknownClass"
                class_id = self.get_entity_id(rel_path, None, class_name)

                start_line = node.start_point[0] + 1
                end_line = node.end_point[0] + 1
                code_snippet = source_bytes[node.start_byte:node.end_byte].decode('utf-8', errors='ignore')
                metrics = self.analyze_metrics(node)

                class_entity = Entity(
                    entity_id=class_id,
                    entity_type="class",
                    file_path=rel_path,
                    lineno=start_line,
                    end_lineno=end_line,
                    source_code=code_snippet,
                    cyclomatic_complexity=metrics['cyclomatic_complexity'],
                    ast_node_count=metrics['ast_node_count'],
                    max_nesting_depth=metrics['max_nesting_depth'],
                    param_count=metrics['param_count'],
                    return_count=metrics['return_count']
                )
                entities.append(class_entity)

                body_node = node.child_by_field_name('body')
                if body_node:
                    for child in body_node.children:
                        _traverse_nodes(child, current_class=class_name)

            elif node.type == 'function_definition':
                name_node = node.child_by_field_name('name')
                func_name = name_node.text.decode('utf-8', errors='ignore') if name_node else "unknown_func"

                entity_type = "method" if current_class else "function"
                entity_id = self.get_entity_id(rel_path, current_class, func_name)

                start_line = node.start_point[0] + 1
                end_line = node.end_point[0] + 1
                code_snippet = source_bytes[node.start_byte:node.end_byte].decode('utf-8', errors='ignore')
                metrics = self.analyze_metrics(node)

                func_entity = Entity(
                    entity_id=entity_id,
                    entity_type=entity_type,
                    file_path=rel_path,
                    lineno=start_line,
                    end_lineno=end_line,
                    source_code=code_snippet,
                    cyclomatic_complexity=metrics['cyclomatic_complexity'],
                    ast_node_count=metrics['ast_node_count'],
                    max_nesting_depth=metrics['max_nesting_depth'],
                    param_count=metrics['param_count'],
                    return_count=metrics['return_count']
                )
                entities.append(func_entity)

            else:
                for child in node.children:
                    _traverse_nodes(child, current_class=current_class)

        _traverse_nodes(root_node, current_class=None)
        return entities, symbol_table

    def resolve_import_target(
        self,
        import_str: str,
        local_entities: Dict[str, Any]
    ) -> Optional[str]:
        """Resolve Python import target (e.g. 'import:pkg.mod.func') to entity ID."""
        if not import_str.startswith("import:"):
            return None

        parts = import_str[len("import:"):].split(".")
        if not parts:
            return None

        for i in range(len(parts), 0, -1):
            module_parts = parts[:i]
            entity_parts = parts[i:]

            possible_paths = [
                "/".join(module_parts) + ".py",
                "src/" + "/".join(module_parts) + ".py"
            ]

            for rel_path in possible_paths:
                rel_path = rel_path.replace("\\", "/")

                file_entities = [
                    ent for ent in local_entities.values()
                    if ent.file_path == rel_path
                ]

                if file_entities:
                    if not entity_parts:
                        return None

                    if len(entity_parts) == 1:
                        ent_id = f"{rel_path}::{entity_parts[0]}"
                        if ent_id in local_entities:
                            return ent_id
                    elif len(entity_parts) == 2:
                        ent_id = f"{rel_path}::{entity_parts[0]}::{entity_parts[1]}"
                        if ent_id in local_entities:
                            return ent_id

        return None

    def extract_edges(
        self,
        root_node: Any,
        rel_path: str,
        local_entities: Dict[str, Any],
        symbol_table: Dict[str, str],
        source_bytes: bytes
    ) -> List[Tuple[str, str]]:
        """Extract Python caller -> callee call graph edges."""
        edges = []

        def _scan_calls_and_definitions(node, current_entity_id: Optional[str] = None,
                                        current_class: Optional[str] = None,
                                        in_function: bool = False):
            active_id = current_entity_id
            child_class = current_class
            child_in_function = in_function

            if not in_function and node.type in ('function_definition', 'class_definition'):
                name_node = node.child_by_field_name('name')
                name = name_node.text.decode('utf-8', errors='ignore') if name_node else ""

                if node.type == 'class_definition':
                    class_id = self.get_entity_id(rel_path, None, name)
                    if class_id in local_entities:
                        active_id = class_id
                    child_class = name
                else:
                    func_id = self.get_entity_id(rel_path, current_class, name)
                    if func_id in local_entities:
                        active_id = func_id
                    child_in_function = True

            elif node.type == 'call' and active_id:
                func_node = node.child_by_field_name('function')
                if func_node:
                    call_text = func_node.text.decode('utf-8', errors='ignore')
                    call_name = call_text.split('.')[-1]

                    caller_class = None
                    parts = active_id.split("::")
                    if len(parts) == 3:
                        caller_class = parts[1]

                    callee_id = self.resolve_call_target(
                        call_name, local_entities, symbol_table,
                        file_path=rel_path, current_container=caller_class
                    )
                    if callee_id and callee_id in local_entities and callee_id != active_id:
                        edges.append((active_id, callee_id))

            for child in node.children:
                _scan_calls_and_definitions(child, current_entity_id=active_id,
                                            current_class=child_class,
                                            in_function=child_in_function)

        _scan_calls_and_definitions(root_node, current_entity_id=None)
        return edges
