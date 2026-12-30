"""Kontext für die KI: was die App über die jeweilige Stelle weiß, kompakt als JSON.

Je „Stelle“ (``scope``) wird nur geschickt, was zur Frage passt:

- ``planning``: Status, Events, Verletzungen, Verfügbarkeit, Wochen und Einheiten
  der nächsten Wochen, letzte Aktivitäten mit Passung
- ``workout``: wie ``planning`` plus die gewählte Einheit
- ``activity``: eine absolvierte Aktivität mit Kennzahlen und Passung
- ``history``: Kennzahlen und Sportarten im Rückblick
- ``fitness``: Fitnessalter, VO2max-Schätzungen und Messwerte (Gesundheitsdaten)

Rohdaten (Messpunkte, GPS-Spur) werden nie mitgeschickt.
"""

from datetime import UTC, date, datetime, timedelta

import polars as pl
from sqlalchemy import select
from sqlalchemy.orm import Session

from trainingsplan.analytics.categories import category_of
from trainingsplan.analytics.dashboard import (
    by_category,
    fitness_series,
    kpis,
    load_frame,
    period_for,
)
from trainingsplan.config import get_settings
from trainingsplan.planning.planner import INJURY_ALLOWED
from trainingsplan.planning.service import (
    compute_plan,
    get_availability,
    get_options,
    plan_injuries,
)
from trainingsplan.storage.models import (
    Activity,
    Event,
    PlanCompliance,
    PlannedWorkout,
    PlanOverride,
)

SCOPES = ("planning", "workout", "activity", "history", "fitness", "event")
WEEKDAYS = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"]
PLAN_DAYS = 28  # Einheiten so weit im Voraus
PLAN_WEEKS = 12
RECENT_DAYS = 28


def _r(value, digits=1):
    return round(value, digits) if isinstance(value, int | float) else value


def _activity_line(a: Activity, score: PlanCompliance | None = None) -> dict:
    out = {
        "id": a.id,
        "datum": a.start_time.date().isoformat(),
        "sport": category_of(a.sport, a.sub_sport, a.is_ebike),
        "name": a.name,
        "stunden": _r((a.moving_time_s or 0) / 3600, 2),
        "km": _r((a.distance_m or 0) / 1000),
        "tss": _r(a.tss, 0),
        "if": _r(a.intensity_factor, 2),
        "np_w": _r(a.normalized_power_w, 0),
        "hf_avg": _r(a.avg_hr_bpm, 0),
        "hm": _r(a.elevation_gain_m, 0),
    }
    if score is not None and score.score is not None:
        out["passung_0_10"] = _r(score.score)
        out["geplant"] = score.planned_title
    return {k: v for k, v in out.items() if v not in (None, 0, "")}


def _status(db: Session, df: pl.DataFrame, today: date) -> dict:
    out: dict = {"heute": today.isoformat(), "wochentag": WEEKDAYS[today.weekday()]}
    if len(df):
        s = fitness_series(df, today)
        if len(s):
            ctl, atl = float(s["ctl"][-1]), float(s["atl"][-1])
            out.update(ctl_fitness=_r(ctl), atl_ermuedung=_r(atl), tsb_form=_r(ctl - atl))
            # Verlauf der letzten 8 Wochen, wöchentlich
            weekly = s.filter(pl.col("day") >= today - timedelta(weeks=8)).gather_every(7)
            out["ctl_verlauf"] = [
                [str(d), _r(c)] for d, c in zip(weekly["day"], weekly["ctl"], strict=False)
            ]
    return out


def _athlete(db: Session, plan_ctx: dict) -> dict:
    from trainingsplan.analytics.fitness_age import age_on, get_profile, weight_on

    profile = get_profile(db)
    today = date.fromisoformat(plan_ctx["today"])
    weight, _, _ = weight_on(db, today)
    out = {
        "ftp_w": plan_ctx.get("ftp"),
        "gewicht_kg": weight,
        "w_pro_kg": _r(plan_ctx["ftp"] / weight, 2) if plan_ctx.get("ftp") and weight else None,
        "alter": int(age_on(profile.birth_date, today)) if profile.birth_date else None,
        "geschlecht": {"m": "männlich", "f": "weiblich"}.get(profile.sex or ""),
    }
    return {k: v for k, v in out.items() if v is not None}


