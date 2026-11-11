"""End-to-end tests for PredictiveCache on multi-language repositories."""

import subprocess
from pathlib import Path
import pytest

from predictive_semantic_cache import PredictiveCache


def test_polyglot_cache_invalidation(tmp_path):
    repo_dir = tmp_path / "polyglot_git_repo"
    repo_dir.mkdir()

    subprocess.run(["git", "init"], cwd=repo_dir, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Tester"], cwd=repo_dir, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo_dir, check=True, capture_output=True)

    py_file = repo_dir / "backend.py"
    py_file.write_text("def process():\n    return 'v1'\n", encoding="utf-8")

    ts_file = repo_dir / "frontend.ts"
    ts_file.write_text("export function render(): string {\n    return 'v1';\n}\n", encoding="utf-8")

    subprocess.run(["git", "add", "."], cwd=repo_dir, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo_dir, check=True, capture_output=True)
    c1 = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo_dir, check=True, capture_output=True, text=True).stdout.strip()

    # Modify both backend.py and frontend.ts
    py_file.write_text("def process():\n    return 'v2'\n", encoding="utf-8")
    ts_file.write_text("export function render(): string {\n    return 'v2';\n}\n", encoding="utf-8")

    subprocess.run(["git", "add", "."], cwd=repo_dir, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "update both"], cwd=repo_dir, check=True, capture_output=True)
    c2 = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo_dir, check=True, capture_output=True, text=True).stdout.strip()

    # 1. Auto-detect both languages
    cache = PredictiveCache(repo_path=repo_dir, strategy="changed_only")
    summary = cache.get_stale_summary(c1, c2)

    assert "python" in summary["languages"]
    assert "typescript" in summary["languages"]
    stale_ids = summary["stale_entity_ids"]
    assert "backend.py::process" in stale_ids
    assert "frontend.ts::render" in stale_ids

    # 2. Explicitly filter only Python
    cache_py = PredictiveCache(repo_path=repo_dir, strategy="changed_only", languages=["python"])
    summary_py = cache_py.get_stale_summary(c1, c2)
    assert "backend.py::process" in summary_py["stale_entity_ids"]
    assert "frontend.ts::render" not in summary_py["stale_entity_ids"]

    # 3. Explicitly filter only TypeScript
    cache_ts = PredictiveCache(repo_path=repo_dir, strategy="changed_only", languages=["typescript"])
    summary_ts = cache_ts.get_stale_summary(c1, c2)
    assert "frontend.ts::render" in summary_ts["stale_entity_ids"]
    assert "backend.py::process" not in summary_ts["stale_entity_ids"]
