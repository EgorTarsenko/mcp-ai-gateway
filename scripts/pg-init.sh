#!/usr/bin/env bash
# Idempotent — creates each database if it does not already exist.
# Runs every compose-up via the `pg-init` service, which depends on postgres
# being healthy. Re-running is a no-op.
set -euo pipefail

: "${PGHOST:=postgres}"
: "${PGPORT:=5432}"
: "${PGUSER:=postgres}"
: "${PGPASSWORD:?PGPASSWORD must be set}"
export PGHOST PGPORT PGUSER PGPASSWORD

for db in lab_litellm lab_contextforge lab_keycloak; do
  echo "pg-init: ensuring database $db"
  psql -v ON_ERROR_STOP=1 -d postgres -tAc \
    "SELECT 1 FROM pg_database WHERE datname='$db'" | grep -q 1 \
    || psql -v ON_ERROR_STOP=1 -d postgres -c "CREATE DATABASE $db"
done

echo "pg-init: done"
