import http.server
import json
import os
import threading
from typing import Any, Dict
from monitoring.audit import get_events_by_run, get_run, list_runs_with_steps
from runtime.orchestrator import CrewOrchestrator
from utils.logger import get_logger

logger = get_logger("monitoring.web_ui")

# The dashboard has no login, so it must only ever be reachable from this machine
HOST = "127.0.0.1"

STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
# Fixed list: request paths are never turned into file paths
STATIC_FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/vendor/marked.js": ("vendor/marked-18.4.4.umd.js", "text/javascript; charset=utf-8"),
    "/vendor/purify.js": ("vendor/purify-3.5.2.min.js", "text/javascript; charset=utf-8"),
}

SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
        "img-src 'self' data:; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
    "Cross-Origin-Resource-Policy": "same-origin",
    "Cache-Control": "no-store",
}


class RunState:
    """The one crew run the dashboard may have in progress. Safe across threads."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._run_id = None
        self._running = False

    def snapshot(self) -> Dict[str, Any]:
        with self._lock:
            return {"run_id": self._run_id, "status": "running" if self._running else "idle"}

    def try_start(self) -> bool:
        with self._lock:
            if self._running:
                return False
            self._running = True
            self._run_id = None
            return True

    def set_run_id(self, run_id: str) -> None:
        with self._lock:
            self._run_id = run_id

    def finish(self) -> None:
        with self._lock:
            self._running = False


run_state = RunState()


class DashboardHTTPHandler(http.server.BaseHTTPRequestHandler):
    # Drops connections that never send a request
    timeout = 10
    server_version = "crewctl"
    sys_version = ""

    def log_message(self, format, *args):
        # Suppress standard request logging to keep console clean
        pass

    def _allowed_hosts(self) -> set:
        port = self.server.server_address[1]
        return {f"localhost:{port}", f"127.0.0.1:{port}"}

    def _send(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        for name, value in SECURITY_HEADERS.items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def _send_json(self, status: int, data: Any) -> None:
        self._send(status, json.dumps(data).encode("utf-8"), "application/json")

    def _handle(self, action) -> None:
        # A foreign Host means another site's name was pointed at this machine
        # (DNS rebinding) to read the dashboard through the user's browser.
        if self.headers.get("Host") not in self._allowed_hosts():
            self._send_json(403, {"error": "Forbidden"})
            return
        try:
            action()
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as e:
            logger.error(f"Dashboard request {self.command} failed: {e}")
            self._send_json(500, {"error": "Internal error. See the terminal for details."})

    def do_GET(self):
        self._handle(self._get)

    def do_POST(self):
        self._handle(self._post)

    def _get(self) -> None:
        path = self.path.split("?", 1)[0]
        if path in STATIC_FILES:
            filename, content_type = STATIC_FILES[path]
            with open(os.path.join(STATIC_DIR, filename), "rb") as f:
                self._send(200, f.read(), content_type)
        elif path == "/api/runs":
            self._send_json(200, list_runs_with_steps(limit=100))
        elif path == "/api/active_run":
            self._send_json(200, run_state.snapshot())
        elif path.startswith("/api/runs/"):
            run_id = path[len("/api/runs/"):]
            run = get_run(run_id)
            if run is None:
                self._send_json(404, {"error": "Run not found"})
            else:
                self._send_json(200, {"run": run, "events": get_events_by_run(run_id)})
        else:
            self._send_json(404, {"error": "Not found"})

    def _post(self) -> None:
        # Browsers always send Origin with a POST, so a request started by
        # another website is recognised and refused here.
        if self.headers.get("Origin") not in {f"http://{h}" for h in self._allowed_hosts()}:
            self._send_json(403, {"error": "Forbidden"})
            return
        if self.path != "/api/run":
            self._send_json(404, {"error": "Not found"})
            return
        if not run_state.try_start():
            self._send_json(409, {"error": "A crew run is already in progress."})
            return

        try:
            orchestrator = CrewOrchestrator(config_dir=".")
            run_state.set_run_id(orchestrator.run_id)
            threading.Thread(target=self._run_crew, args=(orchestrator,)).start()
        except Exception:
            run_state.finish()
            raise
        self._send_json(200, {"run_id": orchestrator.run_id, "status": "running"})

    @staticmethod
    def _run_crew(orchestrator: CrewOrchestrator) -> None:
        try:
            orchestrator.run_crew()
        except Exception as e:
            logger.error(f"Error during background crew execution: {e}")
        finally:
            run_state.finish()


class DashboardServer(http.server.ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 64


def start_ui_server(port: int = 8000):
    with DashboardServer((HOST, port), DashboardHTTPHandler) as httpd:
        print("\n==================================================")
        print("🚀 Enterprise Agent Web Dashboard is running at:")
        print(f"   👉 http://localhost:{httpd.server_address[1]}")
        print("   Tools that need approval ask for it in this terminal.")
        print("==================================================\n")
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            print("\nStopping web dashboard server...")
