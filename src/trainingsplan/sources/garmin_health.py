"""Gesundheitsdaten aus Garmin Connect – Prüfung, was die Personal API liefert.

Blutdruck hat im offiziellen Python-Client keine eigene Funktion. Garmin Connect
legt ihn im ``bloodpressure-service`` ab; ob die Personal API diesen Dienst nach
außen freigibt, ist nicht dokumentiert. ``probe`` fragt daher mehrere mögliche
Adressen ab und meldet, was zurückkommt – nur lesend, ohne etwas zu speichern
(außer auf Wunsch die Rohantworten für die weitere Entwicklung).
"""

from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from garmin_personal_api import HttpError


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
