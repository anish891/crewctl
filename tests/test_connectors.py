import http.server
import json
import threading

import pytest

import utils.net
from connectors.base import ToolContext
from connectors.rest_auto import RESTAutoConnector
from connectors.web_search import WebSearchConnector, _html_to_text
from memory.knowledge import KnowledgeMemory
from memory.loaders import confluence_loader
from memory.vector_store import get_embedding
from runtime.llm_router import get_llm
from security import secrets


@pytest.fixture
def server():
    """A local web server that records the requests it receives."""
    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def _answer(self):
            body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            httpd.requests.append((self.command, self.path, dict(self.headers), body))
            if self.path.startswith("/redirect"):
                self.send_response(302)
                self.send_header("Location", "/elsewhere")
            else:
                self.send_response(500 if "fail" in self.path else 200)
            self.end_headers()
            self.wfile.write(b"INTERNAL")
        do_GET = do_POST = _answer

    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    httpd.requests = []
    httpd.url = f"http://127.0.0.1:{httpd.server_port}"
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield httpd
    httpd.shutdown()
    httpd.server_close()


@pytest.mark.parametrize("ip,public", [
    ("8.8.8.8", True), ("127.0.0.1", False), ("10.0.0.1", False), ("192.168.1.1", False),
    ("169.254.169.254", False), ("::1", False), ("::ffff:127.0.0.1", False), ("0.0.0.0", False), ("fe80::1%en0", False),
])
def test_public_ip(ip, public):
    assert utils.net.is_public_ip(ip) is public


def test_scraper_refuses_internal_addresses(server):
    for url in (server.url, server.url.replace("127.0.0.1", "localhost"), "file:///etc/hosts", "ftp://x/"):
        out = WebSearchConnector().scrape_page(url)
        assert "Failed to fetch" in out and "INTERNAL" not in out
    assert server.requests == []


def test_scraper_checks_redirect_targets(server, monkeypatch):
    checks = iter([True, False])
    monkeypatch.setattr(utils.net, "is_public_ip", lambda _: next(checks))
    # Closing after each response makes the redirect open a new connection
    out = WebSearchConnector().scrape_page(server.url + "/redirect")
    assert "Failed to fetch" in out and [r[1] for r in server.requests] == ["/redirect"]


def test_scraper_limits_size(server, monkeypatch):
    monkeypatch.setattr(utils.net, "is_public_ip", lambda _: True)
    monkeypatch.setattr(utils.net, "MAX_BYTES", 3)
    out = WebSearchConnector().scrape_page(server.url)
    assert "INT" in out and "INTERNAL" not in out


def test_html_to_text_drops_unclosed_tags():
    assert _html_to_text("<p>a &amp; b</p><script>x()</script> <img src=x onerror=alert(1) ") == "a & b"
    assert _html_to_text("3 < 5 and 7 > 2") == "3 < 5 and 7 > 2"


def rest_tools(workspace, policy, url, config=None):
    param = {"name": "id", "in": "path", "required": True, "schema": {"type": "string"}}
    spec = {"servers": [{"url": url}], "paths": {
        "/{id}": {"get": {"operationId": "get", "parameters": [param]},
                  "post": {"operationId": "post", "parameters": [param], "requestBody": {"content": {
                      "application/json": {"schema": {"type": "object", "properties": {"n": {"type": "integer"}}}}}}}},
    }}
    (workspace / "spec.json").write_text(json.dumps(spec))
    tools = RESTAutoConnector("api", config or {}, "spec.json").from_openapi()
    for t in tools:
        t.context = ToolContext(agent_role="tester")
    return tools


def test_rest_connector_works_and_keeps_base_path(workspace, policy, server, monkeypatch):
    monkeypatch.setenv("API_TOKEN", "abc")
    get, post = rest_tools(workspace, policy, server.url + "/api/v1", {"auth": "env:API_TOKEN"})
    assert "INTERNAL" in get._run(id="7")
    command, path, headers, _ = server.requests[-1]
    assert (command, path, headers["Authorization"]) == ("GET", "/api/v1/7", "Bearer abc")

    monkeypatch.setattr("builtins.input", lambda _: "n")
    assert post._run(id="7", n=1).startswith("Permission Denied")
    monkeypatch.setattr("builtins.input", lambda _: "y")
    post._run(id="7", n=1)
    assert json.loads(server.requests[-1][3]) == {"n": 1}


