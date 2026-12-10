"""Análise de vento em superfície (empilhamento na baía) e em altitude (deslocamento de nuvens)."""
from datetime import datetime, timezone
import json
import math
from urllib.parse import urlencode
from urllib.request import Request, urlopen

WIND_URL = "https://api.open-meteo.com/v1/forecast"
RADAR_SUMARE = "https://alertario.rio.rj.gov.br/radar-meteorologico-do-sumare/imagens-recentes/"
RADAR_MENDANHA = "https://alertario.rio.rj.gov.br/radar-mendanha/imagens-recentes/"

# Eixo aproximado de escoamento da bacia (cabeceiras Água Santa/Cavalcanti -> foz Canal do Cunha): ~72° (ENE).
BASIN_FLOW_AZIMUTH = 72.0
CARDINALS = ("N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE",
             "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW")

UPSTREAM_IDS = {"10", "13", "7", "33"}      # Madureira, Piedade, Grajaú, Tijuca/Muda
MIDDLE_IDS = {"23", "11"}                  # Grande Méier, Irajá
DOWNSTREAM_IDS = {"9", "32", "8"}          # Penha, São Cristóvão, Ilha do Governador


def compass_label(degrees):
    """Converte azimute em graus (0–360) para rosa dos ventos de 16 pontos."""
    if degrees is None or not math.isfinite(degrees):
        return "—"
    idx = round((degrees % 360) / 22.5) % 16
    return CARDINALS[idx]


def analyze_wind_snapshot(sample):
    """Interpreta vento em 10 m, 850 hPa e 700 hPa em termos hidrológicos para a bacia."""
    s10 = sample.get("wind_speed_10m")
    d10 = sample.get("wind_direction_10m")
    g10 = sample.get("wind_gusts_10m")
    pmsl = sample.get("pressure_msl")
    s850 = sample.get("wind_speed_850hPa")
    d850 = sample.get("wind_direction_850hPa")
    s700 = sample.get("wind_speed_700hPa")
    d700 = sample.get("wind_direction_700hPa")

    # 1. Empilhamento na Baía de Guanabara (maré meteorológica por vento S/SE)
    surge_risk = "baixo"
    surge_note = "Vento de superfície sem componente forte de empilhamento para a Baía de Guanabara."
    if d10 is not None and s10 is not None:
        from_sse = 115.0 <= (d10 % 360) <= 210.0
        low_pressure = pmsl is not None and pmsl <= 1008.0
        if from_sse and (s10 >= 20.0 or (g10 is not None and g10 >= 35.0) or (low_pressure and s10 >= 15.0)):
            surge_risk = "alto"
            surge_note = (
                f"Vento de {compass_label(d10)} ({s10:.0f} km/h) favorece empilhamento de água na Baía de Guanabara "
                "(maré meteorológica positiva acima da tábua astronômica)."
            )
        elif from_sse and s10 >= 12.0:
            surge_risk = "moderado"
            surge_note = (
                f"Vento de {compass_label(d10)} ({s10:.0f} km/h) com leve componente de empilhamento na baía."
            )

    # 2. Fluxo diretor das nuvens (700 hPa ~3 km). d700 é de ONDE sopra; nuvem segue PARA d700 + 180°.
    cloud_regime = "indisponivel"
    cloud_to_deg = None
    cloud_note = "Fluxo diretor em 700 hPa indisponível."
    if d700 is not None and s700 is not None:
        cloud_to_deg = (d700 + 180.0) % 360.0
        alignment = math.cos(math.radians(cloud_to_deg - BASIN_FLOW_AZIMUTH))
        if s700 < 10.0:
            cloud_regime = "estacionario"
            cloud_note = (
                f"Fluxo fraco em 700 hPa ({s700:.0f} km/h → {compass_label(cloud_to_deg)}): "
                "células convectivas tendem a ficar lentas ou estacionárias."
            )
        elif alignment >= 0.45:
            cloud_regime = "montante_jusante"
            cloud_note = (
                f"Fluxo em 700 hPa ({s700:.0f} km/h de {compass_label(d700)} → para {compass_label(cloud_to_deg)}) "
                "acompanha o escoamento montante → jusante, podendo amplificar picos na confluência."
            )
        elif alignment <= -0.45:
            cloud_regime = "jusante_montante"
            cloud_note = (
                f"Fluxo em 700 hPa ({s700:.0f} km/h de {compass_label(d700)} → para {compass_label(cloud_to_deg)}) "
                "avança contra o escoamento (jusante → montante), tendendo a atenuar o pico simultâneo."
            )
        else:
            cloud_regime = "transversal"
            cloud_note = (
                f"Fluxo em 700 hPa ({s700:.0f} km/h de {compass_label(d700)} → para {compass_label(cloud_to_deg)}) "
                "cruza transversalmente os ramos Faria e Timbó."
            )

    # 3. Ascensão orográfica em baixos níveis (850 hPa ~1,5 km contra Maciço da Tijuca / Pretos Forros)
    orographic = False
    orographic_note = "Sem forçante orográfica expressiva em 850 hPa."
    if d850 is not None and s850 is not None and 90.0 <= (d850 % 360) <= 200.0 and s850 >= 15.0:
        orographic = True
        orographic_note = (
            f"Escoamento úmido em 850 hPa de {compass_label(d850)} ({s850:.0f} km/h) "
            "favorece ascensão orográfica na vertente da Serra dos Pretos Forros / Maciço da Tijuca."
        )

    return {
        "time": sample.get("time"),
        "surface": {
            "speed_kmh": s10,
            "gusts_kmh": g10,
            "from_deg": d10,
            "from_cardinal": compass_label(d10),
            "pressure_hpa": pmsl,
        },
        "level_850hpa": {
            "speed_kmh": s850,
            "from_deg": d850,
            "from_cardinal": compass_label(d850),
            "orographic_lift": orographic,
            "note": orographic_note,
        },
        "level_700hpa": {
            "speed_kmh": s700,
            "from_deg": d700,
            "from_cardinal": compass_label(d700),
            "to_deg": cloud_to_deg,
            "to_cardinal": compass_label(cloud_to_deg),
            "regime": cloud_regime,
            "note": cloud_note,
        },
        "bay_surge": {
            "risk": surge_risk,
            "note": surge_note,
        },
    }


