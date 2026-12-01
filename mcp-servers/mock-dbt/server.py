"""Mock dbt MCP server. Streamable HTTP on :8000/mcp.

Shared service-account auth: every caller must present
`Authorization: Bearer <SHARED_SERVICE_TOKEN>`. The gateway forwards the
same credential for every end-user — this mock does not care who the user is.
"""
from __future__ import annotations

import os
from mcp.server.fastmcp import FastMCP

SHARED_TOKEN = os.environ.get("SHARED_SERVICE_TOKEN", "")

mcp = FastMCP("mock-dbt", host="0.0.0.0", port=8000)

MODELS = {
    "stg_students": {"deps": [], "downstream": ["dim_students", "fct_enrollments"]},
    "stg_schools": {"deps": [], "downstream": ["dim_schools"]},
    "dim_students": {"deps": ["stg_students"], "downstream": ["fct_enrollments"]},
    "dim_schools": {"deps": ["stg_schools"], "downstream": ["fct_enrollments"]},
    "fct_enrollments": {"deps": ["dim_students", "dim_schools"], "downstream": []},
}


@mcp.tool()
def list_models() -> list[str]:
    """List every dbt model."""
    return sorted(MODELS.keys())


@mcp.tool()
def get_lineage(model: str) -> dict:
    """Return upstream deps and downstream dependents for a model."""
    if model not in MODELS:
        return {"error": f"unknown model: {model}"}
    return {"model": model, **MODELS[model]}


@mcp.tool()
def compile_sql(model: str) -> str:
    """Return compiled SQL for a model (read-only)."""
    if model not in MODELS:
        return f"-- unknown model: {model}"
    return f"-- compiled {model}\nSELECT * FROM {model}_raw;"


@mcp.tool()
def run_model(model: str) -> dict:
    """WRITE tool: materialize a model."""
    if model not in MODELS:
        return {"error": f"unknown model: {model}"}
    return {"model": model, "status": "success", "rows": 42}


if __name__ == "__main__":
    mcp.run(transport="streamable-http")
