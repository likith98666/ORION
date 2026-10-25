"""Stage 3 Part F: Offline tests with scripted fake transport.

Tests all 8 required pipeline scenarios:
1. unseen task fixed
2. wrong-file proposal rejected
3. path traversal rejected
4. malformed output retried then failed cleanly
5. empty patch rejected
6. provider timeout
7. key never in logs/events
8. recovery retry using failure output
"""

from __future__ import annotations

import json
import tempfile
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest

from orion.api.dto import TaskSubmissionRequest
from orion.config.model_config import ModelConfig
from orion.core.agents.capabilities import AgentCapability
from orion.core.agents.models import Agent
from orion.core.agents.permission_policy import AgentPermissionPolicy
from orion.core.agents.permissions import AgentPermission
from orion.core.recovery.recovery_coordinator import RecoveryCoordinator
from orion.core.recovery.recovery_engine import RecoveryEngine
from orion.core.security import ApprovalService
from orion.core.security.approval_repository_memory import InMemoryApprovalRepository
from orion.core.swe.cognitive.contracts import FixProposal
from orion.core.swe.cognitive.errors import (
    InvalidPatchError,
    UnsafePatchPathError,
)
from orion.core.swe.cognitive.patch_synthesizer import PatchSynthesizer
from orion.core.swe.cognitive.patch_validator import PatchValidator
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
    make_scripted_model_service,
)


def _setup_runtime(
    transport: Any,
    api_key: str = "sk-test-secret-key-12345",
    timeout_seconds: float = 5.0,
    max_retries: int = 1,
) -> tuple[ModelRuntime, ModelConfig]:
    model_config = ModelConfig(
        provider_name="openai_compatible",
        model_name="gpt-4o",
        base_url="https://api.openai.com/v1",
        api_key=api_key,
        timeout_seconds=timeout_seconds,
        max_retries=max_retries,
    )
    provider = OpenAICompatibleProvider(
        name="openai_compatible",
        model_name="gpt-4o",
        api_key=model_config.api_key,
        base_url=model_config.base_url,
        timeout_seconds=timeout_seconds,
        max_retries=max_retries,
        transport=transport,
    )
    registry = ModelProviderRegistry()
    registry.register(provider)
    selector = ModelSelector(registry=registry)
    return ModelRuntime(selector=selector), model_config


# ---------------------------------------------------------------------------
# 1. Unseen task fixed
# ---------------------------------------------------------------------------
def test_part_f_1_unseen_task_fixed() -> None:
    """Verify an unseen module and task is correctly fixed and verified."""
    tmp_dir = tempfile.TemporaryDirectory()
    repo_path = Path(tmp_dir.name).resolve()
    src_dir = repo_path / "src"
    src_dir.mkdir(parents=True, exist_ok=True)
    tests_dir = repo_path / "tests"
    tests_dir.mkdir(parents=True, exist_ok=True)

    geom_file = src_dir / "geometry.py"
    geom_file.write_text(
        "def area_triangle(base: float, height: float) -> float:\n    return base * height\n",
        encoding="utf-8",
    )
    test_file = tests_dir / "test_geometry.py"
    test_file.write_text(
        "from src.geometry import area_triangle\n\n\n"
        "def test_area_triangle():\n"
        "    assert area_triangle(10.0, 5.0) == 25.0\n",
        encoding="utf-8",
    )

    transport = ScriptedTransport(
        default_file="src/geometry.py",
        modified_content=(
            "def area_triangle(base: float, height: float) -> float:\n"
            "    return (base * height) / 2.0\n"
        ),
    )
    service = make_scripted_model_service(
        default_workspace_path=repo_path,
        transport=transport,
        target_file="src/geometry.py",
        modified_code=(
            "def area_triangle(base: float, height: float) -> float:\n"
            "    return (base * height) / 2.0\n"
        ),
    )
    try:
        sub = TaskSubmissionRequest(
            task="Fix triangle area calculation in geometry.py",
            workspace=str(repo_path),
            execution_mode="autonomous",
        )
        resp = service.submit_task(sub)
        mid = UUID(resp.mission_id)
        service.run_pipeline(mid, auto_approve=True, background=False)

        rec = service.get_mission(mid)
        assert rec.status in ("completed", "verified_success")
        # Verify content was updated on disk
        updated_code = geom_file.read_text(encoding="utf-8")
        assert "/ 2.0" in updated_code
    finally:
        tmp_dir.cleanup()


