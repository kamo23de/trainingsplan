import math
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from trainingsplan.planning.event_advice import brevet_limit, build_advice
from trainingsplan.planning.gpx import GPXError, analyze
from trainingsplan.planning.planner import PlanEvent, build_plan
from trainingsplan.web.app import app

AVAIL = {0: 1.0, 1: 1.5, 2: 1.0, 3: 1.5, 4: 1.0, 5: 4.0, 6: 3.5}


def make_gpx(km=60.0, climb_at=20.0, climb_len=5.0, climb_gain=300.0, ele=True, ns=True) -> bytes:
    """Gerader Track nach Norden mit einem Anstieg (und gleich langer Abfahrt)."""
    pts = []
    step = 50
    for i in range(int(km * 1000 / step) + 1):
        d = i * step / 1000
        if climb_at <= d < climb_at + climb_len:
            h = (d - climb_at) / climb_len * climb_gain
        elif climb_at + climb_len <= d < climb_at + 2 * climb_len:
            h = climb_gain - (d - climb_at - climb_len) / climb_len * climb_gain
        else:
            h = 0.0
        h += 1.5 * math.sin(i)  # Messrauschen
        lat = 52.0 + d / 111.195
        e = f"<ele>{100 + h:.1f}</ele>" if ele else ""
        pts.append(f'<trkpt lat="{lat:.6f}" lon="8.000000">{e}</trkpt>')
    xmlns = ' xmlns="http://www.topografix.com/GPX/1/1"' if ns else ""
    body = "".join(pts)
    return f'<?xml version="1.0"?><gpx{xmlns}><trk><trkseg>{body}</trkseg></trk></gpx>'.encode()


def test_analyze_distance_elevation_and_climb():
    st = analyze(make_gpx())
    assert st["distance_km"] == pytest.approx(60, abs=0.3)
    assert st["elevation_m"] == pytest.approx(300, abs=25)  # Rauschen wird nicht gezählt
    assert len(st["climbs"]) == 1
    c = st["climbs"][0]
    assert c["start_km"] == pytest.approx(20, abs=0.5) and c["avg_grade"] == pytest.approx(
        6, abs=0.6
    )
    assert st["max_grade"] == pytest.approx(6, abs=1)
    assert st["profile"] and len(st["segments"]) > 500


def test_analyze_without_elevation_and_namespace():
    st = analyze(make_gpx(ele=False, ns=False))
    assert st["distance_km"] > 59 and st["has_elevation"] is False


def test_analyze_rejects_invalid():
    with pytest.raises(GPXError):
        analyze(b"<gpx><trk></trk></gpx>")
    with pytest.raises(GPXError):
        analyze(b"kein xml")


def test_brevet_limits():
    assert brevet_limit("BRM 200 (Westfalen)", 205) == (200, 13.5)
    assert brevet_limit("Paris - Brest - Paris", 1220) == (1200, 90.0)
    assert brevet_limit("Sonntagsrunde", 200) is None


def _advice(goal, **kw):
    args = dict(
        title="BRM 200",
        start=date(2027, 3, 13),
        days=1,
        distance_km=200,
        elevation_m=1500,
        goal=goal,
        target_hours=None,
        gpx=None,
        ftp=230,
        weight_kg=77,
        ctl_at_event=55,
        today=date(2027, 1, 1),
    )
    args.update(kw)
    return build_advice(**args)


def test_advice_goal_changes_pace_and_time():
    finish, race = _advice("finish"), _advice("race")
    assert finish["pacing"]["target_if"] < race["pacing"]["target_if"]
    assert finish["time"]["total_h"] > race["time"]["total_h"]
    assert race["fuel"]["carbs_g_h"] > finish["fuel"]["carbs_g_h"]
    assert finish["limit"]["ok"]
    assert 15 < finish["time"]["avg_kmh_moving"] < 32


def test_advice_target_time_and_fitness():
    a = _advice("steady", target_hours=6)
    assert a["target"]["ok"] is False and "langsamer" in a["target"]["text"]
    assert a["fitness"]["ctl_target"] > 0 and a["fitness"]["status"] in ("good", "warn", "bad")


