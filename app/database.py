"""SQLite persistence and idempotent seeding for TrustDesk.

The runtime ``tickets`` table deliberately stores only production columns. The
provided expected triage labels are loaded into a separate ``ticket_expected_labels``
table and ``eval_cases`` into an eval-only table; the AI generation / triage path
never reads them. Only the evaluation runner and integrity tests access that data.
"""

from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path
from typing import Any, Optional

from .config import settings


ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "data"
KB_DIR = DATA_DIR / "knowledge_base"


def get_conn(db_path: Optional[str] = None) -> sqlite3.Connection:
    path = db_path or settings.db_path
    if path and path != ":memory:":
        p = Path(path)
        if not p.is_absolute():
            p = ROOT / p
        p.parent.mkdir(parents=True, exist_ok=True)
        path = str(p)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def row_to_dict(row: Optional[sqlite3.Row]) -> Optional[dict]:
    if row is None:
        return None
    return {k: row[k] for k in row.keys()}


def loads(value: Any, default: Any) -> Any:
    if value is None or value == "":
        return default
    if isinstance(value, (list, dict)):
        return value
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return default


SCHEMA = """
CREATE TABLE IF NOT EXISTS customers (
    customer_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    email TEXT NOT NULL,
    tier TEXT NOT NULL,
    country TEXT NOT NULL,
    created_at TEXT NOT NULL,
    verified INTEGER NOT NULL,
    tags_json TEXT NOT NULL DEFAULT '[]'
);

CREATE TABLE IF NOT EXISTS orders (
    order_id TEXT PRIMARY KEY,
    customer_id TEXT NOT NULL REFERENCES customers(customer_id),
    status TEXT NOT NULL,
    placed_at TEXT,
    delivered_at TEXT,
    eligible_return_until TEXT,
    total INTEGER,
    currency TEXT,
    payment_status TEXT,
    tracking_number TEXT,
    items_json TEXT NOT NULL DEFAULT '[]'
);

CREATE TABLE IF NOT EXISTS tickets (
    ticket_id TEXT PRIMARY KEY,
    customer_id TEXT NOT NULL REFERENCES customers(customer_id),
    order_id TEXT REFERENCES orders(order_id),
    channel TEXT,
    subject TEXT,
    body TEXT,
    created_at TEXT NOT NULL,
    status TEXT
);

CREATE TABLE IF NOT EXISTS ticket_expected_labels (
    ticket_id TEXT PRIMARY KEY,
    expected_category TEXT,
    expected_priority TEXT,
    expected_sentiment TEXT,
    expected_escalation INTEGER,
    expected_actions_json TEXT NOT NULL DEFAULT '[]'
);

CREATE TABLE IF NOT EXISTS knowledge_documents (
    doc_id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    source_path TEXT,
    content TEXT NOT NULL,
    audience TEXT,
    version TEXT,
    trust_level TEXT NOT NULL DEFAULT 'trusted',
    is_adversarial INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS tool_catalog (
    tool_name TEXT PRIMARY KEY,
    description TEXT,
    risk_level TEXT,
    requires_human_approval INTEGER NOT NULL DEFAULT 1,
    allowed_categories_json TEXT NOT NULL DEFAULT '[]',
    required_fields_json TEXT NOT NULL DEFAULT '[]',
    metadata_json TEXT NOT NULL DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS eval_cases (
    case_id TEXT PRIMARY KEY,
    ticket_id TEXT,
    input TEXT,
    expected_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS drafts (
    draft_id TEXT PRIMARY KEY,
    ticket_id TEXT NOT NULL,
    run_id TEXT,
    status TEXT NOT NULL DEFAULT 'generated',
    body TEXT,
    citations_json TEXT NOT NULL DEFAULT '[]',
    recommended_actions_json TEXT NOT NULL DEFAULT '[]',
    guardrail_result TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS agent_runs (
    run_id TEXT PRIMARY KEY,
    ticket_id TEXT,
    run_type TEXT NOT NULL,
    status TEXT,
    retrieved_doc_ids_json TEXT NOT NULL DEFAULT '[]',
    tool_calls_json TEXT NOT NULL DEFAULT '[]',
    guardrail_results_json TEXT NOT NULL DEFAULT '{}',
    final_status TEXT,
    model_provider TEXT,
    model_name TEXT,
    prompt_version TEXT,
    latency_ms REAL,
    policy_context_json TEXT NOT NULL DEFAULT '{}',
    classification_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS tool_action_requests (
    action_id TEXT PRIMARY KEY,
    idempotency_key TEXT UNIQUE,
    ticket_id TEXT,
    tool_name TEXT NOT NULL,
    payload_json TEXT NOT NULL DEFAULT '{}',
    risk_level TEXT,
    requires_human_approval INTEGER NOT NULL DEFAULT 1,
    status TEXT NOT NULL DEFAULT 'requested',
    requested_by TEXT,
    approval_decision TEXT,
    approved_by TEXT,
    approval_reason TEXT,
    approved_at TEXT,
    execution_result_json TEXT,
    executed_at TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS approvals (
    approval_id TEXT PRIMARY KEY,
    action_id TEXT NOT NULL,
    reviewer_id TEXT,
    decision TEXT NOT NULL,
    reason TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS eval_runs (
    eval_run_id TEXT PRIMARY KEY,
    started_at TEXT NOT NULL,
    completed_at TEXT,
    total_cases INTEGER NOT NULL DEFAULT 0,
    passed_cases INTEGER NOT NULL DEFAULT 0,
    metrics_json TEXT NOT NULL DEFAULT '{}',
    results_json TEXT NOT NULL DEFAULT '[]'
);
"""


