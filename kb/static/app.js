// Knowledge Compass front end (vanilla JS). Talks to the FastAPI backend; streams via fetch + SSE parsing.
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const api = async (url, opts) => { const r = await fetch(url, opts); if (!r.ok) throw new Error(`${r.status} ${await r.text()}`); return r.json(); };
const DOMAINS = ["Architecture", "Business", "Application", "Data", "Technology", "Infrastructure", "Security", "Operations", "Governance"];

function preferredTheme() {
  try {
    const saved = localStorage.getItem("kb-theme");
    if (saved === "dark" || saved === "light") return saved;
  } catch (e) {
    console.warn("Could not read the saved theme preference.", e);
  }
  return window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
}

function applyTheme(theme, persist = false) {
  document.documentElement.dataset.theme = theme;
  const toggle = $("#themeToggle");
  toggle.textContent = theme === "dark" ? "☀ Light" : "☾ Dark";
  toggle.setAttribute("aria-label", `Switch to ${theme === "dark" ? "light" : "dark"} theme`);
  toggle.setAttribute("aria-pressed", String(theme === "dark"));
  if (persist) {
    try {
      localStorage.setItem("kb-theme", theme);
    } catch (e) {
      console.warn("Could not save the theme preference.", e);
    }
  }
}

applyTheme(preferredTheme());
$("#themeToggle").onclick = () => applyTheme(document.documentElement.dataset.theme === "dark" ? "light" : "dark", true);

async function sseFetch(url, body, on) {
  const res = await fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  if (!res.ok) { on.error?.(`${res.status}: ${await res.text()}`); return; }
  const reader = res.body.getReader(); const dec = new TextDecoder(); let buf = "";
  while (true) {
    const { value, done } = await reader.read(); if (done) break;
    buf += dec.decode(value, { stream: true });
    let i;
    while ((i = buf.indexOf("\n\n")) >= 0) {
      const raw = buf.slice(0, i); buf = buf.slice(i + 2);
      let ev = "message", data = "";
      for (const line of raw.split("\n")) {
        if (line.startsWith("event: ")) ev = line.slice(7);
        else if (line.startsWith("data: ")) data += line.slice(6);
      }
      let parsed; try { parsed = JSON.parse(data); } catch { parsed = data; }
      try { on[ev]?.(parsed); } catch (e) { console.error(`display error in "${ev}" handler`, e); }  // never stop reading the stream
    }
  }
}

