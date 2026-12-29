"""Stage 4 Evaluation Runner.

Runs 32 unseen tasks across 3 configurations:
1. model_single_shot
2. orion_no_recovery
3. orion_with_recovery

Captures exact pass rates, tokens, latencies, costs, and grouped failure causes.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

from orion.api.dto import TaskSubmissionRequest
from orion.api.service import MissionAPIService
from orion.config.model_config import ModelConfig
from orion.core.swe.cognitive.errors import (
    InvalidPatchError,
    UnsafePatchPathError,
)
from orion.core.swe.cognitive.patch_contracts import PatchOperationType
from orion.core.swe.cognitive.patch_synthesizer import (
    PATCH_FORMAT_INSTRUCTIONS,
)
from orion.core.swe.cognitive.patch_validator import PatchValidator
from orion.core.workspace.models import Workspace
from orion.eval.models import (
    ConfigSummary,
    EvalSuiteReport,
    EvalTrialResult,
    FailureCause,
)
from orion.eval.tasks import EvalTask, get_evaluation_tasks
from orion.models.contracts import ModelRequest
from orion.models.errors import sanitize_error_message
from orion.models.providers.openai_compatible import OpenAICompatibleProvider
from orion.models.providers.registry import ModelProviderRegistry
from orion.models.runtime.runtime import ModelRuntime
from orion.models.selection.selector import ModelSelector


def _get_git_commit_hash() -> str:
    try:
        res = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            capture_output=True,
            text=True,
            check=False,
        )
        if res.returncode == 0:
            return res.stdout.strip()
    except Exception:
        pass
    return "HEAD"


class EvalRunner:
    """Executes evaluation tasks across multiple configurations and trials."""

    def __init__(
        self,
        output_dir: Path | str = "eval_results",
        model_runtime: ModelRuntime | None = None,
        model_config: ModelConfig | None = None,
    ) -> None:
        self.output_dir = Path(output_dir).resolve()
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.raw_log_path = self.output_dir / "raw_trials.jsonl"

        self._runtime: ModelRuntime | None
        self._model_config: ModelConfig | None

        if model_runtime is not None and model_config is not None:
            self._runtime = model_runtime
            self._model_config = model_config
        else:
            self._runtime, self._model_config = self._init_runtime_from_env()

    @staticmethod
    def _init_runtime_from_env() -> tuple[ModelRuntime | None, ModelConfig | None]:
        provider_name = os.environ.get("ORION_MODEL_PROVIDER", "").strip().lower()
        if not provider_name or provider_name == "mock":
            return None, None

        base_url = os.environ.get("ORION_MODEL_BASE_URL", "http://localhost:11434/v1").strip()
        model_name = os.environ.get("ORION_MODEL_NAME", "llama3").strip()
        api_key = os.environ.get("ORION_MODEL_API_KEY", "").strip() or None
        timeout = float(os.environ.get("ORION_MODEL_TIMEOUT", "60.0"))
        max_retries = int(os.environ.get("ORION_MODEL_MAX_RETRIES", "2"))

        cfg = ModelConfig(
            provider_name=provider_name,
            model_name=model_name,
            base_url=base_url,
            api_key=api_key,
            timeout_seconds=timeout,
            max_retries=max_retries,
        )
        provider = OpenAICompatibleProvider(
            name=provider_name,
            model_name=model_name,
            base_url=base_url,
            api_key=api_key,
            timeout_seconds=timeout,
            max_retries=max_retries,
        )
        reg = ModelProviderRegistry()
        reg.register(provider)
        selector = ModelSelector(registry=reg)
        runtime = ModelRuntime(selector=selector)
        return runtime, cfg

    @staticmethod
    def _estimate_cost(in_tok: int, out_tok: int) -> float:
        # Standard estimation: $5.00/M input, $15.00/M output
        return round((in_tok * 0.000005) + (out_tok * 0.000015), 6)

    @staticmethod
    def classify_failure(
        evidence: str,
        *,
        has_unavail: bool = False,
        model_calls: int = 1,
        test_exit_code: int = 1,
    ) -> FailureCause:
        """Classifies a failure into one of the standardized taxonomy buckets."""
        if has_unavail or model_calls == 0:
            return "model_unavailable"
        ev_lower = evidence.lower()
        if "timed out" in ev_lower or "timeout" in ev_lower:
            return "timeout"
        if "empty patch" in ev_lower or "malformed" in ev_lower or "unparseable" in ev_lower:
            return "malformed_patch"
        if (
            "cannot modify" in ev_lower
            or "outside workspace" in ev_lower
            or "non-existent" in ev_lower
            or "target file does not exist" in ev_lower
            or "unexpected files" in ev_lower
        ):
            return "wrong_file"
        return "bad_fix"

    @staticmethod
    def validate_model_configured() -> tuple[bool, str]:
        """Validates that a real model provider is configured and reachable.

        Returns:
            (is_valid, reason)
        """
        provider_name = os.environ.get("ORION_MODEL_PROVIDER", "").strip().lower()
        if not provider_name or provider_name == "mock":
            return False, "ORION_MODEL_PROVIDER is unset or 'mock'"

        base_url = os.environ.get("ORION_MODEL_BASE_URL", "").strip()
        if not base_url:
            return False, "ORION_MODEL_BASE_URL is unset"

        model_name = os.environ.get("ORION_MODEL_NAME", "").strip()
        if not model_name:
            return False, "ORION_MODEL_NAME is unset"

        # Check reachability via GET <base_url>/models
        try:
            req = urllib.request.Request(
                f"{base_url.rstrip('/')}/models",
                headers={"User-Agent": "orion-eval-probe"},
            )
            api_key = os.environ.get("ORION_MODEL_API_KEY", "").strip()
            if api_key:
                req.add_header("Authorization", f"Bearer {api_key}")

            with urllib.request.urlopen(req, timeout=3.0) as resp:
                if resp.status not in (200, 204):
                    return False, f"endpoint returned HTTP {resp.status}"
                data = json.loads(resp.read().decode("utf-8"))
                models_list: list[str] = []
                if isinstance(data, dict) and "data" in data and isinstance(data["data"], list):
                    models_list = [m.get("id", "") for m in data["data"] if isinstance(m, dict)]
                elif isinstance(data, list):
                    models_list = [m.get("id", "") if isinstance(m, dict) else str(m) for m in data]
                if models_list and model_name not in models_list:
                    return False, f"model '{model_name}' not listed in {base_url}/models"
        except Exception as exc:
            return False, f"endpoint {base_url} is unreachable: {exc}"

        return True, "ok"

    def run_suite(
        self,
        tasks: Sequence[EvalTask] | None = None,
        trials_per_task: int = 3,
        configs: Sequence[str] = (
            "model_single_shot",
            "orion_no_recovery",
            "orion_with_recovery",
        ),
        on_trial_complete: Callable[[EvalTrialResult], None] | None = None,
    ) -> EvalSuiteReport:
        if self._runtime is None or self._model_config is None:
            raise RuntimeError("INVALID RUN: no model configured.")

        active_tasks = list(tasks) if tasks is not None else list(get_evaluation_tasks())
        all_results: list[EvalTrialResult] = []

        # Clear or prepare raw log file
        self.raw_log_path.write_text("", encoding="utf-8")

        for task in active_tasks:
            for trial_idx in range(1, trials_per_task + 1):
                for cfg_name in configs:
                    try:
                        res = self._run_single_trial(task, trial_idx, cfg_name)
                    except Exception as exc:  # one bad trial must not end the whole run
                        res = EvalTrialResult(
                            task_id=task.task_id,
                            category=task.category,
                            trial_index=trial_idx,
                            config_name=cfg_name,
                            status="failed",
                            failure_cause="error",
                            failure_evidence=sanitize_error_message(f"{type(exc).__name__}: {exc}"),
                            model_calls=0,
                            input_tokens=0,
                            output_tokens=0,
                            latency_ms=0.0,
                            cost_usd=0.0,
                            diff="",
                            retries_used=0,
                        )
                    all_results.append(res)

                    with open(self.raw_log_path, "a", encoding="utf-8") as f:
                        f.write(json.dumps(res.to_dict()) + "\n")

                    if on_trial_complete is not None:
                        on_trial_complete(res)

        # Build summaries
        config_summaries: dict[str, ConfigSummary] = {}
        for cfg_name in configs:
            cfg_res = [r for r in all_results if r.config_name == cfg_name]
            summary = ConfigSummary(config_name=cfg_name)
            summary.compute_aggregates(cfg_res)
            config_summaries[cfg_name] = summary

        report = EvalSuiteReport(
            timestamp=datetime.now(UTC).isoformat(),
            commit_hash=_get_git_commit_hash(),
            model_name=(
                self._model_config.model_name
                if (self._model_config and self._model_config.model_name)
                else "none (mock)"
            ),
            provider_name=(
                self._model_config.provider_name
                if (self._model_config and self._model_config.provider_name)
                else "mock"
            ),
            base_url=(self._model_config.base_url if self._model_config else None),
            task_count=len(active_tasks),
            trials_per_task=trials_per_task,
            configs=config_summaries,
            trials=all_results,
        )

        results_json_path = self.output_dir / "results.json"
        results_json_path.write_text(json.dumps(report.to_dict(), indent=2), encoding="utf-8")
        return report

    def _setup_workspace(self, task: EvalTask) -> Path:
        td = Path(tempfile.mkdtemp(prefix=f"orion_eval_{task.task_id}_")).resolve()
        for rel, content in task.source_files.items():
            p = td / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(content, encoding="utf-8")
        for rel, content in task.test_files.items():
            p = td / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(content, encoding="utf-8")
        return td

    def _run_baseline_test(self, ws_path: Path) -> tuple[int, str]:
        cmd = [sys.executable, "-m", "pytest", "tests", "-q"]
        res = subprocess.run(
            cmd,
            cwd=str(ws_path),
            capture_output=True,
            text=True,
            check=False,
            timeout=15,
        )
        output = (res.stdout or "") + ("\n" + res.stderr if res.stderr else "")
        return res.returncode, output.strip()

    def _run_single_trial(
        self,
        task: EvalTask,
        trial_index: int,
        config_name: str,
    ) -> EvalTrialResult:
        ws_path = self._setup_workspace(task)
        try:
            if config_name == "model_single_shot":
                baseline_output = ""
                if self._runtime is not None:
                    _, baseline_output = self._run_baseline_test(ws_path)
                return self._execute_model_single_shot(task, trial_index, ws_path, baseline_output)
            elif config_name == "orion_no_recovery":
                return self._execute_orion_pipeline(
                    task, trial_index, ws_path, config_name, recovery_budget=0
                )
            elif config_name == "orion_with_recovery":
                return self._execute_orion_pipeline(
                    task, trial_index, ws_path, config_name, recovery_budget=2
                )
            else:
                raise ValueError(f"Unknown configuration name: {config_name}")
        finally:
            shutil.rmtree(ws_path, ignore_errors=True)

    def _execute_model_single_shot(
        self,
        task: EvalTask,
        trial_index: int,
        ws_path: Path,
        baseline_output: str,
    ) -> EvalTrialResult:
        if self._runtime is None or self._model_config is None:
            return EvalTrialResult(
                task_id=task.task_id,
                category=task.category,
                trial_index=trial_index,
                config_name="model_single_shot",
                status="failed",
                failure_cause="model_unavailable",
                failure_evidence=(
                    "No real model runtime configured or endpoint unreachable. "
                    "Set ORION_MODEL_PROVIDER and related env vars."
                ),
                model_calls=0,
                input_tokens=0,
                output_tokens=0,
                latency_ms=0.0,
                cost_usd=0.0,
                diff="",
                retries_used=0,
            )

        ws = Workspace(repository_root=ws_path, task_id=UUID(int=1), execution_id=UUID(int=1))
        validator = PatchValidator()
        src_path = task.primary_source_path
        src_content = (ws_path / src_path).read_text(encoding="utf-8")

        prompt = (
            f"TASK INSTRUCTION:\n{task.instruction}\n\n"
            f"SOURCE CODE ({src_path}):\n{src_content}\n\n"
            f"CURRENT FAILING TEST OUTPUT:\n{baseline_output}\n\n"
            f"Provide a valid patch proposal modifying {src_path} to resolve the issue.\n\n"
            f"{PATCH_FORMAT_INSTRUCTIONS}"
        )

        req = ModelRequest(
            prompt=prompt,
            structured_output=True,
            response_format={"type": "json_object"},
        )

        t0 = time.perf_counter()
        try:
            resp = self._runtime.generate(self._model_config, req)
            lat_ms = (time.perf_counter() - t0) * 1000
            in_tok = resp.input_tokens or (len(prompt) // 4)
            out_tok = resp.output_tokens or (len(resp.text) // 4)
            cost = self._estimate_cost(in_tok, out_tok)
        except Exception as exc:
            lat_ms = (time.perf_counter() - t0) * 1000
            clean_err = sanitize_error_message(str(exc))
            cause: FailureCause = "timeout" if "time" in clean_err.lower() else "model_unavailable"
            return EvalTrialResult(
                task_id=task.task_id,
                category=task.category,
                trial_index=trial_index,
                config_name="model_single_shot",
                status="failed",
                failure_cause=cause,
                failure_evidence=clean_err,
                model_calls=1,
                input_tokens=0,
                output_tokens=0,
                latency_ms=lat_ms,
                cost_usd=0.0,
                diff="",
                retries_used=0,
            )

        # Parse & Validate
        try:
            patch = validator.validate_model_patch(
                raw=resp.text,
                workspace=ws,
                provider_name=self._model_config.provider_name,
                model_name=self._model_config.model_name,
            )
        except UnsafePatchPathError as exc:
            return EvalTrialResult(
                task_id=task.task_id,
                category=task.category,
                trial_index=trial_index,
                config_name="model_single_shot",
                status="failed",
                failure_cause="wrong_file",
                failure_evidence=str(exc),
                model_calls=1,
                input_tokens=in_tok,
                output_tokens=out_tok,
                latency_ms=lat_ms,
                cost_usd=cost,
                diff="",
                retries_used=0,
            )
        except InvalidPatchError as exc:
            err_msg = str(exc)
            cause = "wrong_file" if "non-existent" in err_msg.lower() else "malformed_patch"
            return EvalTrialResult(
                task_id=task.task_id,
                category=task.category,
                trial_index=trial_index,
                config_name="model_single_shot",
                status="failed",
                failure_cause=cause,
                failure_evidence=err_msg,
                model_calls=1,
                input_tokens=in_tok,
                output_tokens=out_tok,
                latency_ms=lat_ms,
                cost_usd=cost,
                diff="",
                retries_used=0,
            )

        # Check target file matches task
        if any(f.replace("\\", "/") != src_path for f in patch.affected_files):
            return EvalTrialResult(
                task_id=task.task_id,
                category=task.category,
                trial_index=trial_index,
                config_name="model_single_shot",
                status="failed",
                failure_cause="wrong_file",
                failure_evidence=f"Model modified unexpected files: {patch.affected_files}",
                model_calls=1,
                input_tokens=in_tok,
                output_tokens=out_tok,
                latency_ms=lat_ms,
                cost_usd=cost,
                diff=patch.unified_diff or "",
                retries_used=0,
            )

        # Apply patch operations
        for op in patch.operations:
            target = ws_path / op.path
            if op.operation_type == PatchOperationType.MODIFY_FILE and op.new_content:
                target.write_text(op.new_content, encoding="utf-8")
            elif op.operation_type == PatchOperationType.CREATE_FILE and op.new_content:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(op.new_content, encoding="utf-8")

        # Run tests
        code, test_out = self._run_baseline_test(ws_path)
        if code == 0:
            return EvalTrialResult(
                task_id=task.task_id,
                category=task.category,
                trial_index=trial_index,
                config_name="model_single_shot",
                status="passed",
                failure_cause=None,
                failure_evidence="",
                model_calls=1,
                input_tokens=in_tok,
                output_tokens=out_tok,
                latency_ms=lat_ms,
                cost_usd=cost,
                diff=patch.unified_diff or "",
                retries_used=0,
            )
        else:
            return EvalTrialResult(
                task_id=task.task_id,
                category=task.category,
                trial_index=trial_index,
                config_name="model_single_shot",
                status="failed",
                failure_cause="bad_fix",
                failure_evidence=test_out[:500],
                model_calls=1,
                input_tokens=in_tok,
                output_tokens=out_tok,
                latency_ms=lat_ms,
                cost_usd=cost,
                diff=patch.unified_diff or "",
                retries_used=0,
            )

    def _execute_orion_pipeline(
        self,
        task: EvalTask,
        trial_index: int,
        ws_path: Path,
        config_name: str,
        recovery_budget: int,
    ) -> EvalTrialResult:
        service = MissionAPIService(
            default_workspace_path=ws_path,
            data_dir=ws_path / ".orion_eval_data",
        )

        sub_req = TaskSubmissionRequest(
            task=task.instruction,
            workspace=str(ws_path),
            execution_mode="autonomous",
            parameters={"recovery_budget": recovery_budget},
        )
        sub_resp = service.submit_task(sub_req)
        mid = UUID(sub_resp.mission_id)

        # Run pipeline to completion
        service.run_pipeline(mid, auto_approve=True, background=False)
        rec = service.get_mission(mid)
        timeline = service.get_mission_timeline(mid) or []

        # Extract telemetry
        model_calls = [e for e in timeline if e.type == "MODEL_CALL"]
        unavail_events = [e for e in timeline if e.type == "MODEL_UNAVAILABLE"]
        recov_events = [e for e in timeline if e.type == "RECOVERY_ATTEMPT"]

        total_in_tok = 0
        total_out_tok = 0
        total_lat_ms = 0.0
        total_cost = 0.0
        for mc in model_calls:
            d = mc.metadata or {}
            total_in_tok += int(d.get("input_tokens", 0))
            total_out_tok += int(d.get("output_tokens", 0))
            total_lat_ms += float(d.get("latency_ms", 0.0))
            total_cost += float(d.get("cost_usd", 0.0))

        # Diff inspection
        diff = ""
        changes = service.get_task_changes(mid)
        if changes:
            diff = changes.unified_diff or ""

        # Test verification
        code = 1
        test_out = ""
        if rec is not None and rec.status in ("completed", "verified_success"):
            code, test_out = self._run_baseline_test(ws_path)
        is_passed = (
            rec is not None and rec.status in ("completed", "verified_success") and code == 0
        )

        if is_passed:
            return EvalTrialResult(
                task_id=task.task_id,
                category=task.category,
                trial_index=trial_index,
                config_name=config_name,
                status="passed",
                failure_cause=None,
                failure_evidence="",
                model_calls=len(model_calls),
                input_tokens=total_in_tok,
                output_tokens=total_out_tok,
                latency_ms=total_lat_ms,
                cost_usd=round(total_cost, 6),
                diff=diff,
                retries_used=len(recov_events),
            )

        # Classify failure cause
        evidence = (
            rec.summary if (rec and rec.summary) else "Pipeline did not achieve verified status."
        )
        if unavail_events:
            evidence = unavail_events[0].detail or evidence
        elif code != 0 and test_out:
            evidence = test_out[:500]

        cause = self.classify_failure(
            evidence,
            has_unavail=bool(unavail_events),
            model_calls=len(model_calls),
            test_exit_code=code,
        )

        return EvalTrialResult(
            task_id=task.task_id,
            category=task.category,
            trial_index=trial_index,
            config_name=config_name,
            status="failed",
            failure_cause=cause,
            failure_evidence=evidence,
            model_calls=len(model_calls),
            input_tokens=total_in_tok,
            output_tokens=total_out_tok,
            latency_ms=total_lat_ms,
            cost_usd=round(total_cost, 6),
            diff=diff,
            retries_used=len(recov_events),
        )
