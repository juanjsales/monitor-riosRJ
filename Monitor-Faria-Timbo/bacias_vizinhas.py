"""Confirmadores regionais de bacias vizinhas (Maracanã/Mangue e Acari) + referência INEA."""
import json
import os
from urllib.request import Request, urlopen

INEA_PORTAL_URL = "https://alertadecheias.com.br"
INEA_GOV_URL = "http://alertadecheias.inea.rj.gov.br"

INEA_REFERENCE_STATIONS = [
    {
        "id": "sao_cristovao",
        "name": "São Cristóvão",
        "river": "Rio Maracanã",
        "basin": "Maracanã / Canal do Mangue",
        "lat": -22.905,
        "lon": -43.224,
        "role": (
            "Deságua na Baía de Guanabara logo ao sul do Canal do Cunha; "
            "ajuda a confirmar empilhamento/remanso estuarino sob vento S/SE e cheias vindas da Grande Tijuca."
        ),
        "portal_url": INEA_PORTAL_URL,
    },
    {
        "id": "guadalupe",
        "name": "Guadalupe",
        "river": "Rio Acari",
        "basin": "Rio Acari / Pavuna",
        "lat": -22.838,
        "lon": -43.374,
        "role": (
            "Referência de saturação regional e escoamento rápido na Zona Norte; "
            "confirma chuva organizada em escala supra-bacia."
        ),
        "portal_url": INEA_PORTAL_URL,
    },
]


def _group_max(stations, key):
    best_val, best_name = None, None
    for st in stations or []:
        val = st.get(key)
        if isinstance(val, (int, float)) and (best_val is None or val > best_val):
            best_val = float(val)
            best_name = st.get("name")
    return best_val, best_name


def _summarize_group(label, stations):
    m15, st15 = _group_max(stations, "mm_15m")
    m1h, st1h = _group_max(stations, "mm_1h")
    m24, st24 = _group_max(stations, "mm_24h")
    m96, st96 = _group_max(stations, "mm_96h")
    saturated = bool((m96 is not None and m96 >= 100.0) or (m24 is not None and m24 >= 50.0))
    heavy = bool((m1h is not None and m1h >= 25.1) or (m15 is not None and m15 >= 10.0))
    active = bool((m1h is not None and m1h >= 5.1) or (m15 is not None and m15 >= 3.0) or saturated)

    if m1h is None and m15 is None and m24 is None and m96 is None:
        status = "sem_dado"  # sem telemetria não é "normal"
    elif heavy:
        status = "critico"
    elif active:
        status = "elevado"
    else:
        status = "normal"

    return {
        "label": label,
        "station_count": len(stations or []),
        "max_15m": m15,
        "station_15m": st15,
        "max_1h": m1h,
        "station_1h": st1h,
        "max_24h": m24,
        "station_24h": st24,
        "max_96h": m96,
        "station_96h": st96,
        "saturated": saturated,
        "status": status,
    }


def parse_inea_feed(raw_payload):
    """Analisa resposta opcional estruturada (JSON) de estações fluviométricas do INEA."""
    data = json.loads(raw_payload) if isinstance(raw_payload, str) else raw_payload
    rows = data.get("stations", data) if isinstance(data, dict) else data
    if not isinstance(rows, list):
        return {}
    out = {}
    for item in rows:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or item.get("estacao") or "").lower()
        key = "sao_cristovao" if "crist" in name else ("guadalupe" if "guadalupe" in name or "acari" in name else None)
        if key:
            out[key] = {
                "level_m": item.get("level_m", item.get("nivel")),
                "status": str(item.get("status") or "normal").lower(),
                "reading_time": item.get("reading_time") or item.get("data"),
            }
    return out


def fetch_inea_optional():
    """Consulta feed JSON externo somente se INEA_FEED_URL estiver configurada no ambiente."""
    feed_url = os.environ.get("INEA_FEED_URL", "").strip()
    if not feed_url:
        return {"configured": False, "readings": {}, "error": None}
    try:
        req = Request(feed_url, headers={"User-Agent": "MonitorFariaTimbo/2.0"})
        with urlopen(req, timeout=10) as resp:
            readings = parse_inea_feed(resp.read().decode("utf-8", errors="replace"))
        return {"configured": True, "readings": readings, "error": None}
    except (OSError, ValueError, TypeError) as exc:
        return {"configured": True, "readings": {}, "error": str(exc)}


