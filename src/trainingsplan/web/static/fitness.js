// Fitnessalter: lädt /api/fitness, zeichnet Kennzahlen, Diagramme, Formulare.
(function () {
  "use strict";

  const css = TP.css;
  const esc = TP.esc;
  const nf0 = new Intl.NumberFormat("de-DE", { maximumFractionDigits: 0 });
  const nf1 = new Intl.NumberFormat("de-DE", { maximumFractionDigits: 1, minimumFractionDigits: 1 });
  const charts = {};
  let data = null;

  const fmtDate = (iso) => { const [y, m, d] = iso.slice(0, 10).split("-"); return `${d}.${m}.${y}`; };
  const todayIso = () => new Date().toLocaleDateString("sv-SE");

  function fmtAge(fa) {
    if (!fa) return "–";
    if (fa.below_min) return "≤ 20";
    if (fa.above_max) return "≥ 90";
    return nf0.format(fa.years);
  }

  function chart(id) {
    const el = document.getElementById(id);
    if (!charts[id]) charts[id] = echarts.init(el, null, { renderer: "svg" });
    return charts[id];
  }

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
        backgroundColor: css("--surface-1"), borderColor: css("--border"),
        textStyle: { color: css("--text-primary"), fontSize: 12 },
      },
      legend: { top: 0, left: 0, icon: "roundRect", itemWidth: 10, itemHeight: 10, textStyle: { color: text } },
      xAxis: { axisLine: { lineStyle: { color: grid } }, axisTick: { show: false }, axisLabel: { color: text } },
      yAxis: { splitLine: { lineStyle: { color: grid } }, axisLabel: { color: text } },
    };
  }

  // --- Kennzahlen ----------------------------------------------------------------

  function tile(label, value, unit, sub, info, extra = "") {
    return `<div class="tile">
      <div class="label">${label} ${info ? TP.infoButton(info) : ""}</div>
      <div class="value">${value}${unit ? `<span class="unit">${unit}</span>` : ""}${extra}</div>
      ${sub ? `<div class="label">${sub}</div>` : ""}
    </div>`;
  }

  function estimateTile(label, est, info, missingHint) {
    if (!est || est.vo2max == null) {
      return tile(label, "–", "", missingHint, info);
    }
    return tile(label, fmtAge(est.fitness_age), " Jahre",
      `VO2max ${nf1.format(est.vo2max)} ml/kg/min · ${est.percentile}. Perzentil`, info);
  }

  function renderTiles() {
    const t = [];
    t.push(tile("Lebensalter", data.age != null ? nf1.format(data.age) : "–", data.age != null ? " Jahre" : "",
      data.age == null ? "Geburtsdatum fehlt" : "", null));
    const pHint = data.power && data.power.missing ? "Gewicht fehlt"
      : "keine Leistungsdaten in den letzten 90 Tagen";
    t.push(estimateTile("Fitnessalter (Leistung)", data.power, "fa_power", data.age == null ? "Profil fehlt" : pHint));
    const hHint = data.hunt && data.hunt.missing && data.hunt.missing.length ? `fehlt: ${data.hunt.missing.join(", ")}` : "Profil fehlt";
    t.push(estimateTile("Fitnessalter (HUNT)", data.hunt, "fa_hunt", hHint));

    const bp = data.blood_pressure;
    t.push(bp
      ? tile(`Blutdruck Ø ${bp.days} Tage`, `${bp.systolic}/${bp.diastolic}`, " mmHg",
          `${bp.count} Messung${bp.count === 1 ? "" : "en"}`, "fa_bp",
          ` <span class="pill pill-${bp.status}">${esc(bp.category)}</span>`)
      : tile("Blutdruck", "–", "", "keine Messung in 30 Tagen", "fa_bp"));

    const rhr = data.hunt && data.hunt.inputs;
    t.push(tile("Ruhepuls", rhr && rhr.rest_hr_bpm ? nf0.format(rhr.rest_hr_bpm) : "–", rhr && rhr.rest_hr_bpm ? " /min" : "",
      rhr && rhr.rest_hr_date ? `am ${fmtDate(rhr.rest_hr_date)}` : "noch nicht eingetragen", null));
    const w = data.weight;
    t.push(tile("Gewicht", w.kg ? nf1.format(w.kg) : "–", w.kg ? " kg" : "",
      w.kg ? `${w.source}, ${fmtDate(w.date)}${data.bmi ? ` · BMI ${nf1.format(data.bmi)}` : ""}` : "noch nicht eingetragen", null));
    document.getElementById("tiles").innerHTML = t.join("");
  }

  // --- Details der beiden Schätzungen -------------------------------------------

  function facts(rows) {
    return rows.map(([k, v]) => `<div><dt>${k}</dt><dd>${v}</dd></div>`).join("");
  }

  function renderFacts() {
    const p = data.power;
    let html;
    if (data.age == null) html = facts([["Hinweis", "Bitte zuerst das Profil ausfüllen."]]);
    else if (!p) html = facts([["Hinweis", "In den letzten 90 Tagen keine Fahrt mit Leistungsmesser."]]);
    else if (p.missing) html = facts([["Beste 5 min", `${nf0.format(p.best_5min_w)} W`], ["Hinweis", "Gewicht fehlt – bitte eine Messung eintragen."]]);
    else {
      html = facts([
        ["Beste 5 Minuten", `${nf0.format(p.best_5min_w)} W · ${nf1.format(p.w_per_kg)} W/kg`],
        ["Gefahren am", `<a href="#" data-activity="${p.activity_id}">${fmtDate(p.activity_date)} · ${esc(p.activity_name)}</a>`],
        ["Gewicht", `${nf1.format(p.weight_kg)} kg (${esc(p.weight_source)}${p.weight_date ? ", " + fmtDate(p.weight_date) : ""})`],
        ["VO2max", `10,8 × ${nf1.format(p.w_per_kg)} + 7 = <strong>${nf1.format(p.vo2max)}</strong> ml/kg/min`],
        ["Ø Gleichaltrige", `${nf1.format(p.reference_mean)} ml/kg/min`],
        ["Fitnessalter", `<strong>${fmtAge(p.fitness_age)} Jahre</strong>`],
      ]);
    }
    document.getElementById("facts-power").innerHTML = html;

    const h = data.hunt;
    if (!h) {
      document.getElementById("facts-hunt").innerHTML = facts([["Hinweis", "Bitte zuerst das Profil ausfüllen."]]);
      return;
    }
    const i = h.inputs;
    const pa = i.pa;
    const rows = [
      ["Taillenumfang", i.waist_cm ? `${nf1.format(i.waist_cm)} cm (${fmtDate(i.waist_date)})` : "<em>fehlt</em>"],
      ["Ruhepuls", i.rest_hr_bpm ? `${nf0.format(i.rest_hr_bpm)} /min (${fmtDate(i.rest_hr_date)})` : "<em>fehlt</em>"],
      [`Aktivitätsindex ${TP.infoButton("fa_pa")}`,
        `${nf1.format(pa.value)} von 15 <span class="muted">(Häufigkeit ${nf1.format(pa.frequency)} × Intensität ${pa.intensity} × Dauer ${pa.duration.toLocaleString("de-DE")})</span>`],
      ["Grundlage", `${nf1.format(pa.sessions_per_week)} Einheiten/Woche, typisch ${pa.median_minutes ?? "–"} min, ${nf1.format(pa.hard_per_week)} harte/Woche (letzte ${pa.weeks} Wochen)`],
    ];
    if (h.vo2max != null) {
      rows.push(["VO2max", `<strong>${nf1.format(h.vo2max)}</strong> ml/kg/min`]);
      rows.push(["Fitnessalter", `<strong>${fmtAge(h.fitness_age)} Jahre</strong>`]);
    }
    document.getElementById("facts-hunt").innerHTML = facts(rows);
  }

  // --- Diagramme ---------------------------------------------------------------

  function renderReference() {
    const ref = data.reference;
    if (!ref) { chart("chart-reference").clear(); return; }
    const b = base();
    const muted = css("--text-muted");
    // Band: Fläche bis zum 90. Perzentil, darunter bis zum 10. Perzentil mit der
    // Kartenfarbe überdeckt (Stapeln funktioniert auf einer Zahlenachse nicht).
    const series = [
      { name: "10.–90. Perzentil", type: "line", data: ref.map((r) => [r.age, r.p90]), symbol: "none",
        lineStyle: { opacity: 0 }, itemStyle: { color: muted }, areaStyle: { color: muted, opacity: 0.18 },
        tooltip: { show: false }, silent: true, z: 1 },
      { name: "p10", type: "line", data: ref.map((r) => [r.age, r.p10]), symbol: "none",
        lineStyle: { opacity: 0 }, areaStyle: { color: css("--surface-1"), opacity: 1 },
        tooltip: { show: false }, silent: true, z: 2 },
      { name: "Durchschnitt", type: "line", data: ref.map((r) => [r.age, r.p50]), symbol: "none",
        lineStyle: { width: 2, color: muted }, itemStyle: { color: muted }, z: 3 },
    ];
    const add = (est, name, slot) => {
      if (!est || est.vo2max == null) return;
      const color = css("--series-" + slot);
      const fa = est.fitness_age.years;
      series.push({
        name, type: "line", data: [[data.age, est.vo2max], [fa, est.vo2max]], color,
        lineStyle: { type: "dashed", width: 2, color }, symbolSize: [12, 8],
        symbol: ["circle", "triangle"],
        itemStyle: { color, borderColor: css("--surface-1"), borderWidth: 2 },
        label: { show: true, position: "top", color: css("--text-primary"), fontSize: 11,
          formatter: (p) => (p.dataIndex === 0 ? `${nf1.format(est.vo2max)}` : `Fitnessalter ${fmtAge(est.fitness_age)}`) },
        z: 5,
      });
    };
    add(data.power, "Aus der Leistung", 1);
    add(data.hunt, "HUNT-Modell", 3);
    chart("chart-reference").setOption({
      ...b,
      tooltip: { ...b.tooltip, trigger: "item",
        formatter: (p) => p.seriesName === "Durchschnitt"
          ? `${p.value[0]} Jahre: Ø ${nf1.format(p.value[1])} ml/kg/min`
          : `${p.seriesName}: ${nf1.format(p.value[1])} ml/kg/min` },
      legend: { ...b.legend, data: ["Durchschnitt", "10.–90. Perzentil", "Aus der Leistung", "HUNT-Modell"] },
      xAxis: { ...b.xAxis, type: "value", min: 20, max: 90, splitLine: { show: false }, axisLabel: { ...b.xAxis.axisLabel, formatter: "{value} J." } },
      yAxis: { ...b.yAxis, type: "value", min: (v) => Math.max(0, Math.floor(v.min / 5) * 5 - 5) },
      series,
    }, true);
  }

  function renderHistory() {
    const h = data.history || [];
    const b = base();
    const muted = css("--text-muted");
    const pts = (key) => h.map((r) => [r.date, r[key] ?? null]);
    const line = (name, key, slot, extra = {}) => ({
      name, type: "line", data: pts(key), showSymbol: false, connectNulls: false,
      lineStyle: { width: 2, color: slot ? css("--series-" + slot) : muted }, itemStyle: { color: slot ? css("--series-" + slot) : muted }, ...extra,
    });
    const fmtTip = (unit) => (ps) => {
      const head = fmtDate(ps[0].value[0]);
      return [head, ...ps.filter((p) => p.value[1] != null).map((p) => `${p.marker}${p.seriesName}: ${nf1.format(p.value[1])} ${unit}`)].join("<br>");
    };
    chart("chart-age").setOption({
      ...b, tooltip: { ...b.tooltip, formatter: fmtTip("Jahre") },
      xAxis: { ...b.xAxis, type: "time" },
      yAxis: { ...b.yAxis, type: "value", scale: true },
      series: [
        line("Lebensalter", "age", null, { lineStyle: { width: 2, type: "dashed", color: muted } }),
        line("Fitnessalter (Leistung)", "power_fitness_age", 1),
        line("Fitnessalter (HUNT)", "hunt_fitness_age", 3, { showSymbol: true, symbolSize: 8 }),
      ],
    }, true);
    chart("chart-vo2").setOption({
      ...b, tooltip: { ...b.tooltip, formatter: fmtTip("ml/kg/min") },
      xAxis: { ...b.xAxis, type: "time" },
      yAxis: { ...b.yAxis, type: "value", scale: true, splitNumber: 4 },
      series: [
        line("Ø Gleichaltrige", "reference", null, { lineStyle: { width: 2, type: "dashed", color: muted } }),
        line("Aus der Leistung", "power_vo2max", 1),
        line("HUNT-Modell", "hunt_vo2max", 3, { showSymbol: true, symbolSize: 8 }),
      ],
    }, true);
  }

  // Zeitraum für die Messwert-Diagramme: Voreinstellung oder eigenes Von/Bis
  const RANGE_KEY = "tp.fitness.measureRange";
  let range = { months: "3", from: null, to: null };
  try { range = { ...range, ...JSON.parse(localStorage.getItem(RANGE_KEY) || "{}") }; } catch { /* egal */ }

  function rangeBounds() {
    const ms = data.measurements;
    const today = data.today;
    const first = ms.length ? ms[ms.length - 1].day : today;
    if (range.months === "custom" && range.from && range.to) return [range.from, range.to];
    if (range.months === "all") return [first, today];
    const d = new Date(today + "T00:00:00");
    d.setMonth(d.getMonth() - Number(range.months || 3));
    return [d.toLocaleDateString("sv-SE"), today];
  }

  function syncRangeControls() {
    const [from, to] = rangeBounds();
    document.querySelectorAll("#measure-presets button").forEach((b) =>
      b.setAttribute("aria-pressed", String(b.dataset.months === range.months)));
    document.getElementById("measure-from").value = from;
    document.getElementById("measure-to").value = to;
  }

  function setRange(next) {
    range = next;
    try { localStorage.setItem(RANGE_KEY, JSON.stringify(range)); } catch { /* egal */ }
    syncRangeControls();
    renderMeasureCharts();
    renderTable();
  }

  document.getElementById("measure-presets").addEventListener("click", (e) => {
    const b = e.target.closest("button[data-months]");
    if (b) setRange({ months: b.dataset.months, from: null, to: null });
  });
  ["measure-from", "measure-to"].forEach((id) =>
    document.getElementById(id).addEventListener("change", () => {
      let from = document.getElementById("measure-from").value;
      let to = document.getElementById("measure-to").value;
      if (!from || !to) return;
      if (from > to) [from, to] = [to, from];
      setRange({ months: "custom", from, to });
    }));

  function movingAverage(points, days) {
    // Mittel der Werte in den letzten ``days`` Tagen bis einschließlich des Punktes
    const ms = days * 86400000;
    return points.map(([d], i) => {
      const t = Date.parse(d);
      let sum = 0, n = 0;
      for (let j = i; j >= 0 && t - Date.parse(points[j][0]) < ms; j--) { sum += points[j][1]; n++; }
      return [d, Math.round((sum / n) * 10) / 10];
    });
  }

  function renderMeasureCharts() {
    if (!data) return;
    syncRangeControls();
    const [from, to] = rangeBounds();
    const ms = [...data.measurements].reverse().filter((m) => m.day >= from && m.day <= to);
    const b = base();
    const muted = css("--text-muted");
    const fmtNum = (v, unit) => `${v.toLocaleString("de-DE", { maximumFractionDigits: 1 })} ${unit}`;
    const draw = (id, statsId, defs, unit, smooth = false) => {
      const raw = defs.map(([, key]) => ms.filter((m) => m[key] != null).map((m) => [m.day, m[key]]));
      const dense = raw.some((pts) => pts.length > 40);
      const series = [];
      defs.forEach(([name, , slot], i) => {
        const color = css("--series-" + slot);
        const withAvg = smooth && raw[i].length > 20;
        // Mittelwert über den gewählten Zeitraum als waagerechte Linie
        const mean = raw[i].length ? raw[i].reduce((a, p) => a + p[1], 0) / raw[i].length : null;
        series.push({
          name: withAvg ? `${name} (Tageswerte)` : name, type: "line", data: raw[i],
          showSymbol: !dense, symbolSize: 7,
          lineStyle: { width: withAvg ? 1 : 2, color, opacity: withAvg ? 0.45 : 1 },
          itemStyle: { color, borderColor: css("--surface-1"), borderWidth: 2, opacity: withAvg ? 0.45 : 1 },
          markLine: mean == null ? undefined : {
            silent: true, symbol: "none", animation: false,
            data: [{ yAxis: Math.round(mean * 10) / 10 }],
            lineStyle: { type: "dashed", width: 1.5, color, opacity: 1 },
            label: {
              position: "insideStartTop", color: css("--text-primary"), fontSize: 11,
              backgroundColor: css("--surface-1"), padding: [1, 4], borderRadius: 3,
              formatter: () => `Ø ${fmtNum(mean, unit)}`,
            },
          },
        });
        if (withAvg) {
          series.push({
            name: `${name} (7-Tage-Mittel)`, type: "line", data: movingAverage(raw[i], 7),
            showSymbol: false, lineStyle: { width: 2.5, color }, itemStyle: { color },
          });
        }
      });
      const empty = raw.every((pts) => !pts.length);
      const legend = series.length > 1;
      chart(id).setOption({
        ...b, grid: { ...b.grid, top: legend ? 28 : 12 },
        legend: legend ? b.legend : { show: false },
        tooltip: { ...b.tooltip, formatter: (ps) => [fmtDate(ps[0].value[0]),
          ...ps.filter((p) => p.value[1] != null).map((p) => `${legend ? p.marker + p.seriesName + ": " : ""}${fmtNum(p.value[1], unit)}`)].join("<br>") },
        title: empty ? { text: "keine Werte in diesem Zeitraum", left: "center", top: "middle", textStyle: { color: muted, fontSize: 12, fontWeight: 400 } } : { show: false },
        xAxis: { ...b.xAxis, type: "time", min: from, max: to, axisLabel: { ...b.xAxis.axisLabel, hideOverlap: true } },
        yAxis: { ...b.yAxis, type: "value", scale: true, splitNumber: 4,
          // Nur ein Wert oder alle gleich: schmalen Bereich um den Wert zeigen
          min: (v) => (v.max - v.min < 1 ? Math.floor(v.min - 2) : null),
          max: (v) => (v.max - v.min < 1 ? Math.ceil(v.max + 2) : null) },
        series,
      }, true);
      // Kennzahlen im Zeitraum (erste Reihe)
      const vals = raw[0].map((p) => p[1]);
      const el = document.getElementById(statsId);
      if (!vals.length) { el.textContent = ""; return; }
      const avg = vals.reduce((a, v) => a + v, 0) / vals.length;
      const f = (v) => v.toLocaleString("de-DE", { maximumFractionDigits: 1 });
      if (defs.length > 1) {
        const avg2 = raw[1].reduce((a, p) => a + p[1], 0) / Math.max(1, raw[1].length);
        el.textContent = `Ø ${Math.round(avg)}/${Math.round(avg2)} · ${vals.length} Messungen`;
      } else {
        el.textContent = `Ø ${f(avg)} · min ${f(Math.min(...vals))} · max ${f(Math.max(...vals))}`;
      }
    };
    // Klick auf einen Punkt öffnet den Eintrag dieses Tages
    ["chart-weight", "chart-rhr", "chart-waist", "chart-bp"].forEach((id) => {
      const c = chart(id);
      c.off("click");
      c.on("click", (p) => {
        const day = String(p.value && p.value[0]).slice(0, 10);
        const m = data.measurements.find((x) => x.day === day);
        if (m) openEdit(m);
      });
    });
    draw("chart-weight", "stats-weight", [["Gewicht", "weight_kg", 1]], "kg", true);
    draw("chart-rhr", "stats-rhr", [["Ruhepuls", "rest_hr_bpm", 1]], "/min", true);
    draw("chart-waist", "stats-waist", [["Taille", "waist_cm", 1]], "cm");
    draw("chart-bp", "stats-bp", [["oben", "systolic_mmhg", 1], ["unten", "diastolic_mmhg", 2]], "mmHg");
  }

  let lastEdited = null;
  const svg = (paths) => `<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${paths}</svg>`;
  const ICON_EDIT = svg('<path d="M12 20h9"/><path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4Z"/>');
  const ICON_DELETE = svg('<path d="M3 6h18"/><path d="M8 6V4h8v2"/><path d="M19 6l-1 14H6L5 6"/><path d="M10 11v6M14 11v6"/>');

  function renderTable() {
    // Nur Einträge im gewählten Zeitraum – bei täglichen Garmin-Werten sonst sehr lang
    const [from, to] = rangeBounds();
    const ms = data.measurements.filter((m) => m.day >= from && m.day <= to);
    const cell = (v, d = 1) => (v == null ? "" : d ? nf1.format(v) : nf0.format(v));
    const g = (m, f) => (m.garmin_fields.includes(f) && m[f] != null ? ' <span class="src-tag" title="aus Garmin übernommen">G</span>' : "");
    document.getElementById("measure-count").textContent = `(${ms.length})`;
    document.getElementById("table-measures").innerHTML = ms.length
      ? `<thead><tr><th>Datum</th><th class="num">Gewicht</th><th class="num">Körperfett</th><th class="num">Taille</th><th class="num">Ruhepuls</th><th class="num">Blutdruck</th><th>Notiz</th><th></th></tr></thead>
         <tbody>${ms.map((m) => `<tr${m.id === lastEdited ? ' class="edited"' : ""}>
           <td>${fmtDate(m.day)}</td><td class="num">${cell(m.weight_kg)}${g(m, "weight_kg")}</td>
           <td class="num">${m.body_fat_pct == null ? "" : nf1.format(m.body_fat_pct) + " %"}${g(m, "body_fat_pct")}</td>
           <td class="num">${cell(m.waist_cm)}</td>
           <td class="num">${cell(m.rest_hr_bpm, 0)}${g(m, "rest_hr_bpm")}</td>
           <td class="num">${m.systolic_mmhg ? `${m.systolic_mmhg}/${m.diastolic_mmhg}` : ""}</td>
           <td>${esc(m.note || "")}</td>
           <td class="row-actions">
             <button type="button" class="icon-btn" data-edit="${m.id}" title="Bearbeiten" aria-label="Eintrag vom ${fmtDate(m.day)} bearbeiten">${ICON_EDIT}</button>
             <button type="button" class="icon-btn danger" data-delete="${m.id}" title="Löschen" aria-label="Eintrag vom ${fmtDate(m.day)} löschen">${ICON_DELETE}</button>
           </td>
         </tr>`).join("")}</tbody>`
      : `<tbody><tr><td class="muted">Keine Einträge in diesem Zeitraum.</td></tr></tbody>`;
    const hasGarmin = ms.some((m) => m.garmin_fields.length);
    document.getElementById("measure-source").hidden = !hasGarmin;
  }

  // --- Eintrag bearbeiten -------------------------------------------------------
  const editDialog = document.getElementById("measure-dialog");
  const editForm = document.getElementById("edit-form");
  const EDIT_FIELDS = ["weight_kg", "body_fat_pct", "waist_cm", "rest_hr_bpm", "systolic_mmhg", "diastolic_mmhg"];

  function openEdit(m) {
    const f = editForm.elements;
    document.getElementById("edit-error").hidden = true;
    f.id.value = m.id;
    f.day.value = m.day;
    f.day.max = todayIso();
    for (const k of EDIT_FIELDS) f[k].value = m[k] ?? "";
    f.note.value = m.note || "";
    let anyGarmin = false;
    editForm.querySelectorAll("[data-src]").forEach((tag) => {
      const on = m.garmin_fields.includes(tag.dataset.src) && m[tag.dataset.src] != null;
      tag.hidden = !on;
      anyGarmin ||= on;
    });
    document.getElementById("edit-garmin-note").hidden = !anyGarmin;
    document.getElementById("measure-dialog-title").textContent = `Messung vom ${fmtDate(m.day)}`;
    editDialog.showModal();
  }

  editDialog.addEventListener("click", (e) => {
    if (e.target.closest("[data-close]")) editDialog.close();
  });

  editForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    const f = editForm.elements;
    const body = { day: f.day.value, note: f.note.value.trim() || null };
    for (const k of EDIT_FIELDS) body[k] = num(f[k].value);
    const id = Number(f.id.value);
    if (await send(`/api/measurements/${id}`, "PUT", body, document.getElementById("edit-error"))) {
      lastEdited = id;
      editDialog.close();
      load();
    }
  });

  document.getElementById("edit-delete").addEventListener("click", async () => {
    const f = editForm.elements;
    if (!window.confirm(`Eintrag vom ${fmtDate(f.day.value)} löschen? Werte aus Garmin kommen beim nächsten Sync wieder.`)) return;
    await fetch(`/api/measurements/${f.id.value}`, { method: "DELETE" });
    editDialog.close();
    load();
  });

  function fillProfile() {
    const f = document.getElementById("profile-form");
    const p = data.profile;
    f.birth_date.value = p.birth_date || "";
    f.sex.value = p.sex || "";
    f.height_cm.value = p.height_cm ?? "";
    const setup = document.getElementById("setup");
    setup.hidden = !data.missing_profile.length;
  }

  function render() {
    renderTiles();
    renderFacts();
    renderReference();
    renderHistory();
    renderMeasureCharts();
    renderTable();
    fillProfile();
  }

  async function load() {
    data = await (await fetch("/api/fitness")).json();
    render();
  }

  // --- Formulare ----------------------------------------------------------------

  async function send(url, method, body, errorEl) {
    errorEl.hidden = true;
    const res = await fetch(url, { method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    if (res.ok) return true;
    let msg = "Speichern fehlgeschlagen.";
    try {
      const d = await res.json();
      msg = Array.isArray(d.detail) ? d.detail.map((x) => x.msg.replace(/^Value error, /, "")).join(" ") : d.detail || msg;
    } catch { /* Standardtext */ }
    errorEl.textContent = msg;
    errorEl.hidden = false;
    return false;
  }

  const num = (v) => (v === "" ? null : Number(String(v).replace(",", ".")));

  document.getElementById("profile-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const f = e.target;
    const ok = await send("/api/profile", "PUT", {
      birth_date: f.birth_date.value || null, sex: f.sex.value || null, height_cm: num(f.height_cm.value),
    }, document.getElementById("profile-error"));
    if (ok) {
      const saved = document.getElementById("profile-saved");
      saved.hidden = false;
      setTimeout(() => { saved.hidden = true; }, 2000);
      load();
    }
  });

  const mForm = document.getElementById("measure-form");
  mForm.day.value = todayIso();
  mForm.day.max = todayIso();
  mForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    const f = e.target;
    const body = { day: f.day.value, note: f.note.value.trim() || null };
    for (const k of ["weight_kg", "waist_cm", "rest_hr_bpm", "systolic_mmhg", "diastolic_mmhg"]) body[k] = num(f[k].value);
    if (await send("/api/measurements", "POST", body, document.getElementById("measure-error"))) {
      f.reset();
      f.day.value = todayIso();
      load();
    }
  });

  document.getElementById("table-measures").addEventListener("click", async (e) => {
    const edit = e.target.closest("[data-edit]");
    if (edit) {
      const m = data.measurements.find((x) => x.id === Number(edit.dataset.edit));
      if (m) openEdit(m);
      return;
    }
    const del = e.target.closest("[data-delete]");
    if (!del) return;
    const m = data.measurements.find((x) => x.id === Number(del.dataset.delete));
    const garmin = m && m.garmin_fields.length ? " Werte aus Garmin kommen beim nächsten Sync wieder." : "";
    if (!window.confirm(`Eintrag vom ${m ? fmtDate(m.day) : ""} löschen?${garmin}`)) return;
    await fetch(`/api/measurements/${del.dataset.delete}`, { method: "DELETE" });
    load();
  });

  document.addEventListener("click", (e) => {
    const a = e.target.closest("a[data-activity]");
    if (a) e.preventDefault();
  });

  window.addEventListener("resize", () => Object.values(charts).forEach((c) => c.resize()));
  window.matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => data && render());
  load();
})();
