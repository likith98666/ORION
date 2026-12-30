"""Unit tests for the ORION Stage 4 Evaluation Suite."""

from __future__ import annotations

from pathlib import Path

import pytest

from orion.eval.__main__ import main, parse_args
from orion.eval.models import (
    ConfigSummary,
    EvalSuiteReport,
    EvalTrialResult,
)
from orion.eval.reporter import EvalReporter
from orion.eval.runner import EvalRunner
from orion.eval.tasks import EVAL_CATEGORIES, get_evaluation_tasks


class TestEvalTasks:
    """Validates properties and invariants of the 32 unseen tasks."""

    def test_task_count_and_uniqueness(self) -> None:
        tasks = get_evaluation_tasks()
        assert len(tasks) >= 30, f"Expected at least 30 unseen tasks, got {len(tasks)}"
        task_ids = [t.task_id for t in tasks]
        assert len(task_ids) == len(set(task_ids)), "Duplicate task_id detected"

    def test_all_seven_categories_represented(self) -> None:
        tasks = get_evaluation_tasks()
        found_categories = {t.category for t in tasks}
        for cat in EVAL_CATEGORIES:
            assert cat in found_categories, f"Category {cat} missing from tasks"
            count = sum(1 for t in tasks if t.category == cat)
            assert count >= 4, f"Category {cat} has only {count} tasks (minimum 4 required)"

    def test_task_attributes(self) -> None:
        tasks = get_evaluation_tasks()
        for task in tasks:
            assert task.task_id.startswith("eval_")
            assert len(task.name) > 3
            assert len(task.instruction) > 10
            assert len(task.source_files) >= 1
            assert len(task.test_files) >= 1
            assert task.primary_source_path.startswith("src/")
            assert task.primary_test_path.startswith("tests/")


class TestEvalModels:
    """Validates serialization of evaluation data models."""

    def test_trial_result_to_dict(self) -> None:
        res = EvalTrialResult(
            task_id="eval_logic_01",
            category="logic_bug",
            trial_index=1,
            config_name="model_single_shot",
            status="failed",
            failure_cause="malformed_patch",
            failure_evidence="Could not parse JSON",
            model_calls=1,
            input_tokens=50,
            output_tokens=25,
            latency_ms=120.5,
            cost_usd=0.0001,
            diff="",
            retries_used=0,
        )
        data = res.to_dict()
        assert data["task_id"] == "eval_logic_01"
        assert data["failure_cause"] == "malformed_patch"
        assert data["status"] == "failed"

    def test_suite_report_serialization(self) -> None:
        cfg = ConfigSummary(
            config_name="model_single_shot",
            total_trials=3,
            passed_trials=1,
            pass_rate_pct=33.33,
            failure_counts={"bad_fix": 2},
            total_model_calls=3,
            total_tokens=150,
            total_cost_usd=0.001,
            avg_latency_ms=100.0,
        )
        report = EvalSuiteReport(
            timestamp="2026-10-25T12:00:00Z",
            commit_hash="abc1234",
            model_name="llama3",
            provider_name="openai_compatible",
            base_url="http://localhost:11434/v1",
            task_count=1,
            trials_per_task=3,
            configs={"model_single_shot": cfg},
        )
        data = report.to_dict()
        assert data["commit_hash"] == "abc1234"
        assert "model_single_shot" in data["configs"]


class TestEvalReporter:
    """Validates terminal and Markdown report generation."""

    def test_render_terminal_and_markdown(self, tmp_path: Path) -> None:
        cfg = ConfigSummary(
            config_name="orion_with_recovery",
            total_trials=2,
            passed_trials=0,
            pass_rate_pct=0.0,
            failure_counts={"model_unavailable": 2},
            total_model_calls=0,
            total_tokens=0,
            total_cost_usd=0.0,
            avg_latency_ms=0.0,
        )
        report = EvalSuiteReport(
            timestamp="2026-10-25T12:00:00Z",
            commit_hash="deadbeef",
            model_name="none (mock)",
            provider_name="mock",
            base_url=None,
            task_count=1,
            trials_per_task=2,
            configs={"orion_with_recovery": cfg},
        )

        term_output = EvalReporter.render_terminal_summary(report)
        assert "ORION SWE EVALUATION RESULTS SUMMARY" in term_output
        assert "deadbeef" in term_output

        md_path = tmp_path / "TEST_RESULTS.md"
        md_output = EvalReporter.generate_results_markdown(report, output_path=md_path)
        assert md_path.exists()
        assert "# ORION Empirical Evaluation & Benchmark Results" in md_output
        assert "deadbeef" in md_output


