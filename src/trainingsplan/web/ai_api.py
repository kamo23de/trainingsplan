"""Schnittstellen für den KI-Assistenten und übernommene Planänderungen."""

from datetime import date
from typing import Annotated, Literal

import keyring.errors
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from trainingsplan.ai import assistant
from trainingsplan.ai.client import (
    PROVIDERS,
    AIError,
    chat,
    list_models,
    load_config,
    save_config,
)
from trainingsplan.ai.context import SCOPES, build_context
from trainingsplan.credentials import delete_ai_api_key, get_ai_api_key, set_ai_api_key
from trainingsplan.planning.service import compute_plan, plan_injuries
from trainingsplan.storage.db import session_scope
from trainingsplan.storage.models import PlanOverride

router = APIRouter(prefix="/api")
DbSession = Annotated[Session, Depends(session_scope)]


# --- Einstellungen -------------------------------------------------------------------


def _settings_dict(db: Session) -> dict:
    cfg = load_config(db)
    key = get_ai_api_key()
    return {
        "provider": cfg.provider,
        "url": cfg.url,
        "model": cfg.model,
        "key_set": bool(key),
        "key_hint": f"…{key[-4:]}" if key and len(key) > 8 else None,
        "ready": cfg.ready,
        "providers": PROVIDERS,
    }


class AISettingsIn(BaseModel):
    provider: Literal["anthropic", "openai"]
    url: str = Field(min_length=8, max_length=300, pattern=r"^https?://")
    model: str = Field(min_length=1, max_length=120)
    api_key: str | None = Field(default=None, max_length=500)  # leer = unverändert
    delete_key: bool = False


@router.get("/ai/settings")
def read_ai_settings(db: DbSession) -> dict:
    return _settings_dict(db)


@router.put("/ai/settings")
def write_ai_settings(data: AISettingsIn, db: DbSession) -> dict:
    save_config(db, data.provider, data.url.strip(), data.model.strip())
    if data.delete_key:
        delete_ai_api_key()
    elif data.api_key and data.api_key.strip():
        try:
            set_ai_api_key(data.api_key.strip())
        except keyring.errors.KeyringError as exc:
            raise HTTPException(
                status_code=500,
                detail="Der Schlüsselbund ist nicht erreichbar. Den Schlüssel alternativ als "
                "Umgebungsvariable TP_AI_API_KEY setzen.",
            ) from exc
    return _settings_dict(db)


class ModelsIn(BaseModel):
    provider: Literal["anthropic", "openai"]
    url: str = Field(min_length=8, max_length=300, pattern=r"^https?://")
    api_key: str | None = Field(default=None, max_length=500)  # leer = gespeicherter Schlüssel


@router.post("/ai/models")
def read_models(data: ModelsIn) -> dict:
    """Modelle des Anbieters laden – mit dem eingegebenen oder dem gespeicherten Schlüssel."""
    key = (data.api_key or "").strip() or get_ai_api_key()
    try:
        models = list_models(data.provider, data.url.strip(), key)
    except AIError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return {"models": models}


@router.post("/ai/test")
def test_ai(db: DbSession) -> dict:
    cfg = load_config(db)
    try:
        reply = chat(
            cfg,
            "Antworte knapp auf Deutsch.",
            [{"role": "user", "content": "Antworte nur mit: Verbindung steht."}],
            max_tokens=30,
        )
    except AIError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return {"ok": True, "reply": reply.strip()[:200], "model": cfg.model}


# --- Gespräch ------------------------------------------------------------------------


class ChatMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(max_length=20000)


class ChatIn(BaseModel):
    scope: Literal["planning", "workout", "activity", "history", "fitness", "event"]
    ref: int | None = None
    messages: list[ChatMessage] = Field(min_length=1, max_length=40)


def _context(db: Session, scope: str, ref: int | None) -> dict:
    if scope not in SCOPES:
        raise HTTPException(status_code=422, detail="Unbekannter Bereich")
    try:
        return build_context(db, scope, ref)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/ai/context")
def preview_context(db: DbSession, scope: str, ref: int | None = None) -> dict:
    """Zeigt, was an die KI geschickt wird – inklusive Anweisung, damit sich alles
    auch in einen anderen KI-Client kopieren lässt."""
    return {
        "scope": scope,
        "context": _context(db, scope, ref),
        "instructions": assistant.system_prompt(scope),
    }


