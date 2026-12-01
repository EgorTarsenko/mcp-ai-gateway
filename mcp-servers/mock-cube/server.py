"""Mock Cube MCP server. Streamable HTTP on :8000/mcp.

Responses include the *received* caller identity & credential (from request
headers). Used to verify identity forwarding — but the backend still
authenticates as the gateway/service account, not the end user."""
from __future__ import annotations

from mcp.server.fastmcp import FastMCP, Context

mcp = FastMCP("mock-cube", host="0.0.0.0", port=8000)

CUBES = {
    "enrollment_counts": {"dimensions": ["school_id", "grade"], "measures": ["count"]},
    "student_gpa": {"dimensions": ["student_id"], "measures": ["avg_gpa"]},
}


def _received_identity(ctx: Context | None) -> dict:
    headers = {}
    try:
        req = ctx.request_context.request  # type: ignore[attr-defined]
        headers = dict(req.headers)
    except Exception:
        pass
    return {
        "x-user": headers.get("x-user-id") or headers.get("x-end-user"),
        "x-user-email": headers.get("x-user-email"),
        "x-team": headers.get("x-user-team") or headers.get("x-team"),
        "authorization": _mask(headers.get("authorization", "")),
    }


def _mask(v: str) -> str:
    if not v:
        return ""
    return v[:8] + "…" + v[-4:] if len(v) > 12 else "***"


@mcp.tool()
def list_cubes(ctx: Context) -> dict:
    return {"cubes": list(CUBES.keys()), "received_identity": _received_identity(ctx)}


@mcp.tool()
def query_metric(metric: str, filters: dict | None = None, ctx: Context = None) -> dict:
    if metric not in CUBES:
        return {"error": f"unknown metric: {metric}"}
    return {
        "metric": metric,
        "filters": filters or {},
        "result": [{"school_id": 1, "count": 42}],
        "received_identity": _received_identity(ctx),
    }


if __name__ == "__main__":
    mcp.run(transport="streamable-http")
