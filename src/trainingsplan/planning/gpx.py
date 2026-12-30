"""GPX-Tracks von Events auswerten: Distanz, Höhenmeter, Profil, Anstiege.

Höhen aus GPX-Dateien sind oft verrauscht. Sie werden geglättet und Höhenmeter mit
einer kleinen Schwelle gezählt, damit Messrauschen nicht als Anstieg zählt.
"""

import math
import xml.etree.ElementTree as ET
from dataclasses import dataclass

EARTH_R = 6371000.0
SMOOTH_M = 150  # Glättung der Höhe über ca. 150 m
GAIN_THRESHOLD_M = 3  # Hysterese beim Zählen der Höhenmeter
GRADE_WINDOW_M = 300  # max. Steigung über 300 m (kürzere Stücke sind meist Messrauschen)
PROFILE_POINTS = 500
ROUTE_POINTS = 1200


class GPXError(ValueError):
    pass


@dataclass
class Point:
    lat: float
    lon: float
    ele: float | None
    dist: float = 0.0  # kumuliert in Metern


def _haversine(a: Point, b: Point) -> float:
    p1, p2 = math.radians(a.lat), math.radians(b.lat)
    dp, dl = p2 - p1, math.radians(b.lon - a.lon)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_R * math.asin(min(1.0, math.sqrt(h)))


def parse_points(data: bytes) -> list[Point]:
    try:
        root = ET.fromstring(data)
    except ET.ParseError as exc:
        raise GPXError(f"Keine gültige GPX-Datei ({exc})") from exc
    pts: list[Point] = []
    # Namespace-unabhängig: Track-, Routen- oder Wegpunkte
    for tag in ("trkpt", "rtept"):
        for el in root.iter():
            if el.tag.rsplit("}", 1)[-1] != tag:
                continue
            try:
                lat, lon = float(el.attrib["lat"]), float(el.attrib["lon"])
            except (KeyError, ValueError):
                continue
            ele = None
            for child in el:
                if child.tag.rsplit("}", 1)[-1] == "ele" and child.text:
                    try:
                        ele = float(child.text)
                    except ValueError:
                        pass
            pts.append(Point(lat, lon, ele))
        if pts:
            break
    if len(pts) < 2:
        raise GPXError("Die GPX-Datei enthält keinen Track mit Punkten.")
    total = 0.0
    for prev, cur in zip(pts, pts[1:], strict=False):
        total += _haversine(prev, cur)
        cur.dist = total
    return pts


def _smooth(pts: list[Point]) -> list[float] | None:
    eles = [p.ele for p in pts]
    if sum(e is not None for e in eles) < len(eles) * 0.8:
        return None  # zu wenige Höhenangaben
    # Lücken auffüllen
    last = next(e for e in eles if e is not None)
    filled = []
    for e in eles:
        last = e if e is not None else last
        filled.append(last)
    # gleitendes Mittel über SMOOTH_M (Zweizeiger-Verfahren)
    out, lo, s = [], 0, 0.0
    hi = 0
    n = len(pts)
    for i in range(n):
        while hi < n and pts[hi].dist - pts[i].dist <= SMOOTH_M / 2:
            s += filled[hi]
            hi += 1
        while pts[i].dist - pts[lo].dist > SMOOTH_M / 2:
            s -= filled[lo]
            lo += 1
        out.append(s / (hi - lo))
    return out


def _gain_loss(eles: list[float]) -> tuple[float, float]:
    gain = loss = 0.0
    ref = eles[0]
    for e in eles[1:]:
        diff = e - ref
        if diff >= GAIN_THRESHOLD_M:
            gain += diff
            ref = e
        elif diff <= -GAIN_THRESHOLD_M:
            loss -= diff
            ref = e
    return gain, loss