class TestEvalRunner:
    """Validates runner execution, workspace sandboxing, and failure classification."""

    def test_unassisted_baseline_defect(self, tmp_path: Path) -> None:
        """Confirms that raw buggy files fail the test suite on initialization."""
        import shutil

        task = get_evaluation_tasks()[0]
        runner = EvalRunner(output_dir=tmp_path)
        ws_dir = runner._setup_workspace(task)
        try:
            code, out = runner._run_baseline_test(ws_dir)
            assert code != 0, f"Task {task.task_id} passed unexpectedly on initial code!"
        finally:
            shutil.rmtree(ws_dir, ignore_errors=True)

    def test_runner_mock_environment(self, tmp_path: Path) -> None:
        """When provider is mock, run_suite raises RuntimeError refusing to write fake data."""
        tasks = get_evaluation_tasks()[:1]
        runner = EvalRunner(output_dir=tmp_path)

        with pytest.raises(RuntimeError, match="INVALID RUN: no model configured"):
            runner.run_suite(
                tasks=tasks,
                trials_per_task=1,
                configs=["model_single_shot"],
            )

        assert not (tmp_path / "raw_trials.jsonl").exists()
        assert not (tmp_path / "results.json").exists()

    def test_classify_failure_cause(self) -> None:
        assert (
            EvalRunner.classify_failure("Host unreachable", has_unavail=True) == "model_unavailable"
        )
        assert EvalRunner.classify_failure("timed out waiting for response") == "timeout"
        assert EvalRunner.classify_failure("unparseable response from model") == "malformed_patch"
        assert EvalRunner.classify_failure("target file does not exist") == "wrong_file"
        assert EvalRunner.classify_failure("AssertionError in test suite") == "bad_fix"

    def test_single_shot_outcomes(self, tmp_path: Path) -> None:
        """Tests that single-shot handles success, wrong_file, malformed_patch, and bad_fix."""
        import json
        import shutil
        from unittest.mock import MagicMock

        task = get_evaluation_tasks()[0]  # eval_logic_01_discount (src/discount.py)
        runner = EvalRunner(output_dir=tmp_path)

        mock_runtime = MagicMock()
        mock_config = MagicMock()
        mock_config.provider_name = "test"
        mock_config.model_name = "test-model"
        runner._runtime = mock_runtime
        runner._model_config = mock_config

        # 1. Success case
        correct_fix = json.dumps(
            {
                "affected_files": ["src/discount.py"],
                "operations": [
                    {
                        "operation_type": "modify_file",
                        "path": "src/discount.py",
                        "new_content": (
                            "def calculate_discount(amount: float) -> float:\n"
                            "    if amount > 200.0:\n"
                            "        return amount - (amount * 0.2)\n"
                            "    elif amount > 100.0:\n"
                            "        return amount - (amount * 0.1)\n"
                            "    return amount\n"
                        ),
                    }
                ],
                "rationale": "subtract discounts correctly",
                "validation_steps": ["pytest"],
                "confidence": 0.95,
            }
        )
        mock_runtime.generate.return_value = MagicMock(
            text=correct_fix,
            input_tokens=100,
            output_tokens=50,
        )
        ws_dir = runner._setup_workspace(task)
        try:
            _, baseline = runner._run_baseline_test(ws_dir)
            res = runner._execute_model_single_shot(task, 1, ws_dir, baseline)
            assert res.status == "passed"
            assert res.failure_cause is None
        finally:
            shutil.rmtree(ws_dir, ignore_errors=True)

        # 2. Wrong file case
        wrong_file_fix = json.dumps(
            {
                "affected_files": ["src/other.py"],
                "operations": [
                    {
                        "operation_type": "modify_file",
                        "path": "src/other.py",
                        "new_content": "def foo(): pass\n",
                    }
                ],
                "rationale": "modified wrong file",
                "validation_steps": [],
                "confidence": 0.5,
            }
        )
        mock_runtime.generate.return_value = MagicMock(
            text=wrong_file_fix,
            input_tokens=100,
            output_tokens=50,
        )
        ws_dir = runner._setup_workspace(task)
        try:
            _, baseline = runner._run_baseline_test(ws_dir)
            res = runner._execute_model_single_shot(task, 1, ws_dir, baseline)
            assert res.status == "failed"
            assert res.failure_cause == "wrong_file"
        finally:
            shutil.rmtree(ws_dir, ignore_errors=True)

        # 3. Malformed patch case
        mock_runtime.generate.return_value = MagicMock(
            text="Sorry, I cannot help with that code.",
            input_tokens=50,
            output_tokens=20,
        )
        ws_dir = runner._setup_workspace(task)
        try:
            _, baseline = runner._run_baseline_test(ws_dir)
            res = runner._execute_model_single_shot(task, 1, ws_dir, baseline)
            assert res.status == "failed"
            assert res.failure_cause == "malformed_patch"
        finally:
            shutil.rmtree(ws_dir, ignore_errors=True)

        # 4. Bad fix case (tests still fail)
        bad_fix = json.dumps(
            {
                "affected_files": ["src/discount.py"],
                "operations": [
                    {
                        "operation_type": "modify_file",
                        "path": "src/discount.py",
                        "new_content": (
                            "def calculate_discount(amount: float) -> float:\n    return 0.0\n"
                        ),
                    }
                ],
                "rationale": "always return zero",
                "validation_steps": [],
                "confidence": 0.5,
            }
        )
        mock_runtime.generate.return_value = MagicMock(
            text=bad_fix,
            input_tokens=100,
            output_tokens=50,
        )
        ws_dir = runner._setup_workspace(task)
        try:
            _, baseline = runner._run_baseline_test(ws_dir)
            res = runner._execute_model_single_shot(task, 1, ws_dir, baseline)
            assert res.status == "failed"
            assert res.failure_cause == "bad_fix"
        finally:
            shutil.rmtree(ws_dir, ignore_errors=True)


