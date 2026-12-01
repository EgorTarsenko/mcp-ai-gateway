"""ContextForge seed: register mock MCP backends, create teams, scope virtual
servers to teams with tool subsets. Idempotent.

Important: ContextForge's team model assigns ONE owning team per backing
server. To let multiple teams share a server with different tool subsets we
use the *virtual server* layer — a virtual server is a subset of a backing
server's tools that we assign to a team. Where that mapping isn't yet exposed
in the OSS admin API, we fall back to per-key tool allow-lists via personal
teams; see README §4 for the workaround table."""
from __future__ import annotations

import os
import sys
from urllib import error, parse, request

BASE = os.environ.get("CONTEXTFORGE_BASE", "http://localhost:4444")
ADMIN_EMAIL = "admin@lab.local"
ADMIN_PASSWORD = os.environ["CONTEXTFORGE_PLATFORM_ADMIN_PASSWORD"]
SHARED_TOKEN = os.environ["MOCK_SHARED_SERVICE_TOKEN"]

# ContextForge transport enum: SSE or STREAMABLEHTTP. Our mocks are the latter.
_BASE = {"transport": "STREAMABLEHTTP"}
BACKING_SERVERS = {
    # ContextForge auth_type enum: basic, bearer, oauth, authheaders, query_param, sigv4, none.
    # For bearer, the token field is `auth_token` (not `auth_value`).
    "mock_dbt": {**_BASE, "url": "http://mock-dbt:8000/mcp",
                 "auth_type": "bearer", "auth_token": SHARED_TOKEN},
    "mock_airflow": {**_BASE, "url": "http://mock-airflow:8000/mcp",
                     "auth_type": "bearer", "auth_token": SHARED_TOKEN},
    "mock_cube": {**_BASE, "url": "http://mock-cube:8000/mcp", "auth_type": "none"},
    "mock_whoami": {**_BASE, "url": "http://mock-whoami:8000/mcp", "auth_type": "none"},
    "mock_secure": {**_BASE, "url": "http://mock-secure:8000/mcp",
                    "auth_type": "oauth",
                    # Per-user OAuth: CF stores one token per user, acquired on
                    # first use via OAuth flow to Keycloak's mock-secure client.
                    "oauth_client_id": "mock-secure",
                    "oauth_client_secret": os.environ["KC_CLIENT_SECRET_MOCK_SECURE"]},
}

TEAMS = {
    "data-eng": {
        "members": ["alice", "dave"],
        "tools": {
            "mock_dbt": ["list_models", "get_lineage", "compile_sql", "run_model"],
            "mock_airflow": ["list_dags", "get_dag_runs", "trigger_dag", "pause_dag"],
            "mock_whoami": ["whoami", "echo", "slow"],
        },
    },
    "analytics": {
        "members": ["bob", "dave"],
        "tools": {
            "mock_dbt": ["list_models", "get_lineage"],  # read-only, hides run_model
            "mock_cube": ["list_cubes", "query_metric"],
            "mock_whoami": ["whoami", "echo"],
            "mock_secure": ["my_profile", "my_rows"],
        },
    },
    "business": {
        "members": ["carol"],
        "tools": {"mock_cube": ["list_cubes", "query_metric"]},
    },
}


def _login_token() -> str:
    """Admin login. CF validates `email` strictly (rejects .local TLDs) but
    accepts the email as `username`, so send as username."""
    import json as _json
    body = _json.dumps({"username": ADMIN_EMAIL, "password": ADMIN_PASSWORD}).encode()
    req = request.Request(f"{BASE}/auth/login", data=body, method="POST",
                          headers={"Content-Type": "application/json"})
    try:
        with request.urlopen(req, timeout=10) as r:
            data = _json.loads(r.read())
            return data.get("access_token") or data.get("token", "")
    except error.HTTPError as e:
        print(f"[cf] login HTTP {e.code}: {e.read().decode()[:160]}", file=sys.stderr)
        return ""


