"""JSON-Schnittstellen der Trainingsplanung: Events, Verfügbarkeit, Plan, Kalender."""

from datetime import date, timedelta
from typing import Annotated, Literal
from urllib.parse import unquote

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field, field_validator, model_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from trainingsplan.config import get_settings
from trainingsplan.planning.event_advice import GOALS
from trainingsplan.planning.event_service import (
    event_details,
    remove_gpx,
    store_gpx,
)
from trainingsplan.planning.fit_workout import build_fit, file_name, find_device_dir, send_to_device
from trainingsplan.planning.gpx import GPXError
from trainingsplan.planning.planner import INJURY_ALLOWED
from trainingsplan.planning.service import (
    MAX_MAIN_EVENTS,
    calendar,
    compute_plan,
    get_availability,
    get_options,
    planned_dict,
    set_availability,
    set_options,
    to_plan_injury,
)
from trainingsplan.planning.steps import Repeat, total_seconds, workout_steps
from trainingsplan.storage.db import session_scope
from trainingsplan.storage.models import Event, EventPriority, Injury, PlannedWorkout

router = APIRouter(prefix="/api")
DbSession = Annotated[Session, Depends(session_scope)]


class EventIn(BaseModel):
    title: str = Field(min_length=1, max_length=255)
    start_date: date
    days: int = Field(default=1, ge=1, le=30)
    priority: Literal["A", "B"] = "B"
    distance_km: float | None = Field(default=None, ge=0, le=10000)
    elevation_m: float | None = Field(default=None, ge=0, le=100000)
    notes: str | None = None
    goal: Literal["training", "finish", "steady", "ambitious", "race"] | None = None
    target_hours: float | None = Field(default=None, gt=0, le=400)

    @field_validator("title")
    @classmethod
    def strip(cls, v: str) -> str:
        return v.strip()


def _event_dict(e: Event) -> dict:
    return {
        "id": e.id,
        "title": e.title,
        "start_date": e.start_date.isoformat(),
        "end_date": (e.start_date + timedelta(days=(e.days or 1) - 1)).isoformat(),
        "days": e.days,
        "priority": e.priority,
        "distance_km": e.distance_km,
        "elevation_m": e.elevation_m,
        "notes": e.notes,
        "goal": e.goal,
        "goal_label": GOALS.get(e.goal or "", {}).get("label"),
        "target_hours": e.target_hours,
        "has_gpx": bool(e.gpx_stats),
        "gpx_name": e.gpx_name,
    }


def _check_main_limit(db: Session, data: EventIn, exclude_id: int | None = None) -> None:
    if data.priority != EventPriority.MAIN:
        return
    query = select(func.count(Event.id)).where(
        Event.priority == EventPriority.MAIN, Event.start_date >= date.today()
    )
    if exclude_id:
        query = query.where(Event.id != exclude_id)
    if db.scalar(query) >= MAX_MAIN_EVENTS:
        raise HTTPException(
            status_code=409,
            detail=f"Es sind höchstens {MAX_MAIN_EVENTS} anstehende Hauptevents möglich.",
        )


@router.get("/events")
def list_events(db: DbSession) -> list[dict]:
    return [_event_dict(e) for e in db.scalars(select(Event).order_by(Event.start_date))]


@router.post("/events", status_code=201)
def create_event(data: EventIn, db: DbSession) -> dict:
    _check_main_limit(db, data)
    event = Event(**data.model_dump())
    db.add(event)
    db.commit()
    return _event_dict(event)


@router.put("/events/{event_id}")
def update_event(event_id: int, data: EventIn, db: DbSession) -> dict:
    event = db.get(Event, event_id)
    if event is None:
        raise HTTPException(status_code=404, detail="Event nicht gefunden")
    _check_main_limit(db, data, exclude_id=event_id)
    for key, value in data.model_dump().items():
        setattr(event, key, value)
    db.commit()
    return _event_dict(event)


@router.delete("/events/{event_id}", status_code=204)
def delete_event(event_id: int, db: DbSession) -> None:
    event = db.get(Event, event_id)
    if event is None:
        raise HTTPException(status_code=404, detail="Event nicht gefunden")
    if event.gpx_file:
        remove_gpx(db, event)
    db.delete(event)
    db.commit()


def _get_event(db: Session, event_id: int) -> Event:
    event = db.get(Event, event_id)
    if event is None:
        raise HTTPException(status_code=404, detail="Event nicht gefunden")
    return event


@router.get("/events/{event_id}/details")
def read_event_details(event_id: int, db: DbSession) -> dict:
    """Event mit GPX-Auswertung (Profil, Anstiege, Strecke) und Empfehlung."""
    event = _get_event(db, event_id)
    return {"event": _event_dict(event), **event_details(db, event)}


