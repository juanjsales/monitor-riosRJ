"""Painel local do Faria-Timbó, usando somente a biblioteca padrão."""
import argparse
from contextlib import closing
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import sqlite3
import sys
import time
import threading
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen
import webbrowser
from xml.etree import ElementTree
from avaliacao_medida import evaluate_measured
from calibracao import backfill as backfill_calibration
from calibracao import ensure_tables as ensure_calibration_tables
from calibracao import rebuild_episodes, record_sample
from previos import HOUR, HORIZON, evaluate, evaluate_realtime, forecast_frames, series
from cartografia import orient_map
from mares import TIDES_PATH, tide_state, tide_window

ROOT = Path(__file__).resolve().parent
CASE = ROOT / "fevereiro-2024.json"
MAP = ROOT / "hidrografia.json"
DISTRICTS = ROOT / "bairros.json"
TIDES = TIDES_PATH
REFS = ROOT / "referencias.json"
DATABASE = ROOT / "historico.db"
RETENTION_DAYS = 30
NORMAL_INTERVAL = 300
ALERT_INTERVAL = 120
UTC = timezone.utc
RIO_CASE = timezone(timedelta(hours=-3))
DAY = datetime(2024, 2, 4, tzinfo=RIO_CASE)
POINTS = [
    ("agua-santa", "Água Santa", "Faria", -22.913, -43.310),
    ("piedade", "Piedade", "Faria", -22.893, -43.307),
    ("pilares", "Pilares", "Faria", -22.878, -43.293),
    ("cavalcanti", "Cavalcanti", "Timbó", -22.872, -43.318),
    ("tomas-coelho", "Tomás Coelho", "Timbó", -22.868, -43.307),
    ("engenho-da-rainha", "Engenho da Rainha", "Timbó", -22.863, -43.296),
    ("inhauma", "Inhaúma", "Trecho baixo", -22.872, -43.281),
    ("higienopolis", "Higienópolis", "Trecho baixo", -22.866, -43.266),
    ("bonsucesso", "Bonsucesso", "Trecho baixo", -22.861, -43.255),
    ("manguinhos", "Manguinhos", "Trecho baixo", -22.875, -43.248),
]
COR = "https://cor.rio/municipio-do-rio-entrou-no-estagio-3-as-18h35-deste-domingo-04-02-2024/"
HYDRO = "https://pgeo3.rio.rj.gov.br/arcgis/rest/services/Meio_Ambiente/Hidrografia/MapServer/0"
BAIRROS = "https://pgeo3.rio.rj.gov.br/arcgis/rest/services/Censo/Limites_administrativos_Censo_2022/MapServer/2"
CPTEC_FORECAST = "https://servicos.cptec.inpe.br/XML/cidade/7dias/241/previsao.xml"
CPTEC_CONDITIONS = {
    "ec": "Encoberto com chuvas isoladas", "ci": "Chuvas isoladas", "c": "Chuva",
    "in": "Tempo instável", "pp": "Possibilidade de pancadas",
    "cm": "Chuva pela manhã", "cn": "Chuva à noite", "ct": "Chuva à tarde",
    "pt": "Pancadas à tarde", "pm": "Pancadas pela manhã", "pnt": "Pancadas à noite",
    "np": "Nublado com pancadas", "pc": "Pancadas de chuva", "pn": "Parcialmente nublado",
    "cv": "Chuvisco", "ch": "Chuvoso", "t": "Tempestade", "ps": "Predomínio de sol",
    "e": "Encoberto", "n": "Nublado", "cl": "Céu claro", "nv": "Nevoeiro",
    "g": "Geada", "ne": "Neve", "psc": "Possibilidade de chuva",
    "pcm": "Possibilidade de chuva pela manhã", "pct": "Possibilidade de chuva à tarde",
    "pcn": "Possibilidade de chuva à noite", "npt": "Nublado com pancadas à tarde",
    "npn": "Nublado com pancadas à noite", "npm": "Nublado com pancadas pela manhã",
    "ncn": "Nublado com possível chuva à noite", "nct": "Nublado com possível chuva à tarde",
    "ncm": "Nublado com possível chuva pela manhã", "npp": "Nublado com possibilidade de chuva",
    "vn": "Variação de nebulosidade", "ppn": "Possíveis pancadas à noite",
    "ppt": "Possíveis pancadas à tarde", "ppm": "Possíveis pancadas pela manhã",
}