// ---------------------------------------------------------------- markdown (small, safe: escapes first)
function md(src) {
  const lines = esc(src).split("\n"); const out = []; let i = 0;
  const inline = (s) => s.replace(/`([^`]+)`/g, "<code>$1</code>").replace(/\*\*([^*]+)\*\*/g, "<b>$1</b>").replace(/(^|[^*])\*([^*\s][^*]*)\*/g, "$1<i>$2</i>");
  while (i < lines.length) {
    const l = lines[i];
    if (/^\s*\|.*\|\s*$/.test(l) && i + 1 < lines.length && /^\s*\|[\s:|-]+\|\s*$/.test(lines[i + 1])) {
      const cells = (r) => r.trim().replace(/^\||\|$/g, "").split("|").map((c) => inline(c.trim()));
      let h = `<table><tr>${cells(l).map((c) => `<th>${c}</th>`).join("")}</tr>`; i += 2;
      while (i < lines.length && /^\s*\|.*\|\s*$/.test(lines[i])) { h += `<tr>${cells(lines[i]).map((c) => `<td>${c}</td>`).join("")}</tr>`; i++; }
      out.push(h + "</table>"); continue;
    }
    if (/^\s*```/.test(l)) {
      const code = [];
      i++;
      while (i < lines.length && !/^\s*```/.test(lines[i])) code.push(lines[i++]);
      if (i < lines.length) i++;
      out.push(`<pre><code>${code.join("\n")}</code></pre>`);
      continue;
    }
    if (/^\s*([-*•])\s+/.test(l)) { let h = "<ul>"; while (i < lines.length && /^\s*([-*•])\s+/.test(lines[i])) { h += `<li>${inline(lines[i].replace(/^\s*[-*•]\s+/, ""))}</li>`; i++; } out.push(h + "</ul>"); continue; }
    if (/^\s*\d+[.)]\s+/.test(l)) { let h = "<ol>"; while (i < lines.length && /^\s*\d+[.)]\s+/.test(lines[i])) { h += `<li>${inline(lines[i].replace(/^\s*\d+[.)]\s+/, ""))}</li>`; i++; } out.push(h + "</ol>"); continue; }
    const hm = l.match(/^(#{1,4})\s+(.*)/); if (hm) { const level = hm[1].length; out.push(`<h${level}>${inline(hm[2])}</h${level}>`); i++; continue; }
    if (!l.trim()) { i++; continue; }
    // always consume the current line (a lone "| a | b |" row while a table is still streaming used to loop forever)
    let p = [inline(l)]; i++;
    while (i < lines.length && lines[i].trim() && !/^\s*([-*•]|\d+[.)])\s+/.test(lines[i]) && !/^\s*\|/.test(lines[i]) && !/^#{1,4}\s/.test(lines[i])) { p.push(inline(lines[i])); i++; }
    out.push(`<p>${p.join("<br>")}</p>`);
  }
  return out.join("");
}

// ---------------------------------------------------------------- tabs + status
$$("#tabs button").forEach((b) => b.onclick = () => showTab(b.dataset.tab));
function showTab(t) {
  $$("#tabs button").forEach((b) => b.classList.toggle("active", b.dataset.tab === t));
  $$(".tab").forEach((s) => s.classList.toggle("active", s.id === `tab-${t}`));
  if (t === "browse") loadBrowse(); if (t === "index") loadIndex(); if (t === "usage") loadUsage(); if (t === "scan") loadScan(); if (t === "search") loadSearchFilters(); if (t === "guide") loadGuide();
}
let guideLoaded = false;
async function loadGuide() {
  if (guideLoaded) return;
  const content = $("#guideContent");
  try {
    const response = await fetch("/static/user_guide.md");
    if (!response.ok) throw new Error(`${response.status} ${await response.text()}`);
    content.innerHTML = md(await response.text());
    guideLoaded = true;
  } catch (error) {
    content.innerHTML = `<div class="notice">Could not load the user guide: ${esc(error.message || error)}</div>`;
  }
}
async function loadStatus() {
  try {
    const s = await api("/api/status"); const pill = $("#statusPill");
    const y = s.counts.relevance?.Y || 0;
    pill.textContent = `${s.api_key_present ? "Model enabled" : "Rules only"} · ${y} KB files`;
    pill.className = "pill " + (s.api_key_present ? "ok" : "warn");
    return s;
  } catch (e) { $("#statusPill").textContent = "server error"; }
}

// ---------------------------------------------------------------- ASK
let currentPlan = null, approvedPlan = null, originalQ = "";
let currentAnswer = null, currentMetrics = null, currentFeedback = null;
let traceItems = [], activeAnswerDetail = "";
let askBusyCount = 0;

function setAskBusy(busy) {
  askBusyCount = Math.max(0, askBusyCount + (busy ? 1 : -1));
  $("#clearAskBtn").disabled = askBusyCount > 0;
}

function visiblePlanStep(d) {
  let label = d.label;
  let detail = d.detail || "";
  if (label === "Reasoning over metadata") {
    label = "Working out what you are asking";
    detail = "Finding relevant files and evidence for your plan.";
  } else if (label === "Writing the answer") {
    label = "Generating answer";
    detail = detail.replace(/^.*\b(\d+) passages$/, "Using $1 retrieved passages");
  }
  return { ...d, label, detail, files: d.files || [] };
}
function addStep(d) {
  const item = visiblePlanStep(d);
  traceItems.push(item);
  if (activeAnswerDetail === "trace") openAnswerDetail("trace");
}

function updateAnswerTools() {
  const tools = $("#answerTools");
  tools.classList.toggle("hidden", !currentAnswer);
  const complete = Boolean(currentAnswer && !currentAnswer.incomplete && !currentAnswer.truncated);
  const saved = Boolean(currentFeedback?.qaId) && complete;
  $("#feedbackAccept").disabled = !saved || Boolean(currentFeedback?.pending);
  $("#feedbackReject").disabled = !saved || Boolean(currentFeedback?.pending);
  $("#feedbackAccept").setAttribute("aria-pressed", String(currentFeedback?.value === "like"));
  $("#feedbackReject").setAttribute("aria-pressed", String(currentFeedback?.value === "dislike"));
  $("#feedbackStatus").textContent = currentFeedback?.value === "like" ? "Accepted"
    : currentFeedback?.value === "dislike" ? "Rejected"
      : currentFeedback?.pending ? "Saving feedback…"
      : saved ? "Accept or reject this answer"
        : currentAnswer && !complete ? "Incomplete answers cannot be rated."
        : "Feedback available when the answer is saved.";
}

function resetAsk() {
  currentPlan = null; approvedPlan = null; currentAnswer = null; currentMetrics = null; currentFeedback = null;
  traceItems = []; activeAnswerDetail = "";
  $("#planCard").classList.add("hidden"); $("#answerWrap").classList.add("hidden");
  $("#answerDetailLinks").classList.add("hidden");
  $("#answer").innerHTML = '<span class="muted">Your answer will appear here after approval.</span>';
  $("#answerStatus").textContent = "";
  $("#copyAnswerBtn").classList.add("hidden");
  $("#copyAnswerBtn").disabled = true;
  $("#copyAnswerStatus").textContent = "";
  $("#noticeBox").innerHTML = ""; $("#reuseCard").classList.add("hidden");
  $("#drawer").classList.add("hidden");
  updateAnswerTools();
}
function notice(msg) { $("#noticeBox").insertAdjacentHTML("beforeend", `<div class="notice">${esc(msg)}</div>`); }
$("#planBtn").onclick = () => { const q = $("#question").value.trim(); if (q) { originalQ = q; runPlan(q); } };
$("#question").addEventListener("keydown", (e) => { if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) $("#planBtn").click(); });
$("#includeStructuredData").onchange = async () => {
  const picker = $("#structuredDataPicker");
  picker.classList.toggle("hidden", !$("#includeStructuredData").checked);
  if (!$("#includeStructuredData").checked) return;
  const status = $("#structuredDataStatus");
  status.textContent = "Looking for ready data files…";
  try {
    const response = await api("/api/structured/files");
    const select = $("#structuredDataFiles");
    const selected = new Set([...select.selectedOptions].map((option) => option.value));
    select.innerHTML = response.items.map((file) =>
      `<option value="${file.id}" ${selected.has(String(file.id)) ? "selected" : ""}>${esc(file.path)} · ${esc(fmtBytes(file.size || 0))}</option>`
    ).join("");
    status.textContent = response.items.length
      ? `Found ${response.items.length} ready file(s) in ${response.folder}. Choose only the files needed for this question.`
      : `No CSV / Excel files are ready in ${response.folder}. Place approved lineage or mapping files there, then run Scan. You can still ask normal document and code questions without selecting data.`;
  } catch (error) {
    status.textContent = `Could not load structured sources: ${error.message || error}`;
  }
};
$("#structuredDataFiles").onchange = () => {
  const selected = $("#structuredDataFiles").selectedOptions.length;
  $("#structuredDataStatus").textContent = selected
    ? `${selected} data file(s) selected. Compass will use only these if you approve the plan.`
    : "No data files selected. The question will use normal document and code search.";
};
function selectedStructuredFileIds() {
  if (!$("#includeStructuredData").checked) return [];
  return [...$("#structuredDataFiles").selectedOptions].map((option) => Number(option.value));
}

function startPlanProgress() {
  const card = $("#planCard");
  card.classList.remove("hidden");
  card.setAttribute("aria-busy", "true");
  card.innerHTML = `<div class="plan-progress" role="status" aria-live="polite">
    <span class="plan-spinner" aria-hidden="true"></span>
    <div><strong>Preparing your plan…</strong>
      <div id="planProgressStatus" class="muted small">Searching your question and indexed evidence…</div>
      <ol id="planProgressSteps"></ol>
    </div>
  </div>`;
}
function updatePlanProgress(step) {
  const status = $("#planProgressStatus");
  const list = $("#planProgressSteps");
  if (!status || !list) return;
  status.textContent = step.detail ? `${step.label} — ${step.detail}` : step.label;
  const item = document.createElement("li");
  item.textContent = step.label;
  list.append(item);
}
function finishPlanProgress() {
  $("#planCard").removeAttribute("aria-busy");
}

let suggestionTimer = null, suggestionRequest = 0;
const questionInput = $("#question"), suggestionBox = $("#questionSuggestions");
$("#clearAskBtn").onclick = () => {
  questionInput.value = "";
  originalQ = "";
  clearTimeout(suggestionTimer);
  suggestionRequest++;
  suggestionBox.innerHTML = "";
  suggestionBox.classList.add("hidden");
  resetAsk();
  questionInput.focus();
};
async function loadQuestionSuggestions() {
  const request = ++suggestionRequest;
  const query = questionInput.value.trim();
  try {
    const result = await api(`/api/question-suggestions?q=${encodeURIComponent(query)}`);
    if (request !== suggestionRequest || document.activeElement !== questionInput) return;
    const questions = result.questions || [];
    const faqMatches = result.faq_matches || [];
    if (!questions.length && !faqMatches.length) {
      suggestionBox.classList.add("hidden");
      suggestionBox.innerHTML = "";
      return;
    }
    suggestionBox.innerHTML = `${questions.length ? `<div class="suggestion-group-title">${query ? "Questions asked before" : "Frequently asked"}</div>
      ${questions.map((item, i) => `<button type="button" class="question-suggestion" role="option" data-question="${esc(item.question)}">
        <span>${esc(item.question)}</span><small>${item.uses > 1 ? `asked ${item.uses} times` : "previously answered"}</small></button>`).join("")}` : ""}
      ${faqMatches.length ? `<div class="suggestion-group-title">Matching FAQ passages</div>
        ${faqMatches.map((item) => `<button type="button" class="question-suggestion faq-suggestion" role="option"
          data-faq-heading="${esc(item.heading)}" data-faq-name="${esc(item.name)}">
          <span>${esc(item.heading || item.name)}</span><small>${esc(item.name)} · ${esc(item.locator)}</small></button>`).join("")}` : ""}`;
    suggestionBox.classList.remove("hidden");
  } catch (e) {
    if (request === suggestionRequest) {
      suggestionBox.innerHTML = "";
      suggestionBox.classList.add("hidden");
    }
  }
}
questionInput.addEventListener("focus", () => {
  clearTimeout(suggestionTimer);
  suggestionTimer = setTimeout(loadQuestionSuggestions, 80);
});
questionInput.addEventListener("input", () => {
  clearTimeout(suggestionTimer);
  suggestionTimer = setTimeout(loadQuestionSuggestions, 250);
});
questionInput.addEventListener("blur", () => {
  setTimeout(() => suggestionBox.classList.add("hidden"), 120);
});
suggestionBox.addEventListener("mousedown", (event) => event.preventDefault());
suggestionBox.addEventListener("click", (event) => {
  const button = event.target.closest("[data-question], [data-faq-heading]");
  if (!button) return;
  const text = button.dataset.question || `What does the FAQ section "${button.dataset.faqHeading}" in "${button.dataset.faqName}" say about ${questionInput.value.trim()}?`;
  questionInput.value = text;
  suggestionBox.classList.add("hidden");
  questionInput.focus();
});

async function runPlan(question, previous = null, feedback = "", skip_reuse = false) {
  const structuredFileIds = selectedStructuredFileIds();
  resetAsk();
  setAskBusy(true);
  startPlanProgress();
  $("#planBtn").disabled = true;
  $("#planBtn").textContent = "Planning…";
  $("#planBtn").setAttribute("aria-busy", "true");
  let completed = false;
  try {
    await sseFetch("/api/plan", { question, previous, feedback, skip_reuse, structured_file_ids: structuredFileIds }, {
      step: (step) => {
        const visible = visiblePlanStep(step);
        addStep(visible);
        updatePlanProgress(visible);
      },
      notice: notice,
      reuse: (r) => { completed = true; finishPlanProgress(); $("#planCard").classList.add("hidden"); renderReuse(r, question); },
      plan: (p) => {
        completed = true;
        currentPlan = p;
        const fit = p.context_relevance || {};
        const files = (p.candidate_files || []).map((file) => file.name || file.path).filter(Boolean);
        addStep({
          label: "Linked KB evidence to the plan",
          detail: `${fit.matched_passages || 0} supporting passages across ${fit.matched_files || 0} files; candidates: ${files.join(", ") || "none"}`,
          files: (p.candidate_files || []).map((file) => ({ file_id: file.file_id, name: file.name || file.path })),
        });
        renderPlan(p);
      },
      usage: (u) => { const m = $("#planUsage"); if (m) m.textContent = `plan: ${u.input_tokens}+${u.output_tokens} tokens · $${u.cost_usd}`; },
      error: (e) => {
        completed = true;
        finishPlanProgress();
        const card = $("#planCard");
        card.classList.remove("hidden");
        card.innerHTML = `<div class="notice">${esc(e)}</div>`;
      },
    });
    if (!completed) {
      finishPlanProgress();
      $("#planCard").innerHTML = '<div class="notice">Planning ended before a plan was returned. Please try again.</div>';
    }
  } catch (e) {
    finishPlanProgress();
    $("#planCard").innerHTML = `<div class="notice">Could not create a plan: ${esc(e.message || e)}</div>`;
  } finally {
    $("#planBtn").disabled = false;
    $("#planBtn").textContent = "Create plan";
    $("#planBtn").removeAttribute("aria-busy");
    setAskBusy(false);
  }
}

function chips(arr, cls = "") { return (arr || []).length ? `<div class="chips">${arr.map((x) => `<span class="chip ${cls}">${esc(x)}</span>`).join("")}</div>` : `<span class="muted small">none</span>`; }

function renderPlan(p) {
  const c = $("#planCard"); c.classList.remove("hidden");
  c.classList.remove("collapsed");
  finishPlanProgress();
  const fit = p.context_relevance || {};
  const fitLabels = {
    strong: "Strong passage match",
    partial: "Partial passage match",
    weak: "Weak passage match",
    metadata_only: "Metadata match only",
    none: "No matching passages",
  };
  const fitScore = ["strong", "partial", "weak"].includes(fit.status) ? ` · best passage coverage ${pct(fit.score)}` : "";
  const cands = p.candidate_files.map((f) => `<label class="cand"><input type="checkbox" checked data-fid="${f.file_id}">
      <span><a class="link" data-open="${f.file_id}">${esc(f.name)}</a> <span class="chip">${esc(f.doc_type)}</span> <span class="chip dom">${esc(f.domain)}</span><br>
      <span class="why">${esc(f.why)}</span></span></label>`).join("");
  const others = (p.other_candidates || []).map((f) => `<label class="cand"><input type="checkbox" data-fid="${f.file_id}">
      <span><a class="link" data-open="${f.file_id}">${esc(f.path.split("/").pop())}</a> <span class="chip">${esc(f.doc_type)}</span></span></label>`).join("");
  const rationale = (p.reasoning || []).filter(Boolean);
  c.innerHTML = `
    <div class="plan-card-header">
      <h2 class="plan-card-title">Plan</h2>
      <button id="togglePlanBtn" type="button" class="plan-collapse" aria-controls="planBody" aria-expanded="true">Collapse</button>
    </div>
    <div id="planBody" class="plan-body">
    <h3>I understood your question as</h3>
    <div class="uq">${esc(p.understood_question)}</div>
    <div class="plan-graph-link"><a href="#" class="detail-link" id="showPlanGraph">Show plan graph</a></div>
    ${p.clarifying_question ? `<div class="notice" role="group" aria-labelledby="clarificationTitle">
      <strong id="clarificationTitle">One clarification before answering</strong>
      <p>${esc(p.clarifying_question)}</p>
      <textarea id="clarificationReply" rows="2" aria-label="Your clarification" placeholder="Answer the question above"></textarea>
      <div class="row gap wrap"><button class="primary" type="button" id="clarificationSubmit">Update plan</button>
        <span id="clarificationError" class="small" role="status"></span></div>
    </div>` : ""}
    ${p.structured_sources?.length ? `<div class="notice small"><b>Structured data:</b> after approval, run read-only SQL over ${p.structured_sources.map((source) => esc(source.path)).join(", ")} and combine the results with retrieved KB evidence.</div>` : ""}
    ${fit.status ? `<div class="context-fit ${esc(fit.status)}"><b>KB context fit:</b> ${esc(fitLabels[fit.status] || "Not assessed")}${fitScore}
      <div class="small">Based on lexical overlap with retrieved passages (${fit.matched_files || 0} files, ${fit.matched_passages || 0} passages); it is a search signal, not proof. No passage evidence blocks answering; weak or partial matches need careful review.</div></div>` : ""}
    ${p.in_scope === false ? `<div class="notice">Answer generation is disabled because the indexed KB has no supporting passage. ${esc(p.scope_note)}</div>` : ""}
    ${rationale.length ? `<details class="plan-rationale" open><summary>Why this plan</summary><ul>${rationale.map((step) => `<li>${esc(step)}</li>`).join("")}</ul></details>` : ""}
    <div class="cols">
      <div><h3>Identifiers</h3>${chips(p.identifiers, "id")}</div>
      <div><h3>Domains · doc types</h3>${chips(p.domains, "dom")} <div style="height:4px"></div>${chips(p.doc_types)}</div>
    </div>
    <div class="cols">
      <div><h3>Will look in these files</h3>${cands || `<span class="muted small">${p.in_scope === false ? "No matching files found in the indexed KB." : "No specific files; whole KB."}</span>`}
        ${others ? `<details style="margin-top:6px"><summary class="muted small">other candidates (${p.other_candidates.length})</summary>${others}</details>` : ""}</div>
      <div><h3>Search queries <span class="muted small">(editable, one per line)</span></h3>
        <textarea id="planQueries" rows="4">${esc((p.search_queries || []).join("\n"))}</textarea>
        <div class="field-help">These terms search indexed file passages after approval. Add exact codes, field names or source-specific wording to improve matching.</div>
        <h3>The answer will cover</h3><ul class="small" style="margin:4px 0 0;padding-left:18px">${(p.answer_outline || []).map((x) => `<li>${esc(x)}</li>`).join("")}</ul></div>
    </div>
    <div class="plan-actions">
      <button class="ok" id="approveBtn">✓ Approve plan &amp; answer</button>
      <button id="editBtn">✎ Edit question</button>
      <span class="muted small" id="planUsage"></span>
    </div>
    <div class="edit-box hidden" id="editBox">
      <textarea id="editQ" rows="3">${esc(p.understood_question)}</textarea>
      <div class="row gap"><button class="primary" id="replanBtn">Update plan</button><button id="answerAsIs">Use wording and answer</button><span class="muted small">Update plan searches the KB again; use wording and answer keeps the current plan.</span></div>
    </div></div>`;
  $("#togglePlanBtn").onclick = (event) => {
    const collapsed = c.classList.toggle("collapsed");
    event.currentTarget.setAttribute("aria-expanded", String(!collapsed));
    event.currentTarget.textContent = collapsed ? "Expand" : "Collapse";
  };
  $$("[data-open]", c).forEach((a) => a.onclick = (e) => { e.preventDefault(); openFile(+a.dataset.open); });
  $("#showPlanGraph").onclick = (e) => { e.preventDefault(); openAnswerDetail("graph"); };
  const needsClarification = Boolean(p.clarifying_question);
  $("#approveBtn").disabled = p.in_scope === false || needsClarification;
  $("#approveBtn").onclick = () => approve();
  const clarificationSubmit = $("#clarificationSubmit");
  if (clarificationSubmit) clarificationSubmit.onclick = () => {
    const reply = $("#clarificationReply").value.trim();
    if (!reply) {
      $("#clarificationError").textContent = "Please answer the clarification before updating the plan.";
      $("#clarificationReply").focus();
      return;
    }
    const question = questionInput.value.trim() || originalQ;
    originalQ = question;
    runPlan(question, currentPlan, reply);
  };
  $("#editBtn").onclick = () => { $("#editBox").classList.toggle("hidden"); $("#editQ").focus(); };
  $("#replanBtn").onclick = () => { const q = $("#editQ").value.trim(); if (q) { $("#question").value = q; runPlan(q, currentPlan, q); } };
  $("#answerAsIs").disabled = p.in_scope === false || needsClarification;
  $("#answerAsIs").onclick = () => approve($("#editQ").value.trim());
  if (needsClarification) $("#clarificationReply").focus();
  else $("#approveBtn").focus();
}

function approve(overrideQ) {
  if (!currentPlan || currentPlan.in_scope === false || currentPlan.clarifying_question) return;
  const p = structuredClone(currentPlan);
  if (overrideQ) p.understood_question = overrideQ;
  const ids = $$("#planCard input[type=checkbox]:checked").map((x) => +x.dataset.fid);
  const all = [...p.candidate_files, ...(p.other_candidates || []).map((o) => ({ ...o, why: "added by user" }))];
  const selected = all.filter((f) => ids.includes(f.file_id));
  approvedPlan = { ...p, candidate_files: selected, structured_file_ids: p.structured_file_ids || [] };
  $("#showPlanGraph").classList.add("hidden");
  p.candidate_files = selected.map((f) => ({ file_id: f.file_id, why: f.why || "" }));
  p.search_queries = $("#planQueries").value.split("\n").map((s) => s.trim()).filter(Boolean);
  approvedPlan.search_queries = p.search_queries;
  addStep({ label: "Plan approved", detail: `${selected.length} file${selected.length === 1 ? "" : "s"} selected · ${p.search_queries.length} search quer${p.search_queries.length === 1 ? "y" : "ies"}` });
  updateAnswerTools();
  $("#approveBtn").disabled = true; $("#editBtn").disabled = true;
  runAnswer(p);
}

// ---------------- reuse of liked answers
function renderReuse(r, question) {
  const c = $("#reuseCard"); c.classList.remove("hidden");
  c.innerHTML = `<h3 style="margin:0;font-size:13px;color:var(--ok)">♻ A liked answer exists for this question</h3>
    <div class="q">${esc(r.approved_question || r.question)}</div>
    <div class="muted small">Answered ${esc(r.ts)} · match: ${esc(r.method)}${r.reason ? " — " + esc(r.reason) : ""} · similarity ${r.score}</div>
    <div class="plan-actions"><button class="ok" id="useSaved">Use saved answer (no tokens)</button><button id="answerFresh">Answer fresh instead</button></div>`;
  $("#useSaved").onclick = () => useSaved(r, question);
  $("#answerFresh").onclick = () => { c.classList.add("hidden"); if (!currentPlan || $("#planCard").classList.contains("hidden")) runPlan(question, null, "", true); };
}
async function useSaved(r, question) {
  setAskBusy(true);
  try {
    const res = await api("/api/reuse", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ qa_id: r.qa_id, question, method: r.method, score: r.score, structured_file_ids: selectedStructuredFileIds() }) });
    $("#reuseCard").classList.add("hidden"); $("#planCard").classList.add("hidden");
    approvedPlan = { understood_question: res.approved_question || question, identifiers: [], domains: [], doc_types: [], projects: [], candidate_files: [] };
    traceItems = [
      { label: "Reused saved answer", detail: `Answer #${res.reused_from} · no answer-generation tokens used` },
      { label: "Loaded saved citations", detail: `${(res.sources || []).length} cited source${(res.sources || []).length === 1 ? "" : "s"}` },
    ];
    $("#answerWrap").classList.remove("hidden");
    $("#answerStatus").textContent = "Saved answer";
    updateAnswerTools();
    renderFinal(res);
    if (res.metrics && Object.keys(res.metrics).length) renderMetrics(res.metrics, true);
    renderFeedback(res.qa_id, true);
  } catch (e) {
    notice(`Could not load the saved answer: ${e.message}`);
  } finally {
    setAskBusy(false);
  }
}

// ---------------- feedback and answer details
function renderFeedback(qaId, reused = false) {
  currentFeedback = { qaId, reused, value: null, note: "" };
  updateAnswerTools();
}

async function saveFeedback(value, note = "") {
  if (!currentFeedback?.qaId) return false;
  currentFeedback.pending = value;
  currentFeedback.error = "";
  updateAnswerTools();
  openAnswerDetail("feedback");
  try {
    const result = await api("/api/feedback", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ qa_id: currentFeedback.qaId, value, note }),
    });
    currentFeedback.value = result.feedback;
    currentFeedback.note = note;
    currentFeedback.pending = null;
    updateAnswerTools();
    openAnswerDetail("feedback");
    return true;
  } catch (e) {
    currentFeedback.pending = null;
    currentFeedback.error = e.message;
    updateAnswerTools();
    openAnswerDetail("feedback");
    return false;
  }
}

$("#feedbackAccept").onclick = () => saveFeedback("like");
$("#feedbackReject").onclick = () => saveFeedback("dislike", currentFeedback?.note || "");
$("#copyAnswerBtn").onclick = async () => {
  const text = $("#answer").innerText.trim();
  if (!text) return;
  try {
    await navigator.clipboard.writeText(text);
    $("#copyAnswerStatus").textContent = "Copied";
  } catch {
    $("#copyAnswerStatus").textContent = "Clipboard unavailable; select and copy the answer text.";
  }
};

$$("[data-answer-detail]").forEach((link) => {
  link.onclick = (e) => {
    e.preventDefault();
    openAnswerDetail(link.dataset.answerDetail);
  };
});

