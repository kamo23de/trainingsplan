"""Gesundheitsdaten aus Garmin Connect: Gewicht und Ruhepuls importieren.

Gewicht (mit Körperfett) kommt aus dem ``weight-service``, der Ruhepuls aus den
Tageszusammenfassungen (``heartRate.restingValue``). Beides landet in den
Messwerten der Fitnessalter-Seite; selbst eingetragene Werte haben Vorrang.

Blutdruck gibt die Personal API nicht heraus (alle bekannten Adressen: HTTP 404).

Blutdruck hat im offiziellen Python-Client keine eigene Funktion. Garmin Connect
legt ihn im ``bloodpressure-service`` ab; ob die Personal API diesen Dienst nach
außen freigibt, ist nicht dokumentiert. ``probe`` fragt daher mehrere mögliche
Adressen ab und meldet, was zurückkommt – nur lesend, ohne etwas zu speichern
(außer auf Wunsch die Rohantworten für die weitere Entwicklung).
"""

import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import date, timedelta
from functools import partial
from typing import Any

from garmin_personal_api import HttpError
from sqlalchemy import select
from sqlalchemy.orm import Session

from trainingsplan.storage.models import BodyMeasurement

WEIGHT_CHUNK_DAYS = 90
SUMMARY_CHUNK_DAYS = 28
PAUSE_S = 0.3


@dataclass
class ProbeResult:
    name: str
    request: str
    status: str  # "ok", "leer", "nicht freigegeben", "nicht gefunden", "Fehler"
    http_status: int | None = None
    records: int = 0
    fields: list[str] = field(default_factory=list)
    example: dict | None = None
    latest: str | None = None
    payload: Any = None
    error: str | None = None


def _walk(payload: Any) -> Iterator[dict]:
    """Alle Objekte in einer verschachtelten JSON-Antwort."""
    if isinstance(payload, dict):
        yield payload
        for value in payload.values():
            yield from _walk(value)
    elif isinstance(payload, list):
        for value in payload:
            yield from _walk(value)


def find_records(payload: Any, *keys: str) -> list[dict]:
    """Objekte, die alle ``keys`` mit einem Zahlenwert enthalten."""
    return [
        obj
        for obj in _walk(payload)
        if all(
            isinstance(obj.get(k), int | float) and not isinstance(obj.get(k), bool) for k in keys
        )
    ]


def _date_of(record: dict) -> str | None:
    for key in (
        "calendarDate",
        "measurementTimestampLocal",
        "timestampLocal",
        "date",
        "summaryDate",
        "measurementTimestampGMT",
    ):
        value = record.get(key)
        if isinstance(value, str) and value[:4].isdigit():
            return value[:10]
    return None


def _short(record: dict, keep: tuple[str, ...]) -> dict:
    out = {k: record[k] for k in keep if k in record}
    when = _date_of(record)
    if when:
        out = {"datum": when, **out}
    return out


@dataclass
class Probe:
    name: str
    request: str
    call: Callable[[Any], Any]
    keys: tuple[str, ...]  # Kennzeichen eines Messwerts in der Antwort
    show: tuple[str, ...]  # Felder für das Beispiel


def probes(start: date, end: date) -> list[Probe]:
    s, e = start.isoformat(), end.isoformat()
    bp_keys = ("systolic", "diastolic")
    bp_show = ("systolic", "diastolic", "pulse", "sourceType", "notes")
    return [
        Probe(
            "Blutdruck (Zeitraum)",
            f"/bloodpressure-service/bloodpressure/range/{s}/{e}?includeAll=true",
            lambda c: c.get(
                f"/bloodpressure-service/bloodpressure/range/{s}/{e}",
                params={"includeAll": "true"},
            ),
            bp_keys,
            bp_show,
        ),
        Probe(
            "Blutdruck (Tagesansicht)",
            f"/bloodpressure-service/bloodpressure/dayview/{e}",
            lambda c: c.get(f"/bloodpressure-service/bloodpressure/dayview/{e}"),
            bp_keys,
            bp_show,
        ),
        Probe(
            "Blutdruck (Statistik)",
            f"/usersummary-service/stats/bloodpressure/daily/{s}/{e}",
            lambda c: c.get(f"/usersummary-service/stats/bloodpressure/daily/{s}/{e}"),
            bp_keys,
            bp_show,
        ),
        Probe(
            "Gewicht",
            f"/weight-service/weight/range/{s}/{e}?includeAll=true",
            lambda c: c.get_weight_measurements(start, end),
            ("weight",),
            ("weight", "bodyFat", "sourceType"),
        ),
        Probe(
            "Ruhepuls (Tageszusammenfassung)",
            f"/usersummary-service/v2/dailysummaries?startDate={s}&endDate={e}",
            lambda c: c.get_daily_summaries(start, end),
            ("restingHeartRate",),
            ("restingHeartRate", "minHeartRate", "maxHeartRate"),
        ),
    ]


