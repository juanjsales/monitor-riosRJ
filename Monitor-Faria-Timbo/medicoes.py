"""Acumulados medidos nos pluviômetros públicos do Cemaden."""
from datetime import datetime, timedelta, timezone
import json
import math
from urllib.request import Request, urlopen

FEED = "https://resources.cemaden.gov.br/dados/311_24.json"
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