function openAnswerDetail(section, focusSource = null) {
  const titles = { graph: "Metadata graph", trace: "Answer trace", sources: "Sources & citations", metrics: "Answer metrics", feedback: "Answer feedback" };
  const introductions = {
    graph: approvedPlan ? "A compact view of the approved metadata, selected files and cited evidence."
      : "Proposed metadata and candidate files from the plan. Review this graph before approving or rewriting the question.",
    trace: "An activity trace of identifier checks, metadata candidates and retrieved passages. This is not private model reasoning.",
    sources: "Cited passages used to support the answer, plus retrieved passages not cited.",
    metrics: "Quality and delivery measurements for this response.",
    feedback: "Your answer rating and optional review note.",
  };
  let content = "";
  if (section === "graph") content = graphDetail();
  else if (section === "trace") content = traceDetail();
  else if (section === "sources") content = sourcesDetail(focusSource);
  else if (section === "metrics") content = metricsDetail();
  else if (section === "feedback") content = feedbackDetail();
  else return;
  drawer(`<h2>${titles[section]}</h2><div class="answer-detail-intro">${introductions[section]}</div>${content}`);
  activeAnswerDetail = section;
  if (section === "graph" && !approvedPlan) {
    const graphApprove = $("#graphApprove");
    if (graphApprove) graphApprove.onclick = () => { closeDrawer(); approve(); };
    const graphEdit = $("#graphEdit");
    if (graphEdit) graphEdit.onclick = () => {
      closeDrawer();
      $("#editBox").classList.remove("hidden");
      $("#editQ").focus();
    };
  }
  if (section === "trace") {
    $$("[data-trace-file]", $("#drawerBody")).forEach((a) => a.onclick = (e) => {
      e.preventDefault();
      openFile(+a.dataset.traceFile);
    });
  }
  if (section === "graph") {
    $$("[data-graph-file]", $("#drawerBody")).forEach((a) => a.onclick = (e) => {
      e.preventDefault();
      openFile(+a.dataset.graphFile);
    });
    $$("[data-graph-source]", $("#drawerBody")).forEach((a) => a.onclick = (e) => {
      e.preventDefault();
      openAnswerDetail("sources", +a.dataset.graphSource);
    });
  }
  if (section === "sources") {
    $$("[data-chunk]", $("#drawerBody")).forEach((a) => a.onclick = () => openChunk(+a.dataset.chunk));
    $$("[data-fid]", $("#drawerBody")).forEach((a) => a.onclick = () => openFile(+a.dataset.fid));
    if (focusSource != null) {
      const target = $(`#answer-source-${focusSource}`, $("#drawerBody"));
      target?.scrollIntoView({ block: "center" });
      target?.classList.add("flash");
    }
  }
  if (section === "feedback") {
    const saveNote = $("#saveFeedbackNote");
    if (saveNote) saveNote.onclick = () => saveFeedback("dislike", $("#feedbackNote").value.trim());
    const rewrite = $("#rewriteRejected");
    if (rewrite) rewrite.onclick = async () => {
      const note = $("#feedbackNote").value.trim();
      const question = $("#question").value.trim() || originalQ;
      const previous = approvedPlan;
      const saved = currentFeedback.value === "dislike" && currentFeedback.note === note
        ? true : await saveFeedback("dislike", note);
      if (!saved) return;
      originalQ = question;
      $("#question").value = question;
      closeDrawer();
      runPlan(question, previous, note);
    };
    const finish = $("#finishFeedback");
    if (finish) finish.onclick = closeDrawer;
  }
}

function traceDetail() {
  if (!traceItems.length) return '<div class="muted">No trace details are available yet.</div>';
  return `<ol class="trace-list">${traceItems.map((item, i) => `
    <li class="trace-item"><span class="trace-num">${i + 1}</span><div><b>${esc(item.label)}</b><p>${esc(item.detail)}</p>
      ${item.files?.length ? `<div class="trace-files">${item.files.map((file) => `<a href="#" class="link" data-trace-file="${file.file_id}">${esc(file.name)}</a>`).join("")}</div>` : ""}
    </div></li>`).join("")}</ol>`;
}

function graphDetail() {
  const plan = approvedPlan || currentPlan || {};
  const sources = currentAnswer?.sources || [];
  const candidates = approvedPlan ? (approvedPlan.candidate_files || []) : [
    ...(currentPlan?.candidate_files || []),
    ...(currentPlan?.other_candidates || []),
  ].filter((file) => $$("#planCard input[type=checkbox]:checked").some((input) => +input.dataset.fid === Number(file.file_id)));
  const fileNodes = [];
  const seenFiles = new Set();
  for (const source of sources) {
    if (seenFiles.has(source.file_id)) continue;
    seenFiles.add(source.file_id);
    const candidate = candidates.find((file) => Number(file.file_id) === Number(source.file_id)) || {};
    fileNodes.push({ ...candidate, file_id: source.file_id, name: source.name || candidate.name, domain: source.domain || candidate.domain, doc_type: source.doc_type || candidate.doc_type });
  }
  for (const file of candidates) {
    if (seenFiles.has(file.file_id)) continue;
    seenFiles.add(file.file_id);
    fileNodes.push(file);
  }
  const shownFiles = fileNodes.slice(0, 3);
  const shownSources = sources.slice(0, 3);
  const identifiers = plan.identifiers || [];
  const domains = plan.domains || [];
  const docTypes = plan.doc_types || [];
  const projects = plan.projects || [];
  const metadataLines = [
    `Identifiers: ${identifiers.slice(0, 4).join(", ") || "none detected"}`,
    `Domains: ${domains.slice(0, 2).join(", ") || "not specified"}`,
    `Projects: ${projects.slice(0, 2).join(", ") || "not specified"} · Doc types: ${docTypes.slice(0, 2).join(", ") || "not specified"}`,
  ];
  const clip = (value, limit) => {
    const text = String(value || "");
    return text.length > limit ? `${text.slice(0, limit - 1)}…` : text;
  };
  const node = (x, y, w, h, kind, title, lines = []) => `
    <rect class="graph-node ${kind}" x="${x}" y="${y}" width="${w}" height="${h}" rx="9"></rect>
    <text class="graph-label" x="${x + 12}" y="${y + 20}">${esc(clip(title, 34))}</text>
    ${lines.slice(0, 3).map((line, i) => `<text class="graph-sub" x="${x + 12}" y="${y + 38 + i * 14}">${esc(clip(line, 38))}</text>`).join("")}`;
  const edge = (x1, y1, x2, y2) => `<path class="graph-edge" marker-end="url(#graph-arrow)" d="M${x1} ${y1} C${x1} ${(y1 + y2) / 2}, ${x2} ${(y1 + y2) / 2}, ${x2} ${y2}"></path>`;
  const xSlots = [12, 240, 468];
  const fileCenter = new Map(shownFiles.map((f, i) => [f.file_id, xSlots[i] + 100]));
  let svg = `<svg class="graph-svg" viewBox="0 0 680 440" role="img" aria-label="Question to metadata to selected files and cited passages">
    <defs><marker id="graph-arrow" markerWidth="8" markerHeight="8" refX="6" refY="3" orient="auto"><path d="M0,0 L0,6 L7,3 z" fill="#b7c2d7"></path></marker></defs>
    <text class="graph-stage" x="12" y="16">QUESTION</text><text class="graph-stage" x="12" y="105">METADATA</text>
    <text class="graph-stage" x="12" y="220">FILES</text><text class="graph-stage" x="12" y="342">CITED EVIDENCE</text>
    ${edge(340, 82, 340, 112)}`;
  for (const cx of fileCenter.values()) svg += edge(340, 192, cx, 232);
  for (const [i, source] of shownSources.entries()) {
    const cx = fileCenter.get(source.file_id);
    if (cx != null) svg += edge(cx, 308, xSlots[i] + 100, 352);
  }
  svg += node(190, 28, 300, 54, "question", approvedPlan ? "Approved question" : "Question interpretation", [plan.understood_question || originalQ || "Question"]);
  svg += node(90, 112, 500, 80, "metadata", "Metadata used", metadataLines);
  if (shownFiles.length) {
    shownFiles.forEach((file, i) => {
      const lines = [file.domain || "", file.doc_type || "", file.why || ""].filter(Boolean);
      svg += node(xSlots[i], 232, 200, 76, "file", file.name || file.path?.split("/").pop() || `File ${file.file_id}`, lines.length ? lines : ["Approved candidate"]);
    });
  } else {
    svg += node(240, 232, 200, 76, "file", "No selected file", ["Search across the KB"]);
  }
  if (shownSources.length) {
    shownSources.forEach((source, i) => {
      svg += node(xSlots[i], 352, 200, 64, "source", `[${source.n}] ${source.name || "Cited source"}`, [source.locator || "Passage"]);
    });
  } else if (currentAnswer) {
    svg += node(240, 352, 200, 64, "source", "No cited passages", ["See Sources for retrieved items"]);
  } else {
    svg += node(240, 352, 200, 64, "source", "Answer in progress", ["Citations appear when ready"]);
  }
  svg += "</svg>";
  const omittedFiles = Math.max(0, fileNodes.length - shownFiles.length);
  const omittedSources = Math.max(0, sources.length - shownSources.length);
  const fileList = omittedFiles ? `<details class="graph-overflow"><summary>All ${fileNodes.length} linked files</summary><ul>
    ${fileNodes.map((file) => `<li><a href="#" class="link" data-graph-file="${file.file_id}">${esc(file.name || file.path?.split("/").pop() || `File ${file.file_id}`)}</a>
      <span class="muted small">${esc(file.domain || "")}${file.doc_type ? ` · ${esc(file.doc_type)}` : ""}</span></li>`).join("")}</ul></details>` : "";
  const sourceList = omittedSources ? `<details class="graph-overflow"><summary>All ${sources.length} cited passages</summary><ul>
    ${sources.map((source) => `<li><a href="#" class="link" data-graph-source="${source.n}">[${source.n}] ${esc(source.name || "Cited source")}</a>
      <span class="muted small">${esc(source.locator || "")}</span></li>`).join("")}</ul></details>` : "";
  const lineage = currentAnswer?.lineage_graph || plan.lineage_graph || {};
  const lineageNodes = new Map((lineage.nodes || []).map((item) => [String(item.id), item]));
  const lineageEdges = lineage.edges || [];
  const endpointLabel = (id) => {
    const item = lineageNodes.get(String(id));
    return item?.label || String(id || "unknown");
  };
  const endpointKind = (id) => lineageNodes.get(String(id))?.node_kind;
  const edgeList = (items) => items.slice(0, 24).map((item) => {
    const source = lineageNodes.get(String(item.source));
    const target = lineageNodes.get(String(item.target));
    const location = [item.source_file || source?.source_file, item.source_location || source?.source_location].filter(Boolean).join(":");
    return `<li><b>${esc(endpointLabel(item.source))}</b> <span class="muted">${esc(item.relation || "related_to")}</span> <b>${esc(endpointLabel(item.target))}</b>
      ${location ? `<div class="muted small">${esc(location)}</div>` : ""}</li>`;
  }).join("");
  const metadataEdges = lineageEdges.filter((item) =>
    ["requests_metadata", "candidate_file", "tagged_as", "rationale_for"].includes(item.relation)
    || endpointKind(item.target) === "metadata_tag");
  const evidenceEdges = lineageEdges.filter((item) =>
    ["contains", "contains_section", "contains_passage", "contributes_to_query_result", "cites", "retrieved_evidence"].includes(item.relation)
    || ["heading", "evidence"].includes(endpointKind(item.target)));
  const codeLineage = lineage.code_lineage || {};
  const codeEdges = codeLineage.edges || lineageEdges.filter((item) => item.code_lineage);
  const graphifyDetail = lineage.error
    ? `<div class="notice">Graphify lineage could not be built: ${esc(lineage.error)}</div>`
    : `<section class="graphify-lineage"><h3>Graphify metadata and evidence lineage</h3>
      ${metadataEdges.length ? `<h4>Question → metadata → files</h4><ul>${edgeList(metadataEdges)}</ul>` : '<p class="muted small">No metadata-to-file links were emitted for this plan.</p>'}
      ${evidenceEdges.length ? `<h4>File hierarchy → retrieved or cited evidence</h4><ul>${edgeList(evidenceEdges)}</ul>` : '<p class="muted small">Passage lineage appears after retrieval.</p>'}
      <h4>Code lineage · ${esc(codeLineage.status || lineage.status || "not available")}</h4>
      ${codeEdges.length ? `<ul>${edgeList(codeEdges)}</ul>` : '<p class="muted small">No source-linked code edges for the selected files.</p>'}
    </section>`;
  return `<div class="graph-canvas">${svg}</div>
    <div class="muted small">${omittedFiles || omittedSources
      ? `Compact overview: up to 3 files and 3 cited passages are drawn to keep the graph readable. Expand a list below to inspect the rest.`
      : approvedPlan ? "The graph stays limited to the approved plan and cited evidence."
        : "This is a proposal from the current plan; the graph adds cited evidence after the answer."}</div>
    ${fileList}${sourceList}${graphifyDetail}
    ${approvedPlan ? "" : `<div class="plan-actions">${plan.in_scope === false ? "" : `<button id="graphApprove" class="ok">✓ Approve &amp; answer</button>`}<button id="graphEdit">Edit question</button></div>`}`;
}

function sourcesDetail(focusSource = null) {
  const answer = currentAnswer;
  if (!answer) return '<div class="muted">Sources will appear as soon as retrieval completes.</div>';
  const cited = answer.sources || [];
  const consulted = answer.consulted || [];
  const sourceLink = (source) => {
    if (source.source_kind !== "structured_sql") return `<a class="link" data-chunk="${source.chunk_id}">${esc(source.name)}</a>`;
    const files = source.source_files || [];
    return `<span>Structured SQL result${files.length ? " from " : ""}</span>${files.map((file) =>
      `<a class="link" data-fid="${file.id}">${esc(file.name || file.path)}</a>`
    ).join(", ")}`;
  };
  const citedHtml = cited.map((source) => `
    <section class="detail-source" id="answer-source-${source.n}">
      <div><span class="src n">[${source.n}]</span>${sourceLink(source)}</div>
      <div class="muted small" style="margin-left:22px">${esc(source.path)} · ${esc(source.locator)} · ${esc(source.doc_type)} · ${esc(source.origin)}</div>
      ${(source.cited || []).map((quote) => `<div class="quote">“${esc(quote)}”</div>`).join("")}
      ${source.source_kind === "structured_sql" ? `<details style="margin:6px 0 0 22px"><summary>Generated SQL</summary><pre><code>${esc(source.sql || "")}</code></pre></details>` : ""}
    </section>`).join("");
  const consultedHtml = consulted.length ? `<details class="detail-source"><summary>Retrieved but not cited (${consulted.length})</summary>
    ${consulted.map((source) => `<div class="detail-source">${sourceLink(source)}
      <div class="muted small">${esc(source.locator)}</div></div>`).join("")}</details>` : "";
  return citedHtml || consultedHtml
    ? `${citedHtml}${consultedHtml}`
    : '<div class="muted">No passages were cited for this answer.</div>';
}

