"""CLI entrypoint for running the Orion SWE evaluation suite: python -m orion.eval."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from orion.eval.models import EvalTrialResult
from orion.eval.reporter import EvalReporter
from orion.eval.runner import EvalRunner
from orion.eval.tasks import EVAL_CATEGORIES, get_evaluation_tasks


def build_parser() -> argparse.ArgumentParser:
    """Builds the argument parser for the evaluation CLI."""
    parser = argparse.ArgumentParser(
        prog="python -m orion.eval",
        description="ORION Empirical Evaluation Suite across 32 unseen tasks.",
    )
    parser.add_argument(
        "--trials",
        type=int,
        default=3,
        help="Number of trials per task per configuration (default: 3).",
    )
    parser.add_argument(
        "--tasks",
        type=str,
        default=None,
        help="Comma-separated task IDs to evaluate.",
    )
    parser.add_argument(
        "--category",
        type=str,
        choices=EVAL_CATEGORIES,
        default=None,
        help="Filter tasks to a specific category.",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Limit execution to the first N tasks.",
    )
    parser.add_argument(
        "--configs",
        type=str,
        default="model_single_shot,orion_no_recovery,orion_with_recovery",
        help="Comma-separated configuration names to evaluate.",
    )
    parser.add_argument(
        "--output-dir",
        type=str,
        default="eval_results",
        help="Directory to store raw logs and summary results (default: eval_results).",
    )
    parser.add_argument(
        "--no-docs",
        action="store_true",
        help="Do not overwrite docs/RESULTS.md.",
    )
    return parser


def parse_args(args: list[str] | None = None) -> argparse.Namespace:
    """Parses CLI arguments."""
    parser = build_parser()
    return parser.parse_args(args)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)

    # 1. Pre-flight model reachability check
    is_valid, reason = EvalRunner.validate_model_configured()
    if not is_valid:
        print(f"INVALID RUN: no model configured ({reason})")
        return 1

    all_tasks = list(get_evaluation_tasks())

    if args.category:
        all_tasks = [t for t in all_tasks if t.category == args.category]

    if args.tasks:
        target_ids = {t.strip() for t in args.tasks.split(",") if t.strip()}
        all_tasks = [t for t in all_tasks if t.task_id in target_ids]

    if args.limit and args.limit > 0:
        all_tasks = all_tasks[: args.limit]

    configs = [c.strip() for c in args.configs.split(",") if c.strip()]

    print(
        f"Starting ORION Evaluation: {len(all_tasks)} tasks, "
        f"{args.trials} trials/task, configs={configs}..."
    )

    runner = EvalRunner(output_dir=args.output_dir)

    def on_trial(res: EvalTrialResult) -> None:
        status_mark = "PASS" if res.status == "passed" else f"FAIL ({res.failure_cause})"
        print(f"[{res.config_name}] Task {res.task_id} (Trial {res.trial_index}): {status_mark}")

    report = runner.run_suite(
        tasks=all_tasks,
        trials_per_task=args.trials,
        configs=configs,
        on_trial_complete=on_trial,
    )

    # Render terminal output
    print(EvalReporter.render_terminal_summary(report))

    # Generate docs/RESULTS.md
    if not args.no_docs:
        doc_path = Path("docs/RESULTS.md")
        EvalReporter.generate_results_markdown(report, output_path=doc_path)
        print(f"\nWrote full evaluation report to: {doc_path}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