def test_advice_uses_gpx_and_reports_missing():
    st = analyze(make_gpx(km=100, climb_gain=600, climb_len=5))
    a = _advice("steady", gpx=st, distance_km=None, elevation_m=None)
    assert a["route"]["source"] == "GPX-Track" and a["climbs"]
    assert any("Übersetzung" in n for n in a["notes"])  # 12 % Steigung
    m = _advice("steady", ftp=None, weight_kg=None)
    assert "pacing" not in m and any("FTP" in x for x in m["missing"])


def test_planner_goal_for_side_events():
    today = date(2027, 1, 4)
    main = PlanEvent(1, "PBP", date(2027, 8, 23), days=4, main=True, distance_km=1220)
    day = date(2027, 2, 13)  # Samstag
    train = PlanEvent(2, "RTF", day, 1, False, 150, goal="training")
    plan = build_plan(today, 50, 50, 230, [main, train], AVAIL)
    before = [w for w in plan.workouts if w.day == day - timedelta(days=1)]
    assert all(w.kind != "openers" for w in before)
    amb = PlanEvent(2, "Zeitfahren", day, 1, False, 150, goal="ambitious")
    plan = build_plan(today, 50, 50, 230, [main, amb], AVAIL)
    two = [w for w in plan.workouts if w.day == day - timedelta(days=2)]
    assert two and all(w.kind in ("recovery", "rest") for w in two)
    hard = amb.estimated_tss_per_day()
    easy = PlanEvent(2, "x", day, 1, False, 150, goal="finish").estimated_tss_per_day()
    assert hard > easy


def test_event_gpx_api_roundtrip():
    with TestClient(app) as c:
        ev = c.post(
            "/api/events",
            json={
                "title": "BRM 200",
                "start_date": str(date.today() + timedelta(days=60)),
                "priority": "B",
                "goal": "ambitious",
                "target_hours": 9,
            },
        ).json()
        assert ev["goal"] == "ambitious" and ev["goal_label"] == "Ambitioniert"
        r = c.post(
            f"/api/events/{ev['id']}/gpx",
            content=make_gpx(km=200, climb_gain=400),
            headers={"Content-Type": "application/gpx+xml", "X-Filename": "brm200.gpx"},
        )
        assert r.status_code == 200, r.text
        d = r.json()
        assert d["event"]["has_gpx"] and d["event"]["distance_km"] == pytest.approx(200, abs=1)
        assert d["event"]["distance_km"] == round(d["event"]["distance_km"], 1)
        assert float(d["event"]["elevation_m"]).is_integer()
        assert "segments" not in d["gpx"] and d["gpx"]["route"]
        assert d["advice"]["goal"]["key"] == "ambitious"  # ohne FTP noch ohne Zeitschätzung
        assert c.get(f"/api/events/{ev['id']}/gpx").content.startswith(b"<?xml")
        bad = c.post(
            f"/api/events/{ev['id']}/gpx",
            content=b"nope",
            headers={"Content-Type": "application/gpx+xml"},
        )
        assert bad.status_code == 422
        assert c.delete(f"/api/events/{ev['id']}/gpx").status_code == 204
        d = c.get(f"/api/events/{ev['id']}/details").json()
        assert d["gpx"] is None and d["advice"]["route"]["source"] == "Angaben zum Event"
        # KI-Kontext für das Event
        ctx = c.get("/api/ai/context", params={"scope": "event", "ref": ev["id"]}).json()["context"]
        assert ctx["gewaehltes_event"]["ziel"] == "Ambitioniert"


def test_gpx_values_fit_form_fields():
    """Übernommene Werte passen ins Formular: km mit 1 Nachkommastelle, hm ganzzahlig."""
    import re
    from pathlib import Path

    html = (Path(__file__).parents[1] / "src/trainingsplan/web/templates/planning.html").read_text()
    for name in ("distance_km", "elevation_m"):
        m = re.search(rf'name="{name}"[^>]*step="([^"]+)"', html)
        assert m and m.group(1) == "any"
