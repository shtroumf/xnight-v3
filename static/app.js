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
  let activeTab = "acquisition";
  function selectTab(name) {
    activeTab = name;
    document.querySelectorAll(".tab").forEach((btn) => {
      const active = btn.dataset.tab === name;
      btn.classList.toggle("active", active);
      btn.setAttribute("aria-selected", active ? "true" : "false");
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
  document.querySelectorAll(".tab").forEach((btn) => {
    btn.addEventListener("click", () => selectTab(btn.dataset.tab));
  });

  // --- Rendu du schéma vivant ---
  let tooltipModuleId = null;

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

  function bindModuleTooltip(tile, m) {
    tile.tabIndex = 0;
    tile.addEventListener("mouseenter", (ev) => showModuleTooltip(m, tile, ev));
    tile.addEventListener("focus", () => showModuleTooltip(m, tile, null));
    tile.addEventListener("mouseleave", hideModuleTooltip);
    tile.addEventListener("blur", hideModuleTooltip);
  }

  function renderModules(modules, groups) {
    const openId = tooltipModuleId;
    const root = $("schema");
    root.innerHTML = "";
    const byId = {};
    const tiles = {};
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
        tile.setAttribute("aria-label", m.label + " — " + (m.activity || STATUS_LABELS[status]) +
          " (survol ou focus pour le détail)");
        const progressPct = m.progress == null ? null : Math.round(m.progress * 100);
        tile.innerHTML =
          '<div class="module-top"><span class="module-dot"></span>' +
          '<span class="module-label">' + esc(m.label) + "</span></div>" +
          (m.activity ? '<div class="module-activity">' + esc(m.activity) + "</div>" : "") +
          (progressPct != null
            ? '<div class="module-progress"><i style="width:' + progressPct + '%"></i></div>'
            : "");
        bindModuleTooltip(tile, m);
        byId[m.id] = m;
        tiles[m.id] = tile;
        group.appendChild(tile);
      });
      root.appendChild(group);
    });
    if (openId) {
      const tip = $("module-tooltip");
      if (!tiles[openId] || !tip || tip.classList.contains("hidden")) {
        hideModuleTooltip();
      } else {
        const oldRect = tip.getBoundingClientRect();
        tip.innerHTML = buildModuleTooltip(byId[openId]);
        const newRect = tip.getBoundingClientRect();
        const margin = 12;
        const x = Math.min(oldRect.left, Math.max(margin, window.innerWidth - newRect.width - margin));
        const y = Math.min(oldRect.top, Math.max(margin, window.innerHeight - newRect.height - margin));
        tip.style.left = Math.round(Math.max(margin, x)) + "px";
        tip.style.top = Math.round(Math.max(margin, y)) + "px";
      }
    }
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
      esc(alert.new_ip) + " le " + esc(fmtTime(alert.detected_at)) + ". Les travaux continuent normalement.</span>" +
      '<button class="btn" id="ip-ack-btn" data-event="' + esc(alert.id) + '">J\'ai vu</button>';
  }

  const WISH_STATUS = { active: "actif", placed: "planifié", satisfied: "déjà dans Plex", cancelled: "annulé" };

  function renderWishes(wishes) {
    const list = wishes || [];
    const root = $("wishes-list");
    if (!list.length) {
      root.innerHTML = '<p class="muted">Aucun souhait pour l\'instant.</p>';
      return;
    }
    root.innerHTML = list.map((w) => {
      const st = WISH_STATUS[w.status] || w.status;
      const cancel = w.status === "active" ? '<button class="btn wish-cancel-btn" data-id="' + esc(w.id) + '">Annuler le souhait</button>' : "";
      const meta = [w.year, w.vote_average != null ? "TMDB " + Number(w.vote_average).toFixed(1) + "/10" : "", w.last_reason || ""].filter(Boolean).join(" · ");
      return '<div class="wish-item"><div><strong>' + esc(w.title || "?") + "</strong> <span class=\"badge\">" + esc(st) + '</span><div class="meta">' + esc(meta) + "</div></div>" + cancel + "</div>";
    }).join("");
  }

  function renderForced(acq) {
    const root = $("forced-runs");
    const list = (acq && acq.forced_runs) || [];
    if (!root) return;
    if (!list.length) { root.innerHTML = ""; return; }
    root.innerHTML = '<div class="subhead">Derniers forçages</div><div class="nights-list">' + list.map((n) => {
      const lbl = NIGHT_LABELS[n.status] || n.status;
      return '<div class="night-row status-' + esc(n.status) + '"><div><span class="badge">' + esc(lbl) + "</span> <strong>" +
        esc(n.title || "?") + (n.year ? " (" + esc(n.year) + ")" : "") + '</strong> <span class="muted">' + esc(fmtTime(n.finished_at || n.started_at)) + "</span></div>" +
        '<div class="fiche-line">' + esc(n.reason || "") + "</div></div>";
    }).join("") + "</div>";
  }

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

  function renderPlan(acq) {
    const plan = (acq && acq.plan) || [];
    const spares = (acq && acq.spares) || [];
    const weekStart = acq && acq.week_start;
    const root = $("plan");
    const meta = $("plan-meta");
    const sparesWrap = $("spares-wrap");
    const sparesRoot = $("spares");
    if (!weekStart) {
      root.className = "empty-block";
      root.textContent = "Le plan de la semaine apparaîtra ici dimanche soir (22:00 → 00:55).";
      meta.textContent = "";
      sparesWrap.classList.add("hidden");
      sparesRoot.innerHTML = "";
      return;
    }
    const byDate = {};
    plan.forEach((e) => { byDate[e.day_date] = e; });
    const monday = parseYmd(weekStart);
    meta.dataset.weekStart = weekStart;
    meta.textContent = "Semaine du lundi " + dayLabel(weekStart).date + (acq.plan_status ? " — " + acq.plan_status : "");
    root.className = "plan-grid";
    let html = "";
    for (let i = 0; i < 7; i++) {
      const d = addDays(monday, i);
      const ds = ymd(d);
      const lbl = dayLabel(ds);
      const e = byDate[ds];
      if (!e) {
        html += '<div class="day-card empty"><div class="day-head"><span class="day-name">' + lbl.name +
          '</span><span class="day-date">' + lbl.date + '</span></div><div class="fiche-line">Nuit vide — aucun candidat retenu au plancher / au pré-examen. Aucun téléchargement.</div></div>';
        continue;
      }
      let select = "";
      if (spares.length) {
        const opts = spares.map((s) => '<option value="' + s.position + '">' + esc(s.title + " (" + s.year + ")") + "</option>").join("");
        select = '<div class="replace-row"><select data-day="' + ds + '">' + opts +
          '</select><button class="btn replace-btn" data-day="' + ds + '">Remplacer</button></div>';
      }
      html += '<div class="day-card" data-date="' + ds + '"><div class="day-head"><span class="day-name">' + lbl.name +
        '</span><span class="day-date">' + lbl.date + '</span></div><div class="film-title">' + esc(e.title) + " (" + esc(e.year) + ")</div>" +
        ficheHtml(e) + select + "</div>";
    }
    root.innerHTML = html;
    if (spares.length) {
      sparesWrap.classList.remove("hidden");
      sparesRoot.innerHTML = spares.map((s) => {
        const pe = s.pre_exam || {};
        return '<div class="spare-card"><div class="film-title">' + esc(s.title) + " (" + esc(s.year) + ") — suppléante n°" + esc(s.position) +
          "</div>" + ficheHtml(s) + "</div>";
      }).join("");
    } else {
      sparesWrap.classList.add("hidden");
      sparesRoot.innerHTML = "";
    }
  }

  $("plan").addEventListener("click", async (ev) => {
    const btn = ev.target.closest(".replace-btn");
    if (!btn) return;
    const day = btn.dataset.day;
    const sel = $("plan").querySelector('select[data-day="' + day + '"]');
    if (!sel) return;
    const weekStart = ($("plan-meta").dataset.weekStart || (lastState && lastState.acquisition && lastState.acquisition.week_start));
    btn.disabled = true;
    try {
      const res = await fetch("/api/plan/replace", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ week_start: weekStart, day_date: day, spare_position: Number(sel.value) }),
      });
      const data = await res.json();
      if (!res.ok || !data.ok) throw new Error(data.error || ("HTTP " + res.status));
      renderState(data);
    } catch (err) {
      const card = btn.closest(".day-card");
      let note = card && card.querySelector(".replace-error");
      if (!note && card) {
        note = document.createElement("div");
        note.className = "fiche-line replace-error";
        card.appendChild(note);
      }
      if (note) note.textContent = "Remplacement impossible : " + err.message;
    } finally {
      btn.disabled = false;
    }
  });

  const NIGHT_LABELS = { success: "Publié", failed: "Échec", already_present: "Déjà dans Plex", empty: "Nuit vide", in_progress: "En cours" };

  function renderNights(acq) {
    const list = (acq && acq.last_nights) || [];
    const root = $("last-nights");
    if (!list.length) {
      root.className = "empty-block";
      root.textContent = "Aucune nuit enregistrée pour l'instant.";
      return;
    }
    root.className = "";
    root.innerHTML = '<div class="nights-list">' + list.map((n) => {
      const lbl = NIGHT_LABELS[n.status] || n.status;
      const title = n.title ? n.title + (n.year ? " (" + n.year + ")" : "") : "—";
      const extra = n.delme_path && n.status === "failed" ? '<div class="fiche-line">Fichier raté conservé dans : ' + esc(n.delme_path) + "</div>" : "";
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
      ? audio.map((a) => (a.language || "?") + " " + (a.channels || "?") + "ch " + (a.codec || "")).join(" · ")
      : "aucune piste audio";
    const subTxt = subs.length
      ? subs.map((s) => (s.language || "?") + (s.forced ? " forcé" : "")).join(" · ")
      : "aucun sous-titre";
    const cases = ln.cases || [];
    const signals = ln.signals || [];
    const buttons = [];
    cases.forEach((c) => {
      if (c.gesture && GESTURE_LABELS[c.gesture] && c.candidate) {
        buttons.push('<button class="btn gesture-btn" data-rk="' + esc(ln.rating_key) + '" data-gesture="' + esc(c.gesture) + '">' + esc(GESTURE_LABELS[c.gesture]) + "</button>");
      }
    });
    signals.forEach((c) => {
      if (c.gesture && GESTURE_LABELS[c.gesture] && c.candidate) {
        buttons.push('<button class="btn gesture-btn" data-rk="' + esc(ln.rating_key) + '" data-gesture="' + esc(c.gesture) + '">' + esc(GESTURE_LABELS[c.gesture]) + "</button>");
      }
    });
    if (ln.status === "améliorable") {
      buttons.push('<button class="btn gesture-btn" data-rk="' + esc(ln.rating_key) + '" data-gesture="assemble">' + esc(GESTURE_LABELS.assemble) + "</button>");
      buttons.push('<button class="btn gesture-btn" data-rk="' + esc(ln.rating_key) + '" data-gesture="relabel">' + esc(GESTURE_LABELS.relabel) + "</button>");
    }
    if (ln.status === "signalé") {
      buttons.push('<button class="btn gesture-btn" data-rk="' + esc(ln.rating_key) + '" data-gesture="relabel">' + esc(GESTURE_LABELS.relabel) + "</button>");
    }
    const resultData = ln.result || {};
    const result = ln.result_status
      ? '<div class="result-line ' + esc(ln.result_status) + '">' + (ln.result_status === "success" ? "✓ " : ln.result_status === "failed" ? "✗ " : "… ") + esc(ln.result_message || "") + "</div>" +
        (ln.result_status === "failed" && resultData.delme_path
          ? '<div class="fiche-line">Fichiers et explication conservés dans : ' + esc(resultData.delme_path) + "</div>"
          : "")
      : "";
    return '<div class="repair-line ' + esc(ln.status === "améliorable" ? "ameliorable" : "signale") + (ln.result_status ? " result-" + esc(ln.result_status) : "") + '">' +
      '<div class="repair-head"><span class="repair-title">' + esc(ln.plex_title || ln.original_title || "?") + " (" + esc(ln.year || "?") + ")</span>" +
      '<span class="badge">' + esc(ln.library || "") + " · " + esc(ln.status || "") + "</span></div>" +
      '<div class="repair-meta">' + esc(ln.local_path || ln.file_path || "") + "</div>" +
      '<div class="repair-meta">Actuel : ' + esc(ln.width || "?") + "×" + esc(ln.height || "?") + " · " + esc(ln.bitrate_kbps || "?") + " kb/s · audio : " + esc(audioTxt) + " · sous-titres : " + esc(subTxt) + "</div>" +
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
    if (btn) btn.textContent = repairSortDir === "asc" ? "▲ Croissant" : "▼ Décroissant";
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
      $("repair-lines").innerHTML = '<div class="result-line failed">Chargement des films impossible : ' + esc(err.message) + "</div>";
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
      $("rename-list").innerHTML = '<div class="result-line failed">Chargement des renommages impossible : ' + esc(err.message) + "</div>";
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
      const m = active.find((x) => x.status === "working") || active[0];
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
    el.dataset.state = mode;
    txt.textContent = text;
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
        rstatus.textContent = "⏳ " + label + " — les actions de renommage sont désactivées tant que ce travail n'est pas terminé.";
      } else if (renameMod && renameMod.status === "error") {
        rstatus.className = "job-status error";
        rstatus.textContent = "✗ Dernier travail de renommage en échec : " + (renameMod.activity || "") +
          (renameMod.error_detail ? " — " + String(renameMod.error_detail).split("\n")[0] : "");
      } else {
        rstatus.className = "job-status";
        rstatus.textContent = "✓ Prêt — " + (repair.renames_proposed || 0) + " film(s) à renommer, " +
          (repair.renames_failed || 0) + " ligne(s) en échec (doublons à fusionner ou refusés).";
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
        loadRenameProposals();
      } else {
        renderRenameList();
      }
    }
  }

  function fmtQueueTitle(it) {
    return (it.title || "?") + (it.year ? " (" + it.year + ")" : "");
  }

  function renderRepairQueue(queue) {
    const el = $("repair-queue");
    if (!el) return;
    const running = queue.running || [];
    const pending = queue.pending || [];
    const recent = queue.recent || [];
    const active = running.length + pending.length;
    $("repair-queue-count").textContent = active ? active + " action(s) en attente" : "file vide";
    if (!active && !recent.length) {
      el.innerHTML = '<div class="empty-block">File d\'attente vide. Ajoute des actions depuis l\'onglet Reprise Plex.</div>';
      return;
    }
    let html = "";
    if (active) {
      html += '<div class="queue-list">';
      running.forEach((it) => {
        const label = GESTURE_LABELS[it.gesture] || it.gesture || "?";
        html += '<div class="queue-item running"><span class="badge">en cours</span>' +
          '<div class="queue-main"><strong>' + esc(fmtQueueTitle(it)) + '</strong> — ' + esc(label) +
          (it.library ? ' <span class="muted">· ' + esc(it.library) + '</span>' : '') +
          '<div class="queue-msg">' + esc(it.message || "En cours…") + '</div></div>' +
          '<div class="queue-side muted">' + esc(fmtTime(it.started_at)) + '</div></div>';
      });
      pending.forEach((it, idx) => {
        const label = GESTURE_LABELS[it.gesture] || it.gesture || "?";
        html += '<div class="queue-item pending"><span class="badge">#' + (idx + 1) + '</span>' +
          '<div class="queue-main"><strong>' + esc(fmtQueueTitle(it)) + '</strong> — ' + esc(label) +
          (it.library ? ' <span class="muted">· ' + esc(it.library) + '</span>' : '') + '</div>' +
          '<div class="queue-side muted">ajouté ' + esc(fmtTime(it.created_at)) + '</div>' +
          '<button class="btn queue-remove-btn" data-id="' + esc(it.id) + '" type="button">Retirer</button></div>';
      });
      html += '</div>';
    }
    if (recent.length) {
      html += '<h3 class="subhead">Terminées récemment</h3><div class="queue-list">' +
        recent.map((it) => {
          const ok = it.status === "success";
          const label = GESTURE_LABELS[it.gesture] || it.gesture || "?";
          return '<div class="queue-item ' + (ok ? "success" : "failed") + '"><span class="badge">' + (ok ? "✓ réussi" : "✗ échoué") + '</span>' +
            '<div class="queue-main"><strong>' + esc(fmtQueueTitle(it)) + '</strong> — ' + esc(label) +
            (it.library ? ' <span class="muted">· ' + esc(it.library) + '</span>' : '') +
            '<div class="queue-msg">' + esc(it.message || "") + '</div></div>' +
            '<div class="queue-side muted">' + esc(fmtTime(it.finished_at)) + '</div></div>';
        }).join("") + '</div>';
    }
    el.innerHTML = html;
  }

  let lastState = null;

  function renderState(state) {
    lastState = state;
    renderModules(state.modules || [], state.groups || []);
    renderActivity(state.modules || []);
    renderActivityBanner(state);
    renderIpAlert(state.ip_alert);
    renderRepairQueue((state.repair || {}).queue || {});
    renderPlan(state.acquisition || {});
    renderNights(state.acquisition || {});
    renderWishes((state.acquisition || {}).wishes || []);
    renderForced(state.acquisition || {});
    renderRepair(state.repair || {}, state.modules || []);
    updateCatalogueRefreshFromState(state);
    $("updated-at").textContent = "Mis à jour à " + fmtTime(state.now);
    $("version").textContent = "xnight-v3 " + (state.version || "");
  }

  function setLiveMode(mode, text) {
    const chip = $("live-chip");
    chip.dataset.mode = mode;
    $("live-text").textContent = text;
  }

  let logsBusy = false;
  let logsLastKey = "";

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
      el.innerHTML = lines.map((line) => {
        const m = /^\S+\s+\S+\s+(DEBUG|INFO|WARNING|ERROR|CRITICAL)\b/.exec(line);
        const lvl = m ? m[1].toLowerCase() : "info";
        return '<div class="log-line log-' + lvl + '">' + esc(line) + "</div>";
      }).join("");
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
      if (activeTab === "logs") loadLogs();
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
    if (!note) { note = document.createElement("div"); note.className = "result-line failed repair-error"; el.prepend(note); }
    note.textContent = "Action impossible : " + err.message;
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
    try { await postJson("/api/repair/inspect"); $("inspect-btn").disabled = true; setTimeout(refresh, 400); }
    catch (err) { reportRepairError("repair-lines", err); }
  });
  $("repair-queue").addEventListener("click", async (ev) => {
    const btn = ev.target.closest(".queue-remove-btn");
    if (!btn) return;
    btn.disabled = true;
    try {
      const data = await postJson("/api/repair/queue/remove", { id: Number(btn.dataset.id) });
      if (data.queue) renderRepairQueue(data.queue);
      setTimeout(refresh, 200);
      loadRepairLines();
    } catch (err) {
      reportRepairError("repair-queue", err);
      btn.disabled = false;
    }
  });
  $("repair-lines").addEventListener("click", async (ev) => {
    const btn = ev.target.closest(".gesture-btn");
    if (!btn) return;
    btn.disabled = true;
    try {
      await postJson("/api/repair/queue/add", { rating_key: btn.dataset.rk, gesture: btn.dataset.gesture });
      btn.dataset.done = "1";
      btn.textContent = "Ajouté à la file ✓";
      setTimeout(refresh, 300);
    } catch (err) {
      reportRepairError("repair-lines", err);
      btn.disabled = false;
    }
  });
  $("rename-prepare-btn").addEventListener("click", async () => {
    try {
      renameSelected.clear();
      await postJson("/api/repair/renames/prepare");
      $("rename-prepare-btn").disabled = true;
      setTimeout(refresh, 400);
    } catch (err) { reportRepairError("rename-list", err); }
  });
  $("rename-list").addEventListener("click", async (ev) => {
    const btn = ev.target.closest(".rename-apply-btn");
    if (btn) {
      btn.disabled = true;
      try { await postJson("/api/repair/renames/apply", { rating_key: btn.dataset.rk }); setTimeout(refresh, 400); }
      catch (err) { reportRepairError("rename-list", err); btn.disabled = false; }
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
      setTimeout(refresh, 400);
    } catch (err) {
      reportRepairError("rename-list", err);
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
      setTimeout(refresh, 400);
    } catch (err) {
      reportRepairError("rename-list", err);
      renderRenameList();
    }
  });

  // --- Souhaits, catalogue, forçage, acquittement IP ---
  let CTX_FLUX = null;
  const CAT = { prefixe: null, lines: [], vues: [], filtres: ["", "", "", "", "", ""], tri: { col: 0, dir: 1 }, page: 0, taille: 100, loaded: false, loading: false, refreshing: false, sawWorking: false, refreshStartedAt: 0 };

  function updateCatalogueRefreshFromState(state) {
    if (!CAT.refreshing) return;
    const btn = $("catalog-refresh-btn");
    const mod = (state.modules || []).find((m) => m.id === "catalogue");
    const st = mod ? mod.status : "idle";
    if (st === "working" || st === "waiting") {
      CAT.sawWorking = true;
      btn.textContent = "Mise à jour en cours…";
      $("catalog-message").textContent = (mod && mod.activity) || "Mise à jour du catalogue…";
      return;
    }
    if (CAT.sawWorking || (Date.now() - CAT.refreshStartedAt) > 4000) {
      CAT.refreshing = false;
      CAT.sawWorking = false;
      btn.disabled = false;
      btn.textContent = "Forcer la mise à jour";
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
    try { const data = await postJson("/api/ip/ack"); renderState(data); } catch (err) { /* silencieux */ }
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
          '<button class="btn wish-add-btn" data-id="' + esc(r.id) + '">Demander</button></div>';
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
    } catch (err) { btn.disabled = false; $("wish-results").insertAdjacentHTML("beforeend", '<p class="muted">' + esc(err.message) + "</p>"); }
  });
  $("wishes-list").addEventListener("click", async (ev) => {
    const btn = ev.target.closest(".wish-cancel-btn");
    if (!btn) return;
    btn.disabled = true;
    try { const data = await postJson("/api/wishes/cancel", { wish_id: Number(btn.dataset.id) }); renderState(data); } catch (err) { btn.disabled = false; }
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
    btn.disabled = true;
    btn.textContent = "Mise à jour demandée…";
    CAT.refreshing = true;
    CAT.sawWorking = false;
    CAT.refreshStartedAt = Date.now();
    try {
      await postJson("/api/catalogue/refresh");
      $("catalog-message").textContent = "Mise à jour du catalogue demandée…";
      setTimeout(refresh, 400);
    } catch (err) {
      CAT.refreshing = false;
      btn.disabled = false;
      btn.textContent = "Forcer la mise à jour";
      $("catalog-message").textContent = "Mise à jour impossible : " + err.message;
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
  document.addEventListener("keydown", (ev) => { if (ev.key === "Escape") $("catalog-menu").classList.add("hidden"); });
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
        $("catalog-message").textContent = "Téléchargement forcé lancé (flux #" + cible.id + ") — suivez le schéma vivant.";
        renderState(data);
      } catch (err) { $("catalog-message").textContent = "Forçage impossible : " + err.message; }
    }
  });

  document.addEventListener("visibilitychange", handleActivityChange);
  window.addEventListener("focus", handleActivityChange);
  window.addEventListener("blur", () => { hideModuleTooltip(); stopPolling("En pause — fenêtre sans focus"); });
  window.addEventListener("scroll", hideModuleTooltip, true);
  window.addEventListener("resize", hideModuleTooltip);
  document.addEventListener("keydown", (ev) => { if (ev.key === "Escape") hideModuleTooltip(); });
  window.addEventListener("beforeunload", stop);

  // État initial : on démarre seulement si la page est active
  startPolling();
})();