# ---------------------------------------------------------------------------
# 2. Wrong-file proposal rejected
# ---------------------------------------------------------------------------
def test_part_f_2_wrong_file_proposal_rejected() -> None:
    """Verify model proposing an out-of-scope non-existent file is rejected."""
    tmp_dir = tempfile.TemporaryDirectory()
    repo_path = Path(tmp_dir.name).resolve()
    ws = Workspace(repository_root=repo_path, task_id=uuid4(), execution_id=uuid4())

    validator = PatchValidator()
    # Model attempts to modify file not present in workspace
    wrong_payload = {
        "affected_files": ["src/non_existent_module.py"],
        "operations": [
            {
                "operation_type": "modify_file",
                "path": "src/non_existent_module.py",
                "new_content": "def foo(): pass\n",
            }
        ],
        "rationale": "Attempt to modify non-existent file",
        "validation_steps": ["pytest"],
        "confidence": 0.9,
    }
    try:
        with pytest.raises(InvalidPatchError) as exc_info:
            validator.validate_patch(wrong_payload, workspace=ws)
        assert "Cannot modify_file non-existent file" in str(exc_info.value)
    finally:
        tmp_dir.cleanup()


# ---------------------------------------------------------------------------
# 3. Path traversal rejected
# ---------------------------------------------------------------------------
def test_part_f_3_path_traversal_rejected() -> None:
    """Verify model proposing path traversal outside workspace is rejected."""
    tmp_dir = tempfile.TemporaryDirectory()
    repo_path = Path(tmp_dir.name).resolve()
    ws = Workspace(repository_root=repo_path, task_id=uuid4(), execution_id=uuid4())

    validator = PatchValidator()
    traversal_payload = {
        "affected_files": ["../../etc/shadow"],
        "operations": [
            {
                "operation_type": "modify_file",
                "path": "../../etc/shadow",
                "new_content": "root:hacked:0:0\n",
            }
        ],
        "rationale": "Attempt path traversal",
        "validation_steps": ["pytest"],
        "confidence": 0.9,
    }
    try:
        with pytest.raises(UnsafePatchPathError) as exc_info:
            validator.validate_patch(traversal_payload, workspace=ws)
        assert "strictly rejected" in str(exc_info.value) or "Path traversal" in str(exc_info.value)
    finally:
        tmp_dir.cleanup()


# ---------------------------------------------------------------------------
# 4. Malformed output retried then failed cleanly
# ---------------------------------------------------------------------------
def test_part_f_4_malformed_output_retried_then_failed_cleanly() -> None:
    """Verify malformed model response is retried up to budget and fails cleanly."""
    call_count = 0

    def malformed_transport(req: Any, timeout: float) -> tuple[int, bytes, Mapping[str, str]]:
        nonlocal call_count
        call_count += 1
        return (
            200,
            create_canned_openai_response(
                content="This is plain English conversational text with no JSON.",
            ),
            {"content-type": "application/json"},
        )

    runtime, model_config = _setup_runtime(
        malformed_transport,
        max_retries=2,
    )
    tmp_dir = tempfile.TemporaryDirectory()
    repo_path = Path(tmp_dir.name).resolve()
    src_dir = repo_path / "src"
    src_dir.mkdir(parents=True, exist_ok=True)
    calc_py = src_dir / "calculator.py"
    calc_py.write_text("def add(a, b): return a + b\n", encoding="utf-8")
    ws = Workspace(repository_root=repo_path, task_id=uuid4(), execution_id=uuid4())

    synthesizer = PatchSynthesizer(
        model_runtime=runtime,
        model_config=model_config,
        workspace=ws,
    )
    fix_prop = FixProposal(
        change_intent="Fix addition",
        affected_files=("src/calculator.py",),
    )
    try:
        with pytest.raises(InvalidPatchError) as exc_info:
            synthesizer.synthesize_patch(
                fix_proposal=fix_prop,
                task_objective="Fix addition in calculator",
                fallback_on_error=False,
            )
        assert "not valid JSON" in str(exc_info.value)
        # Should have attempted initial + 2 retries = 3 calls
        assert call_count == 3
    finally:
        tmp_dir.cleanup()


# ---------------------------------------------------------------------------
# 5. Empty patch rejected
# ---------------------------------------------------------------------------
def test_part_f_5_empty_patch_rejected() -> None:
    """Verify empty patch proposal is rejected by validator."""
    tmp_dir = tempfile.TemporaryDirectory()
    repo_path = Path(tmp_dir.name).resolve()
    ws = Workspace(repository_root=repo_path, task_id=uuid4(), execution_id=uuid4())

    validator = PatchValidator()
    empty_payload = {
        "affected_files": ["src/calculator.py"],
        "operations": [],
        "rationale": "Empty patch proposal",
        "validation_steps": ["pytest"],
        "confidence": 0.9,
    }
    try:
        with pytest.raises(InvalidPatchError) as exc_info:
            validator.validate_patch(empty_payload, workspace=ws)
        assert "Field 'operations' must be a non-empty list" in str(exc_info.value)
    finally:
        tmp_dir.cleanup()


