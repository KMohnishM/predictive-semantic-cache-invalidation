"""Script to train a Universal Multi-Language DriftPredictor model.

Extracts graph structural, git evolutionary, and Tree-Sitter complexity features
across multi-language repositories (Python, TypeScript, JavaScript, Go, Java)
and trains a calibrated high-recall gradient boosting predictor.
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
from pathlib import Path
import numpy as np
import pandas as pd

from predictive_semantic_cache import DriftPredictor, FeatureExtractor
from predictive_semantic_cache.parser import GitHelper, TreeSitterRepoParser
from predictive_semantic_cache.parser.languages import LanguageRegistry

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("train_polyglot_model")


def extract_features_and_labels(
    repo_path: Path,
    num_commits: int = 20,
    languages: list[str] | None = None,
) -> tuple[pd.DataFrame, pd.Series]:
    """Extract training feature matrix and drift labels across commit pairs."""
    git_helper = GitHelper(str(repo_path))
    commits = git_helper.get_commit_history(count=num_commits)

    if len(commits) < 2:
        logger.warning("Fewer than 2 commits found in repository. Using working directory state.")
        parser = TreeSitterRepoParser(str(repo_path), language=languages)
        parser.parse_directory(str(repo_path))
        extractor = FeatureExtractor(parser)
        entities = list(parser.entities.keys())

        features_list = []
        labels = []
        for eid in entities:
            feats = extractor.extract_features(eid, modified_entities=set())
            features_list.append(feats)
            labels.append(0)

        df = pd.DataFrame(features_list, index=entities)
        series = pd.Series(labels, index=entities)
        return df, series

    features_list = []
    labels = []
    sample_index = []

    logger.info(f"Extracting features across {len(commits)-1} commit transitions...")

    for i in range(len(commits) - 1):
        c_prev, c_curr = commits[i], commits[i + 1]
        modified_files = git_helper.get_modified_files(c_prev, c_curr)
        if not modified_files:
            continue

        # Parser at commit curr
        parser_curr = TreeSitterRepoParser(str(repo_path), language=languages)
        parser_curr.parse_directory(str(repo_path))

        # Parser at commit prev
        parser_prev = TreeSitterRepoParser(str(repo_path), language=languages)
        for fpath in modified_files:
            content = git_helper.get_file_content_at_commit(c_prev, fpath)
            if content:
                parser_prev.parse_file_content(fpath, content)

        extractor = FeatureExtractor(
            parser_curr,
            git_helper=git_helper,
            commit_a=c_prev,
            commit_b=c_curr,
            parser_a=parser_prev,
        )

        directly_changed = set()
        for fpath in modified_files:
            for eid, ent in parser_curr.entities.items():
                if ent.file_path == fpath:
                    directly_changed.add(eid)

        # Sample directly changed + 1-hop and 2-hop dependents + random fresh entities
        sample_pool = set(directly_changed)
        for de in list(directly_changed):
            sample_pool.update(parser_curr.get_dependents(de, max_hops=2))

        # Add some distant fresh nodes for balance
        all_eids = list(parser_curr.entities.keys())
        if len(all_eids) > len(sample_pool):
            extra_fresh = np.random.choice(
                [e for e in all_eids if e not in sample_pool],
                size=min(len(sample_pool) * 2, len(all_eids) - len(sample_pool)),
                replace=False,
            )
            sample_pool.update(extra_fresh)

        for eid in sample_pool:
            feats = extractor.extract_features(eid, modified_entities=directly_changed)
            # Label: 1 if directly changed or 1-hop dependent to change, else 0
            is_stale = 1 if (eid in directly_changed or feats.get("distance_to_modified_directed", 999) <= 1) else 0

            features_list.append(feats)
            labels.append(is_stale)
            sample_index.append(f"{c_curr[:8]}_{eid}")

    df = pd.DataFrame(features_list, index=sample_index)
    series = pd.Series(labels, index=sample_index)
    return df, series


def main():
    parser = argparse.ArgumentParser(description="Train Universal Polyglot DriftPredictor")
    parser.add_argument("--repo-path", default=".", help="Repository path to train on")
    parser.add_argument("--output-model", default="models/polyglot_drift_predictor.pkl", help="Output .pkl path")
    parser.add_argument("--num-commits", type=int, default=30, help="Number of commit transitions to mine")
    parser.add_argument("--languages", nargs="+", default=None, help="Languages to include (default: all detected)")
    parser.add_argument("--model-type", default="hist_gradient_boosting", choices=[
        "hist_gradient_boosting", "random_forest", "gradient_boosting", "extra_trees", "lightgbm"
    ])
    parser.add_argument("--target-recall", type=float, default=0.98, help="Target out-of-fold recall (default: 0.98)")

    args = parser.parse_args()
    repo_path = Path(args.repo_path).resolve()
    logger.info(f"Starting training on {repo_path}")

    X_df, y_series = extract_features_and_labels(
        repo_path=repo_path,
        num_commits=args.num_commits,
        languages=args.languages,
    )

    logger.info(f"Extracted dataset shape: {X_df.shape[0]} samples x {X_df.shape[1]} features")
    logger.info(f"Class distribution: {y_series.value_counts().to_dict()}")

    if len(X_df) == 0:
        logger.error("No training samples extracted. Aborting.")
        return 1

    predictor = DriftPredictor(
        model_type=args.model_type,
        task_type="classification",
        target_recall=args.target_recall,
    )

    predictor.train(X_df.values, y_series.values, feature_names=list(X_df.columns))
    logger.info(f"Model trained! Calibrated threshold: {predictor.decision_threshold:.4f}")

    out_path = Path(args.output_model).resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    predictor.save(str(out_path))
    logger.info(f"Model artifact successfully saved to: {out_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
