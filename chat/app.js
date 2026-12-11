"use strict";

const $ = (id) => document.getElementById(id);
const app = $("app");
const messagesEl = $("messages");
const threadEl = $("thread");
const inputEl = $("input");
const sendBtn = $("send");
const historyEl = $("history");
const clearHistBtn = $("clear-hist");
const attachBtn = $("attach");
const fileInput = $("file-input");
const uploadChip = $("upload-chip");
const uploadNameEl = $("upload-name");
const uploadRemoveBtn = $("upload-remove");

const STORE_KEY = "tracecds.history.v1";
const MAX_CONVERSATIONS = 40;

const state = {
  answerMode: null,
  sourceMode: null,
  // Full conversation, source of truth for rendering + persistence.
  // user:      {role:"user", text}
  // assistant: {role:"assistant", text, html, data}
  messages: [],
  activeId: null,
  busy: false,
  exportFormats: [],
  upload: null,          // {upload_id, name} when a document is attached
  uploadWarned: false,   // show the patient-identifier warning only once
};

// Friendly labels for the export menu, in display order.
const EXPORT_LABELS = {
  markdown: "Markdown (.md)",
  docx: "Word (.docx)",
  xlsx: "Excel (.xlsx)",
  csv: "Sources (.csv)",
  bibtex: "BibTeX (.bib)",
  ris: "RIS (.ris)",
  json: "JSON (.json)",
};
const EXPORT_ORDER = ["markdown", "docx", "xlsx", "csv", "bibtex", "ris", "json"];

// -------------------------------------------------------------- local storage
function loadStore() {
  try {
    const raw = localStorage.getItem(STORE_KEY);
    if (!raw) return { conversations: [], activeId: null };
    const s = JSON.parse(raw);
    if (!s || !Array.isArray(s.conversations)) return { conversations: [], activeId: null };
    return { conversations: s.conversations, activeId: s.activeId || null };
  } catch (e) {
    return { conversations: [], activeId: null };
  }
}
function saveStore(store) {
  try {
    localStorage.setItem(STORE_KEY, JSON.stringify(store));
  } catch (e) {
    // storage full or unavailable (private mode) — history just won't persist
  }
}
function genId() {
  return Date.now().toString(36) + Math.random().toString(36).slice(2, 7);
}
function convTitle(messages) {
  const first = messages.find((m) => m.role === "user");
  let t = (first && first.text ? first.text : "New question").replace(/\s+/g, " ").trim();
  if (t.length > 48) t = t.slice(0, 47).trimEnd() + "…";
  return t;
}

function persistCurrent() {
  if (!state.messages.length) return;
  const store = loadStore();
  let conv = store.conversations.find((c) => c.id === state.activeId);
  if (!conv) {
    conv = { id: state.activeId || genId(), createdAt: Date.now() };
    state.activeId = conv.id;
    store.conversations.push(conv);
  }
  conv.messages = state.messages;
  conv.answerMode = state.answerMode;
  conv.sourceMode = state.sourceMode;
  conv.title = convTitle(state.messages);
  conv.updatedAt = Date.now();
  store.activeId = state.activeId;
  store.conversations.sort((a, b) => (b.updatedAt || 0) - (a.updatedAt || 0));
  if (store.conversations.length > MAX_CONVERSATIONS) {
    store.conversations.length = MAX_CONVERSATIONS;
  }
  saveStore(store);
  renderHistoryList();
}

function renderHistoryList() {
  if (!historyEl) return; // history UI absent (e.g. stale cached HTML) — skip gracefully
  const store = loadStore();
  const convs = store.conversations
    .filter((c) => c.messages && c.messages.length)
    .sort((a, b) => (b.updatedAt || 0) - (a.updatedAt || 0));

  historyEl.innerHTML = "";
  if (clearHistBtn) clearHistBtn.hidden = convs.length === 0;

  convs.forEach((c) => {
    const item = document.createElement("div");
    item.className = "hist-item" + (c.id === state.activeId ? " active" : "");

    const open = document.createElement("button");
    open.className = "hist-open";
    open.type = "button";
    open.textContent = c.title || "Untitled";
    open.title = c.title || "";
    open.onclick = () => loadConversation(c.id);

    const del = document.createElement("button");
    del.className = "hist-del";
    del.type = "button";
    del.setAttribute("aria-label", "Delete conversation");
    del.title = "Delete";
    del.textContent = "×";
    del.onclick = (e) => { e.stopPropagation(); deleteConversation(c.id); };

    item.appendChild(open);
    item.appendChild(del);
    historyEl.appendChild(item);
  });
}

