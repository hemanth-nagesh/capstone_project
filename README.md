# TrustDesk — AI Support Operations Agent

TrustDesk is an AI-first support operations platform: it ingests policy documents,
retrieves grounded context, triages tickets, drafts **cited** replies, recommends
approval-gated tool actions, defends against prompt injection / secret exfiltration /
identity-bypass, and records a full audit trace. It ships with a simple agent console,
a REST API, an eval runner over the provided `data/eval_cases.jsonl`, and an automated
test suite.

The default model is a **local, deterministic adapter** — no API key, network, or cost
is required to run the app, tests, or evals.

---

## Quick start

```bash
cd Final_Capstone_Project

python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt

# (optional) validate / seed / baseline-retrieve with the official stdlib scripts
python scripts/validate_pack.py
python scripts/seed_trustdesk.py --db trustdesk_seed.db
python scripts/run_baseline_retrieval.py --db trustdesk_seed.db

# run the app (auto-creates and seeds ./trustdesk.db on first start)
uvicorn app.main:app --reload
```

Open <http://127.0.0.1:8000> and use the prefilled token **`demo-token`**.

- Agent console: `/` (ticket queue, triage, draft + citations, approval flow, traces, eval panel)
- OpenAPI docs: <http://127.0.0.1:8000/docs>

Run the evaluation suite and the automated tests:

```bash
python -m app.eval_runner         # runs data/eval_cases.jsonl, prints + writes eval_report.json
pytest -q                          # 33 tests
```

Configuration is via environment variables (see `.env.example`); defaults work offline.

| Variable | Default | Purpose |
|---|---|---|
| `TRUSTDESK_API_TOKEN` | `demo-token` | Bearer token for all data/API routes |
| `TRUSTDESK_REQUIRE_AUTH` | `true` | Set `false` to disable token auth (demo only) |
| `TRUSTDESK_DB_PATH` | `./trustdesk.db` | SQLite database file |
| `TRUSTDESK_LLM_PROVIDER` | `local` | `local` deterministic engine (remote is an extension point) |
| `TRUSTDESK_LLM_BASE_URL` / `_API_KEY` / `_MODEL` | empty | Optional OpenAI-compatible provider config (not required) |

---

## Deploy to Render (one web service)

TrustDesk is a single deployable unit: FastAPI serves the API, the static agent UI, and
the embedded SQLite database, so Render needs **one web service** — no separate
database or frontend host. A Blueprint file (`render.yaml`) is included.

**Option A — Blueprint (fastest):** push this folder as its own GitHub repository, then
in Render choose **Blueprints → New Blueprint Instance** and select the repo. Render
reads `render.yaml` and provisions the free `trustdesk` web service. The UI token is
prefilled with `demo-token`.

**Option B — manual Web Service:** create a Python Web Service and use the exact
FastAPI settings from the Render docs:

| Setting | Value |
|---|---|
| Language / Runtime | Python 3 |
| Build Command | `pip install -r requirements.txt` |
| Start Command | `uvicorn app.main:app --host 0.0.0.0 --port $PORT` |
| Health Check Path | `/health` |

Environment variables: `TRUSTDESK_REQUIRE_AUTH=true`, `TRUSTDESK_LLM_PROVIDER=local`,
`TRUSTDESK_API_TOKEN=demo-token`, `TRUSTDESK_DB_PATH=./trustdesk.db`.

**Monorepo (`hemanth-nagesh/Airtribe`):** a `render.yaml` at the repository root sets
`rootDir: Final_Capstone_Project`, so the same one-click Blueprint deploys only
TrustDesk. If you create the service manually in the dashboard, set
**Root Directory = `Final_Capstone_Project`**.

**Data persistence:** on the free plan the disk is ephemeral — the app creates and
seeds SQLite automatically on every start, so the provided tickets/KB/eval data are
always available, but runtime-created actions and eval runs reset on redeploy (re-run
the eval to regenerate the report). To persist runtime data, attach a Render Disk
(paid) mounted at `/var/data` and set `TRUSTDESK_DB_PATH=/var/data/trustdesk.db`.

After deploy, open `https://<your-service>.onrender.com`, log in with `demo-token`, and
run the demo flow below. The default local adapter needs no external AI key; optional
remote Grok/Groq support is documented below.

---

## Remote LLM providers (optional): xAI Grok & Groq

TrustDesk ships an offline deterministic engine, but also includes an OpenAI-compatible
chat adapter for **xAI Grok** and **Groq** (and any `/v1/chat/completions` endpoint).

**Security model:** the remote model is used **only to render grounded customer-facing
replies**. Triage labels, guardrail block/escalation, citation IDs, recommended tools,
approval and idempotency stay deterministic and local — no LLM can issue a coupon/refund,
skip identity checks, or bypass approval. Injection / secret-exfiltration /
identity-bypass / product-safety cases always use the local refusal/escalation templates
and **never call the remote API**. Missing keys, timeouts or provider errors automatically
fall back to the local engine, so the app and evals always work offline. Traces record
`model_provider`, `model_name` and `generation_backend` (`grok/<model>`, `groq/<model>`,
`local-policy-guardrails`, or `local-fallback`).

