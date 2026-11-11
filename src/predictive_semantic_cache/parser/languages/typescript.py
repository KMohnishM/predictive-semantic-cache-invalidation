"""TypeScript and JavaScript language adapters using Tree-Sitter."""

from __future__ import annotations
import os
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple, Any

from .base import LanguageAdapter


class TypeScriptAdapter(LanguageAdapter):
    """Tree-sitter AST parser and dependency graph adapter for TypeScript."""

    language_name = "typescript"
    file_extensions = {".ts", ".tsx"}

    def get_parser_language_name(self, file_path: Optional[str] = None) -> str:
        if file_path and file_path.endswith(".tsx"):
            return "tsx"
        return "typescript"

    def analyze_metrics(self, node: Any) -> Dict[str, float]:
        """Extract code complexity metrics for TS/JS nodes."""
        decision_types = {
            'if_statement', 'for_statement', 'for_in_statement', 'while_statement',
            'do_statement', 'switch_case', 'catch_clause', 'ternary_expression'
        }
        nesting_types = {
            'if_statement', 'for_statement', 'for_in_statement', 'while_statement',
            'do_statement', 'try_statement', 'switch_statement'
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

            # Logical binary operators (&&, ||, ??) count as decision branches
            if n.type == 'binary_expression':
                op_node = n.child_by_field_name('operator')
                if op_node and op_node.text in (b'&&', b'||', b'??'):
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
        if not params_node:
            for child in node.children:
                if child.type in ('formal_parameters', 'parameters'):
                    params_node = child
                    break

        if params_node:
            params = [
                c for c in params_node.named_children
                if c.type not in ('comment', '{', '}', '(', ')')
            ]
            param_count = len(params)

        return {
            'cyclomatic_complexity': float(1 + branch_count),
            'ast_node_count': float(node_count),
            'max_nesting_depth': float(max_depth),
            'param_count': float(param_count),
            'return_count': float(return_count)
        }

    def _build_symbol_table(self, root_node: Any, file_path: str, source_bytes: bytes) -> Dict[str, str]:
        """Extract ES6 and CommonJS imports into symbol table."""
        symbol_table = {}

        def _traverse(node):
            # ES6: import { a, b as c } from './module';
            #      import Default from './module';
            #      import * as ns from './module';
            if node.type == 'import_statement':
                source_node = node.child_by_field_name('source')
                module_path = ""
                if source_node:
                    raw_text = source_node.text.decode('utf-8', errors='ignore')
                    module_path = raw_text.strip("'\"`")

                if module_path:
                    for child in node.children:
                        if child.type == 'import_clause':
                            for clause_child in child.children:
                                if clause_child.type == 'identifier':
                                    name = clause_child.text.decode('utf-8', errors='ignore')
                                    symbol_table[name] = f"import:{module_path}"
                                elif clause_child.type == 'named_imports':
                                    for spec in clause_child.named_children:
                                        if spec.type == 'import_specifier':
                                            alias_node = spec.child_by_field_name('alias')
                                            name_node = spec.child_by_field_name('name')
                                            if alias_node and name_node:
                                                symbol_table[alias_node.text.decode('utf-8')] = f"import:{module_path}::{name_node.text.decode('utf-8')}"
                                            elif name_node:
                                                name_str = name_node.text.decode('utf-8')
                                                symbol_table[name_str] = f"import:{module_path}::{name_str}"
                                elif clause_child.type == 'namespace_import':
                                    for ns_child in clause_child.named_children:
                                        if ns_child.type == 'identifier':
                                            symbol_table[ns_child.text.decode('utf-8')] = f"import:{module_path}"

            # CommonJS: const { a } = require('./module') or const m = require('./module')
            elif node.type in ('variable_declarator', 'lexical_declaration'):
                val_node = node.child_by_field_name('value')
                if val_node and val_node.type == 'call_expression':
                    fn_node = val_node.child_by_field_name('function')
                    if fn_node and fn_node.text == b'require':
                        args = val_node.child_by_field_name('arguments')
                        if args and args.named_children:
                            raw_mod = args.named_children[0].text.decode('utf-8', errors='ignore').strip("'\"`")
                            name_node = node.child_by_field_name('name')
                            if name_node:
                                if name_node.type == 'identifier':
                                    symbol_table[name_node.text.decode('utf-8')] = f"import:{raw_mod}"
                                elif name_node.type == 'object_pattern':
                                    for prop in name_node.named_children:
                                        prop_text = prop.text.decode('utf-8', errors='ignore').strip()
                                        symbol_table[prop_text] = f"import:{raw_mod}::{prop_text}"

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
        """Extract classes, interfaces, methods, functions, and arrow functions."""
        from ..tree_sitter_repo_parser import Entity

        entities = []
        symbol_table = self._build_symbol_table(root_node, rel_path, source_bytes)

        def _traverse(node, current_class: Optional[str] = None):
            # Class declaration
            if node.type in ('class_declaration', 'abstract_class_declaration', 'interface_declaration'):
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

            # Function declaration
            elif node.type in ('function_declaration', 'generator_function_declaration'):
                name_node = node.child_by_field_name('name')
                func_name = name_node.text.decode('utf-8', errors='ignore') if name_node else "unknown_func"

                entity_id = self.get_entity_id(rel_path, current_class, func_name)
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

            # Method definition inside class body
            elif node.type == 'method_definition':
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

            # Arrow function or anonymous function assigned to variable: const myFunc = () => ...
            elif node.type == 'variable_declarator':
                val = node.child_by_field_name('value')
                if val and val.type in ('arrow_function', 'function_expression'):
                    name_node = node.child_by_field_name('name')
                    func_name = name_node.text.decode('utf-8', errors='ignore') if name_node else "arrow_func"

                    entity_id = self.get_entity_id(rel_path, current_class, func_name)
                    start_line = node.start_point[0] + 1
                    end_line = node.end_point[0] + 1
                    code_snippet = source_bytes[node.start_byte:node.end_byte].decode('utf-8', errors='ignore')
                    metrics = self.analyze_metrics(val)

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
                    _traverse(child, current_class=current_class)

        _traverse(root_node, current_class=None)
        return entities, symbol_table

    def resolve_import_target(
        self,
        import_str: str,
        local_entities: Dict[str, Any]
    ) -> Optional[str]:
        """Resolve TS/JS import (e.g. 'import:./utils::formatDate' or 'import:./math') to entity ID."""
        if not import_str.startswith("import:"):
            return None

        body = import_str[len("import:"):]
        parts = body.split("::")
        mod_path = parts[0]
        named_export = parts[1] if len(parts) > 1 else None

        # Clean leading ./ or normalize path
        mod_clean = mod_path.lstrip("./")

        candidate_exts = [".ts", ".tsx", ".js", ".jsx", "/index.ts", "/index.js"]
        for ext in [""] + candidate_exts:
            test_path = mod_clean + ext
            matched = [ent for ent in local_entities.values() if ent.file_path.endswith(test_path)]
            if matched:
                if named_export:
                    match_id = f"{matched[0].file_path}::{named_export}"
                    if match_id in local_entities:
                        return match_id
                else:
                    return matched[0].entity_id

        return None

    def extract_edges(
        self,
        root_node: Any,
        rel_path: str,
        local_entities: Dict[str, Any],
        symbol_table: Dict[str, str],
        source_bytes: bytes
    ) -> List[Tuple[str, str]]:
        """Extract TypeScript/JavaScript caller -> callee call graph edges."""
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

            elif node.type in ('function_declaration', 'method_definition'):
                name_node = node.child_by_field_name('name')
                name = name_node.text.decode('utf-8', errors='ignore') if name_node else ""
                func_id = self.get_entity_id(rel_path, current_class, name)
                if func_id in local_entities:
                    active_id = func_id

            elif node.type == 'variable_declarator':
                val = node.child_by_field_name('value')
                if val and val.type in ('arrow_function', 'function_expression'):
                    name_node = node.child_by_field_name('name')
                    name = name_node.text.decode('utf-8', errors='ignore') if name_node else ""
                    func_id = self.get_entity_id(rel_path, current_class, name)
                    if func_id in local_entities:
                        active_id = func_id

            elif node.type == 'call_expression' and active_id:
                fn_node = node.child_by_field_name('function')
                if fn_node:
                    call_text = fn_node.text.decode('utf-8', errors='ignore')
                    call_name = call_text.split('.')[-1]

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


class JavaScriptAdapter(TypeScriptAdapter):
    """Tree-sitter AST parser and dependency graph adapter for JavaScript."""

    language_name = "javascript"
    file_extensions = {".js", ".jsx", ".mjs", ".cjs"}

    def get_parser_language_name(self, file_path: Optional[str] = None) -> str:
        return "javascript"
