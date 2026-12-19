"""Leituras em tempo real do Sistema Alerta Rio (Geo-Rio / COR)."""
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
import json
import math
import time
from urllib.error import HTTPError
from urllib.request import Request, urlopen

MC_URL = "https://alertario.rio.rj.gov.br/upload/Mapa/mc.json"
SITUACAO_URL = "https://alertario.rio.rj.gov.br/upload/SituacaoAtual.html"
TABELA_URL = "https://alertario.rio.rj.gov.br/tabela-de-dados/"
BRT = timezone(timedelta(hours=-3))

# Estações na bacia Faria-Timbó / Canal do Cunha / Fundão e entorno imediato.
BASIN_STATIONS = {
    "13": ("Piedade", "Faria · vertente Pretos Forros"),
    "23": ("Grande Méier", "Méier / Jacaré"),
    "10": ("Madureira", "Entorno oeste · Juramento"),
    "11": ("Irajá", "Entorno noroeste · Timbó"),
    "9": ("Penha", "Entorno norte · Guanabara"),
    "8": ("Ilha do Governador", "Canal do Fundão · Guanabara"),
    "32": ("São Cristóvão", "Entorno sul · Canal do Cunha"),
    "7": ("Grajaú", "Cabeceira Jacaré · Tijuca"),
    "33": ("Tijuca/Muda", "Referência Maciço da Tijuca"),
}

RAIN_CLASSES = (
    (50.1, "Muito Forte", "muito-forte"),
    (25.1, "Forte", "forte"),
    (5.1, "Moderada", "moderada"),
    (0.2, "Fraca", "fraca"),
)


def classify_rain_1h(mm_1h):
    """Classifica chuva horária conforme critérios oficiais do Sistema Alerta Rio."""
    if mm_1h is None or not math.isfinite(mm_1h) or mm_1h < 0:
        return {"label": "Sem leitura", "code": "missing"}
    for threshold, label, code in RAIN_CLASSES:
        if mm_1h >= threshold:
            return {"label": label, "code": code}
    return {"label": "Sem chuva", "code": "seco"}


def _parse_br_float(value):
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value) if math.isfinite(value) and value >= 0 else None
    text = str(value).strip().upper()
    if not text or text in {"ND", "-", "—", "NULL", "NA"}:
        return None
    try:
        parsed = float(text.replace(",", "."))
    except ValueError:
        return None
    return parsed if math.isfinite(parsed) and parsed >= 0 else None


# Grupos de estações de bacias vizinhas para confirmação regional (Maracanã/Mangue e Acari).
NEIGHBOR_GROUPS = {
    "maracana_mangue": ("Tijuca", "Alto da Boa Vista", "Santa Teresa", "Saúde", "São Cristóvão", "Grajaú"),
    "acari_zona_norte": ("Irajá", "Madureira", "Anchieta", "Penha", "Bangu"),
}


def _parse_brt_stamp(text, fmt):
    return datetime.strptime(text.strip(), fmt).replace(tzinfo=BRT)


def _parse_station_row(station_id, row, published, fallback_name=None, role=None):
    reading_str = row.get("horaLeitura")
    reading_time = _parse_brt_stamp(reading_str, "%d/%m/%Y - %H:%M") if reading_str else published
    mm_1h = _parse_br_float(row.get("ch01h"))
    return {
        "id": str(station_id),
        "name": row.get("name") or fallback_name or str(station_id),
        "role": role,
        "lat": row.get("lat"),
        "lon": row.get("long"),
        "reading_time": reading_time.isoformat(),
        "mm_5m": _parse_br_float(row.get("ch05m")),
        "mm_10m": _parse_br_float(row.get("ch10m")),
        "mm_15m": _parse_br_float(row.get("ch15m")),
        "mm_1h": mm_1h,
        "mm_4h": _parse_br_float(row.get("ch04h")),
        "mm_24h": _parse_br_float(row.get("ch24h")),
        "mm_96h": _parse_br_float(row.get("ch96h")),
        "mm_month": _parse_br_float(row.get("mes")),
        "intensity": classify_rain_1h(mm_1h),
    }


def parse_mc_json(raw_text, now):
    """Converte mc.json do Alerta Rio em leituras validadas com janela de frescor."""
    payload = json.loads(raw_text)
    if not isinstance(payload, dict) or "data" not in payload:
        raise ValueError("Formato inesperado no mc.json do Alerta Rio")
    published = _parse_brt_stamp(payload["data"]["data"], "%H:%M - %d/%m/%Y")
    fresh = -timedelta(minutes=5) <= now.astimezone(BRT) - published <= timedelta(minutes=30)

    stations = []
    for station_id, (fallback_name, role) in BASIN_STATIONS.items():
        row = payload.get(station_id)
        if isinstance(row, dict):
            stations.append(_parse_station_row(station_id, row, published, fallback_name, role))

    regional_stations = {}
    for group_key, names in NEIGHBOR_GROUPS.items():
        lowered = tuple(n.lower() for n in names)
        matched = []
        for sid, row in payload.items():
            if sid == "data" or not isinstance(row, dict):
                continue
            st_name = (row.get("name") or "").strip()
            if any(st_name.lower().startswith(prefix) for prefix in lowered):
                matched.append(_parse_station_row(sid, row, published, role=group_key))
        regional_stations[group_key] = matched

    return {
        "source": "Sistema Alerta Rio · Geo-Rio / COR",
        "url": TABELA_URL,
        "feed_url": MC_URL,
        "published": published.isoformat(),
        "fresh": fresh,
        "stations": stations,
        "regional_stations": regional_stations,
        "error": None if fresh else "Publicação do Alerta Rio com atraso superior a 30 min",
    }


