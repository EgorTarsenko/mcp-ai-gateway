#!/usr/bin/env python3
"""Dispatch to load/mcp_load.py or load/ai_load.py."""
from __future__ import annotations
import argparse, subprocess, sys
from pathlib import Path
ROOT = Path(__file__).parent.parent

def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--track", default="all")
    ap.add_argument("--gateway", default="all")
    a = ap.parse_args()
    rc = 0
    if a.track in ("all", "mcp"):
        rc |= subprocess.call([sys.executable, str(ROOT / "load" / "mcp_load.py"),
                               "--gateway", a.gateway], cwd=ROOT)
    if a.track in ("all", "ai"):
        rc |= subprocess.call([sys.executable, str(ROOT / "load" / "ai_load.py"),
                               "--gateway", a.gateway], cwd=ROOT)
    return rc

if __name__ == "__main__":
    sys.exit(main())