@router.post("/ai/chat")
def ai_chat(data: ChatIn, db: DbSession) -> dict:
    cfg = load_config(db)
    if not cfg.ready:
        raise HTTPException(
            status_code=409,
            detail="Die KI ist noch nicht eingerichtet – bitte unter Einstellungen hinterlegen.",
        )
    context = _context(db, data.scope, data.ref)
    try:
        messages = assistant.build_messages(context, [m.model_dump() for m in data.messages])
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    try:
        reply = chat(cfg, assistant.system_prompt(data.scope), messages)
    except AIError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    text, changes, parse_error = assistant.split_reply(reply)
    proposals = []
    if changes and data.scope in assistant.PLAN_SCOPES:
        plan_start = date.fromisoformat(context["planbeginn"])
        proposals = assistant.validate(db, changes, plan_start, plan_injuries(db, None))
        proposals.sort(key=lambda p: p["day"])
    return {
        "reply": text,
        "raw": reply,  # für den Verlauf: die KI sieht ihre eigenen Vorschläge wieder
        "proposals": proposals,
        "parse_error": parse_error,
        "model": cfg.model,
    }


class ParseIn(BaseModel):
    scope: Literal["planning", "workout", "activity", "history", "fitness", "event"]
    text: str = Field(min_length=1, max_length=60000)


@router.post("/ai/parse")
def parse_reply(data: ParseIn, db: DbSession) -> dict:
    """Antwort aus einem anderen KI-Client auswerten: Text und prüfbare Planvorschläge."""
    text, changes, parse_error = assistant.split_reply(data.text)
    proposals = []
    if changes:
        _, ctx = compute_plan(db)
        plan_start = date.fromisoformat(ctx["plan_start"])
        proposals = assistant.validate(db, changes, plan_start, plan_injuries(db, None))
        proposals.sort(key=lambda p: p["day"])
    return {"reply": text, "proposals": proposals, "parse_error": parse_error}


# --- Übernommene Planänderungen ------------------------------------------------------


class OverrideIn(BaseModel):
    day: date
    kind: str
    hours: float = Field(ge=0, le=assistant.MAX_HOURS)
    title: str | None = Field(default=None, max_length=120)
    reason: str | None = Field(default=None, max_length=500)


def _override_dict(o: PlanOverride) -> dict:
    return {
        "id": o.id,
        "day": o.day.isoformat(),
        "kind": o.kind,
        "hours": o.hours,
        "title": o.title,
        "reason": o.reason,
        "source": o.source,
    }


@router.get("/plan/overrides")
def list_overrides(db: DbSession) -> list[dict]:
    return [_override_dict(o) for o in db.scalars(select(PlanOverride).order_by(PlanOverride.day))]


@router.post("/plan/overrides", status_code=201)
def apply_overrides(items: list[OverrideIn], db: DbSession) -> dict:
    """Übernimmt Vorschläge (nach erneuter Prüfung) und rechnet den Plan neu."""
    if not items:
        raise HTTPException(status_code=422, detail="Keine Änderungen übergeben")
    _, ctx = compute_plan(db)
    plan_start = date.fromisoformat(ctx["plan_start"])
    checked = assistant.validate(
        db, [i.model_dump(mode="json") for i in items], plan_start, plan_injuries(db, None)
    )
    bad = [c for c in checked if not c["valid"]]
    if bad:
        raise HTTPException(
            status_code=422,
            detail="; ".join(f"{c['day']}: {c['problem']}" for c in bad),
        )
    saved = []
    for c in checked:
        day = date.fromisoformat(c["day"])
        o = db.scalar(select(PlanOverride).where(PlanOverride.day == day))
        if o is None:
            o = PlanOverride(day=day)
            db.add(o)
        o.kind, o.hours, o.title, o.reason, o.source = (
            c["kind"],
            c["hours"],
            c["title"],
            c["reason"] or "KI-Vorschlag",
            "ki",
        )
        saved.append(o)
    db.commit()
    compute_plan(db)  # Snapshot mit den Änderungen
    return {"applied": [_override_dict(o) for o in saved]}


@router.delete("/plan/overrides/{day}", status_code=204)
def delete_override(day: date, db: DbSession) -> None:
    o = db.scalar(select(PlanOverride).where(PlanOverride.day == day))
    if o is None:
        raise HTTPException(status_code=404, detail="Keine Anpassung an diesem Tag")
    db.delete(o)
    db.commit()
    compute_plan(db)
