"""Acumulados medidos nos pluviômetros públicos do Cemaden."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import json
import math
from urllib.request import Request, urlopen

FEED = "https://resources.cemaden.gov.br/dados/311_24.json"
HOURLY_FEED = "https://mapservices.cemaden.gov.br/MapaInterativoWS/resources/horario"
STATION_IDS = {
    "330455732A": 7613, "330455733A": 7614, "330455703A": 3042,
    "330455728A": 7609, "330455706A": 3044,
}
STATIONS = {
    "330455732A": "Higienópolis",
    "330455733A": "Pilares",
    "330455703A": "Abolição",
    "330455728A": "Vicente de Carvalho",
    "330455706A": "Penha",
}


def parse_observed(text, now):
    text = text.strip().removesuffix(";")
    if not text.startswith("estacoes(") or not text.endswith(")"):
        raise ValueError("Formato inesperado na publicação dos pluviômetros")
    [snapshot] = json.loads(text[len("estacoes("):-1])
    stamp = datetime.strptime(snapshot["atualizado"], "%Y-%m-%d %H:%M:%S UTC").replace(tzinfo=timezone.utc)
    age_minutes = round((now - stamp).total_seconds() / 60.0, 1)
    fresh = -timedelta(minutes=5) <= now - stamp <= timedelta(minutes=90)
    entries = []
    for row in snapshot["estacao"]:
        code, amount = row["codestacao"], row["acumulado"]
        if code not in STATIONS:
            continue
        valid = type(amount) in (int, float) and math.isfinite(amount) and amount >= 0
        entries.append({"code": code, "name": STATIONS[code], "lat": row["latitude"],
                        "lon": row["longitude"], "mm": amount if valid else None})
    return {"source": "Cemaden · pluviômetros automáticos", "url": FEED,
            "window": 24, "published": stamp.isoformat(), "age_minutes": age_minutes,
            "fresh": fresh, "entries": entries if fresh else [],
            "error": None if fresh else "Publicação antiga"}


def fetch_observed(now):
    try:
        request = Request(FEED, headers={"User-Agent": "MonitorFariaTimbo/2.0"})
        with urlopen(request, timeout=12) as response:
            return parse_observed(response.read().decode("utf-8-sig"), now)
    except (OSError, ValueError, KeyError, TypeError):
        return {"source": "Cemaden · pluviômetros automáticos", "url": FEED,
                "entries": [], "error": "Leituras recentes indisponíveis"}


def parse_hourly(payload, code, now, *, completed_only=False):
    """Seleciona a leitura horária mais recente exibida no gráfico público, em UTC."""
    station = payload["estacao"]
    if station["codEstacao"] != code:
        return None
    latest = None
    hour_start = now.replace(minute=0, second=0, microsecond=0)
    max_age = timedelta(minutes=120 if completed_only else 75)
    hours = [int(label.removesuffix("h")) for label in payload["horarios"]]
    for date, amounts in zip(payload["datas"], payload["acumulados"], strict=True):
        day = datetime.strptime(date, "%d/%m/%Y").replace(tzinfo=timezone.utc)
        for hour, amount in zip(hours, amounts, strict=True):
            if type(amount) not in (int, float) or not math.isfinite(amount) or amount < 0:
                continue
            stamp = day.replace(hour=hour)
            if completed_only and stamp >= hour_start:
                continue
            if timedelta(0) <= now - stamp <= max_age and (latest is None or stamp > latest[0]):
                latest = (stamp, amount)
    if latest is None:
        return None
    stamp, amount = latest
    return {"code": code, "name": STATIONS[code], "end": stamp.isoformat(), "mm_1h": amount}


def fetch_hourly(now, *, completed_only=False):
    """Consulta somente as estações locais que o painel já acompanha."""
    def fetch_station(item):
        code, station_id = item
        try:
            request = Request(f"{HOURLY_FEED}/{station_id}/23",
                              headers={"User-Agent": "MonitorFariaTimbo/2.0"})
            with urlopen(request, timeout=8) as response:
                return parse_hourly(json.load(response), code, now, completed_only=completed_only)
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return None

    with ThreadPoolExecutor(max_workers=len(STATION_IDS)) as pool:
        return [reading for reading in pool.map(fetch_station, STATION_IDS.items())
                if reading is not None]
