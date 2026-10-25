"""Unit tests for Stage 3 Part B: Real fix and patch generation with validation and retry."""

from __future__ import annotations

import json
import tempfile
from pathlib import Path
from uuid import uuid4

import pytest

from orion.config.model_config import ModelConfig
from orion.core.agents.models import Agent
from orion.core.agents.permission_policy import AgentPermissionPolicy
from orion.core.agents.permissions import AgentPermission
from orion.core.observability.context import TelemetryContext
from orion.core.recovery.recovery_coordinator import RecoveryCoordinator
from orion.core.recovery.recovery_engine import RecoveryEngine
from orion.core.security import ApprovalService
from orion.core.security.approval_repository_memory import InMemoryApprovalRepository
from orion.core.security.risk import ToolRiskLevel
from orion.core.swe.cognitive.contracts import FixProposal
from orion.core.swe.cognitive.errors import (
    InvalidPatchError,
    PatchSyntaxError,
    PatchSynthesisError,
    UnsafePatchPathError,
)
from orion.core.swe.cognitive.patch_approval import (
    refresh_patch_approval,
    request_patch_approval,
)
from orion.core.swe.cognitive.patch_config import PatchConfig
from orion.core.swe.cognitive.patch_contracts import (
    PatchOperationType,
)
from orion.core.swe.cognitive.patch_synthesizer import PatchSynthesizer
from orion.core.swe.cognitive.patch_validator import PatchValidator
from orion.core.swe.coordinator import SWEWorkflowCoordinator
from orion.core.swe.evidence import EvidenceLedger
from orion.core.swe.execution.applier import PatchApplicationAuthority
from orion.core.tools.definition import ToolDefinition
from orion.core.tools.executor import ToolExecutor
from orion.core.tools.input_schema import ToolInputField, ToolInputSchema, ToolInputType
from orion.core.tools.memory_registry import InMemoryToolRegistry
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


def _setup_test_workspace() -> tuple[tempfile.TemporaryDirectory[str], Workspace, Path]:
    tmp_dir = tempfile.TemporaryDirectory()
    root = Path(tmp_dir.name).resolve()
    src = root / "src"
    src.mkdir(parents=True, exist_ok=True)
    calc_file = src / "calc.py"
    calc_file.write_text(
        "def divide(a: int, b: int) -> float:\n    return a / b\n",
        encoding="utf-8",
    )
    ws = Workspace(repository_root=root)
    return tmp_dir, ws, calc_file


def _build_test_coordinator(workspace: Workspace) -> SWEWorkflowCoordinator:
    registry = InMemoryToolRegistry()
    registry.register(
        ToolDefinition(
            name="run_tests",
            description="Mock run_tests",
            permission=AgentPermission.CODE_EXECUTION,
            risk_level=ToolRiskLevel.MEDIUM,
            input_schema=ToolInputSchema(
                fields=(
                    ToolInputField(name="param", input_type=ToolInputType.STRING, required=False),
                )
            ),
            handler=lambda args: "ok",
        )
    )
    tool_executor = ToolExecutor(registry=registry)
    verif_service = VerificationService(repository=InMemoryVerificationRepository())
    verification_engine = VerificationEngine(verification_service=verif_service)
    recovery_engine = RecoveryEngine()
    recovery_coordinator = RecoveryCoordinator(recovery_engine=recovery_engine)
    telemetry = TelemetryContext(
        request_id=uuid4(),
        trace_id=uuid4(),
        task_id=uuid4(),
    )
    return SWEWorkflowCoordinator(
        workspace=workspace,
        tool_executor=tool_executor,
        verification_engine=verification_engine,
        recovery_coordinator=recovery_coordinator,
        telemetry_context=telemetry,
    )


def test_validator_search_replace_valid():
    """Verify SEARCH_REPLACE operation succeeds and validates Python syntax."""
    tmp_dir, ws, calc_file = _setup_test_workspace()
    try:
        validator = PatchValidator(config=PatchConfig())
        payload = {
            "rationale": "Add division by zero check",
            "confidence": 0.95,
            "affected_files": ["src/calc.py"],
            "validation_steps": ["pytest"],
            "operations": [
                {
                    "operation_type": "search_replace",
                    "file_path": "src/calc.py",
                    "search_block": "    return a / b\n",
                    "replace_block": (
                        "    if b == 0:\n        raise ValueError('div by 0')\n    return a / b\n"
                    ),
                }
            ],
        }
        validated = validator.validate_patch(payload, workspace=ws)
        assert len(validated.operations) == 1

        # Now apply using PatchApplicationAuthority
        approval_service = ApprovalService(repository=InMemoryApprovalRepository())
        ledger = EvidenceLedger()
        authority = PatchApplicationAuthority(
            workspace=ws, approval_service=approval_service, ledger=ledger
        )
        agent = Agent(
            id=uuid4(),
            name="engineer",
            description="Software engineer agent",
            capabilities=frozenset(),
            permission_policy=AgentPermissionPolicy.create(
                frozenset({AgentPermission.WRITE_FILES})
            ),
        )
        package = request_patch_approval(
            patch_proposal=validated,
            agent=agent,
            approval_service=approval_service,
        )
        approval_service.approve(request_id=package.request_id, approver="lead")
        approved_pkg = refresh_patch_approval(package, approval_service)
        result = authority.apply_patch(approved_pkg)
        assert result.is_applied
        updated_content = calc_file.read_text(encoding="utf-8")
        assert "raise ValueError('div by 0')" in updated_content
    finally:
        tmp_dir.cleanup()


