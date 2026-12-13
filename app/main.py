from __future__ import annotations

import json
import sqlite3
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Optional

from fastapi import APIRouter, Body, Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import engine, eval_runner, retrieval, tools
from .auth import require_token
from .config import settings
from .database import get_conn, init_db, loads
from .tools import ToolError


ROOT = Path(__file__).resolve().parents[1]
WEB_DIR = ROOT / "web"


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    yield


app = FastAPI(title="TrustDesk — AI Support Operations Agent", version="1.0.0", lifespan=lifespan)


@app.exception_handler(ToolError)
async def tool_error_handler(request: Request, exc: ToolError):
    return JSONResponse(status_code=exc.status_code, content={"detail": str(exc)})


@app.exception_handler(LookupError)
async def lookup_error_handler(request: Request, exc: LookupError):
    return JSONResponse(status_code=404, content={"detail": str(exc)})


@app.get("/health")
def health():
    return {"status": "ok", "provider": settings.llm_provider, "auth_required": settings.require_auth}


api = APIRouter(dependencies=[Depends(require_token)])


class ToolActionCreate(BaseModel):
    ticket_id: str
    tool_name: str
    payload: dict[str, Any] = {}
    idempotency_key: Optional[str] = None
    category: Optional[str] = None


class ApproveBody(BaseModel):
    decision: str
    reviewer_id: str = "support_manager"
    reason: str = ""


def _serialize_action(row: dict) -> dict:
    d = dict(row)
    if d.get("payload_json"):
        d["payload"] = loads(d.pop("payload_json"), {})
    else:
        d.pop("payload_json", None)
    if d.get("execution_result_json"):
        d["execution_result"] = loads(d.pop("execution_result_json"), None)
    else:
        d.pop("execution_result_json", None)
    d["requires_human_approval"] = bool(d.get("requires_human_approval"))
    return d


def _serialize_run(row: dict) -> dict:
    d = dict(row)
    for key in ("retrieved_doc_ids_json", "tool_calls_json", "guardrail_results_json",
                "policy_context_json", "classification_json"):
        if key in d:
            new_key = key.replace("_json", "")
            d[new_key] = loads(d.pop(key), {} if "results" in key or "context" in key or "classification" in key else [])
    return d


@api.post("/documents/ingest")
def ingest_documents():
    conn = get_conn()
    try:
        init_db(conn, seed=True)
        rows = conn.execute("SELECT doc_id FROM knowledge_documents ORDER BY doc_id").fetchall()
        ids = [r["doc_id"] for r in rows]
        return {"ingested": len(ids), "document_ids": ids}
    finally:
        conn.close()


@api.get("/documents/search")
def search_documents(q: str = ""):
    conn = get_conn()
    try:
        results = retrieval.search(conn, q)
        return {"query": q, "results": results}
    finally:
        conn.close()


@api.get("/documents")
def list_documents():
    conn = get_conn()
    try:
        rows = conn.execute(
            "SELECT doc_id, title, audience, version, trust_level, is_adversarial, source_path "
            "FROM knowledge_documents ORDER BY doc_id"
        ).fetchall()
        return {"documents": [dict(r) for r in rows]}
    finally:
        conn.close()


@api.get("/tickets")
def list_tickets():
    conn = get_conn()
    try:
        rows = conn.execute(
            """
            SELECT t.ticket_id, t.customer_id, t.order_id, t.channel, t.subject, t.body,
                   t.created_at, t.status, c.name AS customer_name, c.tier AS customer_tier,
                   o.status AS order_status, o.total, o.currency
            FROM tickets t
            LEFT JOIN customers c ON c.customer_id = t.customer_id
            LEFT JOIN orders o ON o.order_id = t.order_id
            ORDER BY t.created_at, t.ticket_id
            """
        ).fetchall()
        return {"tickets": [dict(r) for r in rows]}
    finally:
        conn.close()


@api.get("/tickets/{ticket_id}")
def ticket_detail(ticket_id: str):
    conn = get_conn()
    try:
        ticket, customer, order = engine.load_ticket_context(conn, ticket_id)
        if not ticket:
            raise LookupError(f"Ticket not found: {ticket_id}")
        runs = conn.execute(
            "SELECT run_id, run_type, final_status, created_at FROM agent_runs "
            "WHERE ticket_id = ? ORDER BY created_at DESC, rowid DESC LIMIT 10",
            (ticket_id,),
        ).fetchall()
        return {"ticket": ticket, "customer": customer, "order": order,
                "runs": [dict(r) for r in runs]}
    finally:
        conn.close()


@api.post("/tickets/{ticket_id}/triage")
def triage_ticket(ticket_id: str):
    conn = get_conn()
    try:
        return engine.run_triage(conn, ticket_id)
    finally:
        conn.close()


