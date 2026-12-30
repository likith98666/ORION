from __future__ import annotations

import tempfile
import threading
import time
from pathlib import Path
from uuid import UUID

from orion.api.dto import (
    TaskApprovalRequest,
    TaskCancellationRequest,
    TaskSubmissionRequest,
)
from orion.api.service import MissionAPIService
from orion.core.swe.stages import SWETaskStage
from tests.helpers.scripted_transport import make_scripted_model_service


def _create_test_workspace(dir_path: Path) -> Path:
    src_dir = dir_path / "src"
    src_dir.mkdir(parents=True, exist_ok=True)
    tests_dir = dir_path / "tests"
    tests_dir.mkdir(parents=True, exist_ok=True)

    (src_dir / "calculator.py").write_text(
        "def add(a: int, b: int) -> int:\n    return a + b\n",
        encoding="utf-8",
    )
    (tests_dir / "test_calculator.py").write_text(
        "import sys, os\n"
        "sys.path.insert(0, os.path.abspath('.'))\n"
        "from src.calculator import add\n\n"
        "def test_add():\n"
        "    assert add(2, 3) == 5\n",
        encoding="utf-8",
    )
    return dir_path


def test_approve_resumes_and_finishes_all_stages() -> None:
    """Test that POST /approve with decision 'approve' wakes worker and completes stages.

    No second call to run_pipeline should be required.
    """
    with tempfile.TemporaryDirectory() as td:
        ws_path = _create_test_workspace(Path(td))
        service = make_scripted_model_service()

        sub = TaskSubmissionRequest(
            task="Verify calculator addition",
            workspace=str(ws_path),
            execution_mode="controlled",
        )
        resp = service.submit_task(sub)
        m_id = UUID(resp.mission_id)
        record = service._missions[m_id]

        service.run_pipeline(m_id, auto_approve=False, background=True)

        # Poll until the pipeline reaches AWAITING_APPROVAL and blocks on the event
        for _ in range(100):
            if record.lifecycle_state == "AWAITING_APPROVAL":
                break
            time.sleep(0.05)

        assert record.lifecycle_state == "AWAITING_APPROVAL"
        assert record.status == "awaiting_approval"
        assert record.worker_thread is not None
        assert record.worker_thread.is_alive()
        assert not record.approval_event.is_set()

        # Approve the task: this must set approval_event and allow the same worker to finish
        appr_resp = service.approve_task(
            m_id,
            TaskApprovalRequest(
                decision="approve",
                approver="LeadArchitect",
                reason="Patch verified valid",
            ),
        )
        assert appr_resp.decision == "approve"
        assert appr_resp.status == "approved"

        # Worker must finish stages without needing a 2nd call to run_pipeline
        record.worker_thread.join(timeout=15.0)
        assert not record.worker_thread.is_alive()
        assert record.lifecycle_state in ("COMPLETED", "VERIFIED")
        assert record.status in ("completed", "verified_success")
        assert SWETaskStage.FORMULATE_FIX in record.coordinator.completed_stages
        assert SWETaskStage.IMPLEMENT_CHANGE in record.coordinator.completed_stages
        assert SWETaskStage.RUN_TESTS in record.coordinator.completed_stages
        assert SWETaskStage.VERIFY in record.coordinator.completed_stages
        assert SWETaskStage.GENERATE_REPORT in record.coordinator.completed_stages


def test_deny_ends_mission() -> None:
    """Test that decision 'deny' unblocks the worker and terminates the mission."""
    with tempfile.TemporaryDirectory() as td:
        ws_path = _create_test_workspace(Path(td))
        service = make_scripted_model_service()

        sub = TaskSubmissionRequest(
            task="Reject test mission",
            workspace=str(ws_path),
            execution_mode="controlled",
        )
        resp = service.submit_task(sub)
        m_id = UUID(resp.mission_id)
        record = service._missions[m_id]

        service.run_pipeline(m_id, auto_approve=False, background=True)

        for _ in range(100):
            if record.lifecycle_state == "AWAITING_APPROVAL":
                break
            time.sleep(0.05)

        assert record.lifecycle_state == "AWAITING_APPROVAL"
        assert record.worker_thread is not None
        assert record.worker_thread.is_alive()

        deny_resp = service.approve_task(
            m_id,
            TaskApprovalRequest(
                decision="deny",
                approver="SecurityLead",
                reason="Policy violation",
            ),
        )
        assert deny_resp.decision == "deny"
        assert deny_resp.status == "denied"

        record.worker_thread.join(timeout=10.0)
        assert not record.worker_thread.is_alive()
        assert record.lifecycle_state == "TERMINATED"
        assert record.status == "terminated"
        assert SWETaskStage.IMPLEMENT_CHANGE not in record.coordinator.completed_stages


