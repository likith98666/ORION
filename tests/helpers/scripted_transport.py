"""Scripted model transport and service factory for offline testing."""

from __future__ import annotations

import json
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from orion.api.service import MissionAPIService
from orion.config.app_config import AppConfig
from orion.config.model_config import ModelConfig
from orion.models.providers.openai_compatible import TransportCallable


def create_canned_openai_response(
    content: str,
    prompt_tokens: int = 120,
    completion_tokens: int = 60,
    model: str = "gpt-4o",
    request_id: str = "chatcmpl-test-scripted",
) -> bytes:
    """Create a standard OpenAI chat completion JSON byte payload."""
    payload = {
        "id": request_id,
        "object": "chat.completion",
        "created": 1700000000,
        "model": model,
        "choices": [
            {
                "index": 0,
                "message": {
                    "role": "assistant",
                    "content": content,
                },
                "finish_reason": "stop",
            }
        ],
        "usage": {
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": prompt_tokens + completion_tokens,
        },
    }
    return json.dumps(payload).encode("utf-8")


class ScriptedTransport:
    """Configurable scripted HTTP transport that returns canned model responses."""

    def __init__(
        self,
        default_file: str = "src/calculator.py",
        modified_content: str = (
            "def add(a: int, b: int) -> int:\n    # updated\n    return a + b\n"
        ),
        on_failure_analysis: (
            Callable[[dict[str, Any]], tuple[int, bytes, Mapping[str, str]]] | str | None
        ) = None,
        on_fix_formulation: (
            Callable[[dict[str, Any]], tuple[int, bytes, Mapping[str, str]]] | str | None
        ) = None,
        on_patch_synthesis: (
            Callable[[dict[str, Any]], tuple[int, bytes, Mapping[str, str]]] | str | None
        ) = None,
        custom_responses: (
            Sequence[Callable[[dict[str, Any]], tuple[int, bytes, Mapping[str, str]]]] | None
        ) = None,
    ) -> None:
        self.default_file = default_file
        self.modified_content = modified_content
        self.on_failure_analysis = on_failure_analysis
        self.on_fix_formulation = on_fix_formulation
        self.on_patch_synthesis = on_patch_synthesis
        self.custom_responses = list(custom_responses) if custom_responses else []
        self.call_history: list[dict[str, Any]] = []

    def __call__(
        self, req: urllib.request.Request, timeout_seconds: float
    ) -> tuple[int, bytes, Mapping[str, str]]:
        req_data = req.data or b"{}"
        try:
            req_body = json.loads(req_data.decode("utf-8"))
        except Exception:
            req_body = {}

        self.call_history.append(req_body)

        if self.custom_responses:
            handler = self.custom_responses.pop(0)
            return handler(req_body)

        messages = req_body.get("messages", [])
        user_content = messages[-1].get("content", "") if messages else ""
        system_content = messages[0].get("content", "") if len(messages) > 1 else ""
        full_text = f"{system_content}\n{user_content}".upper()

        # 1. Patch synthesis stage
        if "OPERATION_TYPE" in full_text:
            if callable(self.on_patch_synthesis):
                return self.on_patch_synthesis(req_body)
            if isinstance(self.on_patch_synthesis, str):
                return 200, create_canned_openai_response(self.on_patch_synthesis), {}

            patch_json = json.dumps(
                {
                    "affected_files": [self.default_file],
                    "operations": [
                        {
                            "operation_type": "modify_file",
                            "path": self.default_file,
                            "new_content": self.modified_content,
                        }
                    ],
                    "rationale": "Applied approved fix implementation",
                    "validation_steps": ["pytest tests/test_calculator.py"],
                    "confidence": 0.95,
                }
            )
            return 200, create_canned_openai_response(patch_json), {}

        # 2. Fix formulation stage
        if "CHANGE_INTENT" in full_text:
            if callable(self.on_fix_formulation):
                return self.on_fix_formulation(req_body)
            if isinstance(self.on_fix_formulation, str):
                return 200, create_canned_openai_response(self.on_fix_formulation), {}

            fix_json = json.dumps(
                {
                    "change_intent": f"Fix implementation in {self.default_file}",
                    "affected_files": [self.default_file],
                    "modifications": ["Update function implementation"],
                    "rationale": "Ensure calculation and tests pass",
                    "expected_effect": "All verification tests succeed",
                    "validation_plan": ["pytest tests/test_calculator.py"],
                    "confidence": 0.95,
                }
            )
            return 200, create_canned_openai_response(fix_json), {}

        # 3. Diagnostic / Failure analysis stage (default)
        if callable(self.on_failure_analysis):
            return self.on_failure_analysis(req_body)
        if isinstance(self.on_failure_analysis, str):
            return 200, create_canned_openai_response(self.on_failure_analysis), {}

        diag_json = json.dumps(
            {
                "failure_class": "logic_error",
                "root_cause_hypothesis": f"Incorrect logic implementation in {self.default_file}",
                "observations": [
                    f"Target file {self.default_file} inspected",
                    "Tests indicate behavior mismatch",
                ],
                "affected_files": [self.default_file],
                "proposed_action": "Modify implementation to satisfy specifications",
                "confidence": 0.90,
            }
        )
        return 200, create_canned_openai_response(diag_json), {}


def make_scripted_model_service(
    default_workspace_path: Path | str | None = None,
    data_dir: Path | str | None = None,
    config: AppConfig | None = None,
    target_file: str = "src/calculator.py",
    modified_code: str = "def add(a: int, b: int) -> int:\n    # updated\n    return a + b\n",
    transport: TransportCallable | None = None,
    api_key: str = "test-secret-model-key-9999",
) -> MissionAPIService:
    """Create a MissionAPIService wired with an OpenAICompatibleProvider and scripted transport."""
    model_cfg = ModelConfig(
        provider_name="openai_compatible",
        model_name="gpt-4o",
        base_url="http://fake-model.local/v1",
        api_key=api_key,
        timeout_seconds=30.0,
        max_retries=3,
    )
    active_transport = transport or ScriptedTransport(
        default_file=target_file,
        modified_content=modified_code,
    )
    return MissionAPIService(
        default_workspace_path=default_workspace_path,
        config=config,
        data_dir=data_dir,
        model_config=model_cfg,
        model_transport=active_transport,
    )