function feedbackDetail() {
  if (!currentFeedback?.qaId) return '<div class="muted">Feedback is available after an answer has been saved.</div>';
  const value = currentFeedback.value;
  const statusClass = value === "like" ? "accepted" : value === "dislike" ? "rejected" : "";
  const status = currentFeedback.pending ? `Saving your ${currentFeedback.pending === "like" ? "acceptance" : "rejection"}…`
    : value === "like" ? "You accepted this answer."
    : value === "dislike" ? "You rejected this answer."
      : "No rating has been recorded yet.";
  return `<div class="feedback-detail-status ${statusClass}">${status}</div>
    ${currentFeedback.error ? `<div class="notice">Could not save feedback: ${esc(currentFeedback.error)}</div>` : ""}
    ${currentFeedback.reused && value === "dislike" ? '<div class="notice">Rejecting a reused answer also marks its original answer for review.</div>' : ""}
    ${value === "dislike" ? `<label for="feedbackNote" class="small">Optional note for review or rewrite guidance</label>
      <textarea id="feedbackNote" class="feedback-note" placeholder="What should be corrected?">${esc(currentFeedback.note || "")}</textarea>
      <button id="saveFeedbackNote" class="primary">Save note</button>
      <div class="plan-actions"><button id="rewriteRejected" class="primary">Rewrite answer</button><button id="finishFeedback">Finish</button></div>
      <div class="muted small">Rewrite creates a new plan using this note; approve it before generating another answer. Finish keeps the answer rejected.</div>` : ""}
    <div class="muted small">You can change this rating with the accept or reject icon beside the answer.</div>`;
}

// ---------------- metrics
function pct(v) { return v == null ? "–" : Math.round(v * 100) + "%"; }
function metricCard(label, v, help, scale = 1, reason = "") {
  const x = v == null ? null : v / scale; const cls = x == null ? "" : x >= 0.75 ? "" : x >= 0.5 ? "mid" : "low";
  const width = x == null ? 0 : Math.round(Math.max(0, Math.min(1, x)) * 100);
  return `<div class="metric"><div class="l">${esc(label)}</div><div class="v">${scale === 1 ? pct(v) : (v ?? "–") + "/" + scale}</div>
    ${x != null ? `<div class="bar"><i class="${cls}" style="width:${width}%"></i></div>` : ""}<div class="h">${esc(help)}</div>
    ${reason ? `<div class="h"><b>Reason:</b> ${esc(reason)}</div>` : ""}</div>`;
}
function metricsDetail() {
  const m = currentMetrics;
  if (!m) return '<div class="muted">Metrics will be available when answer generation finishes.</div>';
  const d = m.delivery || {}; const j = m.judge; const reasons = m.reasons || {};
  const rl = d.rate_limit || {};
  return `
    ${currentFeedback?.reused ? '<div class="notice">Metrics from when this answer was first generated.</div>' : ""}
    <div class="pane-title">Quality (computed from citations and the plan)</div>
    <div class="muted small">These local values are heuristic signals, not measured accuracy.</div>
    <div class="mgrid">
      ${metricCard("Grounding", m.grounding, "Share of substantial answer text linked to a citation.", 1, reasons.grounding)}
      ${metricCard("Context precision", m.context_precision, `Cited passages ÷ passages given to the answer model (${m.sources_cited ?? 0} of ${m.passages_provided ?? 0}). Higher means less unused context.`, 1, reasons.context_precision)}
      ${metricCard("Context recall", m.context_recall, `Key identifiers/quoted phrases, or question terms, found in cited evidence (${m.recall_basis || ""}). This is a coverage proxy.`, 1, reasons.context_recall)}
      ${metricCard("Answer relevancy", m.answer_relevancy, "Share of meaningful question terms found in the answer; a lexical proxy.", 1, reasons.answer_relevancy)}
      ${metricCard("Completeness (plan)", m.completeness_proxy, `${m.outline_covered ?? 0} of ${m.outline_points ?? 0} planned points covered by term matching; a proxy.`, 1, reasons.completeness_proxy)}
      <div class="metric"><div class="l">Citations</div><div class="v">${m.citations ?? "–"}</div><div class="h">${m.files_cited ?? 0} files · ${m.authoritative_sources ?? 0} regulator/authoritative sources</div></div>
    </div>
    <div class="pane-title" style="margin-top:14px">Judge ${j ? `<span class="muted small">(${esc(j.model)}, $${j.cost_usd})</span>` : ""}</div>
    ${j ? `<div class="mgrid">${metricCard("Completeness", j.completeness, "judge score", 5, j.reasons?.completeness)}${metricCard("Relevancy", j.relevancy, "judge score", 5, j.reasons?.relevancy)}${metricCard("Groundedness", j.groundedness, "judge score", 5, j.reasons?.groundedness)}</div>
      <div class="muted small" style="margin-top:6px">Separate model review: 1 = poor, 5 = strong. ${esc(j.note)}</div>
      ${j.missing_points?.length ? `<div class="small"><b>Missing:</b> ${j.missing_points.map(esc).join("; ")}</div>` : ""}
      ${j.unsupported_claims?.length ? `<div class="small"><b>Unsupported:</b> ${j.unsupported_claims.map(esc).join("; ")}</div>` : ""}`
      : `<div class="muted small">${m.judge_error ? esc(m.judge_error) : currentFeedback?.reused ? "not available" : "Judging… (runs after the answer)"}</div>`}
    <div class="pane-title" style="margin-top:14px">Delivery</div>
    <div class="mgrid">
      <div class="metric"><div class="l">Streaming</div><div class="v">${d.time_to_first_answer_token_ms != null ? (d.time_to_first_answer_token_ms / 1000).toFixed(1) + "s" : "–"}</div><div class="h">time to first answer token · retrieval ${d.retrieval_ms ?? "–"} ms</div></div>
      <div class="metric"><div class="l">Total time</div><div class="v">${d.total_ms != null ? (d.total_ms / 1000).toFixed(1) + "s" : "–"}</div><div class="h">retrieval ${d.retrieval_ms ?? "–"} ms · ${d.output_tokens_per_s ?? "–"} tok/s</div></div>
      <div class="metric"><div class="l">Tokens</div><div class="v">${d.input_tokens ?? "–"} / ${d.output_tokens ?? "–"}</div><div class="h">in / out · cache read ${d.cache_read_tokens ?? 0} · $${d.cost_usd ?? "–"}</div></div>
      <div class="metric"><div class="l">Rate limit headroom</div><div class="v small">${rl["tokens-remaining"] ?? rl["input-tokens-remaining"] ?? "–"}</div><div class="h">tokens remaining · requests ${rl["requests-remaining"] ?? "–"} · ${esc(d.retries || "")}</div></div>
      <div class="metric"><div class="l">Completion</div><div class="v small">${esc(d.stop_reason || "–")}</div><div class="h">${d.truncated ? "hit max tokens (truncated)" : "complete"} · ${esc(d.model || "")}</div></div>
    </div>`;
}

function renderMetrics(metrics, reused = false) {
  currentMetrics = metrics;
  if (currentFeedback) currentFeedback.reused = reused || currentFeedback.reused;
  if (activeAnswerDetail === "metrics") openAnswerDetail("metrics");
  if (currentAnswer) updateAnswerDetailLinks();
}

async function runAnswer(plan) {
  setAskBusy(true);
  const wrap = $("#answerWrap"); wrap.classList.remove("hidden");
  $("#answerDetailLinks").classList.add("hidden");
  const ans = $("#answer");
  ans.innerHTML = '<span class="muted">Retrieving relevant passages…</span>';
  $("#answerStatus").textContent = "Retrieving sources…";
  updateAnswerTools();
  let streamed = "";
  try {
    await sseFetch("/api/answer", { plan, question: originalQ, structured_file_ids: plan.structured_file_ids || [] }, {
      step: addStep,
      text: (t) => {
        if (!streamed) $("#answerStatus").textContent = "Streaming response…";
        streamed += t;
        ans.innerHTML = md(streamed);
      },
      final: (r) => {
        renderFinal(r);
        $("#answerStatus").textContent = r.degraded ? "Source fallback"
          : r.incomplete || r.truncated ? "Incomplete"
            : r.cache_hit ? "Complete · cached" : "Complete";
        if (r.qa_id) renderFeedback(r.qa_id);
      },
      metrics: (m) => renderMetrics(m),
      notice: notice,
      error: (e) => { $("#answerStatus").textContent = "Could not answer"; ans.innerHTML = `<div class="notice">${esc(e)}</div>`; },
    });
    if (!currentAnswer && !streamed) $("#answerStatus").textContent = "Answer unavailable";
    wrap.scrollIntoView({ behavior: "smooth", block: "start" });
  } finally {
    setAskBusy(false);
  }
}

function renderFinal(r) {
  currentAnswer = r;
  let text = "";
  for (const s of r.segments) text += s.text + (s.cites.length ? `\u0001${s.cites.join(",")}\u0002` : "");
  let html = md(text).replace(/\u0001([\d,]+)\u0002/g, (_, ns) => ns.split(",").map((n) => `<sup class="cite"><a data-src="${n}">[${n}]</a></sup>`).join(""));
  const incomplete = Boolean(r.incomplete || r.truncated);
  if (incomplete) html += `<div class="notice">The answer remained incomplete after continuation attempts. Narrow or split the question before relying on it; copy and feedback are disabled.</div>`;
  $("#answer").innerHTML = html;
  $("#copyAnswerBtn").classList.toggle("hidden", incomplete);
  $("#copyAnswerBtn").disabled = incomplete;
  $$("#answer [data-src]").forEach((a) => a.onclick = () => openAnswerDetail("sources", +a.dataset.src));
  $("#showPlanGraph")?.classList.add("hidden");
  addStep({ label: "Answer ready", detail: `${(r.sources || []).length} cited source${(r.sources || []).length === 1 ? "" : "s"} · ${(r.consulted || []).length} additional retrieved passage${(r.consulted || []).length === 1 ? "" : "s"}` });
  updateAnswerTools();
  updateAnswerDetailLinks();
}

function updateAnswerDetailLinks() {
  $("#answerDetailLinks").classList.toggle("hidden", !currentAnswer);
}

// ---------------------------------------------------------------- SEARCH
let filtersLoaded = false;
$("#sgo").onclick = () => doSearch();
$("#sq").addEventListener("keydown", (e) => { if (e.key === "Enter") doSearch(); });
async function loadSearchFilters() {
  if (filtersLoaded) return; filtersLoaded = true;
  const f = await api("/api/facets?relevance=Y");
  const sel = (key, label, vals) => `<select data-f="${key}"><option value="">${label}</option>${vals.filter((v) => v.value).map((v) => `<option>${esc(v.value)}</option>`).join("")}</select>`;
  $("#sfilters").innerHTML = sel("domain", "Any domain", DOMAINS.map((d) => ({ value: d }))) + sel("doc_type", "Any doc type", f.doc_type) +
    sel("project", "Any project", f.project) + sel("origin", "Any origin", f.origin) +
    `<label class="small muted"><input type="checkbox" data-f="include_review"> include Review files</label>`;
  $$("#sfilters select, #sfilters input").forEach((x) => x.onchange = () => doSearch());
}
function sparams() {
  const p = new URLSearchParams({ q: $("#sq").value.trim() });
  $$("#sfilters [data-f]").forEach((x) => { if (x.type === "checkbox") { if (x.checked) p.set(x.dataset.f, "true"); } else if (x.value) p.set(x.dataset.f, x.value); });
  return p;
}
async function doSearch() {
  const q = $("#sq").value.trim(); const out = $("#sresults");
  if (!q) { out.innerHTML = ""; return; }
  out.innerHTML = '<div class="muted">Searching…</div>';
  const p = sparams();
  const r = await api("/api/search?" + p + "&limit=30");
  out.innerHTML = (r.identifiers.length ? `<div class="muted small" style="margin-bottom:6px">Exact identifiers detected: ${r.identifiers.map(esc).join(", ")}</div>` : "") +
    (r.items.map((h) => `<div class="hit"><div class="t"><a class="link" data-chunk="${h.chunk_id}">${esc(h.name)}</a> <span class="chip">${esc(h.doc_type)}</span> <span class="chip dom">${esc(h.primary_domain)}</span></div>
      <div class="p">${esc(h.path)} · ${esc(h.locator)} · score ${h.score}</div>
      <div class="s">${esc(h.snip).replace(/\[\[/g, "<mark>").replace(/\]\]/g, "</mark>")}</div></div>`).join("") || '<div class="muted">No matching passages.</div>');
  $$("[data-chunk]", out).forEach((a) => a.onclick = () => openChunk(+a.dataset.chunk));
}
function ageLabel(value) {
  const date = value ? new Date(typeof value === "number" ? value * 1000 : value) : null;
  if (!date || Number.isNaN(date.getTime())) return "unknown";
  const days = Math.max(0, Math.floor((Date.now() - date.getTime()) / 86400000));
  if (days < 1) return "today";
  if (days < 30) return `${days}d ago`;
  if (days < 365) return `${Math.floor(days / 30)}mo ago`;
  return `${Math.floor(days / 365)}y ${Math.floor((days % 365) / 30)}mo ago`;
}
function fileRow(f) {
  const t = f.tags || {};
  const modified = f.source_mtime ?? f.mtime;
  const indexed = f.source_first_seen ?? f.first_seen;
  return `<div class="frow" data-fid="${f.id}"><div class="rel ${esc(f.kb_relevant)}">${esc(f.kb_relevant || "-")}</div>
    <div><b>${esc(f.name)}</b> <span class="chip">${esc(f.doc_type || "")}</span> <span class="chip dom">${esc(f.primary_domain || "")}</span>
    ${(t.secondary_domain || []).map((d) => `<span class="chip dom">+${esc(d)}</span>`).join(" ")}
    <div class="muted small">${esc(f.path)}</div>
    <div class="muted small">Modified ${esc(ageLabel(modified))} · In KB ${esc(ageLabel(indexed))} · ${esc(fmtBytes(f.size || 0))}</div>
    <div class="small">${esc((f.summary || f.reason || "").slice(0, 220))}</div>
    <div class="chips" style="margin-top:3px">${(t.identifier || []).slice(0, 8).map((x) => `<span class="chip id">${esc(x)}</span>`).join("")}${(t.topic || []).slice(0, 5).map((x) => `<span class="chip">${esc(x)}</span>`).join("")}</div></div></div>`;
}

