/* Hermes Session Manager — Frontend JS */

// ── State ──
let state = {
  sessions: [],
  currentSessionId: null,
  currentMessages: [],     // original messages from server
  trimmedIndices: new Set(), // indices removed by user
  filteredQuery: "",
  sortBy: "date",          // date | name | model
  sortDir: "desc",         // asc | desc
  searchResults: null,     // {session_id: match_count} from FTS search
};

// ── DOM refs ──
const $ = (sel) => document.querySelector(sel);
const $$ = (sel) => document.querySelectorAll(sel);

// ── Init ──
async function init() {
  await loadSessions();
  updateSortButtons();
}

async function loadSessions() {
  const list = $("#session-list");
  list.innerHTML = '<div class="loading">Loading sessions...</div>';
  try {
    const res = await fetch("/api/sessions");
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    state.sessions = await res.json();
  } catch (e) {
    list.innerHTML = `<div class="loading" style="color:var(--danger)">Error: ${escHtml(e.message)}</div>`;
    return;
  }
  $("#session-count").textContent = state.sessions.length;
  renderSessionList();
}

// ── Sort ──

function toggleSort(field) {
  if (state.sortBy === field) {
    // Toggle direction
    state.sortDir = state.sortDir === "desc" ? "asc" : "desc";
  } else {
    state.sortBy = field;
    // Sensible defaults: date=desc, name=asc, model=asc
    state.sortDir = (field === "date") ? "desc" : "asc";
  }
  updateSortButtons();
  renderSessionList();
}

function updateSortButtons() {
  $$(".sort-btn").forEach(btn => {
    const field = btn.dataset.sort;
    const isActive = field === state.sortBy;
    btn.classList.toggle("active", isActive);
    btn.classList.toggle("desc", isActive && state.sortDir === "desc");
    btn.classList.toggle("asc", isActive && state.sortDir === "asc");
    const arrow = btn.querySelector(".arrow");
    if (isActive) {
      arrow.textContent = state.sortDir === "desc" ? "▼" : "▲";
    } else {
      arrow.textContent = "";
    }
  });
}

function sortSessions(list) {
  const dir = state.sortDir === "desc" ? -1 : 1;
  const by = state.sortBy;

  return [...list].sort((a, b) => {
    let va, vb;
    if (by === "date") {
      va = a.session_start || a.last_updated || "";
      vb = b.session_start || b.last_updated || "";
    } else if (by === "name") {
      va = (a.session_name || a.session_id || "").toLowerCase();
      vb = (b.session_name || b.session_id || "").toLowerCase();
    } else if (by === "model") {
      va = (a.model || "").toLowerCase();
      vb = (b.model || "").toLowerCase();
    }
    if (va < vb) return -1 * dir;
    if (va > vb) return 1 * dir;
    return 0;
  });
}

// ── Render ──

function renderSessionList() {
  const list = $("#session-list");
  const q = state.filteredQuery.toLowerCase();
  const sr = state.searchResults;  // null = no FTS search active

  let filtered = state.sessions;

  if (sr !== null && Object.keys(sr).length > 0) {
    // FTS search active: only show sessions with matches in messages
    filtered = state.sessions.filter(s => sr.hasOwnProperty(s.session_id));
  } else if (q && sr === null) {
    // Short query (< 2 chars): fallback to title/ID search
    filtered = state.sessions.filter(s =>
      s.session_id.toLowerCase().includes(q) ||
      (s.model && s.model.toLowerCase().includes(q)) ||
      (s.session_name && s.session_name.toLowerCase().includes(q)) ||
      (s.preview && s.preview.toLowerCase().includes(q))
    );
  }
  // If sr is {} (empty object, FTS returned nothing), filtered stays as all sessions... 
  // Actually, show "no results" instead
  if (sr !== null && Object.keys(sr).length === 0 && q.length >= 2) {
    filtered = [];
  }

  // Apply sort
  filtered = sortSessions(filtered);

  if (filtered.length === 0) {
    const msg = (sr !== null && q.length >= 2) 
      ? `No sessions contain "${state.filteredQuery.trim()}" in their messages`
      : "No sessions found";
    list.innerHTML = `<div class="loading">${escHtml(msg)}</div>`;
    return;
  }

  const currentId = state.currentSessionId;

  list.innerHTML = filtered.map(s => {
    const sid = s.session_id;
    // Strip redundant "session_" prefix for display
    const displayId = sid.startsWith("session_") ? sid.slice(8) : sid;
    const origSid = s.original_session_id || "";
    const active = sid === currentId ? " active" : "";
    const date = s.session_start ? formatDate(s.session_start) : "";
    const size = formatSize(s.file_size || 0);
    const preview = s.preview || "";
    const nameLabel = s.session_name ? ` · ${escHtml(s.session_name)}` : "";
    const dbOnly = s.db_only ? '<span class="sess-db-badge" title="DB-only — no JSON file">DB</span>' : "";
    // Show match count badge when FTS search is active
    const matchCount = (sr && sr[sid]) ? sr[sid] : 0;
    const matchBadge = matchCount > 0 ? `<span class="sess-match-badge">${matchCount} hits</span>` : "";

    return `
      <div class="session-item${active}" data-sid="${escAttr(sid)}" onclick="selectSession('${escAttr(sid)}')">
        <button class="sess-delete-btn" title="Delete session" onclick="deleteSession('${escAttr(sid)}', event)">✕</button>
        <div class="sess-id">${escHtml(displayId)}${nameLabel} ${dbOnly}</div>
        ${origSid ? `<div class="sess-orig">forked from ${escHtml(origSid)}</div>` : ""}
        <div class="sess-meta">
          <span class="sess-model">${escHtml(s.model || "?")}</span>
          <span>${s.message_count || 0} msgs</span>
          <span>${size}</span>
          ${date ? `<span>${date}</span>` : ""}
          ${matchBadge}
        </div>
        ${preview ? `<div class="sess-preview" title="${escAttr(preview)}">${escHtml(preview)}</div>` : ""}
      </div>`;
  }).join("");
}

