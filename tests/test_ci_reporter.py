"""Unit tests for the SemanticCacheReporter CI/CD reporting utility."""

import json
import subprocess
from pathlib import Path
import pytest

from predictive_semantic_cache import PredictiveCache, SemanticCacheReporter
from predictive_semantic_cache.ci.reporter import main


@pytest.fixture
def sample_git_repo(tmp_path):
    repo_dir = tmp_path / "ci_repo"
    repo_dir.mkdir()

    subprocess.run(["git", "init"], cwd=repo_dir, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Tester"], cwd=repo_dir, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo_dir, check=True, capture_output=True)

    f1 = repo_dir / "app.py"
    f1.write_text("def run():\n    return 'v1'\n\ndef constant():\n    return 42\n", encoding="utf-8")

    f2 = repo_dir / "ui.ts"
    f2.write_text("export function render(): string {\n    return 'v1';\n}\n", encoding="utf-8")

    subprocess.run(["git", "add", "."], cwd=repo_dir, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo_dir, check=True, capture_output=True)
    c1 = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo_dir, check=True, capture_output=True, text=True).stdout.strip()

    # Modify only app.py::run
    f1.write_text("def run():\n    return 'v2'\n\ndef constant():\n    return 42\n", encoding="utf-8")
    subprocess.run(["git", "add", "app.py"], cwd=repo_dir, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "update run"], cwd=repo_dir, check=True, capture_output=True)
    c2 = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo_dir, check=True, capture_output=True, text=True).stdout.strip()

    return repo_dir, c1, c2


def test_reporter_data_generation(sample_git_repo):
    repo_dir, c1, c2 = sample_git_repo
    cache = PredictiveCache(repo_path=repo_dir, strategy="changed_only")
    reporter = SemanticCacheReporter(cache=cache, cost_per_1k_tokens=0.0001, avg_tokens_per_entity=200)

    data = reporter.generate_report_data(c1, c2)

    assert data["total_entities"] >= 3
    assert data["stale_count"] == 1  # only app.py::run changed
    assert data["fresh_count"] >= 2
    assert data["retention_rate_pct"] > 50.0
    assert data["tokens_saved"] > 0
    assert data["cost_saved_usd"] > 0
    assert len(data["stale_entities"]) == 1
    assert data["stale_entities"][0]["entity_id"] == "app.py::run"


def test_reporter_markdown_format(sample_git_repo):
    repo_dir, c1, c2 = sample_git_repo
    cache = PredictiveCache(repo_path=repo_dir, strategy="changed_only")
    reporter = SemanticCacheReporter(cache=cache)

    md = reporter.generate_markdown(c1, c2)
    assert "### 🛡️ Semantic Cache Invalidation Report" in md
    assert "Estimated Tokens Saved" in md
    assert "app.py::run" in md


def test_reporter_cli(sample_git_repo, tmp_path):
    repo_dir, c1, c2 = sample_git_repo
    out_file = tmp_path / "report.md"

    exit_code = main([
        "--repo-path", str(repo_dir),
        "--from", c1,
        "--to", c2,
        "--strategy", "changed_only",
        "--format", "markdown",
        "--output", str(out_file),
    ])

    assert exit_code == 0
    assert out_file.exists()
    content = out_file.read_text(encoding="utf-8")
    assert "Semantic Cache Invalidation Report" in content
