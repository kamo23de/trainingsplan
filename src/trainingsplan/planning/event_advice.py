"""Empfehlung für ein Event aus Ziel, Strecke (GPX), Leistungswerten und Prognose.

Alle Angaben sind Richtwerte:

- **Leistung:** Ziel-Intensitätsfaktor (Anteil der FTP) je Ziel und Eventlänge,
  am Berg mit Obergrenze, damit lange Events nicht in den ersten Stunden verloren gehen.
- **Zeit:** einfaches Fahrphysik-Modell über das Höhenprofil (Rollwiderstand,
  Luftwiderstand, Steigung) mit der Zielleistung, plus Pausen und – bei mehrtägigen
  Events – Schlaf.
- **Verpflegung:** Energie ≈ mechanische Arbeit (kJ ≈ kcal bei ~24 % Wirkungsgrad),
  Kohlenhydrate und Trinkmenge je Stunde nach Ziel.
- **Form:** prognostizierte Fitness (CTL) am Eventtag gegenüber einem Richtwert, der
  mit der Fahrzeit pro Tag und dem Ziel steigt.
"""

import math
from datetime import date, timedelta

GOALS = {
    "training": {
        "label": "Trainingsfahrt",
        "text": "Als Teil des Aufbaus fahren – kein Tapering, danach normal weitertrainieren.",
    },
    "finish": {
        "label": "Ankommen / locker",
        "text": "Genussvoll ankommen, Reserven behalten, viele Pausen sind in Ordnung.",
    },
    "steady": {
        "label": "Solide durchfahren",
        "text": "Gleichmäßig und effizient fahren, Pausen kurz halten, gutes Gefühl im Ziel.",
    },
    "ambitious": {
        "label": "Ambitioniert",
        "text": "Zügig mit Zeitziel, kurze Stopps, an den Anstiegen kontrolliert Druck machen.",
    },
    "race": {
        "label": "Wettkampf / Bestzeit",
        "text": "Volle Leistung im Rahmen des Durchhaltbaren, minimale Standzeiten.",
    },
}
DEFAULT_GOAL = "steady"

# Ziel-IF (Anteil der FTP) je Ziel – für Eintagesfahrten bis 200 km …
IF_SHORT = {"training": 0.65, "finish": 0.62, "steady": 0.68, "ambitious": 0.74, "race": 0.82}
# … und für lange bzw. mehrtägige Events (Ultra)
IF_ULTRA = {"training": 0.55, "finish": 0.52, "steady": 0.57, "ambitious": 0.62, "race": 0.67}
CLIMB_CAP = {"training": 0.85, "finish": 0.80, "steady": 0.85, "ambitious": 0.92, "race": 1.0}
CARBS_G_H = {"training": 60, "finish": 50, "steady": 60, "ambitious": 75, "race": 90}
# Standzeit-Anteil an der Fahrzeit
STOP_SHARE_SHORT = {
    "training": 0.08,
    "finish": 0.15,
    "steady": 0.08,
    "ambitious": 0.05,
    "race": 0.02,
}
STOP_SHARE_ULTRA = {
    "training": 0.15,
    "finish": 0.25,
    "steady": 0.15,
    "ambitious": 0.10,
    "race": 0.07,
}
SLEEP_H_PER_NIGHT = {"training": 5, "finish": 6, "steady": 4, "ambitious": 3, "race": 1.5}

# Zeitlimits für Brevets (BRM) nach Distanz in Stunden
BREVET_LIMITS = [(200, 13.5), (300, 20), (400, 27), (600, 40), (1000, 75), (1200, 90)]

ULTRA_KM = 250
G = 9.81
RHO = 1.2
CRR = 0.006
DRIVETRAIN = 0.97
MAX_DESCENT_KMH = 50
MIN_SPEED_KMH = 4


def goal_info(goal: str | None) -> dict:
    key = goal if goal in GOALS else DEFAULT_GOAL
    return {"key": key, **GOALS[key]}


def target_if(goal: str, km_per_day: float, days: int) -> float:
    ultra = km_per_day >= ULTRA_KM or days > 1
    return (IF_ULTRA if ultra else IF_SHORT)[goal]


