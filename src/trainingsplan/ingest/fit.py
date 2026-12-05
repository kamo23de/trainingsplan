"""FIT-Dateien lesen und auf eine Aktivitäts-Zusammenfassung abbilden.

Genutzt wird das offizielle Garmin FIT SDK. Aus der Datei werden gelesen:
- ``session``: Dauer, Distanz, Höhenmeter, Leistung, Herzfrequenz, Sportart
- ``zones_target`` bzw. ``session.threshold_power``: FTP und Schwellenpuls, die zum
  Zeitpunkt der Aufzeichnung auf dem Gerät eingestellt waren
- ``file_id`` / ``device_info``: Gerät
- ``user_profile``: Gewicht laut Garmin-Profil zum Zeitpunkt der Aufzeichnung
- ``record``: beste mittlere 5-Minuten-Leistung (Grundlage der VO2max-Schätzung)
"""

from dataclasses import dataclass
from datetime import datetime

from garmin_fit_sdk import Decoder, Stream

EBIKE_SPORTS = {"e_biking"}
EBIKE_SUB_SPORTS = {"e_bike_fitness", "e_bike_mountain", "e_bike_enduro"}


class FitParseError(ValueError):
    pass


@dataclass
class ParsedActivity:
    start_time: datetime
    sport: str
    sub_sport: str | None
    is_ebike: bool
    elapsed_time_s: float | None
    moving_time_s: float | None
    distance_m: float | None
    elevation_gain_m: float | None
    avg_power_w: float | None
    normalized_power_w: float | None
    work_kj: float | None
    avg_hr_bpm: float | None
    max_hr_bpm: float | None
    file_ftp_w: int | None
    file_lthr_bpm: int | None
    device_tss: float | None
    device: str | None
    weight_kg: float | None = None
    best_5min_w: float | None = None


def _str(value) -> str | None:
    return None if value is None else str(value)


def _num(value) -> float | None:
    # Das SDK liefert für unbekannte Enum-Werte Zahlen, für fehlende Werte None
    return float(value) if isinstance(value, int | float) else None


def parse_fit(data: bytes) -> ParsedActivity:
    """Liest eine Aktivitäts-FIT-Datei. Wirft FitParseError bei Nicht-Aktivitäten."""
    stream = Stream.from_byte_array(bytearray(data))
    decoder = Decoder(stream)
    if not decoder.is_fit():
        raise FitParseError("keine FIT-Datei")
    messages, errors = decoder.read()

    sessions = messages.get("session_mesgs") or []
    if not sessions:
        # z. B. Monitoring-, Einstellungs- oder Kursdateien im Garmin-Export
        raise FitParseError("keine Aktivität (keine session-Nachricht)" + _fmt(errors))

    # Mehrsport-Dateien enthalten mehrere Sessions; wir nehmen die längste.
    session = max(sessions, key=lambda s: _num(s.get("total_timer_time")) or 0)
    start_time = session.get("start_time") or session.get("timestamp")
    if not isinstance(start_time, datetime):
        raise FitParseError("Startzeit fehlt")

    sport = _str(session.get("sport")) or "generic"
    sub_sport = _str(session.get("sub_sport"))

    zones = (messages.get("zones_target_mesgs") or [{}])[0]
    ftp = session.get("threshold_power") or zones.get("functional_threshold_power")
    lthr = zones.get("threshold_heart_rate")

    file_id = (messages.get("file_id_mesgs") or [{}])[0]
    device = _str(file_id.get("garmin_product") or file_id.get("product_name"))

    profile = (messages.get("user_profile_mesgs") or [{}])[0]
    weight = _num(profile.get("weight"))

    work = _num(session.get("total_work"))
    return ParsedActivity(
        start_time=start_time,
        sport=sport,
        sub_sport=sub_sport,
        is_ebike=sport in EBIKE_SPORTS or sub_sport in EBIKE_SUB_SPORTS,
        elapsed_time_s=_num(session.get("total_elapsed_time")),
        moving_time_s=_num(session.get("total_timer_time")),
        distance_m=_num(session.get("total_distance")),
        elevation_gain_m=_num(session.get("total_ascent")),
        avg_power_w=_num(session.get("avg_power")),
        normalized_power_w=_num(session.get("normalized_power")),
        work_kj=work / 1000 if work is not None else None,
        avg_hr_bpm=_num(session.get("avg_heart_rate")),
        max_hr_bpm=_num(session.get("max_heart_rate")),
        file_ftp_w=int(ftp) if isinstance(ftp, int | float) and ftp > 0 else None,
        file_lthr_bpm=int(lthr) if isinstance(lthr, int | float) and lthr > 0 else None,
        device_tss=_num(session.get("training_stress_score")),
        device=device,
        weight_kg=round(weight, 1) if weight and 30 <= weight <= 250 else None,
        best_5min_w=best_mean_power(messages.get("record_mesgs") or [], 300),
    )


def best_mean_power(records: list[dict], seconds: int) -> float | None:
    """Höchste mittlere Leistung über ``seconds`` Sekunden (1-Sekunden-Raster).

    Aufzeichnungslücken bis 10 s werden mit dem letzten Wert gefüllt, längere
    Pausen zählen als 0 W – wie bei den Bestwerten in der Aktivitätsansicht.
    """
    points = [
        (r["timestamp"], float(r["power"]))
        for r in records
        if isinstance(r.get("timestamp"), datetime) and isinstance(r.get("power"), int | float)
    ]
    if not points:
        return None
    import polars as pl

    from trainingsplan.analytics.activity_detail import to_seconds

    df = pl.DataFrame(
        points, schema={"ts": pl.Datetime("us", "UTC"), "power": pl.Float64}, orient="row"
    )
    grid = to_seconds(df.sort("ts").unique("ts", keep="first", maintain_order=True))
    if len(grid) < seconds:
        return None
    best = grid["power"].rolling_mean(window_size=seconds).max()
    return round(best, 1) if best else None


def _fmt(errors: list) -> str:
    return f" ({errors[0]})" if errors else ""