@router.post("/events/{event_id}/gpx")
async def upload_gpx(event_id: int, request: Request, db: DbSession) -> dict:
    """GPX-Datei als Rohdaten (Body). Übernimmt Distanz und Höhenmeter ins Event."""
    event = _get_event(db, event_id)
    data = await request.body()
    if not data:
        raise HTTPException(status_code=422, detail="Keine Datei übergeben")
    name = request.headers.get("x-filename") or "track.gpx"
    try:
        store_gpx(db, event, data, unquote(name))
    except GPXError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"event": _event_dict(event), **event_details(db, event)}


@router.delete("/events/{event_id}/gpx", status_code=204)
def delete_gpx(event_id: int, db: DbSession) -> None:
    remove_gpx(db, _get_event(db, event_id))


@router.get("/events/{event_id}/gpx")
def download_gpx(event_id: int, db: DbSession) -> Response:
    event = _get_event(db, event_id)
    if not event.gpx_file:
        raise HTTPException(status_code=404, detail="Kein GPX-Track hinterlegt")
    path = get_settings().data_dir / event.gpx_file
    if not path.exists():
        raise HTTPException(status_code=404, detail="GPX-Datei fehlt")
    return Response(
        path.read_bytes(),
        media_type="application/gpx+xml",
        headers={"Content-Disposition": f'attachment; filename="{event.gpx_name or "track.gpx"}"'},
    )


# --- Verletzungen -------------------------------------------------------------------


class InjuryIn(BaseModel):
    title: str = Field(min_length=1, max_length=255)
    start_date: date
    end_date: date
    allowed: Literal["rest", "mobility", "bike"] = "rest"
    return_weeks: int | None = Field(default=None, ge=1, le=12)
    notes: str | None = None

    @field_validator("title")
    @classmethod
    def strip(cls, v: str) -> str:
        return v.strip()

    @model_validator(mode="after")
    def check(self):
        if self.end_date < self.start_date:
            raise ValueError("Das Ende der Pause liegt vor dem Beginn")
        if (self.end_date - self.start_date).days > 366:
            raise ValueError("Pausen über ein Jahr bitte in Abschnitten eintragen")
        return self


def _injury_dict(i: Injury) -> dict:
    p = to_plan_injury(i)
    today = date.today()
    return {
        "id": i.id,
        "title": i.title,
        "start_date": i.start_date.isoformat(),
        "end_date": i.end_date.isoformat(),
        "pause_days": p.pause_days,
        "allowed": i.allowed,
        "allowed_label": INJURY_ALLOWED.get(i.allowed, i.allowed),
        "return_weeks": i.return_weeks,
        "return_weeks_effective": p.weeks_back,
        "return_end": p.return_end.isoformat(),
        "current_step": p.return_step(today),
        "notes": i.notes,
    }


def _check_overlap(db: Session, data: InjuryIn, exclude_id: int | None = None) -> None:
    query = select(Injury).where(
        Injury.start_date <= data.end_date, Injury.end_date >= data.start_date
    )
    if exclude_id:
        query = query.where(Injury.id != exclude_id)
    other = db.scalars(query).first()
    if other:
        raise HTTPException(
            status_code=409,
            detail=f"Überschneidet sich mit „{other.title}“ – bitte diese Pause anpassen.",
        )


@router.get("/injuries")
def list_injuries(db: DbSession) -> dict:
    return {
        "injuries": [
            _injury_dict(i) for i in db.scalars(select(Injury).order_by(Injury.start_date))
        ],
        "allowed": INJURY_ALLOWED,
    }


@router.post("/injuries", status_code=201)
def create_injury(data: InjuryIn, db: DbSession) -> dict:
    _check_overlap(db, data)
    injury = Injury(**data.model_dump())
    db.add(injury)
    db.commit()
    return _injury_dict(injury)


@router.put("/injuries/{injury_id}")
def update_injury(injury_id: int, data: InjuryIn, db: DbSession) -> dict:
    injury = db.get(Injury, injury_id)
    if injury is None:
        raise HTTPException(status_code=404, detail="Verletzung nicht gefunden")
    _check_overlap(db, data, exclude_id=injury_id)
    for key, value in data.model_dump().items():
        setattr(injury, key, value)
    db.commit()
    return _injury_dict(injury)


@router.delete("/injuries/{injury_id}", status_code=204)
def delete_injury(injury_id: int, db: DbSession) -> None:
    injury = db.get(Injury, injury_id)
    if injury is None:
        raise HTTPException(status_code=404, detail="Verletzung nicht gefunden")
    db.delete(injury)
    db.commit()


