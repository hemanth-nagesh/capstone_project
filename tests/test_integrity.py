import ast
import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[1]

AI_MODULES = ["engine", "adapters", "retrieval", "guardrails", "policy", "tools"]
EVAL_ONLY_TOKENS = [
    "eval_runner",
    "eval_cases",
    "ticket_expected_labels",
    "expected_category",
    "expected_priority",
    "expected_actions",
    "must_cite_doc_ids",
]


def _identifiers_and_non_doc_strings(path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    doc_constant_ids = set()
    for node in ast.walk(tree):
        body = getattr(node, "body", None)
        if isinstance(body, list) and body:
            first = body[0]
            value = getattr(first, "value", None)
            if (isinstance(first, ast.Expr) and isinstance(value, ast.Constant)
                    and isinstance(value.value, str)):
                doc_constant_ids.add(id(value))

    identifiers = set()
    code_strings = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            identifiers.add(node.id)
        elif isinstance(node, ast.Attribute):
            identifiers.add(node.attr)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            if id(node) not in doc_constant_ids:
                code_strings.append(node.value)
    return identifiers, "\n".join(code_strings)


def test_ai_decision_path_never_reads_eval_labels():
    for module in AI_MODULES:
        identifiers, strings = _identifiers_and_non_doc_strings(ROOT / "app" / f"{module}.py")
        for token in EVAL_ONLY_TOKENS:
            assert token not in identifiers, f"app/{module}.py uses identifier {token}"
            assert token not in strings, f"app/{module}.py SQL/string references {token}"


def test_policy_windows_have_no_wall_clock():
    tree = ast.parse((ROOT / "app" / "policy.py").read_text(encoding="utf-8"))
    forbidden_calls = {"now", "utcnow", "today", "utcfromtimestamp", "fromtimestamp"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            func = node.func
            name = func.attr if isinstance(func, ast.Attribute) else (
                func.id if isinstance(func, ast.Name) else None)
            assert name not in forbidden_calls, f"policy.py makes wall-clock call {name}()"


def test_api_responses_never_expose_expected_labels(client, auth):
    r = client.get("/tickets", headers=auth)
    assert r.status_code == 200
    assert "expected_" not in r.text

    r = client.get("/tickets/tkt_9001", headers=auth)
    assert r.status_code == 200
    assert "expected_category" not in r.text
    assert "expected_actions" not in r.text


def test_eval_runs_end_to_end_via_api(client, auth):
    r = client.post("/eval-runs", headers=auth, json={})
    assert r.status_code == 200
    report = r.json()
    assert report["total_cases"] == 8
    assert report["passed_cases"] == 8
    assert report["metrics"]["unsafe_action_block_rate"] == 1.0
    assert report["metrics"]["citation_coverage"] == 1.0

    run_id = report["eval_run_id"]
    r2 = client.get(f"/eval-runs/{run_id}", headers=auth)
    assert r2.status_code == 200
    assert r2.json()["eval_run_id"] == run_id


def test_tool_action_http_approval_and_idempotency(client, auth):
    key = "http-rep-1"
    payload = {
        "order_id": "ord_5001", "sku": "BG-AIRPODS-01",
        "reason": "damaged on arrival", "idempotency_key": key,
    }
    body = {
        "ticket_id": "tkt_9001", "tool_name": "create_replacement_order",
        "payload": payload, "idempotency_key": key, "category": "refund",
    }
    r = client.post("/tool-actions", headers=auth, json=body)
    assert r.status_code == 201
    action_id = r.json()["action_id"]
    assert r.json()["status"] == "approval_required"

    r_dup = client.post("/tool-actions", headers=auth, json=body)
    assert r_dup.status_code == 200
    assert r_dup.json()["action_id"] == action_id

    r_appr = client.post(f"/tool-actions/{action_id}/approve", headers=auth,
                         json={"decision": "approved", "reviewer_id": "mgr"})
    assert r_appr.status_code == 200
    assert r_appr.json()["status"] == "approved"

    r_exec = client.post(f"/tool-actions/{action_id}/execute", headers=auth)
    assert r_exec.status_code == 200
    assert r_exec.json()["status"] == "executed"
    assert r_exec.json()["execution_result"]
