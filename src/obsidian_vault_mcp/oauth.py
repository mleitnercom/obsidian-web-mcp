"""OAuth 2.0 authorization code flow with PKCE for Claude app MCP integration.

Claude's MCP connector uses the full OAuth authorization code flow:
1. Discovers metadata at /.well-known/oauth-authorization-server
2. Dynamically registers at /oauth/register (or uses pre-configured credentials)
3. Redirects user's browser to /oauth/authorize
4. Server validates single-user auth policy and redirects back with an auth code
5. Claude exchanges the code at /oauth/token for a bearer token
6. Claude uses the bearer token on all MCP requests

The authorization step can optionally require a simple single-user login
before issuing an auth code. When no auth username/password are configured,
the server falls back to auto-approve mode for compatibility.
"""

import html
import hashlib
import hmac
import json
import logging
import secrets
import threading
import time
from urllib.parse import urlencode

from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse
from starlette.routing import Route

from . import config

logger = logging.getLogger(__name__)

# In-memory store for authorization codes (short-lived)
# Maps code -> {client_id, redirect_uri, code_challenge, code_challenge_method, expires_at}
_auth_codes: dict[str, dict] = {}

# In-memory dynamic client registrations
# Maps client_id -> {client_secret, redirect_uris, created_at}
_registered_clients: dict[str, dict] = {}
_registered_clients_loaded = False
_registered_clients_lock = threading.Lock()
_SESSION_COOKIE_NAME = "vault_mcp_oauth_session"
_SESSION_TTL_SECONDS = 3600


def _hash_client_secret(secret: str) -> str:
    """Derive a stable hash for persisted dynamic client secrets."""
    return hashlib.sha256(secret.encode("utf-8")).hexdigest()


def _client_secret_matches(candidate: str, client: dict) -> bool:
    """Check a presented client secret against a registered client record."""
    stored_secret = client.get("client_secret")
    stored_hash = client.get("client_secret_hash")

    if isinstance(stored_secret, str):
        return hmac.compare_digest(candidate, stored_secret)
    if isinstance(stored_hash, str):
        return hmac.compare_digest(_hash_client_secret(candidate), stored_hash)
    return False


def _client_token_auth_method(client: dict) -> str:
    """Return the registered token auth method for a client."""
    method = client.get("token_endpoint_auth_method", "client_secret_post")
    if method in {"none", "client_secret_post"}:
        return method
    return "client_secret_post"

# Clean up expired codes periodically
def _cleanup_codes():
    now = time.time()
    expired = [k for k, v in _auth_codes.items() if v["expires_at"] < now]
    for k in expired:
        del _auth_codes[k]


def _cleanup_registered_clients() -> None:
    """Expire old dynamic client registrations and cap total retained clients."""
    changed = False
    now = time.time()
    if config.REGISTERED_CLIENT_TTL_SECONDS > 0:
        expired = [
            client_id
            for client_id, data in _registered_clients.items()
            if (now - data.get("created_at", now)) > config.REGISTERED_CLIENT_TTL_SECONDS
        ]
        for client_id in expired:
            del _registered_clients[client_id]
            changed = True

    while len(_registered_clients) >= config.MAX_REGISTERED_CLIENTS and _registered_clients:
        oldest_client_id = min(
            _registered_clients,
            key=lambda client_id: _registered_clients[client_id].get("created_at", 0.0),
        )
        del _registered_clients[oldest_client_id]
        changed = True

    if changed:
        _persist_registered_clients()


def _serialize_registered_clients() -> dict[str, dict]:
    """Convert in-memory client registrations to JSON-safe payloads."""
    return {
        client_id: {
            "client_secret_hash": data["client_secret_hash"],
            "redirect_uris": sorted(data.get("redirect_uris", [])),
            "allow_client_credentials": bool(data.get("allow_client_credentials", False)),
            "token_endpoint_auth_method": _client_token_auth_method(data),
            "created_at": float(data.get("created_at", time.time())),
        }
        for client_id, data in _registered_clients.items()
    }