function filterSessions() {
  state.filteredQuery = $("#search").value;
  debounceSearch();
}

let searchDebounceTimer = null;
function debounceSearch() {
  clearTimeout(searchDebounceTimer);
  const q = state.filteredQuery.trim();
  if (q.length < 2) {
    state.searchResults = null;
    renderSessionList();
    return;
  }
  // Show searching state
  searchDebounceTimer = setTimeout(async () => {
    try {
      const res = await fetch(`/api/search?q=${encodeURIComponent(q)}`);
      const data = await res.json();
      if (data.sessions) {
        // Build lookup: short_id -> match_count, also full_id -> match_count
        const map = {};
        for (const s of data.sessions) {
          map[s.session_id] = s.matches;
          map[`session_${s.session_id}`] = s.matches;
        }
        state.searchResults = map;
      } else {
        state.searchResults = {};
      }
    } catch (e) {
      state.searchResults = {};
    }
    renderSessionList();
  }, 250);
}

async function deleteSession(sid, event) {
  event.stopPropagation();
  if (!confirm(`Delete session "${sid}"?\n\nThis removes the JSON file and database entry. This cannot be undone.`)) {
    return;
  }
  try {
    const res = await fetch("/api/delete", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ session_id: sid }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
    showToast(`🗑 Deleted: ${sid}`, "success");
    // Clear right panel if we deleted the active session
    if (state.currentSessionId === sid) {
      state.currentSessionId = null;
      state.currentMessages = [];
      state.trimmedIndices = new Set();
      $("#chat-container").innerHTML = '<div class="empty-state"><div class="empty-icon">📂</div><p>Select a session from the left panel</p></div>';
      $("#chat-title").textContent = "💬 Select a session";
      $("#message-count").classList.add("hidden");
      $("#save-btn").classList.add("hidden");
    }
    await loadSessions();
  } catch (e) {
    showToast(`❌ Delete failed: ${e.message}`, "error");
  }
}

async function selectSession(sid) {
  // Update active state in list
  state.currentSessionId = sid;
  state.currentMessages = [];
  state.trimmedIndices = new Set();

  // Highlight in sidebar
  $$(".session-item").forEach(el => {
    el.classList.toggle("active", el.dataset.sid === sid);
  });

  // Show loading
  const chat = $("#chat-container");
  chat.innerHTML = '<div class="loading" style="padding:40px">Loading messages...</div>';

  try {
    const res = await fetch(`/api/session?id=${encodeURIComponent(sid)}`);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = await res.json();
    state.currentMessages = data.messages || [];

    // Update header
    $("#chat-title").textContent = `💬 ${sid}`;
    $("#message-count").textContent = `${state.currentMessages.length} msgs`;
    $("#message-count").classList.remove("hidden");
    $("#save-btn").classList.remove("hidden");
  } catch (e) {
    chat.innerHTML = `<div class="empty-state"><div class="empty-icon">❌</div><p>Failed to load session</p><p class="sub">${escHtml(e.message)}</p></div>`;
    return;
  }

  renderMessages();
}

