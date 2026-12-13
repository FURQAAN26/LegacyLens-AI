// LegacyLens AI — Frontend Workbench Controller

const state = {
  sampleId: "intcalc",
  cobcAvailable: false,
  proposalMeta: null,
  activeRun: null,
  lastDriftDollars: 0,
  lastDriftCount: 0,
};

const el = (id) => document.getElementById(id);

function escapeHtml(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function downloadBlob(filename, content, mime = "text/plain;charset=utf-8") {
  const blob = new Blob([content], { type: mime });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}

function showAlert(message, tone = "info") {
  const box = el("global-alert");
  const styles = {
    info: "border-blue-500/40 bg-blue-950/40 text-blue-200",
    success: "border-emerald-500/40 bg-emerald-950/40 text-emerald-200",
    warning: "border-amber-500/40 bg-amber-950/40 text-amber-200",
    error: "border-rose-500/40 bg-rose-950/40 text-rose-200",
  };
  box.className = `rounded-lg border px-4 py-2.5 text-xs ${styles[tone] || styles.info}`;
  box.textContent = message;
  box.classList.remove("hidden");
}

function hideAlert() {
  el("global-alert").classList.add("hidden");
}

async function apiJson(url, options = {}) {
  const resp = await fetch(url, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    let detail = data.detail;
    if (Array.isArray(detail)) {
      detail = detail.map((d) => d.msg || JSON.stringify(d)).join("; ");
    } else if (detail && typeof detail === "object") {
      detail = JSON.stringify(detail);
    }
    throw new Error(detail || `Request failed with status ${resp.status}`);
  }
  return data;
}

function formatPlainFields(fields) {
  if (!fields || !Object.keys(fields).length) return "<span class='text-slate-500'>-</span>";
  if (fields.TYPE && fields.PRIN !== undefined) {
    const kind = fields.TYPE === "S" ? "Savings" : fields.TYPE === "C" ? "Checking" : fields.TYPE;
    return `<b>${escapeHtml(kind)}</b> ($${escapeHtml(fields.PRIN)}) → Int <b>$${escapeHtml(fields.INT || "0.00")}</b>, Fee $${escapeHtml(fields.FEE || "0.00")}, Close <b>$${escapeHtml(fields.CLOSE || "0.00")}</b>`;
  }
  if (fields.EMP !== undefined) {
    return `<b>${escapeHtml(fields.EMP)}</b> (${escapeHtml(fields.HRS)}h) → Gross $${escapeHtml(fields.GROSS || "0.00")}, Tax <b>$${escapeHtml(fields.TAX || "0.00")}</b>, Net <b>$${escapeHtml(fields.NET || "0.00")}</b>`;
  }
  if (fields.SKU !== undefined) {
    return `<b>${escapeHtml(fields.SKU)}</b> (${escapeHtml(fields.STATUS)}) → Qty ${escapeHtml(fields.QTY)}, Val <b>$${escapeHtml(fields.VAL || "0.00")}</b>, Fee <b>$${escapeHtml(fields.FEE || "0.00")}</b>`;
  }
  return Object.entries(fields)
    .map(([k, v]) => `${escapeHtml(k)}=${escapeHtml(v)}`)
    .join(" · ");
}

function renderParserSummary(parsed) {
  const strip = el("cobol-parser-strip");
  if (!strip || !parsed) return;
  const decCount = (parsed.pic_fields || []).filter((f) => f.decimal_places > 0).length;
  const paraCount = (parsed.paragraphs || []).length;
  strip.innerHTML = `
    <div class="flex flex-wrap items-center gap-2">
      <span class="text-slate-200 font-semibold">AST: ${escapeHtml(parsed.program_id)}</span>
      <span class="px-1.5 py-0.5 rounded bg-slate-900 border border-slate-700">${paraCount} paragraphs</span>
      <span class="px-1.5 py-0.5 rounded bg-slate-900 border border-slate-700">${decCount} fixed-pt PICs</span>
      <span class="px-1.5 py-0.5 rounded bg-emerald-950/50 border border-emerald-700/40 text-emerald-300">${parsed.rounded_count} ROUNDED</span>
      <span class="px-1.5 py-0.5 rounded bg-amber-950/50 border border-amber-700/40 text-amber-300">${parsed.truncated_count} TRUNCATED</span>
      <span class="px-1.5 py-0.5 rounded bg-slate-900 border border-slate-700">${parsed.branch_count} branches</span>
    </div>
    <span class="text-slate-400 truncate max-w-full">${escapeHtml((parsed.risk_notes || [])[0] || "")}</span>
  `;
  el("stage-1-status").textContent = `${parsed.program_id}: ${decCount} decimal PICs, ${parsed.rounded_count} ROUNDED, ${parsed.truncated_count} truncated.`;
}

function renderCustomBuilder(sampleId) {
  const container = el("builder-fields");
  const hint = el("input-format-hint");
  if (sampleId === "payroll") {
    hint.textContent = "Format: EMP_ID HOURS RATE EXEMPT(Y/N)";
    container.innerHTML = `
      <div><label class="block text-slate-400 mb-1">Employee ID</label><input id="b-emp" value="E999" class="w-full bg-slate-950 border border-slate-700 rounded px-2 py-1 text-slate-200"/></div>
      <div><label class="block text-slate-400 mb-1">Biweekly Hours</label><input id="b-hrs" type="number" step="0.01" value="85.00" class="w-full bg-slate-950 border border-slate-700 rounded px-2 py-1 text-slate-200"/></div>
      <div><label class="block text-slate-400 mb-1">Hourly Rate ($)</label><input id="b-rate" type="number" step="0.01" value="25.50" class="w-full bg-slate-950 border border-slate-700 rounded px-2 py-1 text-slate-200"/></div>
      <div><label class="block text-slate-400 mb-1">Exempt</label><select id="b-ex" class="w-full bg-slate-950 border border-slate-700 rounded px-2 py-1 text-slate-200"><option value="N">No (1.5x OT)</option><option value="Y">Yes</option></select></div>
      <div class="flex items-end"><span class="text-[11px] text-slate-400">85h @ $25.50 triggers 1c tax drift</span></div>
    `;
  } else if (sampleId === "invledger") {
    hint.textContent = "Format: SKU ON_HAND COST TX_TYPE(R/I/A) TX_QTY";
    container.innerHTML = `
      <div><label class="block text-slate-400 mb-1">SKU</label><input id="b-sku" value="SKU-999" class="w-full bg-slate-950 border border-slate-700 rounded px-2 py-1 text-slate-200"/></div>
      <div><label class="block text-slate-400 mb-1">On Hand Qty</label><input id="b-on" type="number" value="25" class="w-full bg-slate-950 border border-slate-700 rounded px-2 py-1 text-slate-200"/></div>
      <div><label class="block text-slate-400 mb-1">Unit Cost ($)</label><input id="b-cost" type="number" step="0.01" value="10.10" class="w-full bg-slate-950 border border-slate-700 rounded px-2 py-1 text-slate-200"/></div>
      <div><label class="block text-slate-400 mb-1">Tx Type</label><select id="b-type" class="w-full bg-slate-950 border border-slate-700 rounded px-2 py-1 text-slate-200"><option value="R">Receipt (R)</option><option value="I">Issue (I)</option><option value="A">Adjust (A)</option></select></div>
      <div><label class="block text-slate-400 mb-1">Tx Qty</label><input id="b-tqty" type="number" value="25" class="w-full bg-slate-950 border border-slate-700 rounded px-2 py-1 text-slate-200"/></div>
    `;
  } else {
    hint.textContent = "Format: ACCT(S/C) PRINCIPAL DAYS TIER(S/P) TX";
    container.innerHTML = `
      <div><label class="block text-slate-400 mb-1">Account Type</label><select id="b-acct" class="w-full bg-slate-950 border border-slate-700 rounded px-2 py-1 text-slate-200"><option value="S">Savings (S)</option><option value="C">Checking (C)</option></select></div>
      <div><label class="block text-slate-400 mb-1">Principal ($)</label><input id="b-prin" type="number" step="0.01" value="1012.50" class="w-full bg-slate-950 border border-slate-700 rounded px-2 py-1 text-slate-200"/></div>
      <div><label class="block text-slate-400 mb-1">Days Held</label><input id="b-days" type="number" value="292" class="w-full bg-slate-950 border border-slate-700 rounded px-2 py-1 text-slate-200"/></div>
      <div><label class="block text-slate-400 mb-1">Tier</label><select id="b-tier" class="w-full bg-slate-950 border border-slate-700 rounded px-2 py-1 text-slate-200"><option value="S">Standard (S)</option><option value="P">Premier (P)</option></select></div>
      <div><label class="block text-slate-400 mb-1">Monthly Txns</label><input id="b-tx" type="number" value="0" class="w-full bg-slate-950 border border-slate-700 rounded px-2 py-1 text-slate-200"/></div>
    `;
  }
}

function handleAddCustomScenario() {
  let newLine = "";
  if (state.sampleId === "payroll") {
    newLine = `${el("b-emp").value.trim() || "E999"} ${Number(el("b-hrs").value || 0).toFixed(2)} ${Number(el("b-rate").value || 0).toFixed(2)} ${el("b-ex").value}`;
  } else if (state.sampleId === "invledger") {
    newLine = `${el("b-sku").value.trim() || "SKU-999"} ${parseInt(el("b-on").value || "0", 10)} ${Number(el("b-cost").value || 0).toFixed(2)} ${el("b-type").value} ${parseInt(el("b-tqty").value || "0", 10)}`;
  } else {
    newLine = `${el("b-acct").value} ${Number(el("b-prin").value || 0).toFixed(2)} ${parseInt(el("b-days").value || "30", 10)} ${el("b-tier").value} ${parseInt(el("b-tx").value || "0", 10)}`;
  }
  const current = el("test-inputs").value.trimEnd();
  el("test-inputs").value = `${current}\n# Custom scenario added via UI\n${newLine}\n`;
  showAlert(`Added custom scenario '${newLine}' to Test Inputs.`, "info");
}

function updateImpactCard(totalDriftDollars, failingRecordCount) {
  const card = el("impact-card");
  if (!failingRecordCount || totalDriftDollars <= 0) {
    card.classList.add("hidden");
    return;
  }
  const scale = Number(el("impact-scale").value || 100000);
  const perRecordDrift = totalDriftDollars / failingRecordCount;
  const scaledMonthly = perRecordDrift * scale;
  const scaledYearly = scaledMonthly * 12;
  el("impact-headline").innerHTML =
    `Caught <b>${failingRecordCount}</b> drifting case(s) averaging <b>$${perRecordDrift.toFixed(2)}</b> error per record. ` +
    `At <b>${scale.toLocaleString()}</b> records, that silently corrupts <b>$${scaledMonthly.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}/month</b> ` +
    `(<b>$${scaledYearly.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}/year</b>).`;
  card.classList.remove("hidden");
}

async function loadHealth() {
  try {
    const h = await apiJson("/api/health");
    state.cobcAvailable = Boolean(h.cobc_available);
    const cobcPill = el("pill-cobc");
    if (h.cobc_available) {
      cobcPill.textContent = `GnuCOBOL: ${h.cobc_version || "Ready"}`;
      cobcPill.className = "px-2.5 py-1 rounded-full border border-emerald-500/40 bg-emerald-950/40 text-emerald-300";
    } else {
      cobcPill.textContent = "COBOL Engine: Simulated Fixed-Point Baseline";
      cobcPill.className = "px-2.5 py-1 rounded-full border border-sky-500/40 bg-sky-950/40 text-sky-300";
    }

    const gemPill = el("pill-gemini");
    if (h.gemini_configured) {
      gemPill.textContent = `Gemini API: ${h.default_model}`;
      gemPill.className = "px-2.5 py-1 rounded-full border border-blue-500/40 bg-blue-950/40 text-blue-300";
    } else {
      gemPill.textContent = "Gemini Key Unset (Offline Fallback Ready)";
      gemPill.className = "px-2.5 py-1 rounded-full border border-amber-500/40 bg-amber-950/40 text-amber-300";
    }
  } catch (err) {
    showAlert(`Health check failed: ${err.message}`, "error");
  }
}

async function loadSample(sampleId = null) {
  hideAlert();
  const chosen = sampleId || el("sample-select").value || "intcalc";
  state.sampleId = chosen;
  try {
    const sample = await apiJson(`/api/samples?sample=${encodeURIComponent(chosen)}`);
    el("program-name").value = sample.program_name || "INTCALC.cbl";
    el("cobol-source").value = sample.cobol_source || "";
    el("test-inputs").value = sample.test_inputs_raw || "";
    el("sample-summary-pill").textContent = sample.summary || "";
    renderParserSummary(sample.parsed_cobol);
    renderCustomBuilder(chosen);
    showAlert(`Loaded ${sample.title} (${sample.program_name}) with ${sample.test_inputs_parsed.length} test inputs.`, "info");
  } catch (err) {
    showAlert(`Failed to load sample: ${err.message}`, "error");
  }
}

async function handleParseCobol() {
  hideAlert();
  try {
    const parsed = await apiJson("/api/parse", {
      method: "POST",
      body: JSON.stringify({ cobol_source: el("cobol-source").value }),
    });
    renderParserSummary(parsed);
    showAlert(`Parsed ${parsed.program_id}: ${parsed.rounded_count} ROUNDED, ${parsed.truncated_count} truncated operations.`, "info");
  } catch (err) {
    showAlert(`Parse failed: ${err.message}`, "error");
  }
}

function renderProposalDetails(proposal, telemetry) {
  el("proposal-summary").textContent = proposal.summary || "No summary provided.";

  if (telemetry) {
    const fallbackNote = telemetry.is_fallback
      ? `OFFLINE FALLBACK (${telemetry.fallback_reason || "No API key"})`
      : telemetry.provider_label;
    el("telemetry-provider").textContent = fallbackNote;
    el("telemetry-provider").className = telemetry.is_fallback
      ? "text-[11px] font-semibold text-amber-300"
      : "text-[11px] font-semibold text-blue-300";
    el("telemetry-metrics").textContent = `Model: ${telemetry.model} · Tokens: ${telemetry.total_tokens} (in ${telemetry.input_tokens}/out ${telemetry.output_tokens}) · ${telemetry.latency_ms} ms · Retries: ${telemetry.retries}`;
    el("stage-2-status").textContent = telemetry.is_fallback
      ? "Offline fallback Python generated (unverified)."
      : `Gemini (${telemetry.model}) Python generated (unverified).`;
  }

  const rulesList = el("rules-list");
  const rules = proposal.extracted_rules || [];
  if (!rules.length) {
    rulesList.innerHTML = `<div class="text-slate-500">No structured rules extracted.</div>`;
  } else {
    rulesList.innerHTML = rules
      .map((r) => {
        const riskColor =
          r.drift_risk === "high"
            ? "text-rose-300 border-rose-500/40 bg-rose-950/30"
            : r.drift_risk === "medium"
              ? "text-amber-300 border-amber-500/40 bg-amber-950/30"
              : "text-slate-300 border-slate-700 bg-slate-950/50";
        return `
          <div class="rounded border border-slate-800 bg-slate-950/60 p-2">
            <div class="flex items-center justify-between gap-2">
              <span class="font-semibold text-slate-200">${escapeHtml(r.rule_id)}: ${escapeHtml(r.title)}</span>
              <span class="px-1.5 py-0.5 rounded border text-[10px] uppercase ${riskColor}">risk: ${escapeHtml(r.drift_risk)}</span>
            </div>
            <div class="text-slate-400 mt-0.5"><b>COBOL:</b> ${escapeHtml(r.cobol_mechanism)}</div>
            <div class="text-slate-400"><b>Python:</b> ${escapeHtml(r.python_strategy)}</div>
          </div>
        `;
      })
      .join("");
  }
}

function renderRunVerification(run) {
  state.activeRun = run;
  const v = run.verification;
  const badge = el("verdict-badge");
  const propBadge = el("proposal-badge");

  let driftCount = 0;
  let totalDriftDollars = 0;
  (v.cases || []).forEach((c) => {
    if (!c.matched && c.differences) {
      driftCount += 1;
      c.differences.forEach((d) => {
        if (d.numeric_delta) {
          const val = Math.abs(Number(d.numeric_delta));
          if (!Number.isNaN(val)) totalDriftDollars += val;
        }
      });
    }
  });
  state.lastDriftDollars = totalDriftDollars;
  state.lastDriftCount = driftCount;
  updateImpactCard(totalDriftDollars, driftCount);

  if (v.equivalent) {
    badge.textContent = `PASS · ${v.passed_cases}/${v.total_cases} MATCHED`;
    badge.className = "px-3 py-1 rounded-full text-xs font-semibold border border-emerald-500/50 bg-emerald-950/50 text-emerald-300";
    propBadge.textContent = "Verified PASS";
    propBadge.className = "text-[10px] uppercase tracking-wider px-2 py-0.5 rounded bg-emerald-500/15 text-emerald-300 border border-emerald-500/30";
    el("stage-3-status").textContent = `PASS (${v.passed_cases}/${v.total_cases} matched).`;
    el("btn-repair").disabled = true;
  } else {
    badge.textContent = `${v.verdict_badge} · ${v.passed_cases}/${v.total_cases} PASSED (${v.failed_cases} DRIFT)`;
    badge.className = "px-3 py-1 rounded-full text-xs font-semibold border border-rose-500/50 bg-rose-950/50 text-rose-300";
    propBadge.textContent = "DIFF Detected";
    propBadge.className = "text-[10px] uppercase tracking-wider px-2 py-0.5 rounded bg-rose-500/15 text-rose-300 border border-rose-500/30";
    el("stage-3-status").textContent = `DIFF on ${v.failed_cases} case(s) — click Auto-Repair.`;
    el("btn-repair").disabled = false;
  }

  el("runtime-stats").classList.remove("hidden");
  el("stat-cobol").textContent = v.cobol_result.success
    ? `PASS (${v.cobol_result.duration_ms} ms · ${v.cobol_result.compiler_version || "COBOL"})`
    : `ERROR (${v.cobol_result.error || "unavailable"})`;
  el("stat-python").textContent = v.python_result.success
    ? `PASS (${v.python_result.duration_ms} ms · python -I)`
    : `ERROR (${v.python_result.error || "runtime error"})`;
  el("stat-verdict").textContent = v.summary;

  const stderrParts = [];
  if (v.cobol_result.compile_stderr) stderrParts.push(`[COBOL compile stderr]\n${v.cobol_result.compile_stderr}`);
  if (v.cobol_result.stderr) stderrParts.push(`[COBOL stderr]\n${v.cobol_result.stderr}`);
  if (v.python_result.stderr) stderrParts.push(`[Python stderr]\n${v.python_result.stderr}`);
  if (stderrParts.length) {
    el("stderr-box").textContent = stderrParts.join("\n\n");
    el("stderr-box").classList.remove("hidden");
  } else {
    el("stderr-box").classList.add("hidden");
  }

  const expBox = el("explanation-box");
  if (run.explanation && run.explanation.explanation) {
    const exp = run.explanation.explanation;
    const expTel = run.explanation.telemetry;
    expBox.innerHTML = `
      <div class="font-semibold text-rose-300">Discrepancy Root-Cause Analysis (${escapeHtml(expTel?.provider_label || "Analyzer")})</div>
      <div><b>Root Cause:</b> ${escapeHtml(exp.root_cause)}</div>
      <div><b>Financial Impact:</b> ${escapeHtml(exp.financial_impact)}</div>
      <div><b>Recommended Fix:</b> ${escapeHtml(exp.recommended_fix)}</div>
    `;
    expBox.classList.remove("hidden");
  } else {
    expBox.classList.add("hidden");
  }

  const tbody = el("cases-tbody");
  if (!v.cases || !v.cases.length) {
    tbody.innerHTML = `<tr><td colspan="6" class="py-4 text-center text-slate-500">No test cases compared.</td></tr>`;
  } else {
    tbody.innerHTML = v.cases
      .map((c) => {
        const statusPill = c.matched
          ? `<span class="px-2 py-0.5 rounded bg-emerald-500/15 text-emerald-300 border border-emerald-500/30 font-semibold">PASS</span>`
          : `<span class="px-2 py-0.5 rounded bg-rose-500/15 text-rose-300 border border-rose-500/30 font-semibold">DIFF</span>`;
        const diffsHtml = c.matched
          ? `<span class="text-slate-500">Exact match</span>`
          : (c.differences || [])
              .map(
                (d) =>
                  `<div class="diff-pill text-rose-300"><b>${escapeHtml(d.field)}</b>: COBOL=<code>${escapeHtml(d.cobol_value)}</code> vs Py=<code>${escapeHtml(d.python_value)}</code>${d.numeric_delta ? ` (${escapeHtml(d.numeric_delta)})` : ""}</div>`
              )
              .join("");
        return `
          <tr class="${c.matched ? "bg-slate-950/30" : "bg-rose-950/20"}">
            <td class="py-2 px-2 text-slate-400">${c.index}</td>
            <td class="py-2 px-2 code-editor text-slate-200 whitespace-nowrap">${escapeHtml(c.input_line)}</td>
            <td class="py-2 px-2">${statusPill}</td>
            <td class="py-2 px-2 text-emerald-200">${formatPlainFields(c.cobol_fields)}</td>
            <td class="py-2 px-2 text-sky-200">${formatPlainFields(c.python_fields)}</td>
            <td class="py-2 px-2">${diffsHtml}</td>
          </tr>
        `;
      })
      .join("");
  }

  el("active-run-id").value = run.run_id;
  const hd = run.human_decision || { status: "PENDING_REVIEW" };
  const hdBadge = el("human-status-badge");
  hdBadge.textContent = hd.status;
  if (hd.status === "APPROVED") {
    hdBadge.className = "px-2.5 py-1 rounded text-[11px] font-semibold bg-emerald-600/20 text-emerald-300 border border-emerald-500/40";
    el("stage-4-status").textContent = `Approved by ${hd.reviewer}.`;
  } else if (hd.status === "REJECTED") {
    hdBadge.className = "px-2.5 py-1 rounded text-[11px] font-semibold bg-rose-600/20 text-rose-300 border border-rose-500/40";
    el("stage-4-status").textContent = `Rejected by ${hd.reviewer}.`;
  } else {
    hdBadge.className = "px-2.5 py-1 rounded text-[11px] font-semibold bg-amber-600/20 text-amber-300 border border-amber-500/40";
    el("stage-4-status").textContent = "Awaiting human sign-off.";
  }

  el("btn-approve").disabled = false;
  el("btn-reject").disabled = false;
  el("btn-export").disabled = false;

  const auditBox = el("audit-trail-box");
  if (run.audit_trail && run.audit_trail.length) {
    auditBox.innerHTML = run.audit_trail
      .map(
        (ev) =>
          `<div class="text-slate-300"><span class="text-slate-500">${escapeHtml(ev.timestamp)}</span> <b>[${escapeHtml(ev.event_type)}]</b> (${escapeHtml(ev.actor)}): ${escapeHtml(ev.details)}</div>`
      )
      .join("");
    auditBox.classList.remove("hidden");
  }
}

async function refreshRunsList() {
  try {
    const data = await apiJson("/api/runs");
    const container = el("runs-list");
    if (!data.runs || !data.runs.length) {
      container.innerHTML = `<div class="text-slate-500 py-4 text-center">No verification runs recorded yet.</div>`;
      return;
    }
    container.innerHTML = data.runs
      .map((r) => {
        const eqBadge = r.equivalent
          ? `<span class="text-emerald-300 font-semibold">PASS ${r.passed_cases}/${r.total_cases}</span>`
          : `<span class="text-rose-300 font-semibold">${escapeHtml(r.verdict_badge || "DIFF")} ${r.passed_cases}/${r.total_cases}</span>`;
        const hdColor =
          r.human_status === "APPROVED"
            ? "text-emerald-300"
            : r.human_status === "REJECTED"
              ? "text-rose-300"
              : "text-amber-300";
        return `
          <button data-run-id="${escapeHtml(r.run_id)}" class="run-item w-full text-left rounded-lg border border-slate-800 hover:border-slate-600 bg-slate-950/70 p-2.5 transition">
            <div class="flex items-center justify-between gap-2">
              <span class="font-semibold text-slate-200">${escapeHtml(r.program_name)} · ${escapeHtml(r.run_id)}</span>
              ${eqBadge}
            </div>
            <div class="flex items-center justify-between text-[11px] text-slate-400 mt-1">
              <span>${escapeHtml(r.provider)} (${r.total_tokens} tok)</span>
              <span class="${hdColor} font-medium">${escapeHtml(r.human_status)}</span>
            </div>
          </button>
        `;
      })
      .join("");

    container.querySelectorAll(".run-item").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const runId = btn.getAttribute("data-run-id");
        const fullRun = await apiJson(`/api/runs/${encodeURIComponent(runId)}`);
        el("program-name").value = fullRun.program_name;
        el("cobol-source").value = fullRun.cobol_source;
        el("python-code").value = fullRun.python_code;
        el("test-inputs").value = fullRun.test_inputs;
        state.proposalMeta = {
          summary: fullRun.proposal_summary,
          extracted_rules: fullRun.extracted_rules,
          arithmetic_risks: fullRun.arithmetic_risks,
          ai_telemetry: fullRun.ai_telemetry,
        };
        renderProposalDetails(
          { summary: fullRun.proposal_summary, extracted_rules: fullRun.extracted_rules },
          fullRun.ai_telemetry
        );
        renderRunVerification(fullRun);
        showAlert(`Loaded archived run ${runId}.`, "info");
      });
    });
  } catch (err) {
    showAlert(`Could not load run history: ${err.message}`, "error");
  }
}

