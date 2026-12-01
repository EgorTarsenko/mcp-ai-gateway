"""Track B — AI gateway checklist. LiteLLM + Bifrost on Bedrock.

Real calls use BEDROCK_MODEL_SMALL with max_tokens<=50; load uses mock-llm.
"""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request

import pytest

from tests.conftest import AI_GATEWAYS

pytestmark = pytest.mark.ai

MAX_TOKENS = 50


def _bedrock_ok() -> bool:
    return bool(os.environ.get("AWS_ACCESS_KEY_ID") and os.environ.get("AWS_REGION"))


def _call_chat(gateway: str, user_key: str, model: str, messages: list[dict], stream: bool = False):
    url = f"{AI_GATEWAYS[gateway]['base_url']}/chat/completions"
    body = json.dumps({"model": model, "messages": messages,
                       "max_tokens": MAX_TOKENS, "stream": stream,
                       "user": "pytest"}).encode()
    req = urllib.request.Request(url, data=body, method="POST", headers={
        "Authorization": f"Bearer {user_key}", "Content-Type": "application/json",
    })
    try:
        r = urllib.request.urlopen(req, timeout=30)
        return r.status, r.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode(errors="ignore")


# Row 1: per-person spend. Manual (Open WebUI) with an API cross-check.
def test_row1_per_person_spend_api(gateway, user_key):
    if not _bedrock_ok():
        pytest.skip("AWS creds not set")
    alice = user_key(gateway, "alice")
    bob = user_key(gateway, "bob")
    _call_chat(gateway, alice, "bedrock-small", [{"role": "user", "content": "hi"}])
    _call_chat(gateway, bob, "bedrock-small", [{"role": "user", "content": "hi"}])
    if gateway != "litellm":
        pytest.skip("Bifrost per-user spend via governance API — see README §5.1")
    import os
    master = os.environ["LITELLM_MASTER_KEY"]
    def _spend(user: str) -> float:
        req = urllib.request.Request(
            f"http://localhost:4000/user/info?user_id={user}",
            headers={"Authorization": f"Bearer {master}"})
        return json.loads(urllib.request.urlopen(req, timeout=10).read()).get("spend", 0.0)
    assert _spend("alice") > 0 and _spend("bob") > 0


# Row 2: budget enforced.
def test_row2_budget_enforced(gateway, user_key):
    if not _bedrock_ok():
        pytest.skip("AWS creds not set")
    # Carol has a tiny $0.50 budget. Make a few calls and expect the next to be refused.
    carol = user_key(gateway, "carol")
    # 10 cheap calls should stay under budget; but the key `max_budget` is $0.01
    # on the ephemeral budget-test key created below.
    import os
    master = os.environ["LITELLM_MASTER_KEY"] if gateway == "litellm" else os.environ["BIFROST_ADMIN_API_KEY"]
    if gateway == "litellm":
        body = json.dumps({"key_alias": "budget-tripwire",
                           "models": ["bedrock-small"], "max_budget": 0.01,
                           "budget_duration": "30d"}).encode()
        r = urllib.request.urlopen(urllib.request.Request(
            "http://localhost:4000/key/generate", data=body, method="POST",
            headers={"Authorization": f"Bearer {master}", "Content-Type": "application/json"}),
            timeout=10)
        ephemeral = json.loads(r.read())["key"]
    else:
        pytest.skip("Bifrost budget test lives in gateways/bifrost — see README §5.2")
    for _ in range(3):
        _call_chat(gateway, ephemeral, "bedrock-small", [{"role": "user", "content": "x"}])
    code, _ = _call_chat(gateway, ephemeral, "bedrock-small",
                        [{"role": "user", "content": "x"}])
    assert code in (400, 401, 402, 403, 429), f"expected budget rejection, got HTTP {code}"


# Row 3: model allow-list.
def test_row3_model_allowlist(gateway, user_key):
    if not _bedrock_ok():
        pytest.skip("AWS creds not set")
    carol = user_key(gateway, "carol")
    code, _ = _call_chat(gateway, carol, "bedrock-large",
                        [{"role": "user", "content": "hi"}])
    assert code >= 400, f"carol should be refused large model, got {code}"


# Rows 4-5 (clients, Claude Code): manual.
def test_row4_clients(gateway):
    pytest.skip("Manual — see README §5.4")


def test_row5_claude_code(gateway):
    pytest.skip("Manual — see README §5.5")


# Row 6: observability — out of scope in this lab (no Langfuse).
# Row 7: monthly spend.
def test_row7_monthly_spend(gateway, user_key):
    if gateway != "litellm":
        pytest.skip("Bifrost: see /api/governance/analytics — manual")
    import os
    master = os.environ["LITELLM_MASTER_KEY"]
    req = urllib.request.Request("http://localhost:4000/global/spend/report",
                                 headers={"Authorization": f"Bearer {master}"})
    try:
        urllib.request.urlopen(req, timeout=10).read()
    except Exception as e:
        pytest.fail(f"spend report endpoint not reachable: {e}")


# Row 8: load — handled by load/, not pytest.
def test_row8_load_see_report(gateway):
    pytest.skip("See `just load ai`")
