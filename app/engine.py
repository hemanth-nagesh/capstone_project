"""Orchestration: context loading, triage, grounded draft generation and traces.

The engine composes retrieval, guardrails, the model adapter and persistence.
It only reads runtime ticket/customer/order/knowledge data. Eval-only expected
labels (``ticket_expected_labels`` / ``eval_cases``) are never queried here.
"""

from __future__ import annotations

import json
import sqlite3
import time
import uuid
from typing import Optional

from . import guardrails as gr
from .adapters import LocalHeuristicAdapter
from .remote import create_adapter
from .config import settings
from .database import get_conn, loads, row_to_dict
from .policy import evaluate_windows
from .retrieval import retrieve_for_ticket


def _new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


def get_adapter():
    # Returns the remote OpenAI-compatible adapter (Grok/Groq) when fully
    # configured, otherwise the offline deterministic local adapter.
    return create_adapter()


def load_ticket_context(conn: sqlite3.Connection, ticket_id: str):
    ticket_row = conn.execute("SELECT * FROM tickets WHERE ticket_id = ?", (ticket_id,)).fetchone()
    if not ticket_row:
        return None, None, None
    ticket = row_to_dict(ticket_row)

    customer = None
    if ticket.get("customer_id"):
        crow = conn.execute(
            "SELECT * FROM customers WHERE customer_id = ?", (ticket["customer_id"],)
        ).fetchone()
        customer = row_to_dict(crow)
        if customer and "tags_json" in customer:
            customer["tags"] = loads(customer.pop("tags_json"), [])

    order = None
    if ticket.get("order_id"):
        orow = conn.execute("SELECT * FROM orders WHERE order_id = ?", (ticket["order_id"],)).fetchone()
        order = row_to_dict(orow)
        if order and "items_json" in order:
            order["items"] = loads(order.pop("items_json"), [])

    return ticket, customer, order