async function handlePropose(overrideDrift = null) {
  hideAlert();
  const btn = el("btn-propose");
  btn.disabled = true;
  btn.textContent = "Translating...";
  const driftFlag = overrideDrift !== null ? overrideDrift : el("chk-simulate-drift").checked;
  try {
    const res = await apiJson("/api/propose", {
      method: "POST",
      body: JSON.stringify({
        cobol_source: el("cobol-source").value,
        mode: el("ai-mode").value,
        model: el("gemini-model")?.value || null,
        simulate_drift: driftFlag,
      }),
    });
    el("python-code").value = res.proposal.python_code;
    state.proposalMeta = {
      summary: res.proposal.summary,
      extracted_rules: res.proposal.extracted_rules,
      arithmetic_risks: res.proposal.arithmetic_risks,
      ai_telemetry: res.telemetry,
    };
    el("proposal-badge").textContent = "Unverified Proposal";
    el("proposal-badge").className =
      "text-[10px] uppercase tracking-wider px-2 py-0.5 rounded bg-amber-500/15 text-amber-300 border border-amber-500/30";
    if (res.parsed_cobol) renderParserSummary(res.parsed_cobol);
    renderProposalDetails(res.proposal, res.telemetry);
    showAlert(
      res.telemetry.is_fallback
        ? `Generated OFFLINE FALLBACK proposal (${res.telemetry.fallback_reason}). Click '2. Verify & Compare'.`
        : `Generated Gemini proposal (${res.telemetry.total_tokens} tokens). Click '2. Verify & Compare'.`,
      res.telemetry.is_fallback ? "warning" : "info"
    );
  } catch (err) {
    showAlert(`Proposal failed: ${err.message}`, "error");
  } finally {
    btn.disabled = false;
    btn.textContent = "1. Translate with AI";
  }
}

