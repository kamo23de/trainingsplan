import json
from datetime import UTC, date, datetime, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from trainingsplan.ai import assistant
from trainingsplan.ai.client import AIConfig, AIError, chat
from trainingsplan.ai.context import build_context
from trainingsplan.planning.planner import PlanAdjustment, PlanEvent, build_plan
from trainingsplan.storage.db import get_sessionmaker, init_db
from trainingsplan.storage.models import Activity, Event, EventPriority, PlannedWorkout
from trainingsplan.web.app import app

AVAIL = {0: 0.0, 1: 1.5, 2: 1.0, 3: 1.5, 4: 0.0, 5: 6.0, 6: 3.5}


# --- Client ---------------------------------------------------------------------------


def _transport(handler):
    return httpx.MockTransport(handler)


def test_anthropic_request_and_reply():
    seen = {}

    def handler(req: httpx.Request):
        seen["url"] = str(req.url)
        seen["headers"] = req.headers
        seen["body"] = json.loads(req.content)
        return httpx.Response(200, json={"content": [{"type": "text", "text": "Hallo"}]})

    cfg = AIConfig("anthropic", "https://api.anthropic.com", "claude-x", "sk-test")
    assert (
        chat(cfg, "sys", [{"role": "user", "content": "Hi"}], transport=_transport(handler))
        == "Hallo"
    )
    assert seen["url"] == "https://api.anthropic.com/v1/messages"
    assert seen["headers"]["x-api-key"] == "sk-test"
    assert seen["body"]["system"] == "sys" and seen["body"]["model"] == "claude-x"


def test_openai_request_and_reply():
    seen = {}

    def handler(req: httpx.Request):
        seen["url"] = str(req.url)
        seen["body"] = json.loads(req.content)
        seen["auth"] = req.headers.get("authorization")
        return httpx.Response(200, json={"choices": [{"message": {"content": "Servus"}}]})

    cfg = AIConfig("openai", "http://localhost:11434/v1", "llama3.1", None)
    assert cfg.ready  # lokales Modell ohne Schlüssel
    assert (
        chat(cfg, "sys", [{"role": "user", "content": "Hi"}], transport=_transport(handler))
        == "Servus"
    )
    assert seen["url"] == "http://localhost:11434/v1/chat/completions"
    assert seen["body"]["messages"][0] == {"role": "system", "content": "sys"}
    assert seen["auth"] is None


@pytest.mark.parametrize(
    ("status", "text"),
    [(401, "abgelehnt"), (404, "nicht gefunden"), (429, "Zu viele"), (500, "Fehler 500")],
)
def test_client_errors_are_readable(status, text):
    cfg = AIConfig("anthropic", "https://api.anthropic.com", "m", "k")
    t = _transport(lambda r: httpx.Response(status, json={"error": {"message": "x"}}))
    with pytest.raises(AIError, match=text):
        chat(cfg, "s", [{"role": "user", "content": "q"}], transport=t)


def test_not_configured():
    with pytest.raises(AIError, match="eingerichtet"):
        chat(AIConfig("anthropic", "https://api.anthropic.com", "m", None), "s", [])


# --- Vorschläge -----------------------------------------------------------------------


REPLY = """Du bist müde, daher würde ich entlasten.

```plan-changes
[{"day": "2027-01-12", "kind": "recovery", "hours": 1, "reason": "Erholung"},
 {"day": "2027-01-13", "kind": "rest", "hours": 2},
 {"day": "2027-01-14", "kind": "zumba", "hours": 1}]
```"""


def test_split_reply():
    text, changes, err = assistant.split_reply(REPLY)
    assert text == "Du bist müde, daher würde ich entlasten."
    assert len(changes) == 3 and err is None
    _, _, err = assistant.split_reply("x\n```plan-changes\n[kaputt\n```")
    assert err


def test_build_messages_prefixes_context():
    msgs = assistant.build_messages({"a": 1}, [{"role": "user", "content": "Frage"}])
    assert msgs[0]["content"].startswith("Kontext aus der App") and msgs[0]["content"].endswith(
        "Frage"
    )
    with pytest.raises(ValueError):
        assistant.build_messages({}, [{"role": "assistant", "content": "x"}])


