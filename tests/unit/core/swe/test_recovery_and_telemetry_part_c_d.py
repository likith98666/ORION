"""Unit tests for Stage 3 Part C & Part D: Recovery feedback loop and model telemetry."""

from __future__ import annotations

import json
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from orion.config.model_config import ModelConfig
from orion.core.agents.capabilities import AgentCapability
from orion.core.agents.models import Agent
from orion.core.agents.permission_policy import AgentPermissionPolicy
from orion.core.agents.permissions import AgentPermission
from orion.core.observability.tracer import DistributedTracer
from orion.core.recovery.recovery_coordinator import RecoveryCoordinator
from orion.core.recovery.recovery_engine import RecoveryEngine
from orion.core.security import ApprovalService
from orion.core.security.approval_repository_memory import InMemoryApprovalRepository
from orion.core.swe.cognitive.service import SWECognitiveService
from orion.core.swe.execution.applier import PatchApplicationAuthority
from orion.core.swe.execution.contracts import ControlledTestResult
from orion.core.swe.recovery.coordinator import SWERecoveryCoordinator
from orion.core.swe.recovery.strategies import RecoveryStrategy
from orion.core.verification.engine import VerificationEngine
from orion.core.verification.repository_memory import InMemoryVerificationRepository
from orion.core.verification.service import VerificationService
from orion.core.workspace.models import Workspace
from orion.models.providers.openai_compatible import OpenAICompatibleProvider
from orion.models.providers.registry import ModelProviderRegistry
from orion.models.runtime.runtime import ModelRuntime
from orion.models.selection.selector import ModelSelector
from tests.helpers.scripted_transport import (
    ScriptedTransport,
    create_canned_openai_response,
)


def _setup_runtime_and_workspace(
    transport: ScriptedTransport,
) -> tuple[tempfile.TemporaryDirectory[str], Workspace, ModelRuntime, ModelConfig]:
    tmp_dir = tempfile.TemporaryDirectory()
    repo_path = Path(tmp_dir.name).resolve()
    src_dir = repo_path / "src"
    src_dir.mkdir(parents=True, exist_ok=True)
    calc_file = src_dir / "calculator.py"
    calc_file.write_text("def add(a: int, b: int) -> int:\n    return a - b\n", encoding="utf-8")

    ws = Workspace(repository_root=repo_path, task_id=uuid4(), execution_id=uuid4())

    model_config = ModelConfig(
        provider_name="openai_compatible",
        model_name="gpt-4o",
        base_url="https://api.openai.com/v1",
        api_key="sk-test-secret-key-12345",
        timeout_seconds=5.0,
        max_retries=1,
    )

    provider = OpenAICompatibleProvider(
        name="openai_compatible",
        model_name="gpt-4o",
        api_key=model_config.api_key,
        base_url=model_config.base_url,
        transport=transport,
    )
    registry = ModelProviderRegistry()
    registry.register(provider)
    selector = ModelSelector(registry=registry)
    runtime = ModelRuntime(selector=selector)
    return tmp_dir, ws, runtime, model_config


def test_model_telemetry_recording_and_event_callback() -> None:
    """Verify spans and on_model_call callback receive tokens, cost, latency without prompt."""
    called_events: list[dict[str, Any]] = []

    def on_model_call(event: dict[str, Any]) -> None:
        called_events.append(event)

    tracer = DistributedTracer()

    fix_json = json.dumps(
        {
            "target_files": ["src/calculator.py"],
            "change_intent": "Fix arithmetic in calculator",
            "search_replace_blocks": [
                {
                    "file": "src/calculator.py",
                    "search": "return a - b",
                    "replace": "return a + b",
                }
            ],
            "confidence": 0.95,
        }
    )

    transport = ScriptedTransport(
        on_fix_formulation=lambda req: (
            200,
            create_canned_openai_response(
                content=fix_json, prompt_tokens=200, completion_tokens=100
            ),
            {"content-type": "application/json"},
        )
    )

    tmp_dir, ws, runtime, model_config = _setup_runtime_and_workspace(transport)
    try:
        service = SWECognitiveService(
            model_runtime=runtime,
            model_config=model_config,
            workspace=ws,
            tracer=tracer,
            on_model_call=on_model_call,
        )

        mid = uuid4()
        proposal = service.formulate_fix(
            task_objective="Fix add function in calculator",
            diagnosis="Subtraction used instead of addition",
            task_id=uuid4(),
            execution_id=mid,
            fallback_on_error=False,
        )

        assert proposal is not None
        assert "src/calculator.py" in proposal.affected_files

        # 1. Telemetry spans recorded
        spans = tracer.get_mission_spans(mid)
        assert len(spans) == 1
        span = spans[0]
        assert span.name == "cognitive_formulate_fix"
        assert span.attributes["component"] == "cognitive_service"
        assert span.attributes["input_tokens"] == 200
        assert span.attributes["output_tokens"] == 100
        assert span.attributes["cost_usd"] > 0.0
        assert span.attributes["latency_ms"] >= 0.0
        assert span.attributes["mission_id"] == str(mid)

        # 2. Callback received event without prompt content
        assert len(called_events) == 1
        ev = called_events[0]
        assert ev["stage"] == "formulate_fix"
        assert ev["input_tokens"] == 200
        assert ev["output_tokens"] == 100
        assert ev["cost_usd"] > 0.0
        assert ev["mission_id"] == str(mid)
        # Ensure no prompt or response content is present
        assert "prompt" not in ev
        assert "text" not in ev
        assert "content" not in ev
        assert "Fix arithmetic" not in str(ev)
    finally:
        tmp_dir.cleanup()


