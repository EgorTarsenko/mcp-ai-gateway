"""Bifrost Code Mode comparison. Runs the same multi-step prompt 3× with Code
Mode on and 3× with Code Mode off; reports median tokens, latency, round-trips.
Uses BEDROCK_MODEL_SMALL. Cost-guarded."""
from __future__ import annotations

import json
import os
import statistics
import time
from pathlib import Path
from urllib import request

ROOT = Path(__file__).parent.parent
RUNS = ROOT / "codemode" / "runs"
RUNS.mkdir(parents=True, exist_ok=True)

PROMPT = (
    "List dbt models downstream of stg_students, then for each model's "
    "corresponding Airflow DAG get the latest run, and summarise failures."
)


def _call(code_mode: bool, model: str, key: str) -> dict:
    # When code_mode=True, point at the `mock_secure_codemode`-style VK that
    # has `is_code_mode_client: true` on its MCP clients. Here we pass a
    # header toggle `x-bf-code-mode` which (in current Bifrost) switches the
    # behaviour for the request — fall back to per-VK setting if header is
    # not honoured.
    body = {"model": model,
            "messages": [{"role": "user", "content": PROMPT}],
            "max_tokens": 50, "user": "codemode"}
    headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
    if code_mode:
        headers["x-bf-mcp-include-tools"] = "mock_dbt-*,mock_airflow-*"
        headers["x-bf-code-mode"] = "true"
    req = request.Request("http://localhost:8080/v1/chat/completions",
                          data=json.dumps(body).encode(), method="POST",
                          headers=headers)
    t0 = time.perf_counter()
    with request.urlopen(req, timeout=120) as r:
        data = json.loads(r.read())
    elapsed = time.perf_counter() - t0
    usage = data.get("usage", {})
    return {
        "elapsed_s": round(elapsed, 2),
        "prompt_tokens": usage.get("prompt_tokens"),
        "completion_tokens": usage.get("completion_tokens"),
        "turns": data.get("_bifrost_round_trips"),  # may be absent
        "ok": True,
        "excerpt": (data.get("choices", [{}])[0].get("message", {}).get("content") or "")[:200],
    }


def main() -> int:
    if not os.environ.get("AWS_ACCESS_KEY_ID"):
        print("No AWS creds; skipping. Set AWS_* in .env.")
        return 0
    key_file = ROOT / ".auth" / "bifrost" / "alice.json"
    if not key_file.exists():
        print("No Bifrost vk — run `just seed` first.")
        return 1
    vk = json.loads(key_file.read_text())["key"]
    model = os.environ["BEDROCK_MODEL_SMALL"]

    report = {"model": model, "on": [], "off": []}
    for i in range(3):
        report["off"].append(_call(False, model, vk))
    for i in range(3):
        report["on"].append(_call(True, model, vk))

    def med(key: str, bucket: list[dict]) -> float | None:
        vals = [r[key] for r in bucket if isinstance(r.get(key), (int, float))]
        return round(statistics.median(vals), 2) if vals else None

    report["median"] = {
        "off_elapsed_s": med("elapsed_s", report["off"]),
        "on_elapsed_s": med("elapsed_s", report["on"]),
        "off_prompt_tokens": med("prompt_tokens", report["off"]),
        "on_prompt_tokens": med("prompt_tokens", report["on"]),
    }
    out = RUNS / f"codemode-{int(time.time())}.json"
    out.write_text(json.dumps(report, indent=2))
    print(json.dumps(report["median"], indent=2))
    return 0


if __name__ == "__main__":
    import sys
    sys.exit(main())