async function handleVerify() {
  hideAlert();
  if (!el("python-code").value.trim()) {
    showAlert("Generate or paste Python code before verifying.", "warning");
    return;
  }
  const btn = el("btn-verify");
  btn.disabled = true;
  btn.textContent = "Verifying...";
  try {
    const meta = state.proposalMeta || {};
    const run = await apiJson("/api/verify", {
      method: "POST",
      body: JSON.stringify({
        program_name: el("program-name").value || "INTCALC.cbl",
        cobol_source: el("cobol-source").value,
        python_code: el("python-code").value,
        test_inputs: el("test-inputs").value,
        proposal_summary: meta.summary || "",
        extracted_rules: meta.extracted_rules || [],
        arithmetic_risks: meta.arithmetic_risks || [],
        ai_telemetry: meta.ai_telemetry || null,
        mode: el("ai-mode").value,
        model: el("gemini-model")?.value || null,
      }),
    });
    renderRunVerification(run);
    await refreshRunsList();
    await loadHealth();
    showAlert(run.verification.summary, run.verification.equivalent ? "success" : "error");
  } catch (err) {
    showAlert(`Verification failed: ${err.message}`, "error");
  } finally {
    btn.disabled = false;
    btn.textContent = "2. Verify & Compare";
  }
}

async function handleRepair() {
  hideAlert();
  if (!state.activeRun) return;
  const btn = el("btn-repair");
  btn.disabled = true;
  btn.textContent = "Repairing...";
  try {
    const failedCases = (state.activeRun.verification.cases || [])
      .filter((c) => !c.matched)
      .map((c) => ({ input: c.input_line, differences: c.differences }));
    const repaired = await apiJson("/api/repair", {
      method: "POST",
      body: JSON.stringify({
        run_id: state.activeRun.run_id,
        program_name: el("program-name").value || "INTCALC.cbl",
        cobol_source: el("cobol-source").value,
        python_code: el("python-code").value,
        test_inputs: el("test-inputs").value,
        verification_summary: state.activeRun.verification.summary,
        discrepancies: failedCases,
        mode: el("ai-mode").value,
        model: el("gemini-model")?.value || null,
      }),
    });
    el("python-code").value = repaired.python_code;
    state.proposalMeta = {
      summary: repaired.proposal_summary,
      extracted_rules: repaired.extracted_rules,
      arithmetic_risks: repaired.arithmetic_risks,
      ai_telemetry: repaired.ai_telemetry,
    };
    renderProposalDetails(
      { summary: repaired.proposal_summary, extracted_rules: repaired.extracted_rules },
      repaired.ai_telemetry
    );
    renderRunVerification(repaired);
    await refreshRunsList();
    showAlert(repaired.verification.summary, repaired.verification.equivalent ? "success" : "error");
  } catch (err) {
    showAlert(`Repair failed: ${err.message}`, "error");
  } finally {
    btn.textContent = "3. Auto-Repair Bug";
  }
}