def test_cost_metrics_aggregation_from_tracer() -> None:
    """Verify SystemOptimizer / cost endpoint calculates tokens and cost from cognitive spans."""
    from orion.core.observability.optimizer import SystemOptimizer

    tracer = DistributedTracer()
    optimizer = SystemOptimizer(tracer=tracer)

    mid = uuid4()
    with tracer.start_as_current_span(
        name="cognitive_formulate_fix",
        attributes={
            "component": "cognitive_service",
            "input_tokens": 500,
            "output_tokens": 200,
            "cost_usd": 0.00325,
            "mission_id": str(mid),
        },
    ):
        pass

    with tracer.start_as_current_span(
        name="cognitive_patch_synthesis",
        attributes={
            "component": "cognitive_service",
            "input_tokens": 800,
            "output_tokens": 300,
            "cost_usd": 0.00500,
            "mission_id": str(mid),
        },
    ):
        pass

    metrics = optimizer.calculate_cost_metrics(mission_id=mid)
    assert metrics["total_input_tokens"] == 1300
    assert metrics["total_output_tokens"] == 500
    assert metrics["total_tokens"] == 1800
    assert metrics["total_cost_usd"] == 0.00825
    assert "cognitive_service" in metrics["by_component"]
    comp = metrics["by_component"]["cognitive_service"]
    assert comp["calls"] == 2
    assert comp["total_tokens"] == 1800


