from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from trainingsplan.planning.planner import (
    Phase,
    PlanEvent,
    PlanInjury,
    build_plan,
    default_return_weeks,
    return_factor,
)
from trainingsplan.storage.db import init_db
from trainingsplan.web.app import app

TODAY = date(2026, 12, 7)  # Montag
AVAIL = {0: 0.0, 1: 1.5, 2: 1.0, 3: 1.5, 4: 0.0, 5: 6.0, 6: 3.5}
MAIN = PlanEvent(1, "Three Peaks", date(2027, 7, 3), days=9, main=True, distance_km=2500)


def injury(start=date(2026, 12, 5), end=date(2027, 1, 15), allowed="rest", weeks=None):
    return PlanInjury(1, "Schlüsselbein", start, end, allowed, weeks, ctl_before=60)


def plan(injuries, events=(MAIN,), ctl=55.0):
    return build_plan(TODAY, ctl, ctl, 260, list(events), AVAIL, injuries=injuries)


def test_default_return_weeks_follow_pause_length():
    assert default_return_weeks(3) == 1
    assert default_return_weeks(14) == 2
    assert default_return_weeks(42) == 6
    assert default_return_weeks(120) == 6


def test_return_factor_rises_from_40_to_90_percent():
    assert return_factor(1, 6) == pytest.approx(0.4)
    assert return_factor(6, 6) == pytest.approx(0.9)
    assert return_factor(1, 1) == pytest.approx(0.6)


def test_return_weeks_are_calendar_weeks():
    inj = injury()  # Pause endet Freitag, 15.01.
    assert inj.return_start == date(2027, 1, 16)
    assert inj.return_anchor == date(2027, 1, 18)
    assert inj.return_step(date(2027, 1, 16)) == 1
    assert inj.return_step(date(2027, 1, 24)) == 1
    assert inj.return_step(date(2027, 1, 25)) == 2
    assert inj.return_end == date(2027, 2, 28)
    early = injury(end=date(2027, 1, 12))  # endet Dienstag → Mittwoch zählt zur Woche 1
    assert early.return_anchor == date(2027, 1, 11)


def test_no_training_during_complete_pause():
    p = plan([injury()])
    during = [w for w in p.workouts if w.day <= date(2027, 1, 15)]
    assert during and all(w.kind == "injury" and w.tss == 0 for w in during)
    assert p.weeks[0].phase == Phase.INJURY


def test_mobility_and_easy_bike_options():
    mob = plan([injury(allowed="mobility")])
    kinds = {w.kind for w in mob.workouts if w.day <= date(2027, 1, 15)}
    assert kinds == {"injury", "core"}
    bike = plan([injury(allowed="bike")])
    easy = [w for w in bike.workouts if w.day <= date(2027, 1, 15) and w.kind != "injury"]
    assert easy and all(w.kind == "recovery" and w.hours <= 0.75 for w in easy)


def test_return_phase_ramps_up_without_running_or_intensity_at_first():
    p = plan([injury()])
    weeks = [w for w in p.weeks if w.phase == Phase.RETURN]
    assert len(weeks) == 6
    assert [w.return_step for w in weeks] == [1, 2, 3, 4, 5, 6]
    targets = [w.target_tss for w in weeks]
    assert targets == sorted(targets)
    assert targets[0] == pytest.approx(0.4 * 7 * 60)
    ret = [w for w in p.workouts if date(2027, 1, 18) <= w.day <= date(2027, 2, 28)]
    assert not any(w.kind == "run" for w in ret)
    first_half = [w for w in ret if w.day < date(2027, 2, 15)]
    assert not any(w.kind in ("tempo", "sweetspot", "threshold", "vo2", "long") for w in first_half)
    assert all(w.hours <= 1.0 for w in ret if w.day < date(2027, 1, 25))
    assert any(w.kind == "tempo" for w in ret if w.day >= date(2027, 2, 15))
    assert all("Wiedereinstieg" in w.description for w in ret if w.kind == "endurance")


def test_normal_periodisation_resumes_after_return():
    p = plan([injury()])
    after = [w for w in p.weeks if w.start >= date(2027, 3, 1)]
    assert after[0].phase in (Phase.BASE, Phase.BUILD)


def test_event_in_pause_is_reported_and_replaced():
    brevet = PlanEvent(2, "Brevet 200", date(2027, 1, 9), days=1, main=False, distance_km=200)
    p = plan([injury()], events=(MAIN, brevet))
    assert any("Brevet 200" in w and "Verletzungspause" in w for w in p.warnings)
    assert not any(w.kind == "event" and w.day == brevet.start for w in p.workouts)


def test_fitness_drops_during_pause():
    p = plan([injury()])
    ctl = {x["day"]: x["ctl"] for x in p.projection}
    assert ctl["2027-01-15"] < 0.5 * 55


@pytest.fixture
def client():
    init_db()
    with TestClient(app) as c:
        yield c


def test_injury_api_roundtrip(client):
    start = date.today()
    body = {
        "title": "Schlüsselbeinbruch",
        "start_date": start.isoformat(),
        "end_date": (start + timedelta(days=41)).isoformat(),
        "allowed": "mobility",
    }
    r = client.post("/api/injuries", json=body)
    assert r.status_code == 201
    data = r.json()
    assert data["pause_days"] == 42 and data["return_weeks_effective"] == 6
    iid = data["id"]
    # Überschneidung wird abgelehnt
    assert client.post("/api/injuries", json=body).status_code == 409
    # Ende vor Beginn
    bad = {**body, "end_date": (start - timedelta(days=1)).isoformat()}
    assert client.post("/api/injuries", json=bad).status_code == 422
    # Pause verkürzen
    r = client.put(
        f"/api/injuries/{iid}", json={**body, "end_date": start.isoformat(), "return_weeks": 2}
    )
    assert r.json()["return_weeks_effective"] == 2
    assert client.get("/api/injuries").json()["injuries"][0]["id"] == iid
    assert client.delete(f"/api/injuries/{iid}").status_code == 204
    assert client.get("/api/injuries").json()["injuries"] == []
