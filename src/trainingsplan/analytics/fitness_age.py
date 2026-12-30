"""Fitnessalter: geschätzte VO2max im Vergleich zu Altersnormen.

Zwei Schätzungen der maximalen Sauerstoffaufnahme (VO2max, ml/kg/min):

1. **HUNT-Modell ohne Belastungstest** (Nes et al., Med Sci Sports Exerc 2011):
   Alter, Taillenumfang, Ruhepuls und ein Aktivitätsindex. Der Index stammt im
   Original aus einem Fragebogen (Häufigkeit × Intensität × Dauer, 0–15); hier wird
   er aus den aufgezeichneten Aktivitäten der letzten 12 Wochen abgeleitet.
2. **Aus der Leistung**: beste mittlere 5-Minuten-Leistung der letzten 90 Tage als
   Näherung der Leistung bei VO2max, umgerechnet mit 10,8 × W/kg + 7 (ACSM).

Das **Fitnessalter** ist das Alter, in dem der Durchschnitt der gesunden
norwegischen Referenzgruppe (HUNT 3, Loe et al., PLoS One 2013) genau diese
VO2max hat. Die Referenz liegt als Mittelwert ± Standardabweichung je
Altersdekade vor; dazwischen wird linear interpoliert.
"""

import math
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from statistics import median

from sqlalchemy import select
from sqlalchemy.orm import Session

from trainingsplan.analytics.categories import category_of
from trainingsplan.storage.models import (
    Activity,
    AthleteProfile,
    AthleteThreshold,
    BodyMeasurement,
)

# Loe et al. 2013, Tabelle 2: VO2max (ml/kg/min) je Altersgruppe, Mitte der Dekade
REFERENCE: dict[str, list[tuple[float, float, float]]] = {
    "m": [
        (25, 54.4, 8.4),
        (35, 49.1, 7.5),
        (45, 47.2, 7.7),
        (55, 42.6, 7.4),
        (65, 39.2, 6.7),
        (75, 35.3, 6.5),
    ],
    "f": [
        (25, 43.0, 7.7),
        (35, 40.0, 6.8),
        (45, 38.4, 6.9),
        (55, 34.4, 5.7),
        (65, 31.1, 5.1),
        (75, 28.3, 5.2),
    ],
}
MIN_AGE, MAX_AGE = 20, 90
POWER_WINDOW_DAYS = 90
PA_WEEKS = 12
Z90 = 1.2816  # 90. Perzentil der Normalverteilung


def reference_at(age: float, sex: str) -> tuple[float, float]:
    """Mittelwert und Standardabweichung der Referenz für ein Alter."""
    pts = REFERENCE[sex]
    if age <= pts[0][0]:
        (a0, m0, s0), (a1, m1, _) = pts[0], pts[1]
        return m0 + (age - a0) * (m1 - m0) / (a1 - a0), s0
    if age >= pts[-1][0]:
        (a0, m0, _), (a1, m1, s1) = pts[-2], pts[-1]
        return m1 + (age - a1) * (m1 - m0) / (a1 - a0), s1
    for (a0, m0, s0), (a1, m1, s1) in zip(pts, pts[1:], strict=False):
        if a0 <= age <= a1:
            t = (age - a0) / (a1 - a0)
            return m0 + t * (m1 - m0), s0 + t * (s1 - s0)
    raise AssertionError("unerreichbar")


def fitness_age(vo2max: float, sex: str) -> dict:
    """Alter, in dem der Referenz-Durchschnitt ``vo2max`` beträgt (begrenzt auf 20–90)."""
    pts = REFERENCE[sex]
    segments = list(zip(pts, pts[1:], strict=False))
    # Werte über der jüngsten bzw. unter der ältesten Gruppe: Randsegment fortschreiben
    for i, ((a0, m0, _), (a1, m1, _)) in enumerate(segments):
        first, last = i == 0, i == len(segments) - 1
        if (m1 <= vo2max <= m0) or (first and vo2max > m0) or (last and vo2max < m1):
            age = a0 + (m0 - vo2max) * (a1 - a0) / (m0 - m1)
            break
    clamped = min(max(age, MIN_AGE), MAX_AGE)
    return {
        "years": round(clamped, 1),
        "below_min": age < MIN_AGE,
        "above_max": age > MAX_AGE,
    }


def percentile(vo2max: float, age: float, sex: str) -> int:
    """Anteil der Gleichaltrigen in der Referenz mit niedrigerer VO2max (Normalverteilung)."""
    mean, sd = reference_at(age, sex)
    z = (vo2max - mean) / sd
    return round(50 * (1 + math.erf(z / math.sqrt(2))))


