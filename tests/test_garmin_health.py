from datetime import date

from garmin_personal_api import HttpError
from typer.testing import CliRunner

from trainingsplan.sources.garmin_health import find_records, probes, run_probe

START, END = date(2026, 11, 11), date(2026, 12, 10)


class FakeClient:
    def __init__(self, bp_status=200):
        self.bp_status = bp_status

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def get(self, path, params=None):
        if "bloodpressure/range" in path:
            if self.bp_status != 200:
                raise HttpError(
                    status_code=self.bp_status, method="GET", url=path, response_text="Forbidden"
                )
            return {
                "measurementSummaries": [
                    {
                        "summaryDate": "2026-12-08",
                        "measurements": [
                            {
                                "systolic": 124,
                                "diastolic": 79,
                                "pulse": 52,
                                "measurementTimestampLocal": "2026-12-08T07:10:00.0",
                            }
                        ],
                    },
                    {
                        "summaryDate": "2026-12-01",
                        "measurements": [
                            {
                                "systolic": 128,
                                "diastolic": 81,
                                "measurementTimestampLocal": "2026-12-01T07:05:00.0",
                            }
                        ],
                    },
                ]
            }
        if "bloodpressure" in path:
            raise HttpError(status_code=404, method="GET", url=path, response_text="")
        return {}

    def get_weight_measurements(self, start, end):
        return {
            "dailyWeightSummaries": [
                {
                    "summaryDate": "2026-12-09",
                    "latestWeight": {"weight": 78400.0, "calendarDate": "2026-12-09"},
                }
            ]
        }

    def get_daily_summaries(self, start, end):
        return {"data": [{"calendarDate": "2026-12-09", "restingHeartRate": 48}]}


def _results(client):
    return {p.name: run_probe(client, p) for p in probes(START, END)}


def test_find_records_in_nested_payload():
    payload = {"a": [{"x": {"systolic": 120, "diastolic": 80}}, {"systolic": "kein Wert"}]}
    assert find_records(payload, "systolic", "diastolic") == [{"systolic": 120, "diastolic": 80}]


def test_probe_reports_blood_pressure_with_latest_value():
    res = _results(FakeClient())
    bp = res["Blutdruck (Zeitraum)"]
    assert bp.status == "ok" and bp.records == 2
    assert bp.latest == "2026-12-08"
    assert bp.example == {"datum": "2026-12-08", "systolic": 124, "diastolic": 79, "pulse": 52}
    assert res["Blutdruck (Tagesansicht)"].status == "nicht gefunden"
    assert res["Gewicht"].status == "ok"
    assert res["Ruhepuls (Tageszusammenfassung)"].example["restingHeartRate"] == 48


def test_probe_handles_forbidden_and_empty():
    res = _results(FakeClient(bp_status=403))
    assert res["Blutdruck (Zeitraum)"].status == "nicht freigegeben"
    assert res["Blutdruck (Zeitraum)"].http_status == 403
    assert res["Blutdruck (Statistik)"].status == "nicht gefunden"


def test_cli_health_check(monkeypatch, tmp_path):
    from trainingsplan import cli
    from trainingsplan.sources import garmin_api

    monkeypatch.setattr(garmin_api, "open_client", lambda: FakeClient())
    result = CliRunner().invoke(cli.app, ["garmin-health-check", "--save"])
    assert result.exit_code == 0, result.output
    assert "✓ Blutdruck (Zeitraum): ok" in result.output
    assert "Blutdruck ist über die API abrufbar" in result.output
    assert "Rohantworten gespeichert" in result.output


# --- Import -----------------------------------------------------------------------

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import select  # noqa: E402

from trainingsplan.sources.garmin_health import (  # noqa: E402
    apply_health,
    fetch_health,
    parse_resting_hr,
    parse_weights,
)
from trainingsplan.storage.db import get_sessionmaker, init_db  # noqa: E402
from trainingsplan.storage.models import BodyMeasurement  # noqa: E402

WEIGHT_PAYLOAD = {
    "dailyWeightSummaries": [
        {
            "summaryDate": "2026-11-29",
            "latestWeight": {
                "samplePk": 2,
                "calendarDate": "2026-11-29",
                "weight": 76230.0,
                "bodyFat": 25.3,
                "timestampGMT": 1764400000000,
            },
            "allWeightMetrics": [
                {
                    "samplePk": 1,
                    "calendarDate": "2026-11-29",
                    "weight": 76900.0,
                    "timestampGMT": 1764390000000,
                },
                {
                    "samplePk": 2,
                    "calendarDate": "2026-11-29",
                    "weight": 76230.0,
                    "bodyFat": 25.3,
                    "timestampGMT": 1764400000000,
                },
            ],
        },
        {
            "summaryDate": "2026-11-27",
            "latestWeight": {"samplePk": 3, "calendarDate": "2026-11-27", "weight": 76600.0},
        },
    ]
}
SUMMARY_PAYLOAD = {
    "data": [
        {
            "calendarDate": "2026-12-08",
            "heartRate": {"minValue": 44, "maxValue": 150, "restingValue": 47},
        },
        {"calendarDate": "2026-12-09", "heartRate": {"restingValue": None}},
        {"calendarDate": "2026-12-10", "heartRate": {"restingValue": 49}},
    ]
}


def test_parse_weights_takes_last_weighing_in_kg():
    w = parse_weights(WEIGHT_PAYLOAD)
    assert w[date(2026, 11, 29)] == {"weight_kg": 76.2, "body_fat_pct": 25.3}
    assert w[date(2026, 11, 27)] == {"weight_kg": 76.6}


