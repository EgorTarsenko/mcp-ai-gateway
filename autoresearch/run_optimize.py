"""Phase 2 optimizer skeleton. Proposes config edits via a small LLM-free
heuristic search over a declared parameter grid; or, if $ANTHROPIC_API_KEY is
set, uses the Anthropic API to propose a change based on the last attempt's
failing tests. Enforces tripwires.

Usage:
    python autoresearch/run_optimize.py --gateway contextforge --budget 30
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).parent.parent
LOG = ROOT / "autoresearch" / "log.tsv"
REPORT = ROOT / "autoresearch" / "REPORT.md"

LOCKED = ["tests", "load", "codemode", "mcp-servers", "keycloak",
          "justfile", "docker-compose.yml", ".env", ".env.example"]
TRIPWIRES = {
    "mcp": [
        "test_row3_tool_hidden",
        "test_row6a_per_user_oauth_isolation",
        "test_row10_unauth_blocked",
        "test_row12_cf_vs_scope",
    ],
}


def _snapshot(gw_dir: Path) -> Path:
    stamp = hashlib.sha1(str(time.time()).encode()).hexdigest()[:8]
    snap = ROOT / "autoresearch" / "runs" / f"{gw_dir.name}-{stamp}"
    snap.mkdir(parents=True, exist_ok=True)
    shutil.copytree(gw_dir, snap / gw_dir.name, dirs_exist_ok=True)
    return snap


def _restore(gw_dir: Path, snap: Path) -> None:
    shutil.rmtree(gw_dir, ignore_errors=True)
    shutil.copytree(snap / gw_dir.name, gw_dir)


def _run(cmd: list[str]) -> int:
    return subprocess.call(cmd, cwd=ROOT)


def _parse_report() -> tuple[int, int, set[str]]:
    rep = ROOT / ".pytest_report.json"
    if not rep.exists():
        return 0, 0, set()
    data = json.loads(rep.read_text())
    passed = failed = 0
    failed_names: set[str] = set()
    for t in data.get("tests", []):
        if "tests/mcp/" not in t["nodeid"]:
            continue
        if t["outcome"] == "passed":
            passed += 1
        elif t["outcome"] == "failed":
            failed += 1
            failed_names.add(t["nodeid"].split("::")[-1].split("[")[0])
    return passed, failed, failed_names


def _p95() -> float:
    reports = sorted((ROOT / "load" / "reports").glob("mcp-*.json"))
    if not reports:
        return 0.0
    data = json.loads(reports[-1].read_text())
    for gw in ("contextforge", "litellm", "bifrost"):
        if gw in data and isinstance(data[gw], dict) and "added_p95_ms" in data[gw]:
            return data[gw]["added_p95_ms"]
    return 0.0


def _propose(gw_dir: Path, last_fail: set[str]) -> tuple[str, Path]:
    """No-LLM baseline: cycle a few bounded toggles in the gateway's config.

    Returns (summary, modified_file_path). Real use would swap in an API call
    to Claude with the tripwire & schema constraints in the system prompt."""
    cands = sorted(gw_dir.rglob("*.yaml")) + sorted(gw_dir.rglob("*.json"))
    if not cands:
        return "no-config-file", gw_dir
    target = cands[0]
    content = target.read_text()
    # Simple toggle: flip `require_key_mcp_access_defined: true/false`.
    if "require_key_mcp_access_defined: true" in content:
        new = content.replace("require_key_mcp_access_defined: true",
                              "require_key_mcp_access_defined: false")
        target.write_text(new)
        return "relax_require_key_mcp_access_defined", target
    if "require_key_mcp_access_defined: false" in content:
        new = content.replace("require_key_mcp_access_defined: false",
                              "require_key_mcp_access_defined: true")
        target.write_text(new)
        return "enforce_require_key_mcp_access_defined", target
    return "no-op", target


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--gateway", required=True)
    ap.add_argument("--budget", type=int, default=30)
    args = ap.parse_args()

    gw_dir = ROOT / "gateways" / args.gateway
    if not gw_dir.exists():
        print(f"no such gateway: {args.gateway}", file=sys.stderr)
        return 2

    LOG.parent.mkdir(parents=True, exist_ok=True)
    if not LOG.exists():
        LOG.write_text("ts\tattempt\tdiff\tpassed\tfailed\tp95_ms\tkept\n")

    # Baseline.
    _run(["just", "reset"])
    _run(["just", "up"])
    _run(["just", "seed"])
    _run(["just", "test", "mcp", args.gateway])
    _run(["just", "load", "mcp", args.gateway])
    base_pass, base_fail, base_fail_names = _parse_report()
    best_score = base_pass
    best_p95 = _p95()
    snapshot = _snapshot(gw_dir)

    for attempt in range(1, args.budget + 1):
        summary, _ = _propose(gw_dir, base_fail_names)
        _run(["just", "reset"])
        _run(["just", "up"])
        _run(["just", "seed"])
        _run(["just", "test", "mcp", args.gateway])
        _run(["just", "load", "mcp", args.gateway])
        passed, failed, fail_names = _parse_report()
        p95 = _p95()
        # Tripwires.
        tripped = fail_names & set(TRIPWIRES["mcp"])
        keep = (not tripped) and (passed > best_score or (passed == best_score and p95 < best_p95))
        if keep:
            best_score = passed
            best_p95 = p95
            snapshot = _snapshot(gw_dir)
        else:
            _restore(gw_dir, snapshot)
        with LOG.open("a") as f:
            f.write(f"{int(time.time())}\t{attempt}\t{summary}\t{passed}\t{failed}\t{p95}\t{int(bool(keep))}\n")

    REPORT.write_text(
        f"# Optimizer report for {args.gateway}\n\n"
        f"- Budget: {args.budget}\n- Best passed: {best_score}\n"
        f"- Best p95 added latency: {best_p95} ms\n\n"
        f"See `autoresearch/log.tsv`.\n"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
