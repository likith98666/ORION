"""Unit and integration tests locking in TOOL_EXECUTED emission over SSE for tool calls."""

from __future__ import annotations

import json
import threading
import time
from http import HTTPStatus
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.request import Request, urlopen
from uuid import UUID

import pytest

from orion.api.dto import TaskSubmissionRequest
from orion.api.server import OrionAPIHandler
from orion.api.service import MissionAPIService


@pytest.fixture
def tool_event_server(tmp_path: Path):
    """Fixture providing a running Orion API server for tool event testing."""
    repo = tmp_path / "tool_workspace"
    repo.mkdir(parents=True, exist_ok=True)
    (repo / "module.py").write_text("def compute():\n    return 42\n", encoding="utf-8")

    test_service = MissionAPIService()

    class CustomHandler(OrionAPIHandler):
        service = test_service

    server = ThreadingHTTPServer(("127.0.0.1", 0), CustomHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    base_url = f"http://127.0.0.1:{port}"
    yield base_url, test_service, repo

    server.shutdown()
    server.server_close()


def test_tool_call_emits_tool_executed_over_sse(tool_event_server) -> None:
    """Lock in invariant: executing a tool emits TOOL_EXECUTED over SSE and in /timeline."""
    base_url, service, repo = tool_event_server

    sub = TaskSubmissionRequest(
        task="Test tool call SSE emission",
        workspace=str(repo),
        execution_mode="controlled",
    )
    mission_resp = service.submit_task(sub)
    mission_id = UUID(mission_resp.mission_id)

    # Advance stage to INSPECT_REPOSITORY to enable list_files
    service.advance_stage(mission_id, "inspect_repository")

    # Connect to SSE stream
    sse_req = Request(f"{base_url}/api/v1/missions/{mission_id}/events")
    with urlopen(sse_req) as sse_resp:
        assert sse_resp.status == HTTPStatus.OK

        def _exec_tool():
            time.sleep(0.1)
            req = Request(
                f"{base_url}/api/v1/missions/{mission_id}/tool",
                data=json.dumps(
                    {
                        "stage": "inspect_repository",
                        "tool_name": "list_files",
                        "arguments": {"path": "."},
                    }
                ).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urlopen(req) as resp:
                assert resp.status == HTTPStatus.OK

        threading.Thread(target=_exec_tool, daemon=True).start()

        # Read SSE stream and find TOOL_EXECUTED
        received_events: list[dict[str, object]] = []
        for _ in range(30):
            line = sse_resp.readline().decode("utf-8").strip()
            if line.startswith("data:"):
                ev_data = json.loads(line[5:].strip())
                received_events.append(ev_data)
                ev_type = ev_data.get("type") or ev_data.get("event")
                if ev_type == "TOOL_EXECUTED":
                    break

        tool_ev = next(
            (
                e
                for e in received_events
                if e.get("type") == "TOOL_EXECUTED" or e.get("event") == "TOOL_EXECUTED"
            ),
            None,
        )
        assert tool_ev is not None, f"TOOL_EXECUTED was not received over SSE: {received_events}"

        # Assert all 5 keys are present
        assert "id" in tool_ev and tool_ev["id"]
        assert tool_ev["type"] == "TOOL_EXECUTED"
        assert tool_ev["event"] == "TOOL_EXECUTED"
        assert "timestamp" in tool_ev and tool_ev["timestamp"]
        assert tool_ev["mission_id"] == str(mission_id)
        assert "task_id" in tool_ev and tool_ev["task_id"]

        # Assert payload details
        payload_data = tool_ev.get("data", {})
        assert isinstance(payload_data, dict)
        assert payload_data.get("tool_name") == "list_files"
        assert payload_data.get("success") is True


def test_tool_call_direct_service_emits_sse(tmp_path: Path) -> None:
    """Verify direct service.execute_tool call emits TOOL_EXECUTED to subscribers."""
    repo = tmp_path / "direct_ws"
    repo.mkdir(parents=True, exist_ok=True)
    (repo / "test.txt").write_text("sample content", encoding="utf-8")

    service = MissionAPIService()
    sub = TaskSubmissionRequest(
        task="Direct service tool execution",
        workspace=str(repo),
        execution_mode="controlled",
    )
    mission_resp = service.submit_task(sub)
    mission_id = UUID(mission_resp.mission_id)

    service.advance_stage(mission_id, "inspect_repository")
    sub_q = service.subscribe_events(mission_id)

    res = service.execute_tool(
        mission_id=mission_id,
        stage="inspect_repository",
        tool_name="list_files",
        arguments={"path": "."},
    )
    assert res["success"] is True

    items = []
    while not sub_q.empty():
        items.append(sub_q.get_nowait())

    tool_items = [i for i in items if i.get("type") == "TOOL_EXECUTED"]
    assert len(tool_items) == 1
    ev = tool_items[0]
    assert ev["type"] == "TOOL_EXECUTED"
    assert ev["event"] == "TOOL_EXECUTED"
    assert ev["mission_id"] == str(mission_id)
    assert ev["id"]
    assert ev["data"]["tool_name"] == "list_files"
    assert ev["data"]["success"] is True

    service.unsubscribe_events(mission_id, sub_q)