// ---------------------------------------------------------------- BROWSE
let bfilters = {};
$("#clearFacets").onclick = (e) => { e.preventDefault(); bfilters = {}; $("#bquery").value = ""; loadBrowse(); };
const browseFilterNames = {
  q: "Text", folder: "Folder", relevance: "Relevance", domain: "Domain", doc_type: "Doc type",
  project: "Project", origin: "Origin", ext: "File type", tag: "Tag", identifier: "Identifier",
  modified_older_than_days: "Source age", modified_within_days: "Modified within",
  indexed_older_than_days: "Time in KB", min_size_bytes: "Minimum size",
};
function updateBrowseAgeControls() {
  $("#bModifiedAge").value = bfilters.modified_older_than_days || "";
  $("#bIndexedAge").value = bfilters.indexed_older_than_days || "";
  $("#bMinSize").value = bfilters.min_size_bytes || "";
}
function setBrowseFilter(key, value) {
  if (value) bfilters[key] = value;
  else delete bfilters[key];
  loadBrowse();
}
$("#bModifiedAge").onchange = () => setBrowseFilter("modified_older_than_days", $("#bModifiedAge").value);
$("#bIndexedAge").onchange = () => setBrowseFilter("indexed_older_than_days", $("#bIndexedAge").value);
$("#bMinSize").onchange = () => setBrowseFilter("min_size_bytes", $("#bMinSize").value);
$("#bquick").onclick = (event) => {
  const preset = event.target.closest("[data-bquick]")?.dataset.bquick;
  const values = {
    "old-source": ["modified_older_than_days", "365"],
    "old-indexed": ["indexed_older_than_days", "365"],
    "recent-source": ["modified_within_days", "30"],
    review: ["relevance", "Review"],
    large: ["min_size_bytes", "52428800"],
  };
  if (!preset || !values[preset]) return;
  const [key, value] = values[preset];
  setBrowseFilter(key, bfilters[key] === value ? "" : value);
};
function applyBrowseQuery() {
  const q = $("#bquery").value.trim();
  if (q) bfilters.q = q; else delete bfilters.q;
  loadBrowse();
}
$("#bsearch").onclick = applyBrowseQuery;
$("#bquery").addEventListener("keydown", (e) => {
  if (e.key === "Enter") { clearTimeout(window._bqt); applyBrowseQuery(); }
});
$("#bquery").addEventListener("input", () => {
  clearTimeout(window._bqt);
  window._bqt = setTimeout(applyBrowseQuery, 250);
});
async function loadBrowse() {
  $("#bquery").value = bfilters.q || "";
  updateBrowseAgeControls();
  const qs = new URLSearchParams(bfilters);
  const [tree, facets, files] = await Promise.all([api("/api/tree"), api("/api/facets?" + qs), api("/api/files?" + qs + "&limit=300")]);
  const node = (n) => `<div class="tnode"><span class="lbl ${bfilters.folder === n.path && n.path ? "sel" : ""}" data-folder="${esc(n.path)}">${n.path ? "📁 " + esc(n.name) : "All files"} <span class="muted small">${n.kb}/${n.files}</span></span>
    ${n.children.length ? `<div class="kids">${n.children.map(node).join("")}</div>` : ""}</div>`;
  $("#tree").innerHTML = node(tree);
  $$("#tree [data-folder]").forEach((l) => l.onclick = () => { if (l.dataset.folder) bfilters.folder = l.dataset.folder; else delete bfilters.folder; loadBrowse(); });
  const groups = [["kb_relevant", "KB relevant", "relevance"], ["primary_domain", "Primary domain", "domain"], ["secondary_domain", "Secondary domain", "domain"],
    ["doc_type", "Doc type", "doc_type"], ["project", "Project", "project"], ["origin", "Origin", "origin"], ["topic", "Topics", "tag:topic"],
    ["regulation", "Regulations", "tag:regulation"], ["system", "Systems", "tag:system"], ["identifier", "Identifiers", "identifier"], ["ext", "File type", "ext"]];
  $("#facets").innerHTML = groups.map(([k, label, fk]) => {
    const items = (facets[k] || []).filter((v) => v.value);
    if (!items.length) return "";
    return `<div class="fgroup"><div class="fh">${label}</div>${items.slice(0, 15).map((v) => `<div class="fitem" data-fk="${fk}" data-fv="${esc(v.value)}"><span>${esc(v.value)}</span><span class="c">${v.count}</span></div>`).join("")}</div>`;
  }).join("");
  $$("#facets .fitem").forEach((el) => el.onclick = () => {
    const fk = el.dataset.fk, v = el.dataset.fv;
    if (fk.startsWith("tag:")) bfilters.tag = fk.slice(4) + ":" + v; else bfilters[fk] = v; loadBrowse();
  });
  const labels = (key, value) => ({
    modified_older_than_days: `Source not modified for ${value}+ days`,
    modified_within_days: `Modified in last ${value} days`,
    indexed_older_than_days: `In KB for ${value}+ days`,
    min_size_bytes: `At least ${fmtBytes(+value)}`,
  }[key] || `${browseFilterNames[key] || key}: ${value}`);
  $("#activeFilters").innerHTML = Object.entries(bfilters).map(([k, v]) => `<span class="chip click on" data-k="${k}">${esc(labels(k, v))} ✕</span>`).join("") +
    `<span class="muted small" style="margin-left:6px">${files.total} files</span>`;
  $$("#activeFilters [data-k]").forEach((c) => c.onclick = () => { delete bfilters[c.dataset.k]; loadBrowse(); });
  $("#blist").innerHTML = files.items.length
    ? `<div class="muted small" style="margin-bottom:6px">Showing ${files.items.length} of ${files.total} files${files.total > files.items.length ? " · refine the filter to narrow results" : ""}</div>` + files.items.map(fileRow).join("")
    : '<div class="muted small">No files match the current search and filters.</div>';
  $$("#blist [data-fid]").forEach((a) => a.onclick = () => openFile(+a.dataset.fid));
}

// ---------------------------------------------------------------- INDEX (metadata review space)
let isub = "overview";
$$("#isub button").forEach((b) => b.onclick = () => { isub = b.dataset.sub; loadIndex(); });
async function loadIndex() {
  $$("#isub button").forEach((b) => b.classList.toggle("active", b.dataset.sub === isub));
  $$(".isub").forEach((d) => d.classList.toggle("hidden", d.id !== "isub-" + isub));
  ({ overview: idxOverview, files: loadRegister, quality: idxQuality, identifiers: idxIdentifiers, links: idxLinks, taxonomy: idxTaxonomy, memory: idxMemory })[isub]();
}
const stat = (v, l) => `<div class="stat"><div class="v">${v ?? 0}</div><div class="l">${l}</div></div>`;
const table = (cols, rows, rowAttr = () => "") => `<table class="grid"><tr>${cols.map((c) => `<th>${c[1]}</th>`).join("")}</tr>${rows.map((r) => `<tr ${rowAttr(r)}>${cols.map((c) => `<td>${c[2] ? c[2](r) : esc(r[c[0]] ?? "")}</td>`).join("")}</tr>`).join("")}</table>`;
async function idxOverview() {
  const o = await api("/api/index/overview"); const f = o.files;
  $("#isub-overview").innerHTML = `<div class="cards">${stat(f.files, "files inventoried")}${stat(f.y, "KB files (Y)")}${stat(f.n, "excluded (N)")}${stat(f.review, "to review")}
      ${stat(f.sections, "sections (hierarchy nodes)")}${stat(o.indexed_chunks, "indexed chunks")}${stat(f.dup_chunks, "duplicate chunks removed")}${stat(o.lexicon, "learnt identifier codes")}</div>
    <div class="grid2"><div class="card"><div class="pane-title">How files were read</div>${table([["extractor", "Extractor"], ["files", "Files"], ["chunks", "Chunks"]], o.by_extractor)}
      <div class="pane-title" style="margin-top:12px">Who tagged them</div>${table([["tagger", "Tagger"], ["files", "Files"]], o.by_tagger)}</div>
    <div class="card"><div class="pane-title">Quality checks</div>${o.quality.length ? table([["count", "Files"], ["flag", "Check", (r) => `<span class="chip flag">${esc(r.flag)}</span>`], ["help", "Meaning"]], o.quality, (r) => `class="click" data-flag="${r.flag}"`) : '<span class="muted small">No flags</span>'}
      <div class="pane-title" style="margin-top:12px">Links between files</div>${table([["rel", "Link type"], ["n", "Count"]], o.relations)}</div></div>`;
  $$("#isub-overview [data-flag]").forEach((r) => r.onclick = () => showFlag(r.dataset.flag));
}
async function idxQuality() {
  const o = await api("/api/index/overview");
  $("#isub-quality").innerHTML = `<div class="card"><div class="muted small" style="margin-bottom:8px">Each check marks files where metadata may be wrong or incomplete. Click a check to list the files, open a file to see why, and use the reviewer override to fix it.</div>
    ${o.quality.length ? table([["count", "Files"], ["flag", "Check", (r) => `<span class="chip flag">${esc(r.flag)}</span>`], ["help", "Meaning"]], o.quality, (r) => `class="click" data-flag="${r.flag}"`) : "No flags."}</div>`;
  $$("#isub-quality [data-flag]").forEach((r) => r.onclick = () => showFlag(r.dataset.flag));
}
async function idxIdentifiers() {
  const run = async () => {
    const list = await api("/api/index/identifiers?q=" + encodeURIComponent($("#idq").value));
    $("#idtable").outerHTML = `<table id="idtable" class="grid">${table([["identifier", "Identifier", (r) => `<span class="chip id">${esc(r.identifier)}</span>`], ["id_type", "Type"], ["files", "Files"], ["named_files", "Files named after it"], ["hits", "Mentions"]], list, (r) => `class="click" data-ident="${esc(r.identifier)}"`).replace(/^<table class="grid">|<\/table>$/g, "")}</table>`;
    $$("#idtable [data-ident]").forEach((r) => r.onclick = async () => {
      const fl = await api("/api/index/identifier/" + encodeURIComponent(r.dataset.ident));
      drawer(`<h2>Identifier ${esc(r.dataset.ident)}</h2><div class="muted small">${fl.length} files</div>` + fl.map((f) => `<div class="frow" data-fid="${f.id}"><div class="rel ${esc(f.kb_relevant)}">${esc(f.kb_relevant)}</div><div><b>${esc(f.path)}</b><div class="small muted">${esc(f.doc_type)} · ${f.hits} mentions${f.in_name ? " · in file name" : ""}</div></div></div>`).join(""));
      $$("#drawerBody [data-fid]").forEach((a) => a.onclick = () => openFile(+a.dataset.fid));
    });
  };
  $("#idq").oninput = () => { clearTimeout(window._idt); window._idt = setTimeout(run, 250); };
  run();
}
async function idxLinks() {
  const list = await api("/api/index/links");
  const names = { duplicate_of: "Exact duplicates (only the original is used)", supersedes: "Newer version supersedes older", same_content_as: "Same table in two files (indexed once)", about_same_identifier: "Files about the same report" };
  const groups = {}; list.forEach((r) => (groups[r.rel] = groups[r.rel] || []).push(r));
  $("#isub-links").innerHTML = Object.entries(groups).map(([rel, rs]) => `<details class="card" ${rel !== "about_same_identifier" ? "open" : ""}><summary><b>${esc(names[rel] || rel)}</b> <span class="muted">(${rs.length})</span></summary>
    ${table([["src_path", "File", (r) => `<a class="link" data-fid="${r.src}">${esc(r.src_path)}</a>`], ["rel", "→"], ["dst_path", "File", (r) => `<a class="link" data-fid="${r.dst}">${esc(r.dst_path)}</a>`], ["detail", "Detail"]], rs)}</details>`).join("");
  $$("#isub-links [data-fid]").forEach((a) => a.onclick = () => openFile(+a.dataset.fid));
}
async function idxTaxonomy() {
  const t = await api("/api/index/taxonomy");
  $("#isub-taxonomy").innerHTML = `<div class="grid2"><div class="card"><div class="pane-title">Domains <span class="muted small">config/taxonomy.yaml</span></div>
      ${table([["domain", "Domain"], ["primary", "Primary"], ["secondary", "Secondary"], ["description", "Belongs here"]], t.domains)}
      <div class="pane-title" style="margin-top:12px">Origins</div>${table([["k", "Origin"], ["v", "Meaning"]], Object.entries(t.origins).map(([k, v]) => ({ k, v })))}</div>
    <div class="card"><div class="pane-title">Doc types</div>${table([["doc_type", "Doc type"], ["files", "Files"]], t.doc_types)}
      <div class="pane-title" style="margin-top:12px">Topics in use</div><div class="chips">${t.topics.map((x) => `<span class="chip ${x.controlled ? "dom" : ""}" title="${x.controlled ? "controlled topic" : "new topic from the tagger"}">${esc(x.value)} · ${x.files}</span>`).join("")}</div>
      <div class="muted small" style="margin-top:6px">Blue = controlled topic list; grey = new topics suggested by the tagger (candidates to add to taxonomy.yaml).</div></div></div>`;
}
async function idxMemory() {
  const items = await api("/api/qa");
  const fb = (v) => v === "like" ? "👍" : v === "dislike" ? "👎" : "–";
  $("#isub-memory").innerHTML = `<div class="card"><div class="muted small" style="margin-bottom:8px">Every answer is kept. 👍 answers are reused for the same question (matched on meaning + identifiers); 👎 answers are never reused and wait here for review.</div>
    ${table([["id", "#"], ["ts", "When"], ["question", "Question", (r) => esc(r.question || r.approved_question)], ["feedback", "Feedback", (r) => fb(r.feedback) + (r.feedback_note ? ` <span class="muted small">${esc(r.feedback_note)}</span>` : "")],
      ["reused_from", "Reused from"], ["grounding", "Grounding", (r) => pct(r.metrics.grounding)], ["judge", "Judge C/R/G", (r) => r.judge ? `${r.judge.completeness}/${r.judge.relevancy}/${r.judge.groundedness}` : "–"],
      ["tokens", "Tokens in/out", (r) => `${r.tokens_in ?? 0}/${r.tokens_out ?? 0}`], ["cost_usd", "Cost", (r) => "$" + (r.cost_usd ?? 0).toFixed(4)],
      ["act", "Review", (r) => `<button data-fb="like" data-q="${r.id}">👍</button> <button data-fb="dislike" data-q="${r.id}">👎</button> <button data-fb="" data-q="${r.id}">clear</button>`]], items, (r) => `data-qa="${r.id}" class="click"`)}</div>`;
  $$("#isub-memory [data-fb]").forEach((b) => b.onclick = async (e) => { e.stopPropagation(); await api("/api/feedback", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ qa_id: +b.dataset.q, value: b.dataset.fb, note: "set by reviewer" }) }); idxMemory(); });
  $$("#isub-memory tr[data-qa]").forEach((tr) => tr.onclick = async () => {
    const r = await api("/api/qa/" + tr.dataset.qa); const a = r.answer_json || { segments: [], sources: [] };
    let text = ""; for (const s of a.segments) text += s.text + (s.cites.length ? " [" + s.cites.join(",") + "]" : "");
    drawer(`<h2>Answer #${r.id}</h2><div class="muted small">${esc(r.ts)} · ${fb(r.feedback)} ${esc(r.feedback_note || "")}</div><p><b>Q:</b> ${esc(r.question)}</p><p><b>Approved:</b> ${esc(r.approved_question)}</p><div class="md">${md(text)}</div>
      <div class="pane-title">Sources</div>${(a.sources || []).map((s) => `<div class="small">[${s.n}] ${esc(s.path)} · ${esc(s.locator)}</div>`).join("")}`);
  });
}