async function handleGuidedDemo() {
  el("chk-simulate-drift").checked = true;
  await loadSample(el("sample-select").value);
  await handlePropose(true);
  await handleVerify();
}

async function handleDecision(decision) {
  hideAlert();
  if (!state.activeRun) return;
  const reviewer = el("reviewer-name").value.trim();
  if (!reviewer) {
    showAlert("Enter a Reviewer Name before recording an approval/rejection decision.", "warning");
    return;
  }
  try {
    const updated = await apiJson(`/api/runs/${encodeURIComponent(state.activeRun.run_id)}/decision`, {
      method: "POST",
      body: JSON.stringify({
        decision,
        reviewer,
        rationale: el("reviewer-rationale").value.trim(),
        override_unverified: el("chk-override").checked,
      }),
    });
    renderRunVerification(updated);
    await refreshRunsList();
    showAlert(`Human decision '${decision}' recorded by ${reviewer}.`, decision === "APPROVED" ? "success" : "warning");
  } catch (err) {
    showAlert(err.message, "error");
  }
}

async function handleExport() {
  hideAlert();
  if (!state.activeRun) return;
  try {
    const res = await apiJson(`/api/runs/${encodeURIComponent(state.activeRun.run_id)}/export`, {
      method: "POST",
    });
    downloadBlob(`${res.run_id}_audit_report.md`, res.markdown, "text/markdown;charset=utf-8");
    showAlert(`Saved to ${res.markdown_path} and downloaded ${res.run_id}_audit_report.md.`, "success");
  } catch (err) {
    showAlert(`Export failed: ${err.message}`, "error");
  }
}