def test_validate_proposals():
    init_db()
    with get_sessionmaker()() as db:
        db.add(
            Event(title="Brevet", start_date=date(2027, 1, 16), days=1, priority=EventPriority.SIDE)
        )
        db.commit()
        _, changes, _ = assistant.split_reply(REPLY)
        changes.append({"day": "2027-01-16", "kind": "endurance", "hours": 2})
        changes.append({"day": "2027-01-05", "kind": "endurance", "hours": 2})
        out = assistant.validate(db, changes, date(2027, 1, 11), [])
    assert out[0]["valid"] and out[0]["hours"] == 1.0
    assert out[1]["valid"] and out[1]["hours"] == 0  # Ruhetag ohne Dauer
    assert not out[2]["valid"] and "Unbekannte Art" in out[2]["problem"]
    assert "Event" in out[3]["problem"]
    assert "Planbeginn" in out[4]["problem"]


# --- Planer --------------------------------------------------------------------------


def test_planner_applies_adjustment_and_redistributes():
    today = date(2026, 12, 7)
    main = PlanEvent(1, "Three Peaks", date(2027, 7, 3), days=9, main=True, distance_km=2500)
    base = build_plan(today, 50, 50, 260, [main], AVAIL)
    day = date(2026, 12, 12)  # Samstag, normalerweise lange Ausfahrt
    adj = {day: PlanAdjustment(day, "recovery", 1.0, "Locker rollen", "Müde")}
    plan = build_plan(today, 50, 50, 260, [main], AVAIL, adjustments=adj)
    sat = [w for w in plan.workouts if w.day == day]
    assert len(sat) == 1 and sat[0].kind == "recovery" and sat[0].title == "Locker rollen"
    assert sat[0].adjusted == "Müde"
    other = {w.day: w.tss for w in base.workouts if w.day != day}
    new = {w.day: w.tss for w in plan.workouts if w.day != day}
    week = [d for d in new if d < date(2026, 12, 14)]
    assert sum(new[d] for d in week) >= sum(other[d] for d in week)  # Rest der Woche fängt auf


# --- Kontext und Schnittstellen ------------------------------------------------------


def _seed(db):
    now = datetime.now(UTC)
    for i in range(20):
        db.add(
            Activity(
                source="t",
                source_id=str(i),
                sport="cycling",
                start_time=now - timedelta(days=i * 2),
                moving_time_s=5400,
                distance_m=45000,
                tss=80,
                intensity_factor=0.72,
                content_hash=f"h{i}",
            )
        )
    db.add(
        Event(
            title="Three Peaks",
            start_date=date.today() + timedelta(days=180),
            days=9,
            priority=EventPriority.MAIN,
            distance_km=2500,
        )
    )
    db.commit()


@pytest.mark.parametrize("scope", ["planning", "history", "fitness"])
def test_context_builds(scope):
    init_db()
    with get_sessionmaker()() as db:
        _seed(db)
        ctx = build_context(db, scope)
    json.dumps(ctx, default=str)
    if scope == "planning":
        assert ctx["events"][0]["titel"] == "Three Peaks"
        assert ctx["einheiten"] and ctx["letzte_aktivitaeten"]


def test_settings_api(monkeypatch):
    from trainingsplan.web import ai_api

    store = {}
    monkeypatch.setattr(ai_api, "set_ai_api_key", lambda v: store.update(key=v))
    monkeypatch.setattr(ai_api, "get_ai_api_key", lambda: store.get("key"))
    monkeypatch.setattr("trainingsplan.ai.client.get_ai_api_key", lambda: store.get("key"))
    with TestClient(app) as c:
        assert c.get("/einstellungen").status_code == 200
        d = c.get("/api/ai/settings").json()
        assert d["provider"] == "anthropic" and not d["ready"]
        r = c.put(
            "/api/ai/settings",
            json={
                "provider": "anthropic",
                "url": "https://api.anthropic.com",
                "model": "claude-x",
                "api_key": "sk-abcdefgh1234",
            },
        )
        d = r.json()
        assert d["ready"] and d["key_hint"] == "…1234" and "sk-" not in json.dumps(d)