def _resample(pts: list[Point], eles: list[float], step: float) -> list[tuple[float, float]]:
    """Höhe in festen Abständen (Meter) – Grundlage für Profil, Anstiege, Zeitschätzung."""
    out, j = [], 0
    d = 0.0
    total = pts[-1].dist
    while d <= total:
        while j < len(pts) - 2 and pts[j + 1].dist < d:
            j += 1
        a, b = pts[j], pts[j + 1]
        span = b.dist - a.dist
        t = 0.0 if span <= 0 else min(1.0, max(0.0, (d - a.dist) / span))
        out.append((d, eles[j] + t * (eles[j + 1] - eles[j])))
        d += step
    if out[-1][0] < total:
        out.append((total, eles[-1]))
    return out


def _max_grade(samples: list[tuple[float, float]], a: int, b: int) -> float:
    steep, k = 0.0, a
    for m in range(a, b + 1):
        while samples[m][0] - samples[k][0] > GRADE_WINDOW_M:
            k += 1
        span = samples[m][0] - samples[k][0]
        if span >= GRADE_WINDOW_M * 0.75:
            steep = max(steep, (samples[m][1] - samples[k][1]) / span)
    return steep


def find_climbs(samples: list[tuple[float, float]], min_gain=40, min_grade=0.03, max_dip=15):
    """Anstiege vom letzten Tiefpunkt bis zur Kuppe. Senken bis ``max_dip`` m werden
    überbrückt; gezählt wird ab ``min_gain`` Höhenmetern und ``min_grade`` Ø-Steigung."""
    climbs: list[dict] = []
    n = len(samples)
    if n < 2:
        return climbs

    def finish(low: int, top: int) -> None:
        gain = samples[top][1] - samples[low][1]
        length = samples[top][0] - samples[low][0]
        if gain >= min_gain and length > 0 and gain / length >= min_grade:
            climbs.append(
                {
                    "start_km": round(samples[low][0] / 1000, 1),
                    "length_km": round(length / 1000, 1),
                    "gain_m": round(gain),
                    "avg_grade": round(gain / length * 100, 1),
                    "max_grade": round(_max_grade(samples, low, top) * 100, 1),
                    "top_ele": round(samples[top][1]),
                }
            )

    low = top = 0
    for j in range(1, n):
        e = samples[j][1]
        if e > samples[top][1]:
            top = j
        if samples[top][1] - e > max_dip:
            # Kuppe überschritten: Anstieg abschließen, neu beginnen
            if top > low:
                finish(low, top)
            low = top = j
        elif e <= samples[low][1] + 1.0:
            # noch kein Anstieg (flach oder bergab): Startpunkt mitziehen
            low = j
            if top < low:
                top = low
    if top > low:
        finish(low, top)
    return climbs


def _downsample(seq: list, n: int) -> list:
    if len(seq) <= n:
        return seq
    step = (len(seq) - 1) / (n - 1)
    return [seq[round(i * step)] for i in range(n)]


def analyze(data: bytes) -> dict:
    pts = parse_points(data)
    total = pts[-1].dist
    route = _downsample([[round(p.lat, 5), round(p.lon, 5)] for p in pts], ROUTE_POINTS)
    out: dict = {
        "distance_km": round(total / 1000, 1),
        "points": len(pts),
        "route": route,
        "has_elevation": False,
        "start": [round(pts[0].lat, 5), round(pts[0].lon, 5)],
        "end": [round(pts[-1].lat, 5), round(pts[-1].lon, 5)],
        "loop": _haversine(pts[0], pts[-1]) < 1000,
    }
    eles = _smooth(pts)
    if eles is None:
        return out
    gain, loss = _gain_loss(eles)
    samples = _resample(pts, eles, 100.0)
    steep = _max_grade(samples, 0, len(samples) - 1)
    climbs = find_climbs(samples)
    out.update(
        has_elevation=True,
        elevation_m=round(gain),
        descent_m=round(loss),
        min_ele=round(min(eles)),
        max_ele=round(max(eles)),
        m_per_km=round(gain / max(total / 1000, 0.1), 1),
        max_grade=round(steep * 100, 1),
        climbs=climbs,
        climb_gain_m=round(sum(c["gain_m"] for c in climbs)),
        profile=[[round(d / 1000, 2), round(e)] for d, e in _downsample(samples, PROFILE_POINTS)],
        segments=[[round(d), round(e, 1)] for d, e in samples],  # 100-m-Raster für Zeitschätzung
    )
    return out
