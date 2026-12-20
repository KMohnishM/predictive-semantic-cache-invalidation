"""Repository snapshot builder using Pipeline A's TreeSitterRepoParser.

Uses the Pipeline A TreeSitterRepoParser from src/parser/ for entity extraction
and call-graph construction. Benchmarking adds no custom parsing logic of its own.

SnapshotParser wraps TreeSitterRepoParser to provide get_dependents(max_hops),
which is used by fixed_hop strategy propagation and by caller-perspective query
generation.
"""

from __future__ import annotations

import logging
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

try:
    from ..parser.git_helper import GitHelper
    from ..parser.tree_sitter_repo_parser import TreeSitterRepoParser
    from ..parser.languages import LanguageRegistry
except (ImportError, ValueError):
    from predictive_semantic_cache.parser.git_helper import GitHelper
    from predictive_semantic_cache.parser.tree_sitter_repo_parser import TreeSitterRepoParser
    from predictive_semantic_cache.parser.languages import LanguageRegistry

from .types import RepositoryEntity, RepositorySnapshot


logger = logging.getLogger("benchmarking")


# ---------------------------------------------------------------------------
# Low-level helpers
# ---------------------------------------------------------------------------

def _list_source_files_at_commit(
    git_helper: GitHelper,
    commit_hash: str,
    languages: Optional[List[str]] = None
) -> List[str]:
    """List relative file paths of supported source files present in git repository at commit."""
    supported_exts = LanguageRegistry.get_all_supported_extensions(set(languages) if languages else None)
    output = git_helper._run_git_command(["ls-tree", "-r", "--name-only", commit_hash])
    return [
        line.strip()
        for line in output.splitlines()
        if line.strip() and Path(line.strip()).suffix.lower() in supported_exts
    ]


def _list_python_files_at_commit(git_helper: GitHelper, commit_hash: str) -> List[str]:
    """Legacy helper: list relative Python files present at commit."""
    return _list_source_files_at_commit(git_helper, commit_hash, languages=["python"])


def _adapter_entity(pipeline_a_entity: Any, file_path: str) -> RepositoryEntity:
    """Convert a Pipeline A Entity to a benchmarking RepositoryEntity."""
    return RepositoryEntity(
        entity_id=pipeline_a_entity.entity_id,
        entity_type=pipeline_a_entity.entity_type,
        file_path=file_path,
        lineno=pipeline_a_entity.lineno,
        end_lineno=pipeline_a_entity.end_lineno,
        name=pipeline_a_entity.entity_id.split("::")[-1],
        source_code=pipeline_a_entity.source_code,
    )


# ---------------------------------------------------------------------------
# SnapshotParser - wraps TreeSitterRepoParser for fixed_hop propagation
# ---------------------------------------------------------------------------

class SnapshotParser:
    """
    Thin wrapper around the Pipeline A TreeSitterRepoParser stored on
    RepositorySnapshot.

    Provides get_dependents(entity_id, max_hops) for fixed_hop strategy
    propagation and caller-perspective query generation.
    """

    def __init__(self, repo_parser: TreeSitterRepoParser) -> None:
        """Initialize SnapshotParser with an underlying TreeSitterRepoParser instance.

        Args:
            repo_parser: TreeSitterRepoParser instance.
        """
        self._parser = repo_parser

    def get_dependents(self, entity_id: str, max_hops: int = 1) -> List[str]:
        """
        Return entity IDs reachable from entity_id in the reverse call graph
        (i.e. callers of entity_id, callers of callers, ...) up to max_hops.

        Excludes entity_id itself. If entity_id is not in the graph, returns [].
        max_hops. Delegates directly to TreeSitterRepoParser.get_dependents()
        """
        try:
            result: Set[str] = self._parser.get_dependents(entity_id, max_hops=max_hops)
            return list(result - {entity_id})
        except Exception as exc:
            logger.warning("get_dependents(%s) failed: %s", entity_id, exc)
            return []


# ---------------------------------------------------------------------------
# Snapshot builder
# ---------------------------------------------------------------------------

def build_repository_snapshot(
    git_helper: GitHelper,
    commit_hash: str,
    languages: Optional[List[str]] = None,
) -> RepositorySnapshot:
    """
    Build a RepositorySnapshot for a given commit.

    Entity extraction and call-graph construction are delegated entirely to
    TreeSitterRepoParser from src/parser/ (Pipeline A's authoritative parser).
    """
    source_files = _list_source_files_at_commit(git_helper, commit_hash, languages=languages)

    # Check out all source files from the commit into a temp directory so the
    # parser can process them.
    with tempfile.TemporaryDirectory(prefix="bench_snapshot_") as tmp_dir:
        tmp_root = Path(tmp_dir)

        for rel_path in source_files:
            source = git_helper.get_file_content_at_commit(commit_hash, rel_path)
            if not source:
                continue
            dest = tmp_root / rel_path
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(source, encoding="utf-8", errors="replace")

        # Build entities + call graph using Pipeline A's TreeSitterRepoParser
        repo_parser = TreeSitterRepoParser(repo_path=str(tmp_root), language=languages)
        repo_parser.parse_directory(str(tmp_root))

    # Convert Pipeline A Entity objects to benchmarking RepositoryEntity objects
    entities: Dict[str, RepositoryEntity] = {}
    for entity_id, pa_entity in repo_parser.entities.items():
        bench_entity = _adapter_entity(pa_entity, pa_entity.file_path)
        entities[entity_id] = bench_entity

    graph = repo_parser.get_graph()
    snapshot_parser = SnapshotParser(repo_parser)

    logger.info(
        "Snapshot built for %s: %d entities, %d call edges",
        commit_hash[:8],
        len(entities),
        graph.number_of_edges(),
    )

    return RepositorySnapshot(
        commit_hash=commit_hash,
        entities=entities,
        graph=graph,
        parser=snapshot_parser,
    )