def _recent(db: Session, today: date, days: int = RECENT_DAYS) -> list[dict]:
    start = datetime.combine(today - timedelta(days=days), datetime.min.time(), tzinfo=UTC)
    acts = db.scalars(
        select(Activity).where(Activity.start_time >= start).order_by(Activity.start_time)
    ).all()
    scores = {
        c.activity_id: c
        for c in db.scalars(
            select(PlanCompliance).where(PlanCompliance.activity_id.in_([a.id for a in acts]))
        )
    }
    return [_activity_line(a, scores.get(a.id)) for a in acts]


def planning_context(db: Session) -> dict:
    plan, ctx = compute_plan(db)
    today = date.fromisoformat(ctx["today"])
    plan_start = date.fromisoformat(ctx["plan_start"])
    df = load_frame(db)
    horizon = plan_start + timedelta(days=PLAN_DAYS - 1)

    planned = db.scalars(
        select(PlannedWorkout)
        .where(PlannedWorkout.day >= plan_start, PlannedWorkout.day <= horizon)
        .order_by(PlannedWorkout.day, PlannedWorkout.position)
    ).all()
    days: dict[str, list] = {}
    for p in planned:
        entry = {
            "id": p.id,
            "art": p.kind,
            "titel": p.title,
            "stunden": p.hours,
            "tss": _r(p.tss, 0),
        }
        if p.adjust_note:
            entry["angepasst"] = p.adjust_note
        days.setdefault(p.day.isoformat(), []).append(entry)

    events = [
        {
            "titel": e.title,
            "start": e.start_date.isoformat(),
            "tage": e.days,
            "art": "Hauptevent" if e.priority == "A" else "Nebenevent",
            "km": e.distance_km,
            "hm": e.elevation_m,
        }
        for e in db.scalars(
            select(Event).where(Event.start_date >= today).order_by(Event.start_date)
        )
    ]
    injuries = [
        {
            "titel": i.title,
            "pause": f"{i.start.isoformat()} bis {i.end.isoformat()}",
            "waehrend_pause": INJURY_ALLOWED.get(i.allowed, i.allowed),
            "wiedereinstieg_bis": i.return_end.isoformat(),
        }
        for i in plan_injuries(db, None)
        if i.return_end >= today
    ]
    avail = get_availability(db)
    return {
        "status": _status(db, df, today),
        "athlet": _athlete(db, ctx),
        "planbeginn": plan_start.isoformat(),
        "verfuegbare_stunden": {WEEKDAYS[k]: v for k, v in sorted(avail.items())},
        "ergaenzungstraining": [k for k, v in get_options(db).items() if v],
        "events": events,
        "verletzungen": injuries,
        "hinweise": plan.warnings,
        "wochen": [
            {
                "ab": w.start.isoformat(),
                "phase": str(w.phase),
                "ziel_tss": round(w.target_tss),
                "geplant_tss": round(w.planned_tss),
                "stunden": round(w.planned_hours, 1),
                "notiz": w.note,
            }
            for w in plan.weeks[:PLAN_WEEKS]
        ],
        "einheiten": days,
        "uebernommene_anpassungen": [
            {"tag": o.day.isoformat(), "art": o.kind, "stunden": o.hours, "grund": o.reason}
            for o in db.scalars(select(PlanOverride).where(PlanOverride.day >= plan_start))
        ],
        "letzte_aktivitaeten": _recent(db, today),
    }


def workout_context(db: Session, ref: int) -> dict:
    p = db.get(PlannedWorkout, ref)
    out = planning_context(db)
    if p is not None:
        out["gewaehlte_einheit"] = {
            "id": p.id,
            "tag": p.day.isoformat(),
            "wochentag": WEEKDAYS[p.day.weekday()],
            "art": p.kind,
            "titel": p.title,
            "stunden": p.hours,
            "tss": _r(p.tss, 0),
            "beschreibung": p.description,
            "angepasst": p.adjust_note,
        }
    return out