def test_rest_path_values_cannot_leave_their_segment(workspace, policy, server):
    get, _ = rest_tools(workspace, policy, server.url + "/api/v1")
    for value in ("/evil.test/x", "../admin", "a?b=c", "a#b"):
        get._run(id=value)
        assert server.requests[-1][1].startswith("/api/v1/") and server.requests[-1][1].count("/") == 3
        assert "?" not in server.requests[-1][1]
    count = len(server.requests)
    assert "Error" in get._run(id="..")
    assert len(server.requests) == count


def test_rest_does_not_follow_redirects(workspace, policy, server, monkeypatch):
    monkeypatch.setattr("time.sleep", lambda _: None)
    get, _ = rest_tools(workspace, policy, server.url)
    assert "redirect" in get._run(id="redirect")
    assert all(r[1] == "/redirect" for r in server.requests)


def test_failed_writes_are_not_repeated(workspace, policy, server, monkeypatch):
    monkeypatch.setattr("time.sleep", lambda _: None)
    monkeypatch.setattr("builtins.input", lambda _: "y")
    get, post = rest_tools(workspace, policy, server.url)
    get._run(id="fail")
    assert len(server.requests) == 3
    post._run(id="fail")
    assert len(server.requests) == 4


def test_loader_resolves_token_reference(monkeypatch):
    seen = []

    class Response:
        raise_for_status = lambda self: None
        json = lambda self: {"results": []}
    monkeypatch.setattr(confluence_loader.requests, "get", lambda url, **kw: seen.append(kw["headers"]["Authorization"]) or Response())
    with pytest.raises(ValueError, match="No access token"):
        confluence_loader.load_confluence_space("IT", "https://wiki.example", "env:CONFLUENCE_TOKEN")
    monkeypatch.setenv("CONFLUENCE_TOKEN", "real")
    confluence_loader.load_confluence_space("IT", "https://wiki.example", "env:CONFLUENCE_TOKEN")
    assert seen == ["Bearer real"]


def test_documented_key_names_work(monkeypatch):
    monkeypatch.setenv("ALPHAVANTAGE_API_KEY", "k")
    connector = WebSearchConnector()
    connector.authenticate()
    assert connector.alpha_vantage_key == "k"


def test_secrets_backend_setting_is_used(monkeypatch):
    monkeypatch.setattr(secrets, "_fetch_from_vault", lambda key: f"vault:{key}")
    assert secrets.get_secret("SOME_NAME") is None
    secrets.configure_backend("vault")
    assert secrets.get_secret("SOME_NAME") == "vault:SOME_NAME"
    with pytest.raises(ValueError):
        secrets.configure_backend("vualt")


def test_llm_never_switches_provider_or_host(monkeypatch):
    monkeypatch.setenv("AZURE_OPENAI_API_KEY", "k")
    monkeypatch.setenv("OPENAI_API_KEY", "k")
    with pytest.raises(ValueError, match="AZURE_OPENAI_ENDPOINT"):
        get_llm("azure/gpt-4o")
    with pytest.raises(ValueError, match="ANTHROPIC_API_KEY"):
        get_llm("anthropic/claude-3-5-sonnet-20241022")
    with pytest.raises(ValueError, match="Unknown"):
        get_llm("nope/model")
    monkeypatch.setenv("AZURE_OPENAI_ENDPOINT", "https://mine.example")
    assert get_llm("azure/gpt-4o")


def test_local_embedding_reflects_shared_words():
    def similarity(a, b):
        return sum(x * y for x, y in zip(get_embedding(a), get_embedding(b)))
    assert similarity("VPN error 403", "VPN error 403 fix") > 0.8
    assert similarity("VPN error 403", "dental plan coverage") < 0.2


def test_index_search_and_incremental_updates(workspace):
    (workspace / "vpn.txt").write_text("VPN error 403 means the group is missing. " * 30)
    (workspace / "hr.txt").write_text("The dental plan covers 1500 dollars per member.")
    (workspace / "memory.yaml").write_text(
        "memory:\n  knowledge:\n    sources:\n      - {type: text, path: vpn.txt}\n      - {type: text, path: hr.txt}\n")
    first = KnowledgeMemory("t").ingest_all()
    assert len(first["indexed"]) == 2 and not first["failed"]
    assert len(KnowledgeMemory("t").ingest_all()["skipped"]) == 2
    hits = KnowledgeMemory("t").retrieve("dental plan", top_k=1)
    assert hits[0]["title"] == "hr.txt" and 0 < hits[0]["score"] <= 1

    # Another embedding method needs its own index, never the existing vectors
    (workspace / "memory.yaml").write_text((workspace / "memory.yaml").read_text() + "    chunk_size: 256\n")
    assert len(KnowledgeMemory("t").ingest_all()["indexed"]) == 2
