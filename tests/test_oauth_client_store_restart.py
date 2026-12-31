"""A registration right after a restart must not drop the clients already on disk.

oauth_register wrote the store without reading it first. When it was the first OAuth
request of the process, the file was replaced by the new client alone. Every restart here
is a new Python process running build_app(), not a reset of module state.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "src"
REDIRECT = "https://claude.example/callback"

CHILD = """
import json, sys
from starlette.testclient import TestClient
from obsidian_vault_mcp.server import build_app

answers = []
with TestClient(build_app(), base_url="http://127.0.0.1:8420") as client:
    for method, path, kwargs in json.loads(sys.stdin.read()):
        response = client.request(method, path, follow_redirects=False, **kwargs)
        try:
            body = response.json()
        except ValueError:
            body = None
        answers.append([response.status_code, body])
print("ANSWERS" + json.dumps(answers))
"""


class Server:
    """One vault and one client store; every call to run() is a separate server process."""

    def __init__(self, root: Path):
        self.store = root / "state" / "oauth_registered_clients.json"
        self.vault = root / "vault"
        self.vault.mkdir()

    def run(self, *requests, persist=True):
        env = {k: os.environ[k] for k in ("PATH", "SYSTEMROOT", "TEMP", "TMP") if k in os.environ}
        env.update(
            PYTHONPATH=str(SRC),
            HOME=str(self.vault.parent),
            USERPROFILE=str(self.vault.parent),
            VAULT_PATH=str(self.vault),
            VAULT_MCP_TOKEN="test-token-12345",
            VAULT_OAUTH_AUTH_USERNAME="tester",
            VAULT_OAUTH_AUTH_PASSWORD="test-password",
            VAULT_OAUTH_PERSIST_REGISTERED_CLIENTS="1" if persist else "0",
            VAULT_OAUTH_REGISTERED_CLIENT_STORE_PATH=str(self.store),
            VAULT_SEMANTIC_SEARCH_ENABLED="0",
        )
        result = subprocess.run(
            [sys.executable, "-c", CHILD],
            input=json.dumps(requests),
            env=env,
            cwd=self.vault.parent,
            capture_output=True,
            text=True,
            timeout=120,
        )
        assert result.returncode == 0, result.stderr
        line = next(l for l in result.stdout.splitlines() if l.startswith("ANSWERS"))
        return json.loads(line[len("ANSWERS"):])

    def stored(self):
        return json.loads(self.store.read_text(encoding="utf-8"))


def register(path="/oauth/register", **body):
    return ["POST", path, {"json": {"redirect_uris": [REDIRECT], **body}}]


def authorize(client_id):
    return [
        "GET",
        "/oauth/authorize",
        {
            "params": {
                "response_type": "code",
                "client_id": client_id,
                "redirect_uri": REDIRECT,
                "code_challenge": "a" * 43,
                "code_challenge_method": "S256",
            }
        },
    ]


@pytest.fixture
def server(tmp_path):
    return Server(tmp_path)


@pytest.mark.parametrize("path", ["/oauth/register", "/register", "/mcp/oauth/register"])
def test_registering_first_after_a_restart_keeps_the_stored_clients(server, path):
    [[status, first]] = server.run(register(token_endpoint_auth_method="none"))
    assert status == 201
    before = server.stored()
    assert set(before) == {first["client_id"]}

    [[status, second]] = server.run(register(path))
    assert status == 201

    after = server.stored()
    assert set(after) == {first["client_id"], second["client_id"]}
    assert after[first["client_id"]] == before[first["client_id"]]

    # The older client can still log in after another restart; an unknown one cannot.
    known, newer, unknown = server.run(
        authorize(first["client_id"]), authorize(second["client_id"]), authorize("vault-mcp-unknown")
    )
    assert (known[0], newer[0], unknown[0]) == (200, 200, 401)


def test_a_refused_registration_after_a_restart_leaves_the_store_alone(server):
    server.run(register())
    before = server.store.read_bytes()
    answers = server.run(
        ["POST", "/oauth/register", {"json": {}}],
        ["POST", "/oauth/register", {"json": {"redirect_uris": "x"}}],
        ["POST", "/oauth/register", {"content": "not json"}],
    )
    assert [status for status, _ in answers] == [400, 400, 400]
    assert server.store.read_bytes() == before


def test_without_persistence_the_store_is_neither_read_nor_written(server):
    [[_, first]] = server.run(register())
    before = server.store.read_bytes()
    created, old = server.run(register(), authorize(first["client_id"]), persist=False)
    assert (created[0], old[0]) == (201, 401)
    assert server.store.read_bytes() == before