function renderMessages() {
  const chat = $("#chat-container");
  const msgs = state.currentMessages;
  const trimmed = state.trimmedIndices;

  if (msgs.length === 0) {
    chat.innerHTML = '<div class="empty-state"><div class="empty-icon">📭</div><p>No messages in this session</p></div>';
    $("#message-count").textContent = "0 msgs";
    return;
  }

  const activeCount = msgs.length - trimmed.size;
  $("#message-count").textContent = `${activeCount} / ${msgs.length} msgs`;

  chat.innerHTML = msgs.map((msg, i) => {
    const isTrimmed = trimmed.has(i);
    const role = msg.role || "unknown";
    const roleClass = role === "user" ? "user" : "assistant";
    const label = role === "user" ? "YOU" : "AI";
    const labelCls = role === "user" ? "user-label" : "assistant-label";
    const content = msg.content || "";

    return `
      <div class="msg-row ${roleClass}${isTrimmed ? " trimmed" : ""}" data-idx="${i}">
        <span class="msg-role ${labelCls}">${label}</span>
        <div class="msg-bubble">
          <button class="trim-btn" title="Remove this message" onclick="toggleTrim(${i}, event)">✕</button>
          <button class="trim-above-btn" title="Remove all messages above this one" onclick="trimAbove(${i}, event)">▲</button>
          <button class="trim-after-btn" title="Remove all messages below this one" onclick="trimAfter(${i}, event)">▼</button>
          ${escHtml(content)}
        </div>
        <span class="restore-hint" onclick="toggleTrim(${i}, event)">↩ Restore</span>
      </div>`;
  }).join("");

  // Scroll to bottom
  chat.scrollTop = chat.scrollHeight;
}

function toggleTrim(idx, event) {
  event.stopPropagation();
  if (state.trimmedIndices.has(idx)) {
    state.trimmedIndices.delete(idx);
  } else {
    state.trimmedIndices.add(idx);
  }
  renderMessages();
}

function trimAfter(idx, event) {
  event.stopPropagation();
  // Trim every message AFTER this index (not including idx itself)
  for (let i = idx + 1; i < state.currentMessages.length; i++) {
    state.trimmedIndices.add(i);
  }
  renderMessages();
}

function trimAbove(idx, event) {
  event.stopPropagation();
  // Trim every message ABOVE this index (not including idx itself)
  for (let i = 0; i < idx; i++) {
    state.trimmedIndices.add(i);
  }
  renderMessages();
}

// ── Save Dialog ──

function showSaveDialog() {
  const kept = state.currentMessages.length - state.trimmedIndices.size;
  const removed = state.trimmedIndices.size;
  $("#trim-count").textContent = `${kept} messages kept (${removed} removed)`;
  $("#session-name").value = "";
  $("#save-overlay").classList.remove("hidden");
  setTimeout(() => $("#session-name").focus(), 100);
}

function closeSaveDialog(event) {
  if (event && event.target !== $("#save-overlay")) return;
  $("#save-overlay").classList.add("hidden");
}

async function doSave() {
  const name = $("#session-name").value.trim();
  const btn = $("#btn-confirm-save");
  btn.disabled = true;
  btn.textContent = "Saving...";

  // Build trimmed message list
  const messages = state.currentMessages.filter((_, i) => !state.trimmedIndices.has(i));

  try {
    const res = await fetch("/api/save", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        name: name,
        messages: messages,
        source_session_id: state.currentSessionId,
      }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);

    $("#save-overlay").classList.add("hidden");
    showToast(`✅ Saved! New session: ${data.session_id}`, "success");

    // Reload session list to show new session
    await loadSessions();
  } catch (e) {
    showToast(`❌ Save failed: ${e.message}`, "error");
  } finally {
    btn.disabled = false;
    btn.textContent = "Save";
  }
}

// ── Toast ──

let toastTimer;
function showToast(msg, type) {
  const el = $("#toast");
  el.textContent = msg;
  el.className = `toast ${type}`;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.add("hidden"), 3000);
}

// ── Helpers ──

function escHtml(s) {
  if (!s) return "";
  s = String(s);
  return s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}

function escAttr(s) {
  if (!s) return "";
  s = String(s);
  return s.replace(/&/g, "&amp;").replace(/"/g, "&quot;").replace(/'/g, "&#39;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}

function formatDate(iso) {
  if (!iso) return "";
  try {
    const d = new Date(iso);
    const m = d.getMonth() + 1;
    const day = d.getDate();
    const h = d.getHours().toString().padStart(2, "0");
    const min = d.getMinutes().toString().padStart(2, "0");
    return `${m}/${day} ${h}:${min}`;
  } catch {
    return "";
  }
}

function formatSize(bytes) {
  if (!bytes || bytes === 0) return "0B";
  if (bytes < 1024) return bytes + "B";
  if (bytes < 1024 * 1024) return (bytes / 1024).toFixed(1) + "KB";
  return (bytes / (1024 * 1024)).toFixed(1) + "MB";
}

// ── Keyboard shortcuts ──
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") {
    if (!$("#save-overlay").classList.contains("hidden")) {
      closeSaveDialog();
    }
  }
  if (e.key === "Enter" && !$("#save-overlay").classList.contains("hidden")) {
    doSave();
  }
});

// ── Start ──
init();
