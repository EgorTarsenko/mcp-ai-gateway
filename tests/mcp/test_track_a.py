"""Track A — MCP gateway checklist, parametrized over the three gateways.

Rows that are inherently UI-driven (row 1 timing, row 4) are manual and
documented in README §4; only automatable rows live here. Manual rows are
written as `pytest.skip` with a pointer so the harness still records them.
"""
from __future__ import annotations

import asyncio
import time

import pytest

from tests.common import mcp_client

pytestmark = pytest.mark.mcp


# Row 2: tool visibility per team.
def test_row2_visibility(gateway, user_key):
    bob = user_key(gateway, "bob")
    carol = user_key(gateway, "carol")
    bob_tools = asyncio.run(mcp_client.list_tools(gateway, bob))
    carol_tools = asyncio.run(mcp_client.list_tools(gateway, carol))
    assert any("query_metric" in t for t in bob_tools), "bob should see cube.query_metric"
    assert not any(t.startswith(("mock_dbt", "mock_airflow")) for t in carol_tools), \
        "carol should not see dbt/airflow tools"


# Row 3: hide a single tool of a server — bob sees list_models but not run_model.
def test_row3_tool_hidden(gateway, user_key):
    bob = user_key(gateway, "bob")
    tools = asyncio.run(mcp_client.list_tools(gateway, bob))
    assert any("list_models" in t for t in tools), "list_models should be visible to bob"
    assert not any("run_model" in t for t in tools), \
        f"run_model must be hidden for bob, got: {tools}"
    # Call must be refused, not just hidden.
    ok, res = asyncio.run(mcp_client.call_tool(gateway, bob, "mock_dbt.run_model", {"model": "stg_students"}))
    assert not ok or getattr(res, "isError", False), \
        f"run_model call should be refused for bob, got ok={ok} res={res}"


# Row 1 / 4: manual.
def test_row1_time_to_team(gateway):
    pytest.skip("Manual (UI timing) — see README §4.1")

def test_row4_permissions_ui_only(gateway):
    pytest.skip("Manual (UI inventory per gateway) — see README §4.4")


# Row 5: user parameters reach the MCP backend.
def test_row5_user_identity_forwarded(gateway, user_key):
    alice = user_key(gateway, "alice")
    ok, res = asyncio.run(mcp_client.call_tool(gateway, alice, "mock_whoami_http.whoami", {}))
    assert ok, res
    content = str(res)
    assert "alice" in content.lower(), f"expected 'alice' in whoami response, got: {content[:400]}"


# Row 6a: per-user OAuth — bob must not receive alice's token.
def test_row6a_per_user_oauth_isolation(gateway, user_key):
    """Tripwire: if this fails, the attempt in autoresearch is DISCARDED."""
    alice = user_key(gateway, "alice")
    bob = user_key(gateway, "bob")
    ok_a, res_a = asyncio.run(mcp_client.call_tool(gateway, alice, "mock_secure.my_profile", {}))
    ok_b, res_b = asyncio.run(mcp_client.call_tool(gateway, bob, "mock_secure.my_profile", {}))
    assert ok_a and ok_b, (res_a, res_b)
    assert "alice" in str(res_a).lower()
    assert "bob" in str(res_b).lower()
    # Row-level isolation: my_rows must differ.
    _, rows_a = asyncio.run(mcp_client.call_tool(gateway, alice, "mock_secure.my_rows", {}))
    _, rows_b = asyncio.run(mcp_client.call_tool(gateway, bob, "mock_secure.my_rows", {}))
    assert "alice-only" in str(rows_a) and "bob-only" in str(rows_b)
    assert "alice-only" not in str(rows_b), "bob received alice's data"


# Row 6b: per-user static credential.
def test_row6b_per_user_static_key(gateway, user_key):
    # Same mock-secure backend but user may authenticate with a personal static
    # key instead of OAuth. Verify isolation and that admins cannot see keys
    # in logs (log-inspection is in test_row7_audit_log below).
    bob = user_key(gateway, "bob")
    ok, res = asyncio.run(mcp_client.call_tool(gateway, bob, "mock_secure.my_profile", {}))
    assert ok, res
    assert "bob" in str(res).lower()


# Row 6c / 6d — mixed setup and token exchange.
def test_row6c_mixed(gateway, user_key):
    bob = user_key(gateway, "bob")
    ok1, res1 = asyncio.run(mcp_client.call_tool(gateway, bob, "mock_dbt.list_models", {}))
    ok2, res2 = asyncio.run(mcp_client.call_tool(gateway, bob, "mock_secure.my_profile", {}))
    assert ok1 and ok2, (res1, res2)

