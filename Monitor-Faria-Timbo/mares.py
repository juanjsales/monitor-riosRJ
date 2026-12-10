"""Janela e interpolação contínua de marés para Ilha Fiscal (CHM / FES2022)."""
from datetime import datetime, timedelta
import json
import math
from pathlib import Path
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parent
TIDES_PATH = ROOT / "mares.json"
HORIZON = timedelta(hours=24)
MARINE_URL = (
    "https://marine-api.open-meteo.com/v1/marine"
    "?latitude=-22.8967&longitude=-43.1667&hourly=sea_level_height_msl"
    "&timezone=GMT&forecast_days=2"
)


def _load_periods(tides_path=TIDES_PATH):
    payload = json.loads(Path(tides_path).read_text(encoding="utf-8"))
    return payload.get("periods", [])


def tide_window(issued, tides_path=TIDES_PATH):
    """Retorna extremos nas próximas 24 h, intervalo de cobertura contínua e fonte."""
    periods = sorted(_load_periods(tides_path), key=lambda p: datetime.fromisoformat(p["start"]))
    till = issued + HORIZON

    covering = []
    for period in periods:
        p_start = datetime.fromisoformat(period["start"])
        p_end = datetime.fromisoformat(period["end"])
        if p_end >= issued and p_start <= till:
            covering.append((p_start, p_end, period))

    if not covering:
        return [], None, None

    # Verifica se os períodos que intersectam [issued, till] formam cobertura contínua.
    covering_start = covering[0][0]
    covering_end = covering[0][1]
    for p_start, p_end, _ in covering[1:]:
        if p_start <= covering_end:
            covering_end = max(covering_end, p_end)

    upcoming = []
    seen_times = set()
    for _, _, period in covering:
        for entry in period["tides"]:
            t = datetime.fromisoformat(entry["time"])
            if issued < t <= till and entry["time"] not in seen_times:
                seen_times.add(entry["time"])
                upcoming.append(entry)
    upcoming.sort(key=lambda item: datetime.fromisoformat(item["time"]))

    if covering_start <= issued and covering_end >= till:
        coverage = [covering_start.isoformat(), covering_end.isoformat()]
    else:
        # Cobertura parcial: registra o intervalo real que contém issued.
        matching = [
            (s, e, p) for s, e, p in covering if s <= issued <= e
        ]
        if not matching:
            return [], None, None
        coverage = [matching[0][0].isoformat(), covering_end.isoformat()]

    sources = []
    for _, _, period in covering:
        if period["source"] not in sources:
            sources.append(period["source"])
    return upcoming, coverage, sources[0]


def _all_extremes(tides_path=TIDES_PATH, start=None, end=None):
    events = []
    seen = set()
    for period in _load_periods(tides_path):
        for entry in period["tides"]:
            if entry["kind"] not in ("preamar", "baixa-mar"):
                continue
            t = datetime.fromisoformat(entry["time"])
            if start and t < start:
                continue
            if end and t > end:
                continue
            if entry["time"] not in seen:
                seen.add(entry["time"])
                events.append((t, entry))
    events.sort(key=lambda pair: pair[0])
    return events


def interpolate_tide(instant, extremes):
    """Estima altura (m) e taxa (m/h) por interpolação cossenoidal entre extremos."""
    prev_pair = None
    next_pair = None
    for t, entry in extremes:
        if t <= instant:
            prev_pair = (t, entry)
        elif next_pair is None:
            next_pair = (t, entry)
            break
    if not prev_pair or not next_pair:
        return None
    t0, e0 = prev_pair
    t1, e1 = next_pair
    span = (t1 - t0).total_seconds()
    if span <= 0 or span > 14 * 3600:
        return None
    frac = (instant - t0).total_seconds() / span
    h0, h1 = float(e0["height"]), float(e1["height"])
    height = h0 + (h1 - h0) * (1.0 - math.cos(math.pi * frac)) / 2.0
    # Derivada dh/dt em metros por hora
    dh_dt = ((h1 - h0) * math.pi / (2.0 * (span / 3600.0))) * math.sin(math.pi * frac)

    mins_from_prev = (instant - t0).total_seconds() / 60.0
    mins_to_next = (t1 - instant).total_seconds() / 60.0
    if mins_from_prev <= 30 or mins_to_next <= 30:
        near = e0 if mins_from_prev <= mins_to_next else e1
        phase = f"estofo de {near['kind']}"
    elif h1 > h0:
        phase = "enchente"
    else:
        phase = "vazante"

    return {
        "time": instant.isoformat(),
        "height_m": round(height, 2),
        "rate_mh": round(dh_dt, 2),
        "phase": phase,
        "prev": e0,
        "next": e1,
        "minutes_to_next": round(mins_to_next),
    }


def tide_state(issued, tides_path=TIDES_PATH, step_minutes=30):
    """Gera estado instantâneo da maré e curva contínua astronômica para as próximas 24 h."""
    extremes = _all_extremes(
        tides_path,
        start=issued - timedelta(hours=14),
        end=issued + HORIZON + timedelta(hours=14),
    )
    current = interpolate_tide(issued, extremes)
    curve = []
    if current:
        cursor = issued.replace(second=0, microsecond=0)
        end = cursor + HORIZON
        while cursor <= end:
            point = interpolate_tide(cursor, extremes)
            if point:
                curve.append({"time": point["time"], "height": point["height_m"]})
            cursor += timedelta(minutes=step_minutes)
    return {"current": current, "curve": curve}


def fetch_marine_model():
    """Consulta o nível médio do mar modelado (Open-Meteo Marine) como referência auxiliar."""
    try:
        req = Request(MARINE_URL, headers={"User-Agent": "MonitorFariaTimbo/2.0"})
        with urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8", "replace"))
        hourly = data.get("hourly", {})
        return {
            "source": "Open-Meteo Marine · modelo oceânico (não é marégrafo)",
            "url": "https://open-meteo.com/en/docs/marine-api",
            "times": hourly.get("time", [])[:25],
            "sea_level_m": hourly.get("sea_level_height_msl", [])[:25],
            "error": None,
        }
    except (OSError, ValueError, KeyError, TypeError):
        return {
            "source": "Open-Meteo Marine · modelo oceânico",
            "url": "https://open-meteo.com/en/docs/marine-api",
            "times": [],
            "sea_level_m": [],
            "error": "Modelo marinho indisponível",
        }