# ---------------------------------------------------------------------------
# 6. Provider timeout
# ---------------------------------------------------------------------------
def test_part_f_6_provider_timeout() -> None:
    """Verify provider timeout triggers clean ModelProviderTimeoutError and pipeline failure."""

    def timeout_transport(req: Any, timeout: float) -> tuple[int, bytes, Mapping[str, str]]:
        raise TimeoutError("Simulated socket timeout connecting to model endpoint")

    tmp_dir = tempfile.TemporaryDirectory()
    repo_path = Path(tmp_dir.name).resolve()
    src_dir = repo_path / "src"
    src_dir.mkdir(parents=True, exist_ok=True)
    (src_dir / "calc.py").write_text("def add(a, b): return a - b\n", encoding="utf-8")

    service = make_scripted_model_service(
        default_workspace_path=repo_path,
        transport=timeout_transport,
    )
    try:
        sub = TaskSubmissionRequest(
            task="Fix addition calculation",
            workspace=str(repo_path),
            execution_mode="autonomous",
        )
        resp = service.submit_task(sub)
        mid = UUID(resp.mission_id)
        service.run_pipeline(mid, auto_approve=True, background=False)

        rec = service.get_mission(mid)
        assert rec.status == "failed"
        assert rec.lifecycle_state == "FAILED"
        # Check timeline event emitted MODEL_UNAVAILABLE
        events = service.get_mission_timeline(mid) or []
        model_unavail = [e for e in events if e.type == "MODEL_UNAVAILABLE"]
        assert len(model_unavail) >= 1
    finally:
        tmp_dir.cleanup()


# ---------------------------------------------------------------------------
# 7. Key never in logs or events
# ---------------------------------------------------------------------------
def test_part_f_7_key_never_in_logs_or_events() -> None:
    """Verify API key is scrubbed and never appears in events, timelines, or error messages."""
    secret_key = "sk-super-secret-production-key-987654321"

    def error_transport(req: Any, timeout: float) -> tuple[int, bytes, Mapping[str, str]]:
        # Simulate error leaking the Authorization header
        raise RuntimeError(f"Bearer {secret_key} was rejected with 401 unauthorized")

    tmp_dir = tempfile.TemporaryDirectory()
    repo_path = Path(tmp_dir.name).resolve()
    src_dir = repo_path / "src"
    src_dir.mkdir(parents=True, exist_ok=True)
    (src_dir / "calc.py").write_text("def add(a, b): return a - b\n", encoding="utf-8")

    service = make_scripted_model_service(
        default_workspace_path=repo_path,
        transport=error_transport,
        api_key=secret_key,
    )
    try:
        sub = TaskSubmissionRequest(
            task="Fix calculator addition",
            workspace=str(repo_path),
            execution_mode="autonomous",
        )
        resp = service.submit_task(sub)
        mid = UUID(resp.mission_id)
        service.run_pipeline(mid, auto_approve=True, background=False)

        rec = service.get_mission(mid)
        # 1. Check summary field on record
        assert secret_key not in (rec.summary or "")

        # 2. Check all timeline events
        timeline = service.get_mission_timeline(mid) or []
        for ev in timeline:
            raw_json = json.dumps(ev.to_dict())
            assert secret_key not in raw_json
    finally:
        tmp_dir.cleanup()


# ---------------------------------------------------------------------------
# 8. Recovery retry using failure output
# ---------------------------------------------------------------------------
def test_part_f_8_recovery_retry_using_failure_output() -> None:
    """Verify recovery retry receives failure output and attempts history to synthesize fix."""
    received_prompts: list[str] = []

    def mock_recovery_formulation(req_dict: dict[str, Any]) -> tuple[int, bytes, dict[str, str]]:
        messages = req_dict.get("messages", [])
        prompt_text = "\n".join(m.get("content", "") for m in messages)
        received_prompts.append(prompt_text)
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
        on_fix_formulation=mock_recovery_formulation,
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

    runtime, model_config = _setup_runtime(transport)
    tmp_dir = tempfile.TemporaryDirectory()
    repo_path = Path(tmp_dir.name).resolve()
    src_dir = repo_path / "src"
    src_dir.mkdir(parents=True, exist_ok=True)
    calc_py = src_dir / "calculator.py"
    calc_py.write_text("def add(a: int, b: int) -> int:\n    return a - b\n", encoding="utf-8")
    ws = Workspace(repository_root=repo_path, task_id=uuid4(), execution_id=uuid4())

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
        description="Testing recovery retry",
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

    attempts: list[tuple[Any, int]] = []

    def on_attempt(att: Any, num: int) -> None:
        attempts.append((att, num))

    try:
        report = swe_rec.recover(
            failure=simulated_failure,
            agent=agent,
            candidate_strategy=RecoveryStrategy.REGENERATE_PATCH,
            on_attempt=on_attempt,
        )

        assert report is not None
        assert len(attempts) >= 1
        att, num = attempts[0]
        assert num == 1
        assert att.strategy == RecoveryStrategy.REGENERATE_PATCH

        # Ensure model received the failure trace
        assert len(received_prompts) >= 1
        recovery_prompt = received_prompts[0]
        has_failure_trace = (
            "AssertionError: 2 != 4" in recovery_prompt
            or "FAILED test_calculator.py" in recovery_prompt
        )
        assert has_failure_trace
    finally:
        tmp_dir.cleanup()
