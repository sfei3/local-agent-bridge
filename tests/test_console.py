import json
import subprocess
import threading
import time
from http.client import HTTPConnection
from pathlib import Path

from fake_codex import FakeCodexRunner, make_backend
from local_agent_bridge import AgentRunRequest, LocalAgentBridge
from local_agent_bridge.activity import data_directory, initialize_history, recent_runs, record_result
from local_agent_bridge import AgentRunResult
from local_agent_bridge.console import Console, ConsoleServer


def test_bundled_model_catalog_filters_hidden_and_handles_older_cli(tmp_path):
    def catalog(command, **kwargs):
        assert command[1:] == ["debug", "models", "--bundled"]
        return subprocess.CompletedProcess(command, 0, json.dumps({"models": [
            {"slug": "visible", "visibility": "list"},
            {"slug": "hidden", "visibility": "hide"},
        ]}), "")

    assert make_backend(tmp_path, catalog).bundled_models() == ["visible"]
    older = lambda command, **kwargs: subprocess.CompletedProcess(command, 1, "", "unknown")
    assert make_backend(tmp_path, older).bundled_models() == []


def test_history_is_optional_bounded_and_tolerates_storage_failure(tmp_path):
    request = AgentRunRequest(app_id="outside", prompt="private", workspace=tmp_path)
    result = AgentRunResult(ok=True, request_id="one", backend_id="stub",
                            backend_label="Stub", billing_kind="offline")
    record_result(request, result)
    assert not data_directory().exists()
    initialize_history()
    for _ in range(201):
        record_result(request, result)
    rows = recent_runs()
    assert len(rows) == 200 and rows[-1]["id"] == 2
    (data_directory() / "activity.sqlite3").write_bytes(b"invalid database")
    record_result(request, result)


def test_console_run_and_other_app_history(tmp_path: Path, monkeypatch):
    started, release = threading.Event(), threading.Event()
    def hold_run(workspace):
        started.set()
        assert release.wait(5)

    runner = FakeCodexRunner(final_message="private answer", post_exec=hold_run)
    monkeypatch.setattr(Console, "backend", lambda self, model="": make_backend(
        tmp_path, runner, model=model, allowed_workspace_roots=[self.workspaces]))
    monkeypatch.setattr("local_agent_bridge.CodexCLIBackend.bundled_models", lambda self: ["sample"])
    console = Console()
    with ConsoleServer(0, console) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        def request(method, path, payload=None, **headers):
            conn = HTTPConnection("127.0.0.1", server.server_port, timeout=5)
            try:
                conn.request(method, path, json.dumps(payload) if payload is not None else None, {
                    "Origin": "http://" + server.authority, "Content-Type": "application/json",
                    "X-Bridge-Token": server.session_token, **headers
                })
                response = conn.getresponse()
                return response.status, response.read()
            finally:
                conn.close()

        try:
            for path in ["/", "/console.css", "/console.js"]:
                assert request("GET", path)[0] == 200
            assert request("GET", "/api/state", Host="unrelated.example")[0] == 403
            assert request("GET", "/api/state", **{"X-Bridge-Token": ""})[0] == 403
            payload = {"prompt": "private prompt", "model": "sample", "research": False}
            assert request("POST", "/api/run", payload, Origin="https://elsewhere.example")[0] == 403
            assert request("POST", "/api/run", {**payload, "model": "--flag"})[0] == 400
            assert json.loads(request("POST", "/api/diagnose", {})[1])["ok"]
            assert not runner.exec_calls
            assert request("POST", "/api/run", payload)[0] == 202
            assert started.wait(5)
            assert json.loads(request("GET", "/api/state")[1])["current"]["status"] == "running"
            assert request("POST", "/api/run", payload)[0] == 409
            release.set()
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                state = json.loads(request("GET", "/api/state")[1])
                if state["current"]["status"] != "running":
                    break
                time.sleep(.01)
            assert state["current"]["status"] == "succeeded"
            row, = state["runs"]
            assert (row["app"], row["model"], row["input_tokens"], row["output_tokens"]) == (
                "bridge-console", "sample", 12, 4)
            args = runner.exec_calls[0][0]
            assert args[args.index("--model") + 1] == "sample"
            path = "/api/result/" + state["current"]["id"]
            assert json.loads(request("GET", path)[1])["text"] == "private answer"
            assert b"private" not in (data_directory() / "activity.sqlite3").read_bytes()
            backend = make_backend(tmp_path, FakeCodexRunner(exec_exit_code=1))
            result = LocalAgentBridge([backend]).run(AgentRunRequest(
                app_id="other-app", prompt="external", workspace=tmp_path / "other"
            ), backend_id="codex_cli")
            assert not result.ok
            assert recent_runs()[0]["failure"] == result.failure_code
            assert recent_runs()[0]["app"] == "other-app"
        finally:
            release.set()
            server.shutdown()