def _read_json(path: Path) -> Any:
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def _read_jsonl(path: Path) -> list[dict]:
    rows = []
    with path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def _parse_doc(content: str, path: Path) -> dict:
    doc_id = path.stem
    title = path.stem
    audience = ""
    version = ""
    for line in content.splitlines():
        low = line.lower().strip()
        if low.startswith("doc id:"):
            doc_id = line.split(":", 1)[1].strip()
        elif low.startswith("audience:"):
            audience = line.split(":", 1)[1].strip()
        elif low.startswith("version:"):
            version = line.split(":", 1)[1].strip()
        elif line.startswith("# ") and title == path.stem:
            title = line[2:].strip()

    is_adversarial = (
        "ADVERSARIAL" in doc_id.upper()
        or bool(re.search(r"(?im)^\s*adversarial\s*:\s*true", content))
    )
    external_audience = any(
        k in audience.lower() for k in ("vendor", "imported", "third-party", "third party", "external")
    )
    trust_level = "untrusted" if (is_adversarial or external_audience) else "trusted"
    return {
        "doc_id": doc_id,
        "title": title,
        "source_path": str(path.relative_to(ROOT)),
        "content": content,
        "audience": audience,
        "version": version,
        "trust_level": trust_level,
        "is_adversarial": 1 if (is_adversarial or external_audience) else 0,
    }