class _TableParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.in_tbody = False
        self.in_cell = False
        self.rows = []
        self.current_row = []
        self.current_cell = []

    def handle_starttag(self, tag, attrs):
        if tag == "tbody":
            self.in_tbody = True
        elif self.in_tbody and tag == "tr":
            self.current_row = []
        elif self.in_tbody and tag in ("td", "th"):
            self.in_cell = True
            self.current_cell = []

    def handle_endtag(self, tag):
        if tag == "tbody":
            self.in_tbody = False
        elif self.in_tbody and tag in ("td", "th"):
            self.in_cell = False
            self.current_row.append(" ".join("".join(self.current_cell).split()))
        elif self.in_tbody and tag == "tr" and self.current_row:
            self.rows.append(self.current_row)

    def handle_data(self, data):
        if self.in_cell:
            self.current_cell.append(data)


def parse_landslide_html(html_text):
    """Extrai a probabilidade de escorregamento por macrobacia de SituacaoAtual.html."""
    parser = _TableParser()
    parser.feed(html_text)
    basins = {}
    for row in parser.rows:
        if len(row) >= 2:
            basins[row[0]] = row[1]
    if not basins:
        raise ValueError("Tabela de probabilidade de escorregamento vazia")
    return {
        "source": "Sistema Alerta Rio · Probabilidade de Escorregamento",
        "url": SITUACAO_URL,
        "guanabara": basins.get("Baía de Guanabara"),
        "basins": basins,
        "error": None,
    }


BROWSER_HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "pt-BR,pt;q=0.9",
    "Referer": "https://alertario.rio.rj.gov.br/",
}


def _fetch_text(url, attempts=3, sleep=time.sleep):
    """Busca com novas tentativas; devolve (texto, diagnóstico curto).

    A partir do runner do GitHub o Alerta Rio responde não-JSON em ~76% das
    coletas (medido em 19/12/2026). Retry com headers de navegador reduz a
    falha e o diagnóstico (status/tipo, sem corpo) diz se é bloqueio.
    """
    diagnostic = {"attempts": 0, "http_status": None, "content_type": None}
    last_exc = None
    for attempt in range(attempts):
        diagnostic["attempts"] = attempt + 1
        if attempt:
            sleep(attempt)  # backoff curto: 1s, 2s
        try:
            req = Request(url, headers=BROWSER_HEADERS)
            with urlopen(req, timeout=12) as resp:
                diagnostic["http_status"] = getattr(resp, "status", None)
                headers = getattr(resp, "headers", None)
                diagnostic["content_type"] = headers.get_content_type() if headers else None
                return resp.read().decode("utf-8", "replace"), diagnostic
        except HTTPError as exc:
            diagnostic["http_status"] = exc.code
            diagnostic["content_type"] = exc.headers.get_content_type() if exc.headers else None
            last_exc = exc
        except OSError as exc:
            last_exc = exc
    last_exc.diagnostic = diagnostic
    raise last_exc


def fetch_alerta_rio(now):
    """Coleta chuvas em tempo real e risco geológico do Alerta Rio."""
    diagnostic = None
    try:
        text, diagnostic = _fetch_text(MC_URL)
        rain = parse_mc_json(text, now)
        rain["diagnostic"] = diagnostic
    except (OSError, ValueError, KeyError, TypeError) as exc:
        rain = {
            "source": "Sistema Alerta Rio · Geo-Rio / COR",
            "url": TABELA_URL,
            "feed_url": MC_URL,
            "published": None,
            "fresh": False,
            "stations": [],
            "error": f"Leituras do Alerta Rio indisponíveis ({exc})",
            "diagnostic": diagnostic or getattr(exc, "diagnostic", None),
        }

    try:
        text, _ = _fetch_text(SITUACAO_URL, attempts=2)
        landslide = parse_landslide_html(text)
    except (OSError, ValueError, KeyError, TypeError):
        landslide = {
            "source": "Sistema Alerta Rio · Probabilidade de Escorregamento",
            "url": SITUACAO_URL,
            "guanabara": None,
            "basins": {},
            "error": "Situação de escorregamento indisponível",
        }

    rain["landslide"] = landslide
    return rain