class TestEvalCli:
    """Validates command-line arguments parsing."""

    def test_default_args(self) -> None:
        args = parse_args([])
        assert args.trials == 3
        assert args.limit is None
        assert args.no_docs is False

    def test_custom_flags(self) -> None:
        args = parse_args(["--trials", "1", "--limit", "5", "--category", "logic_bug", "--no-docs"])
        assert args.trials == 1
        assert args.limit == 5
        assert args.category == "logic_bug"
        assert args.no_docs is True


class TestEvalInvalidRun:
    """Validates that unconfigured or unreachable models stop before trials."""

    def test_cli_stops_when_model_unset(
        self,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
        tmp_path: Path,
    ) -> None:
        monkeypatch.delenv("ORION_MODEL_PROVIDER", raising=False)
        monkeypatch.delenv("ORION_MODEL_BASE_URL", raising=False)
        monkeypatch.delenv("ORION_MODEL_NAME", raising=False)
        out_dir = tmp_path / "eval_out"

        code = main(["--output-dir", str(out_dir)])
        assert code == 1
        captured = capsys.readouterr()
        assert "INVALID RUN: no model configured" in captured.out
        assert not out_dir.exists()

    def test_cli_stops_when_endpoint_unreachable(
        self,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
        tmp_path: Path,
    ) -> None:
        monkeypatch.setenv("ORION_MODEL_PROVIDER", "openai_compatible")
        monkeypatch.setenv("ORION_MODEL_BASE_URL", "http://127.0.0.1:59999/v1")
        monkeypatch.setenv("ORION_MODEL_NAME", "llama3")
        out_dir = tmp_path / "eval_out"

        code = main(["--output-dir", str(out_dir)])
        assert code == 1
        captured = capsys.readouterr()
        assert "INVALID RUN: no model configured" in captured.out
        assert not out_dir.exists()
