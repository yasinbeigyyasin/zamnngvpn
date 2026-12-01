/* ZamnngVPN front-end: talks to the local JSON API served by Python. */
"use strict";

const api = async (method, ...args) => {
  const res = await fetch(`/api/${method}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ args }),
  });
  const data = await res.json().catch(() => ({ ok: false, error: "bad response" }));
  return data;
};

const $ = (id) => document.getElementById(id);

const state = {
  view: "home",
  servers: [],
  selectedId: null,
  status: "disconnected",
  settings: {},
  logsCleared: false,
  lastLogCount: 0,
};

/* ── helpers ─────────────────────────────────────────────────── */

function toast(message, isError = false) {
  const el = $("toast");
  el.textContent = message;
  el.classList.toggle("error", isError);
  el.hidden = false;
  clearTimeout(toast._t);
  toast._t = setTimeout(() => (el.hidden = true), 3800);
}

function fmtDuration(totalSeconds) {
  const s = Math.max(0, totalSeconds | 0);
  const h = String(Math.floor(s / 3600)).padStart(2, "0");
  const m = String(Math.floor((s % 3600) / 60)).padStart(2, "0");
  const sec = String(s % 60).padStart(2, "0");
  return `${h}:${m}:${sec}`;
}

function switchView(view) {
  state.view = view;
  document.querySelectorAll(".nav-item").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.view === view);
  });
  document.querySelectorAll(".view").forEach((sec) => {
    sec.classList.toggle("active", sec.id === `view-${view}`);
  });
  if (view === "logs") refreshLogs();
  if (view === "settings") refreshSettings();
}

/* ── rendering ───────────────────────────────────────────────── */

function renderState(s) {
  state.status = s.status;
  state.servers = s.servers || [];
  if (s.selected_server_id) state.selectedId = s.selected_server_id;
  state.settings = s.settings || state.settings;

  // topbar
  const pill = $("status-pill");
  pill.dataset.status = s.status;
  const labels = {
    connected: "Connected",
    connecting: "Connecting…",
    disconnected: "Disconnected",
    error: "Error",
  };
  $("status-text").textContent = labels[s.status] || s.status;
  $("profile-title").textContent = s.profile
    ? `Profile: ${s.profile.title}`
    : s.profile_error
    ? "Profile: failed to load"
    : "Profile: —";

  // power button
  const power = $("power-btn");
  power.dataset.state = s.status;
  power.disabled = s.status === "connecting";
  $("power-label").textContent =
    s.status === "connected" ? "Disconnect" :
    s.status === "connecting" ? "Connecting" :
    s.status === "error" ? "Retry" : "Connect";

  // current server
  const current = s.current_server;
  if (current) {
    $("current-server-name").textContent = current.name;
    $("current-server-endpoint").textContent = current.endpoint || current.raw;
    $("stat-protocol").textContent =
      current.type === "warp" ? "WireGuard · WARP" : current.type.toUpperCase();
  } else if (state.servers.length) {
    const sel = state.servers.find((x) => x.id === state.selectedId && x.supported)
      || state.servers.find((x) => x.supported);
    $("current-server-name").textContent = sel ? sel.name : "No server selected";
    $("current-server-endpoint").textContent = sel
      ? sel.endpoint
      : "Pick a server, then hit connect";
  } else {
    $("current-server-name").textContent = "No servers";
    $("current-server-endpoint").textContent = "Open Servers and refresh the profile";
  }

  // stats
  $("stat-ip").textContent = s.public_ip || (s.status === "connected" ? "detecting…" : "—");
  $("stat-duration").textContent = fmtDuration(s.uptime_s);
  $("stat-servers").textContent = String(state.servers.length);
  $("stat-auto").textContent = state.settings.auto_connect ? "On" : "Off";

  // error banner
  const banner = $("error-banner");
  if (s.status === "error" && s.error) {
    $("error-text").textContent = s.error;
    banner.hidden = false;
  } else if (s.status !== "error") {
    banner.hidden = true;
  }

  // sidebar core
  const core = s.core || {};
  const dot = $("core-dot");
  if (core.path) {
    dot.className = "dot ok";
    $("core-label").textContent = `core: ${core.source}`;
  } else {
    dot.className = "dot warn";
    $("core-label").textContent = "core: not ready";
  }

  $("server-count").textContent = String(state.servers.length);
  $("app-version").textContent = `v${(s.app && s.app.version) || "0.1.0"}`;

  if (state.view === "servers") renderServers(s);
}

function renderServers(s) {
  const list = $("server-list");
  const servers = s.servers || [];
  $("servers-source").textContent = s.profile_url ? `Source: ${s.profile_url}` : "Source: —";

  if (!servers.length) {
    list.innerHTML = `<div class="empty">${
      s.profile_error
        ? `Could not load profile: ${escapeHtml(s.profile_error)}`
        : "No servers yet — hit Refresh."
    }</div>`;
    return;
  }

  if (!state.selectedId || !servers.some((x) => x.id === state.selectedId)) {
    const first = servers.find((x) => x.supported);
    state.selectedId = first ? first.id : null;
  }

  list.innerHTML = "";
  for (const srv of servers) {
    const item = document.createElement("div");
    item.className =
      "server-item" +
      (srv.id === state.selectedId ? " selected" : "") +
      (srv.supported ? "" : " disabled");

    const badges = [];
    badges.push(`<span class="badge ${srv.type === "warp" ? "warp" : "psiphon"}">${srv.type}</span>`);
    if (srv.chained) badges.push(`<span class="badge chain">chained</span>`);
    if (srv.supported) badges.push(`<span class="badge ok">ready</span>`);

    item.innerHTML = `
      <div class="radio"></div>
      <div class="server-main">
        <div class="server-name">${escapeHtml(srv.name)} ${badges.join(" ")}</div>
        <div class="server-endpoint mono">${escapeHtml(srv.endpoint || "auto")}${
          srv.supported ? "" : " · not supported in this build"
        }</div>
      </div>`;

    if (srv.supported) {
      item.addEventListener("click", () => {
        state.selectedId = srv.id;
        api("save_settings", { selected_server_id: srv.id });
        renderServers(s);
      });
    }
    list.appendChild(item);
  }
}

function renderLogs(lines) {
  if (state.logsCleared && lines.length === state.lastLogCount) return;
  if (lines.length < state.lastLogCount) state.logsCleared = false; // engine reset
  state.lastLogCount = lines.length;
  state.logsCleared = false;
  const box = $("log-box");
  const atBottom = box.scrollTop + box.clientHeight >= box.scrollHeight - 30;
  box.textContent = lines.length ? lines.join("\n") : "—";
  if (atBottom) box.scrollTop = box.scrollHeight;
}

function escapeHtml(str) {
  return String(str)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

/* ── settings view ───────────────────────────────────────────── */

async function refreshSettings() {
  const res = await api("get_settings");
  if (!res.ok) return;
  const st = res.data || res.settings || {};
  $("inp-profile-url").value = st.profile_url || "";
  $("inp-auto").checked = !!st.auto_connect;
  $("warp-info").textContent = st.warp_registered
    ? `Registered ✓  device ${st.warp_device_id || "?"} · ${st.warp_address || ""}${
        st.warp_created_at ? " · " + String(st.warp_created_at).slice(0, 10) : ""
      }`
    : "Not registered yet — it is created automatically on first connect.";
}

async function refreshLogs() {
  const res = await api("get_logs");
  if (res.ok) renderLogs(res.data || []);
}

/* ── actions ─────────────────────────────────────────────────── */

async function toggleConnection() {
  if (state.status === "connected" || state.status === "connecting") {
    const res = await api("disconnect");
    if (!res.ok) toast(res.error || "Disconnect failed", true);
    return;
  }
  const res = await api("connect", state.selectedId || undefined);
  if (!res.ok) toast(res.error || "Connect failed", true);
  else state.logsCleared = false;
}

function bindEvents() {
  document.querySelectorAll(".nav-item").forEach((btn) => {
    btn.addEventListener("click", () => switchView(btn.dataset.view));
  });
  $("power-btn").addEventListener("click", toggleConnection);
  $("error-dismiss").addEventListener("click", () => ($("error-banner").hidden = true));

  $("btn-refresh").addEventListener("click", async () => {
    const btn = $("btn-refresh");
    btn.disabled = true;
    btn.textContent = "⟳ Loading…";
    const res = await api("refresh_servers");
    btn.disabled = false;
    btn.textContent = "⟳ Refresh";
    if (!res.ok) toast(res.error || "Refresh failed", true);
    else {
      toast(`Loaded ${(res.servers || []).length} server(s)`);
      renderState({ ...currentSnapshot, servers: res.servers, profile_error: null });
    }
  });

  $("btn-save-url").addEventListener("click", async () => {
    const url = $("inp-profile-url").value.trim();
    if (!url) return toast("URL is required", true);
    const save = await api("save_settings", { profile_url: url });
    if (!save.ok) return toast(save.error || "Save failed", true);
    const res = await api("refresh_servers", url);
    if (!res.ok) toast(res.error || "Refresh failed", true);
    else toast("Profile URL saved ✓");
  });

  $("inp-auto").addEventListener("change", async () => {
    const res = await api("save_settings", { auto_connect: $("inp-auto").checked });
    if (!res.ok) toast(res.error || "Save failed", true);
    else toast("Auto-connect updated ✓");
  });

  $("btn-reset-warp").addEventListener("click", async () => {
    if (state.status === "connected") return toast("Disconnect before resetting", true);
    const res = await api("reset_warp");
    if (!res.ok) return toast(res.error || "Reset failed", true);
    toast("WARP identity cleared ✓");
    refreshSettings();
  });

  $("btn-clear-logs").addEventListener("click", () => {
    state.logsCleared = true;
    state.lastLogCount = 0;
    $("log-box").textContent = "—";
  });
}

/* ── boot ────────────────────────────────────────────────────── */

let currentSnapshot = {};

async function poll() {
  try {
    const res = await api("get_state");
    if (res.ok !== false) {
      const snapshot = res.data || res;
      currentSnapshot = snapshot;
      renderState(snapshot);
      if (state.view === "logs") {
        const logs = await api("get_logs");
        if (logs.ok) renderLogs(logs.data || []);
      }
    }
  } catch (_) {
    /* server restarting — ignore */
  }
}

async function boot() {
  bindEvents();
  await poll();
  refreshSettings();
  setInterval(poll, 1400);
}

document.addEventListener("DOMContentLoaded", boot);