def test_recovery_coordinator_passes_failure_output_and_history() -> None:
    """Verify SWERecoveryCoordinator feeds failure output and attempt history to model."""
    recorded_prompts: list[str] = []

    def mock_fix_transport(req_dict: dict[str, Any]) -> tuple[int, bytes, dict[str, str]]:
        messages = req_dict.get("messages", [])
        prompt_str = "\n".join(m.get("content", "") for m in messages)
        recorded_prompts.append(prompt_str)
        fix_json = json.dumps(
            {
                "target_files": ["src/calculator.py"],
                "change_intent": "Fix arithmetic error based on test failure feedback",
                "search_replace_blocks": [
                    {
                        "file": "src/calculator.py",
                        "search": "return a - b",
                        "replace": "return a + b",
                    }
                ],
                "confidence": 0.95,
            }
        )
        return (
            200,
            create_canned_openai_response(content=fix_json),
            {"content-type": "application/json"},
        )

    transport = ScriptedTransport(
        on_fix_formulation=mock_fix_transport,
        on_patch_synthesis=lambda req: (
            200,
            create_canned_openai_response(
                json.dumps(
                    {
                        "file": "src/calculator.py",
                        "operation": "modify",
                        "confidence": 0.95,
                        "search_replace_blocks": [
                            {
                                "search": "return a - b",
                                "replace": "return a + b",
                            }
                        ],
                    }
                )
            ),
            {"content-type": "application/json"},
        ),
    )

    tmp_dir, ws, runtime, model_config = _setup_runtime_and_workspace(transport)
    try:
        app_repo = InMemoryApprovalRepository()
        app_svc = ApprovalService(repository=app_repo)
        applier = PatchApplicationAuthority(workspace=ws, approval_service=app_svc)

        from orion.core.swe.execution.runner import ControlledExecutionAuthority
        from orion.core.swe.execution.verifier import PatchVerificationAuthority

        runner = ControlledExecutionAuthority(workspace=ws)
        verif_svc = VerificationService(repository=InMemoryVerificationRepository())
        verif_eng = VerificationEngine(verification_service=verif_svc)
        rec_coord = RecoveryCoordinator(recovery_engine=RecoveryEngine())
        verifier = PatchVerificationAuthority(
            verification_engine=verif_eng,
            recovery_coordinator=rec_coord,
        )

        cognitive = SWECognitiveService(
            model_runtime=runtime,
            model_config=model_config,
            workspace=ws,
        )

        swe_rec = SWERecoveryCoordinator(
            workspace=ws,
            patch_applier=applier,
            execution_runner=runner,
            verification_authority=verifier,
            recovery_manager=applier.recovery_manager,
            approval_service=app_svc,
            cognitive_service=cognitive,
        )

        agent = Agent.create(
            name="test_swe_agent",
            description="Testing recovery",
            capabilities=frozenset({AgentCapability.CODE_MODIFICATION}),
            permission_policy=AgentPermissionPolicy.create(frozenset(AgentPermission)),
        )

        simulated_failure = ControlledTestResult(
            execution_id=uuid4(),
            target="tests/test_calculator.py",
            exit_code=1,
            status="failed",
            stdout="collected 1 item\nFAILED test_calculator.py::test_add",
            stderr="AssertionError: 2 != 4\nassert -2 == 4",
            duration_seconds=0.45,
            started_at=datetime.now(UTC),
            completed_at=datetime.now(UTC),
        )

        attempts_recorded: list[tuple[Any, int]] = []

        def on_attempt(att: Any, num: int) -> None:
            attempts_recorded.append((att, num))

        # Run recovery with candidate strategy REGENERATE_PATCH
        report = swe_rec.recover(
            failure=simulated_failure,
            agent=agent,
            candidate_strategy=RecoveryStrategy.REGENERATE_PATCH,
            on_attempt=on_attempt,
        )

        assert report is not None
        assert len(attempts_recorded) >= 1
        att, num = attempts_recorded[0]
        assert num == 1
        assert att.strategy == RecoveryStrategy.REGENERATE_PATCH

        # Verify that recorded model prompt received the simulated test failure details
        assert len(recorded_prompts) >= 1
        prompt = recorded_prompts[0]
        assert "AssertionError: 2 != 4" in prompt or "FAILED test_calculator.py" in prompt
    finally:
        tmp_dir.cleanup()


def test_mission_api_service_model_calls_and_cost_metrics() -> None:
    """Verify MissionAPIService emits MODEL_CALL events and accumulates cost metrics."""
    from orion.api.dto import TaskSubmissionRequest
    from tests.helpers.scripted_transport import make_scripted_model_service

    tmp_dir = tempfile.TemporaryDirectory()
    repo_path = Path(tmp_dir.name).resolve()
    src_dir = repo_path / "src"
    src_dir.mkdir(parents=True, exist_ok=True)
    calc_file = src_dir / "calculator.py"
    calc_file.write_text("def add(a: int, b: int) -> int:\n    return a - b\n", encoding="utf-8")

    tests_dir = repo_path / "tests"
    tests_dir.mkdir(parents=True, exist_ok=True)
    test_file = tests_dir / "test_calc.py"
    test_file.write_text(
        "from src.calculator import add\n\n\ndef test_add():\n    assert add(2, 2) == 4\n",
        encoding="utf-8",
    )

    transport = ScriptedTransport(
        default_file="src/calculator.py",
        modified_content="def add(a: int, b: int) -> int:\n    return a + b\n",
    )
    service = make_scripted_model_service(
        default_workspace_path=repo_path,
        transport=transport,
    )
    try:
        sub = TaskSubmissionRequest(
            task="Fix addition bug in calculator",
            workspace=str(repo_path),
            execution_mode="autonomous",
        )
        resp = service.submit_task(sub)
        mid = UUID(resp.mission_id)

        # Execute pipeline synchronously
        service.run_pipeline(mid, auto_approve=True, background=False)

        # Retrieve mission timeline
        timeline = service.get_mission_timeline(mid) or []
        timeline_events = [ev for ev in timeline if ev.type == "MODEL_CALL"]
        assert len(timeline_events) >= 1
        for ev in timeline_events:
            assert ev.type == "MODEL_CALL"
            # Verify no prompt content
            assert "prompt" not in ev.detail
            assert "messages" not in ev.detail

        # Check cost metrics
        cost_metrics = service.get_cost_metrics(mission_id=mid)
        assert cost_metrics["total_tokens"] > 0
        assert cost_metrics["total_cost_usd"] > 0.0
        assert "cognitive_service" in cost_metrics["by_component"]
    finally:
        tmp_dir.cleanup()