def test_cancel_while_waiting() -> None:
    """Test that cancelling a waiting mission unblocks worker and moves mission to CANCELLED."""
    with tempfile.TemporaryDirectory() as td:
        ws_path = _create_test_workspace(Path(td))
        service = make_scripted_model_service()

        sub = TaskSubmissionRequest(
            task="Cancel test mission",
            workspace=str(ws_path),
            execution_mode="controlled",
        )
        resp = service.submit_task(sub)
        m_id = UUID(resp.mission_id)
        record = service._missions[m_id]

        service.run_pipeline(m_id, auto_approve=False, background=True)

        for _ in range(100):
            if record.lifecycle_state == "AWAITING_APPROVAL":
                break
            time.sleep(0.05)

        assert record.lifecycle_state == "AWAITING_APPROVAL"
        assert record.worker_thread is not None
        assert record.worker_thread.is_alive()

        service.cancel_mission(
            m_id,
            TaskCancellationRequest(reason="Operator cancelled pipeline"),
        )

        record.worker_thread.join(timeout=10.0)
        assert not record.worker_thread.is_alive()
        assert record.lifecycle_state == "CANCELLED"
        assert record.status == "cancelled"


def test_approval_timeout() -> None:
    """Test that approval timeout expires, transitions mission to TIMED_OUT, and emits event."""
    with tempfile.TemporaryDirectory() as td:
        ws_path = _create_test_workspace(Path(td))
        service = make_scripted_model_service()

        sub = TaskSubmissionRequest(
            task="Timeout test mission",
            workspace=str(ws_path),
            execution_mode="controlled",
            parameters={"approval_timeout_seconds": 0.2},
        )
        resp = service.submit_task(sub)
        m_id = UUID(resp.mission_id)
        record = service._missions[m_id]

        service.run_pipeline(m_id, auto_approve=False, background=True)

        assert record.worker_thread is not None
        record.worker_thread.join(timeout=10.0)
        assert not record.worker_thread.is_alive()

        assert record.lifecycle_state == "TIMED_OUT"
        assert record.status == "timed_out"
        assert "timed out after 0.2 seconds" in (record.last_error or "")

        # Verify event was emitted
        titles = [t.title.lower() for t in record.timeline]
        assert any("approval timed out" in title or "timed out" in title for title in titles)


def test_shutdown_while_waiting() -> None:
    """Test that shutting down service releases waiting worker without blocked threads."""
    with tempfile.TemporaryDirectory() as td:
        ws_path = _create_test_workspace(Path(td))
        service = make_scripted_model_service()

        sub = TaskSubmissionRequest(
            task="Shutdown test mission",
            workspace=str(ws_path),
            execution_mode="controlled",
        )
        resp = service.submit_task(sub)
        m_id = UUID(resp.mission_id)
        record = service._missions[m_id]

        service.run_pipeline(m_id, auto_approve=False, background=True)

        for _ in range(100):
            if record.lifecycle_state == "AWAITING_APPROVAL":
                break
            time.sleep(0.05)

        assert record.lifecycle_state == "AWAITING_APPROVAL"
        assert record.worker_thread is not None
        assert record.worker_thread.is_alive()

        service.shutdown()

        record.worker_thread.join(timeout=10.0)
        assert not record.worker_thread.is_alive()
        assert record.lifecycle_state == "SHUTDOWN"
        assert record.status == "shutdown"


def test_server_restart_marks_waiting_mission_interrupted() -> None:
    """Test that server restart marks missions that were waiting for approval as interrupted."""
    with tempfile.TemporaryDirectory() as td:
        data_dir = Path(td) / "data"
        ws_path = _create_test_workspace(Path(td) / "ws")

        service1 = make_scripted_model_service(data_dir=data_dir)
        sub = TaskSubmissionRequest(
            task="Restart test mission",
            workspace=str(ws_path),
            execution_mode="controlled",
        )
        resp = service1.submit_task(sub)
        m_id = UUID(resp.mission_id)
        record1 = service1._missions[m_id]

        service1.run_pipeline(m_id, auto_approve=False, background=True)

        for _ in range(100):
            if record1.lifecycle_state == "AWAITING_APPROVAL":
                break
            time.sleep(0.05)

        assert record1.lifecycle_state == "AWAITING_APPROVAL"

        # Simulate abrupt restart by creating service2 with the same data_dir
        # without clean completion
        # First release service1's thread
        record1.approval_event.set()
        if record1.worker_thread:
            record1.worker_thread.join(timeout=5.0)

        # Restore from persisted file
        service2 = make_scripted_model_service(data_dir=data_dir)
        restored = service2._missions[m_id]

        assert restored.lifecycle_state == "INTERRUPTED"
        assert restored.status == "interrupted"
        assert "interrupted by server restart" in (restored.last_error or "").lower()
        # Verify limitation is clearly stated in docstring
        assert "limitation" in MissionAPIService._load_persisted_missions.__doc__.lower()


def test_no_leaked_threads() -> None:
    """Verify that after all tests no pipeline worker threads remain running."""
    active_threads = threading.enumerate()
    pipeline_threads = [t for t in active_threads if t.name.startswith("pipeline-")]
    for t in pipeline_threads:
        t.join(timeout=2.0)
    remaining = [
        t for t in threading.enumerate() if t.name.startswith("pipeline-") and t.is_alive()
    ]
    assert len(remaining) == 0, f"Leaked pipeline threads detected: {remaining}"