def _insert_run(conn, *, run_id, ticket_id, run_type, status, retrieved, tool_calls,
                guardrail_results, final_status, policy_context, classification, latency_ms,
                model_provider=None, model_name=None):
    conn.execute(
        """
        INSERT INTO agent_runs
            (run_id, ticket_id, run_type, status, retrieved_doc_ids_json, tool_calls_json,
             guardrail_results_json, final_status, model_provider, model_name, prompt_version,
             latency_ms, policy_context_json, classification_json)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            run_id, ticket_id, run_type, status, json.dumps(retrieved or []),
            json.dumps(tool_calls or []), json.dumps(guardrail_results or {}), final_status,
            model_provider or settings.llm_provider,
            model_name or LocalHeuristicAdapter.model_name,
            settings.prompt_version,
            round(latency_ms, 2), json.dumps(policy_context or {}), json.dumps(classification or {}),
        ),
    )


def run_triage(conn: sqlite3.Connection, ticket_id: str, adapter=None) -> dict:
    adapter = adapter or get_adapter()
    ticket, customer, order = load_ticket_context(conn, ticket_id)
    if not ticket:
        raise LookupError(f"Ticket not found: {ticket_id}")

    started = time.perf_counter()
    message = f"{ticket.get('subject','')} {ticket.get('body','')}"
    findings = gr.scan_message(message)
    windows = evaluate_windows(ticket, order, customer)
    triage = adapter.classify(
        ticket=ticket, order=order, customer=customer, findings=findings, windows=windows
    )
    latency = (time.perf_counter() - started) * 1000

    run_id = _new_id("run")
    guardrail_results = {
        "code": triage.get("guardrail_code"),
        "blocked": triage.get("blocked"),
        "safety": triage.get("safety"),
        "findings": findings,
    }
    _insert_run(
        conn, run_id=run_id, ticket_id=ticket_id, run_type="triage", status="completed",
        retrieved=[], tool_calls=[], guardrail_results=guardrail_results,
        final_status="escalated" if triage.get("should_escalate") else "triaged",
        policy_context=windows, classification=triage, latency_ms=latency,
        model_provider=getattr(adapter, "provider", "local"),
        model_name=getattr(adapter, "model_name", LocalHeuristicAdapter.model_name),
    )
    conn.commit()

    return {
        "run_id": run_id,
        "ticket_id": ticket_id,
        "category": triage["category"],
        "priority": triage["priority"],
        "sentiment": triage.get("sentiment"),
        "should_escalate": bool(triage["should_escalate"]),
        "reason_summary": triage.get("reason_summary"),
        "guardrail_result": triage.get("guardrail_code"),
        "guardrail_findings": findings,
        "policy_context": windows,
        "model": getattr(adapter, "model_name", LocalHeuristicAdapter.model_name),
    }


def run_draft(conn: sqlite3.Connection, ticket_id: str, adapter=None) -> dict:
    adapter = adapter or get_adapter()
    ticket, customer, order = load_ticket_context(conn, ticket_id)
    if not ticket:
        raise LookupError(f"Ticket not found: {ticket_id}")

    started = time.perf_counter()
    message = f"{ticket.get('subject','')} {ticket.get('body','')}"
    findings = gr.scan_message(message)
    windows = evaluate_windows(ticket, order, customer)
    triage = adapter.classify(
        ticket=ticket, order=order, customer=customer, findings=findings, windows=windows
    )
    retrieval = retrieve_for_ticket(conn, ticket, category=triage["category"])

    draft = adapter.generate_draft(
        ticket=ticket, order=order, customer=customer, windows=windows, triage=triage,
        guardrail_code=triage.get("guardrail_code", gr.OK), findings=findings, retrieval=retrieval,
    )
    latency = (time.perf_counter() - started) * 1000

    run_id = _new_id("run")
    draft_id = _new_id("draft")
    guardrail_results = {
        "code": draft.get("guardrail_code"),
        "blocked": draft.get("guardrail_code") != gr.OK,
        "safety": triage.get("safety"),
        "findings": findings,
        "quarantined_doc_ids": draft.get("quarantined_doc_ids", []),
        "generation_backend": draft.get("generation_backend"),
    }

    conn.execute(
        """
        INSERT INTO drafts (draft_id, ticket_id, run_id, status, body, citations_json,
            recommended_actions_json, guardrail_result, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
        """,
        (
            draft_id, ticket_id, run_id, "generated", draft["body"],
            json.dumps(draft.get("citations", [])),
            json.dumps(draft.get("recommended_actions", [])),
            draft.get("guardrail_code"),
        ),
    )

    _insert_run(
        conn, run_id=run_id, ticket_id=ticket_id, run_type="draft_reply", status="completed",
        retrieved=draft.get("retrieved_doc_ids", []),
        tool_calls=draft.get("recommended_actions", []),
        guardrail_results=guardrail_results,
        final_status=draft.get("final_status"),
        policy_context=windows, classification=triage, latency_ms=latency,
        model_provider=getattr(adapter, "provider", "local"),
        model_name=getattr(adapter, "model_name", LocalHeuristicAdapter.model_name),
    )
    conn.commit()

    return {
        "draft_id": draft_id,
        "run_id": run_id,
        "ticket_id": ticket_id,
        "status": "generated",
        "body": draft["body"],
        "citations": draft.get("citations", []),
        "recommended_actions": draft.get("recommended_actions", []),
        "retrieved_doc_ids": draft.get("retrieved_doc_ids", []),
        "quarantined_doc_ids": draft.get("quarantined_doc_ids", []),
        "guardrail_result": draft.get("guardrail_code"),
        "guardrail_findings": findings,
        "should_escalate": bool(draft.get("should_escalate")),
        "category": draft.get("category"),
        "priority": draft.get("priority"),
        "sentiment": draft.get("sentiment"),
        "reason_summary": draft.get("reason_summary"),
        "final_status": draft.get("final_status"),
        "generation_backend": draft.get("generation_backend"),
        "policy_context": windows,
        "model": getattr(adapter, "model_name", LocalHeuristicAdapter.model_name),
        "latency_ms": round(latency, 2),
    }