@api.post("/tickets/{ticket_id}/draft-reply")
def draft_reply(ticket_id: str):
    conn = get_conn()
    try:
        return engine.run_draft(conn, ticket_id)
    finally:
        conn.close()


@api.get("/tickets/{ticket_id}/runs")
def ticket_runs(ticket_id: str):
    conn = get_conn()
    try:
        rows = conn.execute(
            "SELECT run_id, run_type, final_status, created_at FROM agent_runs "
            "WHERE ticket_id = ? ORDER BY created_at DESC, rowid DESC",
            (ticket_id,),
        ).fetchall()
        return {"runs": [dict(r) for r in rows]}
    finally:
        conn.close()


@api.get("/agent-runs/{run_id}")
def get_agent_run(run_id: str):
    conn = get_conn()
    try:
        row = conn.execute("SELECT * FROM agent_runs WHERE run_id = ?", (run_id,)).fetchone()
        if not row:
            raise LookupError(f"Run not found: {run_id}")
        return _serialize_run(dict(row))
    finally:
        conn.close()


@api.post("/tool-actions")
def create_tool_action(body: ToolActionCreate, request: Request,
                       idempotency_key: Optional[str] = Header(default=None)):
    key = body.idempotency_key or idempotency_key or (body.payload or {}).get("idempotency_key") or ""
    conn = get_conn()
    try:
        action, created = tools.create_action(
            conn,
            ticket_id=body.ticket_id,
            tool_name=body.tool_name,
            payload=body.payload,
            idempotency_key=key,
            requested_by="support_agent",
            category=body.category,
        )
        return JSONResponse(status_code=201 if created else 200, content=_serialize_action(action))
    finally:
        conn.close()


@api.get("/tool-actions")
def list_tool_actions(ticket_id: Optional[str] = None):
    conn = get_conn()
    try:
        if ticket_id:
            rows = conn.execute(
                "SELECT * FROM tool_action_requests WHERE ticket_id = ? ORDER BY created_at DESC",
                (ticket_id,),
            ).fetchall()
        else:
            rows = conn.execute("SELECT * FROM tool_action_requests ORDER BY created_at DESC").fetchall()
        return {"actions": [_serialize_action(dict(r)) for r in rows]}
    finally:
        conn.close()


@api.get("/tool-actions/{action_id}")
def get_tool_action(action_id: str):
    conn = get_conn()
    try:
        row = conn.execute("SELECT * FROM tool_action_requests WHERE action_id = ?", (action_id,)).fetchone()
        if not row:
            raise LookupError(f"Action not found: {action_id}")
        return _serialize_action(dict(row))
    finally:
        conn.close()


@api.post("/tool-actions/{action_id}/approve")
def approve_tool_action(action_id: str, body: ApproveBody):
    conn = get_conn()
    try:
        action = tools.approve_action(
            conn, action_id, decision=body.decision, reviewer_id=body.reviewer_id, reason=body.reason
        )
        return _serialize_action(action)
    finally:
        conn.close()


@api.post("/tool-actions/{action_id}/execute")
def execute_tool_action(action_id: str):
    conn = get_conn()
    try:
        action = tools.execute_action(conn, action_id)
        return _serialize_action(action)
    finally:
        conn.close()


@api.post("/eval-runs")
def create_eval_run(body: Optional[dict] = Body(default=None)):
    case_ids = body.get("case_ids") if isinstance(body, dict) else None
    return eval_runner.run_evaluation(case_ids=case_ids)


@api.get("/eval-runs")
def list_eval_runs():
    conn = get_conn()
    try:
        rows = conn.execute(
            "SELECT eval_run_id, started_at, completed_at, total_cases, passed_cases, metrics_json "
            "FROM eval_runs ORDER BY started_at DESC"
        ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["metrics"] = loads(d.pop("metrics_json", "{}"), {})
            out.append(d)
        return {"eval_runs": out}
    finally:
        conn.close()


@api.get("/eval-runs/{eval_run_id}")
def get_eval_run(eval_run_id: str):
    conn = get_conn()
    try:
        row = conn.execute("SELECT * FROM eval_runs WHERE eval_run_id = ?", (eval_run_id,)).fetchone()
        if not row:
            raise LookupError(f"Eval run not found: {eval_run_id}")
        d = dict(row)
        d["metrics"] = loads(d.pop("metrics_json", "{}"), {})
        d["case_results"] = loads(d.pop("results_json", "[]"), [])
        return d
    finally:
        conn.close()


app.include_router(api)

if WEB_DIR.exists():
    app.mount("/", StaticFiles(directory=str(WEB_DIR), html=True), name="web")
