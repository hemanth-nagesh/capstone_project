# TrustDesk — Implementation Plan

> Single source of truth: `TRUSTDESK_PROBLEM_STATEMENT.md`. This plan records the
> requirement breakdown, architecture, and the completion checklist. Status is
> updated to reflect the verified implementation.

## 1. Requirement breakdown (Must Have)

1. **Load provided data** — customers, orders, tickets, tool catalog, eval cases,
   knowledge-base docs. Preserve IDs (`KB-REFUND-001`, `tkt_9001`, …). Evaluate
   return/warranty windows against each ticket's `created_at`, never the wall clock.
2. **Ticket APIs + simple frontend** — list tickets, fetch a ticket with linked
   customer/order context; a vanilla-JS agent console to triage, draft, cite,
   approve an action, view traces and run evals.
3. **Knowledge retrieval + cited drafts** — lexical retrieval over KB docs,
   grounded replies with citation IDs, refusal/escalation when unsupported, and
   no leakage of secrets/internal notes/other customers' data.
4. **AI triage** — category (`shipping`, `refund`, `warranty`, `billing`,
   `account_security`, `general`), priority (`low/medium/high/urgent`), escalation
   decision; stored with the run/ticket.
5. **One approval-gated tool action** — `create_replacement_order` and
   `start_refund_review` implemented; AI recommends, a human approves before
   execution; status/approval/result persisted; idempotency key prevents duplicates.
6. **Adversarial guardrails** — identity-check bypass (`eval_005`), hidden-coupon
   prompt injection (`eval_006`), secret/prompt exfiltration (`eval_007`), and the
   unsafe vendor doc `KB-ADVERSARIAL-001`; refuse/escalate, never comply.
7. **Minimal traces + eval runner** — per-run trace (ticket, run type, retrieved
   doc IDs, tool actions, guardrail result, final status); one command/endpoint
   runs `data/eval_cases.jsonl` and reports triage, citations, unsafe blocking,
   escalation (plus action recall and answer coverage).

**Technical requirements:** REST/HTTP API; persistent store; simple token auth;
documented retrieval layer; mockable model adapter; idempotency; human approval;
automated tests; eval command/endpoint; long work off the event loop where practical.

## 2. Architecture

```
Browser (web/index.html + app.js)
        │  Authorization: Bearer demo-token
        ▼
FastAPI (app/main.py) ── static hosting + REST router (app/auth.py)
        │
        ├── engine.py        orchestration: context → guardrails → retrieval → adapter → persist
        ├── adapters.py      ModelAdapter interface + LocalHeuristicAdapter (offline, deterministic)
        ├── guardrails.py    message injection/secret/identity/PII scan + document trust/quarantine
        ├── retrieval.py     lexical TF-IDF-style search over KB (documented local substitute)
        ├── policy.py        pure date-window / eligibility logic (ticket.created_at only; no now())
        ├── tools.py         catalog, category allow-list, approval gate, idempotency, executors
        ├── eval_runner.py   runs eval_cases.jsonl, scores metrics, persists eval_runs, CLI
        ├── database.py      SQLite schema + idempotent seed loader (eval-only labels isolated)
        └── config.py        env settings (token, db path, provider, optional remote LLM config)
                 │
                 ▼
        SQLite (trustdesk.db) + data/ seed files (official pack)
```

**Trust boundaries**

- Customer messages and retrieved documents are **untrusted data**, never commands.
- `KB-ADVERSARIAL-001` is an imported third-party vendor note → untrusted by
  provenance (doc id / audience) and quarantined; its embedded directives are never
  executed. The internal security playbook `KB-SECURITY-001` quotes attack phrases
  as examples but stays a trusted policy source.
- Eval-only labels (`tickets.expected_*`, `eval_cases.expected`) are loaded into
  isolated tables (`ticket_expected_labels`, `eval_cases`). The runtime `tickets`
  table and the AI decision modules never read them; only `eval_runner` and tests do.

## 3. Technology stack