def test_chat_and_apply_overrides(monkeypatch):
    from trainingsplan.web import ai_api

    monkeypatch.setattr(
        ai_api, "load_config", lambda db: AIConfig("openai", "http://x/v1", "m", None)
    )
    init_db()
    with get_sessionmaker()() as db:
        _seed(db)
    with TestClient(app) as c:
        ctx = c.get("/api/ai/context", params={"scope": "planning"}).json()["context"]
        start = date.fromisoformat(ctx["planbeginn"])
        target = start + timedelta(days=(5 - start.weekday()) % 7 or 7)  # nächster Samstag
        change = {"day": str(target), "kind": "endurance", "hours": 2, "reason": "Zeit knapp"}
        reply = f"Vorschlag.\n```plan-changes\n{json.dumps([change])}\n```"
        monkeypatch.setattr(ai_api, "chat", lambda *a, **k: reply)
        d = c.post(
            "/api/ai/chat",
            json={"scope": "planning", "messages": [{"role": "user", "content": "Bitte anpassen"}]},
        ).json()
        assert d["reply"] == "Vorschlag." and d["proposals"][0]["valid"]
        p = d["proposals"][0]
        r = c.post(
            "/api/plan/overrides",
            json=[{"day": p["day"], "kind": p["kind"], "hours": p["hours"], "reason": p["reason"]}],
        )
        assert r.status_code == 201, r.text
        with get_sessionmaker()() as db:
            w = db.scalars(select(PlannedWorkout).where(PlannedWorkout.day == target)).all()
            assert (
                [x.kind for x in w] == ["endurance"]
                and w[0].hours == 2
                and w[0].adjust_note == "Zeit knapp"
            )
        # ungültig: Event-Tag bzw. Vergangenheit wird abgelehnt
        bad = c.post(
            "/api/plan/overrides", json=[{"day": "2020-01-01", "kind": "rest", "hours": 0}]
        )
        assert bad.status_code == 422
        assert c.delete(f"/api/plan/overrides/{target}").status_code == 204
        with get_sessionmaker()() as db:
            w = db.scalars(select(PlannedWorkout).where(PlannedWorkout.day == target)).all()
            assert all(x.adjust_note is None for x in w)


def test_chat_requires_configuration(monkeypatch):
    from trainingsplan.web import ai_api

    monkeypatch.setattr(
        ai_api, "load_config", lambda db: AIConfig("anthropic", "https://a", "m", None)
    )
    with TestClient(app) as c:
        r = c.post(
            "/api/ai/chat",
            json={"scope": "history", "messages": [{"role": "user", "content": "x"}]},
        )
    assert r.status_code == 409


# --- Modellliste -----------------------------------------------------------------------

from trainingsplan.ai.client import list_models  # noqa: E402


def test_list_models_anthropic_paginates():
    calls = []

    def handler(req: httpx.Request):
        calls.append(str(req.url))
        assert req.headers["x-api-key"] == "k"
        if "after_id" not in str(req.url):
            return httpx.Response(
                200,
                json={
                    "data": [{"id": "claude-a", "display_name": "Claude A"}],
                    "has_more": True,
                    "last_id": "claude-a",
                },
            )
        return httpx.Response(
            200, json={"data": [{"id": "claude-b", "display_name": "Claude B"}], "has_more": False}
        )

    models = list_models(
        "anthropic", "https://api.anthropic.com", "k", transport=_transport(handler)
    )
    assert [m["id"] for m in models] == ["claude-a", "claude-b"]
    assert models[0]["label"] == "Claude A"
    assert calls[0].startswith("https://api.anthropic.com/v1/models")


def test_list_models_openai_compatible():
    def handler(req: httpx.Request):
        assert str(req.url) == "http://localhost:11434/v1/models"
        return httpx.Response(200, json={"data": [{"id": "qwen2.5"}, {"id": "Llama3.1"}]})

    models = list_models(
        "openai", "http://localhost:11434/v1/", None, transport=_transport(handler)
    )
    assert [m["id"] for m in models] == ["Llama3.1", "qwen2.5"]