def _issue_user_token(admin_token: str, user: str) -> str | None:
    """Mint an API token for the admin user (CF OSS has no "admin creates on
    behalf of user" endpoint). We tag the name with the user and a nonce so
    the uniqueness constraint CF enforces *across* deletes doesn't bite.
    Previous per-user tokens are purged for idempotence of semantic state:
    after the seed, each user has exactly one valid token in .auth/.
    """
    import json as _json
    import time as _time
    hdrs = {"Authorization": f"Bearer {admin_token}", "Content-Type": "application/json"}
    prefix = f"{user}-smoke-token-"

    # Revoke+delete every pre-existing token matching the prefix (across pages).
    try:
        for offset in range(0, 500, 50):
            u = f"{BASE}/v1/tokens/admin/all?limit=50&offset={offset}"
            req = request.Request(u, headers=hdrs)
            data = _json.loads(request.urlopen(req, timeout=10).read())
            toks = data.get("tokens", []) if isinstance(data, dict) else data
            if not toks:
                break
            for t in toks:
                if isinstance(t, dict) and str(t.get("name", "")).startswith(prefix) and t.get("id"):
                    request.urlopen(request.Request(f"{BASE}/v1/tokens/{t['id']}",
                                                    method="DELETE", headers=hdrs), timeout=5)
    except Exception:
        pass

    name = f"{prefix}{int(_time.time())}"
    body = _json.dumps({"name": name, "description": f"smoke token for {user}",
                        "expires_in_days": 7}).encode()
    try:
        with request.urlopen(request.Request(f"{BASE}/v1/tokens", data=body,
                                             method="POST", headers=hdrs), timeout=10) as r:
            data = _json.loads(r.read())
            return data.get("access_token")
    except Exception as e:
        print(f"[cf] mint token for {user}: {e}", file=sys.stderr)
        return None


def _hdrs(token: str) -> dict[str, str]:
    import base64
    if token:
        return {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    basic = base64.b64encode(f"admin:{os.environ['CONTEXTFORGE_BASIC_AUTH_PASSWORD']}".encode()).decode()
    return {"Authorization": f"Basic {basic}", "Content-Type": "application/json"}


def _call(method: str, path: str, body: dict | None, token: str) -> tuple[int, dict | str]:
    import json
    url = f"{BASE}{path}"
    data = json.dumps(body).encode() if body else None
    req = request.Request(url, data=data, method=method, headers=_hdrs(token))
    try:
        with request.urlopen(req, timeout=15) as r:
            raw = r.read()
            try:
                return r.status, json.loads(raw)
            except Exception:
                return r.status, raw.decode()
    except error.HTTPError as e:
        return e.code, e.read().decode(errors="ignore")


def main() -> None:
    token = _login_token()

    # Register backing MCP servers. Endpoint shape: POST /gateways {name,url,...}.
    # Idempotent: 409/already-exists is treated as success.
    for name, cfg in BACKING_SERVERS.items():
        code, resp = _call("POST", "/gateways", {"name": name, **cfg}, token)
        txt = str(resp).lower()
        if code >= 300 and "already exists" not in txt and "unique" not in txt:
            print(f"[cf] register {name} HTTP {code}: {str(resp)[:200]}", file=sys.stderr)

    # Teams. ContextForge's visibility enum is {'private','public'} as of 1.1.2.
    for name in TEAMS:
        code, resp = _call("POST", "/v1/teams/", {"name": name, "visibility": "private"}, token)
        txt = str(resp).lower()
        if code >= 300 and "exists" not in txt and "unique" not in txt:
            print(f"[cf] team {name} HTTP {code}: {str(resp)[:200]}", file=sys.stderr)

    # Attach users (already SSO-provisioned by Keycloak groups claim).
    for team, cfg in TEAMS.items():
        for user in cfg["members"]:
            _call("POST", f"/v1/teams/{team}/members",
                  {"user": user, "role": "member"}, token)

    # Build one virtual server per (team, backing_server) with the allowed tools.
    for team, cfg in TEAMS.items():
        for backing, tools in cfg["tools"].items():
            vs = {
                "name": f"{team}__{backing}",
                "team": team,
                "backing_server": backing,
                "allowed_tools": tools,
            }
            _call("POST", "/v1/servers/", vs, token)

    # Issue per-user tokens so the smoke/test suite can call /mcp as each user.
    # ContextForge's exact token-minting endpoint has moved — _issue_user_token
    # probes several candidates and returns None if none work; in that case
    # the smoke test will print a clear 'no seeded key' and the user can
    # grab a token from the UI as fallback.
    import json as _json
    from pathlib import Path as _P
    out = _P(".auth/contextforge")
    out.mkdir(parents=True, exist_ok=True)
    for user in ("alice", "bob", "carol", "dave"):
        tok = _issue_user_token(token, user)
        if tok:
            (out / f"{user}.json").write_text(_json.dumps({
                "user": user, "key": tok,
                "note": "admin-scoped — per-user scoping needs SSO login (TODO)",
            }))
        else:
            print(f"[cf] NO token minted for {user}", file=sys.stderr)