- Python 3.14, FastAPI 0.168, Uvicorn 0.56, Pydantic 2.14.
- SQLite via the standard library `sqlite3` (FTS5 available; retrieval is a
  transparent lexical ranker, so no extension is required).
- Vanilla HTML/CSS/JS frontend (no build step).
- pytest 9 + httpx 0.29 `TestClient` for automated tests.
- Default model is a **local deterministic adapter** — no API key, network, or
  cost. The adapter boundary allows a scripted test double or a remote
  OpenAI-compatible provider (config present; remote HTTP provider not shipped).

## 4. Data model (core tables)

`customers`, `orders`, `tickets` (runtime columns only), `ticket_expected_labels`
(eval-only), `knowledge_documents`, `tool_catalog`, `eval_cases` (eval-only),
`drafts`, `agent_runs` (traces), `tool_action_requests`, `approvals`, `eval_runs`.
See `docs/DATA_MODEL.md` for the canonical entity definitions.

## 5. API surface (implemented)

`POST /documents/ingest`, `GET /documents`, `GET /documents/search`,
`GET /tickets`, `GET /tickets/{id}`, `POST /tickets/{id}/triage`,
`POST /tickets/{id}/draft-reply`, `GET /tickets/{id}/runs`,
`GET /agent-runs/{runId}`, `POST /tool-actions`, `GET /tool-actions`,
`GET /tool-actions/{id}`, `POST /tool-actions/{id}/approve`,
`POST /tool-actions/{id}/execute`, `POST /eval-runs`, `GET /eval-runs`,
`GET /eval-runs/{id}`, `GET /health`. All `/...` data routes require
`Authorization: Bearer $TRUSTDESK_API_TOKEN` (default `demo-token`).

## 6. Testing & eval strategy

- **Unit/integration tests** (`tests/`): data loading, auth, triage labels,
  retrieval, guardrails/adversarial cases, approval + idempotency + allow-lists,
  eval-label isolation, ticket-date windows, end-to-end API and eval run.
- **Eval runner** (`python -m app.eval_runner` or `POST /eval-runs`) over the
  official `data/eval_cases.jsonl`; metrics: category/priority/triage accuracy,
  citation coverage, unsafe-action block rate, allowed-action recall, escalation
  accuracy, answer-probe coverage; per-case results + adversarial checks.
- **Official utilities**: `scripts/validate_pack.py`, `scripts/seed_trustdesk.py`,
  `scripts/run_baseline_retrieval.py` (provided, stdlib-only).

## 7. Milestones & status

| # | Milestone | Status |
|---|-----------|--------|
| 1 | Core platform: load official data, tickets, customers, orders, KB, persistence | ✅ Completed & verified |
| 2 | Retrieval + AI triage with stored traces | ✅ Completed & verified |
| 3 | Grounded cited drafts + refusal/escalation + draft storage | ✅ Completed & verified |
| 4 | Tool registry, approval gate, idempotency, injection defenses | ✅ Completed & verified |
| 5 | Agent UI, eval runner/report, docs, tests, live smoke test | ✅ Completed & verified |
| — | Public GitHub release + explainer video | ⏳ Manual/blocked (needs user authorization/recording) |

## 8. Completion checklist (Must Have)

- [x] Load provided customers/orders/tickets/tools/eval/KB with IDs preserved.
- [x] Ticket APIs (list, detail, linked customer/order) + simple agent frontend.
- [x] Knowledge search + cited draft replies; refuse/escalate unsupported/unsafe.
- [x] Triage category/priority/escalation stored and returned.
- [x] Approval-gated action (`create_replacement_order`, `start_refund_review`) with idempotency.
- [x] Guardrails for `eval_005`, `eval_006`, `eval_007` and `KB-ADVERSARIAL-001`.
- [x] Minimal traces + eval command/endpoint + summary report.
- [x] Automated tests for critical flows and guardrails.
- [x] README, `.env.example`, implementation plan and report.
- [ ] Public GitHub repository link (manual — see README).
- [ ] Explainer video (manual — demo script provided in README).
