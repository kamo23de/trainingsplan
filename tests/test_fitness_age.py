from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from fitfactory import make_fit

from trainingsplan.analytics.fitness_age import (
    build_fitness,
    fitness_age,
    hunt_vo2max,
    pa_index,
    percentile,
    power_vo2max,
    reference_at,
)
from trainingsplan.ingest.fit import parse_fit
from trainingsplan.storage.db import get_sessionmaker, init_db
from trainingsplan.storage.models import Activity, AthleteProfile, BodyMeasurement
from trainingsplan.web.app import app

TODAY = date(2026, 12, 5)


def test_reference_matches_published_means_at_decade_midpoints():
    assert reference_at(25, "m") == (54.4, 8.4)
    assert reference_at(55, "f") == (34.4, 5.7)
    mean, _ = reference_at(50, "m")  # Mitte zwischen 45 (47,2) und 55 (42,6)
    assert mean == pytest.approx(44.9)


def test_fitness_age_inverts_reference():
    assert fitness_age(47.2, "m")["years"] == 45
    assert fitness_age(44.9, "m")["years"] == pytest.approx(50)
    assert fitness_age(38.4, "f")["years"] == 45


def test_fitness_age_is_clamped_with_flags():
    young = fitness_age(70, "m")
    assert young["years"] == 20 and young["below_min"]
    old = fitness_age(15, "m")
    assert old["years"] == 90 and old["above_max"]


def test_percentile():
    assert percentile(47.2, 45, "m") == 50
    assert percentile(47.2 + 7.7, 45, "m") == 84  # +1 SD


def test_hunt_formula_men_and_women():
    # Nes et al. 2011, nachgerechnet
    assert hunt_vo2max("m", 50, 90, 60, 5) == pytest.approx(
        100.27 - 14.8 - 33.21 - 9.3 + 1.13, abs=0.05
    )
    assert hunt_vo2max("f", 50, 80, 60, 0) == pytest.approx(74.736 - 12.35 - 20.72 - 6.84, abs=0.05)


def test_power_vo2max():
    assert power_vo2max(320, 80) == pytest.approx(10.8 * 4 + 7)


def _act(minutes: float, intensity: float | None = 0.7, ebike: bool = False) -> Activity:
    return Activity(moving_time_s=minutes * 60, intensity_factor=intensity, is_ebike=ebike)


def test_pa_index_from_activities():
    # 12 Wochen, 3 Einheiten pro Woche à 90 min, davon eine hart
    acts = [_act(90, 0.95 if i % 3 == 0 else 0.7) for i in range(36)]
    pa = pa_index(acts)
    assert (pa.frequency, pa.intensity, pa.duration) == (2.5, 3, 1.0)
    assert pa.value == 7.5


def test_pa_index_ignores_ebike_and_short_sessions():
    acts = [_act(30, None, ebike=True) for _ in range(60)] + [_act(5) for _ in range(30)]
    pa = pa_index(acts)
    assert pa.value == 0 and pa.frequency == 0


def test_pa_index_maximum():
    acts = [_act(75, 0.92) for _ in range(12 * 6)]
    assert pa_index(acts).value == 15


def test_parse_fit_reads_best_5min_and_weight():
    start = datetime(2025, 6, 1, 7, tzinfo=UTC)
    records = [
        {"timestamp": start + timedelta(seconds=i), "power": 320 if 600 <= i < 900 else 180}
        for i in range(1800)
    ]
    parsed = parse_fit(make_fit(start=start, records=records))
    assert parsed.best_5min_w == 320


def _seed(db, *, with_measure=True):
    db.add(AthleteProfile(id=1, birth_date=date(1972, 6, 1), sex="m", height_cm=180))
    for i in range(30):
        day = TODAY - timedelta(days=i * 3)
        db.add(
            Activity(
                source="t",
                source_id=str(i),
                start_time=datetime(day.year, day.month, day.day, 8, tzinfo=UTC),
                sport="cycling",
                moving_time_s=5400,
                intensity_factor=0.75,
                best_5min_w=300 + (20 if i == 4 else 0),
                file_weight_kg=82,
                content_hash=f"h{i}",
            )
        )
    if with_measure:
        db.add(
            BodyMeasurement(
                day=TODAY - timedelta(days=2),
                weight_kg=80,
                waist_cm=88,
                rest_hr_bpm=50,
                systolic_mmhg=118,
                diastolic_mmhg=68,
            )
        )
    db.commit()


def test_build_fitness_with_both_estimates():
    init_db()
    with get_sessionmaker()() as db:
        _seed(db)
        d = build_fitness(db, TODAY)
    assert d["missing_profile"] == []
    p = d["power"]
    assert p["best_5min_w"] == 320
    assert p["weight_kg"] == 80 and p["weight_source"] == "Messung"
    assert p["vo2max"] == pytest.approx(10.8 * 4 + 7)
    assert d["hunt"]["vo2max"] is not None and d["hunt"]["missing"] == []
    assert d["blood_pressure"]["category"] == "nicht erhöht"
    assert d["history"][-1]["date"] == TODAY.isoformat()
    assert d["bmi"] == pytest.approx(24.7)


def test_build_fitness_falls_back_to_garmin_weight_and_reports_missing():
    init_db()
    with get_sessionmaker()() as db:
        _seed(db, with_measure=False)
        d = build_fitness(db, TODAY)
    assert d["power"]["weight_source"] == "Garmin-Profil"
    assert set(d["hunt"]["missing"]) == {"Taillenumfang", "Ruhepuls"}
    assert "vo2max" not in d["hunt"]


def test_build_fitness_without_profile():
    init_db()
    with get_sessionmaker()() as db:
        d = build_fitness(db, TODAY)
    assert d["missing_profile"] == ["Geburtsdatum", "Geschlecht"]
    assert "power" not in d


def test_api_profile_and_measurements():
    with TestClient(app) as client:
        assert client.get("/fitness").status_code == 200
        r = client.put(
            "/api/profile", json={"birth_date": "1972-06-01", "sex": "m", "height_cm": 180}
        )
        assert r.status_code == 200
        day = (date.today() - timedelta(days=1)).isoformat()
        r = client.post("/api/measurements", json={"day": day, "weight_kg": 80.5})
        assert r.status_code == 201
        mid = r.json()["id"]
        # Zweiter Eintrag am selben Tag ergänzt
        r = client.post(
            "/api/measurements", json={"day": day, "systolic_mmhg": 125, "diastolic_mmhg": 80}
        )
        assert r.json()["id"] == mid and r.json()["weight_kg"] == 80.5
        data = client.get("/api/fitness").json()
        assert data["profile"]["sex"] == "m"
        assert len(data["measurements"]) == 1
        assert client.delete(f"/api/measurements/{mid}").status_code == 204
        assert client.get("/api/fitness").json()["measurements"] == []


@pytest.mark.parametrize(
    "body",
    [
        {"systolic_mmhg": 120},  # nur ein Blutdruckwert
        {"systolic_mmhg": 80, "diastolic_mmhg": 90},  # oben kleiner als unten
        {},  # nichts eingetragen
        {"weight_kg": 10},  # unplausibel
    ],
)
def test_api_rejects_invalid_measurements(body):
    with TestClient(app) as client:
        r = client.post("/api/measurements", json={"day": date.today().isoformat(), **body})
    assert r.status_code == 422


def test_navigation_contains_fitness_page():
    with TestClient(app) as client:
        assert 'href="/fitness"' in client.get("/").text
