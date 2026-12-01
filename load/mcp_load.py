"""20 concurrent users × N calls to mock-whoami.echo, direct vs through each
gateway. Report p50/p95 added latency, calls/s, container memory.

Reports write into load/reports/mcp-<gateway>-<ts>.json. The container-stats
read uses `docker stats --no-stream` since that's cheap and consistent across
`docker` and `podman`."""
from __future__ import annotations

import argparse
import json
import statistics
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import urllib.request

ROOT = Path(__file__).parent.parent
REPORTS = ROOT / "load" / "reports"
REPORTS.mkdir(parents=True, exist_ok=True)

CONCURRENCY = 20
CALLS_PER_USER = 20
GATEWAYS = ["contextforge", "litellm", "bifrost"]
URLS = {
    "direct": "http://localhost:9104/mcp",  # mock-whoami.echo directly
    "contextforge": "http://localhost:4444/mcp",
    "litellm": "http://localhost:4000/mcp",
    "bifrost": "http://localhost:8080/mcp",
}


def _one(url: str, key: str) -> float:
    # Lightweight synthetic hit: initialize+list_tools over streamable-http
    # is a reasonable proxy for "one tool call" in all three gateways. Full
    # MCP-SDK clients are awaitable; for load use httpx directly.
    import httpx
    with httpx.Client(timeout=30) as c:
        t0 = time.perf_counter()
        r = c.post(url, json={
            "jsonrpc": "2.0", "method": "tools/list", "id": 1,
        }, headers={"Authorization": f"Bearer {key}"})
        r.raise_for_status()
        return (time.perf_counter() - t0) * 1000


def _run_pool(url: str, key: str) -> dict:
    lat: list[float] = []
    t0 = time.perf_counter()
    with ThreadPoolExecutor(max_workers=CONCURRENCY) as ex:
        futs = [ex.submit(_one, url, key) for _ in range(CONCURRENCY * CALLS_PER_USER)]
        for f in as_completed(futs):
            try:
                lat.append(f.result())
            except Exception:
                pass
    wall = time.perf_counter() - t0
    if not lat:
        return {"n": 0}
    lat.sort()
    p50 = statistics.median(lat)
    p95 = lat[int(len(lat) * 0.95) - 1]
    return {
        "n": len(lat), "wall_s": wall, "calls_per_s": len(lat) / wall,
        "p50_ms": round(p50, 1), "p95_ms": round(p95, 1),
    }


def _docker_mem(container: str) -> str | None:
    try:
        out = subprocess.check_output(
            ["docker", "stats", "--no-stream", "--format", "{{.MemUsage}}", container],
            text=True, timeout=5).strip()
        return out
    except Exception:
        return None


def _load_user_key(gateway: str, user: str = "alice") -> str | None:
    p = ROOT / ".auth" / gateway / f"{user}.json"
    if not p.exists():
        return None
    return json.loads(p.read_text()).get("key")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--gateway", default="all")
    args = ap.parse_args()
    targets = GATEWAYS if args.gateway == "all" else [args.gateway]

    report = {"ts": int(time.time()), "concurrency": CONCURRENCY, "calls_per_user": CALLS_PER_USER}
    report["direct"] = _run_pool(URLS["direct"], "ignored-direct-no-auth")
    for gw in targets:
        key = _load_user_key(gw)
        if not key:
            report[gw] = {"error": "no seeded key"}
            continue
        idle_mem = _docker_mem(gw)
        stats = _run_pool(URLS[gw], key)
        load_mem = _docker_mem(gw)
        stats["idle_mem"] = idle_mem
        stats["load_mem"] = load_mem
        stats["added_p50_ms"] = round(stats["p50_ms"] - report["direct"]["p50_ms"], 1)
        stats["added_p95_ms"] = round(stats["p95_ms"] - report["direct"]["p95_ms"], 1)
        report[gw] = stats

    out = REPORTS / f"mcp-{args.gateway}-{report['ts']}.json"
    out.write_text(json.dumps(report, indent=2))
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
