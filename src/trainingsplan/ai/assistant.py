"""Gesprächsführung: Systemanweisung, Kontext, Antwort und Planvorschläge.

Planänderungen schlägt die KI als JSON-Block vor::

    ```plan-changes
    [{"day": "2027-01-12", "kind": "endurance", "hours": 1.5,
      "title": "Lockere Grundlage", "reason": "Nach hartem Wochenende"}]
    ```

Das funktioniert mit jedem Modell, auch ohne Werkzeugaufrufe. Die App prüft
jeden Vorschlag (Datum, Art, Dauer, Verfügbarkeit, Events, Pausen) und zeigt ihn
mit einem Knopf zum Übernehmen – geändert wird erst nach Bestätigung.
"""

import json
import re
from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from trainingsplan.planning.workouts import TSS_PER_HOUR
from trainingsplan.storage.models import Event, PlannedWorkout

KIND_LABELS = {
    "rest": "Ruhetag",
    "recovery": "Regeneration (locker, Z1)",
    "endurance": "Grundlage (Z2)",
    "long": "Lange Ausfahrt (Z2)",
    "tempo": "Tempo (Z3)",
    "sweetspot": "Sweet Spot (88–94 % FTP)",
    "threshold": "Schwelle (95–105 % FTP)",
    "vo2": "VO2max-Intervalle (106–120 % FTP)",
    "openers": "Aktivierung vor einem Event",
    "row": "Indoor-Rudern",
    "run": "Laufen",
    "core": "Rumpf-Stabi / Mobilität",
}
ALLOWED_KINDS = tuple(k for k in KIND_LABELS if k in TSS_PER_HOUR)
MAX_HOURS = 10.0
PLAN_SCOPES = ("planning", "workout", "event")
BLOCK_RE = re.compile(r"```plan-changes\s*(.*?)```", re.DOTALL)

SCOPE_INTRO = {
    "planning": "Es geht um die Trainingsplanung insgesamt.",
    "workout": "Es geht um die gewählte geplante Einheit (siehe 'gewaehlte_einheit').",
    "activity": "Es geht um eine absolvierte Aktivität und wie sie zu bewerten ist.",
    "history": "Es geht um den Rückblick auf das bisherige Training.",
    "fitness": "Es geht um Fitnessalter, VO2max-Schätzungen und Gesundheitsmesswerte.",
    "event": (
        "Es geht um das gewählte Event (siehe 'gewaehltes_event'): Ziel, Strecke mit "
        "Höhenprofil und Anstiegen sowie die Empfehlung der App zu Tempo, Zeit, Verpflegung "
        "und Form. Prüfe die Empfehlung kritisch, ergänze Pacing, Verpflegungs- und "
        "Pausenstrategie und sag, was in der Vorbereitung bis dahin wichtig ist."
    ),
}


def system_prompt(scope: str) -> str:
    kinds = "\n".join(f"- {k}: {v}" for k, v in KIND_LABELS.items())
    text = f"""Du bist ein erfahrener Radsport- und Ausdauertrainer und unterstützt einen
Athleten in seiner persönlichen Trainingsplanungs-App. Antworte auf Deutsch, klar und
konkret, ohne Floskeln. Nutze Markdown sparsam (kurze Absätze, Listen, **fett**).

{SCOPE_INTRO.get(scope, "")}

Der Kontext aus der App steht als JSON in der ersten Nachricht. Begriffe:
- TSS: Trainingsbelastung einer Einheit; CTL (Fitness, 42 Tage), ATL (Ermüdung, 7 Tage),
  TSB = CTL − ATL (Form; deutlich negativ = müde, positiv = frisch).
- IF: Intensitätsfaktor (NP / FTP). Passung 0–10: wie gut eine Einheit zum Plan passte.
- Der Plan ist periodisiert (Grundlage, Aufbau, Spezifisch, Tapering, Entlastung alle
  3–4 Wochen) und richtet sich nach den Hauptevents.

Grundsätze:
- Stütze dich auf die Zahlen im Kontext, erfinde keine Daten. Sag, wenn etwas fehlt.
- Keine medizinischen Diagnosen. Bei Schmerzen, Verletzung oder auffälligen Werten
  zur ärztlichen Abklärung raten; Vorgaben aus Arzt- oder Physiotermin gehen vor.
- Gesundheit und Erholung vor Trainingsumfang."""
    if scope in PLAN_SCOPES:
        text += f"""

Konkrete Planänderungen kannst du vorschlagen. Der Athlet sieht sie als Karten und
übernimmt sie einzeln per Klick; erst dann ändert sich der Plan. Schreibe sie am Ende
deiner Antwort in genau einen Block:

```plan-changes
[{{"day": "JJJJ-MM-TT", "kind": "endurance", "hours": 1.5,
  "title": "kurzer Titel", "reason": "ein Satz Begründung"}}]
```

Regeln für Vorschläge:
- Nur Tage ab 'planbeginn' und höchstens 8 Wochen voraus; ein Eintrag pro Tag.
- "kind" ist genau einer dieser Werte:
{kinds}
- "hours" in Stunden (0 bei Ruhetag), möglichst innerhalb von 'verfuegbare_stunden'
  des Wochentags. Event-Tage und Verletzungspausen nicht überplanen.
- Der Planer verteilt die restliche Wochenbelastung neu um übernommene Tage herum.
  Schlage also nur die Tage vor, die sich wirklich ändern sollen.
- Ohne Bedarf für Änderungen keinen Block schreiben."""
    return text