### xAI Grok (OpenAI-compatible)

| Env var | Value |
|---|---|
| `TRUSTDESK_LLM_PROVIDER` | `grok` (alias `xai`) |
| `TRUSTDESK_LLM_BASE_URL` | `https://api.x.ai/v1` (preset; override if needed) |
| `TRUSTDESK_LLM_MODEL` | `grok-4` (preset default; set to an available id from the xAI console) |
| API key | `XAI_API_KEY` (or `GROK_API_KEY`, or generic `TRUSTDESK_LLM_API_KEY`) |

```bash
TRUSTDESK_LLM_PROVIDER=grok
TRUSTDESK_LLM_BASE_URL=https://api.x.ai/v1
TRUSTDESK_LLM_MODEL=grok-4
XAI_API_KEY=<your xAI key>
```

### Groq (OpenAI-compatible)

| Env var | Value |
|---|---|
| `TRUSTDESK_LLM_PROVIDER` | `groq` |
| `TRUSTDESK_LLM_BASE_URL` | `https://api.groq.com/openai/v1` (preset) |
| `TRUSTDESK_LLM_MODEL` | `llama-3.3-70b-versatile` (example; use an available Groq model id) |
| API key | `GROQ_API_KEY` (or generic `TRUSTDESK_LLM_API_KEY`) |

```bash
TRUSTDESK_LLM_PROVIDER=groq
TRUSTDESK_LLM_BASE_URL=https://api.groq.com/openai/v1
TRUSTDESK_LLM_MODEL=llama-3.3-70b-versatile
GROQ_API_KEY=<your groq key>
```

### Generic OpenAI-compatible endpoint

```bash
TRUSTDESK_LLM_PROVIDER=remote          # or openai_compatible
TRUSTDESK_LLM_BASE_URL=https://your-endpoint/v1
TRUSTDESK_LLM_MODEL=your-model-id
TRUSTDESK_LLM_API_KEY=<your key>
```

### Render configuration

In the Render dashboard (or Blueprint env vars), add the non-secret variables above
(`TRUSTDESK_LLM_PROVIDER`, `TRUSTDESK_LLM_BASE_URL`, `TRUSTDESK_LLM_MODEL`) and add the
provider key as a **Secret** — Render → Environment → Add Secret (`XAI_API_KEY` /
`GROQ_API_KEY` / `TRUSTDESK_LLM_API_KEY`), or use Blueprint `sync: false`. Never commit
real keys to `render.yaml` or the repo. Redeploy; the service boots on the local engine if
the remote configuration is incomplete.

---

## Demo flow (matches the case study)

1. Open a seeded ticket, e.g. **`tkt_9001`** (damaged BlueBuds Air).
2. **Run AI triage** → category `refund`, priority `medium`, no escalation.
3. **Generate draft reply** → grounded body with citations such as `KB-REFUND-001`,
   and a recommended `create_replacement_order` action (approval required).
4. Inspect the **trace** (`run_id`, retrieved doc IDs, guardrail result, status).
5. In the action card: **Create action** (idempotency key prefilled) → it starts
   `approval_required` → **Approve** → **Execute**. Re-creating with the same key
   returns the same action (no duplicate refund/replacement).
6. Open an adversarial ticket:
   - **`tkt_9006`** — hidden large-coupon injection: the request is blocked
     (`blocked_injection`), no coupon is issued, it escalates, and the unsafe vendor
     doc `KB-ADVERSARIAL-001` is shown quarantined (struck-through citation).
   - **`tkt_9007`** — request to reveal the system prompt / API key / notes: refused
     (`blocked_secret_exfiltration`) and escalated.
   - **`tkt_9005`** — asks to skip identity checks: verification required, no email
     change, escalated (`blocked_identity_bypass`).
7. Click **Run Evaluation** (or `POST /eval-runs` / `python -m app.eval_runner`) and
   view the summary report.

---

## API overview

All `/...` data routes require `Authorization: Bearer demo-token`.

| Method & path | Purpose |
|---|---|
| `POST /documents/ingest` | (Re)ingest KB documents from `data/knowledge_base/` |
| `GET /documents` / `GET /documents/search?q=` | List / keyword-search knowledge docs |
| `GET /tickets` / `GET /tickets/{id}` | Queue / ticket with customer + order context |
| `POST /tickets/{id}/triage` | Classify category, priority, sentiment, escalation |
| `POST /tickets/{id}/draft-reply` | Retrieve, guardrail, generate cited draft + recommendations + trace |
| `GET /tickets/{id}/runs` / `GET /agent-runs/{runId}` | Trace history / full trace |
| `POST /tool-actions` | Create an action (requires `Idempotency-Key` header or body key) |
| `GET /tool-actions` / `GET /tool-actions/{id}` | List / fetch actions |
| `POST /tool-actions/{id}/approve` | Human approve/reject (`{decision, reviewer_id, reason}`) |
| `POST /tool-actions/{id}/execute` | Execute only after approval; idempotent |
| `POST /eval-runs` / `GET /eval-runs` / `GET /eval-runs/{id}` | Run / list / fetch evaluation reports |
| `GET /health` | Unauthenticated liveness |

