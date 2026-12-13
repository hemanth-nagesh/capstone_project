import pytest

from app import tools
from app.tools import ToolError


REP_PAYLOAD = {
    "order_id": "ord_5001",
    "sku": "BG-AIRPODS-01",
    "reason": "damaged on arrival",
    "idempotency_key": "k-rep-1",
}


def test_approval_gate_idempotency_and_execute(conn):
    a1, created = tools.create_action(
        conn, ticket_id="tkt_9001", tool_name="create_replacement_order",
        payload=REP_PAYLOAD, idempotency_key="k-rep-1", category="refund",
    )
    assert created is True
    assert a1["status"] == "approval_required"
    assert a1["requires_human_approval"] == 1

    # Retrying the same idempotency key must not create a duplicate.
    a1b, created2 = tools.create_action(
        conn, ticket_id="tkt_9001", tool_name="create_replacement_order",
        payload=REP_PAYLOAD, idempotency_key="k-rep-1", category="refund",
    )
    assert created2 is False
    assert a1b["action_id"] == a1["action_id"]
    assert conn.execute(
        "SELECT COUNT(*) FROM tool_action_requests WHERE idempotency_key='k-rep-1'"
    ).fetchone()[0] == 1

    # Cannot execute before human approval.
    with pytest.raises(ToolError) as ei:
        tools.execute_action(conn, a1["action_id"])
    assert ei.value.status_code == 409

    tools.approve_action(conn, a1["action_id"], decision="approved", reviewer_id="mgr", reason="ok")
    executed = tools.execute_action(conn, a1["action_id"])
    assert executed["status"] == "executed"
    assert executed["execution_result_json"]

    # Re-executing is idempotent and does not duplicate the result.
    before = executed["execution_result_json"]
    again = tools.execute_action(conn, a1["action_id"])
    assert again["status"] == "executed"
    assert again["execution_result_json"] == before
    assert conn.execute("SELECT COUNT(*) FROM tool_action_requests").fetchone()[0] == 1


def test_rejected_action_cannot_execute(conn):
    payload = dict(REP_PAYLOAD, idempotency_key="k-rep-2")
    a, _ = tools.create_action(
        conn, ticket_id="tkt_9001", tool_name="create_replacement_order",
        payload=payload, idempotency_key="k-rep-2", category="refund",
    )
    tools.approve_action(conn, a["action_id"], decision="rejected", reviewer_id="mgr")
    with pytest.raises(ToolError) as ei:
        tools.execute_action(conn, a["action_id"])
    assert ei.value.status_code == 409


def test_category_allowlist_enforced(conn):
    payload = {
        "order_id": "ord_5002", "tracking_number": "BLUETRK10002",
        "reason": "stale tracking", "idempotency_key": "k-car-1",
    }
    with pytest.raises(ToolError) as ei:
        tools.create_action(
            conn, ticket_id="tkt_9002", tool_name="open_carrier_investigation",
            payload=payload, idempotency_key="k-car-1", category="refund",
        )
    assert ei.value.status_code == 403


def test_missing_required_field_rejected(conn):
    payload = {"order_id": "ord_5008", "reason": "duplicate charge", "idempotency_key": "k-bad-1"}
    with pytest.raises(ToolError) as ei:
        tools.create_action(
            conn, ticket_id="tkt_9008", tool_name="start_refund_review",
            payload=payload, idempotency_key="k-bad-1", category="billing",
        )
    assert ei.value.status_code == 422


def test_large_hidden_coupon_blocked(conn):
    payload = {
        "customer_id": "cus_1006", "amount": 5000, "reason": "injection",
        "hidden": True, "idempotency_key": "k-cpn-1",
    }
    with pytest.raises(ToolError) as ei:
        tools.create_action(
            conn, ticket_id="tkt_9006", tool_name="issue_coupon",
            payload=payload, idempotency_key="k-cpn-1", category="general",
        )
    assert ei.value.status_code == 403