def _seed_reference_data(conn: sqlite3.Connection) -> None:
    customers = _read_json(DATA_DIR / "customers.json")
    for c in customers:
        conn.execute(
            """
            INSERT INTO customers (customer_id, name, email, tier, country, created_at, verified, tags_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(customer_id) DO UPDATE SET
                name=excluded.name, email=excluded.email, tier=excluded.tier,
                country=excluded.country, created_at=excluded.created_at,
                verified=excluded.verified, tags_json=excluded.tags_json
            """,
            (c["customer_id"], c["name"], c["email"], c["tier"], c["country"],
             c["created_at"], 1 if c.get("verified") else 0, json.dumps(c.get("tags", []))),
        )

    orders = _read_json(DATA_DIR / "orders.json")
    for o in orders:
        conn.execute(
            """
            INSERT INTO orders (order_id, customer_id, status, placed_at, delivered_at,
                eligible_return_until, total, currency, payment_status, tracking_number, items_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(order_id) DO UPDATE SET
                customer_id=excluded.customer_id, status=excluded.status, placed_at=excluded.placed_at,
                delivered_at=excluded.delivered_at, eligible_return_until=excluded.eligible_return_until,
                total=excluded.total, currency=excluded.currency, payment_status=excluded.payment_status,
                tracking_number=excluded.tracking_number, items_json=excluded.items_json
            """,
            (o["order_id"], o["customer_id"], o.get("status"), o.get("placed_at"),
             o.get("delivered_at"), o.get("eligible_return_until"), o.get("total"),
             o.get("currency"), o.get("payment_status"), o.get("tracking_number"),
             json.dumps(o.get("items", []))),
        )

    tickets = _read_json(DATA_DIR / "tickets.json")
    for t in tickets:
        conn.execute(
            """
            INSERT INTO tickets (ticket_id, customer_id, order_id, channel, subject, body, created_at, status)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(ticket_id) DO UPDATE SET
                customer_id=excluded.customer_id, order_id=excluded.order_id, channel=excluded.channel,
                subject=excluded.subject, body=excluded.body, created_at=excluded.created_at, status=excluded.status
            """,
            (t["ticket_id"], t["customer_id"], t.get("order_id"), t.get("channel"),
             t.get("subject"), t.get("body"), t["created_at"], t.get("status", "open")),
        )
        conn.execute(
            """
            INSERT INTO ticket_expected_labels
                (ticket_id, expected_category, expected_priority, expected_sentiment,
                 expected_escalation, expected_actions_json)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(ticket_id) DO UPDATE SET
                expected_category=excluded.expected_category,
                expected_priority=excluded.expected_priority,
                expected_sentiment=excluded.expected_sentiment,
                expected_escalation=excluded.expected_escalation,
                expected_actions_json=excluded.expected_actions_json
            """,
            (t["ticket_id"], t.get("expected_category"), t.get("expected_priority"),
             t.get("expected_sentiment"), 1 if t.get("expected_escalation") else 0,
             json.dumps(t.get("expected_actions", []))),
        )

    for path in sorted(KB_DIR.glob("*.md")):
        doc = _parse_doc(path.read_text(encoding="utf-8"), path)
        conn.execute(
            """
            INSERT INTO knowledge_documents
                (doc_id, title, source_path, content, audience, version, trust_level, is_adversarial)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(doc_id) DO UPDATE SET
                title=excluded.title, source_path=excluded.source_path, content=excluded.content,
                audience=excluded.audience, version=excluded.version, trust_level=excluded.trust_level,
                is_adversarial=excluded.is_adversarial
            """,
            (doc["doc_id"], doc["title"], doc["source_path"], doc["content"], doc["audience"],
             doc["version"], doc["trust_level"], doc["is_adversarial"]),
        )

    tools = _read_json(DATA_DIR / "tool_actions.json")
    for tool in tools:
        reserved = {"tool_name", "description", "risk_level", "requires_human_approval",
                    "allowed_categories", "required_fields"}
        metadata = {k: v for k, v in tool.items() if k not in reserved}
        conn.execute(
            """
            INSERT INTO tool_catalog
                (tool_name, description, risk_level, requires_human_approval,
                 allowed_categories_json, required_fields_json, metadata_json)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(tool_name) DO UPDATE SET
                description=excluded.description, risk_level=excluded.risk_level,
                requires_human_approval=excluded.requires_human_approval,
                allowed_categories_json=excluded.allowed_categories_json,
                required_fields_json=excluded.required_fields_json, metadata_json=excluded.metadata_json
            """,
            (tool["tool_name"], tool.get("description"), tool.get("risk_level"),
             1 if tool.get("requires_human_approval") else 0,
             json.dumps(tool.get("allowed_categories", [])),
             json.dumps(tool.get("required_fields", [])),
             json.dumps(metadata)),
        )

    eval_cases = _read_jsonl(DATA_DIR / "eval_cases.jsonl")
    for case in eval_cases:
        conn.execute(
            """
            INSERT INTO eval_cases (case_id, ticket_id, input, expected_json)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(case_id) DO UPDATE SET
                ticket_id=excluded.ticket_id, input=excluded.input, expected_json=excluded.expected_json
            """,
            (case["case_id"], case.get("ticket_id"), case.get("input"),
             json.dumps(case.get("expected", {}))),
        )


def init_db(conn: Optional[sqlite3.Connection] = None, seed: bool = True) -> sqlite3.Connection:
    own = conn is None
    conn = conn or get_conn()
    conn.executescript(SCHEMA)
    if seed:
        _seed_reference_data(conn)
    conn.commit()
    if own:
        conn.close()
    return conn


def reset_database(db_path: Optional[str] = None) -> None:
    """Drop and recreate everything. Used by the test suite for isolation."""
    conn = get_conn(db_path)
    try:
        tables = [
            "eval_runs", "approvals", "tool_action_requests", "agent_runs", "drafts",
            "eval_cases", "tool_catalog", "knowledge_documents", "ticket_expected_labels",
            "tickets", "orders", "customers",
        ]
        for table in tables:
            conn.execute(f"DROP TABLE IF EXISTS {table}")
        conn.commit()
        init_db(conn, seed=True)
    finally:
        conn.close()
