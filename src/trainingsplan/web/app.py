"""FastAPI-Anwendung: Dashboard und JSON-Schnittstellen."""

from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from trainingsplan import __version__
from trainingsplan.analytics.activity_detail import activity_detail
from trainingsplan.analytics.categories import category_of
from trainingsplan.analytics.compliance import assign, compliance_dict
from trainingsplan.analytics.dashboard import RANGES, build_dashboard
from trainingsplan.config import get_settings
from trainingsplan.storage.db import init_db, session_scope
from trainingsplan.storage.models import Activity, PlanCompliance, PlannedWorkout
from trainingsplan.version import current_release
from trainingsplan.web.ai_api import router as ai_router
from trainingsplan.web.fitness_api import router as fitness_router
from trainingsplan.web.planning_api import router as planning_router
from trainingsplan.web.sync_api import router as sync_router

DbSession = Annotated[Session, Depends(session_scope)]

STATIC_DIR = Path(__file__).parent / "static"
TEMPLATES = Jinja2Templates(directory=Path(__file__).parent / "templates")


def static_url(path: str) -> str:
    """URL mit Änderungszeit als Parameter, damit der Browser nach Updates neu lädt."""
    file = STATIC_DIR / path
    version = int(file.stat().st_mtime) if file.exists() else 0
    return f"/static/{path}?v={version}"


TEMPLATES.env.globals["static_url"] = static_url


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    yield


app = FastAPI(title="Trainingsplan", version=__version__, lifespan=lifespan)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

app.include_router(planning_router)
app.include_router(fitness_router)
app.include_router(sync_router)
app.include_router(ai_router)

RangeKey = Annotated[str, Query(pattern="^(" + "|".join([*RANGES, "all"]) + ")$")]


@app.get("/health")
def health() -> dict[str, str | None]:
    rel = current_release()
    return {
        "status": "ok",
        "version": rel.version,
        "released": rel.released.isoformat() if rel.released else None,
    }


@app.get("/api/summary")
def summary(db: DbSession) -> dict:
    count, distance, first, last = db.execute(
        select(
            func.count(Activity.id),
            func.coalesce(func.sum(Activity.distance_m), 0),
            func.min(Activity.start_time),
            func.max(Activity.start_time),
        )
    ).one()
    return {
        "activities": count,
        "distance_km": round(distance / 1000, 1),
        "first_activity": first.isoformat() if first else None,
        "last_activity": last.isoformat() if last else None,
    }


@app.get("/api/dashboard")
def dashboard_data(db: DbSession, range: RangeKey = "1y") -> dict:  # noqa: A002
    return build_dashboard(db, range)


class AssignmentIn(BaseModel):
    planned_id: int | None = None  # None: zusätzliche Einheit ohne Plan


@app.post("/api/activities/{activity_id}/assignment")
def set_assignment(activity_id: int, data: AssignmentIn, db: DbSession) -> dict:
    activity = db.get(Activity, activity_id)
    if activity is None:
        raise HTTPException(status_code=404, detail="Aktivität nicht gefunden")
    if data.planned_id is not None:
        planned = db.get(PlannedWorkout, data.planned_id)
        if planned is None or planned.day != activity.start_time.date():
            raise HTTPException(status_code=422, detail="Die Einheit gehört nicht zu diesem Tag")
    assign(db, activity, data.planned_id)
    db.commit()
    return compliance_dict(db.get(PlanCompliance, activity_id)) or {}


@app.get("/api/compliance/open")
def open_confirmations(db: DbSession) -> list[dict]:
    """Aktivitäten, deren Zuordnung zum Plan bestätigt werden sollte."""
    rows = db.scalars(
        select(PlanCompliance).where(PlanCompliance.needs_confirmation.is_(True))
    ).all()
    out = []
    for c in rows:
        a = db.get(Activity, c.activity_id)
        if a is None:
            continue
        out.append(
            {
                "activity_id": a.id,
                "date": a.start_time.isoformat(),
                "name": a.name,
                "category": category_of(a.sport, a.sub_sport, a.is_ebike),
                "compliance": compliance_dict(c),
            }
        )
    return sorted(out, key=lambda r: r["date"], reverse=True)


@app.get("/api/activities/{activity_id}")
def activity_data(activity_id: int, db: DbSession) -> dict:
    activity = db.get(Activity, activity_id)
    if activity is None:
        raise HTTPException(status_code=404, detail="Aktivität nicht gefunden")
    return activity_detail(db, activity, get_settings().data_dir)


def _page(request: Request, template: str, active: str, **ctx) -> HTMLResponse:
    return TEMPLATES.TemplateResponse(
        request, template, {"version": current_release().label, "active": active, **ctx}
    )


@app.get("/", response_class=HTMLResponse)
def start_page(request: Request) -> HTMLResponse:
    return _page(request, "start.html", "start")


@app.get("/rueckblick", response_class=HTMLResponse)
def history_page(request: Request) -> HTMLResponse:
    return _page(request, "dashboard.html", "history")


@app.get("/planung", response_class=HTMLResponse)
def planning_page(request: Request) -> HTMLResponse:
    return _page(request, "planning.html", "plan")


@app.get("/fitness", response_class=HTMLResponse)
def fitness_page(request: Request) -> HTMLResponse:
    return _page(request, "fitness.html", "fitness")


@app.get("/einstellungen", response_class=HTMLResponse)
def settings_page(request: Request) -> HTMLResponse:
    return _page(request, "settings.html", "settings")
