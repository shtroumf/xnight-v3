/* xnight-v3 — dashboard « console d'opérations ».
 * Fraîcheur : polling toutes les 3 s quand l'onglet est visible et la fenêtre active,
 * ralenti (12 s) quand la fenêtre perd le focus, arrêté quand l'onglet est masqué.
 * Bouton Pause/Reprendre pour figer l'affichage. Les temps écoulés défilent chaque seconde.
 */
(function () {
  "use strict";

  const POLL_MS = 3000;
  const SLOW_POLL_MS = 12000;
  let pollTimer = null;
  let inflight = false;
  let consecutiveErrors = 0;
  let lastSuccessAt = 0;
  let manualPaused = false;
  let liveMode = "paused";
  let lastState = null;

  const $ = (id) => document.getElementById(id);
  const STATUS_LABELS = { idle: "repos", working: "travaille", waiting: "en attente", error: "échec" };
  const MODULE_ICONS = {
    telechargement: "download", synchro_fusion: "layers", verification: "check", publication: "film",
    reparation: "wrench", renommage: "wrench", inspection_plex: "search", catalogue: "database",
    tmdb: "search", pre_examen: "search", ecoute_langue: "activity", planificateur: "calendar",
    plex_search: "search", orchestrateur: "clock", veille_ip: "activity", passerelle_panel: "activity",
  };
  const PRIMARY_ORDER = [
    "telechargement", "reparation", "synchro_fusion", "verification", "publication",
    "inspection_plex", "renommage", "pre_examen", "ecoute_langue", "tmdb", "catalogue",
    "planificateur", "plex_search", "veille_ip", "orchestrateur", "passerelle_panel",
  ];
  const NIGHT_STAGES = [
    { key: "plex_check", label: "Plex" },
    { key: "prepare", label: "Préparation" },
    { key: "probe", label: "Examen" },
    { key: "download", label: "Téléchargement" },
    { key: "analyze", label: "Analyse" },
    { key: "merge", label: "Fusion" },
    { key: "verify", label: "Vérification" },
    { key: "publish", label: "Publication" },
  ];

  function fmtTime(iso) {
    if (!iso) return "—";
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return "—";
    return d.toLocaleTimeString("fr-FR", { hour12: false });
  }

  function fmtClock(ms) {
    const d = new Date(ms);
    if (Number.isNaN(d.getTime())) return "—";
    return d.toLocaleTimeString("fr-FR", { hour12: false });
  }

  function fmtDuration(ms) {
    if (ms == null || !isFinite(ms) || ms < 0) ms = 0;
    const total = Math.floor(ms / 1000);
    if (total < 60) return total + " s";
    const min = Math.floor(total / 60);
    const sec = total % 60;
    if (min < 60) return min + " min " + String(sec).padStart(2, "0") + " s";
    const h = Math.floor(min / 60);
    const rem = min % 60;
    if (h < 24) return h + " h " + String(rem).padStart(2, "0") + " min";
    const days = Math.floor(h / 24);
    return days + " j " + (h % 24) + " h " + String(rem).padStart(2, "0") + " min";
  }

  function esc(value) {
    return String(value == null ? "" : value)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
  }

  function icon(name) {
    return '<svg class="icon" aria-hidden="true"><use href="#i-' + name + '"></use></svg>';
  }

  function parseLogLine(line) {
    const raw = String(line == null ? "" : line);
    const m = /^(\d{4}-\d{2}-\d{2})[ T](\d{2}:\d{2}:\d{2})(?:[,.]\d+)?\s+(DEBUG|INFO|WARNING|ERROR|CRITICAL)\s+(\S+)\s+[—-]\s+([\s\S]*)$/.exec(raw);
    if (!m) return { date: "", time: "", level: "info", logger: "", msg: raw };
    return { date: m[1], time: m[2], level: m[3].toLowerCase(), logger: m[4], msg: m[5] };
  }

  function showToast(message, kind) {
    const region = $("toast-region");
    if (!region) return;
    const el = document.createElement("div");
    el.className = "toast " + (kind || "info");
    el.textContent = message;
    region.appendChild(el);
    setTimeout(() => { if (el.parentNode) el.parentNode.removeChild(el); }, 4500);
  }

  // --- Onglets (clavier : flèches, Début, Fin) ---
  let activeTab = "acquisition";
  function tabButtons() { return Array.prototype.slice.call(document.querySelectorAll(".tab")); }
  function selectTab(name) {
    activeTab = name;
    tabButtons().forEach((btn) => {
      const active = btn.dataset.tab === name;
      btn.classList.toggle("active", active);
      btn.setAttribute("aria-selected", active ? "true" : "false");
      btn.tabIndex = active ? 0 : -1;
    });
    $("panel-acquisition").classList.toggle("hidden", name !== "acquisition");
    $("panel-reprise").classList.toggle("hidden", name !== "reprise");
    $("panel-catalogue").classList.toggle("hidden", name !== "catalogue");
    $("panel-logs").classList.toggle("hidden", name !== "logs");
    hideModuleTooltip();
    if (name === "catalogue") {
      loadCatalogue();
    } else {
      $("catalog-menu").classList.add("hidden");
    }
    if (name === "logs") {
      loadLogs();
    }
  }
  tabButtons().forEach((btn, idx, all) => {
    btn.addEventListener("click", () => selectTab(btn.dataset.tab));
    btn.addEventListener("keydown", (ev) => {
      let next = -1;
      if (ev.key === "ArrowRight") next = (idx + 1) % all.length;
      else if (ev.key === "ArrowLeft") next = (idx - 1 + all.length) % all.length;
      else if (ev.key === "Home") next = 0;
      else if (ev.key === "End") next = all.length - 1;
      if (next >= 0) {
        ev.preventDefault();
        all[next].focus();
        selectTab(all[next].dataset.tab);
      }
    });
  });

  // --- Rendu du schéma vivant (mis à jour en place, focus conservé) ---
  let tooltipModuleId = null;
  let moduleCache = {};
  let moduleRefs = {};
  let schemaBuiltKey = "";

  function buildModuleTooltip(m) {
    const status = STATUS_LABELS[m.status] ? m.status : "idle";
    let html = '<div class="mt-head"><strong>' + esc(m.label) + '</strong>' +
      '<span class="mt-status mt-status-' + status + '">' + esc(STATUS_LABELS[status]) + "</span></div>";
    if (m.group_name) html += '<div class="mt-group">' + esc(m.group_name) + "</div>";
    if (m.description) html += '<p class="mt-desc">' + esc(m.description) + "</p>";
    const examples = m.examples || [];
    if (examples.length) {
      html += '<div class="mt-section"><div class="mt-title">Exemples</div><ul class="mt-list">' +
        examples.map((e) => "<li>" + esc(e) + "</li>").join("") + "</ul></div>";
    }
    if (m.how) {
      html += '<div class="mt-section"><div class="mt-title">Comment le logiciel arrive ici</div>' +
        '<p class="mt-text">' + esc(m.how) + "</p></div>";
    }
    const now = [];
    if (m.activity) now.push("Activité : " + m.activity);
    if (m.progress != null) now.push("Progression : " + Math.round(m.progress * 100) + " %");
    if (m.started_at && (status === "working" || status === "waiting")) {
      now.push("Actif depuis : " + fmtDuration(Date.now() - new Date(m.started_at).getTime()));
    }
    if (m.updated_at) now.push("Mis à jour : " + fmtTime(m.updated_at));
    if (now.length) {
      html += '<div class="mt-section"><div class="mt-title">En ce moment</div>' +
        '<p class="mt-text">' + esc(now.join(" · ")) + "</p></div>";
    }
    if (status === "error") {
      html += '<div class="mt-section mt-error"><div class="mt-title">Détail de l\'erreur</div>' +
        '<p class="mt-text">' + esc(m.error_detail || m.activity || "Aucun détail enregistré.") + "</p>";
      if (m.error_hint) html += '<p class="mt-hint">Piste : ' + esc(m.error_hint) + "</p>";
      html += "</div>";
    }
    return html;
  }

  function positionModuleTooltip(tile, ev) {
    const tip = $("module-tooltip");
    if (!tip) return;
    const margin = 12;
    let x;
    let y;
    const hasPointer = ev && typeof ev.clientX === "number" && typeof ev.clientY === "number" &&
      (ev.clientX || ev.clientY);
    if (hasPointer) {
      x = ev.clientX + 16;
      y = ev.clientY + 16;
    } else {
      const r = tile.getBoundingClientRect();
      x = r.left;
      y = r.bottom + 8;
    }
    const tr = tip.getBoundingClientRect();
    if (x + tr.width > window.innerWidth - margin) {
      x = Math.max(margin, window.innerWidth - tr.width - margin);
    }
    if (y + tr.height > window.innerHeight - margin) {
      const anchorY = hasPointer ? ev.clientY : tile.getBoundingClientRect().top;
      const above = anchorY - tr.height - 12;
      y = above >= margin ? above : Math.max(margin, window.innerHeight - tr.height - margin);
    }
    tip.style.left = Math.round(x) + "px";
    tip.style.top = Math.round(y) + "px";
  }

  function showModuleTooltip(m, tile, ev) {
    const tip = $("module-tooltip");
    if (!tip || !m) return;
    tooltipModuleId = m.id;
    tip.innerHTML = buildModuleTooltip(m);
    tip.classList.remove("hidden");
    positionModuleTooltip(tile, ev);
  }

  function hideModuleTooltip() {
    tooltipModuleId = null;
    const tip = $("module-tooltip");
    if (tip) {
      tip.classList.add("hidden");
      tip.innerHTML = "";
    }
  }

  function bindModuleTooltip(tile, moduleId) {
    tile.tabIndex = 0;
    tile.addEventListener("mouseenter", (ev) => {
      const m = moduleCache[moduleId];
      if (m) showModuleTooltip(m, tile, ev);
    });
    tile.addEventListener("focus", () => {
      const m = moduleCache[moduleId];
      if (m) showModuleTooltip(m, tile, null);
    });
    tile.addEventListener("mouseleave", hideModuleTooltip);
    tile.addEventListener("blur", hideModuleTooltip);
  }

  function buildModuleTile(m) {
    const tile = document.createElement("div");
    tile.dataset.module = m.id;
    const top = document.createElement("div");
    top.className = "module-top";
    const dot = document.createElement("span");
    dot.className = "module-dot";
    dot.setAttribute("aria-hidden", "true");
    const label = document.createElement("span");
    label.className = "module-label";
    label.textContent = m.label;
    const state = document.createElement("span");
    state.className = "module-state";
    top.appendChild(dot);
    top.appendChild(label);
    top.appendChild(state);
    const activity = document.createElement("div");
    activity.className = "module-activity";
    activity.hidden = true;
    const progress = document.createElement("div");
    progress.className = "module-progress";
    progress.setAttribute("role", "progressbar");
    progress.setAttribute("aria-valuemin", "0");
    progress.setAttribute("aria-valuemax", "100");
    progress.hidden = true;
    const bar = document.createElement("i");
    progress.appendChild(bar);
    tile.appendChild(top);
    tile.appendChild(activity);
    tile.appendChild(progress);
    bindModuleTooltip(tile, m.id);
    moduleRefs[m.id] = { tile, state, activity, progress, bar };
    return tile;
  }

  function renderModules(modules, groups) {
    moduleCache = {};
    modules.forEach((m) => { moduleCache[m.id] = m; });
    const root = $("schema");
    const key = (groups || []).join("|") + "::" + modules.map((m) => m.id).join(",");
    if (schemaBuiltKey !== key) {
      root.innerHTML = "";
      moduleRefs = {};
      (groups || []).forEach((groupName) => {
        const list = modules.filter((m) => m.group_name === groupName);
        if (!list.length) return;
        const group = document.createElement("div");
        group.className = "schema-group";
        const title = document.createElement("h3");
        title.textContent = groupName;
        group.appendChild(title);
        list.forEach((m) => group.appendChild(buildModuleTile(m)));
        root.appendChild(group);
      });
      schemaBuiltKey = key;
    }
    modules.forEach((m) => {
      const ref = moduleRefs[m.id];
      if (!ref) return;
      const status = STATUS_LABELS[m.status] ? m.status : "idle";
      ref.tile.className = "module status-" + status;
      ref.tile.dataset.status = status;
      ref.tile.setAttribute("aria-label", m.label + " — " + (m.activity || STATUS_LABELS[status]) +
        " (survol ou focus pour le détail)");
      ref.state.textContent = STATUS_LABELS[status];
      if (m.activity) {
        ref.activity.textContent = m.activity;
        ref.activity.hidden = false;
      } else {
        ref.activity.textContent = "";
        ref.activity.hidden = true;
      }
      if (m.progress != null) {
        const pct = Math.round(m.progress * 100);
        ref.progress.hidden = false;
        ref.progress.setAttribute("aria-valuenow", String(pct));
        ref.progress.setAttribute("aria-label", "Progression : " + pct + " %");
        ref.bar.style.width = pct + "%";
      } else {
        ref.progress.hidden = true;
        ref.bar.style.width = "0%";
      }
    });
    if (tooltipModuleId) {
      const tip = $("module-tooltip");
      const m = moduleCache[tooltipModuleId];
      const ref = moduleRefs[tooltipModuleId];
      if (!m || !ref || !tip || tip.classList.contains("hidden")) {
        hideModuleTooltip();
      } else {
        const oldRect = tip.getBoundingClientRect();
        tip.innerHTML = buildModuleTooltip(m);
        const newRect = tip.getBoundingClientRect();
        const margin = 12;
        const x = Math.min(oldRect.left, Math.max(margin, window.innerWidth - newRect.width - margin));
        const y = Math.min(oldRect.top, Math.max(margin, window.innerHeight - newRect.height - margin));
        tip.style.left = Math.round(Math.max(margin, x)) + "px";
        tip.style.top = Math.round(Math.max(margin, y)) + "px";
      }
    }
  }

  // --- Centre de contrôle : état réel en cours ---
  const LIVE = {
    now: null, iconUse: null, title: null, activity: null, progress: null,
    bar: null, pct: null, elapsed: null, extra: null, pipeline: null, modules: null,
  };
  function initLiveRefs() {
    LIVE.now = $("live-now");
    LIVE.iconUse = document.querySelector("#live-now-icon use");
    LIVE.title = $("live-now-title");
    LIVE.activity = $("live-now-activity");
    LIVE.progress = $("live-now-progress");
    LIVE.bar = $("live-now-bar");
    LIVE.progressBar = $("live-now-progressbar");
    LIVE.pct = $("live-now-pct");
    LIVE.elapsed = $("live-now-elapsed");
    LIVE.extra = $("live-now-extra");
    LIVE.pipeline = $("live-pipeline");
    LIVE.modules = $("current-activity");
  }
  initLiveRefs();

  function pickPrimary(active) {
    let i;
    for (i = 0; i < PRIMARY_ORDER.length; i++) {
      const m = active.find((x) => x.id === PRIMARY_ORDER[i] && x.status === "working");
      if (m) return m;
    }
    for (i = 0; i < PRIMARY_ORDER.length; i++) {
      const m = active.find((x) => x.id === PRIMARY_ORDER[i]);
      if (m) return m;
    }
    return active[0] || null;
  }

  function renderLiveNow(state) {
    if (!LIVE.now) return;
    const modules = state.modules || [];
    const active = modules.filter((m) => m.status === "working" || m.status === "waiting");
    const errors = modules.filter((m) => m.status === "error");
    const repair = state.repair || {};
    const queue = repair.queue || {};
    const qRunning = (queue.running || []).length;
    const qPending = (queue.pending || []).length;
    const settings = state.settings || {};
    let mode = "idle";
    let iconName = "check";
    let title = "Tout est prêt — aucun travail en cours";
    let activity = "Plan du dimanche " + (settings.sunday_start || "22:00") + "–" +
      (settings.sunday_end || "00:55") + " · nuit quotidienne à " + (settings.night_time || "01:00") + ".";
    let progress = null;
    let since = null;
    const extra = [];

    if (active.length) {
      const m = pickPrimary(active);
      mode = m.status === "waiting" ? "waiting" : "busy";
      iconName = MODULE_ICONS[m.id] || (mode === "waiting" ? "clock" : "activity");
      title = (m.label || m.id);
      activity = m.activity || (mode === "waiting" ? "En attente…" : "Travail en cours…");
      if (m.progress != null) progress = Math.max(0, Math.min(1, Number(m.progress)));
      if (mode === "busy" && m.started_at) since = m.started_at;
      if (active.length > 1) extra.push((active.length - 1) + " autre(s) module(s) actif(s)");
      if (qRunning || qPending) extra.push("File réparations : " + (qRunning ? "1 en cours, " : "") + qPending + " en attente");
    } else if (qRunning || qPending) {
      mode = "busy";
      iconName = "wrench";
      title = "File de réparations";
      activity = (qRunning ? "1 action en cours, " : "") + qPending + " en attente";
      extra.push("Le worker exécute les actions une par une.");
    } else if (errors.length) {
      const e = errors[0];
      mode = "error";
      iconName = "alert";
      title = "Échec signalé — " + (e.label || e.id);
      const detail = String(e.error_detail || e.activity || "Aucun détail enregistré.");
      activity = detail.split("\n")[0];
      extra.push("Survolez le module pour le détail et la piste de correction.");
      if (errors.length > 1) extra.push(errors.length + " modules en échec");
    } else if (repair.job_running) {
      mode = "busy";
      iconName = "activity";
      title = "Une tâche est en cours…";
      activity = "Le serveur exécute un travail en arrière-plan.";
    }

    LIVE.now.dataset.state = mode;
    if (LIVE.iconUse) LIVE.iconUse.setAttribute("href", "#i-" + iconName);
    if (LIVE.title.textContent !== title) LIVE.title.textContent = title;
    if (LIVE.activity.textContent !== activity) LIVE.activity.textContent = activity;
    if (progress != null) {
      const pct = Math.round(progress * 100);
      LIVE.progress.classList.remove("hidden");
      LIVE.progressBar.setAttribute("aria-valuenow", String(pct));
      LIVE.bar.style.width = pct + "%";
      LIVE.pct.textContent = pct + " %";
    } else {
      LIVE.progress.classList.add("hidden");
      LIVE.bar.style.width = "0%";
      LIVE.progressBar.setAttribute("aria-valuenow", "0");
      LIVE.pct.textContent = "";
    }
    if (since) {
      LIVE.elapsed.hidden = false;
      LIVE.elapsed.dataset.since = since;
      LIVE.elapsed.dataset.prefix = "Actif depuis ";
      LIVE.elapsed.textContent = "Actif depuis " + fmtDuration(Date.now() - new Date(since).getTime());
    } else {
      LIVE.elapsed.hidden = true;
      LIVE.elapsed.textContent = "";
      delete LIVE.elapsed.dataset.since;
    }
    LIVE.extra.textContent = extra.join(" · ");
    renderPipeline((state.acquisition || {}).active_run);
  }

  function renderPipeline(run) {
    if (!LIVE.pipeline) return;
    if (!run) {
      LIVE.pipeline.classList.add("hidden");
      LIVE.pipeline.innerHTML = "";
      return;
    }
    const done = {};
    (run.steps_done || []).forEach((k) => { done[k] = true; });
    let currentKey = null;
    for (let i = 0; i < NIGHT_STAGES.length; i++) {
      if (!done[NIGHT_STAGES[i].key]) { currentKey = NIGHT_STAGES[i].key; break; }
    }
    const doneCount = NIGHT_STAGES.filter((s) => done[s.key]).length;
    const titleTxt = (run.forced ? "Forçage en cours" : "Nuit en cours") + " — " +
      (run.title || "?") + (run.year ? " (" + run.year + ")" : "");
    let html = '<div class="pipeline-head"><span class="pipeline-title">' + esc(titleTxt) + "</span>" +
      '<span class="pipeline-elapsed"><span class="live-elapsed" data-since="' + esc(run.started_at || "") +
      '" data-prefix="Depuis "></span> · ' + doneCount + "/" + NIGHT_STAGES.length + " étapes</span></div>" +
      '<ol class="pipeline-steps">';
    NIGHT_STAGES.forEach((stage) => {
      let cls = "todo";
      let marker = "·";
      let sr = "";
      if (done[stage.key]) {
        cls = "done";
        marker = icon("check");
        sr = '<span class="sr-only">terminé : </span>';
      } else if (stage.key === currentKey) {
        cls = "current";
        marker = icon("play");
        sr = '<span class="sr-only">en cours : </span>';
      }
      html += '<li class="pipeline-step ' + cls + '"' + (stage.key === currentKey ? ' aria-current="step"' : "") +
        '><span class="step-marker" aria-hidden="true">' + marker + "</span>" +
        "<span>" + sr + esc(stage.label) + "</span></li>";
    });
    html += "</ol>";
    LIVE.pipeline.innerHTML = html;
    LIVE.pipeline.classList.remove("hidden");
  }

  function renderActivity(modules) {
    const root = $("current-activity");
    if (!root) return;
    const active = modules.filter((m) => m.status === "working" || m.status === "waiting");
    const primary = pickPrimary(active);
    // Le module principal est déjà affiché dans le bandeau « Ce qui se passe maintenant ».
    const list = modules.filter((m) => (m.status === "working" || m.status === "waiting" || m.status === "error") &&
      (!primary || m.id !== primary.id || m.status === "error"));
    if (!list.length) {
      root.hidden = true;
      root.innerHTML = "";
      return;
    }
    root.hidden = false;
    root.innerHTML = list.map((m) => {
      const pct = m.progress == null ? "" : '<span class="lm-pct">' + Math.round(m.progress * 100) + " %</span>";
      const elapsed = (m.started_at && (m.status === "working" || m.status === "waiting"))
        ? '<span class="live-elapsed lm-time" data-since="' + esc(m.started_at) + '"></span>' : "";
      return '<div class="live-module-row status-' + esc(m.status) + '">' +
        '<span class="module-dot" aria-hidden="true"></span>' +
        "<strong>" + esc(m.label || m.id) + "</strong>" +
        '<span class="lm-activity">' + esc(m.activity || STATUS_LABELS[m.status]) + "</span>" +
        pct + elapsed + "</div>";
    }).join("");
  }

  function renderLiveFeed(lines) {
    const root = $("live-feed");
    if (!root) return;
    const list = (lines || []).slice(0, 10);
    if (!list.length) {
      if (root.dataset.key !== "empty") {
        root.dataset.key = "empty";
        root.innerHTML = '<li class="feed-empty">Aucun événement récent dans le journal.</li>';
      }
      return;
    }
    const key = list.join("\n");
    if (root.dataset.key === key) return;
    root.dataset.key = key;
    root.innerHTML = list.map((line) => {
      const p = parseLogLine(line);
      const lvl = p.level || "info";
      return '<li class="feed-item feed-' + esc(lvl) + '">' +
        '<time class="feed-time">' + esc(p.time || "—") + "</time>" +
        '<span class="feed-level">' + esc(lvl.toUpperCase()) + "</span>" +
        '<span class="feed-msg">' + esc(p.msg) + "</span></li>";
    }).join("");
  }

  function renderIpAlert(alert) {
    const el = $("ip-alert");
    if (!el) return;
    if (!alert) {
      el.classList.add("hidden");
      el.innerHTML = "";
      el.dataset.alertId = "";
      return;
    }
    if (el.dataset.alertId === String(alert.id) && !el.classList.contains("hidden")) return;
    el.dataset.alertId = String(alert.id);
    el.classList.remove("hidden");
    el.innerHTML =
      '<div class="alert-body">' + icon("alert") + "<span>L'adresse IP publique a changé : " +
      esc(alert.old_ip || "?") + " → " + esc(alert.new_ip) + " le " + esc(fmtTime(alert.detected_at)) +
      ". Les travaux continuent normalement.</span></div>" +
      '<button class="btn" id="ip-ack-btn" type="button" data-event="' + esc(alert.id) + '">J\'ai vu</button>';
  }

  const WISH_STATUS = { active: "actif", placed: "planifié", satisfied: "déjà dans Plex", cancelled: "annulé" };

  let wishesCacheKey = "";
  function renderWishes(wishes) {
    const list = wishes || [];
    const root = $("wishes-list");
    const key = JSON.stringify(list);
    if (key === wishesCacheKey) return;
    wishesCacheKey = key;
    if (!list.length) {
      root.innerHTML = '<p class="muted">Aucun souhait pour l\'instant.</p>';
      return;
    }
    root.innerHTML = list.map((w) => {
      const st = WISH_STATUS[w.status] || w.status;
      const cancel = w.status === "active"
        ? '<button class="btn wish-cancel-btn" type="button" data-id="' + esc(w.id) + '">Annuler le souhait</button>' : "";
      const meta = [w.year, w.vote_average != null ? "TMDB " + Number(w.vote_average).toFixed(1) + "/10" : "", w.last_reason || ""].filter(Boolean).join(" · ");
      return '<div class="wish-item"><div><strong>' + esc(w.title || "?") + '</strong> <span class="badge">' +
        esc(st) + '</span><div class="meta">' + esc(meta) + "</div></div>" + cancel + "</div>";
    }).join("");
  }

  let forcedCacheKey = "";
  function renderForced(acq) {
    const root = $("forced-runs");
    const list = (acq && acq.forced_runs) || [];
    if (!root) return;
    const key = JSON.stringify(list);
    if (key === forcedCacheKey) return;
    forcedCacheKey = key;
    if (!list.length) { root.innerHTML = ""; return; }
    root.innerHTML = '<h3 class="subhead">Derniers forçages</h3><div class="nights-list">' + list.map((n) => {
      const lbl = NIGHT_LABELS[n.status] || n.status;
      return '<div class="night-row status-' + esc(n.status) + '"><div><span class="badge">' + esc(lbl) +
        "</span> <span class=\"night-title-line\">" + esc(n.title || "?") + (n.year ? " (" + esc(n.year) + ")" : "") +
        '</span> <span class="muted">' + esc(fmtTime(n.finished_at || n.started_at)) + "</span></div>" +
        '<div class="fiche-line">' + esc(n.reason || "") + "</div></div>";
    }).join("") + "</div>";
  }

  const NIGHT_LABELS = { success: "Publié", failed: "Échec", already_present: "Déjà dans Plex", empty: "Nuit vide", in_progress: "En cours" };
  const DAYS_FR = ["dimanche", "lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi"];

  function parseYmd(s) {
    const p = String(s || "").split("-").map(Number);
    return new Date(p[0], (p[1] || 1) - 1, p[2] || 1);
  }
  function addDays(d, n) {
    const c = new Date(d.getTime());
    c.setDate(c.getDate() + n);
    return c;
  }
  function ymd(d) {
    const m = String(d.getMonth() + 1).padStart(2, "0");
    const day = String(d.getDate()).padStart(2, "0");
    return d.getFullYear() + "-" + m + "-" + day;
  }
  function dayLabel(ymdStr) {
    const d = parseYmd(ymdStr);
    return { name: DAYS_FR[d.getDay()], date: String(d.getDate()).padStart(2, "0") + "/" + String(d.getMonth() + 1).padStart(2, "0") };
  }

  function ficheHtml(e) {
    const pe = e.pre_exam || {};
    const m = pe.measured || {};
    const ex = pe.extracts || [];
    const frCount = ex.filter((x) => x.language === "fr" && x.has_speech && (x.language_probability || 0) >= 0.6).length;
    const note = e.vote_average != null ? Number(e.vote_average).toFixed(1) + "/10 (" + Number(e.vote_count || 0).toLocaleString("fr-FR") + " votes)" : "note inconnue";
    const rel = e.release_date ? "sorti le " + esc(e.release_date) : "";
    const res = m.height ? (m.height >= 1080 ? "1080p ou mieux" : m.height + "p") + " mesuré" : "résolution mesurée ?";
    const bitrate = m.bitrate_kbps ? " à " + (m.bitrate_kbps / 1000).toFixed(1) + " Mb/s" : "";
    const audio = m.audio_tracks != null ? " · audio : " + m.audio_tracks + " piste(s)" : "";
    const subs = m.subtitle_tracks ? " · sous-titres : " + m.subtitle_tracks : "";
    const lang = frCount >= 2 ? "langue vérifiée française (" + frCount + " extraits concluants)" : "langue non prouvée";
    return (
      '<div class="fiche-line">Note TMDB <strong>' + esc(note) + "</strong>" + (rel ? " · " + rel : "") + "</div>" +
      '<div class="fiche-line">Panel : <strong>' + esc(e.quality_label || "?") + " n° " + esc(e.stream_id) + "</strong> déclaré FR</div>" +
      '<div class="fiche-line">Pré-examen : ' + esc(res) + esc(bitrate) + esc(audio) + esc(subs) + " · " + esc(lang) + "</div>" +
      '<div class="fiche-line"><span class="badge vf">VF prouvée</span> ' +
      '<span class="badge ' + (e.is_animation ? "anime" : "") + '">' + (e.is_animation ? "Animation → Anime/" : "Film → Movies/") + "</span></div>"
    );
  }

  let planCacheKey = "";
  const planSelectValues = {};
  function renderPlan(acq) {
    const plan = (acq && acq.plan) || [];
    const spares = (acq && acq.spares) || [];
    const weekStart = acq && acq.week_start;
    const root = $("plan");
    const meta = $("plan-meta");
    const sparesWrap = $("spares-wrap");
    const sparesRoot = $("spares");
    if (!weekStart) {
      if (planCacheKey !== "empty") {
        planCacheKey = "empty";
        root.className = "empty-block";
        root.textContent = "Le plan de la semaine apparaîtra ici dimanche soir (22:00 → 00:55).";
        meta.textContent = "";
        sparesWrap.classList.add("hidden");
        sparesRoot.innerHTML = "";
      }
      return;
    }
    const planKey = JSON.stringify([weekStart, acq.plan_status || "", plan, spares]);
    if (planKey === planCacheKey) return;
    planCacheKey = planKey;
    const byDate = {};
    plan.forEach((e) => { byDate[e.day_date] = e; });
    const monday = parseYmd(weekStart);
    meta.dataset.weekStart = weekStart;
    meta.textContent = "Semaine du lundi " + dayLabel(weekStart).date + (acq.plan_status ? " — " + acq.plan_status : "");
    root.className = "plan-grid";
    const todayStr = ymd(new Date());
    let html = "";
    for (let i = 0; i < 7; i++) {
      const d = addDays(monday, i);
      const ds = ymd(d);
      const lbl = dayLabel(ds);
      const e = byDate[ds];
      const today = ds === todayStr;
      if (!e) {
        html += '<div class="day-card empty' + (today ? " today" : "") + '"><div class="day-head"><span class="day-name">' + lbl.name +
          '</span><span class="day-date">' + lbl.date + (today ? ' <span class="badge today-tag">aujourd\'hui</span>' : "") +
          '</span></div><div class="fiche-line">Nuit vide — aucun candidat retenu au plancher / au pré-examen. Aucun téléchargement.</div></div>';
        continue;
      }
      let select = "";
      if (spares.length) {
        const chosen = planSelectValues[ds] != null ? String(planSelectValues[ds]) : "";
        const opts = spares.map((s) => '<option value="' + s.position + '"' +
          (String(s.position) === chosen ? " selected" : "") + ">" + esc(s.title + " (" + s.year + ")") + "</option>").join("");
        select = '<div class="replace-row"><label class="sr-only" for="replace-' + ds + '">Suppléante pour ' + lbl.name + ' ' + lbl.date + '</label>' +
          '<select id="replace-' + ds + '" data-day="' + ds + '">' + opts +
          '</select><button class="btn replace-btn" type="button" data-day="' + ds + '">Remplacer</button></div>';
      }
      html += '<div class="day-card' + (today ? " today" : "") + '" data-date="' + ds + '"><div class="day-head"><span class="day-name">' + lbl.name +
        '</span><span class="day-date">' + lbl.date + (today ? ' <span class="badge today-tag">aujourd\'hui</span>' : "") +
        '</span></div><div class="film-title">' + esc(e.title) + " (" + esc(e.year) + ")</div>" +
        ficheHtml(e) + select + "</div>";
    }
    root.innerHTML = html;
    if (spares.length) {
      sparesWrap.classList.remove("hidden");
      sparesRoot.innerHTML = spares.map((s) => {
        return '<div class="spare-card"><div class="film-title">' + esc(s.title) + " (" + esc(s.year) + ") — suppléante n°" + esc(s.position) +
          "</div>" + ficheHtml(s) + "</div>";
      }).join("");
    } else {
      sparesWrap.classList.add("hidden");
      sparesRoot.innerHTML = "";
    }
  }

  $("plan").addEventListener("change", (ev) => {
    const sel = ev.target.closest("select[data-day]");
    if (sel) planSelectValues[sel.dataset.day] = sel.value;
  });

  $("plan").addEventListener("click", async (ev) => {
    const btn = ev.target.closest(".replace-btn");
    if (!btn) return;
    const day = btn.dataset.day;
    const sel = $("plan").querySelector('select[data-day="' + day + '"]');
    if (!sel) return;
    const weekStart = ($("plan-meta").dataset.weekStart || (lastState && lastState.acquisition && lastState.acquisition.week_start));
    btn.disabled = true;
    btn.setAttribute("aria-busy", "true");
    try {
      const res = await fetch("/api/plan/replace", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ week_start: weekStart, day_date: day, spare_position: Number(sel.value) }),
      });
      const data = await res.json();
      if (!res.ok || !data.ok) throw new Error(data.error || ("HTTP " + res.status));
      renderState(data);
      showToast("Film remplacé par la suppléante.", "success");
    } catch (err) {
      const card = btn.closest(".day-card");
      let note = card && card.querySelector(".replace-error");
      if (!note && card) {
        note = document.createElement("div");
        note.className = "fiche-line replace-error";
        card.appendChild(note);
      }
      if (note) note.textContent = "Remplacement impossible : " + err.message;
      showToast("Remplacement impossible : " + err.message, "error");
    } finally {
      btn.disabled = false;
      btn.removeAttribute("aria-busy");
    }
  });

  let nightsCacheKey = "";
  function renderNights(acq) {
    const list = (acq && acq.last_nights) || [];
    const root = $("last-nights");
    const key = JSON.stringify(list);
    if (key === nightsCacheKey) return;
    nightsCacheKey = key;
    if (!list.length) {
      root.className = "empty-block";
      root.textContent = "Aucune nuit enregistrée pour l'instant.";
      return;
    }
    root.className = "";
    root.innerHTML = '<div class="nights-list">' + list.map((n) => {
      const lbl = NIGHT_LABELS[n.status] || n.status;
      const title = n.title ? n.title + (n.year ? " (" + n.year + ")" : "") : "—";
      const extra = n.delme_path && n.status === "failed"
        ? '<div class="fiche-line">Fichier raté conservé dans : ' + esc(n.delme_path) + "</div>" : "";
      return '<div class="night-row status-' + esc(n.status) + '"><div><span class="badge">' + esc(lbl) + "</span> " +
        '<strong>' + esc(n.night_date) + "</strong> — " + esc(title) + "</div>" +
        '<div class="fiche-line">' + esc(n.reason || "") + "</div>" + extra + "</div>";
    }).join("") + "</div>";
  }

  const GESTURE_LABELS = {
    improve_video: "Améliorer l'image (garder mes pistes)",
    improve_audio: "Améliorer le son français",
    add_fr_audio: "Greffer la piste française",
    add_fr_subs: "Greffer les sous-titres FR/EN",
    add_vo: "Ajouter la version originale",
    relabel: "Réétiqueter les langues (écoute)",
    assemble: "Assembler les meilleures pistes",
  };

  function lineHtml(ln) {
    const audio = ln.audio || [];
    const subs = ln.subtitles || [];
    const audioTxt = audio.length
      ? audio.map((a) => (a.language || "?") + " " + (a.channels || "?") + " ch " + (a.codec || "")).join(" · ")
      : "aucune piste audio";
    const subTxt = subs.length
      ? subs.map((s) => (s.language || "?") + (s.forced ? " forcé" : "")).join(" · ")
      : "aucun sous-titre";
    const cases = ln.cases || [];
    const signals = ln.signals || [];
    const buttons = [];
    cases.forEach((c) => {
      if (c.gesture && GESTURE_LABELS[c.gesture] && c.candidate) {
        buttons.push('<button class="btn gesture-btn" type="button" data-rk="' + esc(ln.rating_key) + '" data-gesture="' + esc(c.gesture) + '">' + esc(GESTURE_LABELS[c.gesture]) + "</button>");
      }
    });
    signals.forEach((c) => {
      if (c.gesture && GESTURE_LABELS[c.gesture] && c.candidate) {
        buttons.push('<button class="btn gesture-btn" type="button" data-rk="' + esc(ln.rating_key) + '" data-gesture="' + esc(c.gesture) + '">' + esc(GESTURE_LABELS[c.gesture]) + "</button>");
      }
    });
    if (ln.status === "améliorable") {
      buttons.push('<button class="btn gesture-btn" type="button" data-rk="' + esc(ln.rating_key) + '" data-gesture="assemble">' + esc(GESTURE_LABELS.assemble) + "</button>");
      buttons.push('<button class="btn gesture-btn" type="button" data-rk="' + esc(ln.rating_key) + '" data-gesture="relabel">' + esc(GESTURE_LABELS.relabel) + "</button>");
    }
    if (ln.status === "signalé") {
      buttons.push('<button class="btn gesture-btn" type="button" data-rk="' + esc(ln.rating_key) + '" data-gesture="relabel">' + esc(GESTURE_LABELS.relabel) + "</button>");
    }
    const resultData = ln.result || {};
    let result = "";
    if (ln.result_status) {
      const stCls = ln.result_status === "success" ? "success" : (ln.result_status === "failed" ? "failed" : "running");
      const ic = ln.result_status === "success" ? icon("check") : (ln.result_status === "failed" ? icon("x") : icon("clock"));
      result = '<div class="result-line ' + esc(stCls) + '">' + ic + "<span>" + esc(ln.result_message || "") + "</span></div>" +
        (ln.result_status === "failed" && resultData.delme_path
          ? '<div class="fiche-line">Fichiers et explication conservés dans : ' + esc(resultData.delme_path) + "</div>"
          : "");
    }
    return '<div class="repair-line ' + esc(ln.status === "améliorable" ? "ameliorable" : "signale") +
      (ln.result_status ? " result-" + esc(ln.result_status) : "") + '">' +
      '<div class="repair-head"><span class="repair-title">' + esc(ln.plex_title || ln.original_title || "?") + " (" + esc(ln.year || "?") + ")</span>" +
      '<span class="badge">' + esc(ln.library || "") + " · " + esc(ln.status || "") + "</span></div>" +
      '<div class="repair-meta">' + esc(ln.local_path || ln.file_path || "") + "</div>" +
      '<div class="repair-meta">Actuel : ' + esc(ln.width || "?") + "×" + esc(ln.height || "?") + " · " + esc(ln.bitrate_kbps || "?") +
      " kb/s · audio : " + esc(audioTxt) + " · sous-titres : " + esc(subTxt) + "</div>" +
      (cases.length ? '<ul class="case-list">' + cases.map((c) => "<li>" + esc(c.label) + "</li>").join("") + "</ul>" : "") +
      (signals.length ? '<div class="signal-title">Signalé (à toi de juger) :</div><ul class="case-list signal">' + signals.map((c) => "<li>" + esc(c.label) + "</li>").join("") + "</ul>" : "") +
      '<div class="repair-actions">' + buttons.join("") + "</div>" + result + "</div>";
  }

  let repairHasRun = false;
  let repairStamp = null;
  let repairPageOffset = 0;
  let repairPageLimit = 50;
  let repairRequestSeq = 0;
  let repairDebounce = null;
  let repairSortKey = "status";
  let repairSortDir = "asc";
  const REPAIR_SORT_DEFAULT_DIR = {
    status: "asc", title: "asc", year: "desc", library: "asc", reason: "asc",
    resolution: "desc", bitrate: "desc", audio: "desc", channels: "desc",
    subs: "desc", result: "asc",
  };

  function updateRepairSortDirLabel() {
    const btn = $("repair-sort-dir");
    if (btn) btn.textContent = repairSortDir === "asc" ? "Croissant" : "Décroissant";
  }

  function repairQueryString(offset) {
    const params = [];
    const add = (key, value) => {
      const v = value == null ? "" : String(value).trim();
      if (v !== "") params.push(key + "=" + encodeURIComponent(v));
    };
    add("q", $("repair-filter-name").value);
    add("status", $("repair-filter-status").value);
    add("reason", $("repair-filter-reason").value);
    add("resolution", $("repair-filter-resolution").value);
    add("library", $("repair-filter-library").value);
    add("result", $("repair-filter-result").value);
    add("year_min", $("repair-filter-year-min").value);
    add("year_max", $("repair-filter-year-max").value);
    add("audio_min", $("repair-filter-audio-min").value);
    add("channels_min", $("repair-filter-channels-min").value);
    add("subs_min", $("repair-filter-subs-min").value);
    add("sort", repairSortKey);
    add("dir", repairSortDir);
    add("offset", offset);
    add("limit", repairPageLimit);
    return params.join("&");
  }

  async function loadRepairLines() {
    if (!repairHasRun) return;
    const seq = ++repairRequestSeq;
    const offset = repairPageOffset;
    try {
      const res = await fetch("/api/repair/lines?" + repairQueryString(offset), { cache: "no-store" });
      let data = {};
      try { data = await res.json(); } catch (e) { data = {}; }
      if (!res.ok) throw new Error(data.detail || data.error || ("HTTP " + res.status));
      if (seq !== repairRequestSeq) return;
      const total = data.total || 0;
      const allTotal = data.all_total || 0;
      if (total > 0 && offset >= total) {
        const pages = Math.max(1, Math.ceil(total / repairPageLimit));
        repairPageOffset = (pages - 1) * repairPageLimit;
        return loadRepairLines();
      }
      const lines = data.lines || [];
      const page = total ? Math.floor(offset / repairPageLimit) + 1 : 1;
      const pages = Math.max(1, Math.ceil(total / repairPageLimit));
      $("repair-page").textContent = "page " + page + " / " + pages;
      $("repair-prev").disabled = offset <= 0;
      $("repair-next").disabled = offset + repairPageLimit >= total;
      let countTxt = total ? ((offset + 1) + "–" + (offset + lines.length) + " sur " + total + " film(s)") : "0 film";
      if (allTotal > total) countTxt += " — filtre sur " + allTotal;
      $("repair-filter-count").textContent = countTxt;
      if (!lines.length) {
        $("repair-lines").innerHTML = '<div class="empty-block" style="margin-top:.6rem">' +
          (allTotal ? "Aucun film ne correspond aux filtres." : "Aucun film améliorable ni signalé (ou inspection encore en cours).") + "</div>";
      } else {
        $("repair-lines").innerHTML = '<div class="repair-list">' + lines.map(lineHtml).join("") + "</div>";
      }
    } catch (err) {
      if (seq !== repairRequestSeq) return;
      $("repair-lines").innerHTML = '<div class="result-line failed">' + icon("alert") +
        "<span>Chargement des films impossible : " + esc(err.message) + "</span></div>";
    }
  }

  function reloadRepairLines(delay) {
    if (repairDebounce) clearTimeout(repairDebounce);
    repairDebounce = setTimeout(() => { repairDebounce = null; loadRepairLines(); }, delay || 0);
  }

  let renameAll = [];
  let renameStamp = null;
  let renameSelected = new Set();
  let renamePage = 0;
  let renamePageSize = 50;
  let renameFetchSeq = 0;
  let renameBusy = false;
  let renameBusyRendered = null;

  function renameNormText(value) {
    return String(value == null ? "" : value)
      .normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase();
  }

  function renameFilteredProposals() {
    const q = renameNormText($("rename-filter-name").value.trim());
    const status = $("rename-filter-status").value;
    return renameAll.filter((r) => {
      if (status && r.status !== status) return false;
      if (q) {
        const hay = renameNormText([r.old_name, r.new_name, r.original_title, r.library].join(" "));
        if (hay.indexOf(q) === -1) return false;
      }
      return true;
    });
  }

  function renameIsCollision(r) {
    return r.status === "failed" && String(r.message || "").indexOf("existe déjà") !== -1;
  }

  function renameIsSelectable(r) {
    return r.status === "proposed" || renameIsCollision(r);
  }

  function renamePageRows() {
    const all = renameFilteredProposals();
    const start = renamePage * renamePageSize;
    return { all, rows: all.slice(start, start + renamePageSize), start };
  }

  function renderRenameList() {
    if (!$("rename-list")) return;
    const filtered = renameFilteredProposals();
    const total = filtered.length;
    const pages = Math.max(1, Math.ceil(total / renamePageSize));
    if (renamePage >= pages) renamePage = pages - 1;
    if (renamePage < 0) renamePage = 0;
    const start = renamePage * renamePageSize;
    const rows = filtered.slice(start, start + renamePageSize);
    const selectableFiltered = filtered.filter(renameIsSelectable);
    let selectedProposed = 0;
    let selectedCollisions = 0;
    renameAll.forEach((r) => {
      if (!renameSelected.has(String(r.rating_key))) return;
      if (r.status === "proposed") selectedProposed += 1;
      else if (renameIsCollision(r)) selectedCollisions += 1;
    });
    const selectedCount = selectedProposed + selectedCollisions;

    $("rename-page").textContent = "page " + (total ? renamePage + 1 : 1) + " / " + pages;
    $("rename-prev").disabled = renamePage <= 0;
    $("rename-next").disabled = renamePage >= pages - 1;
    $("rename-list-count").textContent = total
      ? ((start + 1) + "–" + (start + rows.length) + " sur " + total + " proposition(s)") : "0 proposition";
    $("rename-selected-count").textContent = selectedCount + " sélectionné(s) — " +
      selectedProposed + " à renommer, " + selectedCollisions + " doublon(s)";
    $("rename-apply-selected").disabled = renameBusy || !selectedProposed;
    $("rename-apply-selected").textContent = renameBusy ? "Traitement en cours…"
      : ("Renommer la sélection" + (selectedProposed ? " (" + selectedProposed + ")" : ""));
    $("rename-merge-selected").disabled = renameBusy || !selectedCollisions;
    $("rename-merge-selected").textContent = "Fusionner les doublons" +
      (selectedCollisions ? " (" + selectedCollisions + ")" : "");
    $("rename-select-filtered").disabled = renameBusy || !selectableFiltered.length;
    $("rename-select-filtered").textContent = "Tout sélectionner (" + selectableFiltered.length + ")";
    $("rename-clear-selection").disabled = !selectedCount;

    const pageSelectable = rows.filter(renameIsSelectable);
    const pageSelected = pageSelectable.filter((r) => renameSelected.has(String(r.rating_key))).length;
    const pageBox = $("rename-select-page");
    pageBox.disabled = renameBusy || !pageSelectable.length;
    pageBox.checked = pageSelectable.length > 0 && pageSelected === pageSelectable.length;
    pageBox.indeterminate = pageSelected > 0 && pageSelected < pageSelectable.length;

    if (!total) {
      $("rename-list").innerHTML = '<div class="empty-block" style="margin-top:.6rem">Aucune proposition ne correspond aux filtres.</div>';
      return;
    }
    $("rename-list").innerHTML = rows.map((r) => {
      const coll = renameIsCollision(r);
      const st = r.status === "proposed" ? "" : '<span class="rename-status-' + esc(r.status) + '">' +
        esc(coll ? "doublon — destination existante" : r.status) + (r.message ? " — " + esc(r.message) : "") + "</span>";
      const checked = renameSelected.has(String(r.rating_key)) ? " checked" : "";
      const check = renameIsSelectable(r)
        ? '<input type="checkbox" class="rename-check" data-rk="' + esc(r.rating_key) + '"' + checked + (renameBusy ? " disabled" : "") + ' aria-label="Sélectionner ' + esc(r.old_name || "") + '">'
        : '<span class="rename-check-empty" aria-hidden="true"></span>';
      let btn = "";
      if (r.status === "proposed" && !renameBusy) {
        btn = '<button class="btn rename-apply-btn" data-rk="' + esc(r.rating_key) + '" type="button">Renommer</button>';
      } else if (coll && !renameBusy) {
        btn = '<button class="btn rename-merge-btn" data-rk="' + esc(r.rating_key) + '" type="button" title="Fusionner les deux fichiers en un MKV (meilleure vidéo, pistes audio et sous-titres)">Fusionner les doublons</button>';
      }
      return '<div class="rename-item"><div class="rename-names">' + check +
        '<span class="old">' + esc(r.old_name) + '</span> → <span class="new">' + esc(r.new_name) + "</span> " + st +
        '</div><div>' + btn + "</div></div>";
    }).join("");
  }

  async function loadRenameProposals() {
    const seq = ++renameFetchSeq;
    try {
      const res = await fetch("/api/repair/renames", { cache: "no-store" });
      let data = {};
      try { data = await res.json(); } catch (e) { data = {}; }
      if (!res.ok) throw new Error(data.error || ("HTTP " + res.status));
      if (seq !== renameFetchSeq) return;
      renameAll = data.proposals || [];
      const selectableKeys = new Set(renameAll.filter(renameIsSelectable).map((r) => String(r.rating_key)));
      Array.from(renameSelected).forEach((k) => { if (!selectableKeys.has(k)) renameSelected.delete(k); });
      renderRenameList();
    } catch (err) {
      if (seq !== renameFetchSeq) return;
      $("rename-list").innerHTML = '<div class="result-line failed">' + icon("alert") +
        "<span>Chargement des renommages impossible : " + esc(err.message) + "</span></div>";
    }
  }

  function renderActivityBanner(state) {
    const el = $("activity-banner");
    const txt = $("activity-banner-text");
    if (!el || !txt) return;
    const modules = state.modules || [];
    const active = modules.filter((m) => m.status === "working" || m.status === "waiting");
    const errors = modules.filter((m) => m.status === "error");
    const queue = (state.repair || {}).queue || {};
    const qRunning = (queue.running || []).length;
    const qPending = (queue.pending || []).length;
    let mode = "idle";
    let text = "Prêt — aucun travail en cours.";
    if (active.length) {
      const m = pickPrimary(active);
      const label = (m.label || m.id) + (m.activity ? " — " + m.activity : "") +
        (m.progress != null ? " (" + Math.round(m.progress * 100) + " %)" : "");
      const extra = [];
      if (active.length > 1) extra.push(active.length + " modules actifs");
      if (qRunning || qPending) extra.push("file réparations : " + (qRunning ? "1 en cours, " : "") + qPending + " en attente");
      text = "En cours : " + label + (extra.length ? " · " + extra.join(" · ") : "");
      mode = m.status === "waiting" ? "waiting" : "busy";
    } else if (qRunning || qPending) {
      text = "File de réparations : " + (qRunning ? "1 action en cours, " : "") + qPending + " en attente";
      mode = "busy";
    } else if (state.repair && state.repair.job_running) {
      text = "Une tâche est en cours…";
      mode = "busy";
    } else if (errors.length) {
      const e = errors[0];
      text = "Échec signalé : " + (e.label || e.id) + (e.activity ? " — " + e.activity : "") +
        " (détail au survol du module ou dans l'onglet Logs)";
      mode = "error";
    }
    if (el.dataset.state !== mode) el.dataset.state = mode;
    if (txt.textContent !== text) txt.textContent = text;
  }

  function renderRepair(repair, modules) {
    const run = repair.last_inspection;
    const counts = repair.counts || {};
    const total = repair.total_lines || 0;
    const summary = $("repair-summary");
    const busy = !!repair.job_running;
    repairHasRun = !!run;
    $("inspect-btn").disabled = busy;
    $("rename-prepare-btn").disabled = busy;
    $("repair-toolbar").classList.toggle("hidden", !run || !total);
    if (!run) {
      repairStamp = null;
      summary.className = "empty-block";
      summary.textContent = "Aucune inspection pour l'instant. Clique sur « Inspecter » (rien ne tourne en fond).";
      $("repair-lines").innerHTML = "";
    } else {
      const statusTxt = run.status === "running" ? "Inspection en cours…" : run.status === "success" ? "Dernière inspection terminée" : "Dernière inspection en échec";
      const parts = [statusTxt + " le " + fmtTime(run.finished_at || run.started_at),
        "films Plex : " + (run.total_items || 0), "trouvés au panel : " + (run.matched_items || 0),
        "améliorables : " + (counts["améliorable"] || 0), "signalés : " + (counts["signalé"] || 0)];
      summary.className = run.status === "failed" ? "empty-block" : "";
      summary.innerHTML = "<strong>" + esc(parts.join(" · ")) + "</strong>" + (run.notes ? '<div class="muted">' + esc(run.notes) + "</div>" : "");
      if (!total) {
        repairStamp = null;
        $("repair-lines").innerHTML = '<div class="empty-block" style="margin-top:.6rem">Aucun film améliorable ni signalé (ou inspection encore en cours).</div>';
      } else if (repair.lines_stamp !== repairStamp) {
        repairStamp = repair.lines_stamp;
        loadRepairLines();
      }
    }
    renameBusy = busy;
    const rsum = $("rename-summary");
    const rtoolbar = $("rename-toolbar");
    const rstatus = $("rename-status");
    const mods = modules || [];
    const renameMod = mods.find((m) => m.id === "renommage");
    const activeMods = mods.filter((m) => m.status === "working" || m.status === "waiting");
    if (rstatus) {
      if (busy || activeMods.length) {
        const m = (renameMod && (renameMod.status === "working" || renameMod.status === "waiting"))
          ? renameMod : activeMods[0];
        const label = m ? ((m.label || m.id) + (m.activity ? " — " + m.activity : "") +
          (m.progress != null ? " (" + Math.round(m.progress * 100) + " %)" : "")) : "Tâche en cours";
        rstatus.className = "job-status busy";
        rstatus.innerHTML = icon("clock") + "<span>" + esc(label) + " — les actions de renommage sont désactivées tant que ce travail n'est pas terminé.</span>";
      } else if (renameMod && renameMod.status === "error") {
        rstatus.className = "job-status error";
        rstatus.innerHTML = icon("alert") + "<span>Dernier travail de renommage en échec : " + esc(renameMod.activity || "") +
          (renameMod.error_detail ? " — " + esc(String(renameMod.error_detail).split("\n")[0]) : "") + "</span>";
      } else {
        rstatus.className = "job-status";
        rstatus.innerHTML = icon("check") + "<span>Prêt — " + esc(repair.renames_proposed || 0) + " film(s) à renommer, " +
          esc(repair.renames_failed || 0) + " ligne(s) en échec (doublons à fusionner ou refusés).</span>";
      }
    }
    const totalRenames = repair.renames_total || 0;
    if (!totalRenames) {
      renameStamp = null;
      renameAll = [];
      renameSelected.clear();
      rsum.textContent = "Aucune proposition de renommage. Clique sur « Préparer les renommages » pour calculer l'aperçu (rien n'est modifié).";
      rtoolbar.classList.add("hidden");
      $("rename-list").innerHTML = "";
    } else {
      rsum.innerHTML = "<strong>" + esc(totalRenames + " proposition(s)") + "</strong> — " +
        esc((repair.renames_proposed || 0) + " à renommer · " + (repair.renames_applied || 0) + " renommé(s) · " + (repair.renames_failed || 0) + " échec(s)");
      rtoolbar.classList.remove("hidden");
      if (repair.renames_stamp !== renameStamp) {
        renameStamp = repair.renames_stamp;
        renameBusyRendered = renameBusy;
        loadRenameProposals();
      } else if (renameBusyRendered !== renameBusy) {
        renameBusyRendered = renameBusy;
        renderRenameList();
      }
    }
  }

  function fmtQueueTitle(it) {
    return (it.title || "?") + (it.year ? " (" + it.year + ")" : "");
  }

  let repairQueueCacheKey = "";
  function renderRepairQueue(queue) {
    const el = $("repair-queue");
    if (!el) return;
    const queueKey = JSON.stringify(queue);
    if (queueKey === repairQueueCacheKey) return;
    repairQueueCacheKey = queueKey;
    const running = queue.running || [];
    const pending = queue.pending || [];
    const recent = queue.recent || [];
    const active = running.length + pending.length;
    $("repair-queue-count").textContent = active ? active + " action(s) dans la file" : "file vide";
    if (!active && !recent.length) {
      el.innerHTML = '<div class="empty-block">File d\'attente vide. Ajoute des actions depuis l\'onglet Reprise Plex.</div>';
      return;
    }
    let html = "";
    if (active) {
      html += '<div class="queue-list">';
      running.forEach((it) => {
        const label = GESTURE_LABELS[it.gesture] || it.gesture || "?";
        const elapsed = it.started_at
          ? '<span class="live-elapsed" data-since="' + esc(it.started_at) + '" data-prefix="Depuis "></span> · ' : "";
        html += '<div class="queue-item running"><span class="badge running">' + icon("clock") + "en cours</span>" +
          '<div class="queue-main"><strong>' + esc(fmtQueueTitle(it)) + "</strong> — " + esc(label) +
          (it.library ? ' <span class="muted">· ' + esc(it.library) + "</span>" : "") +
          '<div class="queue-msg">' + esc(it.message || "En cours…") + "</div></div>" +
          '<div class="queue-side muted">' + elapsed + "début " + esc(fmtTime(it.started_at)) + "</div></div>";
      });
      pending.forEach((it, idx) => {
        const label = GESTURE_LABELS[it.gesture] || it.gesture || "?";
        html += '<div class="queue-item pending"><span class="badge">#' + (idx + 1) + "</span>" +
          '<div class="queue-main"><strong>' + esc(fmtQueueTitle(it)) + "</strong> — " + esc(label) +
          (it.library ? ' <span class="muted">· ' + esc(it.library) + "</span>" : "") + "</div>" +
          '<div class="queue-side muted">ajouté ' + esc(fmtTime(it.created_at)) + "</div>" +
          '<button class="btn queue-remove-btn" data-id="' + esc(it.id) + '" type="button">Retirer</button></div>';
      });
      html += "</div>";
    }
    if (recent.length) {
      html += '<h3 class="subhead">Terminées récemment</h3><div class="queue-list">' +
        recent.map((it) => {
          const ok = it.status === "success";
          const label = GESTURE_LABELS[it.gesture] || it.gesture || "?";
          return '<div class="queue-item ' + (ok ? "success" : "failed") + '"><span class="badge ' + (ok ? "ok" : "failed") + '">' +
            icon(ok ? "check" : "x") + (ok ? "réussi" : "échoué") + "</span>" +
            '<div class="queue-main"><strong>' + esc(fmtQueueTitle(it)) + "</strong> — " + esc(label) +
            (it.library ? ' <span class="muted">· ' + esc(it.library) + "</span>" : "") +
            '<div class="queue-msg">' + esc(it.message || "") + "</div></div>" +
            '<div class="queue-side muted">' + esc(fmtTime(it.finished_at)) + "</div></div>";
        }).join("") + "</div>";
    }
    el.innerHTML = html;
  }

  function renderState(state) {
    lastState = state;
    renderModules(state.modules || [], state.groups || []);
    renderLiveNow(state);
    renderActivity(state.modules || []);
    renderActivityBanner(state);
    renderLiveFeed(state.events || []);
    renderIpAlert(state.ip_alert);
    renderRepairQueue((state.repair || {}).queue || {});
    renderPlan(state.acquisition || {});
    renderNights(state.acquisition || {});
    renderWishes((state.acquisition || {}).wishes || []);
    renderForced(state.acquisition || {});
    renderRepair(state.repair || {}, state.modules || []);
    updateCatalogueRefreshFromState(state);
    $("updated-at").textContent = "Mis à jour à " + fmtTime(state.now);
    $("updated-at").classList.remove("stale");
    $("version").textContent = "xnight-v3 " + (state.version || "");
    updateElapsedElements();
  }

  // --- Temps écoulés & fraîcheur ---
  function updateElapsedElements() {
    const els = document.querySelectorAll(".live-elapsed");
    const now = Date.now();
    for (let i = 0; i < els.length; i++) {
      const el = els[i];
      const since = el.dataset.since;
      if (!since) { continue; }
      const t = new Date(since).getTime();
      if (Number.isNaN(t)) continue;
      el.textContent = (el.dataset.prefix || "") + fmtDuration(now - t);
    }
  }

  function setLiveMode(mode, text) {
    const chip = $("live-chip");
    if (!chip) return;
    liveMode = mode;
    chip.dataset.mode = mode;
    const txt = $("live-text");
    if (txt.textContent !== text) txt.textContent = text;
  }

  function checkStale() {
    updateElapsedElements();
    if (manualPaused || !isActive()) return;
    if (liveMode === "live" && lastSuccessAt && (Date.now() - lastSuccessAt) > (POLL_MS * 3 + 1500)) {
      setLiveMode("stale", "Données figées — dernière maj à " + fmtClock(lastSuccessAt));
    }
  }

  let logsBusy = false;
  let logsLastKey = "";

  function logLineHtml(line) {
    const p = parseLogLine(line);
    const lvl = p.level || "info";
    const ts = (p.date ? p.date + " " : "") + (p.time || "");
    return '<div class="log-line log-' + esc(lvl) + '">' +
      '<span class="log-ts">' + esc(ts) + "</span> " +
      '<span class="log-lvl">' + esc(lvl.toUpperCase()) + "</span> " +
      (p.logger ? '<span class="log-logger">' + esc(p.logger) + "</span> " : "") +
      '<span class="log-msg">' + esc(p.msg) + "</span></div>";
  }

  async function loadLogs() {
    if (logsBusy) return;
    logsBusy = true;
    try {
      const limit = Number($("logs-lines").value) || 500;
      const res = await fetch("/api/logs?lines=" + limit, { cache: "no-store" });
      let data = {};
      try { data = await res.json(); } catch (e) { data = {}; }
      if (!res.ok) throw new Error(data.error || ("HTTP " + res.status));
      const lines = data.lines || [];
      const metaTxt = data.exists
        ? (data.returned + " ligne(s) — " + data.path + " (" + Math.round((data.size || 0) / 1024) +
           " Ko) — mis à jour à " + fmtTime(data.updated_at))
        : ("Aucun fichier de journal pour l'instant (" + data.path + ")");
      $("logs-meta").textContent = metaTxt;
      const key = lines.join("\n");
      if (key === logsLastKey) return;
      logsLastKey = key;
      const el = $("logs-list");
      if (!lines.length) {
        el.innerHTML = '<div class="empty-block" style="margin:.5rem">Journal vide pour l\'instant.</div>';
        return;
      }
      const oldTop = el.scrollTop;
      const oldHeight = el.scrollHeight;
      el.innerHTML = lines.map(logLineHtml).join("");
      const delta = el.scrollHeight - oldHeight;
      if (oldTop > 0 && delta > 0) el.scrollTop = oldTop + delta;
    } catch (err) {
      $("logs-meta").textContent = "Journal indisponible : " + err.message;
    } finally {
      logsBusy = false;
    }
  }

  $("logs-lines").addEventListener("change", () => { logsLastKey = ""; loadLogs(); });
  $("logs-refresh-btn").addEventListener("click", () => { logsLastKey = ""; loadLogs(); });
  $("open-logs-btn").addEventListener("click", () => {
    selectTab("logs");
    const list = $("logs-list");
    if (list) list.focus();
  });

  async function refresh() {
    if (inflight || !isActive()) return;
    inflight = true;
    try {
      const res = await fetch("/api/state", { cache: "no-store" });
      if (!res.ok) throw new Error("HTTP " + res.status);
      const state = await res.json();
      consecutiveErrors = 0;
      lastSuccessAt = Date.now();
      renderState(state);
      setLiveMode("live", "En direct — maj " + fmtTime(state.now));
      if (activeTab === "logs") loadLogs();
    } catch (err) {
      consecutiveErrors += 1;
      setLiveMode("error", "Serveur injoignable (" + consecutiveErrors + ")" +
        (lastSuccessAt ? " — dernière maj " + fmtClock(lastSuccessAt) : ""));
      $("updated-at").textContent = "Connexion perdue" + (lastSuccessAt ? " — dernière maj " + fmtClock(lastSuccessAt) : "");
      $("updated-at").classList.add("stale");
    } finally {
      inflight = false;
    }
  }

  function isActive() {
    return document.visibilityState === "visible" && !manualPaused;
  }

  function currentPollDelay() {
    return document.hasFocus() ? POLL_MS : SLOW_POLL_MS;
  }

  function stop() {
    if (pollTimer !== null) {
      clearInterval(pollTimer);
      pollTimer = null;
    }
  }

  function stopPolling(reason) {
    stop();
    setLiveMode("paused", reason || "En pause — onglet inactif");
  }

  function startPolling() {
    if (manualPaused) { stopPolling("En pause — clic sur Reprendre"); return; }
    if (document.visibilityState !== "visible") {
      stopPolling("Onglet masqué — rafraîchissement suspendu");
      return;
    }
    stop();
    pollTimer = setInterval(refresh, currentPollDelay());
    refresh();
  }

  function handleActivityChange() {
    if (manualPaused) {
      stopPolling("En pause — clic sur Reprendre");
      return;
    }
    if (document.visibilityState === "visible") {
      stop();
      pollTimer = setInterval(refresh, currentPollDelay());
      refresh();
    } else {
      stopPolling("Onglet masqué — rafraîchissement suspendu");
    }
  }

  function updatePauseButton() {
    const btn = $("pause-toggle");
    if (!btn) return;
    btn.setAttribute("aria-pressed", manualPaused ? "true" : "false");
    btn.classList.toggle("is-active", manualPaused);
    $("pause-toggle-label").textContent = manualPaused ? "Reprendre" : "Pause";
    $("pause-toggle-icon").setAttribute("href", manualPaused ? "#i-play" : "#i-pause");
  }

  $("pause-toggle").addEventListener("click", () => {
    manualPaused = !manualPaused;
    updatePauseButton();
    if (manualPaused) stopPolling("En pause — rafraîchissement manuel");
    else startPolling();
  });

  async function postJson(url, body) {
    const res = await fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body || {}) });
    let data = {};
    try { data = await res.json(); } catch (e) { data = {}; }
    if (!res.ok || data.ok === false) throw new Error(data.error || ("HTTP " + res.status));
    return data;
  }

  function reportRepairError(containerId, err) {
    const el = $(containerId);
    if (!el) return;
    let note = el.querySelector(".repair-error");
    if (!note) {
      note = document.createElement("div");
      note.className = "result-line failed repair-error";
      note.setAttribute("role", "alert");
      el.prepend(note);
    }
    note.innerHTML = icon("alert") + "<span>Action impossible : " + esc(err.message) + "</span>";
  }

  ["repair-filter-name", "repair-filter-year-min", "repair-filter-year-max", "repair-filter-audio-min",
    "repair-filter-channels-min", "repair-filter-subs-min"].forEach((id) => {
    const el = $(id);
    if (!el) return;
    el.addEventListener("input", () => { repairPageOffset = 0; reloadRepairLines(250); });
    el.addEventListener("change", () => { repairPageOffset = 0; reloadRepairLines(0); });
  });
  ["repair-filter-status", "repair-filter-reason", "repair-filter-resolution", "repair-filter-library",
    "repair-filter-result"].forEach((id) => {
    const el = $(id);
    if (!el) return;
    el.addEventListener("change", () => { repairPageOffset = 0; reloadRepairLines(0); });
  });
  $("repair-filter-reset").addEventListener("click", () => {
    ["repair-filter-name", "repair-filter-year-min", "repair-filter-year-max", "repair-filter-audio-min",
      "repair-filter-channels-min", "repair-filter-subs-min"].forEach((id) => { $(id).value = ""; });
    ["repair-filter-status", "repair-filter-reason", "repair-filter-resolution", "repair-filter-library",
      "repair-filter-result"].forEach((id) => { $(id).value = ""; });
    repairPageOffset = 0;
    reloadRepairLines(0);
  });
  $("repair-sort").addEventListener("change", () => {
    repairSortKey = $("repair-sort").value;
    repairSortDir = REPAIR_SORT_DEFAULT_DIR[repairSortKey] || "asc";
    repairPageOffset = 0;
    updateRepairSortDirLabel();
    reloadRepairLines(0);
  });
  $("repair-sort-dir").addEventListener("click", () => {
    repairSortDir = repairSortDir === "asc" ? "desc" : "asc";
    repairPageOffset = 0;
    updateRepairSortDirLabel();
    reloadRepairLines(0);
  });
  $("repair-page-size").addEventListener("change", () => {
    repairPageLimit = parseInt($("repair-page-size").value, 10) || 50;
    repairPageOffset = 0;
    reloadRepairLines(0);
  });
  $("repair-prev").addEventListener("click", () => {
    repairPageOffset = Math.max(0, repairPageOffset - repairPageLimit);
    reloadRepairLines(0);
  });
  $("repair-next").addEventListener("click", () => {
    repairPageOffset += repairPageLimit;
    reloadRepairLines(0);
  });
  updateRepairSortDirLabel();

  $("inspect-btn").addEventListener("click", async () => {
    const btn = $("inspect-btn");
    btn.setAttribute("aria-busy", "true");
    try {
      await postJson("/api/repair/inspect");
      btn.disabled = true;
      showToast("Inspection Plex lancée — suivez « Ce qui se passe maintenant ».", "info");
      setTimeout(refresh, 400);
    } catch (err) {
      btn.removeAttribute("aria-busy");
      reportRepairError("repair-lines", err);
      showToast("Inspection impossible : " + err.message, "error");
    }
  });
  $("repair-queue").addEventListener("click", async (ev) => {
    const btn = ev.target.closest(".queue-remove-btn");
    if (!btn) return;
    btn.disabled = true;
    try {
      const data = await postJson("/api/repair/queue/remove", { id: Number(btn.dataset.id) });
      if (data.queue) renderRepairQueue(data.queue);
      showToast("Action retirée de la file.", "info");
      setTimeout(refresh, 200);
      loadRepairLines();
    } catch (err) {
      reportRepairError("repair-queue", err);
      showToast("Retrait impossible : " + err.message, "error");
      btn.disabled = false;
    }
  });
  $("repair-lines").addEventListener("click", async (ev) => {
    const btn = ev.target.closest(".gesture-btn");
    if (!btn) return;
    btn.disabled = true;
    btn.setAttribute("aria-busy", "true");
    try {
      await postJson("/api/repair/queue/add", { rating_key: btn.dataset.rk, gesture: btn.dataset.gesture });
      btn.dataset.done = "1";
      btn.innerHTML = icon("check") + "Ajouté à la file";
      showToast("Action ajoutée à la file d'attente des réparations.", "success");
      setTimeout(refresh, 300);
    } catch (err) {
      reportRepairError("repair-lines", err);
      showToast("Ajout impossible : " + err.message, "error");
      btn.disabled = false;
      btn.removeAttribute("aria-busy");
    }
  });
  $("rename-prepare-btn").addEventListener("click", async () => {
    try {
      renameSelected.clear();
      await postJson("/api/repair/renames/prepare");
      $("rename-prepare-btn").disabled = true;
      showToast("Préparation des renommages lancée.", "info");
      setTimeout(refresh, 400);
    } catch (err) {
      reportRepairError("rename-list", err);
      showToast("Préparation impossible : " + err.message, "error");
    }
  });
  $("rename-list").addEventListener("click", async (ev) => {
    const btn = ev.target.closest(".rename-apply-btn");
    if (btn) {
      btn.disabled = true;
      try { await postJson("/api/repair/renames/apply", { rating_key: btn.dataset.rk }); setTimeout(refresh, 400); }
      catch (err) { reportRepairError("rename-list", err); showToast("Renommage impossible : " + err.message, "error"); btn.disabled = false; }
      return;
    }
    const mergeBtn = ev.target.closest(".rename-merge-btn");
    if (mergeBtn) {
      mergeBtn.disabled = true;
      try {
        await postJson("/api/repair/renames/merge-duplicates", { rating_keys: [mergeBtn.dataset.rk] });
        setTimeout(refresh, 400);
      } catch (err) {
        reportRepairError("rename-list", err);
        showToast("Fusion impossible : " + err.message, "error");
        mergeBtn.disabled = false;
      }
    }
  });
  $("rename-list").addEventListener("change", (ev) => {
    const box = ev.target.closest(".rename-check");
    if (!box) return;
    const key = String(box.dataset.rk);
    if (box.checked) renameSelected.add(key); else renameSelected.delete(key);
    renderRenameList();
  });
  $("rename-filter-name").addEventListener("input", () => { renamePage = 0; renderRenameList(); });
  $("rename-filter-status").addEventListener("change", () => { renamePage = 0; renderRenameList(); });
  $("rename-page-size").addEventListener("change", () => {
    renamePageSize = parseInt($("rename-page-size").value, 10) || 50;
    renamePage = 0;
    renderRenameList();
  });
  $("rename-prev").addEventListener("click", () => { renamePage = Math.max(0, renamePage - 1); renderRenameList(); });
  $("rename-next").addEventListener("click", () => { renamePage += 1; renderRenameList(); });
  $("rename-select-page").addEventListener("change", () => {
    const checked = $("rename-select-page").checked;
    renamePageRows().rows.filter(renameIsSelectable).forEach((r) => {
      const key = String(r.rating_key);
      if (checked) renameSelected.add(key); else renameSelected.delete(key);
    });
    renderRenameList();
  });
  $("rename-select-filtered").addEventListener("click", () => {
    renameFilteredProposals().filter(renameIsSelectable).forEach((r) => {
      renameSelected.add(String(r.rating_key));
    });
    renderRenameList();
  });
  $("rename-clear-selection").addEventListener("click", () => { renameSelected.clear(); renderRenameList(); });
  $("rename-apply-selected").addEventListener("click", async () => {
    const keys = renameAll.filter((r) => r.status === "proposed" && renameSelected.has(String(r.rating_key)))
      .map((r) => String(r.rating_key));
    if (!keys.length) return;
    $("rename-apply-selected").disabled = true;
    try {
      await postJson("/api/repair/renames/apply", { rating_keys: keys });
      showToast("Renommage de " + keys.length + " film(s) lancé.", "info");
      setTimeout(refresh, 400);
    } catch (err) {
      reportRepairError("rename-list", err);
      showToast("Renommage impossible : " + err.message, "error");
      renderRenameList();
    }
  });
  $("rename-merge-selected").addEventListener("click", async () => {
    const keys = renameAll.filter((r) => renameIsCollision(r) && renameSelected.has(String(r.rating_key)))
      .map((r) => String(r.rating_key));
    if (!keys.length) return;
    $("rename-merge-selected").disabled = true;
    try {
      await postJson("/api/repair/renames/merge-duplicates", { rating_keys: keys });
      showToast("Fusion de " + keys.length + " doublon(s) lancée.", "info");
      setTimeout(refresh, 400);
    } catch (err) {
      reportRepairError("rename-list", err);
      showToast("Fusion impossible : " + err.message, "error");
      renderRenameList();
    }
  });

  // --- Souhaits, catalogue, forçage, acquittement IP ---
  let CTX_FLUX = null;
  const CAT = { prefixe: null, lines: [], vues: [], filtres: ["", "", "", "", "", ""], tri: { col: 0, dir: 1 }, page: 0, taille: 100, loaded: false, loading: false, refreshing: false, sawWorking: false, refreshStartedAt: 0 };

  function updateCatalogueRefreshFromState(state) {
    if (!CAT.refreshing) return;
    const btn = $("catalog-refresh-btn");
    const label = $("catalog-refresh-label");
    const mod = (state.modules || []).find((m) => m.id === "catalogue");
    const st = mod ? mod.status : "idle";
    if (st === "working" || st === "waiting") {
      CAT.sawWorking = true;
      if (label) label.textContent = "Mise à jour en cours…";
      $("catalog-message").textContent = (mod && mod.activity) || "Mise à jour du catalogue…";
      return;
    }
    if (CAT.sawWorking || (Date.now() - CAT.refreshStartedAt) > 4000) {
      CAT.refreshing = false;
      CAT.sawWorking = false;
      btn.disabled = false;
      if (label) label.textContent = "Forcer la mise à jour";
      if (st === "error") {
        $("catalog-message").textContent = "Mise à jour du catalogue en échec — réessaie plus tard.";
      } else {
        $("catalog-message").textContent = "Catalogue mis à jour.";
        CAT.loaded = false;
        if (!$("panel-catalogue").classList.contains("hidden")) loadCatalogue(true);
      }
    }
  }

  function plier(texte) {
    return String(texte == null ? "" : texte).normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase();
  }

  function declTexte(brut) {
    const [qualite, langue, id] = String(brut).split("|");
    return qualite + " " + langue + " #" + id;
  }

  $("ip-alert").addEventListener("click", async (ev) => {
    if (!ev.target.closest("#ip-ack-btn")) return;
    try {
      const data = await postJson("/api/ip/ack");
      renderState(data);
      showToast("Alerte IP acquittée.", "success");
    } catch (err) { showToast("Acquittement impossible : " + err.message, "error"); }
  });

  async function searchWishes() {
    const q = $("wish-search-input").value.trim();
    if (q.length < 2) return;
    const root = $("wish-results");
    root.innerHTML = '<p class="muted">Recherche TMDB…</p>';
    try {
      const res = await fetch("/api/wishes/search?q=" + encodeURIComponent(q), { cache: "no-store" });
      const data = await res.json();
      if (!res.ok && data.error) throw new Error(data.error);
      const results = data.results || [];
      if (!results.length) { root.innerHTML = '<p class="muted">Aucun résultat TMDB.</p>'; return; }
      root.innerHTML = results.map((r) => {
        const year = String(r.release_date || "").slice(0, 4) || "?";
        const url = "https://www.themoviedb.org/movie/" + encodeURIComponent(r.id) + "?language=fr-CA";
        return '<div class="wish-result"><div class="wish-main">' +
          '<a class="tmdb-link" href="' + esc(url) + '" target="_blank" rel="noopener noreferrer" data-title="' + esc((r.title || r.original_title || "") + " (" + year + ")") +
          '" data-poster="' + esc(r.poster_path || "") + '" data-overview="' + esc(r.overview || "") + '">' + esc(r.title || r.original_title) + " (" + esc(year) + ")</a>" +
          '<div class="meta">' + (r.vote_average != null ? "TMDB " + Number(r.vote_average).toFixed(1) + "/10 (" + Number(r.vote_count || 0) + " votes)" : "") + "</div></div>" +
          '<button class="btn wish-add-btn" type="button" data-id="' + esc(r.id) + '">Demander</button></div>';
      }).join("");
    } catch (err) { root.innerHTML = '<p class="muted">Recherche impossible : ' + esc(err.message) + "</p>"; }
  }

  function showTmdbHover(link) {
    const card = $("tmdb-hover-card");
    const img = $("tmdb-hover-poster");
    const poster = link.dataset.poster || "";
    img.style.visibility = poster ? "visible" : "hidden";
    if (poster) img.src = "https://image.tmdb.org/t/p/w200" + poster;
    $("tmdb-hover-title").textContent = link.dataset.title || "";
    $("tmdb-hover-overview").textContent = link.dataset.overview || "Pas de description disponible.";
    card.classList.remove("hidden");
    const rect = link.getBoundingClientRect();
    const cw = card.offsetWidth || 340, ch = card.offsetHeight || 160;
    let left = Math.min(rect.left, window.innerWidth - cw - 10);
    left = Math.max(10, left);
    let top = rect.bottom + 8;
    if (top + ch > window.innerHeight - 10) top = Math.max(10, rect.top - ch - 8);
    card.style.left = left + "px";
    card.style.top = top + "px";
  }
  $("wish-results").addEventListener("mouseover", (ev) => {
    const link = ev.target.closest(".tmdb-link");
    if (link) showTmdbHover(link);
  });
  $("wish-results").addEventListener("mouseout", (ev) => {
    if (ev.target.closest(".tmdb-link")) $("tmdb-hover-card").classList.add("hidden");
  });
  window.addEventListener("scroll", () => $("tmdb-hover-card").classList.add("hidden"), true);
  $("wish-search-btn").addEventListener("click", searchWishes);
  $("wish-search-input").addEventListener("keydown", (ev) => { if (ev.key === "Enter") searchWishes(); });
  $("wish-results").addEventListener("click", async (ev) => {
    const btn = ev.target.closest(".wish-add-btn");
    if (!btn) return;
    btn.disabled = true;
    try {
      const data = await postJson("/api/wishes", { tmdb_id: Number(btn.dataset.id) });
      $("wish-results").innerHTML = "";
      $("wish-search-input").value = "";
      renderState(data);
      showToast("Souhait ajouté.", "success");
    } catch (err) {
      btn.disabled = false;
      $("wish-results").insertAdjacentHTML("beforeend", '<p class="muted">' + esc(err.message) + "</p>");
      showToast("Souhait impossible : " + err.message, "error");
    }
  });
  $("wishes-list").addEventListener("click", async (ev) => {
    const btn = ev.target.closest(".wish-cancel-btn");
    if (!btn) return;
    btn.disabled = true;
    try {
      const data = await postJson("/api/wishes/cancel", { wish_id: Number(btn.dataset.id) });
      renderState(data);
      showToast("Souhait annulé.", "info");
    } catch (err) {
      btn.disabled = false;
      showToast("Annulation impossible : " + err.message, "error");
    }
  });

  async function loadCatalogue(force) {
    if (CAT.loading) return;
    if (CAT.loaded && !force) return;
    CAT.loading = true;
    $("catalog-meta").textContent = "Chargement du catalogue…";
    try {
      const res = await fetch("/api/catalogue", { cache: "no-store" });
      if (!res.ok) throw new Error("HTTP " + res.status);
      const data = await res.json();
      const meta = data.catalogue || {};
      CAT.prefixe = data.panel && data.panel.prefixe ? data.panel.prefixe : null;
      if (data.panel && data.panel.raison) {
        $("catalogue-banner").textContent = data.panel.raison;
        $("catalogue-banner").classList.remove("hidden");
      } else if (meta.perime) {
        $("catalogue-banner").textContent = "Catalogue du " + (meta.fetched_at || "?") + " : le plan du dimanche n'a pas tourné depuis plus de sept jours. La recherche reste disponible, les décisions du plan peuvent être périmées.";
        $("catalogue-banner").classList.remove("hidden");
      } else if (!meta.present) {
        $("catalogue-banner").textContent = "Catalogue vide pour l'instant : il sera rempli par le premier plan du dimanche (22:00).";
        $("catalogue-banner").classList.remove("hidden");
      } else {
        $("catalogue-banner").classList.add("hidden");
      }
      const when = String(meta.fetched_at || "").slice(0, 16).replace("T", " ");
      $("catalog-meta").textContent = meta.present
        ? "Catalogue du " + when + " UTC · " + Number(meta.entrees || 0).toLocaleString("fr-FR") + " déclinaisons · " + Number(meta.lignes || 0).toLocaleString("fr-FR") + " films · " + Number((data.bibliotheque || {}).items || 0).toLocaleString("fr-FR") + " films présents dans Plex."
        : "Catalogue du panel vide — il est rafraîchi par le plan du dimanche.";
      CAT.lines = data.lignes || [];
      CAT.vues = CAT.lines.map((brut) => {
        const textes = [brut.t, brut.y == null ? "" : String(brut.y), (brut.q || []).join(", "),
          (brut.l || []).join(", "), (brut.d || []).map(declTexte).join(" · "),
          brut.c ? "inventorié " + brut.c : ""];
        return { brut, plies: textes.map(plier) };
      });
      try { CAT.taille = Number(localStorage.getItem("xnight.catalogue.taille")) || 100; } catch (e) { /* ignore */ }
      $("catalog-taille").value = String(CAT.taille);
      CAT.loaded = true;
      CAT.page = 0;
      drawCatalogue();
    } catch (err) {
      $("catalog-meta").textContent = "Catalogue inaccessible : " + err.message;
    } finally {
      CAT.loading = false;
    }
  }
  const ID_VALIDE = /^\d+$/;
  const EXT_VALIDE = /^[A-Za-z0-9]{1,8}$/;

  function liensCatalogue(decls) {
    return (decls || []).map((brut) => {
      const parties = String(brut).split("|");
      const qualite = parties[0], langue = parties[1], id = parties[2], ext = parties[3];
      const texte = qualite + " " + langue + " #" + id;
      if (!CAT.prefixe || !ID_VALIDE.test(id || "") || !EXT_VALIDE.test(ext || "")) return esc(texte);
      const url = CAT.prefixe + id + "." + ext;
      const titre = "flux #" + id + " — clic droit : copier l'adresse pour VLC ou forcer le téléchargement";
      return '<a class="flux" href="' + esc(url) + '" target="_blank" rel="noopener noreferrer" data-flux="' + esc(id) + '" data-libelle="' + esc(texte) + '" title="' + esc(titre) + '">' + esc(texte) + "</a>";
    }).join(" · ");
  }

  function filtrerCatalogue() {
    const actifs = CAT.filtres.map((t, i) => ({ i, t: plier(t.trim()) })).filter((x) => x.t.length > 0);
    if (!actifs.length) return CAT.vues;
    return CAT.vues.filter((v) => actifs.every((x) => v.plies[x.i].includes(x.t)));
  }

  function comparerCatalogue(a, b) {
    const col = CAT.tri.col;
    if (col === 1) {
      const ay = a.brut.y == null ? -1 : a.brut.y, by = b.brut.y == null ? -1 : b.brut.y;
      return (ay - by) * CAT.tri.dir;
    }
    const x = a.plies[col], y = b.plies[col];
    if (x === y) return String(a.brut.t).localeCompare(String(b.brut.t), "fr");
    return (x < y ? -1 : 1) * CAT.tri.dir;
  }

  function drawCatalogue() {
    const retenues = filtrerCatalogue().slice().sort(comparerCatalogue);
    const pages = Math.max(1, Math.ceil(retenues.length / CAT.taille));
    CAT.page = Math.min(Math.max(0, CAT.page), pages - 1);
    const debut = CAT.page * CAT.taille;
    const fenetre = retenues.slice(debut, debut + CAT.taille);
    $("catalog-body").innerHTML = fenetre.map((v) => {
      const b = v.brut;
      const annee = b.y == null ? '<span class="vide">—</span>' : esc(b.y);
      const pastille = b.c ? '<span class="pastille" title="' + esc(b.c) + ' — rapproché par titre + année">inventorié</span>' : '<span class="vide">—</span>';
      return '<tr data-titre="' + esc(b.t || "") + '" data-annee="' + (b.y == null ? "" : esc(b.y)) + '">' +
        '<td class="titre-cell">' + esc(b.t || "") + "</td><td>" + annee + "</td><td>" + esc((b.q || []).join(", ")) +
        "</td><td>" + esc((b.l || []).join(", ")) + '</td><td class="decl-cell">' + liensCatalogue(b.d) + "</td><td>" + pastille + "</td></tr>";
    }).join("");
    $("catalog-compteur").textContent = retenues.length.toLocaleString("fr-FR") + " film(s) sur " + CAT.vues.length.toLocaleString("fr-FR") +
      " · " + (debut + (fenetre.length ? 1 : 0)).toLocaleString("fr-FR") + "–" + (debut + fenetre.length).toLocaleString("fr-FR");
    $("catalog-page").textContent = "page " + (CAT.page + 1) + " / " + pages;
    $("catalog-prev").disabled = CAT.page === 0;
    $("catalog-next").disabled = CAT.page >= pages - 1;
    document.querySelectorAll("#catalog-table thead tr.catalog-head th").forEach((th, idx) => {
      const old = th.querySelector(".sens"); if (old) old.remove();
      if (idx === CAT.tri.col) {
        const s = document.createElement("span"); s.className = "sens"; s.textContent = CAT.tri.dir === 1 ? " ▲" : " ▼"; th.appendChild(s);
        th.setAttribute("aria-sort", CAT.tri.dir === 1 ? "ascending" : "descending");
      } else {
        th.setAttribute("aria-sort", "none");
      }
    });
  }

  async function copierTexte(texte) {
    if (navigator.clipboard && window.isSecureContext) {
      try { await navigator.clipboard.writeText(texte); return true; } catch (e) { /* repli ci-dessous */ }
    }
    const zone = document.createElement("textarea");
    zone.value = texte; zone.setAttribute("readonly", ""); zone.style.position = "fixed"; zone.style.opacity = "0";
    document.body.appendChild(zone); zone.select();
    let ok = false;
    try { ok = document.execCommand("copy"); } catch (e) { ok = false; }
    zone.remove();
    return ok;
  }

  document.querySelectorAll("#catalog-table tr.catalog-filters input").forEach((champ) => {
    let minuteur = null;
    champ.addEventListener("input", () => {
      clearTimeout(minuteur);
      minuteur = setTimeout(() => { CAT.filtres[Number(champ.dataset.filter)] = champ.value; CAT.page = 0; drawCatalogue(); }, 120);
    });
  });
  document.querySelectorAll("#catalog-table tr.catalog-head th").forEach((th) => {
    th.addEventListener("click", () => {
      const col = Number(th.dataset.col);
      CAT.tri = (col === CAT.tri.col) ? { col, dir: -CAT.tri.dir } : { col, dir: 1 };
      CAT.page = 0; drawCatalogue();
    });
  });
  $("catalog-refresh-btn").addEventListener("click", async () => {
    const btn = $("catalog-refresh-btn");
    const label = $("catalog-refresh-label");
    btn.disabled = true;
    if (label) label.textContent = "Mise à jour demandée…";
    CAT.refreshing = true;
    CAT.sawWorking = false;
    CAT.refreshStartedAt = Date.now();
    try {
      await postJson("/api/catalogue/refresh");
      $("catalog-message").textContent = "Mise à jour du catalogue demandée…";
      showToast("Mise à jour du catalogue lancée.", "info");
      setTimeout(refresh, 400);
    } catch (err) {
      CAT.refreshing = false;
      btn.disabled = false;
      if (label) label.textContent = "Forcer la mise à jour";
      $("catalog-message").textContent = "Mise à jour impossible : " + err.message;
      showToast("Mise à jour impossible : " + err.message, "error");
    }
  });

  $("catalog-taille").addEventListener("change", () => {
    CAT.taille = Number($("catalog-taille").value) || 100;
    try { localStorage.setItem("xnight.catalogue.taille", String(CAT.taille)); } catch (e) { /* ignore */ }
    CAT.page = 0; drawCatalogue();
  });
  $("catalog-prev").addEventListener("click", () => { CAT.page = Math.max(0, CAT.page - 1); drawCatalogue(); });
  $("catalog-next").addEventListener("click", () => { CAT.page += 1; drawCatalogue(); });

  $("catalog-body").addEventListener("contextmenu", (ev) => {
    const lien = ev.target.closest("a.flux");
    if (!lien) return;
    ev.preventDefault();
    const ligne = lien.closest("tr");
    CTX_FLUX = { url: lien.href, id: lien.dataset.flux || "", libelle: lien.dataset.libelle || "",
                 titre: ligne ? (ligne.dataset.titre || "") : "", annee: ligne && ligne.dataset.annee ? Number(ligne.dataset.annee) : null };
    const menu = $("catalog-menu");
    const titreMenu = "flux #" + CTX_FLUX.id + (CTX_FLUX.titre ? " — " + CTX_FLUX.titre : "");
    menu.dataset.titre = titreMenu;
    menu.classList.remove("hidden");
    menu.style.left = Math.min(ev.clientX, window.innerWidth - 230) + "px";
    menu.style.top = Math.min(ev.clientY, window.innerHeight - 100) + "px";
  });
  document.addEventListener("click", (ev) => { if (!ev.target.closest("#catalog-menu")) $("catalog-menu").classList.add("hidden"); });
  document.addEventListener("keydown", (ev) => { if (ev.key === "Escape") { $("catalog-menu").classList.add("hidden"); hideModuleTooltip(); } });
  window.addEventListener("scroll", () => $("catalog-menu").classList.add("hidden"), true);
  window.addEventListener("resize", () => $("catalog-menu").classList.add("hidden"));

  $("catalog-menu").addEventListener("click", async (ev) => {
    const action = ev.target.dataset.action;
    if (!action || !CTX_FLUX) return;
    const cible = CTX_FLUX;
    $("catalog-menu").classList.add("hidden");
    if (action === "copy") {
      const ok = await copierTexte(cible.url);
      $("catalog-message").textContent = ok ? "Adresse copiée (flux #" + cible.id + ")." : "Copie automatique impossible — adresse du flux #" + cible.id + " : " + cible.url;
      showToast(ok ? "Adresse du flux copiée." : "Copie automatique impossible.", ok ? "success" : "warning");
      return;
    }
    if (action === "force") {
      let line = "Le panneau n'a pas répondu sur l'état de la ligne.";
      try {
        const st = await (await fetch("/api/panel/status", { cache: "no-store" })).json();
        if (st.ok && st.status) {
          line = "Le panneau indique " + (st.status.active_cons != null ? st.status.active_cons : "?") + " connexion(s) active(s) sur " +
            (st.status.max_connections != null ? st.status.max_connections : "?") + " maximum.";
        }
      } catch (e) { /* message par défaut */ }
      const msg = line + "\n\nForcer le téléchargement du flux #" + cible.id + " (« " + (cible.titre || "film") + " ») maintenant ?\nTu déclares ce flux français : l'écoute automatique ne bloquera pas, le reste de la chaîne de vérification s'applique.";
      if (!window.confirm(msg)) return;
      $("catalog-message").textContent = "Forçage du flux #" + cible.id + " demandé…";
      try {
        const data = await postJson("/api/force", { stream_id: String(cible.id) });
        $("catalog-message").textContent = "Téléchargement forcé lancé (flux #" + cible.id + ") — suivez « Ce qui se passe maintenant ».";
        renderState(data);
        showToast("Téléchargement forcé lancé.", "success");
      } catch (err) {
        $("catalog-message").textContent = "Forçage impossible : " + err.message;
        showToast("Forçage impossible : " + err.message, "error");
      }
    }
  });

  document.addEventListener("visibilitychange", handleActivityChange);
  window.addEventListener("focus", handleActivityChange);
  window.addEventListener("blur", () => {
    hideModuleTooltip();
    if (manualPaused) return;
    if (document.visibilityState === "visible") {
      stop();
      pollTimer = setInterval(refresh, currentPollDelay());
    }
  });
  window.addEventListener("scroll", hideModuleTooltip, true);
  window.addEventListener("resize", hideModuleTooltip);
  window.addEventListener("beforeunload", stop);
  setInterval(checkStale, 1000);

  // État initial : on démarre seulement si la page est active
  updatePauseButton();
  startPolling();
})();