def test_validator_search_replace_syntax_error_rejected():
    """Verify SEARCH_REPLACE that produces invalid Python syntax is rejected."""
    tmp_dir, ws, _ = _setup_test_workspace()
    try:
        validator = PatchValidator(config=PatchConfig())
        payload = {
            "rationale": "Add broken syntax check",
            "confidence": 0.95,
            "affected_files": ["src/calc.py"],
            "validation_steps": ["pytest"],
            "operations": [
                {
                    "operation_type": "search_replace",
                    "file_path": "src/calc.py",
                    "search_block": "    return a / b\n",
                    # syntax error: missing colon
                    "replace_block": "    if b == 0\n    return a / b\n",
                }
            ],
        }
        with pytest.raises(PatchSyntaxError):
            validator.validate_patch(payload, workspace=ws)
    finally:
        tmp_dir.cleanup()


def test_validator_secret_detection_rejected():
    """Verify secrets registered in validator are rejected in proposals."""
    tmp_dir, ws, _ = _setup_test_workspace()
    try:
        secret_key = "sk-live-super-secret-api-token-999"
        validator = PatchValidator(config=PatchConfig(), secrets=[secret_key])

        # Proposal attempting to leak the secret key
        payload = {
            "rationale": f"Using key {secret_key}",
            "confidence": 0.95,
            "affected_files": ["src/calc.py"],
            "validation_steps": ["pytest"],
            "operations": [
                {
                    "operation_type": "modify_file",
                    "file_path": "src/calc.py",
                    "new_content": "API_KEY = 'normal'\n",
                }
            ],
        }
        with pytest.raises(InvalidPatchError) as exc_info:
            validator.validate_patch(payload, workspace=ws)
        assert "prohibited secret or credential" in str(exc_info.value)
    finally:
        tmp_dir.cleanup()


def test_validator_unified_diff_parsing():
    """Verify validator correctly parses raw unified diffs into operations."""
    tmp_dir, ws, _ = _setup_test_workspace()
    try:
        validator = PatchValidator(config=PatchConfig())
        diff_text = (
            "--- a/src/calc.py\n"
            "+++ b/src/calc.py\n"
            "@@ -1,2 +1,4 @@\n"
            " def divide(a: int, b: int) -> float:\n"
            "+    if b == 0:\n"
            "+        return 0.0\n"
            "     return a / b\n"
        )
        validated = validator.validate_patch(diff_text, workspace=ws)
        assert len(validated.operations) == 1
        assert validated.operations[0].path == "src/calc.py"
        assert "return 0.0" in (validated.operations[0].new_content or "")
    finally:
        tmp_dir.cleanup()


def test_validator_path_traversal_rejected():
    """Verify path traversal outside workspace is strictly rejected."""
    tmp_dir, ws, _ = _setup_test_workspace()
    try:
        validator = PatchValidator(config=PatchConfig())
        payload = {
            "rationale": "Access outside file",
            "confidence": 0.95,
            "affected_files": ["../../etc/passwd"],
            "validation_steps": ["pytest"],
            "operations": [
                {
                    "operation_type": "modify_file",
                    "file_path": "../../etc/passwd",
                    "new_content": "root:x:0:0::/root:/bin/bash\n",
                }
            ],
        }
        with pytest.raises(UnsafePatchPathError):
            validator.validate_patch(payload, workspace=ws)
    finally:
        tmp_dir.cleanup()