def brevet_limit(title: str, distance_km: float | None) -> tuple[int, float] | None:
    t = (title or "").lower()
    if not distance_km or not any(
        k in t for k in ("brm", "brevet", "paris - brest", "paris-brest", "pbp")
    ):
        return None
    if "paris" in t and "brest" in t:
        return 1200, 90.0
    nominal = min(BREVET_LIMITS, key=lambda x: abs(x[0] - distance_km))
    return nominal if abs(nominal[0] - distance_km) <= nominal[0] * 0.15 else None


def _speed(power_w: float, grade: float, mass: float, cda: float) -> float:
    """Geschwindigkeit (m/s) bei gegebener Leistung und Steigung (Newton-Verfahren)."""
    p = power_w * DRIVETRAIN
    theta = math.atan(grade)
    f_const = mass * G * (math.sin(theta) + CRR * math.cos(theta))
    v = 8.0
    for _ in range(40):
        f = 0.5 * RHO * cda * v**3 + f_const * v - p
        df = 1.5 * RHO * cda * v**2 + f_const
        if df <= 0:
            break
        nv = v - f / df
        if abs(nv - v) < 1e-4:
            v = nv
            break
        v = max(0.3, nv)
    return v


def ride_time_h(
    segments: list[list[float]],
    ftp: float,
    goal: str,
    target: float,
    mass: float,
    cda: float,
) -> tuple[float, float, float]:
    """Fahrzeit (h), mechanische Arbeit (kJ) und Normalized-Power-Schätzung über das Profil."""
    base_w = ftp * target
    cap_w = ftp * CLIMB_CAP[goal]
    total_s = work_j = 0.0
    p4 = 0.0
    for (d0, e0), (d1, e1) in zip(segments, segments[1:], strict=False):
        dist = d1 - d0
        if dist <= 0:
            continue
        grade = max(-0.2, min(0.25, (e1 - e0) / dist))
        # Am Berg etwas mehr Druck (bis zur Obergrenze), bergab locker rollen
        if grade > 0.02:
            power = min(cap_w, base_w * (1 + min(grade, 0.1) * 2.5))
        elif grade < -0.02:
            power = base_w * 0.4
        else:
            power = base_w
        v = _speed(power, grade, mass, cda)
        v = min(max(v, MIN_SPEED_KMH / 3.6), MAX_DESCENT_KMH / 3.6)
        t = dist / v
        total_s += t
        work_j += power * t
        p4 += power**4 * t
    np_w = (p4 / total_s) ** 0.25 if total_s else 0
    return total_s / 3600, work_j / 1000, np_w


