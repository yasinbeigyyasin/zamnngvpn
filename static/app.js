/* =============== Zamn VPN frontend =============== */
"use strict";

const $ = (id) => document.getElementById(id);

const state = {
  status: null,
  profiles: [],
  settings: {},
  view: "home",
  busy: false,
};

/* ---------------- helpers ---------------- */
function fmtBytesPerSec(value) {
  const b = Number(value) || 0;
  if (b < 1024) return `${b.toFixed(0)} B/s`;
  const units = ["KB/s", "MB/s", "GB/s"];
  let v = b / 1024;
  let i = 0;
  while (v >= 1024 && i < units.length - 1) {
    v /= 1024;
    i += 1;
  }
  return `${v.toFixed(v >= 100 ? 0 : 1)} ${units[i]}`;
}

function fmtBytes(value) {
  const b = Number(value) || 0;
  if (b < 1024) return `${b} B`;
  const units = ["KB", "MB", "GB", "TB"];
  let v = b / 1024;
  let i = 0;
  while (v >= 1024 && i < units.length - 1) {
    v /= 1024;
    i += 1;
  }
  return `${v.toFixed(v >= 100 ? 0 : 1)} ${units[i]}`;
}

function fmtDuration(seconds) {
  const s = Math.max(0, Math.floor(seconds || 0));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const sec = s % 60;
  const pad = (n) => String(n).padStart(2, "0");
  return h > 0 ? `${h}:${pad(m)}:${pad(sec)}` : `${pad(m)}:${pad(sec)}`;
}

function toast(message, kind = "info", ms = 3400) {
  const box = $("toasts");
  const el = document.createElement("div");
  el.className = `toast ${kind === "ok" ? "ok" : kind === "err" ? "err" : ""}`;
  el.textContent = message;
  box.appendChild(el);
  setTimeout(() => {
    el.style.opacity = "0";
    el.style.transition = "opacity .3s";
    setTimeout(() => el.remove(), 320);
  }, ms);
}

async function api(path, options = {}) {
  const resp = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  let data = null;
  try {
    data = await resp.json();
  } catch (_) {
    /* ignore */
  }
  if (!resp.ok) {
    const message = (data && (data.error || data.message)) || `HTTP ${resp.status}`;
    throw new Error(message);
  }
  return data;
}

/* ---------------- navigation ---------------- */
document.querySelectorAll(".nav-btn").forEach((btn) => {
  btn.addEventListener("click", () => {
    const view = btn.dataset.view;
    state.view = view;
    document.querySelectorAll(".nav-btn").forEach((b) => b.classList.toggle("active", b === btn));
    document.querySelectorAll(".view").forEach((v) => v.classList.remove("active"));
    $(`view-${view}`).classList.add("active");
    if (view === "logs") loadLogs();
    if (view === "settings") renderSettings();
  });
});

/* ---------------- status rendering ---------------- */
const STATE_TEXT = {
  disconnected: ["Disconnected", ""],
  connecting: ["Connecting…", "warn"],
  connected: ["Connected", "ok"],
  disconnecting: ["Disconnecting…", "warn"],
  error: ["Connection error", "bad"],
};

