// Planungsseite: Events, Verfügbarkeit, Prognose und Kalender.
(function () {
  "use strict";

  const TP = window.TP;
  const { css, esc } = TP;
  const nf0 = new Intl.NumberFormat("de-DE", { maximumFractionDigits: 0 });
  const nf1 = new Intl.NumberFormat("de-DE", { maximumFractionDigits: 1 });
  const WEEKDAYS = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"];
  const MONTHS = ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August",
    "September", "Oktober", "November", "Dezember"];
  const CATEGORY_SLOT = { "Rad": 1, "eBike": 2, "Sonstige": 3, "Laufen": 4, "Rudern": 5, "Kraft": 6 };
  // Intensität geplanter Einheiten: eine Farbe, hell → dunkel
  const INTENSITY = { injury: 0, recovery: 0, openers: 1, endurance: 1, long: 2, tempo: 3, sweetspot: 4, threshold: 5, vo2: 6, row: 1, run: 1, core: 0 };
  const CROSS = { row: "Rudern", run: "Laufen", core: "Rumpf" };
  const RAMP = ["#b7d3f6", "#9ec5f4", "#86b6ef", "#5598e7", "#2a78d6", "#1c5cab", "#104281"];

  const state = { month: null, plan: null, events: [], injuries: [], today: null };
  let workoutIndex = {};

  // --- Hilfen ------------------------------------------------------------------
  const iso = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
  const parse = (s) => { const [y, m, d] = s.split("-").map(Number); return new Date(y, m - 1, d); };
  const addDays = (d, n) => { const x = new Date(d); x.setDate(x.getDate() + n); return x; };
  const fmtDate = (s) => parse(s).toLocaleDateString("de-DE", { weekday: "short", day: "2-digit", month: "2-digit", year: "numeric" });
  const fmtShort = (s) => parse(s).toLocaleDateString("de-DE", { day: "2-digit", month: "2-digit" });
  function fmtH(h) {
    const hh = Math.floor(h), mm = Math.round((h - hh) * 60);
    return hh ? `${hh}:${String(mm).padStart(2, "0")} h` : `${mm} min`;
  }
  async function api(url, opts = {}) {
    const res = await fetch(url, { headers: { "Content-Type": "application/json" }, ...opts });
    if (!res.ok) {
      let msg = `HTTP ${res.status}`;
      try { const body = await res.json(); msg = typeof body.detail === "string" ? body.detail : msg; } catch { /* leer */ }
      throw new Error(msg);
    }
    return res.status === 204 ? null : res.json();
  }

  // --- Ausgangslage ------------------------------------------------------------
  function renderStatus() {
    const { plan, events } = state;
    const c = plan.context;
    const main = events.filter((e) => e.priority === "A" && e.end_date >= c.today);
    const next = main[0];
    const daysTo = next ? Math.round((parse(next.start_date) - parse(c.today)) / 86400000) : null;
    const week = plan.weeks[0];
    const tile = (v, u, l, key) => `<div class="tile">${key ? TP.infoButton(key) : ""}<div class="value">${v}<span class="unit">${u}</span></div><div class="label">${l}</div></div>`;
    document.getElementById("plan-status").innerHTML = [
      tile(nf0.format(c.ctl), "", "Fitness (CTL) heute", "ctl"),
      tile((c.tsb > 0 ? "+" : "") + nf0.format(c.tsb), "", "Form (TSB) heute", "tsb"),
      tile(c.ftp ?? "–", c.ftp ? "W" : "", "FTP (aktuell)", "ftp_chart"),
      tile(next ? nf0.format(daysTo) : "–", next ? "Tage" : "", next ? `bis ${esc(next.title)}` : "kein Hauptevent"),
      tile(week ? esc(week.phase) : "–", "", "Phase diese Woche", "phases"),
      tile(week ? fmtH(week.planned_hours) : "–", "", week ? `geplant diese Woche · ${nf0.format(week.planned_tss)} TSS` : "geplant diese Woche"),
    ].join("");
    const msg = document.getElementById("plan-message");
    msg.hidden = !plan.message;
    msg.textContent = plan.message || "";
    const warn = document.getElementById("plan-warnings");
    const warnings = plan.warnings || [];
    warn.hidden = !warnings.length;
    warn.innerHTML = warnings.map((w) => `<p>⚠ ${esc(w)}</p>`).join("");
  }

  // --- Events ------------------------------------------------------------------
  function renderEvents() {
    const today = state.plan.context.today;
    const upcoming = state.events.filter((e) => e.end_date >= today);
    const past = state.events.filter((e) => e.end_date < today);
    const item = (e) => `<li class="event-item ${e.priority === "A" ? "main" : "side"}">
        <button class="event-open" data-edit-event="${e.id}">
          <span class="badge ${e.priority === "A" ? "badge-main" : "badge-side"}">${e.priority === "A" ? "Haupt" : "Neben"}</span>
          <span class="event-title">${esc(e.title)}</span>
          <span class="event-meta">${fmtDate(e.start_date)}${e.days > 1 ? ` – ${fmtShort(e.end_date)} (${e.days} Tage)` : ""}${e.distance_km ? ` · ${nf0.format(e.distance_km)} km` : ""}${e.elevation_m ? ` · ${nf0.format(e.elevation_m)} hm` : ""}${e.goal_label ? ` · Ziel: ${esc(e.goal_label)}` : ""}${e.has_gpx ? ` · <span class="gpx-tag">GPX</span>` : ""}</span>
        </button>
      </li>`;
    const mainCount = upcoming.filter((e) => e.priority === "A").length;
    document.querySelector('[data-new-event="A"]').disabled = mainCount >= 3;
    document.querySelector('[data-new-event="A"]').title = mainCount >= 3 ? "Höchstens drei Hauptevents" : "";
    document.getElementById("event-list").innerHTML =
      (upcoming.length ? `<ul class="event-list">${upcoming.map(item).join("")}</ul>` : `<p class="muted">Noch keine Events angelegt.</p>`) +
      (past.length ? `<details class="past-events"><summary>Vergangene Events (${past.length})</summary><ul class="event-list">${past.map(item).join("")}</ul></details>` : "");
  }

  const eventDialog = document.getElementById("event-dialog");
  const eventForm = document.getElementById("event-form");
  const GOAL_HINTS = {
    training: "Als Teil des Aufbaus fahren – kein Entlasten davor, danach normal weiter.",
    finish: "Genussvoll ankommen, Reserven behalten, Pausen nach Bedarf.",
    steady: "Gleichmäßig und effizient, Pausen kurz halten.",
    ambitious: "Zügig mit Zeitziel; bei Nebenevents zwei lockere Tage davor.",
    race: "Volle Leistung im Rahmen des Durchhaltbaren, minimale Standzeiten.",
  };
  let pendingGpx = null; // gewählte Datei, die nach dem Speichern hochgeladen wird
  let eventMap = null;
  let profileChart = null;

  function updateGoalHint() {
    document.getElementById("goal-hint").textContent = GOAL_HINTS[eventForm.elements.goal.value] || "";
  }
  eventForm.elements.goal.addEventListener("change", updateGoalHint);

  function showGpxState(event) {
    const cur = document.getElementById("gpx-current");
    const dl = document.getElementById("gpx-download");
    const rm = document.getElementById("gpx-remove");
    if (pendingGpx) {
      cur.textContent = `${pendingGpx.name} – wird beim Speichern hochgeladen`;
      dl.hidden = rm.hidden = true;
    } else if (event && event.has_gpx) {
      cur.textContent = event.gpx_name || "Track hinterlegt";
      dl.hidden = false;
      dl.href = `/api/events/${event.id}/gpx`;
      rm.hidden = false;
    } else {
      cur.textContent = "kein Track hinterlegt";
      dl.hidden = rm.hidden = true;
    }
  }

  function disposeEventDetails() {
    if (eventMap) { eventMap.remove(); eventMap = null; }
    if (profileChart) { profileChart.dispose(); profileChart = null; }
    const box = document.getElementById("event-details");
    box.hidden = true;
    box.innerHTML = "";
    eventDialog.classList.remove("wide");
  }
  eventDialog.addEventListener("close", disposeEventDetails);

  function openEventForm(event, defaults = {}) {
    eventForm.reset();
    disposeEventDetails();
    pendingGpx = null;
    document.getElementById("gpx-input").value = "";
    document.getElementById("event-error").hidden = true;
    const e = event || { priority: "B", days: 1, goal: "steady", ...defaults };
    for (const [k, v] of Object.entries(e)) {
      if (eventForm.elements[k] && eventForm.elements[k].type !== "file") eventForm.elements[k].value = v ?? "";
    }
    if (!eventForm.elements.goal.value) eventForm.elements.goal.value = "steady";
    updateGoalHint();
    showGpxState(event);
    eventForm.elements.id.value = event ? event.id : "";
    document.getElementById("event-dialog-title").textContent = event ? "Event bearbeiten" : (e.priority === "A" ? "Neues Hauptevent" : "Neues Nebenevent");
    document.getElementById("event-delete").hidden = !event;
    eventDialog.showModal();
    if (event) loadEventDetails(event.id);
    else eventForm.elements.title.focus();
  }

  document.getElementById("gpx-input").addEventListener("change", (ev) => {
    const file = ev.target.files[0];
    if (!file) return;
    if (file.size > 20 * 1024 * 1024) {
      const box = document.getElementById("event-error");
      box.textContent = "Die GPX-Datei ist größer als 20 MB.";
      box.hidden = false;
      return;
    }
    pendingGpx = file;
    showGpxState(null);
    const id = eventForm.elements.id.value;
    if (id) uploadGpx(id);  // bestehendes Event: sofort hochladen und auswerten
  });

  async function uploadGpx(id) {
    const file = pendingGpx;
    if (!file) return;
    const box = document.getElementById("event-error");
    box.hidden = true;
    document.getElementById("gpx-current").textContent = `${file.name} – wird ausgewertet …`;
    const res = await fetch(`/api/events/${id}/gpx`, {
      method: "POST",
      headers: { "Content-Type": "application/gpx+xml", "X-Filename": encodeURIComponent(file.name) },
      body: file,
    });
    const d = await res.json().catch(() => ({}));
    pendingGpx = null;
    if (!res.ok) {
      box.textContent = d.detail || `Hochladen fehlgeschlagen (${res.status})`;
      box.hidden = false;
      showGpxState(state.events.find((x) => String(x.id) === String(id)));
      return null;
    }
    // Distanz und Höhenmeter aus dem Track ins Formular übernehmen
    eventForm.elements.distance_km.value = d.event.distance_km != null ? Math.round(d.event.distance_km * 10) / 10 : "";
    eventForm.elements.elevation_m.value = d.event.elevation_m != null ? Math.round(d.event.elevation_m) : "";
    showGpxState(d.event);
    renderEventDetails(d);
    reload();
    return d;
  }

  document.getElementById("gpx-remove").addEventListener("click", async () => {
    const id = eventForm.elements.id.value;
    if (!id || !confirm("GPX-Track entfernen? Distanz und Höhenmeter bleiben stehen.")) return;
    await api(`/api/events/${id}/gpx`, { method: "DELETE" });
    await reload();
    const ev = state.events.find((x) => String(x.id) === String(id));
    showGpxState(ev);
    loadEventDetails(id);
  });

  async function loadEventDetails(id) {
    const box = document.getElementById("event-details");
    box.hidden = false;
    box.innerHTML = `<p class="muted">Empfehlung wird berechnet …</p>`;
    try {
      renderEventDetails(await api(`/api/events/${id}/details`));
    } catch (err) {
      box.innerHTML = `<p class="form-error">${esc(err.message)}</p>`;
    }
  }

  const fmtHours = (h) => { const m = Math.round(h * 60); return `${Math.floor(m / 60)}:${String(m % 60).padStart(2, "0")} h`; };

  function renderEventDetails(d) {
    const box = document.getElementById("event-details");
    if (eventMap) { eventMap.remove(); eventMap = null; }
    if (profileChart) { profileChart.dispose(); profileChart = null; }
    const a = d.advice;
    const g = d.gpx;
    const ev = d.event;
    eventDialog.classList.add("wide");
    const statusPill = (st, text) => `<span class="pill pill-${st}">${esc(text)}</span>`;
    const route = a.route ? `${nf0.format(a.route.distance_km)} km${a.route.elevation_m ? ` · ${nf0.format(a.route.elevation_m)} hm` : ""} · ${nf1.format(a.route.m_per_km)} hm/km (${esc(a.route.terrain)})` : "";
    const climbs = (a.climbs || []).length ? `
      <h4>Wichtigste Anstiege</h4>
      <div class="table-wrap"><table class="climbs">
        <thead><tr><th>ab km</th><th class="num">Länge</th><th class="num">Höhenmeter</th><th class="num">Ø</th><th class="num">max.</th></tr></thead>
        <tbody>${a.climbs.map((c) => `<tr><td>${nf1.format(c.start_km)}</td><td class="num">${nf1.format(c.length_km)} km</td><td class="num">${nf0.format(c.gain_m)} m</td>
          <td class="num">${nf1.format(c.avg_grade)} %</td><td class="num">${nf1.format(c.max_grade)} %</td></tr>`).join("")}</tbody>
      </table></div>` : "";
    const facts = [];
    if (a.pacing) facts.push(["Leistung", esc(a.pacing.text)]);
    if (a.time) facts.push(["Zeit", `Fahrzeit <strong>${esc(a.time.ride)}</strong>, gesamt <strong>${esc(a.time.total)}</strong>
      (Ø ${nf1.format(a.time.avg_kmh_moving)} km/h in Bewegung, ${nf1.format(a.time.avg_kmh_total)} km/h gesamt)
      <div class="muted small-note">${esc(a.time.assumptions)}</div>`]);
    if (a.target) facts.push(["Zielzeit", `${statusPill(a.target.ok ? "good" : "warn", a.target.ok ? "machbar" : "knapp")} ${esc(a.target.text)}`]);
    if (a.limit) facts.push(["Zeitlimit", `${statusPill(a.limit.ok ? "good" : "bad", a.limit.ok ? "im Limit" : "zu knapp")} ${esc(a.limit.text)}`]);
    if (a.load) facts.push(["Belastung", `etwa ${nf0.format(a.load.tss)} TSS, ${nf0.format(a.load.work_kj)} kJ`]);
    if (a.fuel) facts.push(["Verpflegung", `${esc(a.fuel.text)} <span class="muted">Energiebedarf etwa ${nf0.format(a.fuel.kcal)} kcal.</span>`]);
    if (a.fitness) facts.push(["Form", `${a.fitness.status ? statusPill(a.fitness.status, a.fitness.status === "good" ? "passt" : a.fitness.status === "warn" ? "knapp" : "zu niedrig") : ""} ${esc(a.fitness.text)}`]);
    box.innerHTML = `
      <div class="event-advice-head">
        <h3>Empfehlung: ${esc(a.goal.label)}</h3>
        ${TP.aiButton ? TP.aiButton("event", { ref: ev.id, title: "Frag KI · Event", subtitle: ev.title, label: "Frag KI zu diesem Event" }) : ""}
      </div>
      <p class="muted">${esc(a.goal.text)}${route ? ` · ${route} (${esc(a.route.source)})` : ""}</p>
      ${a.missing && a.missing.length ? `<p class="warn-inline">Für eine vollständige Empfehlung fehlt: ${a.missing.map(esc).join(", ")}</p>` : ""}
      ${g ? `<div class="event-track">
          <div id="event-map" class="event-map"></div>
          ${g.has_elevation ? `<div id="event-profile" class="event-profile"></div>` : `<p class="muted">Der Track enthält keine Höhenangaben.</p>`}
        </div>` : `<p class="muted small-note">Mit einem GPX-Track berücksichtigt die Empfehlung das echte Höhenprofil und die Anstiege.</p>`}
      <dl class="facts advice-facts">${facts.map(([k, v]) => `<div><dt>${k}</dt><dd>${v}</dd></div>`).join("")}</dl>
      ${climbs}
      ${(a.notes || []).length ? `<ul class="advice-notes">${a.notes.map((n) => `<li>${esc(n)}</li>`).join("")}</ul>` : ""}
      ${(a.preparation || []).length ? `<h4>Vorbereitung${a.weeks_left > 0 ? ` (noch ${a.weeks_left} Wochen)` : ""}</h4>
        <ul class="advice-notes">${a.preparation.map((n) => `<li>${esc(n)}</li>`).join("")}</ul>` : ""}
      <p class="muted small-note">Richtwerte aus Ziel, Strecke, FTP${a.inputs.ftp_w ? ` (${a.inputs.ftp_w} W)` : ""}, Gewicht${a.inputs.weight_kg ? ` (${nf1.format(a.inputs.weight_kg)} kg)` : ""} und der Fitness-Prognose – Wind, Wetter und Straßenzustand sind nicht berücksichtigt.</p>`;
    if (g) drawEventTrack(g, a.climbs || []);
  }

  function drawEventTrack(g, climbs) {
    const mapEl = document.getElementById("event-map");
    if (mapEl && window.L && g.route && g.route.length > 1) {
      eventMap = L.map(mapEl, { scrollWheelZoom: false });
      L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
        maxZoom: 19,
        attribution: '&copy; <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener">OpenStreetMap</a>-Mitwirkende',
      }).addTo(eventMap);
      eventMap.attributionControl.setPrefix(false);
      L.polyline(g.route, { color: "#fff", weight: 7, opacity: 0.9, interactive: false }).addTo(eventMap);
      const line = L.polyline(g.route, { color: css("--series-1"), weight: 4 }).addTo(eventMap);
      const dot = (p, color, label) => L.circleMarker(p, { radius: 7, color: "#fff", weight: 2, fillColor: color, fillOpacity: 1 }).bindTooltip(label).addTo(eventMap);
      dot(g.route[0], css("--series-3"), "Start");
      if (!g.loop) dot(g.route[g.route.length - 1], css("--series-8"), "Ziel");
      eventMap.on("click", () => eventMap.scrollWheelZoom.enable());
      eventMap.on("mouseout", () => eventMap.scrollWheelZoom.disable());
      const fit = () => { if (eventMap) { eventMap.invalidateSize(); eventMap.fitBounds(line.getBounds(), { padding: [14, 14] }); } };
      fit();
      setTimeout(fit, 80);
    }
    const profEl = document.getElementById("event-profile");
    if (profEl && g.profile) {
      profileChart = echarts.init(profEl, null, { renderer: "svg" });
      const muted = css("--text-muted");
      const grid = css("--grid");
      const color = css("--series-1");
      profileChart.setOption({
        animation: false,
        grid: { left: 8, right: 12, top: 12, bottom: 4, containLabel: true },
        tooltip: {
          trigger: "axis", backgroundColor: css("--surface-1"), borderColor: css("--border"),
          textStyle: { color: css("--text-primary"), fontSize: 12 },
          formatter: (ps) => `km ${nf1.format(ps[0].value[0])}: ${nf0.format(ps[0].value[1])} m`,
        },
        xAxis: { type: "value", min: 0, max: g.distance_km, axisLabel: { color: css("--text-secondary"), formatter: "{value} km" },
          axisLine: { lineStyle: { color: grid } }, splitLine: { show: false } },
        yAxis: { type: "value", scale: true, axisLabel: { color: css("--text-secondary"), formatter: "{value} m" }, splitLine: { lineStyle: { color: grid } } },
        series: [{
          type: "line", data: g.profile, showSymbol: false, lineStyle: { width: 1.5, color },
          areaStyle: { color, opacity: 0.15 },
          markArea: {
            silent: true,
            itemStyle: { color: css("--series-2"), opacity: 0.18 },
            data: climbs.map((c) => [{ xAxis: c.start_km }, { xAxis: c.start_km + c.length_km }]),
          },
        }],
      });
      // Klick ins Profil zentriert die Karte auf diese Stelle
      profileChart.getZr().on("click", (e) => {
        if (!eventMap) return;
        const [km] = profileChart.convertFromPixel({ seriesIndex: 0 }, [e.offsetX, e.offsetY]);
        const idx = Math.min(g.route.length - 1, Math.max(0, Math.round(km / g.distance_km * (g.route.length - 1))));
        eventMap.setView(g.route[idx], Math.max(eventMap.getZoom(), 12));
      });
    }
  }

  eventForm.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const f = eventForm.elements;
    const num = (v) => (v === "" ? null : Number(v));
    const body = {
      title: f.title.value, start_date: f.start_date.value, days: Number(f.days.value) || 1,
      priority: f.priority.value, distance_km: num(f.distance_km.value),
      elevation_m: num(f.elevation_m.value), notes: f.notes.value || null,
      goal: f.goal.value || null, target_hours: num(f.target_hours.value),
    };
    try {
      let saved;
      if (f.id.value) saved = await api(`/api/events/${f.id.value}`, { method: "PUT", body: JSON.stringify(body) });
      else saved = await api("/api/events", { method: "POST", body: JSON.stringify(body) });
      f.id.value = saved.id;
      document.getElementById("event-delete").hidden = false;
      document.getElementById("event-dialog-title").textContent = "Event bearbeiten";
      if (pendingGpx) await uploadGpx(saved.id);
      else {
        await reload();
        showGpxState(state.events.find((x) => x.id === saved.id));
        loadEventDetails(saved.id);  // Dialog bleibt offen und zeigt die Empfehlung
      }
    } catch (err) {
      const box = document.getElementById("event-error");
      box.textContent = err.message;
      box.hidden = false;
    }
  });
  document.getElementById("event-delete").addEventListener("click", async () => {
    const id = eventForm.elements.id.value;
    const title = eventForm.elements.title.value;
    if (!id || !confirm(`„${title}“ wirklich löschen? Der Plan wird danach neu berechnet.`)) return;
    await api(`/api/events/${id}`, { method: "DELETE" });
    eventDialog.close();
    await reload();
  });

  // --- Verletzungen -------------------------------------------------------------
  function injuryStatus(i) {
    const t = state.today;
    if (t < i.start_date) return { cls: "planned", text: `geplant ab ${fmtShort(i.start_date)}` };
    if (t <= i.end_date) {
      const left = Math.round((parse(i.end_date) - parse(t)) / 86400000) + 1;
      return { cls: "active", text: `Pause läuft · noch ${left} ${left === 1 ? "Tag" : "Tage"}` };
    }
    if (t <= i.return_end) {
      return { cls: "return", text: `Wiedereinstieg · Woche ${i.current_step} von ${i.return_weeks_effective}` };
    }
    return { cls: "done", text: "abgeschlossen" };
  }

  function renderInjuries() {
    const list = state.injuries;
    const current = list.filter((i) => i.return_end >= state.today);
    const past = list.filter((i) => i.return_end < state.today);
    const item = (i) => {
      const st = injuryStatus(i);
      return `<li><button class="event-open injury-item ${st.cls}" data-edit-injury="${i.id}">
        <span class="badge badge-injury">${esc(st.text)}</span>
        <span class="event-title">${esc(i.title)}</span>
        <span class="event-meta">Pause ${fmtShort(i.start_date)}–${fmtShort(i.end_date)} (${i.pause_days} Tage, ${esc(i.allowed_label)})
          · Wiedereinstieg ${i.return_weeks_effective} ${i.return_weeks_effective === 1 ? "Woche" : "Wochen"} bis ${fmtShort(i.return_end)}</span>
      </button></li>`;
    };
    document.getElementById("injury-list").innerHTML =
      (current.length ? `<ul class="event-list">${current.map(item).join("")}</ul>` : `<p class="muted">Keine aktuelle Verletzung – gut so.</p>`) +
      (past.length ? `<details class="past-events"><summary>Frühere Pausen (${past.length})</summary><ul class="event-list">${past.map(item).join("")}</ul></details>` : "");
  }

  const injuryDialog = document.getElementById("injury-dialog");
  const injuryForm = document.getElementById("injury-form");
  const autoWeeks = (days) => Math.max(1, Math.min(6, Math.ceil(days / 7)));
  function injuryDays() {
    const f = injuryForm.elements;
    return Math.max(1, Math.round(Number(f.duration.value) || 1) * Number(f.unit.value));
  }
  function updateInjuryPreview() {
    const f = injuryForm.elements;
    const days = injuryDays();
    const sel = f.return_weeks;
    const keep = sel.value;
    sel.innerHTML = `<option value="">automatisch (${autoWeeks(days)} ${autoWeeks(days) === 1 ? "Woche" : "Wochen"})</option>` +
      [1, 2, 3, 4, 5, 6, 8, 10, 12].map((n) => `<option value="${n}">${n} ${n === 1 ? "Woche" : "Wochen"}</option>`).join("");
    sel.value = keep;
    if (!f.start_date.value) { document.getElementById("injury-preview").textContent = ""; return; }
    const end = addDays(parse(f.start_date.value), days - 1);
    const weeks = Number(sel.value) || autoWeeks(days);
    // wie im Planer: Wiedereinstieg in Kalenderwochen (Montag bis Sonntag)
    const restart = addDays(end, 1);
    const wd = (restart.getDay() + 6) % 7;
    const anchor = addDays(restart, -wd + (wd <= 2 ? 0 : 7));
    const back = addDays(anchor, 7 * weeks - 1);
    document.getElementById("injury-preview").innerHTML =
      `Pause bis <strong>${fmtDate(iso(end))}</strong>, danach ${weeks} ${weeks === 1 ? "Woche" : "Wochen"} Wiedereinstieg bis ${fmtDate(iso(back))}.`;
  }
  function openInjuryForm(injury) {
    injuryForm.reset();
    document.getElementById("injury-error").hidden = true;
    const f = injuryForm.elements;
    f.id.value = injury ? injury.id : "";
    f.title.value = injury ? injury.title : "";
    f.start_date.value = injury ? injury.start_date : state.today;
    if (injury) {
      const weeks = injury.pause_days % 7 === 0;
      f.duration.value = weeks ? injury.pause_days / 7 : injury.pause_days;
      f.unit.value = weeks ? "7" : "1";
    } else {
      f.duration.value = 2;
      f.unit.value = "7";
    }
    f.allowed.value = injury ? injury.allowed : "rest";
    f.notes.value = injury ? injury.notes || "" : "";
    updateInjuryPreview();
    f.return_weeks.value = injury && injury.return_weeks ? String(injury.return_weeks) : "";
    updateInjuryPreview();
    document.getElementById("injury-dialog-title").textContent = injury ? "Verletzung bearbeiten" : "Verletzung eintragen";
    document.getElementById("injury-delete").hidden = !injury;
    const active = injury && injury.start_date <= state.today && injury.end_date >= state.today;
    document.getElementById("injury-end-today").hidden = !active;
    injuryDialog.showModal();
    f.title.focus();
  }
  ["start_date", "duration", "unit", "return_weeks"].forEach((n) =>
    injuryForm.elements[n].addEventListener("input", updateInjuryPreview));
  document.getElementById("injury-new").addEventListener("click", () => openInjuryForm(null));
  document.getElementById("injury-end-today").addEventListener("click", () => {
    const f = injuryForm.elements;
    f.unit.value = "1";
    f.duration.value = Math.round((parse(state.today) - parse(f.start_date.value)) / 86400000) + 1;
    updateInjuryPreview();
  });

  async function saveInjury(body, id) {
    if (id) await api(`/api/injuries/${id}`, { method: "PUT", body: JSON.stringify(body) });
    else await api("/api/injuries", { method: "POST", body: JSON.stringify(body) });
  }
  injuryForm.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const f = injuryForm.elements;
    const end = addDays(parse(f.start_date.value), injuryDays() - 1);
    const body = {
      title: f.title.value, start_date: f.start_date.value, end_date: iso(end),
      allowed: f.allowed.value, return_weeks: f.return_weeks.value ? Number(f.return_weeks.value) : null,
      notes: f.notes.value || null,
    };
    try {
      await saveInjury(body, f.id.value);
      injuryDialog.close();
      await reload();
    } catch (err) {
      const box = document.getElementById("injury-error");
      box.textContent = err.message;
      box.hidden = false;
    }
  });
  document.getElementById("injury-delete").addEventListener("click", async () => {
    const id = injuryForm.elements.id.value;
    if (!id || !confirm(`„${injuryForm.elements.title.value}“ löschen? Der Plan wird ohne diese Pause neu berechnet.`)) return;
    await api(`/api/injuries/${id}`, { method: "DELETE" });
    injuryDialog.close();
    await reload();
  });
  document.addEventListener("click", (e) => {
    const b = e.target.closest("[data-edit-injury]");
    if (!b) return;
    const injury = state.injuries.find((i) => String(i.id) === b.dataset.editInjury);
    if (injury) openInjuryForm(injury);
  });

  // --- Verfügbarkeit -----------------------------------------------------------
  async function renderAvailability() {
    const data = await api("/api/availability");
    const form = document.getElementById("availability-form");
    form.innerHTML = data.days.map((d) => `<label><span>${d.label}</span>
      <input type="number" name="d${d.weekday}" min="0" max="16" step="0.25" value="${d.hours}"></label>`).join("") +
      `<button type="submit" class="btn primary">Übernehmen</button><span class="saved muted" hidden>gespeichert</span>`;
  }
  document.getElementById("availability-form").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const form = ev.target;
    const hours = [0, 1, 2, 3, 4, 5, 6].map((i) => Number(form.elements[`d${i}`].value) || 0);
    await api("/api/availability", { method: "PUT", body: JSON.stringify({ hours }) });
    await reload();
    const saved = document.querySelector("#availability-form .saved");
    saved.hidden = false;
    setTimeout(() => { saved.hidden = true; }, 2000);
  });

  // --- Ergänzungstraining -----------------------------------------------------
  async function renderOptions() {
    const data = await api("/api/options");
    document.getElementById("options-form").innerHTML = data.options.map((o) =>
      `<label class="toggle"><input type="checkbox" name="${o.key}" ${o.enabled ? "checked" : ""}> ${esc(o.label)}</label>`).join("") +
      `<span class="saved muted" hidden>gespeichert</span>`;
  }
  document.getElementById("options-form").addEventListener("change", async (ev) => {
    const form = ev.currentTarget;
    const options = Object.fromEntries([...form.querySelectorAll("input")].map((i) => [i.name, i.checked]));
    await api("/api/options", { method: "PUT", body: JSON.stringify({ options }) });
    await reload();
    const saved = form.querySelector(".saved");
    saved.hidden = false;
    setTimeout(() => { saved.hidden = true; }, 2000);
  });

  // --- Prognose ----------------------------------------------------------------
  let charts = {};
  async function renderProjection() {
    const past = await api("/api/dashboard?range=3m");
    const proj = state.plan.projection;
    const days = [...past.fitness.days.filter((d) => d < state.plan.start), ...proj.map((p) => p.day)];
    const pastLen = days.length - proj.length;
    const pad = (arr, before) => before ? [...arr, ...Array(proj.length).fill(null)] : [...Array(pastLen).fill(null), ...arr];
    const lastPast = (arr) => arr[pastLen - 1];
    const ctlPast = pad(past.fitness.ctl.slice(0, pastLen), true);
    const atlPast = pad(past.fitness.atl.slice(0, pastLen), true);
    const tsbPast = pad(past.fitness.tsb.slice(0, pastLen), true);
    // Prognose schließt an den letzten Ist-Wert an
    const ctlProj = pad(proj.map((p) => p.ctl), false); ctlProj[pastLen - 1] = lastPast(ctlPast);
    const atlProj = pad(proj.map((p) => p.atl), false); atlProj[pastLen - 1] = lastPast(atlPast);
    const tsbProj = pad(proj.map((p) => p.tsb), false); tsbProj[pastLen - 1] = lastPast(tsbPast);

    const today = state.plan.context.today;
    const evMarks = state.events.filter((e) => e.start_date >= days[0] && e.start_date <= days[days.length - 1])
      .map((e) => ({ xAxis: e.start_date, label: { formatter: e.title, color: css("--text-secondary"), fontSize: 11 },
        lineStyle: { color: e.priority === "A" ? css("--series-7") : css("--text-muted"), type: e.priority === "A" ? "solid" : "dotted", width: e.priority === "A" ? 2 : 1 } }));
    const base = (top) => ({
      animation: false,
      grid: { left: 8, right: 16, top, bottom: 4, containLabel: true },
      tooltip: { trigger: "axis", backgroundColor: css("--surface-1"), borderColor: css("--border"),
        textStyle: { color: css("--text-primary"), fontSize: 12 },
        formatter: (items) => `${fmtDate(items[0].axisValue)}<br>` + items.filter((i) => i.value != null)
          .map((i) => `${i.marker}${i.seriesName}: <b>${nf1.format(i.value)}</b>`).join("<br>") },
      xAxis: { type: "category", data: days, boundaryGap: false, axisTick: { show: false },
        axisLine: { lineStyle: { color: css("--grid") } },
        axisLabel: { color: css("--text-secondary"), formatter: (v) => fmtShort(v) } },
      yAxis: { type: "value", splitLine: { lineStyle: { color: css("--grid") } }, axisLabel: { color: css("--text-secondary") } },
    });
    const line = (name, data, color, dashed, extra = {}) => ({
      name, type: "line", data, showSymbol: false, connectNulls: false,
      lineStyle: { width: 2, color, type: dashed ? "dashed" : "solid" }, itemStyle: { color }, ...extra });

    const o = base(30);
    // Skala an der Fitness ausrichten; Spitzen der Ermüdung während eines
    // mehrtägigen Events werden abgeschnitten, sonst wäre der Rest kaum lesbar
    const maxCtl = Math.max(...[...ctlPast, ...ctlProj].filter((v) => v != null), 50);
    o.yAxis.max = Math.ceil((maxCtl * 1.5) / 20) * 20;
    o.legend = { top: 0, left: 0, icon: "roundRect", itemWidth: 10, itemHeight: 10, textStyle: { color: css("--text-secondary") },
      data: ["Fitness (CTL)", "Ermüdung (ATL)"] };
    o.series = [
      line("Fitness (CTL)", ctlPast, css("--series-1"), false, {
        markLine: { silent: true, symbol: "none", data: [{ xAxis: today, label: { formatter: "heute", color: css("--text-secondary") },
          lineStyle: { color: css("--text-muted"), type: "solid", width: 1 } }, ...evMarks] } }),
      line("Ermüdung (ATL)", atlPast, css("--series-2"), false),
      line("Fitness (CTL)", ctlProj, css("--series-1"), true),
      line("Ermüdung (ATL)", atlProj, css("--series-2"), true, { lineStyle: { width: 1.5, color: css("--series-2"), type: "dashed", opacity: 0.7 } }),
    ];
    charts.main = charts.main || echarts.init(document.getElementById("chart-projection"), null, { renderer: "svg" });
    charts.main.setOption(o, true);

    const p = base(8);
    p.yAxis.min = (v) => Math.max(v.min, -60);
    p.series = [
      line("Form (TSB)", tsbPast, css("--series-3"), false, { areaStyle: { color: css("--series-3"), opacity: 0.12 },
        markLine: { silent: true, symbol: "none", label: { show: false }, lineStyle: { color: css("--text-muted"), type: "solid", width: 1 }, data: [{ yAxis: 0 }] } }),
      line("Form (TSB)", tsbProj, css("--series-3"), true),
    ];
    charts.form = charts.form || echarts.init(document.getElementById("chart-projection-form"), null, { renderer: "svg" });
    charts.form.setOption(p, true);
    echarts.connect([charts.main, charts.form]);
  }

  // --- Kalender ----------------------------------------------------------------
  async function renderCalendar() {
    const first = new Date(state.month.getFullYear(), state.month.getMonth(), 1);
    const last = new Date(state.month.getFullYear(), state.month.getMonth() + 1, 0);
    const start = addDays(first, -((first.getDay() + 6) % 7));
    const end = addDays(last, 6 - ((last.getDay() + 6) % 7));
    document.getElementById("cal-month").textContent = `${MONTHS[first.getMonth()]} ${first.getFullYear()}`;
    const data = await api(`/api/calendar?start=${iso(start)}&end=${iso(end)}`);
    const today = data.context.today;

    workoutIndex = {};
    let html = `<div class="cal-head">Woche</div>` + WEEKDAYS.map((d) => `<div class="cal-head">${d}</div>`).join("");
    for (let w = new Date(start); w <= end; w = addDays(w, 7)) {
      const weekKey = iso(w);
      const week = data.weeks[weekKey];
      let actualH = 0, actualTss = 0;
      const cells = [];
      for (let i = 0; i < 7; i++) {
        const key = iso(addDays(w, i));
        const day = data.days[key];
        const inMonth = parse(key).getMonth() === first.getMonth();
        const isPast = key < today;
        day.activities.forEach((a) => { actualH += a.hours; actualTss += a.tss || 0; });
        const events = day.events.map((e) => `<button class="cal-item ev ${e.main ? "ev-main" : "ev-side"}" data-edit-event="${e.id}"
            title="${esc(e.title)} – bearbeiten">${e.main ? "★ " : ""}${esc(e.title)}${e.days > 1 ? ` (${e.day_index}/${e.days})` : ""}${e.distance_km ? `<span class="ci-meta">${nf0.format(e.distance_km / e.days)} km</span>` : ""}</button>`).join("");
        const acts = day.activities.map((a) => `<div class="cal-item done" data-activity="${a.id}" tabindex="0" role="button"
            title="${esc(a.name || a.category)} – Details anzeigen"><i class="dot" style="background:${css("--series-" + CATEGORY_SLOT[a.category])}"></i>
            <span class="ci-title">${TP.scoreBadge(a.compliance, true)}${esc(a.name || a.category)}</span><span class="ci-meta">${fmtH(a.hours)} · ${nf0.format(a.km)} km${a.tss != null ? ` · ${a.tss}${a.load_basis === "hr" ? "*" : ""} TSS` : ""}</span></div>`).join("");
        // Geplante Einheiten gibt es nur ab Planbeginn (heute bzw. morgen)
        const plans = day.workouts.map((p, idx) => {
          const ref = `${key}#${idx}`;
          workoutIndex[ref] = { ...p, day: key };
          const cross = CROSS[p.kind];
          return `<button class="cal-item plan${cross ? " cross" : ""}${p.missed ? " missed" : ""}" data-workout="${ref}" style="--intensity:${RAMP[INTENSITY[p.kind] ?? 1]}">
            <span class="ci-title">${p.adjusted ? `<span class="ai-spark" title="Angepasst: ${esc(p.adjusted)}">✦</span> ` : ""}${cross ? `<span class="sport">${cross}</span>` : ""}${esc(cross ? p.title.replace(/^(Rudern|Laufen): /, "") : p.title)}</span><span class="ci-meta">${p.missed ? "verpasst · " : ""}${fmtH(p.hours)} · ${p.tss} TSS</span></button>`;
        }).join("");
        const inj = day.injury;
        const injTag = inj ? `<button class="cal-item inj ${inj.status === "pause" ? "inj-pause" : "inj-return"}" data-edit-injury="${inj.id}"
            title="${esc(inj.title)} – bearbeiten">${inj.status === "pause" ? "Pause" : `Wiedereinstieg ${inj.step}/${inj.weeks}`}</button>` : "";
        const empty = !events && !acts && !plans && !inj && !isPast ? `<button class="cal-add" data-new-event-date="${key}" title="Nebenevent an diesem Tag anlegen">+</button>` : "";
        cells.push(`<div class="cal-day${inMonth ? "" : " other"}${key === today ? " today" : ""}${isPast ? " past" : ""}${inj ? " injured-" + inj.status : ""}">
          <div class="cal-date">${parse(key).getDate()}</div>${injTag}${events}${acts}${plans}${empty}</div>`);
      }
      const sum = [];
      if (week) sum.push(`<span class="phase phase-${week.phase.toLowerCase()}"${week.note ? ` title="${esc(week.note)}"` : ""}>${esc(week.phase)}</span>`,
        `<span>Plan ${fmtH(week.planned_hours)}</span><span>${nf0.format(week.planned_tss)} TSS</span>`);
      if (actualH > 0) sum.push(`<span class="muted">Ist ${fmtH(actualH)}</span><span class="muted">${nf0.format(actualTss)} TSS</span>`);
      html += `<div class="cal-week">${sum.join("")}</div>${cells.join("")}`;
    }
    document.getElementById("calendar").innerHTML = html;
  }

  // Geplante Einheit im Overlay
  const workoutDialog = document.getElementById("workout-dialog");
  function fmtStep(st, ftp) {
    const dur = st.seconds ? fmtH(st.seconds / 3600) : "bis Rundentaste";
    const target = st.low != null ? ` · ${st.low}–${st.high} % FTP${ftp ? ` (${Math.round(st.low * ftp / 100)}–${Math.round(st.high * ftp / 100)} W)` : ""}` : "";
    return `<li><span class="st-name">${esc(st.name)}</span><span class="st-meta">${dur}${target}${st.notes ? " · " + esc(st.notes) : ""}</span></li>`;
  }
  function renderSteps(steps, ftp) {
    return `<ol class="steps">${steps.map((st) => st.repeat
      ? `<li class="repeat"><span class="st-name">${st.repeat} ×</span><ol>${st.steps.map((x) => fmtStep(x, ftp)).join("")}</ol></li>`
      : fmtStep(st, ftp)).join("")}</ol>`;
  }

  async function openWorkout(w) {
    document.getElementById("workout-title").textContent = `${w.title} · ${fmtDate(w.day)}`;
    const program = w.program && TP.exercises ? TP.exercises.renderProgram(w.program) : "";
    workoutDialog.classList.toggle("wide", Boolean(program));
    const body = document.getElementById("workout-body");
    body.innerHTML = `
      ${w.missed ? `<p class="missed-note">Diese Einheit wurde nicht absolviert.</p>` : ""}
      <div class="tiles act-tiles">
        <div class="tile"><div class="value">${fmtH(w.hours)}</div><div class="label">Dauer</div></div>
        <div class="tile"><div class="value">${w.tss}</div><div class="label">geplante Belastung (TSS)</div></div>
      </div>
      ${w.adjusted ? `<div class="adjust-note"><span class="ai-spark" aria-hidden="true">✦</span> <strong>Angepasst:</strong> ${esc(w.adjusted)}
        <button type="button" class="btn small" id="adjust-revert" data-day="${w.day}">Anpassung zurücknehmen</button></div>` : ""}
      ${program || `<p>${esc(w.description)}</p>`}
      ${w.id && !w.missed && w.day >= state.today ? `<div class="actions ai-inline">${TP.aiButton("workout", { ref: w.id, title: "Frag KI · Einheit", subtitle: `${w.title} · ${fmtDate(w.day)}`, label: "Frag KI zu dieser Einheit" })}</div>` : ""}
      <div id="workout-structure"></div>
      <div class="garmin-box" id="garmin-box"></div>
      <p class="muted">Der Plan wird bei jeder neuen Aktivität und jeder Änderung an Events oder Verfügbarkeit neu berechnet.</p>`;
    workoutDialog.showModal();
    body.scrollTop = 0;
    const revert = document.getElementById("adjust-revert");
    if (revert) revert.addEventListener("click", async () => {
      revert.disabled = true;
      await fetch(`/api/plan/overrides/${revert.dataset.day}`, { method: "DELETE" });
      workoutDialog.close();
      await reload();
    });
    if (!w.id) return;
    try {
      const [detail, device] = await Promise.all([api(`/api/planned/${w.id}`), api("/api/device")]);
      if (!program && detail.steps.length > 1) {
        document.getElementById("workout-structure").innerHTML = `<h4 class="steps-head">Ablauf auf dem Gerät</h4>${renderSteps(detail.steps, detail.ftp_w)}`;
      }
      if (detail.exportable && !w.missed) renderGarminBox(detail, device);
    } catch (err) {
      document.getElementById("garmin-box").innerHTML = `<p class="form-error">${esc(err.message)}</p>`;
    }
  }

  function renderGarminBox(detail, device) {
    const box = document.getElementById("garmin-box");
    box.innerHTML = `
      <h4>Auf Garmin übertragen ${TP.infoButton("garmin_transfer")}</h4>
      <p class="sub">${device.connected
        ? `Gerät gefunden: <code>${esc(device.path)}</code>`
        : "Kein Garmin-Gerät als Laufwerk gefunden. Gerät per USB anschließen oder die Datei herunterladen."}</p>
      <div class="actions">
        <button class="btn primary" id="garmin-send" ${device.connected ? "" : "disabled"}>Auf Gerät übertragen</button>
        <a class="btn" href="/api/planned/${detail.id}/fit" download="${esc(detail.file_name)}">FIT-Datei herunterladen</a>
        ${device.connected ? "" : `<button class="btn" id="garmin-recheck">Erneut suchen</button>`}
      </div>
      <p class="garmin-status" id="garmin-status" role="status" aria-live="polite"></p>`;
    const status = (t, cls = "") => { const el = document.getElementById("garmin-status"); el.textContent = t; el.className = "garmin-status " + cls; };
    document.getElementById("garmin-recheck")?.addEventListener("click", async () => renderGarminBox(detail, await api("/api/device")));
    document.getElementById("garmin-send")?.addEventListener("click", async (ev) => {
      ev.target.disabled = true;
      status("Wird übertragen …");
      try {
        const r = await api(`/api/planned/${detail.id}/send`, { method: "POST" });
        status(`Übertragen nach ${r.path}. Gerät auswerfen – das Workout erscheint danach unter Training › Workouts.`, "ok");
      } catch (err) {
        status(err.message, "error");
        ev.target.disabled = false;
      }
    });
  }

  // --- Ereignisse --------------------------------------------------------------
  document.addEventListener("click", (e) => {
    const newEv = e.target.closest("[data-new-event]");
    if (newEv) return openEventForm(null, { priority: newEv.dataset.newEvent });
    const newDate = e.target.closest("[data-new-event-date]");
    if (newDate) return openEventForm(null, { priority: "B", start_date: newDate.dataset.newEventDate });
    const edit = e.target.closest("[data-edit-event]");
    if (edit) return openEventForm(state.events.find((x) => String(x.id) === edit.dataset.editEvent));
    const wo = e.target.closest("[data-workout]");
    if (wo) return openWorkout(workoutIndex[wo.dataset.workout]);
    if (e.target.closest("[data-close]")) { e.target.closest("dialog").close(); return; }
    if (e.target === eventDialog) eventDialog.close();
    if (e.target === workoutDialog) workoutDialog.close();
  });
  document.getElementById("cal-prev").addEventListener("click", () => { state.month.setMonth(state.month.getMonth() - 1); renderCalendar(); });
  document.getElementById("cal-next").addEventListener("click", () => { state.month.setMonth(state.month.getMonth() + 1); renderCalendar(); });
  document.getElementById("cal-today").addEventListener("click", () => { state.month = parse(state.today); state.month.setDate(1); renderCalendar(); });
  let resizeTimer;
  window.addEventListener("resize", () => {
    Object.values(charts).forEach((c) => c.resize());
    clearTimeout(resizeTimer);
    resizeTimer = setTimeout(() => state.plan && renderSeason(), 150);
  });


  // --- Saisonübersicht ---------------------------------------------------------
  // Zeitstrahl bis nach dem letzten Hauptevent: Phasen, Entlastungswochen, Events
  // (per Ziehen verschiebbar) und die prognostizierte Fitness.
  const FOCUS = {
    "Grundlage": "Z2-Umfang aufbauen, 1× Tempo pro Woche, Samstag lang",
    "Aufbau": "Sweet Spot und Schwelle, lange Wochenendfahrten",
    "Spezifisch": "eventnah: Back-to-back-Wochenenden, Verpflegung üben",
    "Tapering": "Umfang reduzieren, kurz und knackig",
    "Event": "Vorbelastung, dann los",
    "Regeneration": "locker, viel Ruhe",
    "Verletzung": "Pause – Heilung hat Vorrang",
    "Wiedereinstieg": "Umfang stufenweise von 40 auf 90 %, Intensität erst am Ende",
  };
  const LABEL_W = 96;
  const ROW = { month: 0, phase: 22, deload: 64, events: 92, ctl: 188 };
  const SEASON_H = 300;
  let season = null; // Geometrie der zuletzt gezeichneten Übersicht

  function renderSeason() {
    const host = document.getElementById("season");
    const weeks = state.plan.weeks;
    if (!weeks.length) { host.innerHTML = `<p class="muted">Lege ein Hauptevent an, dann erscheint hier die Saison.</p>`; host.style.height = "auto"; return; }
    const first = parse(weeks[0].start);
    const days = weeks.length * 7;
    const avail = host.parentElement.clientWidth - LABEL_W - 8;
    const dayW = Math.max(3.4, avail / days);
    const width = LABEL_W + days * dayW;
    const xOf = (iso) => LABEL_W + ((parse(iso) - first) / 86400000) * dayW;
    season = { first, dayW, xOf, days };
    host.style.width = `${width}px`;
    host.style.height = `${SEASON_H}px`;
    const parts = [];

    // Zeilenbeschriftungen
    [["Phase", ROW.phase + 8], ["Entlastung", ROW.deload], ["Events", ROW.events + 14], ["Fitness", ROW.ctl + 30]]
      .forEach(([t, y]) => parts.push(`<div class="s-rowlabel" style="top:${y}px">${t}</div>`));

    // Monate
    for (let m = new Date(first.getFullYear(), first.getMonth() + 1, 1); (m - first) / 86400000 < days; m = new Date(m.getFullYear(), m.getMonth() + 1, 1)) {
      const x = xOf(iso(m));
      parts.push(`<div class="s-month" style="left:${x}px">${MONTHS[m.getMonth()].slice(0, 3)}${m.getMonth() === 0 ? " " + m.getFullYear() : ""}</div>`);
      parts.push(`<div class="s-grid" style="left:${x}px"></div>`);
    }

    // Phasen als durchgehende Bänder (Entlastungswochen gehören zu ihrer Phase)
    let i = 0;
    while (i < weeks.length) {
      let j = i;
      while (j + 1 < weeks.length && weeks[j + 1].base_phase === weeks[i].base_phase) j++;
      const phase = weeks[i].base_phase;
      const x0 = xOf(weeks[i].start), x1 = xOf(weeks[j].start) + 7 * dayW;
      const w = x1 - x0 - 3;
      const focus = FOCUS[phase] || "";
      parts.push(`<button class="s-phase phase-${phase.toLowerCase()}" data-month="${weeks[i].start}" style="left:${x0 + 1}px;width:${w}px"
        title="${esc(phase)} · ${fmtShort(weeks[i].start)}–${fmtShort(iso(addDays(parse(weeks[j].start), 6)))} (${j - i + 1} Wochen)\n${esc(focus)}">
        <b>${w > 70 ? esc(phase) : esc(phase.slice(0, 4)) + "."}</b>${w > 260 ? `<span>${esc(focus)}</span>` : ""}</button>`);
      i = j + 1;
    }

    // Wochen: Entlastung markiert, Tooltip mit Planwerten, Klick springt in den Kalender
    const proj = Object.fromEntries(state.plan.projection.map((p) => [p.day, p]));
    weeks.forEach((w) => {
      const x = xOf(w.start);
      const ctl = proj[w.start] ? ` · CTL ${nf0.format(proj[w.start].ctl)}` : "";
      const tip = `Woche ab ${fmtShort(w.start)} · ${w.phase} · Plan ${fmtH(w.planned_hours)}, ${nf0.format(w.planned_tss)} TSS${ctl}${w.note ? "\n" + w.note : ""}`;
      const shifted = w.note && w.note.includes("verschoben");
      const cls = w.phase === "Entlastung" ? "s-week deload" : shifted ? "s-week shifted" : "s-week";
      parts.push(`<button class="${cls}" data-month="${w.start}" style="left:${x + 1}px;width:${7 * dayW - 2}px" title="${esc(tip)}">${w.phase === "Entlastung" ? "E" : shifted ? "↷" : ""}</button>`);
    });

    // Events in Spuren, damit sich nahe Termine nicht überdecken
    const lanes = [];
    const evs = state.events.filter((e) => e.end_date >= weeks[0].start && e.start_date <= iso(addDays(first, days)))
      .sort((a, b) => a.start_date.localeCompare(b.start_date));
    evs.forEach((e) => {
      const xs = xOf(e.start_date), xe = xOf(e.end_date) + dayW;
      const w = Math.max(124, xe - xs);
      // kurze Events: Block um das Datum zentrieren, lange: vom Start bis zum Ende
      const left = xe - xs >= 124 ? xs : xs + (xe - xs) / 2 - w / 2;
      let lane = lanes.findIndex((end) => end < left - 4);
      if (lane < 0) { lane = lanes.length; lanes.push(0); }
      lanes[lane] = left + w;
      const top = ROW.events + Math.min(lane, 1) * 44;
      parts.push(`<div class="s-event ${e.priority === "A" ? "main" : "side"}" tabindex="0" role="button"
        data-event="${e.id}" style="left:${left}px;width:${w}px;top:${top}px"
        title="${esc(e.title)} · ${fmtDate(e.start_date)}${e.days > 1 ? ` (${e.days} Tage)` : ""} – ziehen zum Verschieben, Klick zum Bearbeiten">
        <b>${e.priority === "A" ? "★ " : ""}${esc(e.title)}</b><span class="s-date">${fmtShort(e.start_date)}${e.distance_km ? ` · ${nf0.format(e.distance_km)} km` : ""}</span></div>`);
    });

    // Fitness-Prognose als Linie
    const allPts = state.plan.projection;
    if (allPts.length) {
      // Skala bis zum Start des letzten Hauptevents; der Anstieg während eines
      // mehrtägigen Events wird oben abgeschnitten, sonst wäre der Rest flach
      // Linie bis zum Start des letzten Hauptevents: danach sagt die Prognose wenig
      const lastMain = state.events.filter((e) => e.priority === "A").map((e) => e.start_date).sort().pop();
      const pts = allPts.filter((p) => !lastMain || p.day <= lastMain);
      const vals = pts.map((p) => p.ctl);
      const lo = Math.min(...vals) - 5, hi = Math.max(...vals) + 5;
      const H = 90;
      const y = (v) => ROW.ctl + H - ((Math.min(v, hi) - lo) / (hi - lo)) * H;
      const poly = pts.map((p) => `${(xOf(p.day) + dayW / 2).toFixed(1)},${y(p.ctl).toFixed(1)}`).join(" ");
      const marks = [];
      const label = (p, text, anchor) => marks.push(`<div class="s-ctl-label ${anchor}" style="left:${xOf(p.day)}px;top:${y(p.ctl) - 22}px">${text}</div>`);
      label(pts[0], `heute ${nf0.format(pts[0].ctl)}`, "start");
      state.events.filter((e) => e.priority === "A").forEach((e) => {
        const p = pts.find((q) => q.day === e.start_date);
        if (p) label(p, `Start: CTL ${nf0.format(p.ctl)} · Form ${p.tsb > 0 ? "+" : ""}${nf0.format(p.tsb)}`, "end");
      });
      parts.push(`<svg class="s-ctl" width="${width}" height="${SEASON_H}" aria-hidden="true">
        <polyline points="${poly}" fill="none" stroke="${css("--series-1")}" stroke-width="2.5" stroke-linejoin="round"/></svg>`, ...marks);
    }

    // Heute
    parts.push(`<div class="s-today" style="left:${xOf(state.plan.context.today)}px" title="heute"></div>`);
    host.innerHTML = parts.join("");
  }

  // Ziehen, Klicken und Tastatur auf Events in der Übersicht
  const seasonEl = document.getElementById("season");
  const seasonStatus = (t) => { document.getElementById("season-status").textContent = t; };
  let drag = null;

  async function moveEvent(id, deltaDays) {
    const e = state.events.find((x) => String(x.id) === String(id));
    if (!e || !deltaDays) return;
    let start = addDays(parse(e.start_date), deltaDays);
    if (iso(start) < state.today) start = parse(state.today);
    const body = { title: e.title, start_date: iso(start), days: e.days, priority: e.priority,
      distance_km: e.distance_km, elevation_m: e.elevation_m, notes: e.notes };
    seasonStatus(`${e.title} wird auf ${fmtDate(iso(start))} verschoben …`);
    try {
      await api(`/api/events/${e.id}`, { method: "PUT", body: JSON.stringify(body) });
      await reload();
      seasonStatus(`${e.title} liegt jetzt am ${fmtDate(iso(start))}. Der Plan wurde neu berechnet.`);
      const el = seasonEl.querySelector(`[data-event="${e.id}"]`);
      if (el && document.activeElement === document.body) el.focus();
    } catch (err) {
      seasonStatus(`Verschieben nicht möglich: ${err.message}`);
      await reload();
    }
  }

  seasonEl.addEventListener("pointerdown", (ev) => {
    const el = ev.target.closest(".s-event");
    if (!el || ev.button !== 0) return;
    ev.preventDefault();
    el.setPointerCapture(ev.pointerId);
    const e = state.events.find((x) => String(x.id) === el.dataset.event);
    drag = { el, id: el.dataset.event, x0: ev.clientX, days: 0, start: e.start_date, label: el.querySelector(".s-date") };
    el.classList.add("dragging");
  });
  seasonEl.addEventListener("pointermove", (ev) => {
    if (!drag) return;
    let days = Math.round((ev.clientX - drag.x0) / season.dayW);
    const minDays = Math.round((parse(state.today) - parse(drag.start)) / 86400000);
    days = Math.max(days, minDays);
    drag.days = days;
    drag.el.style.transform = `translateX(${days * season.dayW}px)`;
    drag.label.textContent = fmtShort(iso(addDays(parse(drag.start), days))) + (days ? ` (${days > 0 ? "+" : ""}${days} T.)` : "");
  });
  const endDrag = (ev) => {
    if (!drag) return;
    const { el, id, days } = drag;
    drag = null;
    el.classList.remove("dragging");
    if (ev.type === "pointercancel") { renderSeason(); return; }
    if (days === 0) { el.style.transform = ""; openEventForm(state.events.find((x) => String(x.id) === id)); return; }
    moveEvent(id, days);
  };
  seasonEl.addEventListener("pointerup", endDrag);
  seasonEl.addEventListener("pointercancel", endDrag);

  // Tastatur: Pfeile verschieben um einen Tag (mit Umschalt um eine Woche), Enter bearbeitet
  let keyMove = { id: null, days: 0, timer: null };
  seasonEl.addEventListener("keydown", (ev) => {
    const el = ev.target.closest(".s-event");
    if (!el) return;
    if (ev.key === "Enter" || ev.key === " ") { ev.preventDefault(); openEventForm(state.events.find((x) => String(x.id) === el.dataset.event)); return; }
    if (ev.key !== "ArrowLeft" && ev.key !== "ArrowRight") return;
    ev.preventDefault();
    const step = (ev.key === "ArrowLeft" ? -1 : 1) * (ev.shiftKey ? 7 : 1);
    if (keyMove.id !== el.dataset.event) keyMove = { id: el.dataset.event, days: 0, timer: null };
    keyMove.days += step;
    el.style.transform = `translateX(${keyMove.days * season.dayW}px)`;
    const e = state.events.find((x) => String(x.id) === el.dataset.event);
    el.querySelector(".s-date").textContent = fmtShort(iso(addDays(parse(e.start_date), keyMove.days)));
    clearTimeout(keyMove.timer);
    keyMove.timer = setTimeout(() => { const { id, days } = keyMove; keyMove = { id: null, days: 0, timer: null }; moveEvent(id, days); }, 700);
  });

  // Klick auf Phase oder Woche: Kalender auf diesen Monat
  seasonEl.addEventListener("click", (ev) => {
    const target = ev.target.closest("[data-month]");
    if (!target) return;
    state.month = parse(target.dataset.month);
    state.month.setDate(1);
    renderCalendar().then(() => document.getElementById("calendar-section").scrollIntoView({ behavior: "smooth", block: "start" }));
  });

  // Offene Zuordnungen: Aktivitäten, bei denen unklar ist, welche Einheit gemeint war
  async function renderOpenAssignments() {
    const open = await api("/api/compliance/open");
    const box = document.getElementById("assign-banner");
    box.hidden = !open.length;
    if (!open.length) return;
    box.innerHTML = `<h2>Bitte Zuordnung bestätigen ${TP.infoButton("compliance")}</h2>
      <p class="sub">Bei ${open.length === 1 ? "dieser Aktivität" : `diesen ${open.length} Aktivitäten`} ist nicht eindeutig, welche geplante Einheit gemeint war.</p>
      <div class="assign-list">${open.map((o) => `<button class="btn" data-activity="${o.activity_id}">
        ${fmtDate(o.date.slice(0, 10))} · ${esc(o.name || o.category)}${o.compliance.planned_title ? ` <span class="muted">→ ${esc(o.compliance.planned_title)}?</span>` : ""}</button>`).join("")}</div>`;
  }
  document.addEventListener("tp:assignment", () => { renderOpenAssignments(); renderCalendar(); });

  async function reload() {
    let injuries;
    [state.plan, state.events, injuries] = await Promise.all([api("/api/plan"), api("/api/events"), api("/api/injuries")]);
    state.injuries = injuries.injuries;
    state.today = state.plan.context.today;
    if (!state.month) { state.month = parse(state.today); state.month.setDate(1); }
    renderStatus();
    renderEvents();
    renderInjuries();
    renderSeason();
    await Promise.all([renderCalendar(), renderProjection(), renderOpenAssignments()]);
  }

  renderAvailability();
  renderOptions();
  reload();
  // KI-Vorschläge übernommen → Plan neu laden
  window.addEventListener("tp:plan-changed", () => reload());
})();