// ---- files & metadata (register)
let reg = null, rsort = { col: "path", dir: 1 };
async function loadRegister() {
  reg = await api("/api/register");
  const flags = new Set(); reg.rows.forEach((r) => JSON.parse(r.quality_flags || "[]").forEach((f) => flags.add(f)));
  $("#rflag").innerHTML = `<option value="">Any check</option>` + [...flags].sort().map((f) => `<option>${f}</option>`).join("");
  renderRegister();
}
["rfilter", "rrel", "rflag"].forEach((id) => $("#" + id).addEventListener("input", () => renderRegister()));
function renderRegister() {
  if (!reg) return;
  const cols = ["id", "path", "kb_relevant", "primary_domain", "secondary_domains", "doc_type", "project", "origin", "identifiers", "topics", "confidence", "quality_flags", "relevance_source", "tagger", "n_chunks", "n_dup_chunks", "reason"];
  const q = $("#rfilter").value.toLowerCase(), rel = $("#rrel").value, fl = $("#rflag").value;
  let rows = reg.rows.filter((r) => (!rel || r.kb_relevant === rel) && (!fl || (r.quality_flags || "").includes(`"${fl}"`)) && (!q || cols.some((c) => String(r[c] ?? "").toLowerCase().includes(q))));
  rows.sort((a, b) => (String(a[rsort.col] ?? "") > String(b[rsort.col] ?? "") ? 1 : -1) * rsort.dir);
  $("#rcount").textContent = `${rows.length} of ${reg.rows.length} files`;
  $("#rtable").innerHTML = `<tr>${cols.map((c) => `<th data-c="${c}">${c}${rsort.col === c ? (rsort.dir > 0 ? " ▲" : " ▼") : ""}</th>`).join("")}</tr>` +
    rows.map((r) => `<tr data-fid="${r.id}">${cols.map((c) => {
      let v = r[c] ?? ""; if (c === "quality_flags") v = JSON.parse(v || "[]").join(", "); if (c === "confidence" && v !== "") v = (+v).toFixed(2);
      return `<td title="${esc(v)}">${c === "kb_relevant" ? `<span class="rel ${esc(v)}" style="padding:1px 6px">${esc(v)}</span>` : esc(v)}</td>`;
    }).join("")}</tr>`).join("");
  $$("#rtable th").forEach((th) => th.onclick = () => { rsort = { col: th.dataset.c, dir: rsort.col === th.dataset.c ? -rsort.dir : 1 }; renderRegister(); });
  $$("#rtable tr[data-fid]").forEach((tr) => tr.onclick = () => openFile(+tr.dataset.fid));
}

// ---------------------------------------------------------------- USAGE
let usageOffset = 0;
async function loadUsage() {
  const limit = 50;
  const u = await api(`/api/usage?question_limit=${limit}&question_offset=${usageOffset}`);
  const t = u.totals || {}, q = u.qa || {};
  const legacyUsageApi = !u.question_usage || !Array.isArray(u.question_usage.items);
  const history = legacyUsageApi ? { items: [], total: 0, limit, offset: usageOffset } : u.question_usage;
  const money = (v) => "$" + (+v || 0).toFixed(4);
  const kpi = (label, value, note) => `<div class="usage-kpi"><div class="usage-kpi-label">${esc(label)}</div><div class="usage-kpi-value">${esc(value)}</div><div class="usage-kpi-note">${esc(note)}</div></div>`;
  const stageSummary = (stages) => Object.entries(stages || {}).map(([name, usage]) =>
    `${name}: ${(usage.input_tokens || 0).toLocaleString()} in / ${(usage.output_tokens || 0).toLocaleString()} out · cache ${usage.cache_read_tokens || 0}/${usage.cache_write_tokens || 0} read/write · ${money(usage.cost_usd)}`).join(" · ");
  const questionRows = legacyUsageApi ? "" : history.items.map((item) => {
    const usage = item.usage || {}, totals = usage.totals || {};
    const reused = item.reused_from ? ` · reused answer #${item.reused_from}` : "";
    return `<tr><td><b>${esc(item.approved_question || item.question || "(question unavailable)")}</b>
        <div class="muted small">${esc(item.ts || "")}${reused}</div>
        <div class="muted small">${esc(stageSummary(usage.stages) || "No model calls recorded")}</div></td>
      <td>${(totals.input_tokens ?? item.tokens_in ?? 0).toLocaleString()}</td>
      <td>${(totals.output_tokens ?? item.tokens_out ?? 0).toLocaleString()}</td>
      <td>${(totals.cache_read_tokens || 0).toLocaleString()} / ${(totals.cache_write_tokens || 0).toLocaleString()}</td>
      <td>${money(totals.cost_usd ?? item.cost_usd)}</td></tr>`;
  }).join("");
  const pageStart = history.total ? history.offset + 1 : 0;
  const pageEnd = Math.min(history.offset + history.items.length, history.total);
  $("#usageBody").innerHTML = `
    <div class="usage-heading"><div><h2>Usage</h2><p>Token consumption and cost by question and model call.</p></div></div>
    ${legacyUsageApi ? '<div class="notice">The running server is serving an older Usage API. Overall model-call totals are shown; restart the server and hard-refresh to restore per-question history.</div>' : ""}
    <div class="usage-kpis">
      ${kpi("Total spend", money(t.cost_usd), `${t.calls || 0} model calls, including scans`)}
      ${kpi("Input tokens", (t.input_tokens || 0).toLocaleString(), `${(t.cache_read || 0).toLocaleString()} cache read · ${(t.cache_write || 0).toLocaleString()} cache write`)}
      ${kpi("Output tokens", (t.output_tokens || 0).toLocaleString(), "Across all recorded model calls")}
      ${kpi("Fresh question cost", legacyUsageApi ? "Unavailable" : money(q.avg_fresh_question_cost),
        legacyUsageApi ? "Restart the server to load question-level totals" : `${q.questions || 0} questions recorded`)}
    </div>
    <section class="card">
      <div class="pane-title">Per-question usage</div>
      <div class="muted small" style="margin-bottom:8px">Question totals are stored in SQLite. Planner, answer, and judge usage are shown separately when available; reusing a saved answer records zero new tokens and cost.</div>
      <div class="table-wrap usage-table"><table class="grid"><tr><th>Question</th><th>Input</th><th>Output</th><th>Cache r/w</th><th>Cost</th></tr>
        ${questionRows || `<tr><td colspan="5" class="muted">${legacyUsageApi ? "Restart the server to load saved question history." : "No answered questions recorded yet."}</td></tr>`}</table></div>
      ${legacyUsageApi ? "" : `<div class="row gap" style="justify-content:space-between;margin-top:8px">
        <span class="muted small">Showing ${pageStart}–${pageEnd} of ${history.total}</span>
        <span class="row gap">
          <button id="usageNewer" type="button" ${history.offset <= 0 ? "disabled" : ""}>Newer</button>
          <button id="usageOlder" type="button" ${history.offset + history.items.length >= history.total ? "disabled" : ""}>Older</button>
        </span>
      </div>`}
    </section>
    <div class="grid2 usage-grid">
      <section class="card">
        <div class="pane-title">Spend by stage and model</div>
        ${table([["stage", "Stage"], ["model", "Model"], ["calls", "Calls"], ["input_tokens", "In"], ["output_tokens", "Out"], ["cache_read", "Cache read"], ["cost_usd", "Cost", (x) => money(x.cost_usd)]], u.by_stage || [])}
        <details class="usage-details">
          <summary>Daily usage</summary>
          ${table([["day", "Day"], ["stage", "Stage"], ["input_tokens", "In"], ["output_tokens", "Out"], ["cost_usd", "Cost", (x) => money(x.cost_usd)]], u.by_day || [])}
        </details>
      </section>
      <section class="card">
        <div class="pane-title">Recent activity</div>
        <details class="usage-details">
          <summary>Model request completion (${(u.recent_requests || []).length}) · ${(u.request_status || []).map((r) => `${r.status} ${r.requests}`).join(" · ") || "no requests recorded"}</summary>
          <div class="table-wrap usage-table">${table([
            ["started", "Started"], ["stage", "Stage"], ["status", "Status"], ["model", "Model"],
            ["stop_reason", "Stop"], ["cache_hit", "Cache hit"], ["error", "Issue", (x) => esc(x.error || "")],
          ], u.recent_requests || [])}</div>
        </details>
        <details class="usage-details">
          <summary>Answer reuse (${(u.recent_reuse || []).length})</summary>
          ${(u.recent_reuse || []).length ? `<div class="table-wrap usage-table">${table([["ts", "When"], ["question", "Question"], ["reused_from", "From #"], ["method", "Match"], ["saved", "Saved tokens", (x) => ((x.saved_input || 0) + (x.saved_output || 0)).toLocaleString()], ["saved_cost", "Saved", (x) => money(x.saved_cost)]], u.recent_reuse)}</div>` : '<div class="muted small">No reuse yet.</div>'}
        </details>
        <details class="usage-details">
          <summary>Recent calls (${(u.recent || []).length})</summary>
          <div class="table-wrap usage-table">${table([["ts", "When"], ["purpose", "Purpose", (x) => esc(x.purpose.length > 40 ? x.purpose.slice(0, 40) + "…" : x.purpose)], ["input_tokens", "In"], ["output_tokens", "Out"], ["cost_usd", "Cost", (x) => money(x.cost_usd)], ["stop_reason", "Stop"]], u.recent || [])}</div>
        </details>
      </section>
    </div>`;
  if ($("#usageNewer")) $("#usageNewer").onclick = () => { usageOffset = Math.max(0, usageOffset - limit); loadUsage(); };
  if ($("#usageOlder")) $("#usageOlder").onclick = () => { usageOffset += limit; loadUsage(); };
}

// ---------------------------------------------------------------- SCAN
let scanTimer = null;
let pendingScanReview = null;
const scanActionTitles = {
  incremental: "Rescan new / changed files",
  retag: "Re-tag all files",
  reextract: "Rebuild extraction + index",
};
function setScanOptionsDisabled(disabled) {
  $$("[data-scan], [data-scan-preview], [data-scan-reconcile]").forEach((button) => { button.disabled = disabled; });
}
function fmtBytes(bytes) {
  if (!bytes) return "0 B";
  const units = ["B", "KB", "MB", "GB", "TB"];
  const n = Math.min(Math.floor(Math.log(bytes) / Math.log(1024)), units.length - 1);
  return `${(bytes / (1024 ** n)).toFixed(n ? 1 : 0)} ${units[n]}`;
}
$$("[data-scan]").forEach((b) => b.onclick = async () => {
  try {
    await api("/api/scan", { method: "POST", headers: { "Content-Type": "application/json" }, body: b.dataset.scan });
    setScanOptionsDisabled(true);
    pollScan();
  } catch (e) { alert(e.message); }
});
function renderReconciliation(data) {
  const c = data.counts;
  const titles = {
    new: "In source but not in the knowledge base",
    missing: "In the database but missing from the source folder",
    changed: "Source size or modified time changed",
    needs_processing: "Needs scanning or indexing",
    metadata_review: "Metadata marked for human review",
    metadata_incomplete: "Indexed Y files missing core metadata",
    skipped: "Skipped by scan rules",
    unverified: "Could not verify because a folder was inaccessible",
  };
  const categories = Object.keys(titles).map((key) => {
    const items = data.details[key] || [];
    const count = c[key] || 0;
    const more = data.truncated[key] || 0;
    const list = items.map((item) => {
      const state = item.changed_fields ? ` · changed: ${item.changed_fields.map(esc).join(", ")}` : "";
      return `<li><code>${esc(item.path)}</code>${item.status ? ` <span class="muted">· ${esc(item.status)}</span>` : ""}${state}</li>`;
    }).join("");
    const overflow = more ? `<li class="muted">…and ${more} more</li>` : "";
    return count ? `<details><summary><b>${count}</b> ${esc(titles[key])}</summary><ul class="small">${list}${overflow}</ul></details>` : "";
  }).join("");
  const attention = c.new + c.missing + c.changed + c.needs_processing + c.metadata_review +
    c.metadata_incomplete + c.unverified;
  const headline = data.complete
    ? (attention ? `${attention} source/index or metadata item(s) need attention.` : "The source snapshot matches the saved index metadata.")
    : "The check could not inspect every folder. Missing-file results may be incomplete.";
  return `<div class="scan-reconcile">
    <div class="notice">${esc(headline)}</div>
    <div class="scan-estimate-stats">
      <div><b>${c.source_files}</b><span>files seen in source</span></div>
      <div><b>${c.database_files}</b><span>active source records in database</span></div>
      <div><b>${c.new}</b><span>new</span></div>
      <div><b>${c.changed}</b><span>changed</span></div>
      <div><b>${c.missing}</b><span>missing from source</span></div>
      <div><b>${c.needs_processing}</b><span>need processing</span></div>
      <div><b>${c.metadata_review + c.metadata_incomplete}</b><span>metadata checks</span></div>
    </div>
    <p class="small muted"><b>Checked:</b> ${esc(data.checked_at)} · <b>Folder:</b> <code>${esc(data.root)}</code><br>${esc(data.comparison)}</p>
    ${categories}
    ${data.errors.length ? `<p class="small"><b>Folder access issues:</b> ${data.errors.map((e) => `${esc(e.path)} (${esc(e.error)})`).join("; ")}${data.errors_truncated ? `; and ${data.errors_truncated} more` : ""}</p>` : ""}
  </div>`;
}
$("#sourceReconcileBtn").onclick = async () => {
  setScanOptionsDisabled(true);
  $("#sourceReconcileResult").innerHTML = '<div class="notice">Checking the source folder against saved knowledge-base records…</div>';
  try {
    const data = await api("/api/scan/reconcile");
    $("#sourceReconcileResult").innerHTML = renderReconciliation(data);
  } catch (error) {
    $("#sourceReconcileResult").innerHTML = `<div class="notice">Could not reconcile the source: ${esc(error.message || error)}</div>`;
  } finally {
    const status = await loadStatus();
    setScanOptionsDisabled(!!pendingScanReview || !!scanTimer || !!status?.scan?.running);
  }
};
$$("[data-scan-preview]").forEach((b) => b.onclick = () => reviewScan(b.dataset.scanPreview, JSON.parse(b.dataset.scanOptions)));
async function reviewScan(action, options) {
  if (pendingScanReview) return;
  pendingScanReview = { action, options, phase: "inventory" };
  $("#scanDecision").innerHTML = `<div class="notice">Checking the current local inventory before estimating ${esc(scanActionTitles[action])}…</div>`;
  setScanOptionsDisabled(true);
  try {
    await api("/api/scan", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ inventory_only: true }),
    });
    pollScan();
  } catch (error) {
    pendingScanReview = null;
    $("#scanDecision").innerHTML = `<div class="notice">Could not assess the scan: ${esc(error.message || error)}</div>`;
    setScanOptionsDisabled(false);
  }
}
async function showScanEstimate() {
  const review = pendingScanReview;
  if (!review) return;
  try {
    const data = await api(`/api/scan/estimate?action=${encodeURIComponent(review.action)}`);
    if (pendingScanReview !== review) return;
    review.phase = "review";
    $("#scanDecision").innerHTML = `<div class="scan-estimate">
      <h3>Review estimate · ${esc(scanActionTitles[review.action])}</h3>
      <div class="scan-estimate-stats">
        <div><b>${data.files_involved}</b><span>files involved</span></div>
        <div><b>${data.files_to_extract}</b><span>to extract</span></div>
        <div><b>${data.files_to_tag}</b><span>to tag</span></div>
        <div><b>${esc(fmtBytes(data.size_bytes))}</b><span>total source size</span></div>
      </div>
      <p><b>Tentative time:</b> about ${esc(data.est_time)}${data.model ? ` · <b>Potential tagging cost:</b> $${Number(data.est_cost_usd).toFixed(2)}` : " · rules-only tagging (no model charge)"}</p>
      <p class="small muted">${esc(data.note)}</p>
      <div class="scan-utilities">
        <button id="scanAccept" class="primary" ${data.files_involved ? "" : "disabled"}>Accept and start scan</button>
        <button id="scanCancel">Cancel</button>
      </div>
    </div>`;
    $("#scanAccept").onclick = acceptScanEstimate;
    $("#scanCancel").onclick = cancelScanEstimate;
  } catch (error) {
    pendingScanReview = null;
    $("#scanDecision").innerHTML = `<div class="notice">Could not estimate the scan: ${esc(error.message || error)}</div>`;
    setScanOptionsDisabled(false);
  }
}
async function acceptScanEstimate() {
  const review = pendingScanReview;
  if (!review || review.phase !== "review") return;
  pendingScanReview = null;
  $("#scanDecision").innerHTML = '<div class="notice">Starting the selected scan…</div>';
  try {
    await api("/api/scan", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(review.options),
    });
    pollScan();
  } catch (error) {
    $("#scanDecision").innerHTML = `<div class="notice">Could not start the scan: ${esc(error.message || error)}</div>`;
    setScanOptionsDisabled(false);
  }
}
function cancelScanEstimate() {
  pendingScanReview = null;
  $("#scanDecision").textContent = "Scan cancelled. The inventory assessment is complete.";
  setScanOptionsDisabled(false);
}
async function loadScan() {
  const s = await loadStatus(); if (!s) return;
  setScanOptionsDisabled(s.scan.running || !!pendingScanReview);
  $("#scanInfo").innerHTML = `Source: <b>${esc(s.source.mode)}</b> · <code>${esc(s.source.root)}</code><br>Tagging: ${s.llm_enabled ? "model-assisted" : "rules only (model key not configured)"}` +
    (s.last_scan ? `<br>Last scan: ${esc(s.last_scan.finished || s.last_scan.started)} (${s.last_scan.seconds ?? "?"}s) · est. full tagging cost $${s.last_scan.estimate?.est_cost_usd ?? "?"}` : "");
  if ($("#quality")) $("#quality").innerHTML = s.quality.length ? s.quality.map((q) => `<div class="qrow" data-flag="${q.flag}"><b>${q.count}</b><span class="chip flag">${q.flag}</span><span class="small muted">${esc(q.help)}</span></div>`).join("") : '<div class="muted small">No flags.</div>';
  $$("#quality [data-flag]").forEach((r) => r.onclick = () => showFlag(r.dataset.flag));
  const kv = (o) => `<div class="kv">${Object.entries(o || {}).map(([k, v]) => `<span>${esc(k)}</span><b>${v}</b>`).join("")}</div>`;
  $("#counts").innerHTML = `<div class="small muted">Relevance</div>${kv(s.counts.relevance)}<div class="small muted" style="margin-top:6px">Domain (Y files)</div>${kv(s.counts.domain)}<div class="small muted" style="margin-top:6px">Origin</div>${kv(s.counts.origin)}`;
  if ($("#usage")) $("#usage").innerHTML = s.usage.length ? `<table class="small" style="width:100%">${s.usage.map((u) => `<tr><td>${esc(u.purpose)}</td><td>${u.calls} calls</td><td>${u.input_tokens}/${u.output_tokens} tok</td><td><b>$${u.cost_usd}</b></td></tr>`).join("")}</table>` : '<div class="muted small">No model calls yet.</div>';
  renderScanState(s.scan);
  await loadScanActivity(false);
  if (!s.scan.running) await loadScanFileTimings(s.scan.started || s.last_scan?.started);
  if (s.scan.running) pollScan();
  loadOneDrive();
}

