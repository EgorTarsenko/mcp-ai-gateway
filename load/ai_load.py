"""20 concurrent users against mock-llm direct vs through each AI gateway.
Measures non-streaming full-response and streaming time-to-first-token (TTFT).
"""
from __future__ import annotations

import argparse
import json
import statistics
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

ROOT = Path(__file__).parent.parent
REPORTS = ROOT / "load" / "reports"
REPORTS.mkdir(parents=True, exist_ok=True)

CONCURRENCY = 20
CALLS_PER_USER = 20
GATEWAYS = ["litellm", "bifrost"]
ENDPOINTS = {
    "direct": ("http://localhost:9301/v1/chat/completions", "mock-small"),
    "litellm": ("http://localhost:4000/v1/chat/completions", "mock-small"),
    "bifrost": ("http://localhost:8080/v1/chat/completions", "mock-small"),
}


def _one(url: str, model: str, key: str, stream: bool) -> tuple[float, float | None]:
    import httpx
    payload = {"model": model, "messages": [{"role": "user", "content": "hi"}],
               "max_tokens": 5, "stream": stream}
    t0 = time.perf_counter()
    with httpx.Client(timeout=30) as c:
        if stream:
            ttft = None
            with c.stream("POST", url, json=payload, headers={"Authorization": f"Bearer {key}"}) as r:
                r.raise_for_status()
                for chunk in r.iter_lines():
                    if chunk and ttft is None:
                        ttft = (time.perf_counter() - t0) * 1000
            return (time.perf_counter() - t0) * 1000, ttft
        r = c.post(url, json=payload, headers={"Authorization": f"Bearer {key}"})
        r.raise_for_status()
    return (time.perf_counter() - t0) * 1000, None


def _run(url: str, model: str, key: str, stream: bool) -> dict:
    lat: list[float] = []
    ttfts: list[float] = []
    t0 = time.perf_counter()
    with ThreadPoolExecutor(max_workers=CONCURRENCY) as ex:
        futs = [ex.submit(_one, url, model, key, stream) for _ in range(CONCURRENCY * CALLS_PER_USER)]
        for f in as_completed(futs):
            try:
                total, ttft = f.result()
                lat.append(total)
                if ttft is not None:
                    ttfts.append(ttft)
            except Exception:
                pass
    wall = time.perf_counter() - t0
    if not lat:
        return {"n": 0}
    lat.sort()
    out = {"n": len(lat), "wall_s": wall, "req_per_s": len(lat) / wall,
           "p50_ms": round(statistics.median(lat), 1),
           "p95_ms": round(lat[int(len(lat) * 0.95) - 1], 1)}
    if ttfts:
        ttfts.sort()
        out["ttft_p50_ms"] = round(statistics.median(ttfts), 1)
        out["ttft_p95_ms"] = round(ttfts[int(len(ttfts) * 0.95) - 1], 1)
    return out


def _docker_mem(container: str) -> str | None:
    try:
        return subprocess.check_output(["docker", "stats", "--no-stream",
                                        "--format", "{{.MemUsage}}", container],
                                       text=True, timeout=5).strip()
    except Exception:
        return None


def _key(gw: str) -> str:
    if gw == "litellm":
        import os
        return os.environ.get("LITELLM_MASTER_KEY", "")
    p = ROOT / ".auth" / gw / "alice.json"
    return json.loads(p.read_text()).get("key", "") if p.exists() else ""


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--gateway", default="all")
    args = ap.parse_args()
    targets = GATEWAYS if args.gateway == "all" else [args.gateway]
    rep = {"ts": int(time.time()), "concurrency": CONCURRENCY, "calls_per_user": CALLS_PER_USER}
    url, model = ENDPOINTS["direct"]
    rep["direct"] = {"nonstream": _run(url, model, "direct", False),
                     "stream": _run(url, model, "direct", True)}
    for gw in targets:
        url, model = ENDPOINTS[gw]
        k = _key(gw)
        if not k:
            rep[gw] = {"error": "no key"}
            continue
        rep[gw] = {"nonstream": _run(url, model, k, False),
                   "stream": _run(url, model, k, True),
                   "mem": _docker_mem(gw)}
        rep[gw]["nonstream"]["added_p95_ms"] = round(
            rep[gw]["nonstream"]["p95_ms"] - rep["direct"]["nonstream"]["p95_ms"], 1)
        if "ttft_p95_ms" in rep[gw]["stream"]:
            rep[gw]["stream"]["added_ttft_p95_ms"] = round(
                rep[gw]["stream"]["ttft_p95_ms"] - rep["direct"]["stream"]["ttft_p95_ms"], 1)

    out = REPORTS / f"ai-{args.gateway}-{rep['ts']}.json"
    out.write_text(json.dumps(rep, indent=2))
    print(json.dumps(rep, indent=2))
    return 0


if __name__ == "__main__":
    import sys
    sys.exit(main())