def _persist_registered_clients() -> None:
    """Persist dynamic OAuth client registrations to disk when enabled."""
    if not config.VAULT_OAUTH_PERSIST_REGISTERED_CLIENTS:
        return

    store_path = config.VAULT_OAUTH_REGISTERED_CLIENT_STORE_PATH
    store_path.parent.mkdir(parents=True, exist_ok=True)
    payload = _serialize_registered_clients()
    temp_path = store_path.with_suffix(f"{store_path.suffix}.tmp")
    temp_path.write_text(json.dumps(payload, ensure_ascii=True, indent=2), encoding="utf-8")
    temp_path.replace(store_path)
    try:
        store_path.chmod(0o600)
    except OSError:
        logger.warning("Could not set restrictive permissions on %s", store_path)


def _load_registered_clients() -> None:
    """Load persisted dynamic OAuth client registrations once per process."""
    global _registered_clients_loaded
    if _registered_clients_loaded:
        return

    with _registered_clients_lock:
        if _registered_clients_loaded:
            return
        _registered_clients_loaded = True

        if not config.VAULT_OAUTH_PERSIST_REGISTERED_CLIENTS:
            return

        store_path = config.VAULT_OAUTH_REGISTERED_CLIENT_STORE_PATH
        if not store_path.exists():
            return

        try:
            payload = json.loads(store_path.read_text(encoding="utf-8"))
        except Exception as e:
            logger.warning("Failed to load persisted OAuth client registrations: %s", e)
            return

        if not isinstance(payload, dict):
            logger.warning("Ignoring invalid OAuth client store payload at %s", store_path)
            return

        loaded: dict[str, dict] = {}
        migrated_plaintext = False
        for client_id, data in payload.items():
            if not isinstance(client_id, str) or not isinstance(data, dict):
                continue
            client_secret_hash = data.get("client_secret_hash")
            legacy_client_secret = data.get("client_secret")
            redirect_uris = data.get("redirect_uris", [])
            created_at = data.get("created_at", time.time())
            if (
                not isinstance(redirect_uris, list)
                or not all(isinstance(uri, str) and uri for uri in redirect_uris)
            ):
                continue
            if isinstance(client_secret_hash, str):
                secret_hash = client_secret_hash
            elif isinstance(legacy_client_secret, str):
                secret_hash = _hash_client_secret(legacy_client_secret)
                migrated_plaintext = True
            else:
                continue
            if (
                not isinstance(secret_hash, str)
                or not isinstance(redirect_uris, list)
                or not all(isinstance(uri, str) and uri for uri in redirect_uris)
            ):
                continue
            loaded[client_id] = {
                "client_secret_hash": secret_hash,
                "redirect_uris": set(redirect_uris),
                "allow_client_credentials": bool(data.get("allow_client_credentials", False)),
                "token_endpoint_auth_method": (
                    data.get("token_endpoint_auth_method")
                    if data.get("token_endpoint_auth_method") in {"none", "client_secret_post"}
                    else "client_secret_post"
                ),
                "created_at": float(created_at),
            }

        _registered_clients.clear()
        _registered_clients.update(loaded)
        _cleanup_registered_clients()
        if migrated_plaintext:
            _persist_registered_clients()


def _reset_registered_client_store_for_tests() -> None:
    """Test helper to force a fresh persisted-client load in a new scenario."""
    global _registered_clients_loaded
    _registered_clients.clear()
    _registered_clients_loaded = False


def _client_ip(request: Request) -> str:
    """Return the best-effort client IP for rate limiting."""
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


def _oauth_login_enabled() -> bool:
    """Return whether interactive login is required for /oauth/authorize."""
    return bool(config.VAULT_OAUTH_AUTH_USERNAME and config.VAULT_OAUTH_AUTH_PASSWORD)


def _oauth_consent_required() -> bool:
    """Return whether an explicit post-login consent click is required."""
    return _oauth_login_enabled() and config.VAULT_OAUTH_REQUIRE_APPROVAL


def _session_secret() -> str:
    """Return the secret used to sign authorize-session cookies."""
    return config.VAULT_OAUTH_SESSION_SECRET or config.VAULT_OAUTH_CLIENT_SECRET


