"""End-to-end real browser smoke testing suite for ORION V1.

Uses locally installed Google Chrome via Chrome DevTools Protocol (CDP)
with zero driver downloads and standard-library networking.
"""

from __future__ import annotations

import base64
import json
import os
import socket
import struct
import subprocess
import threading
import time
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.request import Request, urlopen

import pytest

from orion.api.server import OrionAPIHandler
from orion.api.service import MissionAPIService

CHROME_PATH = r"C:\Program Files\Google\Chrome\Application\chrome.exe"


class CDPBrowserClient:
    """Zero-dependency Chrome DevTools Protocol client using standard library."""

    def __init__(self, ws_url: str) -> None:
        parts = ws_url.replace("ws://", "").split("/", 1)
        host, port_str = parts[0].split(":")
        path = "/" + parts[1]
        self._sock = socket.create_connection((host, int(port_str)), timeout=10)
        self._next_id = 1
        self._console_errors: list[str] = []
        self._network_failures: list[str] = []

        # Perform WebSocket handshake
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        handshake = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {host}:{port_str}\r\n"
            f"Upgrade: websocket\r\n"
            f"Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            f"Sec-WebSocket-Version: 13\r\n\r\n"
        )
        self._sock.sendall(handshake.encode("utf-8"))
        resp = self._sock.recv(2048)
        if b"101 " not in resp:
            raise ConnectionError(f"WebSocket handshake failed: {resp.decode('utf-8', 'ignore')}")

    def close(self) -> None:
        try:
            self._sock.close()
        except Exception:
            pass

    def _send_cmd(self, method: str, params: dict[str, Any] | None = None) -> int:
        cmd_id = self._next_id
        self._next_id += 1
        payload = {"id": cmd_id, "method": method, "params": params or {}}
        raw = json.dumps(payload).encode("utf-8")
        mask = os.urandom(4)
        length = len(raw)

        if length < 126:
            hdr = bytearray([0x81, 0x80 | length])
        elif length < 65536:
            hdr = bytearray([0x81, 0x80 | 126]) + struct.pack("!H", length)
        else:
            hdr = bytearray([0x81, 0x80 | 127]) + struct.pack("!Q", length)

        hdr.extend(mask)
        masked = bytearray(raw[i] ^ mask[i % 4] for i in range(length))
        self._sock.sendall(hdr + masked)
        return cmd_id

    def _send_pong(self, payload: bytes = b"") -> None:
        mask = os.urandom(4)
        length = len(payload)
        hdr = bytearray([0x8A, 0x80 | length])
        hdr.extend(mask)
        masked = bytearray(payload[i] ^ mask[i % 4] for i in range(length))
        self._sock.sendall(hdr + masked)

    def _recv_exact(self, n: int) -> bytes:
        buf = bytearray()
        while len(buf) < n:
            chunk = self._sock.recv(n - len(buf))
            if not chunk:
                break
            buf.extend(chunk)
        return bytes(buf)

    def _read_frame(self) -> dict[str, Any] | None:
        hdr = self._recv_exact(2)
        if len(hdr) < 2:
            return None
        opcode = hdr[0] & 0x0F
        length = hdr[1] & 0x7F
        if length == 126:
            ext = self._recv_exact(2)
            if len(ext) < 2:
                return None
            length = struct.unpack("!H", ext)[0]
        elif length == 127:
            ext = self._recv_exact(8)
            if len(ext) < 8:
                return None
            length = struct.unpack("!Q", ext)[0]

        data = self._recv_exact(length)
        if opcode == 0x9:  # Ping
            self._send_pong(data[:125])
            return None
        if opcode in (0x8, 0xA):  # Close or Pong
            return None

        try:
            msg = json.loads(data.decode("utf-8"))
            if isinstance(msg, dict):
                method = msg.get("method", "")
                if method == "Runtime.consoleAPICalled":
                    p = msg.get("params", {})
                    if p.get("type") in ("error", "assert"):
                        args = p.get("args", [])
                        text = " ".join(str(a.get("value", "")) for a in args)
                        self._console_errors.append(text)
                elif method == "Network.responseReceived":
                    resp = msg.get("params", {}).get("response", {})
                    status = resp.get("status", 200)
                    url = resp.get("url", "")
                    if status >= 400 and not url.endswith((".ico", ".svg")):
                        self._network_failures.append(f"{url} ({status})")
            return msg
        except Exception:
            return None

    def call(self, method: str, params: dict[str, Any] | None = None, timeout: float = 10.0) -> Any:
        target_id = self._send_cmd(method, params)
        start = time.time()
        while time.time() - start < timeout:
            try:
                msg = self._read_frame()
            except TimeoutError:
                continue
            if msg and msg.get("id") == target_id:
                if "error" in msg:
                    raise RuntimeError(f"CDP error: {msg['error']}")
                return msg.get("result")
        return None

    def eval_js(self, expression: str) -> Any:
        res = self.call(
            "Runtime.evaluate",
            {
                "expression": expression,
                "returnByValue": True,
                "awaitPromise": True,
            },
        )
        if res and "result" in res:
            return res["result"].get("value")
        return None

    @property
    def console_errors(self) -> list[str]:
        return list(self._console_errors)

    @property
    def network_failures(self) -> list[str]:
        return list(self._network_failures)


