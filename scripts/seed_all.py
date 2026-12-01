#!/usr/bin/env python3
"""Idempotent orchestrator — calls per-gateway seed modules.

Each module is responsible for:
  - creating teams (data-eng, analytics, business)
  - mapping Keycloak users/groups to the gateway's team concept
  - registering mock MCP servers with correct auth
  - scoping tools per team
  - creating virtual keys and model/MCP allow-lists per user

Re-running produces the same state. Prints a one-line summary per gateway;
secrets are never echoed."""
from __future__ import annotations

import importlib
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

GATEWAYS = ["contextforge", "litellm", "bifrost"]


def _wait_ready(name: str, url: str, timeout: int = 180) -> bool:
    import urllib.request
    start = time.time()
    while time.time() - start < timeout:
        try:
            with urllib.request.urlopen(url, timeout=3) as r:
                if r.status < 500:
                    return True
        except Exception:
            pass
        time.sleep(2)
    print(f"[seed] {name}: not ready at {url} within {timeout}s", file=sys.stderr)
    return False


def main() -> int:
    # Wait for the gateways to be reachable.
    checks = {
        "keycloak": "http://localhost:8180/realms/lab/.well-known/openid-configuration",
        "contextforge": "http://localhost:4444/health",
        "litellm": "http://localhost:4000/health/liveliness",
        "bifrost": "http://localhost:8080/health",
    }
    for name, url in checks.items():
        ok = _wait_ready(name, url)
        if not ok and name == "keycloak":
            return 1  # Keycloak is required.

    rc = 0
    for gw in GATEWAYS:
        try:
            mod = importlib.import_module(f"gateways.{gw}.seed")
            mod.main()
            print(f"[seed] {gw}: ok")
        except Exception as e:
            print(f"[seed] {gw}: FAILED — {type(e).__name__}: {e}", file=sys.stderr)
            rc = 1
    return rc


if __name__ == "__main__":
    sys.exit(main())