def event_context(db: Session, ref: int) -> dict:
    from trainingsplan.planning.event_service import event_details

    e = db.get(Event, ref)
    out = planning_context(db)
    if e is None:
        return out
    details = event_details(db, e)
    gpx = details["gpx"] or {}
    profile = gpx.get("profile") or []
    step = max(1, len(profile) // 80)
    out["gewaehltes_event"] = {
        "titel": e.title,
        "start": e.start_date.isoformat(),
        "tage": e.days,
        "art": "Hauptevent" if e.priority == "A" else "Nebenevent",
        "ziel": details["goal"]["label"],
        "zielzeit_h": e.target_hours,
        "notiz": e.notes,
        "strecke": {
            k: gpx.get(k)
            for k in ("distance_km", "elevation_m", "m_per_km", "max_grade", "loop", "climbs")
            if gpx.get(k) is not None
        }
        or {"km": e.distance_km, "hm": e.elevation_m},
        "hoehenprofil_km_m": profile[::step],
        "empfehlung_der_app": details["advice"],
    }
    return out


def activity_context(db: Session, ref: int) -> dict:
    from trainingsplan.analytics.activity_detail import activity_detail

    a = db.get(Activity, ref)
    if a is None:
        return {"fehler": "Aktivität nicht gefunden"}
    detail = activity_detail(db, a, get_settings().data_dir)
    # Messreihen und GPS-Spur nie mitsenden
    keep = {k: v for k, v in detail.items() if k not in ("streams", "route", "raw_file_missing")}
    # Große Listen kürzen (Zonen, Bestwerte bleiben, Messreihen nicht)
    for key in list(keep):
        if isinstance(keep[key], list) and len(keep[key]) > 40:
            keep.pop(key)
    today = datetime.now(UTC).date()
    return {
        "status": _status(db, load_frame(db), today),
        "aktivitaet": keep,
        "umfeld_letzte_14_tage": _recent(db, today, 14),
    }


def history_context(db: Session) -> dict:
    df = load_frame(db)
    today = datetime.now(UTC).date()
    out: dict = {"status": _status(db, df, today)}
    for key, label in (("3m", "letzte_3_monate"), ("1y", "letzte_12_monate"), ("all", "gesamt")):
        period = period_for(key, today)
        part = (
            df if period is None else df.filter(pl.col("day").is_between(period.start, period.end))
        )
        out[label] = {"kennzahlen": kpis(part), "sportarten": by_category(part)}
    return out


def fitness_context(db: Session) -> dict:
    from trainingsplan.analytics.fitness_age import build_fitness

    data = build_fitness(db)
    data.pop("reference", None)
    history = data.pop("history", None) or []
    data["verlauf_quartalsweise"] = history[::3][-16:]
    ms = data.pop("measurements", [])
    data["messwerte_letzte_90_tage"] = [
        {
            k: v
            for k, v in m.items()
            if v not in (None, [], "") and k not in ("id", "garmin_fields", "blocked_fields")
        }
        for m in ms
        if m["day"] >= (date.today() - timedelta(days=90)).isoformat()
    ]
    return data


def build_context(db: Session, scope: str, ref: int | None = None) -> dict:
    if scope in ("workout", "activity", "event") and not ref:
        raise ValueError("Für diese Frage fehlt die Angabe, um welche Einheit es geht.")
    if scope == "planning":
        return planning_context(db)
    if scope == "workout" and ref:
        return workout_context(db, ref)
    if scope == "activity" and ref:
        return activity_context(db, ref)
    if scope == "event" and ref:
        return event_context(db, ref)
    if scope == "history":
        return history_context(db)
    if scope == "fitness":
        return fitness_context(db)
    raise ValueError(f"Unbekannter Bereich: {scope}")