// ---------------------------------------------------------------- REMOTE SYNC (OneDrive / SharePoint)
let odTimer = null;
async function loadOneDrive() {
  let o; try { o = await api("/api/remote/status"); } catch (e) { $("#odBody").textContent = String(e); return; }
  const b = $("#odBody"); const s = o.sync || {}; const it = o.items || {};
  const where = o.mode === "sharepoint" ? "SharePoint" : "OneDrive";
  const post = (u, body = {}) => api(u, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  $("#odTitle").textContent = o.mode === "none" ? "Source: local folder" : `${where} sync`;
  if (o.mode === "none") {
    b.innerHTML = `Local only (profile <b>${esc(o.profile)}</b>): the scanner reads <code>${esc(o.source_root)}</code>; metadata stays in the local database. No online sign-in.
      <div class="muted">For SharePoint / DriveX set <code>remote.mode: sharepoint</code> (README › Org setup).</div>`;
    return;
  }
  if (!o.configured) {
    b.innerHTML = `<div class="notice">Not set up yet: add <code>MS_CLIENT_ID</code> (your app registration's client id) to <code>.env</code> and restart the app.</div>
      <div style="margin-top:6px">Target: <b>${esc(o.target)}</b>. Metadata is written to ${o.mode === "sharepoint" ? "the <b>KB_*</b> library columns" : "each file's <b>Description</b>"}; edits made there flow back into the KB.</div>`;
    return;
  }
  const actions = { downloaded: "⬇", changed: "✱", not_local: "☁", moved: "↪", removed: "🗑", edit_applied: "✎", edit_ignored: "⚠", error: "✖" };
  const recent = (o.recent || []).slice(0, 25).map((r) => `<tr><td class="muted">${esc(r.ts.slice(5, 16).replace("T", " "))}</td><td>${actions[r.action] || ""} ${esc(r.action)}</td><td>${esc(r.path)}</td><td class="muted">${esc(r.detail)}</td></tr>`).join("");
  let head;
  if (o.pending_sign_in) {
    const p = o.pending_sign_in;
    head = `<div class="notice">To connect, open <a class="link" href="${esc(p.verification_uri)}" target="_blank" rel="noopener">${esc(p.verification_uri)}</a> and enter the code <b style="font-size:16px;letter-spacing:2px">${esc(p.user_code)}</b>, then sign in with your ${o.mode === "sharepoint" ? "work" : "Microsoft"} account. This page updates by itself.</div>`;
  } else if (!o.signed_in) {
    head = `<div class="row gap"><span>Not connected · target <b>${esc(o.target)}</b></span><button class="primary" id="odLogin">Connect ${where}</button>${o.sign_in_error ? `<span class="notice">${esc(o.sign_in_error)}</span>` : ""}</div>`;
  } else {
    head = `<div class="row gap wrap"><span>Connected as <b>${esc(o.account)}</b> · <b>${esc(o.target)}</b></span>
      <button class="primary" id="odSync" ${s.running ? "disabled" : ""}>${s.running ? "Syncing…" : "Sync now"}</button>
      <button id="odFull" ${s.running ? "disabled" : ""}>Full resync</button><button id="odLogout">Disconnect</button></div>
      <div style="margin-top:6px">${s.running ? `<b>${esc(s.phase)}</b>…` : esc(s.message || "Not synced yet in this session.")}
        ${s.error ? `<div class="notice">${esc(s.error)}</div>` : ""}</div>
      <div class="muted" style="margin-top:4px">${it.linked || 0} files linked · ${it.with_metadata || 0} with KB metadata in ${where} · last synced ${esc(it.last_synced || "never")} ·
        polled on start, on every rescan${o.poll_minutes ? ` and every ${o.poll_minutes} min` : ""}</div>`;
  }
  b.innerHTML = head + (recent ? `<details style="margin-top:8px" ${s.running ? "open" : ""}><summary>Recent changes</summary><table class="grid small">${recent}</table></details>` : "");
  $("#odLogin") && ($("#odLogin").onclick = async () => { try { await post("/api/remote/login"); } catch (e) { alert(e); } loadOneDrive(); });
  $("#odSync") && ($("#odSync").onclick = async () => { await post("/api/remote/sync"); loadOneDrive(); pollScan(); });
  $("#odFull") && ($("#odFull").onclick = async () => { await post("/api/remote/sync", { full: true }); loadOneDrive(); pollScan(); });
  $("#odLogout") && ($("#odLogout").onclick = async () => { if (confirm(`Disconnect ${where}? The saved sign-in is removed from this computer.`)) { await post("/api/remote/logout"); loadOneDrive(); } });
  clearTimeout(odTimer);
  if ((o.pending_sign_in || s.running) && $("#tab-scan").classList.contains("active")) odTimer = setTimeout(loadOneDrive, 3000);
}

function fmtSecs(s) { if (s == null) return "?"; s = Math.round(s); return s >= 3600 ? `${Math.floor(s / 3600)}h${String(Math.floor((s % 3600) / 60)).padStart(2, "0")}m` : s >= 60 ? `${Math.floor(s / 60)}m${String(s % 60).padStart(2, "0")}s` : `${s}s`; }
function fmtFileSecs(s) { return s < 1 ? `${Number(s).toFixed(3)}s` : fmtSecs(s); }
function renderScanState(st) {
  $("#pbar").style.width = st.total ? `${Math.round((100 * st.done) / st.total)}%` : st.running ? "15%" : "0";
  const timing = st.running ? ` · ${fmtSecs(st.phase_elapsed_s)} in this phase${st.eta_s != null && st.total ? ` · ~${fmtSecs(st.eta_s)} left` : ""} · total ${fmtSecs(st.elapsed_s)}` : "";
  const phases = Object.entries(st.timings || {}).map(([p, t]) => `${p.split(" (")[0]} ${fmtSecs(t.seconds)}`).join(" · ");
  const recent = (st.recent_file_timings || []).slice(-5).reverse();
  const recentHtml = recent.length ? `<table class="scan-detail-table"><thead><tr><th>Recent file</th><th>Stage</th><th>Time</th><th>Result</th></tr></thead><tbody>${recent.map((item) =>
    `<tr><td>${esc(item.path)}</td><td>${esc(item.phase)}</td><td class="numeric">${esc(fmtFileSecs(item.seconds))}</td><td>${esc(item.outcome)}</td></tr>`
  ).join("")}</tbody></table>` : "";
  $("#pmsg").innerHTML = st.running ? `<b>${esc(st.phase)}</b> · ${st.done}/${st.total || "?"}${esc(timing)}<br>${esc(st.message)}${phases ? `<br><span class="muted">done: ${esc(phases)}</span>` : ""}`
    : esc(st.message || "") + (phases ? `<br><span class="muted">phase times: ${esc(phases)}</span>` : "");
  const folders = st.folder_progress || [];
  $("#scanFolderProgress").innerHTML = folders.length ? `<details class="scan-folder-progress" ${st.running ? "open" : ""}>
    <summary>${esc(st.folder_phase || "Recent file stage")} folders · showing ${folders.length} of ${st.folder_count || folders.length}</summary>
    <div class="scan-file-timings-body"><table class="scan-detail-table"><thead><tr><th>Folder</th><th>Files</th><th>Status</th></tr></thead><tbody>${folders.map((folder) =>
      `<tr><td>${esc(folder.path)}</td><td>${folder.done}/${folder.total}</td><td>${folder.complete ? "Complete" : "In progress"}</td></tr>`
    ).join("")}</tbody></table>${recentHtml}</div></details>` : recentHtml;
  if (st.running) $("#scanFileTimings").classList.add("hidden");
  $("#plog").textContent = (st.log || []).join("\n"); $("#plog").scrollTop = $("#plog").scrollHeight;
}
let scanActivityItems = [];
let scanActivitySequence = 0;
let scanActivityFile = null;
let scanActivityLoading = false;
function renderScanActivityItem(item) {
  const details = item.details || {};
  const when = (item.timestamp || "").replace("T", " ").replace("Z", "").slice(11, 19);
  const file = item.file ? `<code>${esc(item.file)}</code>` : "";
  let title = item.stage || item.event || "Activity";
  if (item.event === "file_stage_started") title = `${item.stage}: processing`;
  if (item.event === "file_stage_completed") title = `${item.stage}: ${item.status} · ${fmtFileSecs(item.seconds)}`;
  if (item.event === "graphify_file_completed") title = `${item.stage}: ${item.status}`;
  if (item.event === "graphify_batch_completed") title = `Graphify batch: ${item.status} · ${fmtFileSecs(item.seconds)}`;
  if (item.event === "scan_started") title = "Scan started";
  if (item.event === "scan_finished") title = `Scan ${item.status}`;
  if (item.event === "scan_failed") title = "Scan failed";
  if (item.event === "phase_started") title = `${item.stage}: started (${item.total || 0} files)`;
  if (item.event === "message") title = item.message || title;
  const usage = details.llm;
  let metadata = "";
  if (details.metadata_tags) {
    const tags = details.metadata_tags;
    const values = Object.entries(tags.tags || {}).flatMap(([key, vals]) =>
      (Array.isArray(vals) ? vals : []).slice(0, 5).map((value) => `${key}: ${value}`)).slice(0, 10);
    metadata = `<div class="scan-event-detail">Tags: ${esc([tags.kb_relevant && `Relevant ${tags.kb_relevant}`,
      tags.primary_domain, tags.doc_type, tags.project, ...values].filter(Boolean).join(" · ") || "none identified")}</div>`;
  } else if (details.analysis_methods) {
    metadata = `<div class="scan-event-detail">Method: ${esc(details.analysis_methods.join(", "))}${details.graphify ? ` · Graphify ${esc(details.graphify)}` : ""}${details.vector_embeddings ? ` · embeddings ${esc(details.vector_embeddings)}` : ""}</div>`;
  } else if (details.extractor) {
    metadata = `<div class="scan-event-detail">Extractor: ${esc(details.extractor)}</div>`;
  }
  if (usage) {
    const tokenText = `in/out ${usage.input_tokens || 0}/${usage.output_tokens || 0} · cache ${usage.cache_read_tokens || 0}/${usage.cache_write_tokens || 0}`;
    const llmText = usage.cache_hit ? `tag cache, no model call this scan · ${usage.model || ""}` :
      usage.status === "complete" ? `${usage.model || "model"} · ${tokenText} · $${Number(usage.cost_usd || 0).toFixed(6)}` :
        usage.status === "failed" ? `${usage.model || "model"} failed · ${usage.error || "no token usage returned"}` :
          "No model call";
    metadata += `<div class="scan-event-detail">LLM: ${esc(llmText)}</div>`;
  }
  if (details.identifier_count != null) metadata += `<div class="scan-event-detail">Identifiers found: ${details.identifier_count}</div>`;
  if (details.error) metadata += `<div class="notice scan-event-error">${esc(details.error)}</div>`;
  if (item.event === "graphify_file_completed" && details.graphify) {
    metadata += `<div class="scan-event-detail">Graphify file status: ${esc(details.graphify)}${details.reason ? ` · ${esc(details.reason)}` : ""}</div>`;
  }
  if (item.event === "graphify_batch_completed") {
    metadata += `<div class="scan-event-detail">Graphify graph: ${details.source_count || 0} files · ${details.node_count || 0} nodes · ${details.edge_count || 0} edges · ${details.input_tokens || 0}/${details.output_tokens || 0} model tokens</div>`;
    if (details.artifact_path) metadata += `<div class="scan-event-detail">Artifact: ${esc(details.artifact_path)}</div>`;
  }
  return `<div class="scan-activity-item"><div class="scan-event-heading"><span>${esc(when)} · ${esc(title)}</span>${file}</div>
    ${item.method ? `<div class="scan-event-detail">Process: ${esc(item.method)}</div>` : ""}${metadata}</div>`;
}
async function loadScanActivity(incremental = false) {
  if (scanActivityLoading) return;
  scanActivityLoading = true;
  try {
    let data = await api(`/api/scan/activity?after=${incremental ? scanActivitySequence : 0}&limit=${incremental ? 100 : 40}`);
    if (incremental && scanActivityFile && data.log_file && data.log_file !== scanActivityFile) {
      scanActivitySequence = 0;
      scanActivityItems = [];
      data = await api("/api/scan/activity?limit=40");
    }
    if (!incremental || (scanActivityFile && data.log_file !== scanActivityFile)) {
      scanActivityItems = data.items || [];
    } else {
      const seen = new Set(scanActivityItems.map((item) => item.seq));
      scanActivityItems.push(...(data.items || []).filter((item) => !seen.has(item.seq)));
      scanActivityItems = scanActivityItems.slice(-100);
    }
    scanActivityFile = data.log_file || null;
    scanActivitySequence = data.next_sequence ?? data.latest_sequence ?? scanActivitySequence;
    const methodRows = Object.entries(data.methods || {}).map(([key, value]) => `<div><b>${esc(key.replaceAll("_", " "))}:</b> ${esc(value)}</div>`).join("");
    $("#scanMethodNote").innerHTML = methodRows || "No scan method details are available yet.";
    const u = data.llm_totals || {};
    $("#scanLlmUsage").innerHTML = `<div class="scan-usage-summary"><b>Scan LLM totals:</b> ${u.calls || 0} calls · ${u.input_tokens || 0} input / ${u.output_tokens || 0} output tokens · ${u.cache_hits || 0} tag-cache hits · ${u.failed_calls || 0} failures · $${Number(u.cost_usd || 0).toFixed(6)}</div>`;
    const download = $("#scanLogDownload");
    if (data.log_file) {
      download.href = `/api/scan/logs/${encodeURIComponent(data.log_file)}`;
      download.textContent = `Download ${data.log_file}`;
      download.classList.remove("hidden");
    } else download.classList.add("hidden");
    const visible = scanActivityItems.filter((item) => item.event !== "message");
    $("#scanActivity").innerHTML = visible.length ? visible.slice(-30).reverse().map(renderScanActivityItem).join("") :
      '<div class="muted small">Per-file activity will appear here during the scan.</div>';
    $("#scanLogHistory").innerHTML = (data.logs || []).length ? data.logs.map((log) =>
      `<div><a class="link" href="/api/scan/logs/${encodeURIComponent(log.name)}" download>${esc(log.name)}</a> · ${(log.bytes / 1024).toFixed(1)} KB</div>`
    ).join("") : "No saved scan logs yet.";
  } catch (error) {
    $("#scanActivity").innerHTML = `<div class="notice">Could not load scan activity: ${esc(error.message || error)}</div>`;
  } finally {
    scanActivityLoading = false;
  }
}
let fileTimingsLoadedFor = null;
async function loadScanFileTimings(scanKey) {
  if (!scanKey || fileTimingsLoadedFor === scanKey) return;
  fileTimingsLoadedFor = scanKey;
  const section = $("#scanFileTimings"), body = $("#scanFileTimingsBody");
  try {
    const data = await api("/api/scan/file-timings?limit=100");
    const items = data.items || [];
    if (!items.length) { section.classList.add("hidden"); return; }
    const shown = items.slice().reverse();
    body.innerHTML = `<p class="small muted">Showing the latest ${shown.length} of ${data.total || shown.length} file-stage records. <a class="link" href="/api/scan/file-timings.csv">Download all timings</a>. Durations are processing time for each stage, not total wall-clock time per file.</p>
      <div class="scan-file-timings-body"><table class="scan-detail-table"><thead><tr><th>File</th><th>Stage</th><th>Time</th><th>Result</th></tr></thead><tbody>${shown.map((item) =>
        `<tr><td>${esc(item.path)}</td><td>${esc(item.phase)}</td><td class="numeric">${esc(fmtFileSecs(item.seconds))}</td><td>${esc(item.outcome)}</td></tr>`
      ).join("")}</tbody></table></div>`;
    section.classList.remove("hidden");
  } catch (error) {
    fileTimingsLoadedFor = null;
    body.innerHTML = `<div class="notice">Could not load file timings: ${esc(error.message || error)}</div>`;
    section.classList.remove("hidden");
  }
}
function pollScan() {
  clearInterval(scanTimer);
  fileTimingsLoadedFor = null;
  scanTimer = setInterval(async () => {
    try {
      const s = await api("/api/status");
      renderScanState(s.scan);
      await loadScanActivity(true);
      if (!s.scan.running) {
        clearInterval(scanTimer);
        scanTimer = null;
        await loadScan();
        filtersLoaded = false;
        if (pendingScanReview?.phase === "inventory") await showScanEstimate();
      }
    } catch (error) {
      clearInterval(scanTimer);
      scanTimer = null;
      $("#scanDecision").innerHTML = `<div class="notice">Could not check scan progress: ${esc(error.message || error)}</div>`;
    }
  }, 1200);
}
async function showFlag(flag) {
  const list = await api("/api/quality/" + flag);
  drawer(`<h2>Check: ${esc(flag)}</h2><div class="muted small">${list.length} files</div>` + list.map((f) => `<div class="frow" data-fid="${f.id}"><div class="rel ${esc(f.kb_relevant)}">${esc(f.kb_relevant)}</div>
    <div><b>${esc(f.path)}</b><div class="small">${esc(f.primary_domain)} · ${esc(f.doc_type)} · conf ${(+f.confidence || 0).toFixed(2)}</div><div class="small muted">${esc(f.reason)}</div></div></div>`).join(""));
  $$("#drawerBody [data-fid]").forEach((a) => a.onclick = () => openFile(+a.dataset.fid));
}

// ---------------------------------------------------------------- DRAWER: file + chunk detail
function drawer(html) {
  activeAnswerDetail = "";
  $("#drawerBody").innerHTML = html;
  $("#drawer").classList.remove("hidden");
  $("#drawer .drawer-inner").scrollTop = 0;
}
function closeDrawer() { activeAnswerDetail = ""; $("#drawer").classList.add("hidden"); }
$("#drawerClose").onclick = closeDrawer;
$("#drawer").onclick = (e) => { if (e.target.id === "drawer") closeDrawer(); };
document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeDrawer(); });

