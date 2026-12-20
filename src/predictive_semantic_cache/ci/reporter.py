"""Pull Request & CI/CD Cost-Guard reporting utility.

Analyzes semantic cache drift between git revisions and generates rich markdown
summaries detailing cache retention rates and estimated embedding API cost savings.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

from ..client import PredictiveCache
from ..parser.tree_sitter_repo_parser import Entity


class SemanticCacheReporter:
    """Generates analytical reports on cache invalidation and token savings."""

    def __init__(
        self,
        cache: PredictiveCache,
        cost_per_1k_tokens: float = 0.0001,  # e.g., text-embedding-3-small ($0.02 / 1M tokens)
        avg_tokens_per_entity: int = 250,
    ) -> None:
        """Initialize reporter.

        Args:
            cache: Configured PredictiveCache client instance.
            cost_per_1k_tokens: Embedding provider cost per 1,000 tokens (USD).
            avg_tokens_per_entity: Estimated average token count per code function/class.
        """
        self.cache = cache
        self.cost_per_1k_tokens = cost_per_1k_tokens
        self.avg_tokens_per_entity = avg_tokens_per_entity

    def generate_report_data(
        self,
        from_commit: str,
        to_commit: str,
    ) -> Dict[str, Any]:
        """Compute invalidation metrics and cost savings breakdown."""
        summary = self.cache.get_stale_summary(from_commit, to_commit)
        stale_entities = self.cache.get_stale_entities(from_commit, to_commit)
        modified_files = self.cache.git_helper.get_modified_files(from_commit, to_commit)

        total = summary["total_entities"]
        stale_count = summary["stale_count"]
        fresh_count = max(0, total - stale_count)

        retention_rate = (fresh_count / total * 100.0) if total > 0 else 100.0
        reembed_ratio = summary["reembed_ratio"]

        # Cost & token savings estimates
        tokens_full_reindex = total * self.avg_tokens_per_entity
        tokens_selective = stale_count * self.avg_tokens_per_entity
        tokens_saved = max(0, tokens_full_reindex - tokens_selective)

        cost_full_reindex = (tokens_full_reindex / 1000.0) * self.cost_per_1k_tokens
        cost_selective = (tokens_selective / 1000.0) * self.cost_per_1k_tokens
        cost_saved = max(0.0, cost_full_reindex - cost_selective)

        entity_details = []
        for ent in stale_entities:
            entity_details.append({
                "entity_id": ent.entity_id,
                "entity_type": ent.entity_type,
                "file_path": ent.file_path,
                "lineno": ent.lineno,
                "end_lineno": ent.end_lineno,
                "complexity": ent.cyclomatic_complexity,
            })

        return {
            "from_commit": from_commit,
            "to_commit": to_commit,
            "strategy": summary["strategy"],
            "languages": summary.get("languages", []),
            "total_entities": total,
            "modified_files_count": len(modified_files),
            "stale_count": stale_count,
            "fresh_count": fresh_count,
            "retention_rate_pct": retention_rate,
            "reembed_ratio_pct": reembed_ratio * 100.0,
            "tokens_saved": tokens_saved,
            "cost_saved_usd": cost_saved,
            "cost_full_reindex_usd": cost_full_reindex,
            "cost_selective_usd": cost_selective,
            "stale_entities": entity_details,
        }

    def generate_markdown(
        self,
        from_commit: str,
        to_commit: str,
        title: str = "Semantic Cache Invalidation Report",
    ) -> str:
        """Generate a formatted GitHub-flavored Markdown report."""
        data = self.generate_report_data(from_commit, to_commit)

        langs_str = ", ".join(data["languages"]) if data["languages"] else "auto-detected"
        from_short = data["from_commit"][:8] if len(data["from_commit"]) >= 8 else data["from_commit"]
        to_short = data["to_commit"][:8] if len(data["to_commit"]) >= 8 else data["to_commit"]

        lines = [
            f"### 🛡️ {title}",
            "",
            f"**Commit Range:** `{from_short}`...`to_short` | **Languages:** `{langs_str}` | **Strategy:** `{data['strategy']}`",
            "",
            "| Metric | Value |",
            "| :--- | :--- |",
            f"| **Total Entities in Repo** | `{data['total_entities']:,}` |",
            f"| **Touched Files** | `{data['modified_files_count']}` |",
            f"| **Stale Entities (Re-embedding)** | `{data['stale_count']:,}` ({data['reembed_ratio_pct']:.1f}%) |",
            f"| **Fresh Entities (Preserved)** | `{data['fresh_count']:,}` ({data['retention_rate_pct']:.1f}%) |",
            f"| **Estimated Tokens Saved** | `~{data['tokens_saved']:,}` tokens |",
            f"| **API Cost Saved** | **${data['cost_saved_usd']:.4f}** ({data['retention_rate_pct']:.1f}% reduction) |",
            "",
        ]

        if data["stale_entities"]:
            lines.append("<details>")
            lines.append(f"<summary><b>View Drifted Entities ({len(data['stale_entities'])})</b></summary>")
            lines.append("")
            lines.append("| Entity ID | Type | File Location | Complexity |")
            lines.append("| :--- | :--- | :--- | :--- |")
            for ent in data["stale_entities"][:50]:  # Cap at 50 to avoid hitting PR comment limits
                lines.append(
                    f"| `{ent['entity_id']}` | `{ent['entity_type']}` | `{ent['file_path']}:{ent['lineno']}` | `{ent['complexity']:.1f}` |"
                )
            if len(data["stale_entities"]) > 50:
                lines.append(f"| *... and {len(data['stale_entities']) - 50} more* | | | |")
            lines.append("")
            lines.append("</details>")
        else:
            lines.append("> ✅ **Zero semantic drift detected.** All vector embeddings remain fresh and cached.")

        return "\n".join(lines)


def main(argv: Optional[List[str]] = None) -> int:
    """CLI entrypoint for generating semantic cache invalidation reports."""
    parser = argparse.ArgumentParser(
        description="Generate semantic cache invalidation and cost-guard reports for Git diffs."
    )
    parser.add_argument("--repo-path", default=".", help="Target Git repository path (default: current directory)")
    parser.add_argument("--from", dest="from_commit", default="HEAD~1", help="Base Git commit hash or ref (default: HEAD~1)")
    parser.add_argument("--to", dest="to_commit", default="HEAD", help="Target Git commit hash or ref (default: HEAD)")
    parser.add_argument("--strategy", default="predictive_ml", choices=["predictive_ml", "changed_only", "fixed_hop"])
    parser.add_argument("--model-path", default=None, help="Custom .pkl DriftPredictor model path")
    parser.add_argument("--languages", nargs="+", default=None, help="Explicit languages to evaluate (e.g. python typescript go)")
    parser.add_argument("--format", default="markdown", choices=["markdown", "json", "summary", "github_step_summary"])
    parser.add_argument("--output", default=None, help="Optional output file path")
    parser.add_argument("--cost-per-1k-tokens", type=float, default=0.0001, help="Embedding API cost per 1k tokens in USD")
    parser.add_argument("--avg-tokens-per-entity", type=int, default=250, help="Estimated tokens per code entity")

    args = parser.parse_args(argv)

    try:
        cache = PredictiveCache(
            repo_path=args.repo_path,
            model_path=args.model_path,
            strategy=args.strategy,
            languages=args.languages,
        )
        reporter = SemanticCacheReporter(
            cache=cache,
            cost_per_1k_tokens=args.cost_per_1k_tokens,
            avg_tokens_per_entity=args.avg_tokens_per_entity,
        )

        if args.format == "json":
            output_content = json.dumps(reporter.generate_report_data(args.from_commit, args.to_commit), indent=2)
        elif args.format in ("markdown", "github_step_summary"):
            output_content = reporter.generate_markdown(args.from_commit, args.to_commit)
        else:
            data = reporter.generate_report_data(args.from_commit, args.to_commit)
            output_content = (
                f"Semantic Cache Summary [{args.from_commit[:8]}..{args.to_commit[:8]}]:\n"
                f"  Total Entities:     {data['total_entities']:,}\n"
                f"  Stale (Re-embed):   {data['stale_count']:,} ({data['reembed_ratio_pct']:.1f}%)\n"
                f"  Fresh (Preserved):  {data['fresh_count']:,} ({data['retention_rate_pct']:.1f}%)\n"
                f"  Tokens Saved:       ~{data['tokens_saved']:,}\n"
                f"  Est. Cost Saved:    ${data['cost_saved_usd']:.4f}\n"
            )

        if args.format == "github_step_summary":
            summary_file = os.getenv("GITHUB_STEP_SUMMARY")
            if summary_file:
                with open(summary_file, "a", encoding="utf-8") as f:
                    f.write(output_content + "\n")

        if args.output:
            out_path = Path(args.output).resolve()
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(output_content, encoding="utf-8")
            print(f"Report written to: {out_path}")
        else:
            print(output_content)

        return 0

    except Exception as e:
        print(f"Error generating semantic cache report: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