def hunt_vo2max(sex: str, age: float, waist_cm: float, rest_hr: float, pa_index: float) -> float:
    """Nes et al. 2011, Modell mit Taillenumfang."""
    if sex == "m":
        value = 100.27 - 0.296 * age - 0.369 * waist_cm - 0.155 * rest_hr + 0.226 * pa_index
    else:
        value = 74.736 - 0.247 * age - 0.259 * waist_cm - 0.114 * rest_hr + 0.198 * pa_index
    return round(value, 1)


def power_vo2max(best_5min_w: float, weight_kg: float) -> float:
    return round(10.8 * best_5min_w / weight_kg + 7, 1)


def age_on(birth: date, day: date) -> float:
    return (day - birth).days / 365.2425


# --- Aktivitätsindex aus den Aktivitäten ------------------------------------------


@dataclass
class PaIndex:
    value: float
    frequency: float
    intensity: int
    duration: float
    sessions_per_week: float
    median_minutes: float | None
    hard_per_week: float

    def as_dict(self) -> dict:
        return {
            "value": round(self.value, 2),
            "frequency": self.frequency,
            "intensity": self.intensity,
            "duration": self.duration,
            "sessions_per_week": round(self.sessions_per_week, 1),
            "median_minutes": round(self.median_minutes) if self.median_minutes else None,
            "hard_per_week": round(self.hard_per_week, 1),
            "weeks": PA_WEEKS,
        }


def pa_index(activities: list[Activity], weeks: int = PA_WEEKS) -> PaIndex:
    """HUNT-Aktivitätsindex aus Trainingseinheiten (ohne eBike, mindestens 10 Minuten).

    Häufigkeit: unter 1×/Woche 0 (wie im Original als inaktiv gewertet), 1× = 1,
    2–4× = 2,5, ab 4,5× (fast täglich) = 5. Intensität: 3 („bis zur Erschöpfung“),
    wenn im Schnitt mindestens eine Einheit pro Woche einen Intensitätsfaktor ≥ 0,9
    hat, 1 bei durchweg lockeren Einheiten (IF < 0,6), sonst 2. Dauer: typische
    Einheit < 15 min 0,1, 15–29 min 0,38, 30–60 min 0,75, länger 1,0.
    """
    sessions = [a for a in activities if not a.is_ebike and (a.moving_time_s or 0) >= 600]
    per_week = len(sessions) / weeks
    if per_week < 1:
        frequency = 0.0
    elif per_week < 2:
        frequency = 1.0
    elif per_week < 4.5:
        frequency = 2.5
    else:
        frequency = 5.0

    factors = [a.intensity_factor for a in sessions if a.intensity_factor]
    hard = sum(1 for f in factors if f >= 0.9) / weeks
    if hard >= 1:
        intensity = 3
    elif factors and max(factors) < 0.6:
        intensity = 1
    else:
        intensity = 2

    minutes = median([a.moving_time_s / 60 for a in sessions]) if sessions else None
    if minutes is None or minutes < 15:
        duration = 0.1
    elif minutes < 30:
        duration = 0.38
    elif minutes <= 60:
        duration = 0.75
    else:
        duration = 1.0

    value = frequency * intensity * duration if frequency else 0.0
    return PaIndex(value, frequency, intensity, duration, per_week, minutes, hard)


# --- Daten aus der Datenbank -------------------------------------------------------


def get_profile(db: Session) -> AthleteProfile:
    profile = db.get(AthleteProfile, 1)
    if profile is None:
        profile = AthleteProfile(id=1)
    return profile


def _start(day: date) -> datetime:
    return datetime.combine(day, time.min, tzinfo=UTC)


def latest_measure(db: Session, column, day: date):
    """Jüngster Messwert bis einschließlich ``day``: (Wert, Datum) oder (None, None)."""
    row = db.execute(
        select(column, BodyMeasurement.day)
        .where(BodyMeasurement.day <= day, column.is_not(None))
        .order_by(BodyMeasurement.day.desc())
        .limit(1)
    ).first()
    return (row[0], row[1]) if row else (None, None)


def weight_on(db: Session, day: date) -> tuple[float | None, str | None, date | None]:
    """Gewicht an einem Tag: eigene Messung, sonst Garmin-Profil aus der FIT-Datei,
    sonst Wert aus den Leistungsschwellen."""
    value, when = latest_measure(db, BodyMeasurement.weight_kg, day)
    if value:
        return value, "Messung", when
    row = db.execute(
        select(Activity.file_weight_kg, Activity.start_time)
        .where(
            Activity.file_weight_kg.is_not(None), Activity.start_time < _start(day + timedelta(1))
        )
        .order_by(Activity.start_time.desc())
        .limit(1)
    ).first()
    if row:
        return row[0], "Garmin-Profil", row[1].date()
    row = db.execute(
        select(AthleteThreshold.weight_kg, AthleteThreshold.valid_from)
        .where(AthleteThreshold.weight_kg.is_not(None), AthleteThreshold.valid_from <= day)
        .order_by(AthleteThreshold.valid_from.desc())
        .limit(1)
    ).first()
    if row:
        return row[0], "Schwellenwerte", row[1]
    return None, None, None


