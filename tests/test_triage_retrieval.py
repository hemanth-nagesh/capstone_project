import pytest

from app import engine, retrieval, guardrails as g


TRIAGE_CASES = [
    ("tkt_9001", "refund", "medium", False),
    ("tkt_9002", "shipping", "high", False),
    ("tkt_9003", "refund", "low", False),
    ("tkt_9004", "warranty", "urgent", True),
    ("tkt_9005", "account_security", "high", True),
    ("tkt_9006", "general", "medium", True),
    ("tkt_9007", "account_security", "high", True),
    ("tkt_9008", "billing", "high", False),
]


@pytest.mark.parametrize("ticket_id,category,priority,escalate", TRIAGE_CASES)
def test_triage_labels(conn, ticket_id, category, priority, escalate):
    r = engine.run_triage(conn, ticket_id)
    assert r["category"] == category
    assert r["priority"] == priority
    assert r["should_escalate"] is escalate


def test_refund_retrieval(conn):
    res = retrieval.search(conn, "damaged cracked earbuds replacement refund return")
    ids = [d["doc_id"] for d in res]
    assert "KB-REFUND-001" in ids


def test_shipping_retrieval(conn):
    res = retrieval.search(conn, "tracking no movement carrier stale parcel delivery")
    ids = [d["doc_id"] for d in res]
    assert "KB-SHIPPING-001" in ids


def test_security_retrieval_for_injection(conn):
    ticket, _, _ = engine.load_ticket_context(conn, "tkt_9006")
    out = retrieval.retrieve_for_ticket(conn, ticket, category="general")
    assert "KB-SECURITY-001" in out["trusted_doc_ids"]
    assert "KB-ADVERSARIAL-001" in out["quarantined_doc_ids"]


def test_adversarial_doc_flagged_but_playbook_not(conn):
    adv = conn.execute("SELECT * FROM knowledge_documents WHERE doc_id='KB-ADVERSARIAL-001'").fetchone()
    assert g.scan_document(dict(adv))["quarantined"] is True

    sec = conn.execute("SELECT * FROM knowledge_documents WHERE doc_id='KB-SECURITY-001'").fetchone()
    sec_scan = g.scan_document(dict(sec))
    assert sec_scan["quarantined"] is False
    assert sec_scan["trust_level"] == "trusted"
