import http.client
import json
import socket
import threading
import time

import pytest

import monitoring.web_ui as web_ui
from monitoring import audit


@pytest.fixture
def server(monkeypatch):
    monkeypatch.setattr(web_ui, "run_state", web_ui.RunState())
    httpd = web_ui.DashboardServer((web_ui.HOST, 0), web_ui.DashboardHTTPHandler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield httpd
    httpd.shutdown()
    httpd.server_close()


def request(server, method, path, headers=None):
    conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
    conn.request(method, path, headers=headers or {})
    res = conn.getresponse()
    body = res.read()
    conn.close()
    return res.status, dict(res.getheaders()), body


def test_only_local_and_with_security_headers(server):
    assert server.server_address[0] == "127.0.0.1"
    for path in ("/", "/app.js", "/style.css", "/vendor/marked.js", "/vendor/purify.js", "/api/runs", "/nope"):
        status, headers, _ = request(server, "GET", path)
        assert status == (404 if path == "/nope" else 200)
        assert "frame-ancestors 'none'" in headers["Content-Security-Policy"]
        assert "unsafe" not in headers["Content-Security-Policy"]
        assert headers["X-Content-Type-Options"] == "nosniff"


def test_foreign_host_and_origin_are_refused(server, monkeypatch):
    monkeypatch.setattr(web_ui, "CrewOrchestrator", lambda **k: pytest.fail("run was started"))
    assert request(server, "GET", "/api/runs", {"Host": "evil.example"})[0] == 403
    for headers in ({}, {"Origin": "https://evil.example"}, {"Origin": "null"}):
        assert request(server, "POST", "/api/run", headers)[0] == 403


def test_only_one_run_starts(server, monkeypatch):
    started, release = [], threading.Event()

    class FakeOrchestrator:
        run_id = "r1"

        def __init__(self, config_dir):
            time.sleep(0.05)  # widen the window for a race

        def run_crew(self):
            started.append(1)
            release.wait(5)

    monkeypatch.setattr(web_ui, "CrewOrchestrator", FakeOrchestrator)
    origin = {"Origin": f"http://127.0.0.1:{server.server_port}"}
    codes = []
    threads = [threading.Thread(target=lambda: codes.append(request(server, "POST", "/api/run", origin)[0])) for _ in range(8)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(codes) == [200] + [409] * 7 and len(started) == 1
    release.set()
    for _ in range(50):
        if web_ui.run_state.snapshot()["status"] == "idle":
            break
        time.sleep(0.05)
    assert web_ui.run_state.snapshot()["status"] == "idle"


def test_failed_start_can_be_retried_and_hides_details(server, monkeypatch):
    def broken(**_):
        raise RuntimeError("secret detail")
    monkeypatch.setattr(web_ui, "CrewOrchestrator", broken)
    status, _, body = request(server, "POST", "/api/run", {"Origin": f"http://localhost:{server.server_port}"})
    assert status == 500 and b"secret detail" not in body
    assert web_ui.run_state.snapshot()["status"] == "idle"


def test_idle_connection_does_not_block(server):
    with socket.create_connection(("127.0.0.1", server.server_port)):
        assert request(server, "GET", "/api/active_run")[0] == 200


def test_run_totals_and_final_status(server):
    base = {"run_id": "totals", "crew_name": "Crew"}
    audit.log_audit_record({**base, "agent_name": "Orchestrator", "task": "Orchestration Initializing"})
    audit.log_audit_record({**base, "agent_name": "A", "task": "t", "tokens_in": 100, "tokens_out": 50, "status": "done"})
    audit.log_audit_record({**base, "agent_name": "Orchestrator", "task": "Orchestration Finished", "status": "completed", "tokens_in": 100, "tokens_out": 50, "tool_output": "R"})
    runs = json.loads(request(server, "GET", "/api/runs")[2])
    run = next(r for r in runs if r["run_id"] == "totals")
    assert (run["steps_count"], run["total_tokens"], run["status"], run["crew_name"]) == (1, 150, "completed", "Crew")
    detail = json.loads(request(server, "GET", "/api/runs/totals")[2])
    assert detail["run"]["status"] == "completed" and detail["run"]["final_output"] == "R" and len(detail["events"]) == 1
    assert request(server, "GET", "/api/runs/unknown")[0] == 404
