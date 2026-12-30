"""Event-Details: GPX ablegen und auswerten, Empfehlung berechnen."""

import json
from datetime import UTC, date, datetime, timedelta

from sqlalchemy.orm import Session

from trainingsplan.analytics.dashboard import load_frame
from trainingsplan.config import get_settings
from trainingsplan.planning import gpx as gpx_mod
from trainingsplan.planning.event_advice import build_advice, goal_info
from trainingsplan.planning.service import compute_plan, current_ftp
from trainingsplan.storage.models import Event

MAX_GPX_BYTES = 20 * 1024 * 1024


def gpx_stats(event: Event) -> dict | None:
    if not event.gpx_stats:
        return None
    try:
        return json.loads(event.gpx_stats)
    except ValueError:
        return None


def store_gpx(db: Session, event: Event, data: bytes, name: str | None) -> dict:
    """Speichert die Datei, wertet sie aus und übernimmt Distanz und Höhenmeter."""
    if len(data) > MAX_GPX_BYTES:
        raise gpx_mod.GPXError("Die GPX-Datei ist größer als 20 MB.")
    stats = gpx_mod.analyze(data)
    settings = get_settings()
    folder = settings.data_dir / "events"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"event-{event.id}.gpx"
    path.write_bytes(data)
    event.gpx_file = str(path.relative_to(settings.data_dir))
    event.gpx_name = (name or "track.gpx")[:255]
    event.gpx_stats = json.dumps(stats, separators=(",", ":"))
    # Formularfelder: km auf eine Nachkommastelle, Höhenmeter ganzzahlig
    event.distance_km = round(float(stats["distance_km"]), 1)
    if stats.get("has_elevation"):
        event.elevation_m = float(round(stats["elevation_m"]))
    db.commit()
    return stats


def remove_gpx(db: Session, event: Event) -> None:
    if event.gpx_file:
        path = get_settings().data_dir / event.gpx_file
        path.unlink(missing_ok=True)
    event.gpx_file = event.gpx_name = event.gpx_stats = None
    db.commit()


def public_gpx(stats: dict | None) -> dict | None:
    """Auswertung für den Browser – ohne das feine 100-m-Raster."""
    if not stats:
        return None
    return {k: v for k, v in stats.items() if k != "segments"}


def event_details(db: Session, event: Event, today: date | None = None) -> dict:
    from trainingsplan.analytics.fitness_age import weight_on

    today = today or datetime.now(UTC).date()
    stats = gpx_stats(event)
    df = load_frame(db)
    ftp = current_ftp(db, df, today)
    weight, _, _ = weight_on(db, today)
    ctl_at = None
    if event.start_date >= today:
        plan, _ = compute_plan(db, today)
        before = (event.start_date - timedelta(days=1)).isoformat()
        for p in plan.projection:
            if p["day"] == before:
                ctl_at = p["ctl"]
                break
    advice = build_advice(
        title=event.title,
        start=event.start_date,
        days=event.days or 1,
        distance_km=event.distance_km,
        elevation_m=event.elevation_m,
        goal=event.goal,
        target_hours=event.target_hours,
        gpx=stats,
        ftp=ftp,
        weight_kg=weight,
        ctl_at_event=ctl_at,
        today=today,
    )
    advice["inputs"] = {"ftp_w": ftp, "weight_kg": weight}
    return {"gpx": public_gpx(stats), "advice": advice, "goal": goal_info(event.goal)}