def _issue_auth_session() -> str:
    """Create a signed session cookie for the single-user authorize flow."""
    timestamp = str(int(time.time()))
    signature = hmac.new(
        _session_secret().encode("utf-8"),
        timestamp.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    return f"{timestamp}.{signature}"


def _has_valid_auth_session(request: Request) -> bool:
    """Validate the signed authorize-session cookie."""
    cookie = request.cookies.get(_SESSION_COOKIE_NAME, "")
    if not cookie or "." not in cookie or not _session_secret():
        return False

    timestamp, signature = cookie.split(".", 1)
    if not timestamp.isdigit():
        return False

    expected = hmac.new(
        _session_secret().encode("utf-8"),
        timestamp.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    if not hmac.compare_digest(signature, expected):
        return False

    issued_at = int(timestamp)
    return (time.time() - issued_at) <= _SESSION_TTL_SECONDS


def _authorize_params_from_request(request: Request, form: dict | None = None) -> dict[str, str]:
    """Collect authorize parameters from either query params or form data."""
    source = form if form is not None else request.query_params
    return {
        "response_type": source.get("response_type", ""),
        "client_id": source.get("client_id", ""),
        "redirect_uri": source.get("redirect_uri", ""),
        "resource": source.get("resource", ""),
        "state": source.get("state", ""),
        "code_challenge": source.get("code_challenge", ""),
        "code_challenge_method": source.get("code_challenge_method", "S256"),
        "approved": source.get("approved", ""),
    }


def _render_login_form(params: dict[str, str], error: str = "") -> HTMLResponse:
    """Render a minimal single-user login form for /oauth/authorize."""
    hidden_inputs = "\n".join(
        f'<input type="hidden" name="{html.escape(key)}" value="{html.escape(value)}">'
        for key, value in params.items()
    )
    error_block = (
        f'<p style="color:#b91c1c;margin-bottom:1rem;">{html.escape(error)}</p>'
        if error
        else ""
    )
    page = f"""<!doctype html>
<html lang="en">
  <head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>Vault MCP Login</title>
  </head>
  <body style="font-family:system-ui,sans-serif;max-width:28rem;margin:3rem auto;padding:0 1rem;">
    <h1 style="margin-bottom:0.5rem;">Vault MCP Login</h1>
    <p style="margin-bottom:1.5rem;">Sign in to approve access to this vault connector.</p>
    {error_block}
    <form method="post" action="/oauth/authorize">
      {hidden_inputs}
      <label style="display:block;margin-bottom:0.75rem;">
        Username
        <input type="text" name="username" autocomplete="username" required
               style="display:block;width:100%;margin-top:0.25rem;padding:0.5rem;">
      </label>
      <label style="display:block;margin-bottom:1rem;">
        Password
        <input type="password" name="password" autocomplete="current-password" required
               style="display:block;width:100%;margin-top:0.25rem;padding:0.5rem;">
      </label>
      <button type="submit" style="padding:0.6rem 1rem;">Continue</button>
    </form>
  </body>
</html>"""
    return HTMLResponse(page, status_code=200)


def _render_approval_form(params: dict[str, str], error: str = "") -> HTMLResponse:
    """Render explicit consent screen after login to prevent silent approvals."""
    hidden_inputs = "\n".join(
        f'<input type="hidden" name="{html.escape(key)}" value="{html.escape(value)}">'
        for key, value in params.items()
        if key != "approved"
    )
    error_block = (
        f'<p style="color:#b91c1c;margin-bottom:1rem;">{html.escape(error)}</p>'
        if error
        else ""
    )
    page = f"""<!doctype html>
<html lang="en">
  <head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>Approve Vault Access</title>
  </head>
  <body style="font-family:system-ui,sans-serif;max-width:32rem;margin:3rem auto;padding:0 1rem;">
    <h1 style="margin-bottom:0.5rem;">Approve Vault Access</h1>
    <p style="margin-bottom:1rem;">Allow this OAuth client to access your Obsidian vault MCP server?</p>
    {error_block}
    <form method="post" action="/oauth/authorize">
      {hidden_inputs}
      <input type="hidden" name="approve" value="allow">
      <button type="submit" style="padding:0.6rem 1rem;">Allow Access</button>
    </form>
  </body>
</html>"""
    return HTMLResponse(page, status_code=200)


def _authorize_redirect_url(params: dict[str, str]) -> str:
    """Rebuild the GET /oauth/authorize URL from preserved request params."""
    return f"/oauth/authorize?{urlencode(params)}"


def _get_registered_client(client_id: str) -> dict | None:
    """Return dynamic or pre-configured client metadata for a client_id."""
    _load_registered_clients()
    _cleanup_registered_clients()

    if client_id in _registered_clients:
        return _registered_clients[client_id]

    if client_id == config.VAULT_OAUTH_CLIENT_ID and config.VAULT_OAUTH_CLIENT_SECRET:
        return {
            "client_secret": config.VAULT_OAUTH_CLIENT_SECRET,
            "redirect_uris": None,
            "allow_client_credentials": True,
            "token_endpoint_auth_method": "client_secret_post",
        }

    return None


def _public_base_url(request: Request) -> str:
    """Return externally reachable base URL for OAuth metadata documents."""
    if config.VAULT_PUBLIC_BASE_URL:
        return config.VAULT_PUBLIC_BASE_URL

    host = request.headers.get("x-forwarded-host", "").split(",", 1)[0].strip()
    if not host:
        host = request.headers.get("host", "").strip()

    proto = request.headers.get("x-forwarded-proto", "").split(",", 1)[0].strip()
    if proto and host:
        return f"{proto}://{host}"

    cf_visitor = request.headers.get("cf-visitor", "")
    if cf_visitor and host:
        try:
            scheme = json.loads(cf_visitor).get("scheme", "").strip()
        except json.JSONDecodeError:
            scheme = ""
        if scheme:
            return f"{scheme}://{host}"

    base_url = str(request.base_url).rstrip("/")
    if base_url.startswith("http://") and host and host not in {"127.0.0.1", "localhost", "[::1]"}:
        return f"https://{host}"
    return base_url


async def oauth_metadata(request: Request) -> JSONResponse:
    """RFC 8414 OAuth authorization server metadata."""
    base_url = _public_base_url(request)
    return JSONResponse({
        "issuer": base_url,
        "authorization_endpoint": f"{base_url}/oauth/authorize",
        "token_endpoint": f"{base_url}/oauth/token",
        "registration_endpoint": f"{base_url}/oauth/register",
        "grant_types_supported": ["authorization_code"],
        "response_types_supported": ["code"],
        "code_challenge_methods_supported": ["S256"],
        "token_endpoint_auth_methods_supported": ["none", "client_secret_post"],
    })


async def oauth_protected_resource_metadata(request: Request) -> JSONResponse:
    """RFC 9728-style protected resource metadata for MCP clients."""
    base_url = _public_base_url(request)
    return JSONResponse({
        "resource": f"{base_url}/mcp",
        "authorization_servers": [base_url],
        "bearer_methods_supported": ["header"],
    })


async def openid_configuration_alias(request: Request) -> JSONResponse:
    """Compatibility alias for clients that probe OpenID discovery first."""
    return await oauth_metadata(request)


async def oauth_authorize(request: Request):
    """OAuth 2.0 authorization endpoint.

    Claude redirects the user's browser here. For single-user deployments,
    this endpoint can enforce a lightweight login gate and optional explicit
    consent before issuing an auth code.
    """
    from .rate_limit import check_rate_limit

    try:
        check_rate_limit("oauth_authorize", _client_ip(request), config.RATE_LIMIT_OAUTH_AUTHORIZE)
    except ValueError as e:
        return JSONResponse({"error": "rate_limited", "error_description": str(e)}, status_code=429)

    # Fail closed: without configured login credentials we never auto-issue an
    # authorization code (which would hand any caller a vault bearer token).
    # Unauthenticated auto-approval is only allowed via an explicit opt-in.
    if not _oauth_login_enabled() and not config.VAULT_OAUTH_ALLOW_NO_AUTH:
        logger.error(
            "Refusing /oauth/authorize: no VAULT_OAUTH_AUTH_USERNAME/PASSWORD configured. "
            "Set login credentials, or set VAULT_OAUTH_ALLOW_NO_AUTH=1 to explicitly allow "
            "unauthenticated auto-approval (insecure, local/dev only)."
        )
        return JSONResponse(
            {
                "error": "server_error",
                "error_description": "authorization server is not configured for user authentication",
            },
            status_code=503,
        )

    if request.method == "POST":
        try:
            form = await request.form()
        except Exception:
            return JSONResponse({"error": "invalid_request"}, status_code=400)

        params = _authorize_params_from_request(request, form)
        if not _oauth_login_enabled():
            return RedirectResponse(url=_authorize_redirect_url(params), status_code=303)

        if _has_valid_auth_session(request):
            if _oauth_consent_required() and form.get("approve", "") != "allow":
                return _render_approval_form(params, error="Please confirm access.")
            if _oauth_consent_required():
                params["approved"] = "1"
            return RedirectResponse(url=_authorize_redirect_url(params), status_code=303)

        username = form.get("username", "")
        password = form.get("password", "")
        user_ok = hmac.compare_digest(username, config.VAULT_OAUTH_AUTH_USERNAME)
        password_ok = hmac.compare_digest(password, config.VAULT_OAUTH_AUTH_PASSWORD)
        if not (user_ok and password_ok):
            return _render_login_form(params, error="Invalid username or password.")

        response = RedirectResponse(url=_authorize_redirect_url(params), status_code=303)
        response.set_cookie(
            _SESSION_COOKIE_NAME,
            _issue_auth_session(),
            max_age=_SESSION_TTL_SECONDS,
            httponly=True,
            samesite="strict",
            secure=request.url.scheme == "https",
        )
        return response

    params = _authorize_params_from_request(request)
    response_type = params["response_type"]
    client_id = params["client_id"]
    redirect_uri = params["redirect_uri"]
    state = params["state"]
    code_challenge = params["code_challenge"]
    code_challenge_method = params["code_challenge_method"]

    if response_type != "code":
        return JSONResponse({"error": "unsupported_response_type"}, status_code=400)

    client = _get_registered_client(client_id)
    if client is None:
        return JSONResponse({"error": "invalid_client"}, status_code=401)

    if not redirect_uri:
        return JSONResponse({"error": "invalid_request", "error_description": "redirect_uri required"}, status_code=400)

    allowed_redirect_uris = client["redirect_uris"]
    if allowed_redirect_uris is not None and redirect_uri not in allowed_redirect_uris:
        return JSONResponse({"error": "invalid_request", "error_description": "redirect_uri not registered"}, status_code=400)

    if not code_challenge:
        return JSONResponse(
            {"error": "invalid_request", "error_description": "code_challenge required"},
            status_code=400,
        )
    if code_challenge_method != "S256":
        return JSONResponse(
            {"error": "invalid_request", "error_description": "only S256 code_challenge_method supported"},
            status_code=400,
        )

    if _oauth_login_enabled():
        if not _has_valid_auth_session(request):
            return _render_login_form(params)
        if _oauth_consent_required() and params.get("approved") != "1":
            return _render_approval_form(params)

    # Generate authorization code
    _cleanup_codes()
    code = secrets.token_urlsafe(32)
    _auth_codes[code] = {
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "code_challenge": code_challenge,
        "code_challenge_method": code_challenge_method,
        "expires_at": time.time() + 300,  # 5 minute expiry
    }

    logger.info("OAuth authorization code issued")

    # Redirect back to Claude with the code
    params = {"code": code}
    if state:
        params["state"] = state

    separator = "&" if "?" in redirect_uri else "?"
    return RedirectResponse(
        url=f"{redirect_uri}{separator}{urlencode(params)}",
        status_code=302,
    )


async def oauth_token(request: Request) -> JSONResponse:
    """OAuth 2.0 token endpoint -- authorization code grant with PKCE."""
    from .rate_limit import check_rate_limit

    try:
        check_rate_limit("oauth_token", _client_ip(request), config.RATE_LIMIT_OAUTH_TOKEN)
    except ValueError as e:
        return JSONResponse({"error": "rate_limited", "error_description": str(e)}, status_code=429)

    try:
        form = await request.form()
    except Exception:
        return JSONResponse({"error": "invalid_request"}, status_code=400)

    grant_type = form.get("grant_type", "")
    client_id = form.get("client_id", "")
    client_secret = form.get("client_secret", "")

    # Support both authorization_code and client_credentials grants
    if grant_type == "authorization_code":
        return await _handle_authorization_code(form, client_id, client_secret)
    elif grant_type == "client_credentials":
        return await _handle_client_credentials(client_id, client_secret)
    else:
        return JSONResponse(
            {"error": "unsupported_grant_type"},
            status_code=400,
        )


# The access token is VAULT_MCP_TOKEN itself: it does not expire on the server and stays
# valid until it is rotated. Until 0.18.0 the response said 86400 seconds, and a client
# that honours expires_in (ChatGPT) asked for a new login every day, with no refresh grant
# to renew silently. A year is what clients are told; rotating the token still ends it.
ACCESS_TOKEN_EXPIRES_IN = 365 * 24 * 60 * 60


async def _handle_authorization_code(form, client_id: str, client_secret: str) -> JSONResponse:
    """Exchange an authorization code for a bearer token."""
    code = form.get("code", "")
    redirect_uri = form.get("redirect_uri", "")
    code_verifier = form.get("code_verifier", "")

    _cleanup_codes()

    if code not in _auth_codes:
        return JSONResponse({"error": "invalid_grant", "error_description": "Invalid or expired code"}, status_code=400)

    code_data = _auth_codes[code]
    client = _get_registered_client(client_id)
    auth_method = _client_token_auth_method(client) if client is not None else "unknown"

    if client is None:
        return JSONResponse({"error": "invalid_client"}, status_code=401)

    if not hmac.compare_digest(client_id, code_data["client_id"]):
        return JSONResponse({"error": "invalid_grant", "error_description": "client_id mismatch"}, status_code=400)

    # Verify redirect_uri matches
    if not redirect_uri:
        return JSONResponse({"error": "invalid_request", "error_description": "redirect_uri required"}, status_code=400)

    if code_data["redirect_uri"] and redirect_uri != code_data["redirect_uri"]:
        return JSONResponse({"error": "invalid_grant", "error_description": "redirect_uri mismatch"}, status_code=400)

    if auth_method == "client_secret_post":
        if not client_secret or not _client_secret_matches(client_secret, client):
            logger.warning("OAuth token rejected for client_id=%r: invalid client_secret", client_id)
            return JSONResponse({"error": "invalid_client"}, status_code=401)
    elif auth_method == "none":
        # Public client: no client_secret required. PKCE is guaranteed by
        # the authorize endpoint (S256 enforced for every client).
        pass
    else:
        return JSONResponse(
            {"error": "invalid_client", "error_description": "unsupported auth method"},
            status_code=401,
        )

    # PKCE verification (code_challenge is always present after Aufgabe 1)
    if not code_verifier:
        return JSONResponse({"error": "invalid_grant", "error_description": "code_verifier required"}, status_code=400)

    # S256: BASE64URL(SHA256(code_verifier)) must match code_challenge
    import base64
    digest = hashlib.sha256(code_verifier.encode("ascii")).digest()
    computed_challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")

    if not hmac.compare_digest(computed_challenge, code_data["code_challenge"]):
        return JSONResponse({"error": "invalid_grant", "error_description": "PKCE verification failed"}, status_code=400)

    _auth_codes.pop(code, None)
    return JSONResponse({
        "access_token": config.VAULT_MCP_TOKEN,
        "token_type": "bearer",
        "expires_in": ACCESS_TOKEN_EXPIRES_IN,
    })


async def _handle_client_credentials(client_id: str, client_secret: str) -> JSONResponse:
    """Exchange client credentials for a bearer token."""
    client = _get_registered_client(client_id)
    if client is None:
        return JSONResponse({"error": "invalid_client"}, status_code=401)

    if not client.get("allow_client_credentials", False):
        return JSONResponse({"error": "unauthorized_client"}, status_code=401)

    secret_match = _client_secret_matches(client_secret, client)

    if not secret_match:
        logger.warning(f"OAuth client_credentials failed (client_id={client_id!r})")
        return JSONResponse({"error": "invalid_client"}, status_code=401)

    return JSONResponse({
        "access_token": config.VAULT_MCP_TOKEN,
        "token_type": "bearer",
        "expires_in": ACCESS_TOKEN_EXPIRES_IN,
    })


async def oauth_register(request: Request) -> JSONResponse:
    """Dynamic client registration endpoint.

    Claude calls this during initial setup to register as an OAuth client.
    Returns pre-configured credentials.
    """
    from .rate_limit import check_rate_limit

    try:
        check_rate_limit("oauth_register", _client_ip(request), config.RATE_LIMIT_OAUTH_REGISTER)
    except ValueError as e:
        return JSONResponse({"error": "rate_limited", "error_description": str(e)}, status_code=429)

    try:
        body = await request.json()
    except Exception:
        body = {}

    redirect_uris = body.get("redirect_uris", [])
    token_auth_method = body.get("token_endpoint_auth_method", "client_secret_post")
    if not isinstance(redirect_uris, list) or not all(isinstance(uri, str) and uri for uri in redirect_uris):
        return JSONResponse({"error": "invalid_client_metadata", "error_description": "redirect_uris must be a list of non-empty strings"}, status_code=400)
    if token_auth_method not in {"none", "client_secret_post"}:
        return JSONResponse(
            {"error": "invalid_client_metadata", "error_description": "token_endpoint_auth_method must be 'none' or 'client_secret_post'"},
            status_code=400,
        )

    if not redirect_uris:
        return JSONResponse({"error": "invalid_client_metadata", "error_description": "redirect_uris required"}, status_code=400)

    # Persisting writes the whole store: without this, a registration that is the first
    # OAuth request after a restart replaces every client on disk.
    _load_registered_clients()
    _cleanup_registered_clients()

    # Generate unique credentials for this registration instead of reusing the global secret
    client_id = f"vault-mcp-{secrets.token_hex(8)}"
    client_secret = secrets.token_urlsafe(32)
    _registered_clients[client_id] = {
        "client_secret_hash": _hash_client_secret(client_secret),
        "redirect_uris": set(redirect_uris),
        "allow_client_credentials": False,
        "token_endpoint_auth_method": token_auth_method,
        "created_at": time.time(),
    }
    _persist_registered_clients()

    return JSONResponse({
        "client_id": client_id,
        "client_secret": client_secret,
        "client_name": body.get("client_name", "Obsidian Vault MCP Client"),
        "grant_types": ["authorization_code"],
        "response_types": ["code"],
        "redirect_uris": redirect_uris,
        "token_endpoint_auth_method": token_auth_method,
    }, status_code=201)


# Starlette routes to mount on the app
oauth_routes = [
    Route("/.well-known/oauth-authorization-server", oauth_metadata, methods=["GET"]),
    Route("/.well-known/oauth-authorization-server/mcp", oauth_metadata, methods=["GET"]),
    Route("/mcp/.well-known/oauth-authorization-server", oauth_metadata, methods=["GET"]),
    Route("/.well-known/oauth-protected-resource", oauth_protected_resource_metadata, methods=["GET"]),
    Route("/.well-known/oauth-protected-resource/mcp", oauth_protected_resource_metadata, methods=["GET"]),
    Route("/mcp/.well-known/oauth-protected-resource", oauth_protected_resource_metadata, methods=["GET"]),
    Route("/.well-known/openid-configuration", openid_configuration_alias, methods=["GET"]),
    Route("/.well-known/openid-configuration/mcp", openid_configuration_alias, methods=["GET"]),
    Route("/mcp/.well-known/openid-configuration", openid_configuration_alias, methods=["GET"]),
    Route("/authorize", oauth_authorize, methods=["GET", "POST"]),
    Route("/oauth/authorize", oauth_authorize, methods=["GET", "POST"]),
    Route("/mcp/oauth/authorize", oauth_authorize, methods=["GET", "POST"]),
    Route("/oauth/token", oauth_token, methods=["POST"]),
    Route("/mcp/oauth/token", oauth_token, methods=["POST"]),
    Route("/oauth/register", oauth_register, methods=["POST"]),
    Route("/register", oauth_register, methods=["POST"]),
    Route("/mcp/oauth/register", oauth_register, methods=["POST"]),
]