function renderStatus() {
  const st = state.status;
  if (!st) return;

  const [title, cls] = STATE_TEXT[st.state] || [st.state, ""];
  $("stateTitle").textContent = title;
  $("stateTitle").className = `state-title ${cls}`;

  const power = $("powerBtn");
  power.className = `power state-${st.state}`;

  const profile = state.profiles.find((p) => p.id === st.profile_id);
  const selected = profile || state.profiles.find((p) => p.id === state.settings.selected_profile_id);

  if (st.state === "connected") {
    $("stateSub").textContent =
      st.mode === "proxy" ? "System proxy active" : "All device traffic is secured";
    $("stateProfile").textContent = selected ? selected.name : "";
  } else if (st.state === "connecting") {
    $("stateSub").textContent = "Registering WARP · starting core · handshake…";
    $("stateProfile").textContent = selected ? selected.name : "";
  } else if (st.state === "error") {
    $("stateSub").textContent = st.error || "Something went wrong";
    $("stateProfile").textContent = "";
    showError(st.error);
  } else if (st.state === "disconnecting") {
    $("stateSub").textContent = "Closing tunnels…";
  } else {
    $("stateSub").textContent = "Choose a profile and press connect";
    $("stateProfile").textContent = selected ? `Last used: ${selected.name}` : "";
    if (st.error) showError(st.error);
    else hideError();
  }

  if (st.state !== "error") hideError();

  $("durationValue").textContent = st.state === "connected" ? fmtDuration(st.duration) : "—";
  $("modeValue").textContent = st.mode === "proxy" ? "System proxy" : "Full device (TUN)";
  $("modeChip").textContent = st.mode === "proxy" ? "PROXY" : "TUN";

  const t = st.traffic || {};
  $("rateDown").textContent = st.state === "connected" ? fmtBytesPerSec(t.down) : "—";
  $("rateUp").textContent = st.state === "connected" ? fmtBytesPerSec(t.up) : "—";
  $("totalDown").textContent = st.state === "connected" ? fmtBytes(t.total_down) : "—";
  $("totalUp").textContent = st.state === "connected" ? fmtBytes(t.total_up) : "—";

  const ip = st.ip || {};
  $("ipValue").textContent = ip.ip || "—";
  $("locTag").textContent = ip.loc ? `${ip.loc}${ip.colo ? " · " + ip.colo : ""}` : "—";
  $("warpTag").hidden = ip.warp !== "on";
  $("profileValue").textContent = selected ? selected.name : "—";
  $("sourceTag").textContent = `${st.profiles.source} · ${st.profiles.supported} usable`;

  const corePill = $("corePill");
  corePill.classList.remove("ok", "bad");
  if (st.core.available) {
    corePill.classList.add(st.core.running ? "ok" : "");
    $("coreText").textContent = st.core.running ? "core running" : "core ready";
    if (st.core.version) $("aboutCore").textContent = `sing-box ${st.core.version}`;
  } else {
    corePill.classList.add("bad");
    $("coreText").textContent = "core missing";
    $("aboutCore").textContent = "not found";
  }

  $("brandVersion").textContent = `v${st.version}`;
  $("aboutVersion").textContent = st.version;
  $("navProfileCount").textContent = String(st.profiles.supported || 0);

  const sourceBits = [st.profiles.source];
  if (st.profiles.title) sourceBits.unshift(st.profiles.title);
  $("profileSource").textContent = sourceBits.join(" · ");

  if (st.demo) $("modeChip").textContent = "DEMO";
}

function showError(message) {
  if (!message) return;
  $("errorText").textContent = message;
  $("errorBanner").hidden = false;
}
function hideError() {
  $("errorBanner").hidden = true;
}
$("errorDismiss").addEventListener("click", hideError);