def analyze_station_propagation(alerta_rio):
    """Compara chuva medida nos setores montante, médio e jusante da bacia."""
    stations = (alerta_rio or {}).get("stations") or []
    if not (alerta_rio or {}).get("fresh") or not stations:
        return {"active": False, "summary": "Sem telemetria recente para inferir distribuição espacial."}

    def sector_stats(ids):
        vals_15 = [s["mm_15m"] for s in stations if s["id"] in ids and s.get("mm_15m") is not None]
        vals_1h = [s["mm_1h"] for s in stations if s["id"] in ids and s.get("mm_1h") is not None]
        return {
            "max_15m": max(vals_15) if vals_15 else None,
            "max_1h": max(vals_1h) if vals_1h else None,
        }

    up = sector_stats(UPSTREAM_IDS)
    mid = sector_stats(MIDDLE_IDS)
    down = sector_stats(DOWNSTREAM_IDS)

    peaks = [
        ("cabeceiras (montante)", up["max_1h"] or 0.0, up["max_15m"] or 0.0),
        ("trecho médio", mid["max_1h"] or 0.0, mid["max_15m"] or 0.0),
        ("baixada/baía (jusante)", down["max_1h"] or 0.0, down["max_15m"] or 0.0),
    ]
    top_sector, top_1h, top_15m = max(peaks, key=lambda x: (x[2], x[1]))
    if top_1h < 0.2 and top_15m < 0.2:
        return {
            "active": False,
            "sectors": {"upstream": up, "middle": mid, "downstream": down},
            "summary": "Sem núcleo de chuva ativo nas estações da bacia.",
        }
    return {
        "active": True,
        "sectors": {"upstream": up, "middle": mid, "downstream": down},
        "summary": f"Chuva medida concentrada em {top_sector} (pico 15 min: {top_15m:.1f} mm · 1 h: {top_1h:.1f} mm).",
    }


def parse_wind_response(payload, now):
    """Extrai a hora atual e próximas 12 horas de vento em superfície e altitude do Open-Meteo."""
    hourly = payload.get("hourly") or {}
    times = hourly.get("time") or []
    if not times:
        raise ValueError("Resposta de vento sem série horária")

    now_hour = now.astimezone(timezone.utc).replace(minute=0, second=0, microsecond=0)
    parsed_times = [datetime.fromisoformat(t + "+00:00") for t in times]
    idx = min(range(len(parsed_times)), key=lambda i: abs((parsed_times[i] - now_hour).total_seconds()))

    fields = (
        "wind_speed_10m", "wind_direction_10m", "wind_gusts_10m", "pressure_msl",
        "wind_speed_850hPa", "wind_direction_850hPa",
        "wind_speed_700hPa", "wind_direction_700hPa",
    )

    def row_at(i):
        item = {"time": parsed_times[i].isoformat()}
        for f in fields:
            vals = hourly.get(f) or []
            item[f] = vals[i] if i < len(vals) else None
        return item

    current = analyze_wind_snapshot(row_at(idx))
    next_hours = [analyze_wind_snapshot(row_at(i)) for i in range(idx, min(idx + 13, len(parsed_times)))]
    return {
        "source": "Open-Meteo GFS · vento 10 m, 850 hPa e 700 hPa (modelo, não radar)",
        "url": "https://open-meteo.com/en/docs",
        "radars": [
            {"name": "Radar Sumaré · Alerta Rio", "url": RADAR_SUMARE},
            {"name": "Radar Mendanha · Alerta Rio", "url": RADAR_MENDANHA},
        ],
        "current": current,
        "next_hours": next_hours,
        "limitation": (
            "O vento em 700 hPa estima o fluxo diretor médio das nuvens por modelo numérico; "
            "a trajetória real de células convectivas deve ser conferida nos radares do Sumaré e Mendanha."
        ),
        "error": None,
    }


def fetch_wind(now):
    """Consulta vento de superfície e altitude no Open-Meteo para a região da bacia."""
    params = {
        "latitude": -22.875,
        "longitude": -43.248,
        "hourly": ",".join([
            "wind_speed_10m", "wind_direction_10m", "wind_gusts_10m", "pressure_msl",
            "wind_speed_850hPa", "wind_direction_850hPa",
            "wind_speed_700hPa", "wind_direction_700hPa",
        ]),
        "models": "gfs_seamless",
        "forecast_days": 2,
        "timezone": "GMT",
    }
    try:
        req = Request(WIND_URL + "?" + urlencode(params), headers={"User-Agent": "MonitorFariaTimbo/2.0"})
        with urlopen(req, timeout=12) as resp:
            return parse_wind_response(json.loads(resp.read().decode("utf-8", "replace")), now)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        return {
            "source": "Open-Meteo GFS · vento 10 m, 850 hPa e 700 hPa",
            "url": "https://open-meteo.com/en/docs",
            "radars": [
                {"name": "Radar Sumaré · Alerta Rio", "url": RADAR_SUMARE},
                {"name": "Radar Mendanha · Alerta Rio", "url": RADAR_MENDANHA},
            ],
            "current": None,
            "next_hours": [],
            "limitation": "Dados de vento indisponíveis nesta coleta.",
            "error": f"Vento indisponível ({exc})",
        }
