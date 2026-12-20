"""Unit tests for language adapters and registry."""

from pathlib import Path
import tempfile
import pytest

from predictive_semantic_cache.parser.languages import (
    LanguageRegistry,
    PythonAdapter,
    TypeScriptAdapter,
    JavaScriptAdapter,
    GoAdapter,
    JavaAdapter,
)
from predictive_semantic_cache.parser.tree_sitter_repo_parser import TreeSitterRepoParser


def test_language_registry_defaults():
    assert LanguageRegistry.get_adapter("python") is not None
    assert LanguageRegistry.get_adapter("typescript") is not None
    assert LanguageRegistry.get_adapter("javascript") is not None
    assert LanguageRegistry.get_adapter("go") is not None
    assert LanguageRegistry.get_adapter("java") is not None

    assert ".py" in LanguageRegistry.get_all_supported_extensions()
    assert ".ts" in LanguageRegistry.get_all_supported_extensions()
    assert ".go" in LanguageRegistry.get_all_supported_extensions()
    assert ".java" in LanguageRegistry.get_all_supported_extensions()


def test_language_detection(tmp_path):
    repo_dir = tmp_path / "polyglot_repo"
    repo_dir.mkdir()
    (repo_dir / "service.py").write_text("def serve(): pass\n")
    (repo_dir / "client.ts").write_text("export function request() {}\n")

    detected = LanguageRegistry.detect_languages_in_directory(repo_dir)
    assert "python" in detected
    assert "typescript" in detected


def test_typescript_parsing(tmp_path):
    repo_dir = tmp_path / "ts_repo"
    repo_dir.mkdir()

    ts_file = repo_dir / "math.ts"
    ts_file.write_text("""
export interface Calculator {
    calculate(x: number): number;
}

export class SimpleMath implements Calculator {
    public calculate(x: number): number {
        return this.helper(x);
    }

    private helper(v: number): number {
        if (v > 0) {
            return v * 2;
        }
        return 0;
    }
}

export const multiply = (a: number, b: number) => a * b;
""", encoding="utf-8")

    parser = TreeSitterRepoParser(repo_dir, language="typescript")
    parser.parse_directory(repo_dir)

    entities = parser.entities
    entity_ids = list(entities.keys())

    assert any("Calculator" in eid for eid in entity_ids)
    assert any("SimpleMath" in eid for eid in entity_ids)
    assert any("calculate" in eid for eid in entity_ids)
    assert any("helper" in eid for eid in entity_ids)
    assert any("multiply" in eid for eid in entity_ids)

    # Check that helper has cyclomatic complexity >= 2
    helper_id = [eid for eid in entity_ids if eid.endswith("SimpleMath::helper")][0]
    metrics = parser.get_code_metrics(helper_id)
    assert metrics["cyclomatic_complexity"] >= 2.0


def test_typescript_call_graph(tmp_path):
    repo_dir = tmp_path / "ts_calls"
    repo_dir.mkdir()

    file_a = repo_dir / "service.ts"
    file_a.write_text("""
import { formatData } from './utils';

export function runPipeline() {
    formatData("test");
}
""", encoding="utf-8")

    file_b = repo_dir / "utils.ts"
    file_b.write_text("""
export function formatData(str: string): string {
    return str.trim();
}
""", encoding="utf-8")

    parser = TreeSitterRepoParser(repo_dir, language="typescript")
    parser.parse_directory(repo_dir)

    graph = parser.get_graph()
    caller = "service.ts::runPipeline"
    callee = "utils.ts::formatData"

    assert caller in graph
    assert callee in graph
    assert graph.has_edge(caller, callee)


def test_go_parsing(tmp_path):
    repo_dir = tmp_path / "go_repo"
    repo_dir.mkdir()

    go_file = repo_dir / "main.go"
    go_file.write_text("""package main

type Engine struct {
    power int
}

func (e *Engine) Start() bool {
    if e.power > 0 {
        return true
    }
    return false
}

func Bootstrap() {
    e := &Engine{power: 10}
    e.Start()
}
""", encoding="utf-8")

    parser = TreeSitterRepoParser(repo_dir, language="go")
    parser.parse_directory(repo_dir)

    entity_ids = list(parser.entities.keys())
    assert any("Engine" in eid for eid in entity_ids)
    assert any("Start" in eid for eid in entity_ids)
    assert any("Bootstrap" in eid for eid in entity_ids)

    # Check method ID has receiver struct
    start_id = [eid for eid in entity_ids if eid.endswith("Engine::Start")][0]
    assert start_id in parser.entities


def test_java_parsing(tmp_path):
    repo_dir = tmp_path / "java_repo"
    repo_dir.mkdir()

    java_file = repo_dir / "UserAction.java"
    java_file.write_text("""package com.app;

public class UserAction {
    public void execute() {
        validate();
    }

    private boolean validate() {
        return true;
    }
}
""", encoding="utf-8")

    parser = TreeSitterRepoParser(repo_dir, language="java")
    parser.parse_directory(repo_dir)

    entity_ids = list(parser.entities.keys())
    assert any("UserAction" in eid for eid in entity_ids)
    assert any("execute" in eid for eid in entity_ids)
    assert any("validate" in eid for eid in entity_ids)

    graph = parser.get_graph()
    assert graph.has_edge("UserAction.java::UserAction::execute", "UserAction.java::UserAction::validate")
