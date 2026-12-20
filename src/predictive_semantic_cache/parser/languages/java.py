"""Java language adapter using Tree-Sitter."""

from __future__ import annotations
import os
from typing import Dict, List, Optional, Set, Tuple, Any

from .base import LanguageAdapter


class JavaAdapter(LanguageAdapter):
    """Tree-sitter AST parser and dependency graph adapter for Java."""

    language_name = "java"
    file_extensions = {".java"}

    def get_parser_language_name(self, file_path: Optional[str] = None) -> str:
        return "java"

    def analyze_metrics(self, node: Any) -> Dict[str, float]:
        """Extract code complexity metrics for Java AST nodes."""
        decision_types = {
            'if_statement', 'for_statement', 'enhanced_for_statement',
            'while_statement', 'do_statement', 'switch_label', 'catch_clause',
            'ternary_expression'
        }
        nesting_types = {
            'if_statement', 'for_statement', 'enhanced_for_statement',
            'while_statement', 'do_statement', 'try_statement', 'switch_block'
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

            if n.type == 'binary_expression':
                op_node = n.child_by_field_name('operator')
                if op_node and op_node.text in (b'&&', b'||'):
                    branch_count += 1

            if n.type == 'return_statement':
                return_count += 1

            next_depth = current_depth + 1 if n.type in nesting_types else current_depth
            max_depth = max(max_depth, current_depth)

            for c in n.children:
                walk(c, next_depth)

        walk(node, 0)

        # Count parameters
        param_count = 0
        params_node = node.child_by_field_name('parameters')
        if params_node:
            params = [c for c in params_node.named_children if c.type == 'formal_parameter']
            param_count = len(params)

        return {
            'cyclomatic_complexity': float(1 + branch_count),
            'ast_node_count': float(node_count),
            'max_nesting_depth': float(max_depth),
            'param_count': float(param_count),
            'return_count': float(return_count)
        }

    def _build_symbol_table(self, root_node: Any, file_path: str, source_bytes: bytes) -> Dict[str, str]:
        """Extract Java imports into symbol table."""
        symbol_table = {}

        def _traverse(node):
            if node.type == 'import_declaration':
                # e.g. import com.example.service.UserService;
                text = node.text.decode('utf-8', errors='ignore').strip()
                clean = text.replace("import", "").replace("static", "").replace(";", "").strip()
                class_name = clean.split(".")[-1]
                symbol_table[class_name] = f"import:{clean}"

            for child in node.children:
                _traverse(child)

        _traverse(root_node)
        return symbol_table

    def extract_entities(
        self,
        root_node: Any,
        rel_path: str,
        source_bytes: bytes
    ) -> Tuple[List[Any], Dict[str, str]]:
        """Extract classes, interfaces, records, methods, and constructors."""
        from ..tree_sitter_repo_parser import Entity

        entities = []
        symbol_table = self._build_symbol_table(root_node, rel_path, source_bytes)

        def _traverse(node, current_class: Optional[str] = None):
            if node.type in ('class_declaration', 'interface_declaration', 'record_declaration', 'enum_declaration'):
                name_node = node.child_by_field_name('name')
                class_name = name_node.text.decode('utf-8', errors='ignore') if name_node else "UnknownClass"
                class_id = self.get_entity_id(rel_path, None, class_name)

                start_line = node.start_point[0] + 1
                end_line = node.end_point[0] + 1
                code_snippet = source_bytes[node.start_byte:node.end_byte].decode('utf-8', errors='ignore')
                metrics = self.analyze_metrics(node)

                ent_type = "interface" if node.type == 'interface_declaration' else "class"
                entities.append(Entity(
                    entity_id=class_id,
                    entity_type=ent_type,
                    file_path=rel_path,
                    lineno=start_line,
                    end_lineno=end_line,
                    source_code=code_snippet,
                    cyclomatic_complexity=metrics['cyclomatic_complexity'],
                    ast_node_count=metrics['ast_node_count'],
                    max_nesting_depth=metrics['max_nesting_depth'],
                    param_count=metrics['param_count'],
                    return_count=metrics['return_count']
                ))

                body = node.child_by_field_name('body')
                if body:
                    for child in body.children:
                        _traverse(child, current_class=class_name)

            elif node.type in ('method_declaration', 'constructor_declaration'):
                name_node = node.child_by_field_name('name')
                method_name = name_node.text.decode('utf-8', errors='ignore') if name_node else "unknown_method"

                entity_id = self.get_entity_id(rel_path, current_class, method_name)
                start_line = node.start_point[0] + 1
                end_line = node.end_point[0] + 1
                code_snippet = source_bytes[node.start_byte:node.end_byte].decode('utf-8', errors='ignore')
                metrics = self.analyze_metrics(node)

                entities.append(Entity(
                    entity_id=entity_id,
                    entity_type="method",
                    file_path=rel_path,
                    lineno=start_line,
                    end_lineno=end_line,
                    source_code=code_snippet,
                    cyclomatic_complexity=metrics['cyclomatic_complexity'],
                    ast_node_count=metrics['ast_node_count'],
                    max_nesting_depth=metrics['max_nesting_depth'],
                    param_count=metrics['param_count'],
                    return_count=metrics['return_count']
                ))

            else:
                for child in node.children:
                    _traverse(child, current_class=current_class)

        _traverse(root_node, current_class=None)
        return entities, symbol_table

    def extract_edges(
        self,
        root_node: Any,
        rel_path: str,
        local_entities: Dict[str, Any],
        symbol_table: Dict[str, str],
        source_bytes: bytes
    ) -> List[Tuple[str, str]]:
        """Extract Java caller -> callee call graph edges."""
        edges = []

        def _scan(node, current_entity_id: Optional[str] = None, current_class: Optional[str] = None):
            active_id = current_entity_id
            child_class = current_class

            if node.type in ('class_declaration', 'interface_declaration'):
                name_node = node.child_by_field_name('name')
                name = name_node.text.decode('utf-8', errors='ignore') if name_node else ""
                class_id = self.get_entity_id(rel_path, None, name)
                if class_id in local_entities:
                    active_id = class_id
                child_class = name

            elif node.type in ('method_declaration', 'constructor_declaration'):
                name_node = node.child_by_field_name('name')
                name = name_node.text.decode('utf-8', errors='ignore') if name_node else ""
                method_id = self.get_entity_id(rel_path, current_class, name)
                if method_id in local_entities:
                    active_id = method_id

            elif node.type == 'method_invocation' and active_id:
                name_node = node.child_by_field_name('name')
                if name_node:
                    call_name = name_node.text.decode('utf-8', errors='ignore')
                    callee_id = self.resolve_call_target(
                        call_name, local_entities, symbol_table,
                        file_path=rel_path, current_container=child_class
                    )
                    if callee_id and callee_id in local_entities and callee_id != active_id:
                        edges.append((active_id, callee_id))

            for child in node.children:
                _scan(child, current_entity_id=active_id, current_class=child_class)

        _scan(root_node, current_entity_id=None, current_class=None)
        return edges