/* ---------------- profiles ---------------- */
function renderProfiles() {
  const list = $("profileList");
  const meta = state.profileMeta || {};
  $("profileTitle").textContent = meta.title || "Hiddify WARP subscription";
  const updated = meta.updated_at
    ? new Date(meta.updated_at * 1000).toLocaleString()
    : "never (bundled copy)";
  $("profileUpdated").textContent =
    `source: ${meta.source || "—"} · updated: ${updated}` +
    (meta.error ? ` · ${meta.error}` : "");

  if (!state.profiles.length) {
    list.innerHTML = `<div class="empty">No profiles found in the subscription.</div>`;
    return;
  }

  const selectedId = state.settings.selected_profile_id;
  list.innerHTML = "";

  state.profiles.forEach((p) => {
    const card = document.createElement("div");
    card.className = "profile-card card";
    if (p.id === selectedId) card.classList.add("selected");
    if (!p.supported) card.classList.add("disabled");

    const kindCls = !p.supported ? "off" : p.hops && p.hops.length > 1 ? "chain" : "";
    const kindText = !p.supported ? "unsupported" : p.kind + (p.is_chain ? " chain" : "");

    const chainHtml = (p.hops || [])
      .map(
        (hop, i) =>
          `${i > 0 ? '<span class="chain-arrow">→</span>' : ""}` +
          `<span class="hop-chip">${escapeHtml(hop.name || hop.display_endpoint)}</span>`
      )
      .join("");

    const endpoint = (p.hops || [])
      .map((h) => h.display_endpoint)
      .join("  ·  ");

    card.innerHTML = `
      <span class="pc-check">✓</span>
      <div class="pc-head">
        <span class="pc-name">${escapeHtml(p.name)}</span>
        <span class="pc-kind ${kindCls}">${escapeHtml(kindText)}</span>
      </div>
      ${chainHtml ? `<div class="pc-chain">${chainHtml}</div>` : ""}
      ${endpoint ? `<div class="pc-endpoint">${escapeHtml(endpoint)}</div>` : ""}
      ${p.unsupported_reason ? `<div class="pc-reason">${escapeHtml(p.unsupported_reason)}</div>` : ""}
    `;

    if (p.supported) {
      card.addEventListener("click", () => selectProfile(p.id));
    }
    list.appendChild(card);
  });
}

