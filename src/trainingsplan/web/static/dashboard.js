// Dashboard: lädt /api/dashboard und zeichnet Kennzahlen, Diagramme und Tabellen.
(function () {
  "use strict";

  // Feste Farbe je Kategorie (Reihenfolge wie im Backend, Slot 1–6)
  const CATEGORY_SLOT = { "Rad": 1, "eBike": 2, "Sonstige": 3, "Laufen": 4, "Rudern": 5, "Kraft": 6 };
  const nf0 = new Intl.NumberFormat("de-DE", { maximumFractionDigits: 0 });
  const nf1 = new Intl.NumberFormat("de-DE", { maximumFractionDigits: 1, minimumFractionDigits: 1 });
  const charts = {};
  let state = { range: localStorageGet("range") || "1y" };

  function localStorageGet(key) {
    try { return localStorage.getItem("tp." + key); } catch { return null; }
  }
  function localStorageSet(key, value) {
    try { localStorage.setItem("tp." + key, value); } catch { /* ignorieren */ }
  }

  function css(name) {
    return getComputedStyle(document.body).getPropertyValue(name).trim();
  }
  function series(slot) { return css("--series-" + slot); }

  function fmtDate(iso) {
    const [y, m, d] = iso.slice(0, 10).split("-");
    return `${d}.${m}.${y}`;
  }
  function fmtHours(h) {
    const hh = Math.floor(h);
    const mm = Math.round((h - hh) * 60);
    return `${hh}:${String(mm).padStart(2, "0")} h`;
  }
  function esc(s) {
    return String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  }

  // Gemeinsame Diagramm-Grundlage: zurückhaltendes Raster, Tooltip mit Fadenkreuz.
  function base() {
    const text = css("--text-secondary");
    const grid = css("--grid");
    return {
      animation: false,
      textStyle: { fontFamily: getComputedStyle(document.body).fontFamily, color: text },
      grid: { left: 8, right: 16, top: 30, bottom: 4, containLabel: true },
      tooltip: {
        trigger: "axis",
        axisPointer: { type: "line", lineStyle: { color: css("--text-muted") } },
        backgroundColor: css("--surface-1"),
        borderColor: css("--border"),
        textStyle: { color: css("--text-primary"), fontSize: 12 },
      },
      legend: { top: 0, left: 0, icon: "roundRect", itemWidth: 10, itemHeight: 10,
                textStyle: { color: text } },
      xAxis: { axisLine: { lineStyle: { color: grid } }, axisTick: { show: false },
               axisLabel: { color: text } },
      yAxis: { splitLine: { lineStyle: { color: grid } }, axisLabel: { color: text } },
    };
  }

  function chart(id) {
    if (!charts[id]) charts[id] = echarts.init(document.getElementById(id), null, { renderer: "svg" });
    return charts[id];
  }

  function line(name, data, slot, extra = {}) {
    return Object.assign({
      name, type: "line", data, showSymbol: false, symbolSize: 8,
      lineStyle: { width: 2, color: series(slot) }, itemStyle: { color: series(slot) },
      emphasis: { focus: "series" },
    }, extra);
  }

  // ---------------------------------------------------------------------------
  function renderKpis(d) {
    const k = d.kpis;
    const tiles = [
      [nf0.format(k.activities), "", "Aktivitäten", "activities"],
      [nf0.format(k.hours), "h", "Trainingszeit gesamt", "hours"],
      [nf0.format(k.bike_km), "km", "Rad (ohne eBike)", "bike_km"],
      [nf0.format(k.elevation_m), "hm", "Höhenmeter", "elevation"],
      [nf1.format(k.bike_hours_per_week), "h", "Rad pro Woche (Ø)", "bike_per_week"],
      [nf0.format(k.long_rides), "", "Fahrten ab 4 h", "long_rides"],
      [nf0.format(k.longest_ride_km), "km", "Längste Fahrt", "longest"],
      [nf1.format(k.cross_hours), "h", "Laufen, Rudern, Kraft", "cross_hours"],
    ];
    document.getElementById("kpis").innerHTML = tiles.map(([v, u, l, key]) =>
      `<div class="tile">${infoButton(key)}<div class="value">${v}<span class="unit">${u}</span></div><div class="label">${l}</div></div>`
    ).join("");

    const c = d.current;
    const tsbText = c.tsb == null ? "–" : (c.tsb > 0 ? "+" : "") + nf0.format(c.tsb);
    const today = [
      [c.ctl == null ? "–" : nf0.format(c.ctl), "Fitness (CTL) heute", "ctl"],
      [c.atl == null ? "–" : nf0.format(c.atl), "Ermüdung (ATL) heute", "atl"],
      [tsbText, "Form (TSB) heute", "tsb"],
    ];
    document.getElementById("today").innerHTML = today.map(([v, l, key]) =>
      `<div class="tile">${infoButton(key)}<div class="value">${v}</div><div class="label">${l}</div></div>`
    ).join("");
  }

  function renderFitness(d) {
    const f = d.fitness;
    const o = base();
    o.xAxis = Object.assign(o.xAxis, { type: "category", data: f.days, boundaryGap: false,
      axisLabel: { color: css("--text-secondary"), formatter: (v) => fmtDate(v).slice(3) } });
    o.yAxis = Object.assign(o.yAxis, { type: "value" });
    o.tooltip.valueFormatter = (v) => nf1.format(v);
    o.series = [line("Fitness (CTL)", f.ctl, 1), line("Ermüdung (ATL)", f.atl, 2)];
    chart("chart-fitness").setOption(o, true);

    const p = base();
    p.grid.top = 8;
    p.legend = { show: false };
    p.xAxis = Object.assign(p.xAxis, { type: "category", data: f.days, boundaryGap: false,
      axisLabel: { color: css("--text-secondary"), formatter: (v) => fmtDate(v).slice(3) } });
    p.yAxis = Object.assign(p.yAxis, { type: "value" });
    p.tooltip.valueFormatter = (v) => (v > 0 ? "+" : "") + nf1.format(v);
    p.series = [line("Form (TSB)", f.tsb, 3, {
      areaStyle: { color: series(3), opacity: 0.12 },
      markLine: { silent: true, symbol: "none", label: { show: false },
                  lineStyle: { color: css("--text-muted"), type: "solid", width: 1 },
                  data: [{ yAxis: 0 }] },
    })];
    chart("chart-form").setOption(p, true);
    echarts.connect([chart("chart-fitness"), chart("chart-form")]);
  }

  function renderWeekly(d) {
    const w = d.weekly;
    const o = base();
    o.xAxis = Object.assign(o.xAxis, { type: "category", data: w.weeks,
      axisLabel: { color: css("--text-secondary"), formatter: (v) => fmtDate(v).slice(0, 6) } });
    o.yAxis = Object.assign(o.yAxis, { type: "value" });
    o.tooltip.axisPointer = { type: "shadow" };
    o.tooltip.formatter = (items) => {
      const i = items[0].dataIndex;
      const total = items.reduce((s, it) => s + (it.value || 0), 0);
      const rows = items.filter((it) => it.value > 0).map((it) =>
        `${it.marker}${it.seriesName}: <b>${fmtHours(it.value)}</b>`).join("<br>");
      return `Woche ab ${fmtDate(w.weeks[i])}<br>${rows}<br>Gesamt: <b>${fmtHours(total)}</b>` +
        ` · ${nf0.format(w.km[i])} km · ${nf0.format(w.tss[i])} TSS`;
    };
    // Kategorien ohne Stunden im Zeitraum weglassen; Farben bleiben fest je Kategorie
    const cats = Object.keys(w.hours).filter((c) => w.hours[c].some((v) => v > 0));
    o.series = cats.map((cat, idx) => ({
      name: cat, type: "bar", stack: "h", data: w.hours[cat], barMaxWidth: 18,
      itemStyle: {
        color: series(CATEGORY_SLOT[cat]),
        borderColor: css("--surface-1"), borderWidth: 1,
        borderRadius: idx === cats.length - 1 ? [3, 3, 0, 0] : 0,
      },
      emphasis: { focus: "series" },
    }));
    chart("chart-weekly").setOption(o, true);
  }

  function renderCategories(d) {
    const rows = d.categories;
    const maxH = Math.max(...rows.map((r) => r.hours), 1);
    const total = rows.reduce((sum, r) => sum + r.hours, 0) || 1;
    document.getElementById("table-categories").innerHTML = rows.length ? `
      <thead><tr><th>Sportart</th><th class="num">Einheiten</th><th class="num">Stunden</th>
        <th class="share-col">Anteil an der Zeit</th><th class="num">km</th><th class="num">TSS</th></tr></thead>
      <tbody>${rows.map((r) => `<tr>
        <td><span class="swatch" style="background:${series(CATEGORY_SLOT[r.category])}"></span>${r.category}</td>
        <td class="num">${nf0.format(r.count)}</td>
        <td class="num">${nf1.format(r.hours)}</td>
        <td class="share-col"><span class="share-bar" style="width:${(r.hours / maxH) * 100}%;background:${series(CATEGORY_SLOT[r.category])}"></span>
          <span class="share-val">${nf0.format((r.hours / total) * 100)} %</span></td>
        <td class="num">${r.km ? nf0.format(r.km) : "–"}</td>
        <td class="num">${nf0.format(r.tss)}</td></tr>`).join("")}</tbody>`
      : `<tbody><tr><td class="muted">Keine Aktivitäten im Zeitraum</td></tr></tbody>`;
  }

  function renderYears(d) {
    const years = d.years;
    const o = base();
    o.grid.right = 96;
    const months = ["Jan", "Feb", "Mär", "Apr", "Mai", "Jun", "Jul", "Aug", "Sep", "Okt", "Nov", "Dez"];
    const monthStarts = [1, 32, 60, 91, 121, 152, 182, 213, 244, 274, 305, 335];
    o.xAxis = Object.assign(o.xAxis, { type: "value", min: 1, max: 366, interval: 30.5,
      axisLabel: { color: css("--text-secondary"),
        formatter: (v) => { const i = monthStarts.findIndex((s) => Math.abs(s - v) < 16); return i >= 0 ? months[i] : ""; } },
      splitLine: { show: false } });
    o.yAxis = Object.assign(o.yAxis, { type: "value",
      axisLabel: { color: css("--text-secondary"), formatter: (v) => nf0.format(v) } });
    o.tooltip.formatter = (items) => {
      const day = items[0].value[0];
      const dt = new Date(2001, 0, day);
      return `${dt.getDate()}. ${months[dt.getMonth()]}<br>` + items.map((it) =>
        `${it.marker}${it.seriesName}: <b>${nf0.format(it.value[1])} km</b>`).join("<br>");
    };
    const recentYears = years.slice(-5);
    const last = recentYears.length - 1;
    o.series = recentYears.map((y, i) => line(String(y.year), y.points, i + 1, {
      step: "end",
      lineStyle: { width: i === last ? 3 : 2, color: series(i + 1) },
      // Direktbeschriftung nur für das laufende Jahr; die übrigen über die Legende
      endLabel: { show: i === last, color: css("--text-primary"), fontWeight: 600,
                  formatter: (p) => `${p.seriesName}: ${nf0.format(p.value[1])} km` },
    }));
    chart("chart-years").setOption(o, true);
  }

  function renderFtp(d) {
    const o = base();
    o.xAxis = Object.assign(o.xAxis, { type: "time",
      axisLabel: { color: css("--text-secondary"), formatter: "{MM}.{yyyy}" }, splitLine: { show: false } });
    o.yAxis = Object.assign(o.yAxis, { type: "value", scale: true });
    o.tooltip.valueFormatter = (v) => `${v} W`;
    const device = d.ftp.device.slice();
    // Treppenlinie bis heute fortführen, damit der aktuelle Wert sichtbar ist
    if (device.length) device.push([d.period.end, device[device.length - 1][1]]);
    o.series = [line("Gerät", device, 1, { step: "end" })];
    if (d.ftp.manual.length) {
      o.series.push({ name: "Manuell", type: "scatter", data: d.ftp.manual, symbolSize: 10,
        itemStyle: { color: series(2), borderColor: css("--surface-1"), borderWidth: 2 } });
    }
    chart("chart-ftp").setOption(o, true);
  }

  // ---------------------------------------------------------------------------
  // Aktivitäten: eine scrollbare Tabelle mit Sortierung und Mindestwert-Filtern
  const ART_GROUPS = [
    ["Rad", ["Rad", "eBike"]], ["Kraft", ["Kraft"]], ["Rudern", ["Rudern"]],
    ["Laufen", ["Laufen"]], ["Sonstiges", ["Sonstige"]],
  ];
  const COLUMNS = [
    { key: "date", label: "Datum" },
    { key: "name", label: "Name", filter: "text" },
    { key: "category", label: "Art", filter: "art" },
    { key: "hours", label: "Dauer", num: true, filter: "min", unit: "h", hint: "z. B. 4 oder 4:30" },
    { key: "km", label: "km", num: true, filter: "min", unit: "km" },
    { key: "elevation_m", label: "hm", num: true, filter: "min", unit: "hm" },
    { key: "np_w", label: "NP", num: true, filter: "min", unit: "W" },
    { key: "avg_hr", label: "Ø HF", num: true },
    { key: "tss", label: "TSS", num: true },
    { key: "plan_score", label: "Plan", num: true, info: "compliance" },
  ];
  const DEFAULT_SORT = { key: "date", dir: "desc" };
  const act = {
    rows: [],
    sort: readJson("actSort") || { ...DEFAULT_SORT },
    filter: Object.assign({ art: ART_GROUPS.map(([g]) => g) }, readJson("actFilter") || {}),
  };

  function readJson(key) {
    try { return JSON.parse(localStorageGet(key) || "null"); } catch { return null; }
  }
  function saveAct() {
    localStorageSet("actSort", JSON.stringify(act.sort));
    localStorageSet("actFilter", JSON.stringify(act.filter));
  }

  // "4,5" → 4.5; bei der Dauer auch "4:30" → 4.5
  function parseMin(text, col) {
    const t = String(text ?? "").trim().replace(",", ".");
    if (!t) return null;
    if (col === "hours" && t.includes(":")) {
      const [h, m] = t.split(":");
      const v = Number(h || 0) + Number(m || 0) / 60;
      return Number.isFinite(v) ? v : null;
    }
    const v = Number(t);
    return Number.isFinite(v) ? v : null;
  }

  function artSummary() {
    const sel = act.filter.art;
    if (sel.length === ART_GROUPS.length) return "Alle";
    if (!sel.length) return "Keine";
    return sel.join(", ");
  }

  function filterControl(c) {
    if (c.filter === "art") {
      return `<details class="art-filter"><summary>${esc(artSummary())}</summary><div class="art-menu">
        ${ART_GROUPS.map(([g]) => `<label><input type="checkbox" data-art="${g}" ${act.filter.art.includes(g) ? "checked" : ""}> ${g}</label>`).join("")}
        <button type="button" class="link-btn" data-art-all>Alle</button></div></details>`;
    }
    if (c.filter === "text") {
      return `<input class="text-filter" type="search" data-text="${c.key}" value="${esc(act.filter[c.key] ?? "")}"
        placeholder="enthält …" aria-label="Name enthält" title="Nur Aktivitäten, deren Name diesen Text enthält (Groß-/Kleinschreibung egal)">`;
    }
    if (c.filter === "min") {
      return `<input class="min-filter" type="text" inputmode="decimal" data-min="${c.key}"
        value="${esc(act.filter[c.key] ?? "")}" placeholder="≥ ${c.unit}" aria-label="${c.label} mindestens (${c.unit})"
        title="Nur Einheiten ab diesem Wert${c.hint ? " – " + c.hint : ""}">`;
    }
    return "";
  }

  function renderActivityHead() {
    const table = document.getElementById("table-activities");
    const cells = COLUMNS.map((c) => {
      const active = act.sort.key === c.key;
      const aria = active ? (act.sort.dir === "asc" ? "ascending" : "descending") : "none";
      const arrow = active ? (act.sort.dir === "asc" ? "▲" : "▼") : "";
      return `<th class="${c.num ? "num " : ""}sortable" aria-sort="${aria}">
        <div class="th-title"><button type="button" class="sort-btn" data-sort="${c.key}" title="Nach ${c.label} sortieren">${c.label}<span class="sort-arrow" aria-hidden="true">${arrow}</span></button>${c.info ? infoButton(c.info) : ""}</div>
        <div class="th-filter">${filterControl(c)}</div></th>`;
    }).join("");
    table.innerHTML = `<thead><tr>${cells}</tr></thead><tbody></tbody>`;
  }

  // Nur Pfeile und aria-sort aktualisieren, damit Filtereingaben den Fokus behalten
  function updateSortIndicators() {
    actTable.querySelectorAll("th.sortable").forEach((th) => {
      const key = th.querySelector("[data-sort]").dataset.sort;
      const active = act.sort.key === key;
      th.setAttribute("aria-sort", active ? (act.sort.dir === "asc" ? "ascending" : "descending") : "none");
      th.querySelector(".sort-arrow").textContent = active ? (act.sort.dir === "asc" ? "▲" : "▼") : "";
    });
  }

  function filteredSorted() {
    const cats = new Set(ART_GROUPS.filter(([g]) => act.filter.art.includes(g)).flatMap(([, c]) => c));
    const mins = COLUMNS.filter((c) => c.filter === "min")
      .map((c) => [c.key, parseMin(act.filter[c.key], c.key)]).filter(([, v]) => v != null);
    const texts = COLUMNS.filter((c) => c.filter === "text")
      .map((c) => [c.key, String(act.filter[c.key] ?? "").trim().toLocaleLowerCase("de")]).filter(([, v]) => v);
    const rows = act.rows.filter((r) => cats.has(r.category)
      && mins.every(([k, v]) => r[k] != null && r[k] >= v)
      && texts.every(([k, v]) => String(r[k] ?? "").toLocaleLowerCase("de").includes(v)));
    const { key, dir } = act.sort;
    const sign = dir === "asc" ? 1 : -1;
    const value = (r) => key === "plan_score" && r.plan_confirm ? null : r[key];
    return rows.sort((a, b) => {
      const va = value(a), vb = value(b);
      if (va == null && vb == null) return 0;
      if (va == null) return 1;   // leere Werte immer ans Ende
      if (vb == null) return -1;
      if (typeof va === "string") return sign * va.localeCompare(vb, "de");
      return sign * (va - vb);
    });
  }

  function renderActivityBody() {
    const rows = filteredSorted();
    const tbody = document.querySelector("#table-activities tbody");
    document.getElementById("act-count").textContent =
      rows.length === act.rows.length ? `${nf0.format(rows.length)} Aktivitäten.`
        : `${nf0.format(rows.length)} von ${nf0.format(act.rows.length)} Aktivitäten.`;
    if (!rows.length) {
      tbody.innerHTML = `<tr><td colspan="${COLUMNS.length}" class="muted">${act.rows.length ? "Keine Aktivität passt zu den Filtern" : "Keine Einträge im Zeitraum"}</td></tr>`;
      return;
    }
    tbody.innerHTML = rows.map((r) => `<tr class="clickable" data-activity="${r.id}" tabindex="0" title="Details anzeigen">
      <td>${fmtDate(r.date)} ${r.date.slice(11)}</td>
      <td>${esc(r.name) || '<span class="muted">–</span>'}</td>
      <td><span class="swatch" style="background:${series(CATEGORY_SLOT[r.category])}"></span>${r.category}</td>
      <td class="num">${fmtHours(r.hours)}</td>
      <td class="num">${nf1.format(r.km)}</td>
      <td class="num">${nf0.format(r.elevation_m)}</td>
      <td class="num">${r.np_w ? r.np_w + " W" : "–"}</td>
      <td class="num">${r.avg_hr ?? "–"}</td>
      <td class="num" title="${r.load_basis === "hr" ? "aus Herzfrequenz" : r.load_basis === "power" ? "aus Leistung" : ""}">${r.tss ?? "–"}${r.load_basis === "hr" ? "*" : ""}</td>
      <td class="num">${r.plan_confirm ? TP.scoreBadge({ needs_confirmation: true }) : r.plan_score != null ? TP.scoreBadge({ score: r.plan_score, rating: r.plan_score >= 8 ? "gut" : r.plan_score >= 5 ? "teilweise" : "abweichend", planned_title: r.plan_title }) : '<span class="muted">–</span>'}</td>
    </tr>`).join("");
  }

  function activityTable(rows) {
    act.rows = rows;
    if (!document.querySelector("#table-activities thead")) renderActivityHead();
    renderActivityBody();
  }

  const actTable = document.getElementById("table-activities");
  actTable.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-sort]");
    if (btn) {
      const key = btn.dataset.sort;
      const numeric = COLUMNS.find((c) => c.key === key)?.num || key === "date";
      act.sort = act.sort.key === key
        ? { key, dir: act.sort.dir === "asc" ? "desc" : "asc" }
        : { key, dir: numeric ? "desc" : "asc" };
      saveAct(); updateSortIndicators(); renderActivityBody();
      return;
    }
    if (e.target.closest("[data-art-all]")) {
      act.filter.art = ART_GROUPS.map(([g]) => g);
      actTable.querySelectorAll("[data-art]").forEach((cb) => { cb.checked = true; });
      actTable.querySelector(".art-filter summary").textContent = artSummary();
      saveAct(); renderActivityBody();
    }
  });
  actTable.addEventListener("change", (e) => {
    if (!e.target.matches("[data-art]")) return;
    act.filter.art = [...actTable.querySelectorAll("[data-art]:checked")].map((cb) => cb.dataset.art);
    actTable.querySelector(".art-filter summary").textContent = artSummary();
    saveAct(); renderActivityBody();
  });
  actTable.addEventListener("input", (e) => {
    if (e.target.matches("[data-text]")) {
      const v = e.target.value;
      if (v.trim()) act.filter[e.target.dataset.text] = v; else delete act.filter[e.target.dataset.text];
      saveAct(); renderActivityBody();
      return;
    }
    if (!e.target.matches("[data-min]")) return;
    const v = e.target.value.trim();
    if (v) act.filter[e.target.dataset.min] = v; else delete act.filter[e.target.dataset.min];
    e.target.classList.toggle("invalid", !!v && parseMin(v, e.target.dataset.min) == null);
    saveAct(); renderActivityBody();
  });
  // Klicks in die Filterzeile öffnen keine Aktivität; Menü schließt bei Klick außerhalb
  document.addEventListener("click", (e) => {
    const d = actTable.querySelector(".art-filter[open]");
    if (d && !d.contains(e.target)) d.open = false;
  });

  const infoButton = (key) => window.TP.infoButton(key);

  // ---------------------------------------------------------------------------
  async function load() {
    document.querySelectorAll("[data-range]").forEach((b) =>
      b.setAttribute("aria-pressed", String(b.dataset.range === state.range)));
    const res = await fetch(`/api/dashboard?range=${state.range}`);
    const d = await res.json();
    const empty = d.kpis.activities === 0 && !d.has_any;
    document.getElementById("empty").hidden = !empty;
    document.getElementById("content").hidden = empty;
    if (empty) return;

    document.getElementById("period").textContent = `${fmtDate(d.period.start)} – ${fmtDate(d.period.end)}`;
    renderKpis(d);
    renderFitness(d);
    renderWeekly(d);
    renderCategories(d);
    renderYears(d);
    renderFtp(d);
    activityTable(d.activities);
  }

  document.addEventListener("tp:assignment", () => load());
  document.querySelectorAll("[data-range]").forEach((b) => b.addEventListener("click", () => {
    state.range = b.dataset.range;
    localStorageSet("range", state.range);
    load();
  }));
  window.addEventListener("resize", () => Object.values(charts).forEach((c) => c.resize()));
  window.matchMedia("(prefers-color-scheme: dark)").addEventListener("change", load);
  load();
})();
