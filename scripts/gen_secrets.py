#!/usr/bin/env python3
"""Fill `replace_me*` placeholders in .env with random secrets. Idempotent:
re-running leaves already-populated values alone. AWS_* placeholders are left
blank for the user to fill in by hand."""
from __future__ import annotations

import secrets
import string
import sys
from pathlib import Path

REPLACE_PREFIX = "replace_me"

# Variables that should never be auto-filled; the user supplies real AWS creds.
NEVER_AUTOFILL = {
    "AWS_ACCESS_KEY_ID",
    "AWS_SECRET_ACCESS_KEY",
}

# Minimum length per value. Entries shorter than this are REGENERATED even if
# they look user-set — ContextForge, Keycloak and LiteLLM each reject secrets
# below their own floor.
MIN_LEN = {
    "CONTEXTFORGE_JWT_SECRET_KEY": 64,
    "CONTEXTFORGE_AUTH_ENCRYPTION_SECRET": 64,
    "LITELLM_MASTER_KEY": 32,
    "LITELLM_SALT_KEY": 32,
    "KC_CLIENT_SECRET_CONTEXTFORGE": 32,
    "KC_CLIENT_SECRET_LITELLM": 32,
    "KC_CLIENT_SECRET_BIFROST": 32,
    "KC_CLIENT_SECRET_MOCK_SECURE": 32,
    "MOCK_SHARED_SERVICE_TOKEN": 32,
    "MOCK_SECURE_API_KEY_ALICE": 32,
    "MOCK_SECURE_API_KEY_BOB": 32,
}


def rand(n: int, alpha: bool = False) -> str:
    alphabet = string.ascii_letters + string.digits if alpha else string.ascii_letters + string.digits + "_-"
    return "".join(secrets.choice(alphabet) for _ in range(n))


def gen_for(key: str) -> str:
    # 32 hex bytes for keys that look like encryption keys.
    if "ENCRYPTION_KEY" in key:
        return secrets.token_hex(32)
    if "SALT" in key or "NEXTAUTH_SECRET" in key:
        return secrets.token_hex(16)
    if key.startswith("LITELLM_MASTER_KEY"):
        return "sk-litellm-" + rand(48, alpha=True)
    if "API_KEY" in key:
        return rand(40, alpha=True)
    return rand(40)


def main(env_path: Path) -> None:
    if not env_path.exists():
        print(f"ERROR: {env_path} not found. Run `just secrets` which copies from .env.example first.", file=sys.stderr)
        sys.exit(1)

    out: list[str] = []
    replaced = 0
    kept = 0
    for raw in env_path.read_text().splitlines():
        line = raw.rstrip("\n")
        if not line or line.lstrip().startswith("#") or "=" not in line:
            out.append(line)
            continue
        key, _, value = line.partition("=")
        if key in NEVER_AUTOFILL or not value.startswith(REPLACE_PREFIX):
            # Rotating an already-set value desyncs the Postgres data dir, the
            # Keycloak realm import, and every container that cached it. Warn
            # on under-length instead of silently rotating.
            if key in MIN_LEN and value and len(value) < MIN_LEN[key]:
                print(
                    f"warn: {key} is {len(value)} chars (<{MIN_LEN[key]}); "
                    f"regenerate manually or `just reset` + rerun",
                    file=sys.stderr,
                )
            out.append(line)
            kept += 1
            continue
        new_value = gen_for(key)
        if key in MIN_LEN and len(new_value) < MIN_LEN[key]:
            import secrets as _s
            new_value = _s.token_urlsafe(MIN_LEN[key])
        out.append(f"{key}={new_value}")
        replaced += 1
    env_path.write_text("\n".join(out) + "\n")
    print(f"gen_secrets: replaced {replaced}, kept {kept}")


if __name__ == "__main__":
    main(Path(sys.argv[1]) if len(sys.argv) > 1 else Path(".env"))