function loadConversation(id) {
  if (state.busy) return;
  const store = loadStore();
  const conv = store.conversations.find((c) => c.id === id);
  if (!conv) return;

  messagesEl.innerHTML = "";
  state.messages = (conv.messages || []).map((m) => ({ ...m }));
  state.activeId = conv.id;
  if (conv.answerMode) { state.answerMode = conv.answerMode; selectSeg($("answer-modes"), conv.answerMode); }
  if (conv.sourceMode) { state.sourceMode = conv.sourceMode; selectSeg($("source-modes"), conv.sourceMode); }

  state.messages.forEach((m) => {
    if (m.role === "user") addUserMessage(m.text);
    else addBotMessage(m.html || `<p>${escapeHtml(m.text || "")}</p>`, m.data);
  });

  app.classList.toggle("empty", state.messages.length === 0);
  store.activeId = conv.id;
  saveStore(store);
  renderHistoryList();
  if (window.matchMedia("(max-width:820px)").matches) app.classList.add("collapsed");
  updateSend();
  scrollToBottom();
}

function deleteConversation(id) {
  if (state.busy) return;
  const store = loadStore();
  store.conversations = store.conversations.filter((c) => c.id !== id);
  if (store.activeId === id) store.activeId = null;
  saveStore(store);
  if (state.activeId === id) {
    startNewConversation();
  } else {
    renderHistoryList();
  }
}

function clearAllHistory() {
  if (state.busy) return;
  if (!window.confirm("Clear all saved conversations on this device? This cannot be undone.")) return;
  saveStore({ conversations: [], activeId: null });
  startNewConversation();
}

// -------------------------------------------------------------- boot
async function boot() {
  let cfg;
  try {
    cfg = await (await fetch("api/config")).json();
  } catch (e) {
    cfg = { answer_modes: ["Quoted from label"], default_answer_mode: "Quoted from label",
            source_modes: ["FDA labels only"], default_source_mode: "FDA labels only",
            drugs: [], examples: [], version: "", home_url: "https://tracecds.com" };
  }
  state.answerMode = cfg.default_answer_mode;
  state.sourceMode = cfg.default_source_mode;
  state.exportFormats = Array.isArray(cfg.export_formats) ? cfg.export_formats : [];
  if (cfg.upload_available && attachBtn) attachBtn.hidden = false;

  $("ver").textContent = cfg.version ? "v" + cfg.version : "";
  $("home-link").href = cfg.home_url || "https://tracecds.com";
  $("drugs").textContent = (cfg.drugs || []).join(", ");

  buildSeg($("answer-modes"), cfg.answer_modes, cfg.default_answer_mode, (v) => state.answerMode = v);
  buildSeg($("source-modes"), cfg.source_modes, cfg.default_source_mode, (v) => state.sourceMode = v);

  const ex = $("examples");
  (cfg.examples || []).forEach((q) => {
    const b = document.createElement("button");
    b.className = "chip";
    b.textContent = q;
    b.onclick = () => { if (!state.busy) submit(q); };
    ex.appendChild(b);
  });

  // local dev convenience: point Home at the local homepage if running on localhost
  if (["localhost", "127.0.0.1"].includes(location.hostname)) {
    $("home-link").href = "http://localhost:8008";
  }

  // Restore the most recent conversation so users continue where they stopped.
  renderHistoryList();
  const store = loadStore();
  const active = store.conversations.find((c) => c.id === store.activeId);
  if (active && active.messages && active.messages.length) {
    loadConversation(active.id);
  }
}