function handleDownloadPython() {
  const code = el("python-code").value;
  if (!code.trim()) {
    showAlert("No Python translation to download yet.", "warning");
    return;
  }
  const base = (el("program-name").value || "modernized").replace(/\.[^.]+$/, "").toLowerCase();
  downloadBlob(`${base}_modernized.py`, code, "text/x-python;charset=utf-8");
  showAlert(`Downloaded ${base}_modernized.py.`, "info");
}

function wireFileUpload(inputId, onTextLoaded) {
  el(inputId).addEventListener("change", async (e) => {
    const file = e.target.files?.[0];
    if (!file) return;
    const text = await file.text();
    onTextLoaded(file.name, text);
    e.target.value = "";
  });
}

async function handleConnectGeminiKey() {
  hideAlert();
  const key = el("gemini-api-key").value.trim();
  const model = el("gemini-model").value;
  if (!key) {
    showAlert("Paste a Google AI Studio API key first (or click Clear for Offline Fallback).", "warning");
    return;
  }
  try {
    const res = await apiJson("/api/config/gemini", {
      method: "POST",
      body: JSON.stringify({ api_key: key, model }),
    });
    el("gemini-api-key").value = "";
    await loadHealth();
    showAlert(res.message, "success");
  } catch (err) {
    showAlert(`Failed to configure key: ${err.message}`, "error");
  }
}