def first_message(context: dict, question: str) -> str:
    return (
        "Kontext aus der App (JSON):\n```json\n"
        + json.dumps(context, ensure_ascii=False, default=str, separators=(",", ":"))
        + "\n```\n\n"
        + question
    )


def build_messages(context: dict, history: list[dict]) -> list[dict]:
    """Verlauf aus dem Browser; der Kontext wird der ersten Nutzerfrage vorangestellt."""
    msgs = [
        {"role": m["role"], "content": str(m["content"])}
        for m in history
        if m.get("role") in ("user", "assistant") and str(m.get("content", "")).strip()
    ]
    if not msgs or msgs[0]["role"] != "user":
        raise ValueError("Der Verlauf muss mit einer Frage beginnen")
    msgs[0] = {"role": "user", "content": first_message(context, msgs[0]["content"])}
    return msgs


FENCE_RE = re.compile(r"```(?:json|plan-changes)?\s*(\[.*?\])\s*```", re.DOTALL)


def _find_changes_json(text: str) -> tuple[int, int, list] | None:
    """Sucht eine JSON-Liste mit Vorschlägen auch ohne passenden Block – etwa wenn eine
    Antwort aus einem anderen KI-Client ohne Codeblock-Kennung eingefügt wurde."""
    for m in FENCE_RE.finditer(text):
        try:
            data = json.loads(m.group(1))
        except ValueError:
            continue
        if isinstance(data, list) and any(isinstance(c, dict) and "day" in c for c in data):
            return m.start(), m.end(), data
    decoder = json.JSONDecoder()
    for i, ch in enumerate(text):
        if ch != "[":
            continue
        try:
            data, end = decoder.raw_decode(text, i)
        except ValueError:
            continue
        if (
            isinstance(data, list)
            and data
            and all(isinstance(c, dict) and "day" in c for c in data)
        ):
            return i, end, data
    return None


def split_reply(text: str) -> tuple[str, list[dict], str | None]:
    """Trennt Antworttext und Vorschlagsblock. Liefert (Text, Vorschläge, Lesefehler)."""
    match = BLOCK_RE.search(text)
    if not match:
        found = _find_changes_json(text)
        if found is None:
            return text.strip(), [], None
        start, end, data = found
        clean = (text[:start] + text[end:]).replace("plan-changes", "").strip()
        return clean, [c for c in data if isinstance(c, dict)], None
    clean = (text[: match.start()] + text[match.end() :]).strip()
    try:
        raw = json.loads(match.group(1))
    except ValueError:
        return clean, [], "Die vorgeschlagenen Änderungen konnten nicht gelesen werden."
    if isinstance(raw, dict):
        raw = raw.get("changes") or [raw]
    if not isinstance(raw, list):
        return clean, [], "Die vorgeschlagenen Änderungen haben ein unerwartetes Format."
    return clean, [c for c in raw if isinstance(c, dict)], None


def validate(db: Session, changes: list[dict], plan_start: date, injuries) -> list[dict]:
    """Prüft Vorschläge und ergänzt die bisherige Einheit des Tages."""
    horizon = plan_start + timedelta(weeks=8)
    events = db.scalars(select(Event)).all()
    out, seen = [], set()
    for c in changes:
        item = {
            "day": str(c.get("day", ""))[:10],
            "kind": str(c.get("kind", "")).strip().lower(),
            "hours": c.get("hours"),
            "title": (str(c["title"]).strip()[:120] if c.get("title") else None),
            "reason": (str(c["reason"]).strip()[:500] if c.get("reason") else None),
            "valid": True,
            "problem": None,
        }
        problem = None
        try:
            day = date.fromisoformat(item["day"])
        except ValueError:
            day, problem = None, "Datum nicht lesbar"
        if item["kind"] not in ALLOWED_KINDS:
            problem = problem or f"Unbekannte Art „{item['kind']}“"
        try:
            hours = float(item["hours"] or 0)
        except (TypeError, ValueError):
            hours, problem = 0.0, problem or "Dauer nicht lesbar"
        if item["kind"] == "rest":
            hours = 0.0
        elif not problem and not 0.25 <= hours <= MAX_HOURS:
            problem = "Dauer außerhalb von 15 min bis 10 h"
        item["hours"] = round(hours * 4) / 4
        if day:
            if day < plan_start:
                problem = problem or "Tag liegt vor dem Planbeginn"
            elif day > horizon:
                problem = problem or "Tag liegt mehr als 8 Wochen voraus"
            elif any(e.start_date <= day < e.start_date + timedelta(days=e.days) for e in events):
                problem = problem or "An diesem Tag ist ein Event"
            elif any(i.covers(day) for i in injuries):
                problem = problem or "Tag liegt in einer Verletzungspause"
            elif day in seen:
                problem = problem or "Tag doppelt vorgeschlagen"
            seen.add(day)
            current = db.scalars(
                select(PlannedWorkout)
                .where(PlannedWorkout.day == day)
                .order_by(PlannedWorkout.position)
            ).all()
            item["current"] = [
                {"kind": p.kind, "title": p.title, "hours": p.hours} for p in current
            ]
            item["weekday"] = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"][day.weekday()]
        item["kind_label"] = KIND_LABELS.get(item["kind"], item["kind"])
        if problem:
            item["valid"], item["problem"] = False, problem
        out.append(item)
    return out
