"""The bearer middleware judges the path the router dispatches on, not request.url.

request.url is rebuilt from the Host header. Before Starlette 1.0.1 a Host such as
"127.0.0.1:8420/health?" made request.url.path read "/health", which is exempt, while the
router served /mcp (CVE-2026-48710). Tested through build_app() with the real transport.
"""

import pytest
from starlette.datastructures import URL
from starlette.requests import Request
from starlette.testclient import TestClient

import obsidian_vault_mcp.auth as auth
import obsidian_vault_mcp.config as config
import obsidian_vault_mcp.server as server
from obsidian_vault_mcp.rate_limit import reset_rate_limits

TOKEN = "test-token-12345"
LIST = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
HEADERS = {"Accept": "application/json, text/event-stream"}


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    # The MCP session manager runs once per process object, hence one client per module.
    patch = pytest.MonkeyPatch()
    vault = tmp_path_factory.mktemp("vault")
    patch.setattr(config, "VAULT_PATH", vault)
    patch.setattr(server, "VAULT_PATH", vault)
    patch.setattr(server, "VAULT_MCP_TOKEN", TOKEN)
    patch.setattr(auth, "VAULT_MCP_TOKEN", TOKEN)
    patch.setattr(server.mcp, "_session_manager", None)
    reset_rate_limits()
    with TestClient(server.build_app(), base_url="http://127.0.0.1:8420") as test_client:
        yield test_client
    patch.setattr(server.mcp, "_session_manager", None)
    patch.undo()


def test_control_the_transport_answers_with_the_token(client):
    response = client.post("/mcp", json=LIST, headers={**HEADERS, "Authorization": f"Bearer {TOKEN}"})
    assert response.status_code == 200
    assert response.json()["result"]["tools"]


@pytest.mark.parametrize("path", ["/mcp", "/"])
@pytest.mark.parametrize("poisoned", ["/health", "/upload/x", "/download/x", "/oauth/token"])
def test_a_poisoned_request_url_does_not_exempt_the_transport(client, monkeypatch, poisoned, path):
    """Independent of the installed Starlette: request.url lies, the verdict must not change."""
    monkeypatch.setattr(Request, "url", property(lambda self: URL(f"http://127.0.0.1{poisoned}")))
    response = client.post(path, json=LIST, headers=HEADERS)
    assert response.status_code == 401
    assert "result" not in response.json()


@pytest.mark.parametrize(
    "host",
    ["127.0.0.1:8420/health?x=", "127.0.0.1:8420/health#", "localhost:8420/upload/x?", "[::1]:8420/health?"],
)
@pytest.mark.parametrize("path", ["/mcp", "/"])
def test_a_malformed_host_header_does_not_exempt_the_transport(client, host, path):
    response = client.post(path, json=LIST, headers={**HEADERS, "Host": host})
    assert response.status_code == 401


@pytest.mark.parametrize("path", ["/health%3F/x", "/health%23/x", "/oauth/token%3F/x"])
def test_an_encoded_delimiter_is_not_an_exempt_path(client, path):
    assert client.get(path).status_code == 401


def test_health_stays_exempt(client):
    assert client.get("/health").status_code == 200
    assert client.get("/health?probe=1").status_code == 200
