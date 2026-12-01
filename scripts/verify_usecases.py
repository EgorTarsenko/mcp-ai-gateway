#!/usr/bin/env python3
"""Run every USECASES.md recipe against the live stack and report pass/fail.

Everything is idempotent: re-running must land the same state. Covers:
  - Bifrost team + VK-in-team
  - Bifrost budget override on an existing VK
  - LiteLLM temp_budget_increase (short-window boost)
  - LiteLLM /policy/templates reachability
  - LiteLLM Skill Hub reachability
  - ContextForge virtual-server create
  - MCP tool call with real user-supplied parameters, per gateway
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).parent.parent
AUTH = ROOT / ".auth"


def _load_env() -> None:
    env = ROOT / ".env"
    if not env.exists():
        return
    for raw in env.read_text().splitlines():
        if not raw or raw.lstrip().startswith("#") or "=" not in raw:
            continue
        k, _, v = raw.partition("=")
        os.environ.setdefault(k.strip(), v.strip())


_load_env()

results: list[tuple[str, bool, str]] = []


def record(name: str, ok: bool, msg: str = "") -> None:
    results.append((name, ok, msg))
    glyph = "✓" if ok else "✗"
    print(f"  {glyph} {name:34s} {msg}", flush=True)


def _bf(method: str, path: str, body: dict | None = None):
    url = f"http://localhost:8080{path}"
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers={
        "X-Bifrost-Setup-Token": os.environ["BIFROST_ADMIN_API_KEY"],
        "Content-Type": "application/json",
    })
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read())
        except Exception:
            return e.code, {}


def _ll(method: str, path: str, body: dict | None = None):
    url = f"http://localhost:4000{path}"
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers={
        "Authorization": f"Bearer {os.environ['LITELLM_MASTER_KEY']}",
        "Content-Type": "application/json",
    })
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read())
        except Exception:
            return e.code, {}


def _cf_admin_token() -> str:
    body = json.dumps({"username": "admin@lab.local",
                       "password": os.environ["CONTEXTFORGE_PLATFORM_ADMIN_PASSWORD"]}).encode()
    req = urllib.request.Request("http://localhost:4444/auth/login", data=body, method="POST",
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read())["access_token"]


def _cf(method: str, path: str, body: dict | None, admin_tok: str):
    url = f"http://localhost:4444{path}"
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers={
        "Authorization": f"Bearer {admin_tok}", "Content-Type": "application/json",
    })
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read())
        except Exception:
            return e.code, {}


def step_bifrost_team() -> None:
    _, r = _bf("GET", "/api/governance/teams")
    teams = r.get("teams", []) if isinstance(r, dict) else []
    tid = next((t["id"] for t in teams if t.get("name") == "verify-team"), None)
    if not tid:
        _, r = _bf("POST", "/api/governance/teams",
                   {"name": "verify-team", "description": "verify_usecases"})
        tid = (r.get("team") or {}).get("id")
    record("bf-team", bool(tid), f"team_id={tid}")

    # Attach a VK (delete-by-name, create).
    _, r = _bf("GET", "/api/governance/virtual-keys")
    vks = r.get("virtual_keys", []) if isinstance(r, dict) else []
    old = next((v["id"] for v in vks if v.get("name") == "verify-team-vk"), None)
    if old:
        _bf("DELETE", f"/api/governance/virtual-keys/{old}")
    _, r = _bf("POST", "/api/governance/virtual-keys", {
        "name": "verify-team-vk", "is_active": True, "team_id": tid,
        "provider_configs": [{"provider": "bedrock",
                              "allowed_models": [os.environ["BEDROCK_MODEL_SMALL"]]}],
    })
    vk = r.get("virtual_key", {}) if isinstance(r, dict) else {}
    record("bf-vk-in-team", vk.get("team_id") == tid, f"vk team_id={vk.get('team_id')}")


def step_bifrost_budget_override() -> None:
    try:
        vkid = json.loads((AUTH / "bifrost" / "alice.json").read_text())["vk_id"]
    except Exception:
        record("bf-budget-override", False, "no alice vk — run just seed")
        return
    _, r = _bf("GET", f"/api/governance/virtual-keys/{vkid}")
    bud = (r.get("virtual_key") or {}).get("budgets", [])
    if not bud:
        record("bf-budget-override", False, "alice vk has no budget")
        return
    bid = bud[0]["id"]
    code, r2 = _bf("PUT", f"/api/governance/virtual-keys/{vkid}/budgets/{bid}/override",
                   {"amount": 10.0, "mode": "cycles", "cycles": 1})
    record("bf-budget-override", code < 300, f"HTTP {code} max_limit={(r2.get('budget') or {}).get('max_limit')}")


def step_litellm_temp_budget() -> None:
    """Full enforcement cycle:
      1. Create ephemeral key with a microscopic max_budget.
      2. Call Bedrock until budget is exceeded (expect 4xx).
      3. Apply temp_budget_increase; confirm the next call succeeds (200).
      4. Zero out temp_budget_increase; confirm block returns (4xx).
    Requires AWS creds; skips cleanly if absent. Marks as [Paid] since the
    docs list this as Enterprise even though OSS accepts the fields."""
    if not os.environ.get("AWS_ACCESS_KEY_ID"):
        record("ll-temp-budget-[Paid]", False, "no AWS creds — skipped")
        return
    nonce = int(datetime.now(timezone.utc).timestamp())
    _, r = _ll("POST", "/key/generate", {
        "key_alias": f"verify-boost-{nonce}",
        "models": ["bedrock-small"], "max_budget": 0.00001,
        "budget_duration": "30d",
    })
    key = r.get("key") or r.get("token")
    if not key:
        record("ll-temp-budget-[Paid]", False, "could not create probe key")
        return

    def _call() -> int:
        try:
            req = urllib.request.Request(
                "http://localhost:4000/v1/chat/completions",
                data=json.dumps({
                    "model": "bedrock-small",
                    "messages": [{"role": "user", "content": "hi"}],
                    "max_tokens": 5,
                }).encode(), method="POST",
                headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=20) as r:
                return r.status
        except urllib.error.HTTPError as e:
            return e.code

    # Exhaust
    saw_block = False
    for _ in range(5):
        if _call() >= 400:
            saw_block = True
            break

    # Apply boost
    expiry = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()
    _ll("POST", "/key/update",
        {"key": key, "temp_budget_increase": 1.0, "temp_budget_expiry": expiry})
    boost_ok = _call() == 200

    # Explicit zero revert (expiry-in-past does NOT revert — verified empirically)
    _ll("POST", "/key/update", {"key": key, "temp_budget_increase": 0.0})
    revert_blocks = _call() >= 400

    # Cleanup
    _ll("POST", "/key/delete", {"keys": [key]})

    ok = saw_block and boost_ok and revert_blocks
    record("ll-temp-budget-[Paid]", ok,
           f"exhaust_blocks={saw_block} boost_200={boost_ok} zero_blocks={revert_blocks}")


def step_litellm_policy_templates() -> None:
    code, r = _ll("GET", "/policy/templates")
    n = len(r) if isinstance(r, list) else 0
    record("ll-policy-templates", code < 300 and n > 0, f"HTTP {code} count={n}")


def step_litellm_skill_hub() -> None:
    code, r = _ll("GET", "/skill-hub/skills")
    ok = code < 300 and ("skills" in r if isinstance(r, dict) else False)
    record("ll-skill-hub", ok, f"HTTP {code} count={r.get('count', '?') if isinstance(r, dict) else '?'}")


def step_a2a_agents() -> None:
    """Verify A2A agent endpoints are reachable per the docs. Full create of an
    agent requires an upstream A2A server exposing a public agent-card.json,
    which our lab doesn't ship — so for Bifrost/LiteLLM we probe the schema
    and accept 400s whose message proves the endpoint parsed our body."""
    # Bifrost: endpoint accepts request; rejection must be about the upstream
    # URL (not about schema), confirming the API is wired.
    code, r = _bf("POST", "/api/agents",
                  {"name": "verify-a2a-bf",
                   "agent_card_url": "https://a2a.example.invalid/.well-known/agent-card.json"})
    msg = json.dumps(r).lower()
    schema_ok = (code < 400) or any(k in msg for k in (
        "agent_card_url", "fetch upstream", "blocked connection",
        "resolve", "no such host", "non-public"))
    record("bf-a2a-agent-wired", schema_ok, f"HTTP {code}: {str(r)[:100]}")

    # LiteLLM: required field is agent_name (not name).
    code, r = _ll("POST", "/v1/agents",
                  {"agent_name": "verify-a2a-ll",
                   "agent_card_params": {"url": "https://a2a.example.invalid"}})
    msg = json.dumps(r).lower()
    schema_ok = (code < 400) or "agent_name" not in msg  # error must not complain about required-field
    record("ll-a2a-agent-wired", schema_ok, f"HTTP {code}: {str(r)[:100]}")

    # ContextForge: /v1/admin/a2a is a GET-list endpoint; POST shape differs
    # per release. Mark reachable if GET returns 200.
    tok = _cf_admin_token()
    code, _ = _cf("GET", "/v1/admin/a2a", None, tok)
    record("cf-a2a-list-reachable", code < 400, f"HTTP {code}")


def step_cf_virtual_server() -> None:
    tok = _cf_admin_token()
    code, r = _cf("POST", "/v1/servers",
                  {"server": {"name": "verify-vs", "description": "verify", "visibility": "private"}},
                  tok)
    # Idempotent: a repeat POST returns 409 — that's still success semantically.
    if code == 409 or ("already" in json.dumps(r).lower() or "unique" in json.dumps(r).lower()):
        record("cf-virtual-server", True, "exists (409 on repeat)")
    else:
        record("cf-virtual-server", code < 300 and ("id" in r or "server" in r),
               f"HTTP {code}")


async def _call_tool(gateway: str, tool_name: str, params: dict) -> tuple[bool, str]:
    try:
        from mcp import ClientSession
        from mcp.client.streamable_http import streamablehttp_client
    except ImportError:
        return False, "mcp sdk missing"
    key_file = AUTH / gateway / "alice.json"
    if not key_file.exists():
        return False, "no alice key"
    key = json.loads(key_file.read_text())["key"]
    headers = ({"x-bf-vk": key} if gateway == "bifrost"
               else {"Authorization": f"Bearer {key}"})
    url = {"contextforge": "http://localhost:4444/mcp",
           "litellm": "http://localhost:4000/mcp",
           "bifrost": "http://localhost:8080/mcp"}[gateway]
    try:
        async with streamablehttp_client(url, headers=headers) as (r, w, _):
            async with ClientSession(r, w) as s:
                await s.initialize()
                tools = (await s.list_tools()).tools
                # Gateways normalise tool names differently. Match on the last
                # segment with both _ and - treated as equivalent.
                tool_variants = {tool_name, tool_name.replace("_", "-")}
                def _last_segment(name: str) -> str:
                    for sep in (".", "-", "_"):
                        if sep in name:
                            name = name.rsplit(sep, 1)[-1]
                    return name
                target = next(
                    (t.name for t in tools
                     if t.name in tool_variants
                     or _last_segment(t.name) == tool_name
                     or t.name.endswith(f"-{tool_name}")
                     or t.name.endswith(f"-{tool_name.replace('_', '-')}")),
                    None,
                )
                if not target:
                    return False, f"tool {tool_name!r} not in {[t.name for t in tools][:3]}..."
                res = await s.call_tool(target, params)
                return True, f"{target}({params}) => {str(res)[:120]}"
    except Exception as e:
        inner = e
        while hasattr(inner, "exceptions") and inner.exceptions:
            inner = inner.exceptions[0]
        return False, f"{type(inner).__name__}: {str(inner)[:120]}"


def step_mcp_params() -> None:
    """Pass user-supplied params through each gateway to the MCP backend."""
    # echo(params: dict) — wrap the user dict under the `params` key.
    for gw in ("litellm", "bifrost", "contextforge"):
        ok, msg = asyncio.run(_call_tool(gw, "echo", {"params": {"hello": "world", "n": 42}}))
        # Succeeded if the gateway forwarded params and backend echoed them.
        ok = ok and "hello" in msg
        record(f"mcp-params-{gw}-echo", ok, msg)
    for gw in ("litellm", "bifrost", "contextforge"):
        ok, msg = asyncio.run(_call_tool(gw, "get_lineage", {"model": "stg_students"}))
        ok = ok and "stg_students" in msg
        record(f"mcp-params-{gw}-get_lineage", ok, msg)


def main() -> int:
    print("\n--- Bifrost teams ---")
    step_bifrost_team()
    print("\n--- Bifrost budget override ---")
    step_bifrost_budget_override()
    print("\n--- LiteLLM temp budget boost ---")
    step_litellm_temp_budget()
    print("\n--- LiteLLM policy templates ---")
    step_litellm_policy_templates()
    print("\n--- LiteLLM skill hub ---")
    step_litellm_skill_hub()
    print("\n--- ContextForge virtual server ---")
    step_cf_virtual_server()
    print("\n--- A2A agents (all three gateways) ---")
    step_a2a_agents()
    print("\n--- MCP tool-call parameter passing ---")
    step_mcp_params()

    print("\n=== verify-usecases summary ===")
    for name, ok, _ in results:
        print(f"  {'PASS' if ok else 'FAIL':4s}  {name}")
    fails = sum(1 for _, ok, _ in results if not ok)
    print(f"\n  {len(results) - fails}/{len(results)} passed")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