function buildSeg(container, options, selected, onChange) {
  container.innerHTML = "";
  options.forEach((opt) => {
    const b = document.createElement("button");
    b.className = "seg-opt" + (opt === selected ? " on" : "");
    b.dataset.value = opt;
    b.innerHTML = `<span class="rad"></span><span>${escapeHtml(opt)}</span>`;
    b.onclick = () => {
      [...container.children].forEach((c) => c.classList.remove("on"));
      b.classList.add("on");
      onChange(opt);
    };
    container.appendChild(b);
  });
}

function selectSeg(container, value) {
  if (!container) return;
  [...container.children].forEach((c) => c.classList.toggle("on", c.dataset.value === value));
}

// -------------------------------------------------------------- send flow
async function submit(text) {
  text = (text || "").trim();
  if (!text || state.busy) return;
  app.classList.remove("empty");

  // Prior turns (everything before this question) thread the conversation.
  const priorTurns = state.messages
    .filter((m) => m.text)
    .map((m) => ({ role: m.role, content: m.text }));
  const priorHistory = state.messages.filter((m) => m.role === "user").map((m) => m.text);

  addUserMessage(text);
  state.messages.push({ role: "user", text });
  inputEl.value = "";
  autoGrow();
  setBusy(true);

  const thinking = addThinking();

  let data;
  try {
    const res = await fetch("api/ask", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        question: text,
        answer_mode: state.answerMode,
        source_mode: state.sourceMode,
        history: priorHistory,
        turns: priorTurns,
        upload_id: state.upload ? state.upload.upload_id : null,
      }),
    });
    data = await res.json();
  } catch (e) {
    data = { html: '<p class="muted">Sorry — something went wrong reaching the server. Please try again.</p>' };
  }

  thinking.remove();
  const html = data.html || '<p class="muted">No response.</p>';
  addBotMessage(html, data.data);
  state.messages.push({ role: "assistant", text: data.text || "", html, data: data.data });
  persistCurrent();
  setBusy(false);
  scrollToBottom();
}

function addUserMessage(text) {
  const row = document.createElement("div");
  row.className = "msg user";
  const bubble = document.createElement("div");
  bubble.className = "bubble";
  bubble.textContent = text;
  row.appendChild(bubble);
  messagesEl.appendChild(row);
  scrollToBottom();
}

function botRow() {
  const row = document.createElement("div");
  row.className = "msg bot";
  row.innerHTML = '<div class="avatar">T</div><div class="bot-body"></div>';
  messagesEl.appendChild(row);
  return row.querySelector(".bot-body");
}

function addThinking() {
  const body = botRow();
  body.innerHTML = '<div class="thinking"><span></span><span></span><span></span></div>';
  scrollToBottom();
  return body.parentElement; // the row, so caller can .remove()
}

function addBotMessage(htmlStr, data) {
  const body = botRow();
  body.innerHTML = htmlStr;
  if (data && data.status === "answered") addAnswerActions(body, data);
  wireDiagram(body);
}

// -------------------------------------------------------------- mermaid diagrams
let _mermaidPromise = null;
function loadMermaid() {
  if (_mermaidPromise) return _mermaidPromise;
  _mermaidPromise = import("https://cdn.jsdelivr.net/npm/mermaid@11/dist/mermaid.esm.min.mjs")
    .then((m) => {
      const mermaid = m.default;
      mermaid.initialize({ startOnLoad: false, securityLevel: "loose", theme: "dark" });
      return mermaid;
    });
  return _mermaidPromise;
}

// Render the diagram lazily, only when the <details> is first opened (so pages
// without an opened diagram never load the Mermaid bundle, and a closed/zero-width
// container doesn't render blank).
function wireDiagram(body) {
  const det = body.querySelector(".diagram-details");
  if (!det) return;
  const el = det.querySelector(".mermaid");
  if (!el) return;
  let done = false;
  det.addEventListener("toggle", () => {
    if (!det.open || done) return;
    done = true;
    loadMermaid()
      .then((mermaid) => mermaid.run({ nodes: [el] }))
      .catch(() => {
        done = false; // allow a retry on next open
        el.insertAdjacentHTML("afterend",
          '<p class="muted diagram-fallback">Diagram could not be rendered here; ' +
          "the Mermaid source is included in the Markdown export.</p>");
      });
  });
}