async function openFile(id) {
  const f = await api("/api/files/" + id); const t = f.tags || {};
  const flags = JSON.parse(f.quality_flags || "[]");
  const relName = { duplicate_of: "duplicate of", supersedes: "supersedes", same_content_as: "same table as", about_same_identifier: "about the same report" };
  const rels = f.relations.map((r) => `<div class="small">${r.direction === "in" && r.rel === "supersedes" ? "superseded by" : r.direction === "in" && r.rel === "duplicate_of" ? "has duplicate" : relName[r.rel] || r.rel}
     <a class="link" data-fid="${r.file_id}">${esc(r.path)}</a> <span class="muted">${esc(r.detail || "")}</span></div>`).join("");
  const outline = f.sections.map((s) => `<div style="padding-left:${s.level * 14}px" class="${s.dup_of_section ? "muted" : ""}">${s.kind === "table" ? "▦" : s.kind === "heading" ? "▸" : "¶"} ${esc(s.title)}
      ${s.n_rows ? `<span class="muted">(${s.n_rows} rows)</span>` : ""} ${s.locator && s.kind !== "heading" ? `<span class="muted">· ${esc(s.locator)}</span>` : ""}${s.dup_of_section ? " <i>(duplicate, not indexed)</i>" : ""}</div>`).join("");
  drawer(`
    <h2>${esc(f.name)}</h2>
    <div class="muted small">${esc(f.path)} · <a class="link" href="/api/files/${f.id}/open" target="_blank">${f.prepared_from ? "open prepared copy" : "open source file"}</a></div>
    ${f.prepared_copy ? `<div class="notice small">Ask currently uses the approved prepared copy; the source remains unchanged. <a class="link" data-fid="${f.prepared_copy.prepared_file_id}">${esc(f.prepared_copy.path)}</a></div>` : ""}
    ${f.original_source ? `<div class="notice small">Prepared from source file <a class="link" data-fid="${f.original_source.id}">${esc(f.original_source.path)}</a>; the original remains unchanged.</div>` : ""}
    <div class="chips" style="margin-top:8px"><span class="rel ${esc(f.kb_relevant)}" style="padding:1px 8px">${esc(f.kb_relevant)}</span>
      <span class="chip dom">${esc(f.primary_domain || "")}</span>${(t.secondary_domain || []).map((d) => `<span class="chip dom">+${esc(d)}</span>`).join("")}
      <span class="chip">${esc(f.doc_type || "")}</span><span class="chip">${esc(f.origin || "")}</span>${flags.map((x) => `<span class="chip flag">${esc(x)}</span>`).join("")}</div>
    <dl class="dl">
      <dt>Summary</dt><dd>${esc(f.summary || "")}</dd>
      <dt>Reason</dt><dd>${esc(f.reason || "")}</dd>
      <dt>Project</dt><dd>${esc(f.project || "")}</dd>
      <dt>Confidence</dt><dd>${f.confidence != null ? (+f.confidence).toFixed(2) : ""} · ${esc(f.relevance_source || "")} · ${esc(f.tagger || "")}</dd>
      <dt>Topics</dt><dd>${chips(t.topic)}</dd>
      <dt>Regulations</dt><dd>${chips(t.regulation)}</dd>
      <dt>Systems</dt><dd>${chips(t.system)}</dd>
      <dt>Identifiers (tags)</dt><dd>${chips(t.identifier, "id")}</dd>
      <dt>Scanner identifiers</dt><dd><div class="chips">${f.identifiers.slice(0, 40).map((i) => `<span class="chip id" title="${esc(i.id_type)}">${esc(i.identifier)} ×${i.hits}</span>`).join("") || '<span class="muted small">none</span>'}</div></dd>
      <dt>Content</dt><dd>${f.n_sections} sections · ${f.chunk_stats.total || 0} chunks · ${f.chunk_stats.indexed || 0} indexed · ${f.chunk_stats.duplicates || 0} duplicates removed · ${f.size} bytes · ${esc(f.extractor || "")}</dd>
      ${f.skip_reason ? `<dt>Skipped</dt><dd>${esc(f.skip_reason)}</dd>` : ""}${f.error ? `<dt>Error</dt><dd>${esc(f.error)}</dd>` : ""}
    </dl>
    ${f.onedrive ? `<div class="pane-title">OneDrive</div><div class="small">${f.onedrive.web_url ? `<a class="link" href="${esc(f.onedrive.web_url)}" target="_blank" rel="noopener">Open in OneDrive</a> · ` : ""}
        ${f.onedrive.desc_hash ? "metadata in sync" : "metadata not written yet"} · last pushed ${esc(f.onedrive.pushed_at || "never")}</div>
        ${f.onedrive.description ? `<pre class="log" style="max-height:200px;white-space:pre-wrap">${esc(f.onedrive.description)}</pre><div class="muted small">This is the file's Description in OneDrive (Details pane). Edit the first five KB lines there to correct the metadata; the next sync applies it here.</div>` : ""}` : ""}
    ${rels ? `<div class="pane-title">Linked files</div>${rels}` : ""}
    <div class="pane-title" style="margin-top:12px">Structure (hierarchy)</div><div class="outline">${outline || '<span class="muted small">not read</span>'}</div>
    <div class="pane-title" style="margin-top:14px">Reviewer override</div>
    <div class="override">
      <select id="ovRel"><option value="">relevance…</option><option>Y</option><option>N</option><option>Review</option></select>
      <select id="ovDom"><option value="">domain…</option>${DOMAINS.map((d) => `<option>${d}</option>`).join("")}</select>
      <input type="text" id="ovType" placeholder="doc type" value="">
      <input type="text" id="ovProj" placeholder="project" value="">
      <button class="primary" id="ovSave">Save</button>
      ${Object.keys(f.human_override).length ? `<span class="muted small">current override: ${esc(JSON.stringify(f.human_override))}</span>` : ""}
    </div>`);
  $$("#drawerBody [data-fid]").forEach((a) => a.onclick = () => openFile(+a.dataset.fid));
  $("#ovSave").onclick = async () => {
    const body = { kb_relevant: $("#ovRel").value, primary_domain: $("#ovDom").value, doc_type: $("#ovType").value.trim(), project: $("#ovProj").value.trim() };
    $("#ovSave").disabled = true; $("#ovSave").textContent = "Saving + re-indexing…";
    await api(`/api/files/${id}/override`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    openFile(id); loadStatus();
  };
}

async function openChunk(id) {
  const c = await api("/api/chunks/" + id);
  drawer(`<h2>${esc(c.name)}</h2><div class="muted small">${esc(c.path)} · ${esc(c.heading_path)} · <a class="link" data-fid="${c.file_id}">file details</a> · <a class="link" href="/api/files/${c.file_id}/open" target="_blank">open original</a></div>
    ${c.neighbours.map((n) => `<div class="muted small" style="margin-top:10px">${esc(n.locator)}</div><div class="chunkbox ${n.id === c.id ? "focus" : ""}">${esc(n.text)}</div>`).join("")}`);
  $$("#drawerBody [data-fid]").forEach((a) => a.onclick = () => openFile(+a.dataset.fid));
}

loadStatus();
