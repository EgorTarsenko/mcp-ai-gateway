"""Mock REST API with an OpenAPI 3.1 spec for OpenAPI → MCP tests.
Exposes /schools, /schools/{id}, /students?school_id=.
Fetch the spec at /openapi.json."""
from __future__ import annotations

from fastapi import FastAPI, HTTPException

app = FastAPI(
    title="Lab mock-rest-api",
    version="0.1.0",
    description="Pretend school SIS used for OpenAPI-to-MCP tests.",
)

SCHOOLS = [
    {"id": 1, "name": "Riverside Elementary"},
    {"id": 2, "name": "Hilltop High"},
]
STUDENTS = [
    {"id": 10, "name": "Ada", "school_id": 1},
    {"id": 11, "name": "Grace", "school_id": 1},
    {"id": 12, "name": "Linus", "school_id": 2},
]


@app.get("/schools")
def list_schools() -> list[dict]:
    return SCHOOLS


@app.get("/schools/{school_id}")
def get_school(school_id: int) -> dict:
    for s in SCHOOLS:
        if s["id"] == school_id:
            return s
    raise HTTPException(404, "not found")


@app.get("/students")
def list_students(school_id: int | None = None) -> list[dict]:
    if school_id is None:
        return STUDENTS
    return [s for s in STUDENTS if s["school_id"] == school_id]


@app.get("/healthz")
def healthz() -> dict:
    return {"ok": True}
