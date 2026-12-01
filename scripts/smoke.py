#!/usr/bin/env python3
"""End-to-end smoke test. Assumes `just up` has already brought the stack up.

Runs five checks in order, prints PASS/FAIL per step, exits non-zero if any
step failed. Non-interactive. Masks secrets to the last 4 chars.

  1. just seed              — writes .auth/<gw>/<user>.json for each gateway
  2. MCP initialize+list    — one real MCP handshake per gateway, as alice
  3. Keycloak SSO handshake — OIDC password grant for each gateway's client
  4. Track A row 10         — pytest run of one automated row
  5. Bedrock smoke          — one chat/completions call via LiteLLM (skips if
                              AWS_ACCESS_KEY_ID is unset)
"""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).parent.parent
AUTH = ROOT / ".auth"


def _load_env() -> None:
    env_file = ROOT / ".env"
    if not env_file.exists():
        return
    for raw in env_file.read_text().splitlines():
        if not raw or raw.lstrip().startswith("#") or "=" not in raw:
            continue
        k, _, v = raw.partition("=")
        os.environ.setdefault(k.strip(), v.strip())


_load_env()

results: list[tuple[str, bool, str]] = []


def record(name: str, ok: bool, msg: str = "") -> None:
    results.append((name, ok, msg))
    glyph = "✓" if ok else "✗"
    print(f"  {glyph} {name:22s} {msg}", flush=True)


def _alice_key(gateway: str) -> str | None:
    p = AUTH / gateway / "alice.json"
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text()).get("key")
    except Exception:
        return None


# --- step 1 -----------------------------------------------------------------

def step1_seed() -> None:
    print("\n[1/5] just seed")
    rc = subprocess.call(["just", "seed"], cwd=ROOT)
    found = {}
    for gw in ("contextforge", "litellm", "bifrost"):
        d = AUTH / gw
        found[gw] = sorted(p.stem for p in d.glob("*.json")) if d.exists() else []
    seeded_any = any(found.values())
    record("seed", rc == 0 and seeded_any,
           f"rc={rc}, keys written: {json.dumps(found)}")


# --- step 2 -----------------------------------------------------------------

async def _probe_mcp(gateway: str, url: str, key: str) -> tuple[bool, str]:
    try:
        from mcp import ClientSession
        from mcp.client.streamable_http import streamablehttp_client
    except ImportError as e:
        return False, f"mcp sdk not installed on host: {e}"
    # Per-gateway auth header convention:
    #   contextforge / litellm → Authorization: Bearer <key>
    #   bifrost                → x-bf-vk: <key>
    headers = {"x-bf-vk": key} if gateway == "bifrost" else {"Authorization": f"Bearer {key}"}
    try:
        async with streamablehttp_client(url, headers=headers) as (r, w, _):
            async with ClientSession(r, w) as s:
                await s.initialize()
                res = await s.list_tools()
                if not res.tools:
                    # An empty list is a *handshake-only* success and masks real
                    # config bugs (tools not enabled on the server, VK filter
                    # dropping everything). Smoke must insist on > 0.
                    return False, "handshake ok but 0 tools — check per-server enablement/VK filters"
                return True, f"{len(res.tools)} tools"
    except Exception as e:
        inner = e
        while hasattr(inner, "exceptions") and inner.exceptions:
            inner = inner.exceptions[0]
        return False, f"{type(inner).__name__}: {str(inner)[:160]}"


def step2_mcp() -> None:
    print("\n[2/5] /mcp initialize + list_tools, as alice")
    gws = {"contextforge": "http://localhost:4444/mcp",
           "litellm": "http://localhost:4000/mcp",
           "bifrost": "http://localhost:8080/mcp"}
    for gw, url in gws.items():
        key = _alice_key(gw)
        if not key:
            record(f"mcp-{gw}", False, "no seeded alice key")
            continue
        ok, msg = asyncio.run(_probe_mcp(gw, url, key))
        record(f"mcp-{gw}", ok, msg)


# --- step 3 -----------------------------------------------------------------

def step3_sso() -> None:
    print("\n[3/5] Keycloak OIDC password grant per gateway client")
    kc = "http://localhost:8180/realms/lab/protocol/openid-connect/token"
    pw = os.environ.get("KC_SEED_USER_PASSWORD", "")
    for client in ("contextforge", "litellm", "bifrost"):
        secret = os.environ.get(f"KC_CLIENT_SECRET_{client.upper()}", "")
        if not secret or not pw:
            record(f"sso-{client}", False, "env missing")
            continue
        # `groups` is already in the client's default scope set — requesting
        # it explicitly makes Keycloak error with invalid_scope.
        data = urllib.parse.urlencode({
            "grant_type": "password", "client_id": client, "client_secret": secret,
            "username": "alice", "password": pw, "scope": "openid",
        }).encode()
        try:
            with urllib.request.urlopen(urllib.request.Request(kc, data=data, method="POST"), timeout=10) as r:
                body = json.loads(r.read())
            tok = body.get("access_token", "")
            record(f"sso-{client}", bool(tok),
                   f"access_token ...{tok[-6:]}" if tok else "no access_token")
        except urllib.error.HTTPError as e:
            record(f"sso-{client}", False, f"HTTP {e.code}: {e.read().decode()[:100]}")
        except Exception as e:
            record(f"sso-{client}", False, f"{type(e).__name__}: {str(e)[:100]}")


# --- step 4 -----------------------------------------------------------------

def step4_track_a() -> None:
    print("\n[4/5] Track A row 10 (unauthenticated blocked) pytest")
    rc = subprocess.call(
        [sys.executable, "-m", "pytest", "-m", "mcp",
         "-k", "test_row10_unauth_blocked", "-q", "--no-header"],
        cwd=ROOT,
    )
    record("track-a-row10", rc == 0, f"pytest rc={rc}")


# --- step 5 -----------------------------------------------------------------

def step5_bedrock() -> None:
    print("\n[5/5] Bedrock smoke via LiteLLM")
    if not os.environ.get("AWS_ACCESS_KEY_ID"):
        record("bedrock", False, "AWS_ACCESS_KEY_ID unset — skipped")
        return
    key = _alice_key("litellm")
    if not key:
        record("bedrock", False, "no litellm alice key")
        return
    body = json.dumps({
        "model": "bedrock-small",
        "messages": [{"role": "user", "content": "hi"}],
        "max_tokens": 5, "user": "smoke",
    }).encode()
    req = urllib.request.Request(
        "http://localhost:4000/v1/chat/completions", data=body, method="POST",
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            data = json.loads(r.read())
        content = (data.get("choices", [{}])[0].get("message", {}).get("content") or "")[:60]
        record("bedrock", True, f"reply: {content!r}")
    except urllib.error.HTTPError as e:
        record("bedrock", False, f"HTTP {e.code}: {e.read().decode()[:160]}")
    except Exception as e:
        record("bedrock", False, f"{type(e).__name__}: {str(e)[:160]}")


def main() -> int:
    step1_seed()
    step2_mcp()
    step3_sso()
    step4_track_a()
    step5_bedrock()
    print("\n=== summary ===")
    for name, ok, msg in results:
        print(f"  {'PASS' if ok else 'FAIL':4s}  {name}")
    fails = sum(1 for _, ok, _ in results if not ok)
    print(f"\n  {len(results)-fails}/{len(results)} passed")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