// -------------------------------------------------------------- export / share
function addAnswerActions(body, data) {
  const bar = document.createElement("div");
  bar.className = "answer-actions";

  const copy = document.createElement("button");
  copy.type = "button";
  copy.className = "act-btn";
  copy.textContent = "Copy with citations";
  copy.onclick = () => copyAnswer(data, copy);
  bar.appendChild(copy);

  const formats = (state.exportFormats && state.exportFormats.length)
    ? state.exportFormats : ["markdown", "csv", "bibtex", "ris", "json"];
  if (formats.length) {
    const wrap = document.createElement("div");
    wrap.className = "export-wrap";
    const toggle = document.createElement("button");
    toggle.type = "button";
    toggle.className = "act-btn";
    toggle.textContent = "Export ▾";
    const menu = document.createElement("div");
    menu.className = "export-menu";
    menu.hidden = true;

    EXPORT_ORDER.filter((f) => formats.includes(f)).forEach((fmt) => {
      const item = document.createElement("button");
      item.type = "button";
      item.className = "export-item";
      item.textContent = EXPORT_LABELS[fmt] || fmt;
      item.onclick = () => { menu.hidden = true; downloadExport(data, fmt, item); };
      menu.appendChild(item);
    });

    toggle.onclick = (e) => {
      e.stopPropagation();
      const open = menu.hidden;
      document.querySelectorAll(".export-menu").forEach((m) => (m.hidden = true));
      menu.hidden = !open;
    };
    wrap.appendChild(toggle);
    wrap.appendChild(menu);
    bar.appendChild(wrap);
  }

  body.appendChild(bar);
}

// Close any open export menu on an outside click.
document.addEventListener("click", () => {
  document.querySelectorAll(".export-menu").forEach((m) => (m.hidden = true));
});

function answerToText(data) {
  const lines = [];
  if (data.question) lines.push("Q: " + data.question, "");
  const v = data.verdict;
  if (v && v.summary) {
    lines.push(`Verdict (${v.confidence} confidence, ${v.confidence_score}/100): ` +
      v.summary.replace(/\s*\[S\d+\]/g, ""));
    lines.push("");
  }
  (data.statements || []).forEach((s) => lines.push("- " + s));
  const cites = data.citations || [];
  if (cites.length) {
    lines.push("", "Sources:");
    cites.forEach((c) => {
      let where = c.source_title || "";
      if (c.section && c.section !== where) where += " · " + c.section;
      const eff = c.effective_date ? ` · effective ${c.effective_date}` : "";
      lines.push(`[${c.label}] (tier ${c.tier} ${c.tier_label || ""}) ${where}${eff}`);
      lines.push("    " + (c.source_url || ""));
    });
  }
  lines.push("", `Generated ${new Date().toISOString().slice(0, 10)} by TraceCDS. ` +
    "Research use only; verify against the primary source.");
  return lines.join("\n");
}

async function copyAnswer(data, btn) {
  const text = answerToText(data);
  try {
    await navigator.clipboard.writeText(text);
    flash(btn, "Copied ✓");
  } catch (e) {
    // clipboard API unavailable (http / permissions) — fall back to a selectable prompt
    try {
      const ta = document.createElement("textarea");
      ta.value = text;
      ta.style.position = "fixed";
      ta.style.opacity = "0";
      document.body.appendChild(ta);
      ta.select();
      document.execCommand("copy");
      ta.remove();
      flash(btn, "Copied ✓");
    } catch (e2) {
      flash(btn, "Copy failed");
    }
  }
}

async function downloadExport(data, fmt, btn) {
  const label = btn ? btn.textContent : "";
  if (btn) btn.textContent = "…";
  try {
    const res = await fetch("api/export", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ data, format: fmt }),
    });
    if (!res.ok) throw new Error("export failed");
    const blob = await res.blob();
    const cd = res.headers.get("Content-Disposition") || "";
    const m = /filename="?([^"]+)"?/.exec(cd);
    const name = m ? m[1] : `tracecds.${fmt}`;
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = name;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1500);
  } catch (e) {
    alert("Sorry — that export could not be generated.");
  } finally {
    if (btn) btn.textContent = label;
  }
}

