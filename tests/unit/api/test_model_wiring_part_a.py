"""Unit tests for Stage 3 Part A: Wiring real model into the mission path."""

from __future__ import annotations

import json
import tempfile
from pathlib import Path
from uuid import UUID

from orion.api.dto import TaskSubmissionRequest
from orion.api.service import MissionAPIService
from orion.config.model_config import ModelConfig
from orion.core.swe.stages import SWETaskStage
from tests.helpers.scripted_transport import (
    ScriptedTransport,
    create_canned_openai_response,
    make_scripted_model_service,
)


def _setup_repo(root: Path) -> tuple[Path, Path]:
    src = root / "src"
    src.mkdir(parents=True, exist_ok=True)
    f = src / "calc.py"
    f.write_text("def mul(a: int, b: int) -> int:\n    return a * b\n", encoding="utf-8")
    tests = root / "tests"
    tests.mkdir(parents=True, exist_ok=True)
    t = tests / "test_calc.py"
    t.write_text(
        "from src.calc import mul\ndef test_mul():\n    assert mul(2, 3) == 6\n",
        encoding="utf-8",
    )
    return f, t


def test_model_config_from_env_defaults():
    """Verify default config has provider 'mock' and tests never touch network."""
    cfg = ModelConfig.from_env({})
    assert cfg.provider_name == "mock"
    assert cfg.api_key is None
    assert cfg.timeout_seconds == 30.0
    assert cfg.max_retries == 3
    assert cfg.model_name == "gpt-4o"
    assert cfg.base_url == "https://api.openai.com/v1"


def test_model_config_from_env_custom():
    """Verify custom env vars are correctly parsed into ModelConfig."""
    custom_env = {
        "ORION_MODEL_PROVIDER": "openai_compatible",
        "ORION_MODEL_BASE_URL": "http://127.0.0.1:11434/v1",
        "ORION_MODEL_NAME": "qwen2.5-coder:7b",
        "ORION_MODEL_API_KEY": "sk-secret-test-key",
        "ORION_MODEL_TIMEOUT_SECONDS": "45.0",
        "ORION_MODEL_MAX_RETRIES": "5",
    }
    cfg = ModelConfig.from_env(custom_env)
    assert cfg.provider_name == "openai_compatible"
    assert cfg.base_url == "http://127.0.0.1:11434/v1"
    assert cfg.model_name == "qwen2.5-coder:7b"
    assert cfg.api_key == "sk-secret-test-key"
    assert cfg.timeout_seconds == 45.0
    assert cfg.max_retries == 5
    assert "sk-secret-test-key" not in repr(cfg)
    assert "[REDACTED]" in repr(cfg)


def test_service_startup_wiring():
    """Verify ModelRuntime and SWECognitiveService are built at startup when provider != mock."""
    # When provider is mock
    svc_mock = MissionAPIService(model_config=ModelConfig(provider_name="mock"))
    assert svc_mock.model_runtime is None
    assert svc_mock.cognitive_service is None

    # When provider is openai_compatible
    svc_real = make_scripted_model_service(api_key="secret-key-1234")
    assert svc_real.model_runtime is not None
    assert svc_real.cognitive_service is not None

    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        _setup_repo(root)
        sub = TaskSubmissionRequest(task="Test task", workspace=str(root))
        resp = svc_real.submit_task(sub)
        rec = svc_real._missions[UUID(resp.mission_id)]
        assert rec.coordinator.cognitive_service is not None
        assert rec.coordinator.cognitive_service.workspace.repository_root == root.resolve()


def test_mock_provider_fails_with_model_unavailable_event():
    """When provider is mock, mission must emit MODEL_UNAVAILABLE and fail cleanly."""
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        _setup_repo(root)
        svc = MissionAPIService(model_config=ModelConfig(provider_name="mock"))

        sub = TaskSubmissionRequest(
            task="Task requiring real fix",
            workspace=str(root),
            execution_mode="controlled",
        )
        resp = svc.submit_task(sub)
        m_id = UUID(resp.mission_id)

        # Run pipeline synchronously
        svc._execute_pipeline(m_id, auto_approve=True)

        rec = svc._missions[m_id]
        assert rec.lifecycle_state == "FAILED"
        assert rec.status == "failed"
        assert "model unavailable" in (rec.last_error or "").lower()

        event_types = [e.event for e in rec.timeline]
        assert "MODEL_UNAVAILABLE" in event_types
        assert "TASK_TERMINATED" in event_types

        # Verify Stage 3 did NOT complete
        assert SWETaskStage.FORMULATE_FIX not in rec.coordinator.completed_stages
        assert SWETaskStage.IMPLEMENT_CHANGE not in rec.coordinator.completed_stages


def test_unreachable_model_fails_cleanly_with_model_unavailable():
    """When model provider fails or is unreachable, emit MODEL_UNAVAILABLE with redacted error."""
    secret_key = "super-secret-model-token"

    def broken_transport(req, timeout):
        raise ConnectionRefusedError(f"Connection refused to server with {secret_key}")

    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        _setup_repo(root)
        svc = make_scripted_model_service(
            target_file="src/calc.py",
            transport=broken_transport,
            api_key=secret_key,
        )

        sub = TaskSubmissionRequest(
            task="Task on broken model endpoint",
            workspace=str(root),
            execution_mode="controlled",
        )
        resp = svc.submit_task(sub)
        m_id = UUID(resp.mission_id)

        svc._execute_pipeline(m_id, auto_approve=True)

        rec = svc._missions[m_id]
        assert rec.lifecycle_state == "FAILED"
        assert rec.status == "failed"

        # Check secret is redacted in last_error and timeline
        assert secret_key not in (rec.last_error or "")
        for event in rec.timeline:
            assert secret_key not in event.detail
            assert secret_key not in str(event.metadata)

        event_types = [e.event for e in rec.timeline]
        assert "MODEL_UNAVAILABLE" in event_types
        assert "TASK_TERMINATED" in event_types


def test_empty_patch_is_never_applied_or_reported_as_progress():
    """An empty patch from the model must fail the mission and never be applied."""

    def empty_patch_transport(req):
        # Return empty patch proposal
        empty_patch = json.dumps(
            {
                "affected_files": ["src/calc.py"],
                "operations": [],
                "rationale": "No changes made",
                "validation_steps": [],
                "confidence": 0.0,
            }
        )
        return 200, create_canned_openai_response(empty_patch), {}

    transport = ScriptedTransport(
        default_file="src/calc.py",
        on_patch_synthesis=empty_patch_transport,
    )

    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        file_path, _ = _setup_repo(root)
        original_content = file_path.read_text(encoding="utf-8")

        svc = make_scripted_model_service(
            target_file="src/calc.py",
            transport=transport,
        )

        sub = TaskSubmissionRequest(
            task="Task resulting in empty patch",
            workspace=str(root),
            execution_mode="controlled",
        )
        resp = svc.submit_task(sub)
        m_id = UUID(resp.mission_id)

        svc._execute_pipeline(m_id, auto_approve=True)

        rec = svc._missions[m_id]
        assert rec.lifecycle_state == "FAILED"
        assert rec.status == "failed"
        assert (
            "empty patch" in (rec.last_error or "").lower()
            or "operations" in (rec.last_error or "").lower()
        )

        # File on disk must NOT have changed
        assert file_path.read_text(encoding="utf-8") == original_content

        # PATCH_APPLIED must NOT have been emitted
        event_types = [e.event for e in rec.timeline]
        assert "PATCH_APPLIED" not in event_types
        assert "MODEL_UNAVAILABLE" in event_types
        assert "TASK_TERMINATED" in event_types