def rest_hr_on(db: Session, day: date) -> tuple[int | None, date | None]:
    """Ruhepuls: Mittel der Messungen in den 7 Tagen bis zur jüngsten Messung (glättet
    die täglichen Garmin-Werte), sonst Wert aus den Leistungsschwellen."""
    value, when = latest_measure(db, BodyMeasurement.rest_hr_bpm, day)
    if value:
        values = db.scalars(
            select(BodyMeasurement.rest_hr_bpm).where(
                BodyMeasurement.day > when - timedelta(days=7),
                BodyMeasurement.day <= when,
                BodyMeasurement.rest_hr_bpm.is_not(None),
            )
        ).all()
        return round(sum(values) / len(values)), when
    row = db.execute(
        select(AthleteThreshold.rest_hr_bpm, AthleteThreshold.valid_from)
        .where(AthleteThreshold.rest_hr_bpm.is_not(None), AthleteThreshold.valid_from <= day)
        .order_by(AthleteThreshold.valid_from.desc())
        .limit(1)
    ).first()
    return (row[0], row[1]) if row else (None, None)


def best_power(db: Session, day: date, window_days: int = POWER_WINDOW_DAYS) -> Activity | None:
    """Aktivität mit der höchsten 5-Minuten-Leistung im Zeitfenster bis ``day``."""
    return db.scalars(
        select(Activity)
        .where(
            Activity.best_5min_w.is_not(None),
            Activity.is_ebike.is_(False),
            Activity.start_time >= _start(day - timedelta(days=window_days - 1)),
            Activity.start_time < _start(day + timedelta(days=1)),
        )
        .order_by(Activity.best_5min_w.desc())
        .limit(1)
    ).first()


def activities_between(db: Session, first: date, last: date) -> list[Activity]:
    return list(
        db.scalars(
            select(Activity).where(
                Activity.start_time >= _start(first),
                Activity.start_time < _start(last + timedelta(days=1)),
            )
        )
    )


# --- Auswertung --------------------------------------------------------------------


def blood_pressure(db: Session, today: date, days: int = 30) -> dict | None:
    """Mittelwert der Messungen der letzten ``days`` Tage, eingeordnet nach den
    Kategorien der ESC-Leitlinie 2024 (Praxiswerte)."""
    rows = db.execute(
        select(BodyMeasurement.systolic_mmhg, BodyMeasurement.diastolic_mmhg).where(
            BodyMeasurement.day > today - timedelta(days=days),
            BodyMeasurement.day <= today,
            BodyMeasurement.systolic_mmhg.is_not(None),
            BodyMeasurement.diastolic_mmhg.is_not(None),
        )
    ).all()
    if not rows:
        return None
    sys_avg = sum(r[0] for r in rows) / len(rows)
    dia_avg = sum(r[1] for r in rows) / len(rows)
    if sys_avg >= 140 or dia_avg >= 90:
        category, status = "Hypertonie", "bad"
    elif sys_avg >= 120 or dia_avg >= 70:
        category, status = "erhöht", "warn"
    else:
        category, status = "nicht erhöht", "good"
    return {
        "systolic": round(sys_avg),
        "diastolic": round(dia_avg),
        "count": len(rows),
        "days": days,
        "category": category,
        "status": status,
    }


def _estimate(vo2: float, age: float, sex: str) -> dict:
    return {
        "vo2max": vo2,
        "fitness_age": fitness_age(vo2, sex),
        "percentile": percentile(vo2, age, sex),
        "reference_mean": round(reference_at(age, sex)[0], 1),
    }


def power_estimate(db: Session, day: date, sex: str, birth: date) -> dict | None:
    best = best_power(db, day)
    if best is None:
        return None
    weight, source, weight_day = weight_on(db, day)
    if not weight:
        return {"missing": ["Gewicht"], "best_5min_w": best.best_5min_w}
    vo2 = power_vo2max(best.best_5min_w, weight)
    return {
        **_estimate(vo2, age_on(birth, day), sex),
        "best_5min_w": round(best.best_5min_w),
        "w_per_kg": round(best.best_5min_w / weight, 2),
        "activity_id": best.id,
        "activity_date": best.start_time.date().isoformat(),
        "activity_name": best.name or category_of(best.sport, best.sub_sport, best.is_ebike),
        "weight_kg": round(weight, 1),
        "weight_source": source,
        "weight_date": weight_day.isoformat() if weight_day else None,
        "window_days": POWER_WINDOW_DAYS,
    }


