// KI-Assistent: Dialog „Frag KI“ mit Kontext der jeweiligen Stelle und
// übernehmbaren Planvorschlägen. Aufruf: TP.askAI({ scope, ref, title, suggestions }).
(function () {
  "use strict";
  const TP = (window.TP = window.TP || {});
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const fmtDay = (iso) => { const [y, m, d] = iso.split("-"); return `${d}.${m}.${y}`; };
  const fmtH = (h) => { if (!h) return "0 min"; const m = Math.round(h * 60); return m >= 60 ? `${Math.floor(m / 60)}:${String(m % 60).padStart(2, "0")} h` : `${m} min`; };

  const SUGGESTIONS = {
    planning: [
      "Wie bewertest du meinen Plan bis zum nächsten Hauptevent?",
      "Ich bin diese Woche sehr müde – wie sollte ich die nächsten Tage anpassen?",
      "Schlag mir Anpassungen für die nächsten 14 Tage vor, die besser zu meinem Alltag passen.",
      "Habe ich genug Intensität im Plan oder zu viel?",
    ],
    workout: [
      "Wie führe ich diese Einheit am besten durch?",
      "Ich habe an diesem Tag weniger Zeit – was ist eine gute Alternative?",
      "Passt diese Einheit zu meiner aktuellen Form?",
    ],
    activity: [
      "Wie bewertest du diese Einheit?",
      "Was sagt die Einheit über meine aktuelle Form?",
      "Wie sollte ich mich in den nächsten Tagen danach erholen?",
    ],
    history: [
      "Was fällt dir an meinem Training der letzten 12 Monate auf?",
      "Wo sind Lücken oder Ungleichgewichte im Training?",
      "Wie hat sich meine Fitness entwickelt?",
    ],
    event: [
      "Wie bewertest du die Empfehlung für dieses Event?",
      "Wie teile ich Kräfte, Pausen und Verpflegung auf der Strecke ein?",
      "Was sollte ich bis zum Event noch gezielt trainieren?",
      "Ist mein Ziel für dieses Event realistisch?",
    ],
    fitness: [
      "Wie ordnest du mein Fitnessalter und meine VO2max ein?",
      "Wie kann ich meine VO2max gezielt verbessern?",
      "Wie bewertest du den Verlauf von Ruhepuls und Gewicht?",
    ],
  };

  let state = null;
  let dialog = null;

  function md(text) {
    // Kleines, sicheres Markdown: Absätze, Listen, Überschriften, fett, Code
    const inline = (s) => esc(s)
      .replace(/`([^`]+)`/g, "<code>$1</code>")
      .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
      .replace(/(^|[^*])\*([^*\s][^*]*)\*/g, "$1<em>$2</em>");
    const out = [];
    let list = null;
    const close = () => { if (list) { out.push(`</${list}>`); list = null; } };
    for (const raw of String(text).split("\n")) {
      const line = raw.trimEnd();
      let m;
      if (!line.trim()) { close(); continue; }
      if ((m = line.match(/^\s*#{1,4}\s+(.*)/))) { close(); out.push(`<h4>${inline(m[1])}</h4>`); continue; }
      if ((m = line.match(/^\s*[-*•]\s+(.*)/))) {
        if (list !== "ul") { close(); out.push("<ul>"); list = "ul"; }
        out.push(`<li>${inline(m[1])}</li>`); continue;
      }
      if ((m = line.match(/^\s*\d+[.)]\s+(.*)/))) {
        if (list !== "ol") { close(); out.push("<ol>"); list = "ol"; }
        out.push(`<li>${inline(m[1])}</li>`); continue;
      }
      close();
      out.push(`<p>${inline(line)}</p>`);
    }
    close();
    return out.join("");
  }

  function ensureDialog() {
    if (dialog) return dialog;
    dialog = document.createElement("dialog");
    dialog.id = "ai-dialog";
    dialog.setAttribute("aria-labelledby", "ai-title");
    dialog.innerHTML = `
      <div class="ai-head">
        <div>
          <h3 id="ai-title">Frag KI</h3>
          <div class="sub" id="ai-sub"></div>
        </div>
        <button type="button" class="info-close-btn" data-ai-close aria-label="Schließen">×</button>
      </div>
      <div class="ai-log" id="ai-log" aria-live="polite"></div>
      <div class="ai-suggest" id="ai-suggest"></div>
      <div class="ai-paste" id="ai-paste" hidden>
        <label for="ai-paste-text"><strong>Antwort aus einem anderen KI-Client einfügen</strong>
          <span class="muted">– Text und ggf. den Block <code>plan-changes</code> komplett hineinkopieren.</span></label>
        <textarea id="ai-paste-text" rows="6" placeholder="Antwort hier einfügen …"></textarea>
        <div class="ai-paste-actions">
          <button type="button" class="btn primary" id="ai-paste-go">Auswerten</button>
          <button type="button" class="btn" id="ai-paste-cancel">Abbrechen</button>
          <span class="form-error" id="ai-paste-error" hidden></span>
        </div>
      </div>
      <form class="ai-form" id="ai-form">
        <textarea id="ai-input" rows="2" placeholder="Frage stellen … (Enter sendet, Umschalt+Enter neue Zeile)" required></textarea>
        <button type="submit" class="btn primary" id="ai-send">Senden</button>
      </form>
      <div class="ai-foot">
        <button type="button" class="linkish" id="ai-context-toggle">Was wird gesendet?</button>
        <button type="button" class="linkish" id="ai-copy" title="Anweisung, Kontext und Gespräch für einen anderen KI-Client kopieren">Kontext kopieren</button>
        <button type="button" class="linkish" id="ai-paste-toggle" title="Antwort eines anderen KI-Clients auswerten und Vorschläge übernehmen">Antwort einfügen</button>
        <button type="button" class="linkish" id="ai-reset">Neues Gespräch</button>
        <a class="linkish" href="/einstellungen">Einstellungen</a>
        <span class="ai-copy-msg muted" id="ai-copy-msg" aria-live="polite"></span>
      </div>
      <pre class="ai-context" id="ai-context" hidden></pre>`;
    document.body.appendChild(dialog);
    dialog.addEventListener("click", (e) => {
      if (e.target.closest("[data-ai-close]") || e.target === dialog) dialog.close();
    });
    dialog.querySelector("#ai-form").addEventListener("submit", (e) => { e.preventDefault(); send(); });
    dialog.querySelector("#ai-input").addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); send(); }
    });
    dialog.querySelector("#ai-suggest").addEventListener("click", (e) => {
      const b = e.target.closest("button[data-q]");
      if (b) { dialog.querySelector("#ai-input").value = b.dataset.q; send(); }
    });
    dialog.querySelector("#ai-reset").addEventListener("click", () => { state.messages = []; renderLog(); });
    dialog.querySelector("#ai-context-toggle").addEventListener("click", toggleContext);
    dialog.querySelector("#ai-copy").addEventListener("click", copyContext);
    dialog.querySelector("#ai-paste-toggle").addEventListener("click", () => togglePaste());
    dialog.querySelector("#ai-paste-cancel").addEventListener("click", () => togglePaste(false));
    dialog.querySelector("#ai-paste-go").addEventListener("click", parsePasted);
    dialog.querySelector("#ai-log").addEventListener("click", onProposalClick);
    return dialog;
  }

  async function toggleContext() {
    const pre = dialog.querySelector("#ai-context");
    if (!pre.hidden) { pre.hidden = true; return; }
    pre.hidden = false;
    pre.textContent = "Lade …";
    try {
      const d = await fetchContext();
      pre.textContent = "Mit der ersten Frage wird dieser Kontext an den eingestellten KI-Anbieter geschickt:\n\n"
        + JSON.stringify(d.context, null, 2);
    } catch (err) { pre.textContent = `Fehler: ${err.message}`; }
  }

  async function fetchContext() {
    const q = new URLSearchParams({ scope: state.scope, ...(state.ref ? { ref: state.ref } : {}) });
    const r = await fetch(`/api/ai/context?${q}`);
    const d = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(d.detail || `Fehler ${r.status}`);
    return d;
  }

  function promptText(d) {
    // Fertiger Text für einen anderen KI-Client: Anweisung, Kontext, bisheriges Gespräch
    const parts = [
      "# Anweisung",
      d.instructions,
      "",
      "# Kontext aus meiner Trainingsplan-App",
      "```json",
      JSON.stringify(d.context, null, 2),
      "```",
    ];
    const talk = state.messages;
    if (talk.length) {
      parts.push("", "# Bisheriges Gespräch");
      for (const m of talk) parts.push("", m.role === "user" ? "**Ich:**" : "**KI:**", m.content);
    }
    const draft = dialog.querySelector("#ai-input").value.trim();
    parts.push("", "# Meine Frage", draft || "(hier deine Frage eintragen)");
    return parts.join("\n");
  }

  async function writeClipboard(text) {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text);
      return;
    }
    // Rückfall für http ohne sicheren Kontext (z. B. Zugriff über die IP-Adresse)
    const ta = document.createElement("textarea");
    ta.value = text;
    ta.setAttribute("readonly", "");
    ta.style.position = "fixed";
    ta.style.opacity = "0";
    dialog.appendChild(ta);
    ta.select();
    const ok = document.execCommand("copy");
    ta.remove();
    if (!ok) throw new Error("Kopieren vom Browser nicht erlaubt");
  }

  async function copyContext() {
    const msg = dialog.querySelector("#ai-copy-msg");
    msg.textContent = "kopiere …";
    try {
      const text = promptText(await fetchContext());
      await writeClipboard(text);
      msg.textContent = `✓ kopiert (${Math.round(text.length / 1000)} kB) – im anderen KI-Client einfügen`;
    } catch (err) {
      msg.textContent = `Kopieren fehlgeschlagen: ${err.message}`;
    }
    clearTimeout(copyContext.t);
    copyContext.t = setTimeout(() => { msg.textContent = ""; }, 6000);
  }

  function togglePaste(show) {
    const box = dialog.querySelector("#ai-paste");
    box.hidden = show === undefined ? !box.hidden : !show;
    dialog.querySelector("#ai-paste-error").hidden = true;
    if (!box.hidden) dialog.querySelector("#ai-paste-text").focus();
  }

  async function parsePasted() {
    const ta = dialog.querySelector("#ai-paste-text");
    const err = dialog.querySelector("#ai-paste-error");
    const text = ta.value.trim();
    err.hidden = true;
    if (!text) { err.textContent = "Bitte zuerst die Antwort einfügen."; err.hidden = false; return; }
    const btn = dialog.querySelector("#ai-paste-go");
    btn.disabled = true;
    try {
      const r = await fetch("/api/ai/parse", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ scope: state.scope, text }),
      });
      const d = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(d.detail || `Fehler ${r.status}`);
      // Im Verlauf festhalten – eine spätere Frage an die eingestellte KI kennt die Antwort dann
      if (!state.messages.length) {
        const q = dialog.querySelector("#ai-input").value.trim();
        state.messages.push({ role: "user", content: q || "(Frage in einem anderen KI-Client gestellt)" });
        dialog.querySelector("#ai-input").value = "";
      }
      state.messages.push({
        role: "assistant", content: text, display: d.reply, proposals: d.proposals,
        parse_error: d.parse_error, external: true,
      });
      ta.value = "";
      togglePaste(false);
      state.error = null;
      renderLog();
    } catch (e) {
      err.textContent = e.message;
      err.hidden = false;
    } finally {
      btn.disabled = false;
    }
  }

  function proposalCard(p, i, msgIndex) {
    const cur = (p.current || []).map((c) => `${esc(c.title)}${c.hours ? ` (${fmtH(c.hours)})` : ""}`).join(", ") || "nichts geplant";
    const neu = p.kind === "rest" ? "Ruhetag" : `${esc(p.title || p.kind_label)} · ${fmtH(p.hours)}`;
    const status = p.applied ? `<span class="pill pill-good">übernommen</span>`
      : p.valid ? `<button type="button" class="btn small primary" data-apply="${msgIndex}:${i}">Übernehmen</button>`
      : `<span class="pill pill-warn" title="${esc(p.problem)}">nicht möglich</span>`;
    return `<li class="ai-prop${p.valid ? "" : " invalid"}">
      <div class="ai-prop-day">${esc(p.weekday || "")} ${p.day ? fmtDay(p.day) : "?"}</div>
      <div class="ai-prop-body">
        <div><span class="muted">bisher:</span> ${cur}</div>
        <div><span class="muted">neu:</span> <strong>${neu}</strong>${p.title ? ` <span class="muted">(${esc(p.kind_label)})</span>` : ""}</div>
        ${p.reason ? `<div class="muted">${esc(p.reason)}</div>` : ""}
        ${!p.valid ? `<div class="form-error">${esc(p.problem)}</div>` : ""}
      </div>
      <div class="ai-prop-act">${status}</div>
    </li>`;
  }

  function renderLog() {
    const log = dialog.querySelector("#ai-log");
    const parts = state.messages.map((m, idx) => {
      if (m.role === "user") return `<div class="ai-msg user">${md(m.content)}</div>`;
      const props = m.proposals || [];
      const open = props.filter((p) => p.valid && !p.applied).length;
      return `<div class="ai-msg assistant${m.external ? " external" : ""}">${m.external ? `<div class="ai-source">aus anderem KI-Client eingefügt</div>` : ""}${md(m.display ?? m.content)}
        ${m.parse_error ? `<p class="form-error">${esc(m.parse_error)}</p>` : ""}
        ${props.length ? `<div class="ai-props"><h4>Vorgeschlagene Änderungen</h4>
          <ul>${props.map((p, i) => proposalCard(p, i, idx)).join("")}</ul>
          ${open > 1 ? `<button type="button" class="btn primary" data-apply-all="${idx}">Alle ${open} übernehmen</button>` : ""}
          <p class="muted small-note">Übernommene Tage stehen fest; der Plan verteilt die übrige Woche neu. Rücknahme in der Einheit im Kalender.</p></div>` : ""}
      </div>`;
    });
    if (state.pending) parts.push(`<div class="ai-msg assistant pending"><span class="ai-dots"><i></i><i></i><i></i></span> denkt nach …</div>`);
    if (state.error) parts.push(`<div class="ai-msg error">${esc(state.error)}${state.notConfigured ? ' <a href="/einstellungen">Zu den Einstellungen</a>' : ""}</div>`);
    if (!parts.length) parts.push(`<p class="muted ai-empty">Stell eine Frage oder wähle einen Vorschlag. Die App gibt der KI dazu die passenden Daten mit.</p>`);
    log.innerHTML = parts.join("");
    log.scrollTop = log.scrollHeight;
    const sugg = dialog.querySelector("#ai-suggest");
    sugg.hidden = state.messages.length > 0;
    sugg.innerHTML = (state.suggestions || []).map((q) => `<button type="button" class="chip" data-q="${esc(q)}">${esc(q)}</button>`).join("");
    dialog.querySelector("#ai-send").disabled = state.pending;
  }

  async function send() {
    const input = dialog.querySelector("#ai-input");
    const text = input.value.trim();
    if (!text || state.pending) return;
    input.value = "";
    state.messages.push({ role: "user", content: text });
    state.pending = true;
    state.error = null;
    renderLog();
    try {
      const r = await fetch("/api/ai/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          scope: state.scope,
          ref: state.ref || null,
          messages: state.messages.map((m) => ({ role: m.role, content: m.content })),
        }),
      });
      const d = await r.json().catch(() => ({}));
      if (!r.ok) {
        state.notConfigured = r.status === 409;
        throw new Error(d.detail || `Fehler ${r.status}`);
      }
      state.messages.push({ role: "assistant", content: d.raw, display: d.reply, proposals: d.proposals, parse_error: d.parse_error });
    } catch (err) {
      state.messages.pop(); // Frage wieder ins Eingabefeld
      input.value = text;
      state.error = err.message;
    } finally {
      state.pending = false;
      renderLog();
    }
  }

  async function apply(items, markers) {
    const r = await fetch("/api/plan/overrides", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(items.map((p) => ({ day: p.day, kind: p.kind, hours: p.hours, title: p.title, reason: p.reason }))),
    });
    const d = await r.json().catch(() => ({}));
    if (!r.ok) { state.error = d.detail || `Fehler ${r.status}`; renderLog(); return; }
    markers.forEach((p) => { p.applied = true; });
    state.error = null;
    renderLog();
    window.dispatchEvent(new CustomEvent("tp:plan-changed"));
  }

  function onProposalClick(e) {
    const one = e.target.closest("[data-apply]");
    if (one) {
      const [mi, pi] = one.dataset.apply.split(":").map(Number);
      const p = state.messages[mi].proposals[pi];
      one.disabled = true;
      apply([p], [p]);
      return;
    }
    const all = e.target.closest("[data-apply-all]");
    if (all) {
      const props = state.messages[Number(all.dataset.applyAll)].proposals.filter((p) => p.valid && !p.applied);
      all.disabled = true;
      apply(props, props);
    }
  }

  TP.askAI = function ({ scope, ref = null, title = "Frag KI", subtitle = "", suggestions = null, question = null }) {
    ensureDialog();
    // Gespräch bleibt erhalten, solange Stelle und Bezug gleich sind
    if (!state || state.scope !== scope || state.ref !== ref) {
      state = { scope, ref, messages: [], pending: false, error: null };
    }
    state.suggestions = suggestions || SUGGESTIONS[scope] || [];
    dialog.querySelector("#ai-title").textContent = title;
    dialog.querySelector("#ai-sub").textContent = subtitle;
    dialog.querySelector("#ai-context").hidden = true;
    renderLog();
    if (!dialog.open) dialog.showModal();
    const input = dialog.querySelector("#ai-input");
    if (question) { input.value = question; send(); } else input.focus();
  };

  // Knöpfe mit data-ask-ai="scope" (optional data-ref, data-title, data-subtitle)
  document.addEventListener("click", (e) => {
    const b = e.target.closest("[data-ask-ai]");
    if (!b) return;
    e.preventDefault();
    TP.askAI({
      scope: b.dataset.askAi,
      ref: Number(b.dataset.ref) > 0 ? Number(b.dataset.ref) : null,
      title: b.dataset.title || "Frag KI",
      subtitle: b.dataset.subtitle || "",
      question: b.dataset.question || null,
    });
  });

  TP.aiButton = (scope, { ref = null, title = "Frag KI", subtitle = "", label = "Frag KI", question = null, cls = "" } = {}) =>
    `<button type="button" class="btn ai-btn ${cls}" data-ask-ai="${scope}"${Number(ref) > 0 ? ` data-ref="${Number(ref)}"` : ""} data-title="${esc(title)}" data-subtitle="${esc(subtitle)}"${question ? ` data-question="${esc(question)}"` : ""}>
      <span class="ai-spark" aria-hidden="true">✦</span> ${esc(label)}</button>`;
})();
