"""Unit and integration tests for Part B: Stable Event Format and SSE Reconnection."""

from __future__ import annotations

import json
import threading
import time
from http import HTTPStatus
from http.server import HTTPServer
from pathlib import Path
from urllib.request import Request, urlopen
from uuid import UUID

import pytest

from orion.api.dto import TaskSubmissionRequest, TimelineEventDTO
from orion.api.server import OrionAPIHandler
from orion.api.service import MissionAPIService


@pytest.fixture
def event_test_server(tmp_path: Path):
    """Fixture providing a running Orion API server for event format testing."""
    repo = tmp_path / "event_workspace"
    repo.mkdir(parents=True, exist_ok=True)
    (repo / "code.py").write_text("def run():\n    pass\n", encoding="utf-8")

    test_service = MissionAPIService()

    class CustomHandler(OrionAPIHandler):
        service = test_service

    server = HTTPServer(("127.0.0.1", 0), CustomHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    base_url = f"http://127.0.0.1:{port}"
    yield base_url, test_service, repo

    server.shutdown()
    server.server_close()


def test_timeline_event_dto_schema() -> None:
    """Verify TimelineEventDTO carries all 5 stable keys, legacy keys, and round-trips."""
    dto = TimelineEventDTO(
        id="1",
        event_id="1",
        type="AGENT_STARTED",
        event="AGENT_STARTED",
        mission_id="m-123",
        task_id="t-456",
        stage="inspect_repository",
        title="Agent Started",
        detail="Inspecting workspace",
        level="info",
        timestamp="2026-10-25T00:00:00Z",
        metadata={"key": "val"},
    )

    d = dto.to_dict()
    # Check five keys
    assert d["id"] == "1"
    assert d["type"] == "AGENT_STARTED"
    assert d["timestamp"] == "2026-10-25T00:00:00Z"
    assert d["mission_id"] == "m-123"
    assert d["task_id"] == "t-456"

    # Check legacy keys
    assert d["event"] == "AGENT_STARTED"
    assert d["event_id"] == "1"
    assert d["data"] == {"key": "val"}

    # Round trip from dict
    restored = TimelineEventDTO.from_dict(d)
    assert restored.id == "1"
    assert restored.type == "AGENT_STARTED"
    assert restored.event == "AGENT_STARTED"
    assert restored.mission_id == "m-123"
    assert restored.task_id == "t-456"


def test_events_and_timeline_have_five_keys(event_test_server) -> None:
    """Verify events over SSE and /timeline have all 5 keys: id, type, timestamp, etc."""
    base_url, service, repo = event_test_server

    sub = TaskSubmissionRequest(
        task="Stable event format verification",
        workspace=str(repo),
        execution_mode="controlled",
    )
    mission_resp = service.submit_task(sub)
    mission_id = UUID(mission_resp.mission_id)

    # Emit test events
    service.emit_event(mission_id, "TEST_EVENT_ONE", {"detail": "First event payload"})
    service.emit_event(mission_id, "TEST_EVENT_TWO", {"detail": "Second event payload"})

    # 1. Verify /timeline endpoint
    timeline_req = Request(f"{base_url}/api/v1/missions/{mission_id}/timeline")
    with urlopen(timeline_req) as resp:
        assert resp.status == HTTPStatus.OK
        body = json.loads(resp.read().decode("utf-8"))
        timeline = body["timeline"]
        assert len(timeline) >= 2

        for item in timeline:
            # Must have all five keys
            assert "id" in item and item["id"]
            assert "type" in item and item["type"]
            assert "timestamp" in item and item["timestamp"]
            assert "mission_id" in item and item["mission_id"] == str(mission_id)
            assert "task_id" in item and item["task_id"]
            # Must keep old event key
            assert "event" in item and item["event"] == item["type"]

        # Verify ordering of id per mission
        ids = [int(item["id"]) for item in timeline if item["id"].isdigit()]
        assert ids == sorted(ids)
        assert len(set(ids)) == len(ids)

    # 2. Verify SSE stream
    sse_req = Request(f"{base_url}/api/v1/missions/{mission_id}/events")
    with urlopen(sse_req) as resp:
        assert resp.status == HTTPStatus.OK
        # Emit a third event while connected
        service.emit_event(mission_id, "TEST_EVENT_THREE", {"detail": "Third event payload"})

        # Read frames
        received_events: list[dict[str, object]] = []
        for _ in range(30):
            line = resp.readline().decode("utf-8").strip()
            if line.startswith("data:"):
                data_json = json.loads(line[5:].strip())
                received_events.append(data_json)
                if data_json.get("type") == "TEST_EVENT_THREE":
                    break

        three_ev = next((e for e in received_events if e.get("type") == "TEST_EVENT_THREE"), None)
        assert three_ev is not None
        assert "id" in three_ev
        assert "type" in three_ev
        assert "timestamp" in three_ev
        assert "mission_id" in three_ev
        assert "task_id" in three_ev
        assert "event" in three_ev
        assert three_ev["event"] == "TEST_EVENT_THREE"


def test_sse_emits_id_frame(event_test_server) -> None:
    """Verify that SSE output frames contain 'id: <event id>'."""
    base_url, service, repo = event_test_server

    sub = TaskSubmissionRequest(
        task="SSE id frame check",
        workspace=str(repo),
        execution_mode="controlled",
    )
    mission_resp = service.submit_task(sub)
    mission_id = UUID(mission_resp.mission_id)

    sse_req = Request(f"{base_url}/api/v1/missions/{mission_id}/events")
    with urlopen(sse_req) as resp:
        assert resp.status == HTTPStatus.OK

        service.emit_event(mission_id, "CUSTOM_FRAME_EVENT", {"summary": "Checking frame format"})

        id_lines: list[str] = []
        for _ in range(20):
            line = resp.readline().decode("utf-8").strip()
            if line.startswith("id:"):
                id_lines.append(line)
            if "CUSTOM_FRAME_EVENT" in line:
                break

        assert any(entry.startswith("id:") and len(entry) > 3 for entry in id_lines)


def test_reconnect_with_last_event_id_receives_exact_missed_events(
    event_test_server,
) -> None:
    """Verify reconnecting with Last-Event-ID receives exactly missed events with no gaps."""
    base_url, service, repo = event_test_server

    sub = TaskSubmissionRequest(
        task="Reconnection test",
        workspace=str(repo),
        execution_mode="controlled",
    )
    mission_resp = service.submit_task(sub)
    mission_id = UUID(mission_resp.mission_id)

    # Emit 4 sequential events
    service.emit_event(mission_id, "EVENT_1", {"seq": 1})
    service.emit_event(mission_id, "EVENT_2", {"seq": 2})
    service.emit_event(mission_id, "EVENT_3", {"seq": 3})
    service.emit_event(mission_id, "EVENT_4", {"seq": 4})

    # Retrieve timeline to find the ID of EVENT_2
    timeline = service.get_mission_timeline(mission_id)
    assert timeline is not None
    ev2 = next(e for e in timeline if (e.type == "EVENT_2" or e.event == "EVENT_2"))
    last_id = ev2.id

    # Reconnect with Last-Event-ID = last_id
    reconn_req = Request(
        f"{base_url}/api/v1/missions/{mission_id}/events",
        headers={"Last-Event-ID": last_id},
    )

    with urlopen(reconn_req) as resp:
        assert resp.status == HTTPStatus.OK

        received_events: list[dict[str, object]] = []

        # In a separate thread, emit EVENT_5 to test live continuation
        def _emit_delayed():
            time.sleep(0.1)
            service.emit_event(mission_id, "EVENT_5", {"seq": 5})

        threading.Thread(target=_emit_delayed, daemon=True).start()

        for _ in range(30):
            line = resp.readline().decode("utf-8").strip()
            if line.startswith("data:"):
                ev_data = json.loads(line[5:].strip())
                received_events.append(ev_data)
                if ev_data.get("type") == "EVENT_5":
                    break

        received_types = [e.get("type") for e in received_events]

        # Must NOT receive EVENT_1 or EVENT_2
        assert "EVENT_1" not in received_types
        assert "EVENT_2" not in received_types

        # Must receive EVENT_3 and EVENT_4 from history, and EVENT_5 from live queue
        assert "EVENT_3" in received_types
        assert "EVENT_4" in received_types
        assert "EVENT_5" in received_types

        # Exactly once (no duplicates)
        assert received_types.count("EVENT_3") == 1
        assert received_types.count("EVENT_4") == 1
        assert received_types.count("EVENT_5") == 1

        # Ordering preserved
        idx_3 = received_types.index("EVENT_3")
        idx_4 = received_types.index("EVENT_4")
        idx_5 = received_types.index("EVENT_5")
        assert idx_3 < idx_4 < idx_5


def test_old_clients_reading_event_still_work(event_test_server) -> None:
    """Verify legacy clients reading payload['event'] still get expected event type."""
    base_url, service, repo = event_test_server

    sub = TaskSubmissionRequest(
        task="Legacy client compatibility",
        workspace=str(repo),
        execution_mode="controlled",
    )
    mission_resp = service.submit_task(sub)
    mission_id = UUID(mission_resp.mission_id)

    service.emit_event(mission_id, "LEGACY_EVENT_NAME", {"detail": "Compat check"})

    # Check /timeline
    timeline_req = Request(f"{base_url}/api/v1/missions/{mission_id}/timeline")
    with urlopen(timeline_req) as resp:
        body = json.loads(resp.read().decode("utf-8"))
        latest = body["timeline"][-1]
        assert latest["event"] == "LEGACY_EVENT_NAME"
        assert latest["event_id"] == latest["id"]