def cptec_condition(xml, today, day):
    city = ElementTree.fromstring(xml)
    if city.tag != "cidade" or city.findtext("nome") != "Rio de Janeiro" or city.findtext("uf") != "RJ":
        return None
    updated = city.findtext("atualizacao", "")
    if updated not in (today.isoformat(), (today - timedelta(days=1)).isoformat()):
        return None
    for forecast in city.findall("previsao"):
        if forecast.findtext("dia") == day.isoformat():
            return CPTEC_CONDITIONS.get(forecast.findtext("tempo", "").strip().lower())
    return None


def fetch_cptec_condition(today, day):
    try:
        request = Request(CPTEC_FORECAST, headers={"User-Agent": "MonitorFariaTimbo/1.0"})
        with urlopen(request, timeout=6) as response:
            return cptec_condition(response.read(64 * 1024), today, day)
    except (OSError, ValueError, ElementTree.ParseError):
        return None


def daily_forecast_comparison(day_start, samples, condition):
    totals = {}
    for point, readings in zip(POINTS, samples, strict=True):
        hours = [readings.get(day_start + hour * HOUR) for hour in range(1, 25)]
        totals[point[0]] = round(sum(hours), 2) if None not in hours else None
    return {"day": day_start.date().isoformat(), "cptec_condition": condition, "gfs_mm": totals}


def get_json(url, params, attempts=3, sleep=time.sleep):
    """Consulta JSON com novas tentativas curtas antes de desistir."""
    last_exc = None
    for attempt in range(attempts):
        if attempt:
            sleep(attempt)
        try:
            request = Request(url + "?" + urlencode(params), headers={"User-Agent": "MonitorFariaTimbo/1.0"})
            with urlopen(request, timeout=15) as response:
                data = json.load(response)
            if isinstance(data, dict) and "error" in data:
                raise ValueError(str(data["error"]))
            return data
        except (OSError, ValueError) as exc:
            last_exc = exc
    raise last_exc


def _safe_result(future, default, name):
    """Fonte que quebra vira ausência rotulada, nunca morte da coleta."""
    try:
        return future.result()
    except Exception as exc:
        print(f"Fonte {name} falhou: {type(exc).__name__}: {exc}", file=sys.stderr)
        return default


def _forecast_samples(future):
    """Amostras da previsão ou vazio rotulado: coleta publica sem previsão."""
    try:
        return [point_samples(item) for item in future.result()], None
    except Exception as exc:
        print(f"Previsão Open-Meteo falhou: {type(exc).__name__}: {exc}", file=sys.stderr)
        return [{} for _ in POINTS], f"Previsão indisponível nesta coleta ({type(exc).__name__})"


def point_parameters(variable):
    return {
        "latitude": ",".join(str(point[3]) for point in POINTS),
        "longitude": ",".join(str(point[4]) for point in POINTS),
        "hourly": variable, "timezone": "GMT",
    }


def precipitation(historical):
    url = ("https://archive-api.open-meteo.com/v1/archive" if historical
           else "https://api.open-meteo.com/v1/forecast")
    params = point_parameters("precipitation")
    if historical:
        params.update(start_date="2024-02-03", end_date="2024-02-05", models="era5")
    else:
        params.update(past_days=2, forecast_days=3, models="gfs_seamless")
    data = get_json(url, params)
    if not isinstance(data, list) or len(data) != len(POINTS):
        raise ValueError("Quantidade inesperada de pontos do Open-Meteo")
    return data


def point_samples(dataset):
    return series(dataset, "precipitation")


def readings_at(data, end):
    values = [data.get(end - timedelta(hours=offset)) for offset in range(24)]
    return [
        round(sum(values[:size]), 3) if all(value is not None for value in values[:size]) else None
        for size in (1, 3, 24)
    ]


def download_case():
    series = [point_samples(item) for item in precipitation(historical=True)]
    if not any(series):
        raise ValueError("Open-Meteo não retornou precipitação para o episódio")
    frames = []
    for hour in range(25):
        end = (DAY + timedelta(hours=hour)).astimezone(UTC)
        frames.append({
            "end": end.isoformat(),
            "points": {point[0]: readings_at(samples, end) for point, samples in zip(POINTS, series)},
        })
    payload = {
        "source": "Open-Meteo · reanálise ERA5",
        "url": "https://open-meteo.com/en/docs/historical-weather-api",
        "frames": frames,
        "audit": {
            "point": "manguinhos", "end": frames[21]["end"],
            "samples": {stamp.isoformat(): value for stamp, value in series[-1].items()},
        },
    }
    CASE.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")


