"""JSON-Schnittstellen für das Fitnessalter: Profil, Messwerte, Auswertung."""

from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from trainingsplan.analytics.fitness_age import (
    build_fitness,
    get_profile,
    measurement_dict,
    profile_dict,
)
from trainingsplan.storage.db import session_scope
from trainingsplan.storage.models import BodyMeasurement

router = APIRouter(prefix="/api")
DbSession = Annotated[Session, Depends(session_scope)]

MEASURE_FIELDS = (
    "weight_kg",
    "body_fat_pct",
    "waist_cm",
    "rest_hr_bpm",
    "systolic_mmhg",
    "diastolic_mmhg",
)


class ProfileIn(BaseModel):
    birth_date: date | None = None
    sex: Literal["m", "f"] | None = None
    height_cm: float | None = Field(default=None, ge=100, le=230)

    @model_validator(mode="after")
    def plausible(self):
        if self.birth_date and not (
            date(1900, 1, 1) <= self.birth_date <= date.today().replace(year=date.today().year - 10)
        ):
            raise ValueError("Geburtsdatum unplausibel")
        return self


class MeasurementIn(BaseModel):
    day: date
    weight_kg: float | None = Field(default=None, ge=30, le=250)
    body_fat_pct: float | None = Field(default=None, ge=3, le=60)
    waist_cm: float | None = Field(default=None, ge=40, le=200)
    rest_hr_bpm: int | None = Field(default=None, ge=25, le=120)
    systolic_mmhg: int | None = Field(default=None, ge=70, le=250)
    diastolic_mmhg: int | None = Field(default=None, ge=40, le=150)
    note: str | None = Field(default=None, max_length=500)

    @model_validator(mode="after")
    def check(self):
        if self.day > date.today():
            raise ValueError("Messung liegt in der Zukunft")
        if (self.systolic_mmhg is None) != (self.diastolic_mmhg is None):
            raise ValueError("Blutdruck bitte mit beiden Werten (oberer und unterer) eintragen")
        if self.systolic_mmhg and self.systolic_mmhg <= self.diastolic_mmhg:
            raise ValueError("Der obere Blutdruckwert muss größer als der untere sein")
        if all(getattr(self, f) is None for f in MEASURE_FIELDS) and not self.note:
            raise ValueError("Mindestens einen Messwert eintragen")
        return self


@router.get("/fitness")
def fitness(db: DbSession) -> dict:
    return build_fitness(db)


@router.put("/profile")
def set_profile(data: ProfileIn, db: DbSession) -> dict:
    profile = get_profile(db)
    profile.birth_date, profile.sex, profile.height_cm = data.birth_date, data.sex, data.height_cm
    db.add(profile)
    db.commit()
    return profile_dict(profile)


@router.post("/measurements", status_code=201)
def add_measurement(data: MeasurementIn, db: DbSession) -> dict:
    """Legt eine Messung an. Gibt es den Tag schon, werden nur die neu eingetragenen
    Werte übernommen – so lassen sich Gewicht und Blutdruck getrennt erfassen."""
    m = db.scalar(select(BodyMeasurement).where(BodyMeasurement.day == data.day))
    if m is None:
        m = BodyMeasurement(day=data.day)
        db.add(m)
    entered = [name for name in (*MEASURE_FIELDS, "note") if getattr(data, name) is not None]
    for name in entered:
        setattr(m, name, getattr(data, name))
    _mark_manual(m, entered)
    blocked = set(filter(None, (m.blocked_fields or "").split(","))) - set(entered)
    m.blocked_fields = ",".join(sorted(blocked)) or None
    db.commit()
    return measurement_dict(m)


def _mark_manual(m: BodyMeasurement, names) -> None:
    """Selbst eingetragene Werte gelten nicht mehr als Garmin-Werte – der nächste
    Sync überschreibt sie dann nicht."""
    garmin = set(filter(None, (m.garmin_fields or "").split(","))) - set(names)
    m.garmin_fields = ",".join(sorted(garmin)) or None


@router.put("/measurements/{measurement_id}")
def replace_measurement(measurement_id: int, data: MeasurementIn, db: DbSession) -> dict:
    m = db.get(BodyMeasurement, measurement_id)
    if m is None:
        raise HTTPException(status_code=404, detail="Messung nicht gefunden")
    other = db.scalar(
        select(BodyMeasurement.id).where(
            BodyMeasurement.day == data.day, BodyMeasurement.id != measurement_id
        )
    )
    if other:
        raise HTTPException(status_code=409, detail="Für diesen Tag gibt es schon eine Messung")
    m.day = data.day
    changed = [n for n in (*MEASURE_FIELDS, "note") if getattr(m, n) != getattr(data, n)]
    garmin = set(filter(None, (m.garmin_fields or "").split(",")))
    blocked = set(filter(None, (m.blocked_fields or "").split(",")))
    # Garmin-Werte, die geleert werden, soll der nächste Sync nicht wieder eintragen
    blocked |= {n for n in changed if n in garmin and getattr(data, n) is None}
    blocked -= {n for n in MEASURE_FIELDS if getattr(data, n) is not None}
    for name in (*MEASURE_FIELDS, "note"):
        setattr(m, name, getattr(data, name))
    _mark_manual(m, changed)
    m.blocked_fields = ",".join(sorted(blocked)) or None
    db.commit()
    return measurement_dict(m)


@router.delete("/measurements/{measurement_id}", status_code=204)
def delete_measurement(measurement_id: int, db: DbSession) -> None:
    m = db.get(BodyMeasurement, measurement_id)
    if m is None:
        raise HTTPException(status_code=404, detail="Messung nicht gefunden")
    db.delete(m)
    db.commit()
