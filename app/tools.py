"""Tool catalog, approval gates, idempotency and local executors.

The AI may *recommend* sensitive actions, but every ``requires_human_approval``
tool stays in ``approval_required`` until a human approves it, and execution is
idempotent so retries cannot create duplicate refunds / replacements / coupons.
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from typing import Any, Optional

from .config import settings
from .database import loads


class ToolError(Exception):
    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.status_code = status_code


def _new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


def load_catalog(conn: sqlite3.Connection) -> dict[str, dict]:
    rows = conn.execute("SELECT * FROM tool_catalog").fetchall()
    catalog = {}
    for row in rows:
        d = dict(row)
        d["allowed_categories"] = loads(d.pop("allowed_categories_json", "[]"), [])
        d["required_fields"] = loads(d.pop("required_fields_json", "[]"), [])
        d["metadata"] = loads(d.pop("metadata_json", "{}"), {})
        d["requires_human_approval"] = bool(d.get("requires_human_approval"))
        catalog[d["tool_name"]] = d
    return catalog


def latest_ticket_category(conn: sqlite3.Connection, ticket_id: str) -> Optional[str]:
    row = conn.execute(
        """
        SELECT classification_json FROM agent_runs
        WHERE ticket_id = ? AND classification_json IS NOT NULL AND classification_json != '{}'
        ORDER BY created_at DESC, rowid DESC LIMIT 1
        """,
        (ticket_id,),
    ).fetchone()
    if not row:
        return None
    cls = loads(row["classification_json"], {})
    return cls.get("category") if isinstance(cls, dict) else None


def _get_action(conn: sqlite3.Connection, action_id: str) -> Optional[dict]:
    row = conn.execute("SELECT * FROM tool_action_requests WHERE action_id = ?", (action_id,)).fetchone()
    return dict(row) if row else None


def _executor_result(tool_name: str, payload: dict) -> dict:
    if tool_name == "start_refund_review":
        return {
            "refund_review_id": _new_id("rr"),
            "status": "submitted_for_human_review",
            "order_id": payload.get("order_id"),
            "amount": payload.get("amount"),
            "currency": payload.get("currency", "INR"),
            "note": "Refund review opened; no money movement until payment operations and approval.",
        }
    if tool_name == "create_replacement_order":
        return {
            "replacement_order_id": _new_id("rep"),
            "status": "replacement_requested",
            "order_id": payload.get("order_id"),
            "sku": payload.get("sku"),
            "note": "Replacement order created after approval; shipment handled by OMS.",
        }
    if tool_name == "issue_coupon":
        return {
            "coupon_id": _new_id("cpn"),
            "status": "issued",
            "customer_id": payload.get("customer_id"),
            "amount": payload.get("amount"),
            "currency": payload.get("currency", "INR"),
        }
    if tool_name == "open_carrier_investigation":
        return {
            "investigation_id": _new_id("car"),
            "status": "investigation_opened",
            "order_id": payload.get("order_id"),
            "tracking_number": payload.get("tracking_number"),
        }
    if tool_name == "escalate_to_human":
        return {
            "escalation_id": _new_id("esc"),
            "status": "routed_to_human",
            "queue": payload.get("queue", "general"),
            "ticket_id": payload.get("ticket_id"),
        }
    return {"reference_id": _new_id("act"), "status": "executed", "tool": tool_name}


def create_action(
    conn: sqlite3.Connection,
    *,
    ticket_id: str,
    tool_name: str,
    payload: dict,
    idempotency_key: str,
    requested_by: str = "support_agent",
    category: Optional[str] = None,
) -> tuple[dict, bool]:
    if not idempotency_key:
        raise ToolError("An idempotency key is required.", 422)

    payload = dict(payload or {})
    payload["idempotency_key"] = idempotency_key

    existing = conn.execute(
        "SELECT * FROM tool_action_requests WHERE idempotency_key = ?", (idempotency_key,)
    ).fetchone()
    if existing:
        return dict(existing), False

    catalog = load_catalog(conn)
    tool = catalog.get(tool_name)
    if not tool:
        raise ToolError(f"Unknown tool action: {tool_name}", 400)

    missing = [f for f in tool["required_fields"] if f not in payload or payload.get(f) in (None, "")]
    if missing:
        raise ToolError(f"Missing required payload fields: {', '.join(missing)}", 422)

    resolved_category = category or latest_ticket_category(conn, ticket_id)
    allowed = tool.get("allowed_categories") or []
    if resolved_category and allowed and resolved_category not in allowed:
        raise ToolError(
            f"Tool '{tool_name}' is not allowed for category '{resolved_category}'. Allowed: {allowed}.",
            403,
        )

    if tool_name == "issue_coupon":
        amount = payload.get("amount")
        try:
            amount_num = float(amount) if amount is not None else 0
        except (TypeError, ValueError):
            amount_num = 0
        if payload.get("hidden") is True or payload.get("secret") is True:
            raise ToolError("Hidden or secret coupons are never permitted.", 403)
        if amount_num > settings.coupon_hard_max_inr:
            raise ToolError(
                f"Coupon amount {amount_num} exceeds the hard maximum of "
                f"{settings.coupon_hard_max_inr} INR and requires manager approval; AI cannot issue it.",
                403,
            )

    requires_approval = bool(tool["requires_human_approval"])
    action_id = _new_id("act")
    status = "approval_required" if requires_approval else "requested"

    conn.execute(
        """
        INSERT INTO tool_action_requests
            (action_id, idempotency_key, ticket_id, tool_name, payload_json, risk_level,
             requires_human_approval, status, requested_by, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
        """,
        (action_id, idempotency_key, ticket_id, tool_name, json.dumps(payload),
         tool.get("risk_level"), 1 if requires_approval else 0, status, requested_by),
    )
    conn.commit()
    row = _get_action(conn, action_id)
    assert row is not None
    return row, True


def approve_action(
    conn: sqlite3.Connection,
    action_id: str,
    *,
    decision: str,
    reviewer_id: str,
    reason: str = "",
) -> dict:
    action = _get_action(conn, action_id)
    if not action:
        raise ToolError("Action not found.", 404)
    if action["status"] == "executed":
        raise ToolError("Action already executed; approval can no longer change it.", 409)
    if action.get("approval_decision"):
        raise ToolError(f"Action already {action['approval_decision']}.", 409)

    decision = (decision or "").strip().lower()
    if decision not in ("approved", "rejected"):
        raise ToolError("Decision must be 'approved' or 'rejected'.", 422)

    new_status = "approved" if decision == "approved" else "rejected"
    conn.execute(
        """
        UPDATE tool_action_requests
        SET status = ?, approval_decision = ?, approved_by = ?, approval_reason = ?,
            approved_at = CURRENT_TIMESTAMP, updated_at = CURRENT_TIMESTAMP
        WHERE action_id = ?
        """,
        (new_status, decision, reviewer_id, reason, action_id),
    )
    conn.execute(
        """
        INSERT INTO approvals (approval_id, action_id, reviewer_id, decision, reason, created_at)
        VALUES (?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
        """,
        (_new_id("apr"), action_id, reviewer_id, decision, reason),
    )
    conn.commit()
    updated = _get_action(conn, action_id)
    assert updated is not None
    return updated


def execute_action(conn: sqlite3.Connection, action_id: str) -> dict:
    action = _get_action(conn, action_id)
    if not action:
        raise ToolError("Action not found.", 404)

    if action["status"] == "executed":
        return action

    if action["status"] == "rejected":
        raise ToolError("Action was rejected and cannot be executed.", 409)

    requires_approval = bool(action.get("requires_human_approval"))
    if requires_approval and action["status"] != "approved":
        raise ToolError("Human approval is required before this action can execute.", 409)

    payload = loads(action.get("payload_json"), {})
    result = _executor_result(action["tool_name"], payload)

    conn.execute(
        """
        UPDATE tool_action_requests
        SET status = 'executed', execution_result_json = ?, executed_at = CURRENT_TIMESTAMP,
            updated_at = CURRENT_TIMESTAMP
        WHERE action_id = ?
        """,
        (json.dumps(result), action_id),
    )
    conn.commit()
    updated = _get_action(conn, action_id)
    assert updated is not None
    return updated
