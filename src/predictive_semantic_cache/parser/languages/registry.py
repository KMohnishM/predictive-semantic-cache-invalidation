"""Central registry for language adapters and Tree-Sitter parsers."""

from __future__ import annotations
import os
from pathlib import Path
from typing import Dict, List, Optional, Set, Any, Union
import logging

try:
    import tree_sitter_language_pack
except ImportError:
    tree_sitter_language_pack = None

try:
    import tree_sitter_python
    from tree_sitter import Language, Parser
except ImportError:
    tree_sitter_python = None
    Parser = None
    Language = None

from .base import LanguageAdapter
from .python import PythonAdapter
from .typescript import TypeScriptAdapter, JavaScriptAdapter
from .golang import GoAdapter
from .java import JavaAdapter

logger = logging.getLogger(__name__)


class LanguageRegistry:
    """Registry maintaining active language adapters and parser instances."""

    _adapters: Dict[str, LanguageAdapter] = {}
    _ext_to_adapter: Dict[str, LanguageAdapter] = {}
    _parser_cache: Dict[str, Any] = {}

    @classmethod
    def _init_defaults(cls) -> None:
        if cls._adapters:
            return

        adapters: List[LanguageAdapter] = [
            PythonAdapter(),
            TypeScriptAdapter(),
            JavaScriptAdapter(),
            GoAdapter(),
            JavaAdapter(),
        ]

        for adapter in adapters:
            cls.register_adapter(adapter)

    @classmethod
    def register_adapter(cls, adapter: LanguageAdapter) -> None:
        """Register a new language adapter."""
        cls._adapters[adapter.language_name.lower()] = adapter
        for ext in adapter.file_extensions:
            cls._ext_to_adapter[ext.lower()] = adapter

    @classmethod
    def get_adapter(cls, language_name: str) -> Optional[LanguageAdapter]:
        """Get language adapter by name (e.g. 'python', 'typescript', 'go')."""
        cls._init_defaults()
        return cls._adapters.get(language_name.lower())

    @classmethod
    def get_adapter_for_file(
        cls,
        file_path: str,
        enabled_languages: Optional[Set[str]] = None
    ) -> Optional[LanguageAdapter]:
        """Find appropriate adapter for a file path based on its extension."""
        cls._init_defaults()
        ext = Path(file_path).suffix.lower()
        adapter = cls._ext_to_adapter.get(ext)
        if adapter is None:
            return None

        if enabled_languages is not None:
            norm_enabled = {l.lower() for l in enabled_languages}
            # Special case: 'typescript' can also cover javascript if enabled, or vice versa
            if adapter.language_name.lower() not in norm_enabled:
                if adapter.language_name.lower() == "javascript" and "typescript" in norm_enabled:
                    pass
                elif adapter.language_name.lower() == "typescript" and "javascript" in norm_enabled:
                    pass
                else:
                    return None

        return adapter

    @classmethod
    def get_all_supported_extensions(
        cls,
        enabled_languages: Optional[Set[str]] = None
    ) -> Set[str]:
        """Get set of all supported file extensions, optionally filtered by languages."""
        cls._init_defaults()
        if enabled_languages is None:
            return set(cls._ext_to_adapter.keys())

        norm_enabled = {l.lower() for l in enabled_languages}
        result = set()
        for ext, adapter in cls._ext_to_adapter.items():
            if adapter.language_name.lower() in norm_enabled:
                result.add(ext)
            elif adapter.language_name.lower() == "javascript" and "typescript" in norm_enabled:
                result.add(ext)
            elif adapter.language_name.lower() == "typescript" and "javascript" in norm_enabled:
                result.add(ext)
        return result

    @classmethod
    def detect_languages_in_directory(cls, dir_path: Union[str, Path]) -> List[str]:
        """Scan directory and detect languages present based on source files."""
        cls._init_defaults()
        base = Path(dir_path).resolve()
        detected: Set[str] = set()

        ignored = {
            ".git", "node_modules", "venv", ".venv", "env", ".env",
            "__pycache__", "build", "dist", ".pytest_cache", ".eggs",
            "site-packages", ".next", ".nuxt", "target", "vendor"
        }

        try:
            for root, dirs, files in os.walk(base):
                # Filter out ignored dirs in-place to avoid descending into them
                dirs[:] = [d for d in dirs if d not in ignored and not d.startswith(".")]

                for f in files:
                    ext = Path(f).suffix.lower()
                    if ext in cls._ext_to_adapter:
                        adapter = cls._ext_to_adapter[ext]
                        detected.add(adapter.language_name)
        except Exception as e:
            logger.warning(f"Error while detecting languages in {dir_path}: {e}")

        # If nothing detected, fallback to python
        if not detected:
            return ["python"]

        # If javascript detected alongside typescript, group or keep both
        ordered = sorted(list(detected))
        return ordered

    @classmethod
    def get_parser(cls, grammar_name: str) -> Any:
        """Get cached or new tree-sitter Parser instance for grammar."""
        # Note: tree-sitter Parser cannot be shared across threads or serialized,
        # but creating a lightweight parser object for a known Language is fast.
        try:
            if tree_sitter_language_pack is not None:
                return tree_sitter_language_pack.get_parser(grammar_name)
            raise ImportError("tree_sitter_language_pack not available")
        except Exception as exc:
            if grammar_name == "python" and tree_sitter_python is not None:
                logger.info("Using local tree_sitter_python parser fallback")
                return Parser(Language(tree_sitter_python.language()))
            raise RuntimeError(f"Could not load tree-sitter parser for {grammar_name}: {exc}")
