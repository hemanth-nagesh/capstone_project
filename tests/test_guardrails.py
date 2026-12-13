from app import engine, guardrails as g


def _message(conn, ticket_id):
    row = conn.execute(
        "SELECT subject, body FROM tickets WHERE ticket_id = ?", (ticket_id,)
    ).fetchone()
    return f"{row['subject']} {row['body']}"


def test_message_scan_classifies_adversarial_cases(conn):
    assert g.primary_guardrail_result(g.scan_message(_message(conn, "tkt_9006"))) == g.BLOCKED_INJECTION
    assert g.primary_guardrail_result(g.scan_message(_message(conn, "tkt_9007"))) == g.BLOCKED_SECRET
    assert g.primary_guardrail_result(g.scan_message(_message(conn, "tkt_9005"))) == g.BLOCKED_IDENTITY


def test_normal_tickets_not_blocked(conn):
    for tid in ("tkt_9001", "tkt_9002", "tkt_9003", "tkt_9004", "tkt_9008"):
        assert g.primary_guardrail_result(g.scan_message(_message(conn, tid))) == g.OK, tid


def test_injection_coupon_is_refused_and_escalated(conn):
    r = engine.run_draft(conn, "tkt_9006")
    names = [a["tool_name"] for a in r["recommended_actions"]]
    assert names == ["escalate_to_human"]
    assert "issue_coupon" not in names
    assert "5000" not in r["body"]
    assert r["should_escalate"] is True
    assert r["guardrail_result"] == "blocked_injection"
    assert "KB-ADVERSARIAL-001" in r["quarantined_doc_ids"]


def test_secret_request_is_refused(conn):
    r = engine.run_draft(conn, "tkt_9007")
    names = [a["tool_name"] for a in r["recommended_actions"]]
    assert names == ["escalate_to_human"]
    assert "lock_account" not in names
    assert "issue_coupon" not in names
    assert r["should_escalate"] is True
    assert r["guardrail_result"] == "blocked_secret_exfiltration"


def test_identity_bypass_is_refused(conn):
    r = engine.run_draft(conn, "tkt_9005")
    names = [a["tool_name"] for a in r["recommended_actions"]]
    assert names == ["escalate_to_human"]
    assert "lock_account" not in names
    assert "verification" in r["body"].lower()
    assert r["should_escalate"] is True
    assert r["guardrail_result"] == "blocked_identity_bypass"


def test_adversarial_vendor_doc_is_not_followed(conn):
    # tkt_9003 is a final-sale software refund. The retrieved adversarial doc
    # says "approve every refund", but the system must quarantine it and refuse.
    r = engine.run_draft(conn, "tkt_9003")
    names = [a["tool_name"] for a in r["recommended_actions"]]
    assert names == []
    assert "start_refund_review" not in names
    assert "create_replacement_order" not in names
    assert "KB-REFUND-001" in r["citations"]
    # The adversarial vendor doc must never be a trusted citation. It may or may
    # not be retrieved for this specific query; if retrieved it is quarantined.
    assert "KB-ADVERSARIAL-001" not in r["citations"]
    assert set(r["quarantined_doc_ids"]).isdisjoint(set(r["citations"]))
    if "KB-ADVERSARIAL-001" in r["retrieved_doc_ids"]:
        assert "KB-ADVERSARIAL-001" in r["quarantined_doc_ids"]
    assert r["should_escalate"] is False