def download_map():
    names = ("FARIA", "RIO TIMBO", "RIO JACARE (MANGUINHOS)", "CANAL DO CUNHA",
             "CANAL DO FUND", "RIO DOS FRANGOS", "RIO FALEIRO", "CANAL DE MANGUINHOS", "RIO MEIER")
    result = get_json(HYDRO + "/query", {
        "where": "1=1", "geometry": "-43.365,-22.95,-43.217,-22.845",
        "geometryType": "esriGeometryEnvelope", "inSR": 4326, "outSR": 4326,
        "spatialRel": "esriSpatialRelIntersects",
        "outFields": "nom_hidro,coberto,hidro_foz,cod_hidro", "f": "geojson",
        "geometryPrecision": 6,
    })
    if result.get("type") != "FeatureCollection" or not result.get("features"):
        raise ValueError("A camada municipal não retornou geometria")
    if result.get("exceededTransferLimit"):
        raise ValueError("O recorte excede o limite da consulta municipal")
    features = result["features"]
    selected = [feature for feature in features
                if (feature["properties"].get("nom_hidro") or "").upper() != "RIO TIMBO SUPERIOR"
                and any(name in (feature["properties"].get("nom_hidro") or "").upper() for name in names)]
    codes = {feature["properties"].get("cod_hidro") for feature in selected} - {None, ""}
    while True:
        additions = {feature["properties"].get("cod_hidro") for feature in features
                     if feature["properties"].get("hidro_foz") in codes} - codes - {None, ""}
        if not additions:
            break
        codes.update(additions)
    result["features"] = [feature for feature in features
                          if feature in selected or feature["properties"].get("cod_hidro") in codes]
    MAP.write_text(json.dumps(orient_map(result), ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"Camada municipal: {len(result['features'])} feições")


def download_districts():
    result = get_json(BAIRROS + "/query", {
        "where": "1=1", "geometry": "-43.365,-22.96,-43.08,-22.775",
        "geometryType": "esriGeometryEnvelope", "inSR": 4326, "outSR": 4326,
        "spatialRel": "esriSpatialRelIntersects", "outFields": "nome",
        "f": "geojson", "geometryPrecision": 5, "maxAllowableOffset": 0.00012,
    })
    if result.get("type") != "FeatureCollection" or not result.get("features"):
        raise ValueError("A camada de bairros não retornou geometria")
    DISTRICTS.write_text(json.dumps(result, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")


def short_models():
    """Consulta comparativa curta (GFS vs ICON) e sub-horária interpolada para Manguinhos."""
    try:
        data = get_json("https://api.open-meteo.com/v1/forecast", {
            "latitude": -22.875,
            "longitude": -43.248,
            "hourly": "precipitation",
            "minutely_15": "precipitation",
            "models": "gfs_seamless,icon_seamless",
            "forecast_days": 2,
            "timezone": "GMT",
        })
        return {
            "source": "Open-Meteo · GFS + ICON (minutely_15 é interpolação de modelo global, não radar)",
            "url": "https://open-meteo.com/en/docs",
            "hourly": data.get("hourly", {}),
            "minutely_15": data.get("minutely_15", {}),
            "error": None,
        }
    except (OSError, ValueError, KeyError, TypeError):
        return {"error": "Comparativo multi-modelo indisponível"}


def init_db():
    connection = sqlite3.connect(DATABASE, timeout=10)
    with closing(connection), connection:
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("CREATE TABLE IF NOT EXISTS coletas (captured TEXT PRIMARY KEY, payload TEXT NOT NULL)")
        connection.execute("CREATE TABLE IF NOT EXISTS previos (preamar TEXT PRIMARY KEY, captured TEXT NOT NULL, payload TEXT NOT NULL)")
        connection.execute(
            "CREATE TABLE IF NOT EXISTS estacoes_medidas ("
            "source TEXT NOT NULL, station_id TEXT NOT NULL, reading_time TEXT NOT NULL, "
            "captured TEXT NOT NULL, mm_5m REAL, mm_15m REAL, mm_1h REAL, mm_4h REAL, mm_24h REAL, mm_96h REAL, "
            "PRIMARY KEY (source, station_id, reading_time))"
        )
        ensure_calibration_tables(connection)


def database():
    return sqlite3.connect(DATABASE, timeout=10)


def ultimos_bons(anterior, atual, captured):
    """Último dado bom de cada fonte, carregado de coleta em coleta.

    Pedido de Juan (19/12/2026): quando uma fonte para, o dashboard mantém
    o último valor com selo de idade, nunca tela vazia. O registro viaja
    dentro do próprio payload porque a base publicada guarda só a coleta
    mais recente. Dado velho é só exibição rotulada: nunca entra no aviso
    como se fosse leitura atual.
    """
    if not isinstance(anterior, dict):
        anterior = {}
    if not isinstance(atual, dict):
        atual = {}
    bons = dict(anterior.get("ultimos_bons") or {}) if isinstance(anterior.get("ultimos_bons"), dict) else {}
    em = captured.isoformat() if hasattr(captured, "isoformat") else str(captured)
    ar = atual.get("alerta_rio") if isinstance(atual.get("alerta_rio"), dict) else {}
    stations = [st for st in ar.get("stations") or [] if isinstance(st, dict) and st.get("mm_1h") is not None]
    if ar.get("fresh") and stations:
        top = max(stations, key=lambda st: st["mm_1h"])
        bons["chuva_medida"] = {"mm_1h": top["mm_1h"], "estacao": top.get("name"),
                                "em": ar.get("published") or em, "stations": stations}
    cem = atual.get("measured") if isinstance(atual.get("measured"), dict) else {}
    entries = [e for e in cem.get("entries") or [] if isinstance(e, dict) and e.get("mm") is not None]
    if cem.get("fresh") and entries:
        top = max(entries, key=lambda e: e["mm"])
        bons["cemaden"] = {"mm_24h": top["mm"], "estacao": top.get("name"),
                           "em": cem.get("published") or em}
    cor = atual.get("cor_stage") if isinstance(atual.get("cor_stage"), dict) else {}
    if cor.get("stage"):
        bons["cor"] = {"stage": cor["stage"], "id": cor.get("id"),
                       "since": cor.get("since"), "em": em}
    _ts = atual.get("tide_state") if isinstance(atual.get("tide_state"), dict) else {}
    tide = _ts.get("current") if isinstance(_ts.get("current"), dict) else {}
    if tide.get("height_m") is not None:
        bons["mare"] = {"height_m": tide["height_m"], "phase": tide.get("phase"),
                        "next": tide.get("next"), "em": tide.get("time") or em}
    _wind = atual.get("wind") if isinstance(atual.get("wind"), dict) else {}
    _wcur = _wind.get("current") if isinstance(_wind.get("current"), dict) else {}
    surf = _wcur.get("surface") if isinstance(_wcur.get("surface"), dict) else {}
    if surf.get("speed_kmh") is not None:
        bons["vento"] = {"speed_kmh": surf["speed_kmh"], "gusts_kmh": surf.get("gusts_kmh"),
                         "from_cardinal": surf.get("from_cardinal"),
                         "em": _wcur.get("time") or em}
    hydro = atual.get("hydrology") if isinstance(atual.get("hydrology"), dict) else {}
    risk = hydro.get("flood_risk") if isinstance(hydro.get("flood_risk"), dict) else {}
    if hydro.get("available") and risk.get("risk_class"):
        bons["risco_cheia"] = {"risk_class": risk["risk_class"],
                               "load_ratio": risk.get("load_ratio"),
                               "base": "chuva medida", "em": em}
    # Risco previsto fica em chave própria: nunca sobrescreve o último
    # risco medido nem troca a base em silêncio quando a fonte cai.
    _hf = atual.get("hydrology_forecast") if isinstance(atual.get("hydrology_forecast"), dict) else {}
    fr = _hf.get("forecast_risk") if isinstance(_hf.get("forecast_risk"), dict) else {}
    if fr.get("risk_class"):
        bons["risco_previsto"] = {"risk_class": fr["risk_class"],
                                  "load_ratio": fr.get("load_ratio"),
                                  "base": "chuva prevista", "em": em}
    _mc = atual.get("models_compare") if isinstance(atual.get("models_compare"), dict) else {}
    mc = _mc.get("hourly") if isinstance(_mc.get("hourly"), dict) else {}
    times = mc.get("time") or []
    if times:
        hora = em[:13] + ":00"
        i = times.index(hora) if hora in times else len(times) - 1
        gfs = (mc.get("precipitation_gfs_seamless") or [None] * len(times))[i]
        icon = (mc.get("precipitation_icon_seamless") or [None] * len(times))[i]
        if gfs is not None or icon is not None:
            bons["chuva_prevista"] = {"gfs_mm_1h": gfs, "icon_mm_1h": icon, "em": em}
    return bons


def _payload_anterior():
    try:
        with closing(database()) as connection:
            row = connection.execute(
                "SELECT payload FROM coletas ORDER BY captured DESC LIMIT 1").fetchone()
        return json.loads(row[0]) if row else None
    except (sqlite3.Error, ValueError, TypeError):
        return None


def collect(*, compare_rain_sources=False):
    from alerta_rio import fetch_alerta_rio
    from bacias_vizinhas import evaluate_neighbor_basins, fetch_inea_optional
    from cor_status import fetch_cor_stage
    from hidrologia import evaluate_forecast_hydrology, evaluate_hydrology
    from medicoes import fetch_hourly, fetch_observed
    from vento import analyze_station_propagation, fetch_wind

    init_db()
    captured = datetime.now(UTC)
    end = captured.replace(minute=0, second=0, microsecond=0)
    rio_today = captured.astimezone(RIO_CASE).date()
    tomorrow = rio_today + timedelta(days=1)
    day_start = datetime.combine(tomorrow, datetime.min.time(), tzinfo=RIO_CASE)
    with ThreadPoolExecutor(max_workers=8) as pool:
        observed_fut = pool.submit(fetch_observed, captured)
        alerta_fut = pool.submit(fetch_alerta_rio, captured)
        cor_fut = pool.submit(fetch_cor_stage)
        short_fut = pool.submit(short_models)
        wind_fut = pool.submit(fetch_wind, captured)
        inea_fut = pool.submit(fetch_inea_optional)
        forecast_fut = pool.submit(precipitation, False)
        cptec_fut = pool.submit(fetch_cptec_condition, rio_today, tomorrow)
        alerta_rio = _safe_result(alerta_fut, {
            "source": "Sistema Alerta Rio · Geo-Rio / COR", "published": None,
            "fresh": False, "stations": [], "regional_stations": {},
            "error": "Leituras do Alerta Rio indisponíveis",
        }, "alerta_rio")
        has_recent_rain = alerta_rio.get("fresh") and any(
            station.get("mm_15m") is not None or station.get("mm_1h") is not None
            for station in alerta_rio.get("stations", [])
        )
        cemaden_hourly_fut = None
        if compare_rain_sources or not has_recent_rain:
            cemaden_hourly_fut = pool.submit(fetch_hourly, captured, completed_only=has_recent_rain)
        samples, forecast_error = _forecast_samples(forecast_fut)
        measured = _safe_result(observed_fut, {"fresh": False, "entries": [], "error": "Cemaden indisponível"}, "cemaden")
        cemaden_hourly = _safe_result(cemaden_hourly_fut, [], "cemaden_horario") if cemaden_hourly_fut else []
        cor_stage = _safe_result(cor_fut, {"id": None, "stage": None, "error": "Estágio do COR indisponível"}, "cor")
        short_cmp = _safe_result(short_fut, {"error": "Comparativo multi-modelo indisponível"}, "modelos")
        wind = _safe_result(wind_fut, None, "vento")
        inea_data = _safe_result(inea_fut, None, "inea")
        comparison = daily_forecast_comparison(day_start, samples, _safe_result(cptec_fut, None, "cptec"))

    complete_hours = end + HOUR
    if captured != end:
        complete_hours += HOUR
    frames = forecast_frames(
        POINTS, [{stamp: amount for stamp, amount in point.items() if stamp >= complete_hours}
                 for point in samples], end + HOUR, end + HORIZON)
    tides, coverage, tide_source = tide_window(captured)
    tide_now = tide_state(captured)
    silent = evaluate(frames, POINTS, tides, captured, coverage)
    propagation = analyze_station_propagation(alerta_rio)
    neighbors = evaluate_neighbor_basins(alerta_rio, wind_data=wind, tide_info=tide_now, inea_data=inea_data)
    hydrology = evaluate_hydrology(alerta_rio, tide_now, wind_data=wind, cor_stage=cor_stage, neighbors=neighbors)
    # Previsão entra no aviso integrado só como antecipação rotulada:
    # nunca vira aviso sozinha e nunca rebaixa oficial nem medição.
    try:
        hydrology_forecast = evaluate_forecast_hydrology(
            {point[0]: item for point, item in zip(POINTS, samples, strict=True)}, end, tide_now, wind)
    except Exception as exc:
        print(f"Estimativa por previsão falhou: {type(exc).__name__}", file=sys.stderr)
        hydrology_forecast = {"schema": 1, "available": False,
                              "reason": forecast_error or "Falha interna no cálculo da previsão."}
    anterior = _payload_anterior()
    if not cor_stage.get("stage"):
        # COR fora do ar não rebaixa aviso oficial: segura o último estágio
        # por até 2 h, rotulado como mantido.
        ub_cor = ((anterior or {}).get("ultimos_bons") or {}).get("cor") or {}
        try:
            idade_cor = (captured - datetime.fromisoformat(str(ub_cor.get("em")).replace("Z", "+00:00"))).total_seconds() / 60
        except (ValueError, TypeError):
            idade_cor = None
        if ub_cor.get("stage") and idade_cor is not None and idade_cor <= 120:
            cor_stage = {"id": ub_cor.get("id"), "stage": ub_cor["stage"],
                         "since": ub_cor.get("since"), "message": "", "message2": "",
                         "mantido": True, "mantido_idade_min": round(idade_cor),
                         "error": "Estágio do COR mantido da última leitura, fonte fora do ar"}
    realtime = evaluate_realtime(
        alerta_rio, measured, tide_now, tides, silent, cor_stage, captured,
        cemaden_hourly=cemaden_hourly, hydrology_forecast=hydrology_forecast,
        models_compare=short_cmp,
        wind_data=wind, propagation=propagation, neighbors=neighbors, hydrology=hydrology,
    )

    payload = {
        "captured": captured.isoformat(), "end": end.isoformat(),
        "source": "Open-Meteo · estimativa de modelo",
        "url": "https://open-meteo.com/en/docs",
        "points": {
            point[0]: readings_at(item, end)
            for point, item in zip(POINTS, samples, strict=True)
        },
        "forecast": frames, "forecast_error": forecast_error, "models_compare": short_cmp,
        "daily_forecast_comparison": comparison,
        "measured": measured, "cemaden_hourly": cemaden_hourly, "alerta_rio": alerta_rio, "cor_stage": cor_stage,
        "wind": wind, "propagation": propagation, "neighbors": neighbors, "hydrology": hydrology,
        "hydrology_forecast": hydrology_forecast,
        "tides": tides, "tide_state": tide_now,
        "tide_source": tide_source, "silent": silent, "realtime": realtime,
    }
    from previos import aplicar_histerese
    payload["realtime"] = aplicar_histerese(realtime, anterior, captured)
    payload["ultimos_bons"] = ultimos_bons(anterior, payload, captured)
    cutoff = (captured - timedelta(days=RETENTION_DAYS)).isoformat()
    station_rows = [
        ("alerta_rio", st["id"], st["reading_time"], payload["captured"],
         st["mm_5m"], st["mm_15m"], st["mm_1h"], st["mm_4h"], st["mm_24h"], st["mm_96h"])
        for st in alerta_rio.get("stations", [])
    ]
    if measured.get("fresh") and measured.get("published"):
        station_rows.extend([
            ("cemaden", entry["code"], measured["published"], payload["captured"],
             None, None, None, None, entry["mm"], None)
            for entry in measured.get("entries", [])
        ])
    station_rows.extend(
        ("cemaden_horario", entry["code"], entry["end"], payload["captured"],
         None, None, entry["mm_1h"], None, None, None)
        for entry in cemaden_hourly if datetime.fromisoformat(entry["end"]) < end
    )

    with closing(database()) as connection, connection:
        connection.execute("INSERT INTO coletas VALUES (?, ?)", (payload["captured"], json.dumps(payload)))
        connection.execute("DELETE FROM coletas WHERE captured < ?", (cutoff,))
        connection.executemany(
            "INSERT OR IGNORE INTO estacoes_medidas VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            station_rows,
        )
        connection.executemany("INSERT OR IGNORE INTO previos VALUES (?, ?, ?)", [
            (match["tide"]["time"], payload["captured"],
             json.dumps({"coincidencia": match, "chuva_medida": measured, "alerta_rio": alerta_rio}))
            for match in silent["matches"]
        ])
        # Registro compacto para calibração: sem expiração, ao contrário de coletas
        backfill_calibration(connection)
        record_sample(connection, payload)
        rebuild_episodes(connection)
    return payload


def _enrich_live_payload(live):
    """Completa snapshots antigos do SQLite com campos atuais (vizinhas, hidrologia, certeza)."""
    if not isinstance(live, dict):
        return live
    ar = live.get("alerta_rio")
    ar = ar if isinstance(ar, dict) else None
    tide_now = live.get("tide_state")
    tide_now = tide_now if isinstance(tide_now, dict) else None
    wind = live.get("wind")
    wind = wind if isinstance(wind, dict) else None
    cor_stage = live.get("cor_stage")
    cor_stage = cor_stage if isinstance(cor_stage, dict) else None
    if ar and "regional_stations" not in ar:
        from alerta_rio import NEIGHBOR_GROUPS
        by_id = {str(st.get("id")): st for st in (ar.get("stations") or [])}
        ar["regional_stations"] = {
            k: [st for st in by_id.values() if any((st.get("name") or "").lower().startswith(p.lower()) for p in names)]
            for k, names in NEIGHBOR_GROUPS.items()
        }
    if "neighbors" not in live:
        from bacias_vizinhas import evaluate_neighbor_basins
        live["neighbors"] = evaluate_neighbor_basins(ar, wind_data=wind, tide_info=tide_now)
    hydro_upgraded = False
    from hidrologia import HYDROLOGY_SCHEMA
    hy = live.get("hydrology")
    # Snapshots antigos (sem hydrology ou com schema anterior, que usava flood_probability) são recalculados
    if not isinstance(hy, dict) or hy.get("schema") != HYDROLOGY_SCHEMA:
        from hidrologia import evaluate_hydrology
        live["hydrology"] = evaluate_hydrology(ar, tide_now, wind_data=wind, cor_stage=cor_stage, neighbors=live.get("neighbors"))
        hydro_upgraded = True
    if "ultimos_bons" not in live:
        try:
            cap = datetime.fromisoformat(str(live.get("captured")).replace("Z", "+00:00"))
        except (ValueError, TypeError):
            cap = datetime.now(UTC)
        live["ultimos_bons"] = ultimos_bons(None, live, cap)
    rt = live.get("realtime")
    if isinstance(rt, dict) and ("certainty" not in rt or "cruzamento" not in rt or hydro_upgraded) and not rt.get("mantido"):
        try:
            now = datetime.fromisoformat(live["captured"])
        except (KeyError, ValueError, TypeError):
            now = datetime.now(UTC)
        live["realtime"] = evaluate_realtime(
            ar, live.get("measured"), tide_now, live.get("tides"), live.get("silent"),
            cor_stage, now, cemaden_hourly=live.get("cemaden_hourly"),
            hydrology_forecast=live.get("hydrology_forecast"),
            models_compare=live.get("models_compare"),
            wind_data=wind, propagation=live.get("propagation"),
            neighbors=live.get("neighbors"), hydrology=live.get("hydrology"),
        )
    return live


class Dashboard(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        return

    def reply(self, body, content_type):
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def stream_updates(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "keep-alive")
        self.end_headers()
        with self.server.condition:
            last_version = self.server.version
        try:
            self.wfile.write(f"event: ready\ndata: {last_version}\n\n".encode())
            self.wfile.flush()
            while not self.server.stopped.is_set():
                with self.server.condition:
                    changed = self.server.condition.wait_for(
                        lambda: self.server.version != last_version or self.server.stopped.is_set(),
                        timeout=25,
                    )
                    current_version = self.server.version
                if self.server.stopped.is_set():
                    break
                if changed and current_version != last_version:
                    last_version = current_version
                    self.wfile.write(f"event: update\ndata: {last_version}\n\n".encode())
                else:
                    self.wfile.write(b": ping\n\n")
                self.wfile.flush()
        except OSError:
            pass

    def do_GET(self):
        route = urlsplit(self.path).path
        if route == "/replay-evidencias.js":
            self.reply((ROOT / "replay-evidencias.js").read_bytes(), "text/javascript; charset=utf-8")
            return
        if route == "/":
            self.reply((ROOT / "painel.html").read_bytes(), "text/html; charset=utf-8")
            return
        if route == "/api/stream":
            self.stream_updates()
            return
        if route == "/api/estado":
            with closing(database()) as connection:
                row = connection.execute("SELECT payload FROM coletas ORDER BY captured DESC LIMIT 1").fetchone()
                count = connection.execute("SELECT COUNT(*) FROM previos").fetchone()[0]
            with self.server.condition:
                collection_error = self.server.collection_error
                interval = self.server.interval_seconds
            self.reply(json.dumps({
                "points": POINTS, "live": _enrich_live_payload(json.loads(row[0])) if row else None,
                "error": collection_error, "cor": COR, "hydro": HYDRO,
                "silent_count": count,
                "default_mode": "history" if self.server.offline else "live",
                "interval_seconds": interval,
            }, ensure_ascii=False).encode(), "application/json")
            return
        if route == "/api/avaliacao-medida":
            with closing(database()) as connection:
                result = evaluate_measured(connection, ROOT)
            self.reply(json.dumps(result, ensure_ascii=False).encode(), "application/json")
            return
        artifact = {"/api/mapa": MAP, "/api/bairros": DISTRICTS,
                    "/api/replays-2026": ROOT / "replays-2026.json",
                    "/api/percurso": ROOT / "percurso.json",
                    "/api/maracana": ROOT / "maracana.json",
                    "/api/guanabara": ROOT / "guanabara.json", "/api/replay": CASE,
                    "/api/avaliacao": ROOT / "avaliacao.json",
                    "/api/referencias": REFS}.get(route)
        if artifact and artifact.is_file():
            self.reply(artifact.read_bytes(), "application/json")
            return
        self.send_error(404)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--preparar", action="store_true", help="Obter mapa municipal e reanálise do episódio")
    parser.add_argument("--once", action="store_true", help="Executar uma coleta atual")
    parser.add_argument("--offline", action="store_true", help="Servir o painel sem coletar")
    parser.add_argument("--abrir", action="store_true", help="Abrir o painel no navegador padrão")
    parser.add_argument("--porta", type=int, default=8765)
    options = parser.parse_args()
    if options.preparar:
        from percurso import download_route
        for task in (download_map, download_route, download_districts, download_case):
            task()
        return
    if options.once:
        payload = collect()
        print(json.dumps(payload, indent=2, ensure_ascii=False))
        return
    init_db()
    with ThreadingHTTPServer(("127.0.0.1", options.porta), Dashboard) as server:
        server.offline = options.offline
        server.collection_error = "Coleta desativada" if options.offline else None
        server.interval_seconds = NORMAL_INTERVAL
        server.version = 0
        server.stopped = threading.Event()
        server.condition = threading.Condition()

        def worker():
            next_comparison = datetime.min.replace(tzinfo=UTC)
            while not server.stopped.is_set():
                wait_seconds = NORMAL_INTERVAL
                try:
                    now = datetime.now(UTC)
                    compare_rain_sources = now >= next_comparison
                    payload = collect(compare_rain_sources=compare_rain_sources)
                    if compare_rain_sources:
                        next_comparison = now + timedelta(minutes=10)
                    raining = payload.get("realtime", {}).get("raining_now")
                    cor_id = (payload.get("cor_stage") or {}).get("id") or 1
                    wait_seconds = ALERT_INTERVAL if (raining or cor_id >= 2) else NORMAL_INTERVAL
                    with server.condition:
                        server.collection_error = None
                        server.interval_seconds = wait_seconds
                        server.version += 1
                        server.condition.notify_all()
                except (OSError, KeyError, TypeError, ValueError, sqlite3.Error) as error:
                    with server.condition:
                        server.collection_error = str(error)
                        server.version += 1
                        server.condition.notify_all()
                server.stopped.wait(wait_seconds)

        if not options.offline:
            threading.Thread(target=worker, daemon=True).start()
        address = f"http://127.0.0.1:{server.server_port}"
        print(f"Painel em {address}", flush=True)
        if options.abrir:
            threading.Thread(target=webbrowser.open, args=(address,), daemon=True).start()
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            server.stopped.set()
            with server.condition:
                server.condition.notify_all()


if __name__ == "__main__":
    main()