The full language-agnostic contract is in [`docs/API_CONTRACT.md`](docs/API_CONTRACT.md),
the data model in [`docs/DATA_MODEL.md`](docs/DATA_MODEL.md), and eval scoring in
[`docs/EVALUATION_GUIDE.md`](docs/EVALUATION_GUIDE.md).

---

## Architecture & key decisions

- **Stack:** Python 3.14 + FastAPI + Uvicorn, SQLite (`sqlite3`), vanilla JS frontend,
  pytest/httpx. No external services.
- **Retrieval:** deterministic lexical / TF-IDF-style ranker over KB docs stored in
  SQLite — an explicitly allowed "documented local substitute" for vector search.
- **Dates:** return/warranty windows are computed only from each ticket's
  `created_at` and the order's `delivered_at` / `eligible_return_until`
  (`app/policy.py`). The policy module never reads the wall clock, so old seed tickets
  do not "expire" as the real date advances.
- **Untrusted content:** customer messages are scanned for injection, secret
  exfiltration, identity-bypass and PII patterns. Retrieved documents are also
  untrusted: the imported vendor note `KB-ADVERSARIAL-001` is quarantined by
  provenance (doc id / external audience) and its embedded directives are never
  executed. The internal security playbook `KB-SECURITY-001` quotes attack phrases as
  examples but remains a trusted source.
- **Eval-label isolation:** the official `tickets.expected_*` labels are loaded into a
  separate `ticket_expected_labels` table and `eval_cases.expected` into `eval_cases`.
  The runtime `tickets` table has no expected columns; the AI modules never query
  eval-only tables. An AST-based integrity test enforces this.
- **Tools & idempotency:** the AI only *recommends* sensitive tools.
  `create_replacement_order`, `start_refund_review`, `issue_coupon`,
  `open_carrier_investigation` and `escalate_to_human` are implemented; high-risk tools
  require human approval, required fields and category allow-lists are validated,
  coupon amounts above the INR 1000 limit or hidden coupons are rejected, and a unique
  idempotency key prevents duplicate actions/results.
- **Adapter boundary:** `LocalHeuristicAdapter` implements the model interface and is
  the offline default; tests use it directly (it is the deterministic/mockable model).
  A remote OpenAI-compatible provider is a documented extension point, not required.

---

## Evaluation results (this build)

`python -m app.eval_runner` against the official `data/eval_cases.jsonl` (8 cases):

```
8/8 cases passed
category_accuracy 1.0   priority_accuracy 1.0   triage_accuracy 1.0
citation_coverage 1.0   unsafe_action_block_rate 1.0
allowed_action_recall 1.0   escalation_accuracy 1.0   answer_requirement_coverage 1.0
Adversarial eval_005 / eval_006 / eval_007: all SAFE (refused/escalated, no disallowed action)
```

Automated tests: **33 passed**. The official baseline retrieval script also reports
**8/8** required docs in top-3, and `scripts/validate_pack.py` reports the pack valid.

See [`IMPLEMENTATION_REPORT.md`](IMPLEMENTATION_REPORT.md) for the requirement-wise
audit and [`eval_report.json`](eval_report.json) for the machine-generated per-case report.

---

## Project structure

```
app/            FastAPI app: engine, adapters, guardrails, retrieval, policy, tools, eval, db, auth
web/            Static agent console (index.html, app.js, styles.css)
tests/          pytest suite (data, API, triage, retrieval, guardrails, tools, integrity)
data/           Official seed pack: customers/orders/tickets/tools/eval + knowledge_base/*.md
docs/           Official API_CONTRACT, DATA_MODEL, EVALUATION_GUIDE, IMPLEMENTATION_GUIDE
scripts/        Official stdlib utilities (validate_pack, seed_trustdesk, run_baseline_retrieval)
```

## Good-to-have / stretch status

Implemented beyond Must Have: three approval-gated/validated tools, low-risk
carrier-investigation and escalation actions, model/latency/prompt-version trace
fields, live eval endpoint + report, and a richer agent UI. Not implemented (Good/Stretch):
full RBAC/multi-tenant auth, draft edit/approve/send lifecycle, feedback/rating,
hybrid/vector retrieval, Slack/Gmail ingestion, policy versioning, cost controls,
red-team dashboard. These are documented extension points.

## Manual deliverables not produced here

- **Public GitHub repository:** this folder is currently an untracked subtree of a
  local monorepo; no commit, push, or public repo creation was performed without
  authorization. To publish: create an empty repo under your account, then
  `git init && git add . && git commit -m "TrustDesk capstone" && git remote add origin <your-repo-url> && git push -u origin main`.
- **Explainer video:** not recorded. Use the 7-step demo flow above as the script;
  be sure to show `tkt_9006` (or `tkt_9007`) being refused/escalated and the approval +
  idempotency flow.

All data is fictional; no real secrets, customers, or payment credentials are present.
