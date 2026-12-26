/* xnight-v3 — dashboard.
 * Fraîcheur : polling toutes les 3 s, UNIQUEMENT quand l'onglet est visible
 * ET que la fenêtre a le focus. Sinon le polling s'arrête et reprend
 * immédiatement au retour du focus (rafraîchissement instantané).
 */
(function () {
  "use strict";

  const POLL_MS = 3000;
  let pollTimer = null;
  let inflight = false;
  let consecutiveErrors = 0;

  const $ = (id) => document.getElementById(id);
  const STATUS_LABELS = { idle: "repos", working: "travaille", waiting: "en attente", error: "échec" };

  function fmtTime(iso) {
    if (!iso) return "—";
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return "—";
    return d.toLocaleTimeString("fr-FR", { hour12: false });
  }

  function esc(value) {
    return String(value == null ? "" : value)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
  }

  // --- Onglets ---
  function selectTab(name) {
    document.querySelectorAll(".tab").forEach((btn) => {
      const active = btn.dataset.tab === name;
      btn.classList.toggle("active", active);
      btn.setAttribute("aria-selected", active ? "true" : "false");
    });
    $("panel-acquisition").classList.toggle("hidden", name !== "acquisition");
    $("panel-reprise").classList.toggle("hidden", name !== "reprise");
  }
  document.querySelectorAll(".tab").forEach((btn) => {
    btn.addEventListener("click", () => selectTab(btn.dataset.tab));
  });

  // --- Rendu du schéma vivant ---
  function renderModules(modules, groups) {
    const root = $("schema");
    root.innerHTML = "";
    groups.forEach((groupName) => {
      const list = modules.filter((m) => m.group_name === groupName);
      if (!list.length) return;
      const group = document.createElement("div");
      group.className = "schema-group";
      const title = document.createElement("h3");
      title.textContent = groupName;
      group.appendChild(title);
      list.forEach((m) => {
        const tile = document.createElement("div");
        const status = STATUS_LABELS[m.status] ? m.status : "idle";
        tile.className = "module status-" + status;
        tile.dataset.module = m.id;
        tile.dataset.status = status;
        const progressPct = m.progress == null ? null : Math.round(m.progress * 100);
        tile.innerHTML =
          '<div class="module-top"><span class="module-dot"></span>' +
          '<span class="module-label">' + esc(m.label) + "</span></div>" +
          (m.activity ? '<div class="module-activity">' + esc(m.activity) + "</div>" : "") +
          (progressPct != null
            ? '<div class="module-progress"><i style="width:' + progressPct + '%"></i></div>'
            : "");
        group.appendChild(tile);
      });
      root.appendChild(group);
    });
  }

  function renderActivity(modules) {
    const working = modules.filter((m) => m.status === "working" || m.status === "waiting" || m.status === "error");
    const root = $("current-activity");
    if (!working.length) {
      root.className = "muted";
      root.textContent = "Rien ne tourne en ce moment.";
      return;
    }
    root.className = "";
    root.innerHTML = working.map((m) => {
      const pct = m.progress == null ? "" : " — " + Math.round(m.progress * 100) + " %";
      return '<div class="activity-line"><strong>' + esc(m.label) + "</strong> : " +
        esc(m.activity || STATUS_LABELS[m.status]) + esc(pct) +
        ' <span class="muted">(' + esc(fmtTime(m.updated_at)) + ")</span></div>";
    }).join("");
  }

  function renderIpAlert(alert) {
    const el = $("ip-alert");
    if (!alert) { el.classList.add("hidden"); el.innerHTML = ""; return; }
    el.classList.remove("hidden");
    el.innerHTML =
      "<span>⚠ L'adresse IP publique a changé : " + esc(alert.old_ip || "?") + " → " +
      esc(alert.new_ip) + " le " + esc(fmtTime(alert.detected_at)) + ".</span>" +
      '<button class="btn" disabled title="Acquittement disponible à l\'étape 5">J\'ai vu</button>';
  }

  function renderState(state) {
    renderModules(state.modules || [], state.groups || []);
    renderActivity(state.modules || []);
    renderIpAlert(state.ip_alert);
    $("updated-at").textContent = "Mis à jour à " + fmtTime(state.now);
    $("version").textContent = "xnight-v3 " + (state.version || "");
  }

  function setLiveMode(mode, text) {
    const chip = $("live-chip");
    chip.dataset.mode = mode;
    $("live-text").textContent = text;
  }

  async function refresh() {
    if (inflight || !isActive()) return;
    inflight = true;
    try {
      const res = await fetch("/api/state", { cache: "no-store" });
      if (!res.ok) throw new Error("HTTP " + res.status);
      const state = await res.json();
      consecutiveErrors = 0;
      renderState(state);
      setLiveMode("live", "En direct — rafraîchi à " + fmtTime(state.now));
    } catch (err) {
      consecutiveErrors += 1;
      setLiveMode("error", "Serveur injoignable (" + consecutiveErrors + ")");
    } finally {
      inflight = false;
    }
  }

  function isActive() {
    return document.visibilityState === "visible" && document.hasFocus();
  }

  function stopPolling(reason) {
    if (pollTimer !== null) {
      clearInterval(pollTimer);
      pollTimer = null;
    }
    setLiveMode("paused", reason || "En pause — onglet inactif");
  }

  function startPolling() {
    if (!isActive()) { stopPolling(); return; }
    stop();
    pollTimer = setInterval(refresh, POLL_MS);
    refresh();
  }

  // Alias interne pour éviter toute confusion avec window.stop
  function stop() {
    if (pollTimer !== null) {
      clearInterval(pollTimer);
      pollTimer = null;
    }
  }

  function handleActivityChange() {
    if (isActive()) {
      if (pollTimer === null) startPolling();
      else refresh();
    } else {
      stopPolling();
    }
  }

  document.addEventListener("visibilitychange", handleActivityChange);
  window.addEventListener("focus", handleActivityChange);
  window.addEventListener("blur", () => stopPolling("En pause — fenêtre sans focus"));
  window.addEventListener("beforeunload", stop);

  // État initial : on démarre seulement si la page est active
  startPolling();
})();