WEEKDAYS = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"]


@router.get("/availability")
def read_availability(db: DbSession) -> dict:
    hours = get_availability(db)
    return {"days": [{"weekday": i, "label": WEEKDAYS[i], "hours": hours[i]} for i in range(7)]}


class AvailabilityIn(BaseModel):
    hours: list[float] = Field(min_length=7, max_length=7)


@router.put("/availability")
def write_availability(data: AvailabilityIn, db: DbSession) -> dict:
    set_availability(db, dict(enumerate(data.hours)))
    return read_availability(db)


@router.get("/plan")
def read_plan(db: DbSession) -> dict:
    plan, context = compute_plan(db)
    return {"context": context, **plan.to_dict()}


@router.get("/calendar")
def read_calendar(
    db: DbSession,
    start: Annotated[date, Query()],
    end: Annotated[date, Query()],
) -> dict:
    if end < start or (end - start).days > 62:
        raise HTTPException(status_code=422, detail="Zeitraum ungültig (max. 62 Tage)")
    return calendar(db, start, end)


OPTION_LABELS = {
    "row": "Indoor-Rudern",
    "run": "Laufen",
    "core": "Rumpf-Stabi",
}


@router.get("/options")
def read_options(db: DbSession) -> dict:
    values = get_options(db)
    return {
        "options": [{"key": k, "label": OPTION_LABELS[k], "enabled": v} for k, v in values.items()]
    }


class OptionsIn(BaseModel):
    options: dict[Literal["row", "run", "core"], bool]


@router.put("/options")
def write_options(data: OptionsIn, db: DbSession) -> dict:
    set_options(db, dict(data.options))
    return read_options(db)


# --- Geplante Einheiten: Details und Garmin-Export --------------------------------

EXPORTABLE = {
    "recovery",
    "openers",
    "endurance",
    "long",
    "tempo",
    "sweetspot",
    "threshold",
    "vo2",
    "row",
    "run",
    "core",
}


def _planned(db: Session, planned_id: int) -> PlannedWorkout:
    p = db.get(PlannedWorkout, planned_id)
    if p is None:
        raise HTTPException(status_code=404, detail="Einheit nicht gefunden – Plan neu laden")
    if p.kind not in EXPORTABLE:
        raise HTTPException(status_code=422, detail="Für diese Einheit gibt es kein Workout")
    return p


def _steps_json(items) -> list[dict]:
    out = []
    for i in items:
        if isinstance(i, Repeat):
            out.append({"repeat": i.times, "steps": _steps_json(i.steps)})
        else:
            out.append(
                {
                    "name": i.name,
                    "seconds": i.seconds,
                    "intensity": i.intensity,
                    "low": i.low,
                    "high": i.high,
                    "notes": i.notes,
                }
            )
    return out


@router.get("/planned/{planned_id}")
def read_planned(planned_id: int, db: DbSession) -> dict:
    p = db.get(PlannedWorkout, planned_id)
    if p is None:
        raise HTTPException(status_code=404, detail="Einheit nicht gefunden – Plan neu laden")
    items = workout_steps(p.kind, p.hours, p.variant, p.level, p.program)
    return {
        **planned_dict(p),
        "ftp_w": p.ftp_w,
        "exportable": p.kind in EXPORTABLE,
        "steps": _steps_json(items),
        "total_seconds": total_seconds(items),
        "file_name": file_name(p),
    }


@router.get("/planned/{planned_id}/fit")
def download_planned(planned_id: int, db: DbSession) -> Response:
    p = _planned(db, planned_id)
    return Response(
        build_fit(p),
        media_type="application/vnd.ant.fit",
        headers={"Content-Disposition": f'attachment; filename="{file_name(p)}"'},
    )


@router.get("/device")
def device_status() -> dict:
    target = find_device_dir(get_settings().garmin_device_dir)
    return {"connected": target is not None, "path": str(target) if target else None}


@router.post("/planned/{planned_id}/send")
def send_planned(planned_id: int, db: DbSession) -> dict:
    p = _planned(db, planned_id)
    target = find_device_dir(get_settings().garmin_device_dir)
    if target is None:
        raise HTTPException(
            status_code=409,
            detail="Kein Garmin-Gerät gefunden. Gerät per USB anschließen (es muss als "
            "Laufwerk mit dem Ordner Garmin/NewFiles erscheinen) oder die FIT-Datei "
            "herunterladen.",
        )
    written = send_to_device(p, target)
    return {"ok": True, "path": str(written)}