function flash(btn, msg) {
  if (!btn) return;
  const prev = btn.textContent;
  btn.textContent = msg;
  btn.disabled = true;
  setTimeout(() => { btn.textContent = prev; btn.disabled = false; }, 1400);
}

// -------------------------------------------------------------- document upload
function addSystemNote(htmlStr) {
  const body = botRow();
  body.innerHTML = `<div class="sys-note">${htmlStr}</div>`;
  scrollToBottom();
}

async function handleFile(file) {
  if (!file || state.busy) return;
  const fd = new FormData();
  fd.append("file", file);
  setUploadChip(file.name, true); // show "uploading…" state
  try {
    const res = await fetch("api/upload", { method: "POST", body: fd });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "upload failed");
    state.upload = { upload_id: data.upload_id, name: data.name };
    setUploadChip(`${data.name} · ${data.pages} pp.`, false);
    if (!state.uploadWarned && data.warning) {
      state.uploadWarned = true;
      addSystemNote("⚠ " + escapeHtml(data.warning));
    }
    app.classList.remove("empty");
  } catch (e) {
    state.upload = null;
    if (uploadChip) uploadChip.hidden = true;
    addSystemNote("Sorry — that file could not be read. " + escapeHtml(e.message || ""));
  } finally {
    if (fileInput) fileInput.value = "";
  }
}

function setUploadChip(label, busy) {
  if (!uploadChip || !uploadNameEl) return;
  uploadNameEl.textContent = busy ? label + " — uploading…" : label;
  uploadChip.hidden = false;
  uploadChip.classList.toggle("busy", !!busy);
}

function clearUpload() {
  state.upload = null;
  if (uploadChip) uploadChip.hidden = true;
}

// -------------------------------------------------------------- ui bits
function setBusy(b) {
  state.busy = b;
  updateSend();
  inputEl.disabled = false; // keep typeable
}
function updateSend() {
  sendBtn.disabled = state.busy || inputEl.value.trim() === "";
}
function autoGrow() {
  inputEl.style.height = "auto";
  inputEl.style.height = Math.min(inputEl.scrollHeight, 200) + "px";
}
function scrollToBottom() {
  requestAnimationFrame(() => { threadEl.scrollTop = threadEl.scrollHeight; });
}
function startNewConversation() {
  if (state.busy) return;
  messagesEl.innerHTML = "";
  state.messages = [];
  state.activeId = null;
  app.classList.add("empty");
  inputEl.value = "";
  autoGrow();
  updateSend();
  const store = loadStore();
  store.activeId = null;
  saveStore(store);
  renderHistoryList();
  if (window.matchMedia("(max-width:820px)").matches) app.classList.add("collapsed");
  inputEl.focus();
}
function escapeHtml(s) {
  return String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
}

// -------------------------------------------------------------- events
$("composer").addEventListener("submit", (e) => { e.preventDefault(); submit(inputEl.value); });
inputEl.addEventListener("input", () => { autoGrow(); updateSend(); });
inputEl.addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); submit(inputEl.value); }
});
$("new-chat").addEventListener("click", startNewConversation);
if (clearHistBtn) clearHistBtn.addEventListener("click", clearAllHistory);
if (attachBtn) attachBtn.addEventListener("click", () => { if (fileInput) fileInput.click(); });
if (fileInput) fileInput.addEventListener("change", (e) => {
  const f = e.target.files && e.target.files[0];
  if (f) handleFile(f);
});
if (uploadRemoveBtn) uploadRemoveBtn.addEventListener("click", clearUpload);
$("toggle").addEventListener("click", () => app.classList.toggle("collapsed"));
$("scrim").addEventListener("click", () => app.classList.add("collapsed"));

// start collapsed on small screens
if (window.matchMedia("(max-width:820px)").matches) app.classList.add("collapsed");

boot();
inputEl.focus();
