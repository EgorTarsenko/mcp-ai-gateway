## Local lab for MCP + AI gateways.
## See README.md for architecture and prerequisites.
##
## `just` with no arguments lists every recipe.

set dotenv-load := true
set positional-arguments := true

export COMPOSE_PROJECT_NAME := env_var_or_default("COMPOSE_PROJECT_NAME", "mcp-ai-gateway")

# Default: list all recipes.
default:
    @just --list

# Generate random local secrets into .env. Idempotent — only replaces values
# matching `replace_me*`. AWS values are left blank for you to fill in.
secrets:
    #!/usr/bin/env bash
    set -euo pipefail
    if [ ! -f .env ]; then cp .env.example .env; fi
    python3 scripts/gen_secrets.py .env
    echo "✔ .env ready. Fill in AWS_* before running Bedrock tests."

# Fail if .env or any AWS key is tracked, or if gitleaks finds anything.
check-secrets:
    #!/usr/bin/env bash
    set -euo pipefail
    bad=$(git ls-files | grep -E '^(\.env$|\.env\.(?!example$))' || true)
    if [ -n "$bad" ]; then echo "ERROR: committed secret files: $bad" >&2; exit 1; fi
    # AKIA / ASIA style AWS access keys — never allow them in tracked files.
    if git ls-files | xargs grep -EIn '(AKIA|ASIA)[A-Z0-9]{16}' 2>/dev/null | grep -v '\.env\.example'; then
      echo "ERROR: AWS access key id pattern found in tracked files" >&2; exit 1
    fi
    if command -v docker >/dev/null 2>&1 && docker image inspect zricethezav/gitleaks:latest >/dev/null 2>&1; then
      docker run --rm -v "$PWD:/repo" zricethezav/gitleaks:latest detect --source /repo --no-git -v
    fi
    echo "✔ no secrets committed"

# Bring the full default stack up.
up *flags:
    docker compose up -d --remove-orphans {{flags}}

# Bring everything down (keep volumes).
down:
    docker compose down --remove-orphans

# Hard reset: stop everything, drop volumes, recreate dirs.
reset:
    docker compose down --remove-orphans --volumes
    rm -rf data/

# Follow logs for a specific service (or all).
logs service="":
    #!/usr/bin/env bash
    if [ -z "{{service}}" ]; then docker compose logs -f --tail=200; else docker compose logs -f --tail=200 "{{service}}"; fi

# Container status.
ps:
    docker compose ps

# Start the Open WebUI client profile (connects to LiteLLM).
clients *flags:
    docker compose --profile clients up -d {{flags}}

# Start the gRPC mock profile (ContextForge gRPC-to-MCP).
grpc *flags:
    docker compose --profile grpc up -d {{flags}}

# Seed Keycloak, all three gateways, and shared mock-secure/dataset state.
# Idempotent.
seed:
    @just check-secrets
    python3 scripts/seed_all.py

# End-to-end smoke: seed → /mcp handshake → OIDC → 1 Track A row → 1 Bedrock call.
smoke:
    python3 scripts/smoke.py

# Verify every USECASES.md recipe runs cleanly against the live stack.
verify:
    python3 scripts/verify_usecases.py

# Run tests. tracks = all|mcp|ai, gateways = all|contextforge|litellm|bifrost
test track="all" gateway="all":
    @just check-secrets
    python3 scripts/run_tests.py --track "{{track}}" --gateway "{{gateway}}"

# Run load tests.
load track="all" gateway="all":
    python3 scripts/run_load.py --track "{{track}}" --gateway "{{gateway}}"

# Code Mode comparison (Bifrost on vs off, 3 runs median).
codemode:
    python3 codemode/run_codemode.py

# Phase 2: config optimizer for one gateway.
optimize gateway budget="30":
    python3 autoresearch/run_optimize.py --gateway "{{gateway}}" --budget "{{budget}}"