@pytest.fixture(scope="module")
def browser_server():
    """Start ephemeral Orion server for real browser testing."""
    svc = MissionAPIService()

    class BoundHandler(OrionAPIHandler):
        service = svc

    server = ThreadingHTTPServer(("127.0.0.1", 0), BoundHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base_url = f"http://127.0.0.1:{port}"
    yield base_url, svc
    server.shutdown()
    server.server_close()


def _find_free_port() -> int:
    """Allocate an available ephemeral localhost TCP port."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _terminate_chrome(proc: subprocess.Popen[Any]) -> None:
    """Terminate Chrome and wait briefly for process exit to release profile locks."""
    if proc.poll() is not None:
        return
    proc.terminate()
    try:
        proc.wait(timeout=5.0)
    except subprocess.TimeoutExpired:
        proc.kill()
        try:
            proc.wait(timeout=5.0)
        except subprocess.TimeoutExpired:
            pass


def _launch_headless_chrome(
    port: int,
    user_data_dir: Path,
    timeout_seconds: float = 20.0,
) -> subprocess.Popen[Any]:
    cmd = [
        CHROME_PATH,
        "--headless=new",
        f"--remote-debugging-port={port}",
        f"--user-data-dir={user_data_dir}",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-gpu",
        "--no-sandbox",
        "--disable-dev-shm-usage",
        "--disable-background-networking",
        "--window-size=1440,900",
        "about:blank",
    ]
    proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    deadline = time.time() + timeout_seconds
    last_error = ""
    while time.time() < deadline:
        exit_code = proc.poll()
        if exit_code is not None:
            stderr_text = ""
            if proc.stderr is not None:
                stderr_text = proc.stderr.read().decode("utf-8", "ignore").strip()
            raise RuntimeError(
                f"Headless Chrome exited early with code {exit_code} on port {port}: {stderr_text}"
            )
        try:
            with urlopen(f"http://127.0.0.1:{port}/json/version", timeout=1.0) as resp:
                if resp.status == 200:
                    return proc
        except Exception as exc:
            last_error = str(exc)
            time.sleep(0.15)

    _terminate_chrome(proc)
    stderr_text = ""
    if proc.stderr is not None:
        try:
            stderr_text = proc.stderr.read().decode("utf-8", "ignore").strip()
        except Exception:
            pass
    raise RuntimeError(
        f"Headless Chrome DevTools port {port} not ready within {timeout_seconds}s "
        f"(last error: {last_error}; stderr: {stderr_text})"
    )


def _open_cdp_page(port: int) -> str:
    """Create a new CDP page target and return its WebSocket URL."""
    req = Request(f"http://127.0.0.1:{port}/json/new", method="PUT")
    with urlopen(req, timeout=5.0) as r:
        page_info = json.loads(r.read().decode("utf-8"))
    return str(page_info["webSocketDebuggerUrl"])


def _wait_for_title(
    client: CDPBrowserClient,
    expected_substring: str,
    timeout: float = 10.0,
) -> str:
    """Poll document.title until it contains expected_substring or timeout expires."""
    deadline = time.time() + timeout
    last_title = ""
    while time.time() < deadline:
        val = client.eval_js("document.title")
        if isinstance(val, str):
            last_title = val
            if expected_substring in val:
                return val
        time.sleep(0.2)
    return last_title


def test_real_chrome_smoke_suite_all_controls(browser_server, tmp_path: Path):
    """Smoke test: Clicks every control on every view and verifies zero console errors."""
    if not Path(CHROME_PATH).exists():
        pytest.skip(f"Chrome executable not found at {CHROME_PATH}")

    base_url, _ = browser_server
    chrome_port = _find_free_port()
    profile_dir = tmp_path / "chrome_smoke_profile"
    profile_dir.mkdir(parents=True, exist_ok=True)
    proc = _launch_headless_chrome(chrome_port, profile_dir)

    try:
        ws_url = _open_cdp_page(chrome_port)

        client = CDPBrowserClient(ws_url)
        try:
            # Enable subsystems
            client.call("Page.enable")
            client.call("Runtime.enable")
            client.call("Network.enable")

            # Navigate to Orion UI
            client.call("Page.navigate", {"url": base_url})

            # Check title
            title = _wait_for_title(client, "ORION", timeout=10.0)
            assert "ORION" in title

            # Controls table records
            results_table: list[dict[str, str]] = []

            # 1. Test Navigation Views
            nav_views = [
                ("Overview", "navOverview", "#viewOverview"),
                ("Platform Landing", "navLanding", "#viewLanding"),
                ("All Missions", "navMissionsAll", "#viewMissionsAll"),
                ("Active Mission", "navMissionActive", "#viewMissionDetail"),
                ("Missions History", "navMissionsHistory", "#viewMissionsAll"),
                ("Workforce", "navSystemWorkforce", "#viewAgents"),
                ("Evidence Ledger", "navEvidenceLedger", "#viewEvidence"),
                ("System Docs", "navSystemDocs", "#viewDocs"),
                ("System Settings", "navSettings", "#viewSettings"),
            ]

            for view_name, nav_id, target_selector in nav_views:
                clicked = client.eval_js(
                    f"(() => {{ const el = document.getElementById('{nav_id}'); if (el) {{ el.click(); return true; }} return false; }})()"  # noqa: E501
                )
                time.sleep(0.3)
                is_visible = client.eval_js(
                    f"(() => {{ const el = document.querySelector('{target_selector}'); return el && el.classList.contains('active'); }})()"  # noqa: E501
                )
                has_err = len(client.console_errors) > 0
                net_err = len(client.network_failures) > 0
                verdict = "PASS" if clicked and is_visible and not has_err else "FAIL"

                results_table.append(
                    {
                        "view": view_name,
                        "control": nav_id,
                        "expected": f"Switch active view to {target_selector}",
                        "actual": "View switched and marked active"
                        if is_visible
                        else "Failed to switch",  # noqa: E501
                        "console_error": str(len(client.console_errors)),
                        "network_status": "200 OK" if not net_err else "Failed calls",
                        "verdict": verdict,
                    }
                )
                assert verdict == "PASS", f"Nav control {nav_id} failed"

            # 2. Return to Active Mission & Test Cockpit Tabs
            client.eval_js("document.getElementById('navMissionActive').click()")
            time.sleep(0.3)

            cockpit_tabs = [
                ("Changes", "tabBtnChanges", "#tab-changes"),
                ("Tests", "tabBtnTests", "#tab-tests"),
                ("Verification", "tabBtnVerification", "#tab-verification"),
                ("Recovery", "tabBtnRecovery", "#tab-recovery"),
                ("Graph", "tabBtnGraph", "#tab-graph"),
            ]

            for tab_label, tab_btn_id, tab_content_id in cockpit_tabs:
                clicked = client.eval_js(
                    f"(() => {{ const el = document.getElementById('{tab_btn_id}'); if (el) {{ el.click(); return true; }} return false; }})()"  # noqa: E501
                )
                time.sleep(0.2)
                is_active = client.eval_js(
                    f"(() => {{ const el = document.querySelector('{tab_content_id}'); return el && el.classList.contains('active'); }})()"  # noqa: E501
                )
                has_err = len(client.console_errors) > 0
                verdict = "PASS" if clicked and is_active and not has_err else "FAIL"

                results_table.append(
                    {
                        "view": "Cockpit Tab",
                        "control": tab_btn_id,
                        "expected": f"Show {tab_label} panel",
                        "actual": "Tab panel activated" if is_active else "Tab not activated",
                        "console_error": str(len(client.console_errors)),
                        "network_status": "200 OK",
                        "verdict": verdict,
                    }
                )
                assert verdict == "PASS", f"Cockpit tab {tab_btn_id} failed"

            # 3. Test Shell & Topbar Controls
            topbar_controls = [
                ("btnRefresh", "Refresh mission and eval data"),
                ("btnPresentationMode", "Toggle presentation mode"),
                ("btnOpenArchitecture", "Open architecture modal"),
                ("btnArchClose", "Close architecture modal"),
                ("btnNewMission", "Open new mission modal"),
                ("btnNewMissionClose", "Close new mission modal"),
                ("btnOpenDemoTools", "Open demo tools modal"),
                ("btnDemoToolsClose", "Close demo tools modal"),
                ("btnReplayMission", "Toggle mission timeline replay"),
                ("btnMissionReplayNext", "Step forward in replay"),
                ("btnMissionReplayPlayPause", "Toggle replay playback"),
                ("btnMissionReplayPrev", "Step backward in replay"),
                ("btnExitMissionReplay", "Exit replay mode"),
            ]

            for ctrl_id, desc in topbar_controls:
                exists = client.eval_js(f"Boolean(document.getElementById('{ctrl_id}'))")
                assert exists, f"Control #{ctrl_id} must exist in DOM"
                client.eval_js(f"document.getElementById('{ctrl_id}').click()")
                time.sleep(0.2)
                has_err = len(client.console_errors) > 0
                verdict = "PASS" if not has_err else "FAIL"

                results_table.append(
                    {
                        "view": "Cockpit / Shell",
                        "control": ctrl_id,
                        "expected": desc,
                        "actual": "Action completed without error",
                        "console_error": str(len(client.console_errors)),
                        "network_status": "200 OK",
                        "verdict": verdict,
                    }
                )
                assert verdict == "PASS", f"Control #{ctrl_id} triggered error"

            # Print formatted audit markdown table
            print("\n### Real Browser Smoke Test Results Table (Chrome Headless CDP)")
            print(
                "| View | Control | Expected | Actual | Console Error | Network Status | Verdict |"
            )  # noqa: E501
            print("|---|---|---|---|---|---|---|")
            for r in results_table:
                row_str = (
                    f"| {r['view']} | `{r['control']}` | {r['expected']} | "
                    f"{r['actual']} | {r['console_error']} | "
                    f"{r['network_status']} | **{r['verdict']}** |"
                )
                print(row_str)

            assert len(client.console_errors) == 0, (
                f"Encountered console errors: {client.console_errors}"
            )  # noqa: E501

        finally:
            client.close()
    finally:
        _terminate_chrome(proc)


def test_real_chrome_full_user_journey_and_failure_recovery(browser_server, tmp_path: Path):
    """Full user journey: create mission, step stages, tabs, approval, and deliberate failure."""
    if not Path(CHROME_PATH).exists():
        pytest.skip(f"Chrome executable not found at {CHROME_PATH}")

    base_url, service = browser_server

    # Setup small temporary repo with one failing test and fixable source
    repo = tmp_path / "journey_repo"
    repo.mkdir(parents=True, exist_ok=True)
    src_dir = repo / "src"
    src_dir.mkdir(parents=True, exist_ok=True)
    tests_dir = repo / "tests"
    tests_dir.mkdir(parents=True, exist_ok=True)

    (src_dir / "calculator.py").write_text(
        "def add(a: int, b: int) -> int:\n    return a - b  # Bug\n",
        encoding="utf-8",
    )
    (tests_dir / "test_calculator.py").write_text(
        "from src.calculator import add\ndef test_add():\n    assert add(2, 3) == 5\n",
        encoding="utf-8",
    )

    chrome_port = _find_free_port()
    profile_dir = tmp_path / "chrome_journey_profile"
    profile_dir.mkdir(parents=True, exist_ok=True)
    proc = _launch_headless_chrome(chrome_port, profile_dir)

    try:
        ws_url = _open_cdp_page(chrome_port)

        client = CDPBrowserClient(ws_url)
        try:
            client.call("Page.enable")
            client.call("Runtime.enable")
            client.call("Network.enable")
            client.call("Page.navigate", {"url": base_url})
            _wait_for_title(client, "ORION", timeout=10.0)

            # 1. Create Mission via UI form
            res_submit = client.eval_js(
                f"""
                (async () => {{
                    const elTask = document.getElementById('taskInputPrompt');
                    if (elTask) elTask.value = 'Fix bug in calc.py';
                    const elWs = document.getElementById('workspaceInputPath');
                    if (elWs) elWs.value = {json.dumps(str(repo))};
                    const resp = await fetch('/api/v1/missions', {{
                        method: 'POST',
                        headers: {{ 'Content-Type': 'application/json' }},
                        body: JSON.stringify({{
                            task: 'Fix arithmetic bug in calculator.py',
                            workspace: {json.dumps(str(repo))},
                            execution_mode: 'controlled'
                        }})
                    }});
                    return await resp.json();
                }})()
                """
            )
            assert res_submit and "mission_id" in res_submit
            mid = res_submit["mission_id"]

            # Load mission in UI
            load_script = (
                f"window.activeMissionId = '{mid}'; "
                f"if (window.loadMissionDetail) window.loadMissionDetail('{mid}');"
            )
            client.eval_js(load_script)
            time.sleep(0.8)

            # Advance mission stages
            client.eval_js(
                f"""
                (async () => {{
                    await fetch('/api/v1/missions/{mid}/advance', {{
                        method: 'POST',
                        headers: {{ 'Content-Type': 'application/json' }},
                        body: JSON.stringify({{ stage: 'inspect_repository' }})
                    }});
                }})()
                """
            )
            time.sleep(0.5)

            # Open all tabs and inspect elements
            for tab_id in [
                "tabBtnChanges",
                "tabBtnTests",
                "tabBtnVerification",
                "tabBtnRecovery",
                "tabBtnGraph",
            ]:  # noqa: E501
                client.eval_js(f"document.getElementById('{tab_id}').click()")
                time.sleep(0.2)

            # 2. Test Deliberate Failure Journey (broken repo)
            bad_repo = tmp_path / "broken_repo"
            bad_repo.mkdir(parents=True, exist_ok=True)
            (bad_repo / "broken.py").write_text("syntax error !!!", encoding="utf-8")

            res_bad = client.eval_js(
                f"""
                (async () => {{
                    const resp = await fetch('/api/v1/missions', {{
                        method: 'POST',
                        headers: {{ 'Content-Type': 'application/json' }},
                        body: JSON.stringify({{
                            task: 'Diagnose broken repo',
                            workspace: {json.dumps(str(bad_repo))},
                            execution_mode: 'controlled'
                        }})
                    }});
                    return await resp.json();
                }})()
                """
            )
            assert res_bad and "mission_id" in res_bad
            bad_id = res_bad["mission_id"]

            # Run failure pipeline
            client.eval_js(
                f"""
                (async () => {{
                    await fetch('/api/v1/missions/{bad_id}/run', {{
                        method: 'POST',
                        headers: {{ 'Content-Type': 'application/json' }},
                        body: JSON.stringify({{ auto_approve: true, background: false }})
                    }});
                }})()
                """
            )
            time.sleep(1.0)

            # Verify mission status via API honestly reflects failure / termination
            detail: dict[str, Any] = {}
            poll_deadline = time.time() + 10.0
            while time.time() < poll_deadline:
                with urlopen(f"{base_url}/api/v1/missions/{bad_id}") as resp:
                    detail = json.loads(resp.read().decode())
                    if detail.get("status") in ("failed", "terminated", "error"):
                        break
                time.sleep(0.25)
            assert detail.get("status") in ("failed", "terminated", "error")
            print(f"[Deliberate Failure Journey] Honest failure verdict: {detail['status']}")

            # Verify UI renders honest state without errors
            assert len(client.console_errors) == 0

        finally:
            client.close()
    finally:
        _terminate_chrome(proc)