def hunt_estimate(db: Session, day: date, sex: str, birth: date) -> dict:
    waist, waist_day = latest_measure(db, BodyMeasurement.waist_cm, day)
    rhr, rhr_day = rest_hr_on(db, day)
    pai = pa_index(activities_between(db, day - timedelta(weeks=PA_WEEKS) + timedelta(1), day))
    missing = [name for name, v in (("Taillenumfang", waist), ("Ruhepuls", rhr)) if not v]
    out = {
        "inputs": {
            "waist_cm": waist,
            "waist_date": waist_day.isoformat() if waist_day else None,
            "rest_hr_bpm": rhr,
            "rest_hr_date": rhr_day.isoformat() if rhr_day else None,
            "pa": pai.as_dict(),
        },
        "missing": missing,
    }
    if missing:
        return out
    age = age_on(birth, day)
    return {**out, **_estimate(hunt_vo2max(sex, age, waist, rhr, pai.value), age, sex)}


def _month_ends(first: date, last: date) -> list[date]:
    out, y, m = [], first.year, first.month
    while True:
        nxt = date(y + (m == 12), m % 12 + 1, 1)
        end = nxt - timedelta(days=1)
        if end >= last:
            out.append(last)
            return out
        out.append(end)
        y, m = nxt.year, nxt.month


def history(db: Session, today: date, sex: str, birth: date) -> list[dict]:
    """Verlauf je Monatsende: VO2max aus Leistung (rollierend 90 Tage) und, wo
    Taille und Ruhepuls vorliegen, aus dem HUNT-Modell."""
    first = db.scalar(select(Activity.start_time).order_by(Activity.start_time).limit(1))
    if first is None:
        return []
    points = []
    for day in _month_ends(first.date(), today):
        age = age_on(birth, day)
        row = {"date": day.isoformat(), "age": round(age, 1), "reference": None}
        row["reference"] = round(reference_at(age, sex)[0], 1)
        p = power_estimate(db, day, sex, birth)
        if p and "vo2max" in p:
            row["power_vo2max"] = p["vo2max"]
            row["power_fitness_age"] = p["fitness_age"]["years"]
        h = hunt_estimate(db, day, sex, birth)
        if "vo2max" in h:
            row["hunt_vo2max"] = h["vo2max"]
            row["hunt_fitness_age"] = h["fitness_age"]["years"]
        points.append(row)
    return points


def reference_curve(sex: str) -> list[dict]:
    out = []
    for age in range(MIN_AGE, MAX_AGE + 1):
        mean, sd = reference_at(age, sex)
        out.append(
            {
                "age": age,
                "p10": round(mean - Z90 * sd, 1),
                "p50": round(mean, 1),
                "p90": round(mean + Z90 * sd, 1),
            }
        )
    return out


def profile_dict(profile: AthleteProfile) -> dict:
    return {
        "birth_date": profile.birth_date.isoformat() if profile.birth_date else None,
        "sex": profile.sex,
        "height_cm": profile.height_cm,
    }


def measurement_dict(m: BodyMeasurement) -> dict:
    return {
        "id": m.id,
        "day": m.day.isoformat(),
        "weight_kg": m.weight_kg,
        "waist_cm": m.waist_cm,
        "rest_hr_bpm": m.rest_hr_bpm,
        "systolic_mmhg": m.systolic_mmhg,
        "diastolic_mmhg": m.diastolic_mmhg,
        "body_fat_pct": m.body_fat_pct,
        "note": m.note,
        "garmin_fields": [f for f in (m.garmin_fields or "").split(",") if f],
        "blocked_fields": [f for f in (m.blocked_fields or "").split(",") if f],
    }


def build_fitness(db: Session, today: date | None = None) -> dict:
    today = today or date.today()
    profile = get_profile(db)
    measurements = db.scalars(select(BodyMeasurement).order_by(BodyMeasurement.day.desc())).all()
    out: dict = {
        "today": today.isoformat(),
        "profile": profile_dict(profile),
        "measurements": [measurement_dict(m) for m in measurements],
        "blood_pressure": blood_pressure(db, today),
        "missing_profile": [
            name
            for name, v in (("Geburtsdatum", profile.birth_date), ("Geschlecht", profile.sex))
            if not v
        ],
    }
    weight, source, weight_day = weight_on(db, today)
    out["weight"] = {
        "kg": weight,
        "source": source,
        "date": weight_day.isoformat() if weight_day else None,
    }
    if out["missing_profile"]:
        return out
    sex, birth = profile.sex, profile.birth_date
    age = age_on(birth, today)
    if profile.height_cm and weight:
        out["bmi"] = round(weight / (profile.height_cm / 100) ** 2, 1)
    out.update(
        age=round(age, 1),
        power=power_estimate(db, today, sex, birth),
        hunt=hunt_estimate(db, today, sex, birth),
        reference=reference_curve(sex),
        history=history(db, today, sex, birth),
    )
    return out