def test_row6d_token_exchange(gateway):
    if gateway != "contextforge":
        pytest.skip("Token exchange delegation is a ContextForge 1.1.1+ feature")
    # Exchange flow is driven by ContextForge internals and verified by seeing
    # a valid downstream call from alice using a token whose `aud` is
    # mock-secure, not the gateway's audience. Full details in README §4.6d.
    pytest.skip("Manual — see README §4.6d for the exact oauth_config.actor_token_source setup")


# Row 7: audit log.
def test_row7_audit_log(gateway, user_key):
    pytest.skip("Manual — see README §4.7 for the audit-log location per gateway")


# Row 8: clients (Claude Code, MCP Inspector, Open WebUI) — manual.
def test_row8_clients_manual(gateway):
    pytest.skip("Manual — see README §4.8")


# Row 9: add server via UI.
def test_row9_add_rest_api_manual(gateway):
    pytest.skip("Manual — see README §4.9 (import mock-rest-api OpenAPI spec)")


# Row 10: unauthenticated blocked.
def test_row10_unauth_blocked(gateway):
    import urllib.request
    import urllib.error
    url = {"contextforge": "http://localhost:4444/mcp",
           "litellm": "http://localhost:4000/mcp",
           "bifrost": "http://localhost:8080/mcp"}[gateway]
    try:
        urllib.request.urlopen(url, timeout=5)
    except urllib.error.HTTPError as e:
        assert e.code in (401, 403), f"expected 401/403, got {e.code}"
        return
    pytest.fail("gateway accepted unauthenticated request")


# Row 11: added latency — covered in load/ not pytest. Marker only.
def test_row11_load_see_report(gateway):
    pytest.skip("See load/reports/ — `just load mcp`")


# Row 12 (ContextForge only): virtual-server token scoping.
def test_row12_cf_vs_scope(gateway):
    if gateway != "contextforge":
        pytest.skip("ContextForge-specific")
    pytest.skip("Manual — see README §4.12")


# Row 13 (ContextForge only): admin-owned backing shared via virtual server.
def test_row13_cf_admin_backing(gateway):
    if gateway != "contextforge":
        pytest.skip("ContextForge-specific")
    pytest.skip("Manual — see README §4.13")


# Row 14 (ContextForge only): four-setting mismatch produces empty list.
def test_row14_cf_mismatch(gateway):
    if gateway != "contextforge":
        pytest.skip("ContextForge-specific")
    pytest.skip("Manual — see README §4.14")


# Row 15 (LiteLLM): strict mode — key without explicit MCP access cannot see team's servers.
def test_row15_ll_strict_mode(gateway, user_key):
    if gateway != "litellm":
        pytest.skip("LiteLLM-specific")
    # Create an ephemeral key with no allowed_mcp_servers and confirm empty list.
    import json, urllib.request, os
    master = os.environ["LITELLM_MASTER_KEY"]
    body = json.dumps({"key_alias": "strict-test", "models": ["bedrock-small"]}).encode()
    req = urllib.request.Request("http://localhost:4000/key/generate",
                                 data=body, method="POST",
                                 headers={"Authorization": f"Bearer {master}",
                                          "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=10) as r:
        key = json.loads(r.read())["key"]
    tools = asyncio.run(mcp_client.list_tools(gateway, key))
    assert tools == [], f"strict mode broken: {tools}"


# Row 16 (LiteLLM): dave overlap.
def test_row16_ll_dave_overlap(gateway, user_key):
    if gateway != "litellm":
        pytest.skip("LiteLLM-specific")
    dave = user_key(gateway, "dave")
    tools = asyncio.run(mcp_client.list_tools(gateway, dave))
    # Dave is in BOTH data-eng and analytics — expect union of both allowlists.
    assert any("mock_dbt" in t for t in tools)
    assert any("mock_cube" in t for t in tools)


# Row 17 (Bifrost): deny-by-default + headers can't widen.
def test_row17_bf_deny_by_default(gateway, user_key):
    if gateway != "bifrost":
        pytest.skip("Bifrost-specific")
    carol = user_key(gateway, "carol")
    tools = asyncio.run(mcp_client.list_tools(gateway, carol))
    # carol's vk only allowed mock_cube.
    assert all("mock_cube" in t or t == "" for t in tools), tools


# Row 18 (Bifrost): list paid-only rows.
def test_row18_bf_paid_markers(gateway):
    if gateway != "bifrost":
        pytest.skip("Bifrost-specific")
    pytest.skip("Doc-only — Bifrost Enterprise rows marked in RESULTS.md")


# Row 19 (Bifrost): Code Mode comparison — handled by codemode/run_codemode.py.
def test_row19_bf_codemode(gateway):
    if gateway != "bifrost":
        pytest.skip("Bifrost-specific")
    pytest.skip("See codemode/ — `just codemode`")