def test_parse_resting_hr_skips_missing_days():
    assert parse_resting_hr(SUMMARY_PAYLOAD) == {date(2026, 12, 8): 47, date(2026, 12, 10): 49}


def test_fetch_health_in_chunks(monkeypatch):
    import trainingsplan.sources.garmin_health as gh

    monkeypatch.setattr(gh, "PAUSE_S", 0)
    calls = []

    class C:
        def get_weight_measurements(self, a, b):
            calls.append(("w", a, b))
            return WEIGHT_PAYLOAD

        def get_daily_summaries(self, a, b):
            calls.append(("s", a, b))
            return SUMMARY_PAYLOAD

    weights, rhr = fetch_health(C(), date(2026, 9, 1), date(2026, 12, 10))
    assert len([c for c in calls if c[0] == "w"]) == 2  # 101 Tage in 90er-Abschnitten
    assert len([c for c in calls if c[0] == "s"]) == 4  # 28er-Abschnitte
    assert calls[-1][2] == date(2026, 12, 10)
    assert weights and rhr


def test_apply_health_respects_manual_entries():
    init_db()
    with get_sessionmaker()() as db:
        db.add(BodyMeasurement(day=date(2026, 11, 29), weight_kg=77.0, waist_cm=88))
        db.commit()
        stats = apply_health(db, parse_weights(WEIGHT_PAYLOAD), parse_resting_hr(SUMMARY_PAYLOAD))
        db.commit()
        rows = {m.day: m for m in db.scalars(select(BodyMeasurement))}
        manual = rows[date(2026, 11, 29)]
        assert manual.weight_kg == 77.0  # eigener Wert bleibt
        assert manual.body_fat_pct == 25.3 and manual.waist_cm == 88
        assert rows[date(2026, 12, 8)].rest_hr_bpm == 47
        assert rows[date(2026, 11, 27)].garmin_fields == "weight_kg"
        assert stats.weight == 1 and stats.rest_hr == 2 and stats.kept_manual == 1

        # Zweiter Lauf mit geänderten Werten aktualisiert nur Garmin-Felder
        again = apply_health(db, {date(2026, 11, 27): {"weight_kg": 76.4}}, {date(2026, 12, 8): 46})
        db.commit()
        assert rows[date(2026, 11, 27)].weight_kg == 76.4
        assert rows[date(2026, 12, 8)].rest_hr_bpm == 46
        assert again.weight == 1 and again.rest_hr == 1


def test_manual_correction_stops_garmin_updates():
    init_db()
    with get_sessionmaker()() as db:
        apply_health(db, {}, {date(2026, 12, 8): 47})
        db.commit()
    with TestClient(__import__("trainingsplan.web.app", fromlist=["app"]).app) as client:
        r = client.post("/api/measurements", json={"day": "2026-12-08", "rest_hr_bpm": 50})
        assert r.json()["garmin_fields"] == []
    with get_sessionmaker()() as db:
        apply_health(db, {}, {date(2026, 12, 8): 45})
        db.commit()
        m = db.scalar(select(BodyMeasurement))
        assert m.rest_hr_bpm == 50


def test_edit_measurement_corrects_and_clears_garmin_values():
    init_db()
    with get_sessionmaker()() as db:
        apply_health(
            db,
            {date(2026, 12, 8): {"weight_kg": 76.2, "body_fat_pct": 25.3}},
            {date(2026, 12, 8): 47},
        )
        db.commit()
        mid = db.scalar(select(BodyMeasurement.id))
    app = __import__("trainingsplan.web.app", fromlist=["app"]).app
    with TestClient(app) as client:
        # Gewicht korrigieren, Körperfett leeren, Ruhepuls lassen, Blutdruck ergänzen
        r = client.put(
            f"/api/measurements/{mid}",
            json={
                "day": "2026-12-08",
                "weight_kg": 75.9,
                "body_fat_pct": None,
                "rest_hr_bpm": 47,
                "systolic_mmhg": 122,
                "diastolic_mmhg": 78,
            },
        )
        assert r.status_code == 200, r.text
        d = r.json()
        assert d["weight_kg"] == 75.9 and d["body_fat_pct"] is None
        assert d["garmin_fields"] == ["rest_hr_bpm"]
        assert d["blocked_fields"] == ["body_fat_pct"]
    with get_sessionmaker()() as db:
        stats = apply_health(
            db,
            {date(2026, 12, 8): {"weight_kg": 76.2, "body_fat_pct": 25.3}},
            {date(2026, 12, 8): 46},
        )
        db.commit()
        m = db.get(BodyMeasurement, mid)
        assert m.weight_kg == 75.9  # eigene Korrektur bleibt
        assert m.body_fat_pct is None  # bewusst geleert, nicht wieder gefüllt
        assert m.rest_hr_bpm == 46  # weiterhin aus Garmin
        assert m.systolic_mmhg == 122
        assert stats.kept_manual == 2
    with TestClient(app) as client:
        # Körperfett später selbst eintragen hebt die Sperre auf
        r = client.post("/api/measurements", json={"day": "2026-12-08", "body_fat_pct": 24.8})
        assert r.json()["blocked_fields"] == [] and r.json()["body_fat_pct"] == 24.8


def test_edit_measurement_to_existing_day_conflicts():
    app = __import__("trainingsplan.web.app", fromlist=["app"]).app
    with TestClient(app) as client:
        a = client.post("/api/measurements", json={"day": "2026-12-01", "weight_kg": 77}).json()
        client.post("/api/measurements", json={"day": "2026-12-02", "weight_kg": 77})
        r = client.put(f"/api/measurements/{a['id']}", json={"day": "2026-12-02", "weight_kg": 77})
        assert r.status_code == 409