def test_patch_synthesizer_bounded_retry_succeeds():
    """Verify PatchSynthesizer retries when model output is initially malformed."""
    tmp_dir, ws, _ = _setup_test_workspace()
    try:
        malformed_resp = create_canned_openai_response("I cannot provide JSON right now.")
        valid_patch_payload = {
            "rationale": "Safe division",
            "confidence": 0.95,
            "affected_files": ["src/calc.py"],
            "validation_steps": ["pytest"],
            "operations": [
                {
                    "file_path": "src/calc.py",
                    "operation_type": "search_replace",
                    "search_block": "    return a / b\n",
                    "replace_block": "    if b == 0:\n        return 0.0\n    return a / b\n",
                }
            ],
        }
        valid_resp = create_canned_openai_response(
            f"```json\n{json.dumps(valid_patch_payload)}\n```"
        )

        transport = ScriptedTransport(
            custom_responses=[
                lambda _: (200, malformed_resp, {}),
                lambda _: (200, valid_resp, {}),
            ]
        )
        cfg = ModelConfig(
            provider_name="openai_compatible",
            model_name="gpt-4o",
            api_key="sk-test-key",
            max_retries=2,
        )
        provider = OpenAICompatibleProvider(
            name=cfg.provider_name,
            base_url=cfg.base_url,
            api_key=cfg.api_key,
            model_name=cfg.model_name,
            timeout_seconds=cfg.timeout_seconds,
            max_retries=cfg.max_retries,
            transport=transport,
        )
        registry = ModelProviderRegistry()
        registry.register(provider)
        selector = ModelSelector(registry=registry)
        runtime = ModelRuntime(selector=selector)

        synthesizer = PatchSynthesizer(
            model_runtime=runtime,
            workspace=ws,
            model_config=cfg,
        )
        fix = FixProposal(
            change_intent="Fix div zero",
            affected_files=("src/calc.py",),
            proposed_modifications=("Check b == 0",),
            rationale="Div by zero prevention",
            expected_effect="Return 0.0 when b is 0",
        )
        proposal = synthesizer.synthesize_patch(fix)
        assert len(proposal.operations) == 1
        assert proposal.operations[0].operation_type == PatchOperationType.SEARCH_REPLACE
        # Verify 2 HTTP calls were made (1 retry)
        assert len(transport.call_history) == 2
    finally:
        tmp_dir.cleanup()


def test_patch_synthesizer_exhausted_retries_raises():
    """Verify PatchSynthesizer raises PatchSynthesisError when retries are exhausted."""
    tmp_dir, ws, _ = _setup_test_workspace()
    try:
        bad_resp = create_canned_openai_response("Still not valid JSON.")
        transport = ScriptedTransport(
            custom_responses=[
                lambda _: (200, bad_resp, {}),
                lambda _: (200, bad_resp, {}),
                lambda _: (200, bad_resp, {}),
            ]
        )
        cfg = ModelConfig(
            provider_name="openai_compatible",
            model_name="gpt-4o",
            api_key="sk-test-key",
            max_retries=2,
        )
        provider = OpenAICompatibleProvider(
            name=cfg.provider_name,
            base_url=cfg.base_url,
            api_key=cfg.api_key,
            model_name=cfg.model_name,
            timeout_seconds=cfg.timeout_seconds,
            max_retries=cfg.max_retries,
            transport=transport,
        )
        registry = ModelProviderRegistry()
        registry.register(provider)
        selector = ModelSelector(registry=registry)
        runtime = ModelRuntime(selector=selector)

        synthesizer = PatchSynthesizer(
            model_runtime=runtime,
            workspace=ws,
            model_config=cfg,
        )
        fix = FixProposal(
            change_intent="Fix div zero",
            affected_files=("src/calc.py",),
            proposed_modifications=("Check b == 0",),
            rationale="Div by zero prevention",
            expected_effect="Return 0.0 when b is 0",
        )
        with pytest.raises(PatchSynthesisError):
            synthesizer.synthesize_patch(fix)
    finally:
        tmp_dir.cleanup()


def test_coordinator_gather_context_never_defaults_to_main_py():
    """Verify coordinator fix formulation context never defaults to src/main.py."""
    tmp_dir, ws, _ = _setup_test_workspace()
    try:
        coordinator = _build_test_coordinator(workspace=ws)
        files, test_output, repo_index = coordinator._gather_fix_formulation_context(
            objective="Fix issue in src/calc.py",
            diagnosis=None,
            provided_files=(),
        )
        assert "src/calc.py" in [f[0] for f in files]
        assert "src/main.py" not in [f[0] for f in files]
        assert "src/calc.py" in repo_index

        files2, _, _ = coordinator._gather_fix_formulation_context(
            objective="Empty task with no file hints",
            diagnosis=None,
            provided_files=(),
        )
        assert any(f[0] == "src/calc.py" for f in files2)
        assert not any(f[0] == "src/main.py" for f in files2)
    finally:
        tmp_dir.cleanup()
