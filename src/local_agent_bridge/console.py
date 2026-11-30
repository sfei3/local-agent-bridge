"""Browser console for a single local user. Start with python -m local_agent_bridge.console."""

from __future__ import annotations

import argparse
import json
import re
import secrets
import sqlite3
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from . import AgentRunRequest, CodexCLIBackend, LocalAgentBridge
from .activity import data_directory, initialize_history, recent_runs
from .safety import ensure_plain_directory_path, sanitize_diagnostic_text


class Console:
    def __init__(self) -> None:
        initialize_history()
        self.workspaces = ensure_plain_directory_path(data_directory() / "workspaces", create=True)
        self.lock = threading.Lock()
        self.current: dict = {}
        self.output = ""
        self.results = {}
        self.cancel_event = threading.Event()
        self.models = self.backend().bundled_models()

    def backend(self, model: str = "") -> CodexCLIBackend:
        return CodexCLIBackend(model=model or None, allowed_workspace_roots=[self.workspaces])

    def submit(self, prompt: str, model: str, research: bool) -> bool:
        with self.lock:
            if self.current.get("status") == "running":
                return False
            self.cancel_event = threading.Event()
            run_id = uuid4().hex
            self.current = dict(id=run_id, status="running", started=time.time(), model=model)
            self.output = ""
            threading.Thread(target=self.execute, args=(run_id, prompt, model, research)).start()
            return True

    def cancel(self, run_id: str) -> bool:
        with self.lock:
            if self.current.get("id") != run_id or self.current.get("status") != "running":
                return False
            self.cancel_event.set()
            self.current["cancelling"] = True
            return True

    def execute(self, run_id: str, prompt: str, model: str, research: bool) -> None:
        started = time.monotonic()
        try:
            backend = self.backend(model)
            backend.cancel_event = self.cancel_event
            bridge = LocalAgentBridge([backend])
            with TemporaryDirectory(dir=self.workspaces) as workspace:
                result = bridge.run(AgentRunRequest(
                    app_id="bridge-console", prompt=prompt, workspace=Path(workspace),
                    request_id=run_id, timeout_seconds=300,
                    internet_mode="live_research" if research else "disabled",
                ), backend_id="codex_cli")
            status = "succeeded" if result.ok else "failed"
            output = result.final_text if result.ok else result.error_message
            failure = result.failure_code
        except Exception as exc:
            status, failure = "failed", "console_error"
            output = sanitize_diagnostic_text(exc)[:2000]
        with self.lock:
            if failure == "cancelled":
                status, failure, output = "cancelled", "cancelled", "已取消本次调用。"
            self.output = output or ""
            self.results[run_id] = (self.output[:150000], self.current["started"])
            if len(self.results) > 16:
                del self.results[next(iter(self.results))]
            self.current.update(status=status, failure=failure, duration=time.monotonic() - started)


class ConsoleServer(ThreadingHTTPServer):
    def __init__(self, port: int, console: Console):
        self.session_token = secrets.token_urlsafe(32)
        self.console = console
        super().__init__(("127.0.0.1", port), Handler)
        self.authority = f"127.0.0.1:{self.server_port}"


ASSETS = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/console.js": ("console.js", "text/javascript; charset=utf-8"),
    "/console.css": ("console.css", "text/css; charset=utf-8"),
}


class Handler(BaseHTTPRequestHandler):
    server: ConsoleServer
    timeout = 15

    def handle(self) -> None:
        try:
            super().handle()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            # Browsers may discard a speculative connection or cancel a refresh.
            pass

    def respond(self, status: int, body: bytes, mime: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'; "
                         "object-src 'none'; base-uri 'none'; form-action 'none'")
        self.end_headers()
        self.wfile.write(body)

    def json(self, status: int, value: object) -> None:
        self.respond(status, json.dumps(value, ensure_ascii=True).encode(), "application/json")

    def local_request(self) -> bool:
        if self.path.startswith("/api/") and not secrets.compare_digest(self.headers.get("X-Bridge-Token", ""), self.server.session_token):
            self.json(403, {"error": "请刷新本机控制台。"})
            return False
        if self.headers.get("Host") == self.server.authority:
            return True
        self.json(403, {"error": "请使用启动时显示的本机地址。"})
        return False

    def do_GET(self) -> None:
        if not self.local_request():
            return
        console = self.server.console
        if self.path in ASSETS:
            filename, mime = ASSETS[self.path]
            body = files(__package__).joinpath("web", filename).read_bytes()
            if self.path == "/":
                body = body.replace(b"__SESSION_TOKEN__",self.server.session_token.encode())
            self.respond(200, body, mime)
        elif self.path == "/api/state":
            with console.lock:
                current = console.current.copy()
                retained = [{"id": k, "started": v[1]} for k,v in reversed(console.results.items())]
            try:
                runs = recent_runs()
            except sqlite3.Error:
                self.json(503, {"error": "暂时无法读取本机调用记录。"})
                return
            self.json(200, dict(current=current, runs=runs, models=console.models, retained=retained, port=self.server.server_port))
        elif self.path.startswith("/api/result/"):
            with console.lock:
                result = console.results.get(self.path.rsplit("/", 1)[1])
            if result is not None:
                self.json(200, {"text": result[0]})
            else:
                self.json(404, {"error": "该结果已更新。"})
        else:
            self.json(404, {"error": "页面不存在。"})

    def do_POST(self) -> None:
        if not self.local_request():
            return
        if self.headers.get("Origin") != "http://" + self.server.authority:
            self.json(403, {"error": "请从本机控制台操作。"})
            return
        if self.headers.get_content_type() != "application/json":
            self.json(415, {"error": "请求格式错误。"})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 65536:
                raise ValueError()
            values = json.loads(self.rfile.read(length))
            if not isinstance(values, dict):
                raise ValueError()
        except (ValueError, RecursionError):
            self.json(400, {"error": "请求为空、过大或格式错误。"})
            return
        console = self.server.console
        if self.path == "/api/diagnose":
            report = LocalAgentBridge([console.backend()]).diagnose("codex_cli")
            self.json(200, report.to_dict())
        elif self.path == "/api/cancel":
            accepted = console.cancel(values.get("id"))
            self.json(202 if accepted else 409, {"accepted": True} if accepted else {"error": "本次调用已结束。"})
        elif self.path == "/api/run":
            prompt, model, research = (values.get(k) for k in ("prompt", "model", "research"))
            if (not isinstance(prompt, str) or not 0 < len(prompt.strip()) <= 8000
                    or not isinstance(model, str) or (model and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}", model))
                    or type(research) is not bool):
                self.json(400, {"error": "请检查提示词和模型 ID。"})
            elif console.submit(prompt.strip(), model, research):
                self.json(202, {"accepted": True})
            else:
                self.json(409, {"error": "控制台已有调用正在运行。"})
        else:
            self.json(404, {"error": "接口不存在。"})

    def log_message(self, format: str, *args: object) -> None:
        pass


def main() -> None:
    parser = argparse.ArgumentParser(description="Local Agent Bridge console")
    parser.add_argument("--port", type=int, default=None)
    parser.add_argument("--open", action="store_true", help="open in the default browser")
    args = parser.parse_args()
    console = Console()
    try:
        server = ConsoleServer(8765 if args.port is None else args.port, console)
    except OSError:
        if args.port is not None:
            raise
        server = ConsoleServer(0, console)
    with server:
        url = "http://" + server.authority
        print(f"Local Agent Bridge  {url}   (Ctrl+C to stop)", flush=True)
        if args.open:
            webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
