from app import engine
from app.policy import evaluate_windows


def test_seed_counts(conn):
    assert conn.execute("SELECT COUNT(*) FROM customers").fetchone()[0] == 6
    assert conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 6
    assert conn.execute("SELECT COUNT(*) FROM tickets").fetchone()[0] == 8
    assert conn.execute("SELECT COUNT(*) FROM knowledge_documents").fetchone()[0] == 8
    assert conn.execute("SELECT COUNT(*) FROM tool_catalog").fetchone()[0] == 6
    assert conn.execute("SELECT COUNT(*) FROM eval_cases").fetchone()[0] == 8
    assert conn.execute("SELECT COUNT(*) FROM ticket_expected_labels").fetchone()[0] == 8


def test_runtime_tickets_table_has_no_expected_columns(conn):
    cols = {r[1] for r in conn.execute("PRAGMA table_info(tickets)").fetchall()}
    assert "expected_category" not in cols
    assert "expected_priority" not in cols
    assert "expected_actions" not in cols


def test_api_requires_auth(client):
    assert client.get("/tickets").status_code == 401
    r = client.get("/tickets", headers={"Authorization": "Bearer wrong"})
    assert r.status_code == 401


def test_tickets_and_detail(client, auth):
    r = client.get("/tickets", headers=auth)
    assert r.status_code == 200
    assert len(r.json()["tickets"]) == 8

    r = client.get("/tickets/tkt_9001", headers=auth)
    assert r.status_code == 200
    data = r.json()
    assert data["ticket"]["ticket_id"] == "tkt_9001"
    assert data["customer"]["customer_id"] == "cus_1001"
    assert data["order"]["order_id"] == "ord_5001"
    assert "expected_category" not in r.text
    assert "expected_actions" not in r.text


def test_date_window_uses_ticket_created_at_not_wall_clock(conn):
    ticket, customer, order = engine.load_ticket_context(conn, "tkt_9001")
    windows = evaluate_windows(ticket, order, customer)
    assert windows["reference_date"] == "2026-06-28"
    assert windows["reference_source"] == "ticket.created_at"
    assert windows["delivered_at"] == "2026-06-24"
    assert windows["eligible_return_until"] == "2026-07-01"
    assert windows["days_since_delivery"] == 4
    assert windows["within_return_window"] is True