def evaluate_neighbor_basins(alerta_rio_data, wind_data=None, tide_info=None, inea_data=None):
    """Cruza bacias vizinhas (Maracanã/Mangue e Acari) com maré e vento como confirmadores regionais."""
    alerta_rio_data = alerta_rio_data if isinstance(alerta_rio_data, dict) else {}
    wind_data = wind_data if isinstance(wind_data, dict) else None
    tide_info = tide_info if isinstance(tide_info, dict) else {}
    inea_data = inea_data if isinstance(inea_data, dict) else {}
    regional = (alerta_rio_data or {}).get("regional_stations") or {}
    maracana = _summarize_group("Maracanã / Mangue (vizinha sul)", regional.get("maracana_mangue"))
    acari = _summarize_group("Acari / Zona Norte (vizinha norte)", regional.get("acari_zona_norte"))

    inea_readings = (inea_data or {}).get("readings") or {}
    stations_out = []
    inea_alert = False
    for ref in INEA_REFERENCE_STATIONS:
        live = inea_readings.get(ref["id"])
        st_status = (live or {}).get("status", "portal")
        if st_status in ("alerta", "atencao", "emergencia", "transbordo", "critico"):
            inea_alert = True
        stations_out.append({
            **ref,
            "level_m": (live or {}).get("level_m"),
            "status": st_status,
            "reading_time": (live or {}).get("reading_time"),
        })

    regional_saturation = bool(
        maracana["saturated"] or acari["saturated"] or maracana["status"] == "critico" or acari["status"] == "critico" or inea_alert
    )
    surge_risk = (((wind_data or {}).get("current") or {}).get("bay_surge") or {}).get("risk", "baixo")
    tide_phase = ((tide_info or {}).get("current") or {}).get("phase", "")
    tide_height = ((tide_info or {}).get("current") or {}).get("height_m")
    height_ok = isinstance(tide_height, (int, float)) and not isinstance(tide_height, bool)
    high_tide = "preamar" in tide_phase or (height_ok and tide_height >= 0.85)
    estuarine_confirm = bool(
        (surge_risk in ("alto", "moderado") or high_tide) and (maracana["status"] in ("elevado", "critico") or inea_alert)
    )

    notes = []
    if maracana["status"] in ("elevado", "critico"):
        notes.append(
            f"Bacia do Maracanã/Mangue com chuva/saturação ({maracana['max_1h'] or 0:.1f} mm/1 h em {maracana['station_1h'] or 'vizinha'})."
        )
    if acari["status"] in ("elevado", "critico"):
        notes.append(
            f"Bacia do Acari ativa na Zona Norte ({acari['max_1h'] or 0:.1f} mm/1 h em {acari['station_1h'] or 'vizinha'})."
        )
    if estuarine_confirm:
        notes.append("Condição estuarina favorável a remanso compartilhado entre São Cristóvão e Canal do Cunha.")
    if inea_alert:
        notes.append("Estação fluviométrica vizinha do INEA em nível elevado/alerta.")

    sem_telemetria = maracana["status"] == "sem_dado" and acari["status"] == "sem_dado"
    summary = (
        " ".join(notes)
        if notes
        else "Bacias vizinhas sem telemetria nesta coleta: nada a concluir sobre Maracanã/Mangue e Acari."
        if sem_telemetria
        else "Bacias vizinhas (Maracanã/Mangue e Acari) sem chuva intensa ou saturação regional no momento."
    )

    return {
        "source": "Sistema Alerta Rio (estações vizinhas) + Referência INEA Alerta de Cheias",
        "portal_url": INEA_PORTAL_URL,
        "gov_url": INEA_GOV_URL,
        "inea_live_configured": bool((inea_data or {}).get("configured")),
        "maracana_mangue": maracana,
        "acari_zona_norte": acari,
        "regional_saturation": regional_saturation,
        "estuarine_confirm": estuarine_confirm,
        "inea_alert": inea_alert,
        "inea_stations": stations_out,
        "summary": summary,
        "limitation": (
            "Bacias vizinhas atuam como confirmadoras de remanso na Baía e saturação regional; "
            "calhas distintas (Maracanã/Acari) e pancadas isoladas impedem usar essas leituras como medida direta do leito do Faria–Timbó."
        ),
    }
