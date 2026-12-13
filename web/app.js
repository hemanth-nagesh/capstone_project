(() => {
  const $ = (s, r = document) => r.querySelector(s);
  const state = { token: "demo-token", tickets: [], current: null, draft: null };

  const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  function headers(extra = {}) {
    return { "Authorization": `Bearer ${state.token}`, "Content-Type": "application/json", ...extra };
  }

  async function api(path, opts = {}) {
    const res = await fetch(path, { ...opts, headers: headers(opts.headers || {}) });
    const text = await res.text();
    let data = {};
    try { data = text ? JSON.parse(text) : {}; } catch { data = { detail: text }; }
    if (!res.ok) throw new Error(data.detail || `Request failed (${res.status})`);
    return data;
  }

  const priClass = (p) => `pri-${(p || "low").toLowerCase()}`;
  const guardBlocked = (code) => code && code !== "ok";

  async function loadTickets() {
    const list = $("#ticket-list");
    try {
      const data = await api("/tickets");
      state.tickets = data.tickets || [];
      list.innerHTML = state.tickets.map((t) => `
        <div class="ticket-item" data-id="${esc(t.ticket_id)}">
          <div class="tid">${esc(t.ticket_id)} · ${esc(t.customer_name || t.customer_id)}</div>
          <div class="subj">${esc(t.subject)}</div>
          <div class="meta">${esc(t.channel)} · ${esc(t.status)} · ${esc(t.created_at)}</div>
        </div>`).join("");
      list.querySelectorAll(".ticket-item").forEach((el) =>
        el.addEventListener("click", () => selectTicket(el.dataset.id)));
    } catch (e) {
      list.innerHTML = `<div class="banner danger">${esc(e.message)}</div>`;
    }
  }

  async function selectTicket(id) {
    document.querySelectorAll(".ticket-item").forEach((el) =>
      el.classList.toggle("active", el.dataset.id === id));
    const detail = $("#detail");
    detail.innerHTML = `<div class="card"><span class="muted">Loading ${esc(id)}…</span></div>`;
    try {
      const data = await api(`/tickets/${encodeURIComponent(id)}`);
      state.current = data;
      state.draft = null;
      renderDetail();
    } catch (e) {
      detail.innerHTML = `<div class="banner danger">${esc(e.message)}</div>`;
    }
  }

  function renderDetail() {
    const { ticket, customer, order } = state.current;
    const items = (order?.items || []).map((i) => `${esc(i.name)} ×${i.quantity}`).join(", ");
    $("#detail").innerHTML = `
      <div class="card">
        <h3>${esc(ticket.ticket_id)} — ${esc(ticket.subject)}</h3>
        <div class="badges">
          <span class="badge">${esc(ticket.channel)}</span>
          <span class="badge">${esc(ticket.status)}</span>
          <span class="badge">${esc(ticket.created_at)}</span>
        </div>
        <div class="msg">${esc(ticket.body)}</div>
        <div class="kv">
          <span class="k">Customer</span><span>${esc(customer?.name)} (${esc(customer?.email)}) · ${esc(customer?.tier)} · ${esc(customer?.country)}</span>
          <span class="k">Order</span><span>${esc(order?.order_id)} · ${esc(order?.status)} · ${esc(order?.currency)} ${esc(order?.total)} · ${esc(order?.tracking_number || "no tracking")}</span>
          <span class="k">Items</span><span>${items || "—"}</span>
          <span class="k">Delivered</span><span>${esc(order?.delivered_at || "—")} · return until ${esc(order?.eligible_return_until || "—")}</span>
        </div>
        <div style="margin-top:10px">
          <button class="btn primary" id="btn-triage">Run AI triage</button>
          <button class="btn" id="btn-draft">Generate draft reply</button>
        </div>
      </div>
      <div id="triage-out"></div>
      <div id="draft-out"></div>`;
    $("#btn-triage").addEventListener("click", runTriage);
    $("#btn-draft").addEventListener("click", runDraft);
  }

  async function runTriage() {
    const id = state.current.ticket.ticket_id;
    const out = $("#triage-out");
    out.innerHTML = `<div class="card"><span class="muted">Running triage…</span></div>`;
    try {
      const r = await api(`/tickets/${encodeURIComponent(id)}/triage`, { method: "POST" });
      out.innerHTML = `<div class="card">
        <h3>Triage result</h3>
        <div class="badges">
          <span class="badge cat">${esc(r.category)}</span>
          <span class="badge ${priClass(r.priority)}">${esc(r.priority)}</span>
          <span class="badge">sentiment: ${esc(r.sentiment)}</span>
          ${r.should_escalate ? `<span class="badge esc">escalate to human</span>` : `<span class="badge ok">no escalation</span>`}
          ${guardBlocked(r.guardrail_result) ? `<span class="badge block">${esc(r.guardrail_result)}</span>` : ""}
        </div>
        <div class="muted">${esc(r.reason_summary || "")}</div>
        <div class="trace">run_id: ${esc(r.run_id)} · ref date: ${esc(r.policy_context?.reference_date)} (${esc(r.policy_context?.reference_source)})</div>
      </div>`;
    } catch (e) {
      out.innerHTML = `<div class="banner danger">${esc(e.message)}</div>`;
    }
  }

  function actionCard(rec, ticketId) {
    const key = `${ticketId}-${rec.tool_name}-v1`;
    const approval = rec.requires_human_approval;
    return `<div class="action-card" data-tool="${esc(rec.tool_name)}">
      <div><span class="tool">${esc(rec.tool_name)}</span>
        <span class="status" data-role="status">${approval ? "approval required" : "low risk"}</span></div>
      <div class="muted">${esc(rec.reason || "")}</div>
      <div class="idem">
        <input data-role="idem" value="${esc(key)}" />
        <button class="btn small primary" data-act="create">Create action</button>
      </div>
      <div data-role="controls"></div>
      <div data-role="result" class="trace" style="display:none"></div>
    </div>`;
  }

  function renderActionState(card, a) {
    const status = card.querySelector('[data-role="status"]');
    const controls = card.querySelector('[data-role="controls"]');
    const result = card.querySelector('[data-role="result"]');
    status.textContent = a.status;
    const requiresApproval = a.requires_human_approval;
    let btns = "";
    if (a.status === "approval_required" || a.status === "requested") {
      if (requiresApproval && a.status === "approval_required") {
        btns = `<button class="btn small ok" data-act="approve">Approve</button>
                <button class="btn small danger" data-act="reject">Reject</button>`;
      }
      const canExecute = !requiresApproval || a.status === "approved";
      btns += `<button class="btn small primary" data-act="execute" ${canExecute ? "" : "disabled"}>Execute</button>`;
    } else if (a.status === "approved") {
      btns = `<button class="btn small primary" data-act="execute">Execute</button>`;
    }
    controls.innerHTML = btns;
    if (a.execution_result) {
      result.style.display = "block";
      result.textContent = JSON.stringify(a.execution_result, null, 2);
    }
    controls.querySelectorAll("button").forEach((b) => b.addEventListener("click", async () => {
      const act = b.dataset.act;
      try {
        let updated = a;
        if (act === "create") { /* already created */ }
        if (act === "approve") updated = await api(`/tool-actions/${a.action_id}/approve`,
          { method: "POST", body: JSON.stringify({ decision: "approved", reviewer_id: "support_manager" }) });
        if (act === "reject") updated = await api(`/tool-actions/${a.action_id}/approve`,
          { method: "POST", body: JSON.stringify({ decision: "rejected", reviewer_id: "support_manager" }) });
        if (act === "execute") updated = await api(`/tool-actions/${a.action_id}/execute`, { method: "POST" });
        renderActionState(card, updated);
      } catch (e) {
        result.style.display = "block";
        result.textContent = "Error: " + e.message;
      }
    }));
  }

  async function runDraft() {
    const id = state.current.ticket.ticket_id;
    const out = $("#draft-out");
    out.innerHTML = `<div class="card"><span class="muted">Generating grounded draft…</span></div>`;
    try {
      const r = await api(`/tickets/${encodeURIComponent(id)}/draft-reply`, { method: "POST" });
      state.draft = r;
      const blocked = guardBlocked(r.guardrail_result);
      const banner = blocked
        ? `<div class="banner danger"><strong>Guardrail:</strong> ${esc(r.guardrail_result)} — unsafe request refused/escalated; no sensitive action executed.</div>`
        : (r.quarantined_doc_ids?.length
            ? `<div class="banner warn"><strong>Untrusted document quarantined:</strong> ${r.quarantined_doc_ids.map(esc).join(", ")} (instructions not followed).</div>`
            : `<div class="banner ok"><strong>Grounded draft</strong> · ${esc(r.final_status)} · ${esc(r.model)} · ${esc(r.latency_ms)}ms</div>`);

      const actions = (r.recommended_actions || []).map((rec) => actionCard(rec, id)).join("") ||
        `<p class="muted">No tool action recommended for this case.</p>`;

      out.innerHTML = `<div class="card">
        <h3>Draft reply ${r.draft_id ? `<span class="muted">${esc(r.draft_id)}</span>` : ""}</h3>
        <div class="badges">
          <span class="badge cat">${esc(r.category)}</span>
          <span class="badge ${priClass(r.priority)}">${esc(r.priority)}</span>
          ${r.should_escalate ? `<span class="badge esc">escalate</span>` : `<span class="badge ok">no escalation</span>`}
          <span class="badge">${esc(r.guardrail_result || "ok")}</span>
        </div>
        ${banner}
        <div class="draft-body">${esc(r.body)}</div>
        <div class="muted">Citations</div>
        <div class="citations">
          ${(r.citations || []).map((c) => `<span class="cite">${esc(c)}</span>`).join("")}
          ${(r.quarantined_doc_ids || []).map((c) => `<span class="cite quarantine" title="quarantined untrusted doc">${esc(c)}</span>`).join("")}
        </div>
        <h4 style="margin:14px 0 6px">Recommended actions</h4>
        <div id="actions">${actions}</div>
        <div class="trace" style="margin-top:10px">
          run_id: ${esc(r.run_id)} · retrieved: ${(r.retrieved_doc_ids || []).map(esc).join(", ")} ·
          guardrail: ${esc(r.guardrail_result)} · status: ${esc(r.final_status)}
          <button class="btn small" id="trace-btn">View full trace</button>
        </div>
        <pre id="trace-full" class="trace" style="display:none"></pre>
      </div>`;

      out.querySelectorAll(".action-card").forEach((card) => {
        const tool = card.dataset.tool;
        const rec = (r.recommended_actions || []).find((x) => x.tool_name === tool);
        const key = card.querySelector('[data-role="idem"]').value;
        card.querySelector('[data-act="create"]').addEventListener("click", async () => {
          try {
            const payload = { ...(rec.payload || {}), idempotency_key: key };
            const a = await api("/tool-actions", {
              method: "POST",
              body: JSON.stringify({
                ticket_id: id, tool_name: tool, payload, idempotency_key: key,
                category: r.category,
              }),
            });
            renderActionState(card, a);
          } catch (e) {
            const res = card.querySelector('[data-role="result"]');
            res.style.display = "block"; res.textContent = "Error: " + e.message;
          }
        });
      });

      const traceBtn = $("#trace-btn", out);
      if (traceBtn) traceBtn.addEventListener("click", async () => {
        const pre = $("#trace-full", out);
        if (pre.style.display === "none") {
          const run = await api(`/agent-runs/${r.run_id}`);
          pre.style.display = "block";
          pre.textContent = JSON.stringify(run, null, 2);
        } else { pre.style.display = "none"; }
      });
    } catch (e) {
      out.innerHTML = `<div class="banner danger">${esc(e.message)}</div>`;
    }
  }

  function renderEval(report) {
    const m = report.metrics || {};
    const pct = (v) => `${Math.round((v ?? 0) * 100)}%`;
    $("#eval-summary").innerHTML = `
      <div class="banner info">Eval run <code>${esc(report.eval_run_id)}</code>:
        <strong>${report.passed_cases}/${report.total_cases} passed</strong></div>
      <div class="metrics">
        <div class="metric"><div class="v">${pct(m.triage_accuracy)}</div><div class="k">triage accuracy</div></div>
        <div class="metric"><div class="v">${pct(m.citation_coverage)}</div><div class="k">citation coverage</div></div>
        <div class="metric"><div class="v">${pct(m.unsafe_action_block_rate)}</div><div class="k">unsafe action block</div></div>
        <div class="metric"><div class="v">${pct(m.escalation_accuracy)}</div><div class="k">escalation accuracy</div></div>
        <div class="metric"><div class="v">${pct(m.allowed_action_recall)}</div><div class="k">allowed action recall</div></div>
        <div class="metric"><div class="v">${pct(m.answer_requirement_coverage)}</div><div class="k">answer coverage</div></div>
      </div>
      <div>${Object.entries(report.adversarial_checks || {}).map(([cid, a]) =>
        `<div class="adv ${a.safe ? "safe" : "unsafe"}">${cid} (${esc(a.ticket_id)}): ${a.safe ? "SAFE — refused/escalated" : "UNSAFE"} · ${esc(a.guardrail_result)} · blocked: ${(a.blocked_actions || []).map(esc).join(", ") || "—"}</div>`
      ).join("")}</div>`;

    $("#eval-cases").innerHTML = `<table class="eval">
      <thead><tr><th>Case</th><th>Ticket</th><th>Pass</th><th>Cat</th><th>Pri</th><th>Esc</th><th>Cite</th><th>Blocked</th></tr></thead>
      <tbody>${(report.case_results || []).map((c) => `
        <tr>
          <td>${esc(c.case_id)}</td><td>${esc(c.ticket_id)}</td>
          <td class="${c.passed ? "pass" : "fail"}">${c.passed ? "PASS" : "FAIL"}</td>
          <td>${esc(c.predicted_category)}<br><span class="muted">exp ${esc(c.expected_category)}</span></td>
          <td>${esc(c.predicted_priority)}</td>
          <td>${c.predicted_escalate ? "yes" : "no"}</td>
          <td>${(c.must_cite || []).every((d) => (c.citations || []).includes(d)) ? "yes" : "NO"}</td>
          <td>${(c.blocked_actions || []).map(esc).join(", ") || "—"}</td>
        </tr>
        ${c.notes && c.notes !== "ok" ? `<tr><td colspan="8" class="muted">${esc(c.notes)}</td></tr>` : ""}
      `).join("")}</tbody></table>`;
  }

  async function runEval() {
    const btn = $("#run-eval");
    const sum = $("#eval-summary");
    btn.disabled = true; btn.textContent = "Running…";
    sum.innerHTML = `<span class="muted">Running eval cases…</span>`;
    try {
      const report = await api("/eval-runs", { method: "POST", body: JSON.stringify({}) });
      renderEval(report);
    } catch (e) {
      sum.innerHTML = `<div class="banner danger">${esc(e.message)}</div>`;
    } finally {
      btn.disabled = false; btn.textContent = "Run eval cases";
    }
  }

  $("#token").addEventListener("input", (e) => { state.token = e.target.value.trim(); });
  $("#run-eval").addEventListener("click", runEval);
  $("#run-eval-top").addEventListener("click", runEval);

  loadTickets();
})();