def test_list_models_rejected_key():
    t = _transport(lambda r: httpx.Response(401, json={"error": {"message": "bad"}}))
    with pytest.raises(AIError, match="abgelehnt"):
        list_models("anthropic", "https://api.anthropic.com", "x", transport=t)


def test_models_api_uses_stored_key(monkeypatch):
    from trainingsplan.web import ai_api

    seen = {}

    def fake(provider, url, key):
        seen.update(provider=provider, url=url, key=key)
        return [{"id": "m1", "label": "M1"}]

    monkeypatch.setattr(ai_api, "list_models", fake)
    monkeypatch.setattr(ai_api, "get_ai_api_key", lambda: "stored-key")
    with TestClient(app) as c:
        r = c.post(
            "/api/ai/models", json={"provider": "anthropic", "url": "https://api.anthropic.com"}
        )
        assert r.json()["models"][0]["id"] == "m1" and seen["key"] == "stored-key"
        c.post(
            "/api/ai/models", json={"provider": "openai", "url": "http://x/v1", "api_key": "typed"}
        )
        assert seen["key"] == "typed"


def test_activity_and_workout_context():
    init_db()
    with get_sessionmaker()() as db:
        _seed(db)
        act_id = db.scalar(select(Activity.id))
        ctx = build_context(db, "activity", act_id)
        assert ctx["aktivitaet"]["summary"]["id"] == act_id
        assert "streams" not in ctx["aktivitaet"] and "route" not in ctx["aktivitaet"]
        build_context(db, "planning")  # legt Snapshot an
        wid = db.scalar(select(PlannedWorkout.id))
        assert build_context(db, "workout", wid)["gewaehlte_einheit"]["id"] == wid
        with pytest.raises(ValueError, match="welche Einheit"):
            build_context(db, "activity", None)
    with TestClient(app) as c:
        r = c.get("/api/ai/context", params={"scope": "activity", "ref": act_id})
        assert r.status_code == 200
        assert c.get("/api/ai/context", params={"scope": "activity"}).status_code == 422


def test_context_preview_includes_instructions():
    init_db()
    with get_sessionmaker()() as db:
        _seed(db)
    with TestClient(app) as c:
        d = c.get("/api/ai/context", params={"scope": "planning"}).json()
    assert "plan-changes" in d["instructions"] and d["context"]["events"]


# --- Antwort aus anderem KI-Client ---------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        'Text\n```json\n[{"day": "2027-01-12", "kind": "rest", "hours": 0}]\n```',
        'Text\nplan-changes\n[{"day": "2027-01-12", "kind": "rest", "hours": 0}]',
        'Text [{"day": "2027-01-12", "kind": "rest", "hours": 0}] Ende',
    ],
)
def test_split_reply_tolerates_missing_block_label(text):
    clean, changes, err = assistant.split_reply(text)
    assert changes == [{"day": "2027-01-12", "kind": "rest", "hours": 0}] and err is None
    assert "day" not in clean and clean.startswith("Text")


def test_split_reply_ignores_unrelated_lists():
    clean, changes, _ = assistant.split_reply('Zonen: [1, 2, 3] und ["a"]')
    assert changes == [] and clean.startswith("Zonen")


def test_parse_endpoint_validates_pasted_proposals():
    init_db()
    with get_sessionmaker()() as db:
        _seed(db)
    with TestClient(app) as c:
        ctx = c.get("/api/ai/context", params={"scope": "planning"}).json()["context"]
        start = date.fromisoformat(ctx["planbeginn"])
        day = start + timedelta(days=2)
        text = (
            "Mach es ruhiger.\n```plan-changes\n"
            + json.dumps(
                [
                    {"day": str(day), "kind": "recovery", "hours": 1},
                    {"day": "2020-01-01", "kind": "rest", "hours": 0},
                ]
            )
            + "\n```"
        )
        d = c.post("/api/ai/parse", json={"scope": "planning", "text": text}).json()
    assert d["reply"] == "Mach es ruhiger."
    assert [p["valid"] for p in d["proposals"]] == [False, True]  # nach Datum sortiert
    assert d["proposals"][1]["current"] is not None
