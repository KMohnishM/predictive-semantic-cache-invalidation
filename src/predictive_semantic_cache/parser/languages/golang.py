"""Go language adapter using Tree-Sitter."""

from __future__ import annotations
import os
from typing import Dict, List, Optional, Set, Tuple, Any

from .base import LanguageAdapter


class GoAdapter(LanguageAdapter):
    """Tree-sitter AST parser and dependency graph adapter for Go."""

    language_name = "go"
    file_extensions = {".go"}

    def get_parser_language_name(self, file_path: Optional[str] = None) -> str:
        return "go"

    def analyze_metrics(self, node: Any) -> Dict[str, float]:
        """Extract code complexity metrics for Go AST nodes."""
        decision_types = {
            'if_statement', 'for_statement', 'expression_case', 'type_case',
            'communication_case'
        }
        nesting_types = {
            'if_statement', 'for_statement', 'switch_statement', 'select_statement'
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
            params = [c for c in params_node.named_children if c.type == 'parameter_declaration']
            param_count = len(params)

        return {
            'cyclomatic_complexity': float(1 + branch_count),
            'ast_node_count': float(node_count),
            'max_nesting_depth': float(max_depth),
            'param_count': float(param_count),
            'return_count': float(return_count)
        }

    def _extract_receiver_type(self, receiver_node: Any) -> Optional[str]:
        """Extract receiver type name from method receiver: (s *MyService) -> MyService."""
        for param in receiver_node.named_children:
            type_node = param.child_by_field_name('type')
            if type_node:
                text = type_node.text.decode('utf-8', errors='ignore')
                return text.lstrip("*&")
        return None

    def _build_symbol_table(self, root_node: Any, file_path: str, source_bytes: bytes) -> Dict[str, str]:
        """Extract package imports in Go file."""
        symbol_table = {}

        def _traverse(node):
            if node.type == 'import_spec':
                path_node = node.child_by_field_name('path')
                name_node = node.child_by_field_name('name')
                if path_node:
                    import_path = path_node.text.decode('utf-8', errors='ignore').strip('"')
                    # If alias exists, use alias; otherwise use last segment of path
                    default_alias = import_path.split("/")[-1]
                    alias = name_node.text.decode('utf-8') if name_node else default_alias
                    symbol_table[alias] = f"import:{import_path}"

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
        """Extract functions, struct methods, and types from Go AST."""
        from ..tree_sitter_repo_parser import Entity

        entities = []
        symbol_table = self._build_symbol_table(root_node, rel_path, source_bytes)

        def _traverse(node):
            # Struct or interface declaration: type Service struct { ... }
            if node.type == 'type_declaration':
                for child in node.named_children:
                    if child.type == 'type_spec':
                        name_node = child.child_by_field_name('name')
                        type_body = child.child_by_field_name('type')
                        type_name = name_node.text.decode('utf-8', errors='ignore') if name_node else "UnknownType"
                        ent_type = "struct" if type_body and type_body.type == 'struct_type' else "type"

                        entity_id = self.get_entity_id(rel_path, None, type_name)
                        start_line = node.start_point[0] + 1
                        end_line = node.end_point[0] + 1
                        code_snippet = source_bytes[node.start_byte:node.end_byte].decode('utf-8', errors='ignore')
                        metrics = self.analyze_metrics(node)

                        entities.append(Entity(
                            entity_id=entity_id,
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

            # Method declaration with receiver: func (s *Service) Process()
            elif node.type == 'method_declaration':
                name_node = node.child_by_field_name('name')
                method_name = name_node.text.decode('utf-8', errors='ignore') if name_node else "unknown_method"
                rec_node = node.child_by_field_name('receiver')
                rec_type = self._extract_receiver_type(rec_node) if rec_node else None

                entity_id = self.get_entity_id(rel_path, rec_type, method_name)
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

            # Standalone function declaration: func Process()
            elif node.type == 'function_declaration':
                name_node = node.child_by_field_name('name')
                func_name = name_node.text.decode('utf-8', errors='ignore') if name_node else "unknown_func"

                entity_id = self.get_entity_id(rel_path, None, func_name)
                start_line = node.start_point[0] + 1
                end_line = node.end_point[0] + 1
                code_snippet = source_bytes[node.start_byte:node.end_byte].decode('utf-8', errors='ignore')
                metrics = self.analyze_metrics(node)

                entities.append(Entity(
                    entity_id=entity_id,
                    entity_type="function",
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
                    _traverse(child)

        _traverse(root_node)
        return entities, symbol_table

    def extract_edges(
        self,
        root_node: Any,
        rel_path: str,
        local_entities: Dict[str, Any],
        symbol_table: Dict[str, str],
        source_bytes: bytes
    ) -> List[Tuple[str, str]]:
        """Extract Go caller -> callee call graph edges."""
        edges = []

        def _scan(node, current_entity_id: Optional[str] = None):
            active_id = current_entity_id

            if node.type == 'function_declaration':
                name_node = node.child_by_field_name('name')
                name = name_node.text.decode('utf-8', errors='ignore') if name_node else ""
                func_id = self.get_entity_id(rel_path, None, name)
                if func_id in local_entities:
                    active_id = func_id

            elif node.type == 'method_declaration':
                name_node = node.child_by_field_name('name')
                name = name_node.text.decode('utf-8', errors='ignore') if name_node else ""
                rec_node = node.child_by_field_name('receiver')
                rec_type = self._extract_receiver_type(rec_node) if rec_node else None
                method_id = self.get_entity_id(rel_path, rec_type, name)
                if method_id in local_entities:
                    active_id = method_id

            elif node.type == 'call_expression' and active_id:
                fn_node = node.child_by_field_name('function')
                if fn_node:
                    call_text = fn_node.text.decode('utf-8', errors='ignore')
                    call_name = call_text.split('.')[-1]

                    # Check same directory (Go package sharing)
                    dir_prefix = "/".join(rel_path.split("/")[:-1])
                    callee_id = None
                    same_dir_candidates = [
                        eid for eid, ent in local_entities.items()
                        if ent.file_path.startswith(dir_prefix) and eid.endswith(f"::{call_name}")
                    ]
                    if same_dir_candidates:
                        callee_id = same_dir_candidates[0]
                    else:
                        callee_id = self.resolve_call_target(
                            call_name, local_entities, symbol_table, file_path=rel_path
                        )

                    if callee_id and callee_id in local_entities and callee_id != active_id:
                        edges.append((active_id, callee_id))

            for child in node.children:
                _scan(child, current_entity_id=active_id)

        _scan(root_node, current_entity_id=None)
        return edges