def synthetic_segments(distance_km: float, elevation_m: float | None) -> list[list[float]]:
    """Ohne GPX: Höhenmeter gleichmäßig auf auf- und absteigende Abschnitte verteilen."""
    total = distance_km * 1000
    gain = elevation_m or 0
    n = max(2, int(total // 1000))
    seg_len = total / n
    # Wellen von je 10 km: erste Hälfte hoch, zweite runter
    waves = max(1, int(distance_km // 10))
    rise_per_wave = gain / waves
    out, ele = [[0.0, 0.0]], 0.0
    for i in range(1, n + 1):
        pos = (i * seg_len) % 10000
        step = rise_per_wave / (5000 / seg_len) if gain else 0
        ele += step if pos <= 5000 and pos > 0 else -step
        out.append([i * seg_len, ele])
    return out


def required_ctl(hours_per_day: float, goal: str, days: int) -> float:
    """Richtwert für die Fitness (CTL) am Eventtag."""
    base = 20 + 3.5 * min(hours_per_day, 14)
    bonus = {"training": -5, "finish": 0, "steady": 5, "ambitious": 12, "race": 18}[goal]
    multi = min(10, 3 * (days - 1))
    return round(min(110, base + bonus + multi))


def _fmt_h(h: float) -> str:
    m = round(h * 60)
    return f"{m // 60}:{m % 60:02d} h"


def build_advice(
    *,
    title: str,
    start: date,
    days: int,
    distance_km: float | None,
    elevation_m: float | None,
    goal: str | None,
    target_hours: float | None,
    gpx: dict | None,
    ftp: int | None,
    weight_kg: float | None,
    ctl_at_event: float | None,
    today: date,
) -> dict:
    g = goal_info(goal)
    key = g["key"]
    days = max(1, days or 1)
    if gpx and gpx.get("distance_km"):
        distance_km = gpx["distance_km"]
        if gpx.get("has_elevation"):
            elevation_m = gpx["elevation_m"]
    out: dict = {"goal": g, "notes": [], "missing": []}
    if not distance_km:
        out["missing"].append("Distanz (oder GPX-Track)")
        return out
    km_day = distance_km / days
    ultra = km_day >= ULTRA_KM or days > 1
    tif = target_if(key, km_day, days)
    m_per_km = (elevation_m or 0) / distance_km
    out["route"] = {
        "distance_km": round(distance_km, 1),
        "elevation_m": round(elevation_m) if elevation_m else None,
        "m_per_km": round(m_per_km, 1),
        "terrain": "flach"
        if m_per_km < 5
        else "wellig"
        if m_per_km < 10
        else "hügelig"
        if m_per_km < 15
        else "bergig",
        "source": "GPX-Track" if gpx else "Angaben zum Event",
    }

    if not ftp:
        out["missing"].append("FTP (aus den Aktivitäten oder Schwellenwerten)")
    weight = weight_kg or 78.0
    if not weight_kg:
        out["missing"].append("Körpergewicht (Messwert) – gerechnet mit 78 kg")
    # Rad + Gepäck: Brevet/Ultra mehr Gepäck, aufrechtere Haltung
    mass = weight + (13 if ultra else 9)
    cda = 0.42 if ultra else 0.36

    if ftp:
        segs = (gpx or {}).get("segments") or synthetic_segments(distance_km, elevation_m)
        ride_h, work_kj, np_w = ride_time_h(segs, ftp, key, tif, mass, cda)
        stop_share = (STOP_SHARE_ULTRA if ultra else STOP_SHARE_SHORT)[key]
        sleep_h = SLEEP_H_PER_NIGHT[key] * (days - 1)
        total_h = ride_h * (1 + stop_share) + sleep_h
        tss = ride_h * (np_w / ftp) ** 2 * 100
        out["pacing"] = {
            "target_if": tif,
            "flat_w": [round(ftp * (tif - 0.04)), round(ftp * (tif + 0.03))],
            "climb_cap_w": round(ftp * CLIMB_CAP[key]),
            "climb_cap_pct": round(CLIMB_CAP[key] * 100),
            "w_per_kg_flat": round(ftp * tif / weight, 2),
            "text": (
                f"In der Ebene {round(ftp * (tif - 0.04))}–{round(ftp * (tif + 0.03))} W "
                f"(≈ {round(tif * 100)} % FTP). Am Berg höchstens {round(ftp * CLIMB_CAP[key])} W"
                + (", in den ersten Stunden eher darunter." if ultra else ".")
            ),
        }
        out["time"] = {
            "ride_h": round(ride_h, 1),
            "ride": _fmt_h(ride_h),
            "stops_h": round(ride_h * stop_share, 1),
            "sleep_h": sleep_h,
            "total_h": round(total_h, 1),
            "total": _fmt_h(total_h),
            "avg_kmh_moving": round(distance_km / ride_h, 1),
            "avg_kmh_total": round(distance_km / total_h, 1),
            "assumptions": (
                f"{weight:.0f} kg + {mass - weight:.0f} kg Rad/Gepäck, Luftwiderstand CdA {cda}, "
                f"Pausen {round(stop_share * 100)} % der Fahrzeit"
                + (f", Schlaf {SLEEP_H_PER_NIGHT[key]} h je Nacht" if days > 1 else "")
            ),
        }
        out["load"] = {"tss": round(tss), "work_kj": round(work_kj), "np_w": round(np_w)}

        if target_hours:
            need_kmh = distance_km / max(0.5, target_hours - sleep_h - 0)
            diff = total_h - target_hours
            out["target"] = {
                "hours": target_hours,
                "text": (
                    f"Zielzeit {_fmt_h(target_hours)}: "
                    + (
                        f"realistisch – geschätzt {_fmt_h(total_h)}, also {_fmt_h(-diff)} Puffer."
                        if diff <= 0
                        else f"geschätzt {_fmt_h(total_h)}, also {_fmt_h(diff)} langsamer. "
                        f"Nötig wären im Schnitt {need_kmh:.1f} km/h inklusive Pausen – "
                        "Standzeiten verkürzen oder das Ziel anpassen."
                    )
                ),
                "ok": diff <= 0,
            }
        limit = brevet_limit(title, distance_km)
        if limit:
            buffer = limit[1] - total_h
            out["limit"] = {
                "nominal_km": limit[0],
                "hours": limit[1],
                "buffer_h": round(buffer, 1),
                "ok": buffer > 0,
                "text": (
                    f"Zeitlimit {limit[0]} km: {limit[1]:g} h – "
                    + (
                        f"Puffer etwa {_fmt_h(buffer)}."
                        if buffer > 0
                        else f"Schätzung liegt {_fmt_h(-buffer)} darüber! "
                        "Pausen und Schlaf knapper planen."
                    )
                ),
            }

        # Verpflegung
        carbs = CARBS_G_H[key]
        out["fuel"] = {
            "kcal": round(work_kj * 1.0 + ride_h * 70),  # Arbeit + Grundumsatz während der Fahrt
            "carbs_g_h": carbs,
            "carbs_total_g": round(carbs * ride_h),
            "fluid_l_h": [0.5, 0.75],
            "fluid_total_l": round(0.6 * ride_h, 1),
            "text": (
                f"{carbs} g Kohlenhydrate pro Stunde ab der ersten halben Stunde, "
                f"0,5–0,75 l pro Stunde trinken (bei Hitze mehr, mit Salz). "
                f"Insgesamt etwa {round(carbs * ride_h)} g Kohlenhydrate."
            ),
        }

    # Anstiege und Übersetzung
    if gpx and gpx.get("has_elevation"):
        climbs = sorted(gpx.get("climbs", []), key=lambda c: -c["gain_m"])[:6]
        out["climbs"] = sorted(climbs, key=lambda c: c["start_km"])
        if gpx.get("max_grade", 0) >= 12:
            out["notes"].append(
                f"Steilste Stelle etwa {gpx['max_grade']:.0f} % – sehr kleine Übersetzung "
                "(z. B. 34×34 oder kleiner) einplanen, besonders mit Gepäck."
            )
        elif gpx.get("max_grade", 0) >= 9:
            out["notes"].append(
                f"Steilste Stelle etwa {gpx['max_grade']:.0f} % – kompakte Übersetzung "
                "(z. B. 34×32) ist hilfreich."
            )

    # Form am Eventtag
    hours_day = (out.get("time", {}).get("ride_h") or km_day / 25) / days
    need = required_ctl(hours_day, key, days)
    if ctl_at_event is not None:
        gap = ctl_at_event - need
        status = "good" if gap >= -3 else "warn" if gap >= -12 else "bad"
        out["fitness"] = {
            "ctl_projected": round(ctl_at_event),
            "ctl_target": need,
            "status": status,
            "text": (
                f"Prognose Fitness am Start: CTL {ctl_at_event:.0f} (Richtwert {need}). "
                + (
                    "Passt."
                    if status == "good"
                    else "Etwas knapp – lange Grundlagenfahrten konsequent einhalten."
                    if status == "warn"
                    else "Deutlich darunter – Ziel überdenken oder den Aufbau verlängern."
                )
            ),
        }
    else:
        out["fitness"] = {"ctl_target": need, "text": f"Richtwert Fitness am Start: CTL {need}."}

    # Vorbereitung
    weeks_left = (start - today).days // 7
    prep = []
    if key != "training":
        longest = min(distance_km * (0.6 if ultra else 0.8), 400)
        by = start - timedelta(weeks=3)
        prep.append(
            f"Längste Trainingsfahrt bis {by.strftime('%d.%m.')}: etwa {round(longest, -1):.0f} km"
            + (" mit kompletter Ausrüstung und Nachtfahrt-Licht." if ultra else ".")
        )
    if m_per_km >= 10:
        prep.append("Regelmäßig hügelige Strecken und Sweet-Spot-Anstiege einbauen.")
    if ultra:
        prep.append(
            "Verpflegung, Sitzposition und Kleidung auf langen Fahrten testen – "
            "nichts Neues am Eventtag."
        )
    if days > 1:
        prep.append(
            "Einmal zwei lange Tage hintereinander fahren (Back-to-Back), "
            "um die Erholung über Nacht zu üben."
        )
    if key in ("ambitious", "race"):
        prep.append(
            "Schwellen- und Sweet-Spot-Einheiten im Aufbau nicht auslassen; Tapering einhalten."
        )
    out["preparation"] = prep
    out["weeks_left"] = weeks_left
    if gpx and not gpx.get("has_elevation"):
        out["notes"].append(
            "Der GPX-Track enthält keine Höhenangaben – Höhenmeter aus dem Event verwendet."
        )
    return out