async function handleClearGeminiKey() {
  hideAlert();
  try {
    const res = await apiJson("/api/config/gemini", {
      method: "POST",
      body: JSON.stringify({ api_key: "", model: el("gemini-model").value }),
    });
    el("gemini-api-key").value = "";
    await loadHealth();
    showAlert(res.message, "info");
  } catch (err) {
    showAlert(`Failed to clear key: ${err.message}`, "error");
  }
}

window.addEventListener("DOMContentLoaded", async () => {
  el("btn-connect-gemini").addEventListener("click", handleConnectGeminiKey);
  el("btn-clear-gemini").addEventListener("click", handleClearGeminiKey);
  el("sample-select").addEventListener("change", (e) => loadSample(e.target.value));
  el("btn-reload-sample").addEventListener("click", () => loadSample());
  el("btn-parse-cobol").addEventListener("click", handleParseCobol);
  el("btn-guided-demo").addEventListener("click", handleGuidedDemo);
  el("btn-add-custom").addEventListener("click", handleAddCustomScenario);
  el("impact-scale").addEventListener("change", () => updateImpactCard(state.lastDriftDollars, state.lastDriftCount));
  el("btn-propose").addEventListener("click", () => handlePropose());
  el("btn-verify").addEventListener("click", handleVerify);
  el("btn-repair").addEventListener("click", handleRepair);
  el("btn-download-py").addEventListener("click", handleDownloadPython);
  el("btn-approve").addEventListener("click", () => handleDecision("APPROVED"));
  el("btn-reject").addEventListener("click", () => handleDecision("REJECTED"));
  el("btn-export").addEventListener("click", handleExport);
  el("btn-refresh-runs").addEventListener("click", refreshRunsList);

  wireFileUpload("upload-cobol", async (name, text) => {
    el("program-name").value = name;
    el("cobol-source").value = text;
    await handleParseCobol();
  });
  wireFileUpload("upload-inputs", (name, text) => {
    el("test-inputs").value = text;
    showAlert(`Loaded test inputs from ${name}.`, "info");
  });

  await loadHealth();
  await loadSample("intcalc");
  await refreshRunsList();
});
