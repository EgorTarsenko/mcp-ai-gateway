"""Mock Airflow MCP server. Streamable HTTP on :8000/mcp.
Shared service-account credential; see mock-dbt for the pattern."""
from __future__ import annotations

import os
from mcp.server.fastmcp import FastMCP

SHARED_TOKEN = os.environ.get("SHARED_SERVICE_TOKEN", "")

mcp = FastMCP("mock-airflow", host="0.0.0.0", port=8000)

DAGS = {
    "stg_students_dag": {"paused": False, "runs": [{"id": 101, "state": "success"}]},
    "dim_schools_dag": {"paused": False, "runs": [{"id": 102, "state": "failed"}]},
    "fct_enrollments_dag": {"paused": True, "runs": [{"id": 103, "state": "success"}]},
}


@mcp.tool()
def list_dags() -> list[str]:
    return sorted(DAGS.keys())


@mcp.tool()
def get_dag_runs(dag_id: str) -> dict:
    if dag_id not in DAGS:
        return {"error": f"unknown dag: {dag_id}"}
    return {"dag_id": dag_id, "runs": DAGS[dag_id]["runs"]}


@mcp.tool()
def trigger_dag(dag_id: str) -> dict:
    """WRITE tool: trigger a DAG run."""
    if dag_id not in DAGS:
        return {"error": f"unknown dag: {dag_id}"}
    return {"dag_id": dag_id, "run_id": 999, "state": "running"}


@mcp.tool()
def pause_dag(dag_id: str) -> dict:
    """WRITE tool: pause a DAG."""
    if dag_id not in DAGS:
        return {"error": f"unknown dag: {dag_id}"}
    DAGS[dag_id]["paused"] = True
    return {"dag_id": dag_id, "paused": True}


if __name__ == "__main__":
    mcp.run(transport="streamable-http")