function escapeHtml(text) {
  return String(text ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

async function selectProfile(id) {
  if (state.busy) return;
  const connected = state.status && state.status.state === "connected";
  state.busy = true;
  try {
    if (connected) {
      // switching while connected: disconnect first, then reconnect
      await api("/api/disconnect", { method: "POST", body: "{}" });
      await waitForState(["disconnected", "error"], 12000);
    }
    await api("/api/settings", {
      method: "POST",
      body: JSON.stringify({ selected_profile_id: id }),
    });
    state.settings.selected_profile_id = id;
    renderProfiles();
    renderStatus();
    toast("Profile selected", "ok");
  } catch (err) {
    toast(err.message, "err");
  } finally {
    state.busy = false;
  }
}

async function refreshProfiles() {
  const buttons = [$("refreshProfiles"), $("refreshProfiles2")];
  buttons.forEach((b) => (b.disabled = true));
  try {
    const result = await api("/api/profiles/refresh", { method: "POST", body: "{}" });
    await loadProfiles();
    toast(`Profile updated (${result.count} entries)`, "ok");
  } catch (err) {
    toast(`Refresh failed: ${err.message}`, "err", 5200);
  } finally {
    buttons.forEach((b) => (b.disabled = false));
  }
}

/* ---------------- power button ---------------- */
$("powerBtn").addEventListener("click", async () => {
  if (state.busy) return;
  const current = state.status && state.status.state;
  if (current === "connecting" || current === "disconnecting") return;
  state.busy = true;
  try {
    if (current === "connected") {
      await api("/api/disconnect", { method: "POST", body: "{}" });
      await waitForState(["disconnected", "error"], 15000);
      toast("Disconnected", "ok");
    } else {
      const selected = state.settings.selected_profile_id;
      await api("/api/connect", {
        method: "POST",
        body: JSON.stringify(selected ? { profile_id: selected } : {}),
      });
      const reached = await waitForState(["connected", "error"], 40000);
      if (reached === "connected") toast("Connected — traffic is secured", "ok");
      else if (reached === "error") toast(state.status.error || "Connection failed", "err", 6000);
    }
  } catch (err) {
    toast(err.message, "err");
  } finally {
    state.busy = false;
    await refreshStatus();
  }
});

function waitForState(targets, timeoutMs) {
  return new Promise((resolve) => {
    const started = Date.now();
    const tick = async () => {
      try {
        await refreshStatus();
        const current = state.status && state.status.state;
        if (targets.includes(current)) return resolve(current);
      } catch (_) {
        /* retry */
      }
      if (Date.now() - started > timeoutMs) return resolve("timeout");
      setTimeout(tick, 600);
    };
    tick();
  });
}

/* ---------------- settings ---------------- */
function renderSettings() {
  const s = state.settings;
  document.querySelectorAll('input[name="mode"]').forEach((input) => {
    input.checked = input.value === (s.mode || "tun");
  });
  $("autostartToggle").checked = !!s.autostart;
  $("configUrl").value = s.config_url || "";
  $("supportLink").href = (state.profileMeta || {})["support-url"] || "#";
  $("webLink").href = (state.profileMeta || {})["profile-web-page-url"] || "#";
}

document.querySelectorAll('input[name="mode"]').forEach((input) => {
  input.addEventListener("change", async () => {
    if (!input.checked) return;
    try {
      await api("/api/settings", {
        method: "POST",
        body: JSON.stringify({ mode: input.value }),
      });
      state.settings.mode = input.value;
      toast("Mode saved — applied on next connect", "ok");
      refreshStatus();
    } catch (err) {
      toast(err.message, "err");
    }
  });
});

$("autostartToggle").addEventListener("change", async (event) => {
  try {
    await api("/api/settings", {
      method: "POST",
      body: JSON.stringify({ autostart: event.target.checked }),
    });
    state.settings.autostart = event.target.checked;
    toast(event.target.checked ? "Will start with Windows" : "Autostart disabled", "ok");
  } catch (err) {
    toast(err.message, "err");
    event.target.checked = !event.target.checked;
  }
});

$("saveSettings").addEventListener("click", async () => {
  try {
    await api("/api/settings", {
      method: "POST",
      body: JSON.stringify({ config_url: $("configUrl").value.trim() }),
    });
    state.settings.config_url = $("configUrl").value.trim();
    toast("Settings saved", "ok");
  } catch (err) {
    toast(err.message, "err");
  }
});

$("refreshProfiles").addEventListener("click", refreshProfiles);
$("refreshProfiles2").addEventListener("click", refreshProfiles);

$("resetWarp").addEventListener("click", async () => {
  if (!confirm("Re-register the WARP device? The old identity will be discarded.")) return;
  $("resetWarp").disabled = true;
  try {
    const result = await api("/api/warp/reset", { method: "POST", body: "{}" });
    if (result.ok) toast("New WARP device registered", "ok");
    else throw new Error(result.error || "registration failed");
  } catch (err) {
    toast(`Re-register failed: ${err.message}`, "err", 6000);
  } finally {
    $("resetWarp").disabled = false;
  }
});

/* ---------------- logs ---------------- */
async function loadLogs() {
  try {
    const data = await api("/api/log");
    $("coreLog").textContent = (data.core || []).join("\n") || "—";
    $("appLog").textContent = (data.app || []).join("\n") || "—";
  } catch (err) {
    $("coreLog").textContent = `error: ${err.message}`;
  }
}
$("reloadLogs").addEventListener("click", loadLogs);

/* ---------------- data loading ---------------- */
async function refreshStatus() {
  state.status = await api("/api/status");
  renderStatus();
}

async function loadProfiles() {
  const data = await api("/api/profiles");
  state.profiles = data.profiles || [];
  state.profileMeta = data;
  renderProfiles();
}

async function loadSettings() {
  state.settings = await api("/api/settings");
  renderSettings();
}

async function loadBootstrap() {
  try {
    await Promise.all([refreshStatus(), loadProfiles(), loadSettings()]);
  } catch (err) {
    toast(`Cannot reach the VPN backend: ${err.message}`, "err", 8000);
  }
}

/* ---------------- polling ---------------- */
async function poll() {
  try {
    await refreshStatus();
    const st = state.status && state.status.state;
    if (st === "connected" || st === "connecting") {
      // profiles may arrive after startup refresh
      if (!state.profiles.length) await loadProfiles();
    }
  } catch (_) {
    /* server briefly unavailable */
  }
}

loadBootstrap();
setInterval(poll, 1500);