def run_probe(client, probe: Probe) -> ProbeResult:
    try:
        payload = probe.call(client)
    except HttpError as exc:
        code = exc.status_code
        status = {401: "nicht freigegeben", 403: "nicht freigegeben", 404: "nicht gefunden"}.get(
            code, "Fehler"
        )
        return ProbeResult(
            probe.name,
            probe.request,
            status,
            http_status=code,
            error=(exc.response_text or "")[:200] or None,
        )
    except Exception as exc:  # noqa: BLE001 – Prüfung soll weiterlaufen
        return ProbeResult(probe.name, probe.request, "Fehler", error=str(exc)[:200])

    records = find_records(payload, *probe.keys)
    fields: set[str] = set()
    for r in records:
        fields.update(r.keys())
    dated = sorted((d for d in (_date_of(r) for r in records) if d), reverse=True)
    latest = next((r for r in records if _date_of(r) == dated[0]), None) if dated else None
    example = latest or (records[0] if records else None)
    return ProbeResult(
        probe.name,
        probe.request,
        "ok" if records else "leer",
        http_status=200,
        records=len(records),
        fields=sorted(fields),
        example=_short(example, probe.show) if example else None,
        latest=dated[0] if dated else None,
        payload=payload,
    )


# --- Import ------------------------------------------------------------------------


def _chunks(start: date, end: date, days: int) -> Iterator[tuple[date, date]]:
    while start <= end:
        stop = min(end, start + timedelta(days=days - 1))
        yield start, stop
        start = stop + timedelta(days=1)


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value)


def parse_weights(payload: Any) -> dict[date, dict]:
    """Je Tag die letzte Wägung: Gewicht in kg (API liefert Gramm), ggf. Körperfett in %."""
    seen: set = set()
    latest: dict[date, tuple[float, dict]] = {}
    for r in find_records(payload, "weight"):
        key = r.get("samplePk") or (r.get("calendarDate"), r.get("timestampGMT"), r.get("weight"))
        if key in seen:
            continue
        seen.add(key)
        when = _date_of(r)
        if not when:
            continue
        day = date.fromisoformat(when)
        grams = _num(r["weight"])
        kg = grams / 1000 if grams > 500 else grams
        if not 30 <= kg <= 250:
            continue
        values = {"weight_kg": round(kg, 1)}
        fat = _num(r.get("bodyFat"))
        if fat and 3 <= fat <= 60:
            values["body_fat_pct"] = round(fat, 1)
        stamp = _num(r.get("timestampGMT")) or _num(r.get("date")) or 0
        if day not in latest or stamp >= latest[day][0]:
            latest[day] = (stamp, values)
    return {d: v for d, (_, v) in latest.items()}


def parse_resting_hr(payload: Any) -> dict[date, int]:
    out: dict[date, int] = {}
    items = payload.get("data") if isinstance(payload, dict) else payload
    for item in items or []:
        if not isinstance(item, dict):
            continue
        hr = _num((item.get("heartRate") or {}).get("restingValue"))
        when = item.get("calendarDate")
        if hr and 25 <= hr <= 120 and isinstance(when, str):
            out[date.fromisoformat(when[:10])] = int(hr)
    return out


def fetch_health(client, start: date, end: date, retry=lambda call: call()) -> tuple[dict, dict]:
    """Gewicht und Ruhepuls im Zeitraum, abschnittsweise abgerufen."""
    weights: dict[date, dict] = {}
    for a, b in _chunks(start, end, WEIGHT_CHUNK_DAYS):
        weights.update(parse_weights(retry(partial(client.get_weight_measurements, a, b))))
        time.sleep(PAUSE_S)
    rhr: dict[date, int] = {}
    for a, b in _chunks(start, end, SUMMARY_CHUNK_DAYS):
        rhr.update(parse_resting_hr(retry(partial(client.get_daily_summaries, a, b))))
        time.sleep(PAUSE_S)
    return weights, rhr


@dataclass
class HealthStats:
    weight: int = 0
    rest_hr: int = 0
    kept_manual: int = 0

    def summary(self) -> str:
        parts = [f"{self.weight} Gewichtswerte", f"{self.rest_hr} Ruhepulswerte"]
        if self.kept_manual:
            parts.append(f"{self.kept_manual} eigene Einträge beibehalten")
        return ", ".join(parts) + " aktualisiert"


def apply_health(db: Session, weights: dict[date, dict], rest_hr: dict[date, int]) -> HealthStats:
    """Schreibt Garmin-Werte in die Messwerte. Ein Feld wird nur gesetzt, wenn es leer
    ist oder schon aus Garmin stammt – eigene Einträge bleiben unangetastet."""
    stats = HealthStats()
    per_day: dict[date, dict] = {d: dict(v) for d, v in weights.items()}
    for d, hr in rest_hr.items():
        per_day.setdefault(d, {})["rest_hr_bpm"] = hr
    if not per_day:
        return stats
    existing = {
        m.day: m
        for m in db.scalars(
            select(BodyMeasurement).where(
                BodyMeasurement.day >= min(per_day), BodyMeasurement.day <= max(per_day)
            )
        )
    }
    for day, values in sorted(per_day.items()):
        m = existing.get(day)
        if m is None:
            m = BodyMeasurement(day=day)
            db.add(m)
        from_garmin = set(filter(None, (m.garmin_fields or "").split(",")))
        blocked = set(filter(None, (m.blocked_fields or "").split(",")))
        for name, value in values.items():
            if name in blocked:
                stats.kept_manual += 1
                continue
            current = getattr(m, name)
            if current is not None and name not in from_garmin:
                stats.kept_manual += 1
                continue
            from_garmin.add(name)
            if current != value:
                setattr(m, name, value)
                if name == "weight_kg":
                    stats.weight += 1
                elif name == "rest_hr_bpm":
                    stats.rest_hr += 1
        m.garmin_fields = ",".join(sorted(from_garmin)) or None
    db.flush()
    return stats
