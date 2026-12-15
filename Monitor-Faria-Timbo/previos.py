"""Regra experimental de coincidência de chuva prevista com preamar."""
from datetime import datetime, timedelta
import math

from hidrologia import RISK_HIGH_LOAD, RISK_MODERATE_LOAD, RISK_VERY_HIGH_LOAD

HOUR = timedelta(hours=1)
HORIZON = 24 * HOUR
TIDE_WINDOW = 2 * HOUR
LIMITS = (15, 25)


def _trunc2(value):
    """Trunca para 2 casas (em direcao a zero), igual ao painel."""
    return math.trunc(value * 100 + math.copysign(1e-9, value)) / 100


def series(dataset, variable):
    if dataset.get("hourly_units", {}).get(variable) != "mm" or dataset.get("utc_offset_seconds") != 0:
        raise ValueError("A série exige milímetros e horários UTC")
    dates = dataset["hourly"]["time"]
    values = dataset["hourly"][variable]
    if len(dates) != len(values) or len(set(dates)) != len(dates):
        raise ValueError("Série horária inconsistente")
    return {
        datetime.fromisoformat(stamp + "+00:00"): value
        for stamp, value in zip(dates, values)
        if type(value) in (int, float) and math.isfinite(value) and value >= 0
    }


def forecast_frames(points, samples, start, end):
    frames = []
    valid = start
    while valid <= end:
        values = {}
        for point, point_series in zip(points, samples, strict=True):
            intervals = [point_series.get(valid - HOUR * offset) for offset in range(3)]
            values[point[0]] = [
                intervals[0],
                round(sum(intervals), 3) if None not in intervals else None,
            ]
        frames.append({"end": valid.isoformat(), "points": values})
        valid += HOUR
    return frames


def rain_triggers(frames, points):
    groups = {point[0]: point[2] for point in points}
    for frame in frames:
        triggered = {
            point_id: values for point_id, values in frame["points"].items()
            if any(value is not None and value >= limit for value, limit in zip(values, LIMITS, strict=True))
        }
        branches = {groups[point_id] for point_id in triggered}
        if "Trecho baixo" in branches or {"Faria", "Timbó"} <= branches:
            yield {"end": frame["end"], "points": triggered}


def coincidences(triggers, tides, issued=None):
    for tide in tides:
        if tide["kind"] != "preamar":
            continue
        peak = datetime.fromisoformat(tide["time"])
        if issued and not issued < peak <= issued + HORIZON:
            continue
        matches = [trigger for trigger in triggers
                   if abs(datetime.fromisoformat(trigger["end"]) - peak) <= TIDE_WINDOW]
        if matches:
            yield {"tide": tide, "matches": matches}


def evaluate(frames, points, tides, issued, coverage):
    triggers = list(rain_triggers(frames, points))
    till = issued + HORIZON
    complete = bool(coverage and datetime.fromisoformat(coverage[0]) <= issued
                    and datetime.fromisoformat(coverage[1]) >= till)
    data_complete = len(frames) == 24 and all(
        bool(frame["points"]) and all(
            (pair[0] is not None or index == 0) and (pair[1] is not None or index < 3)
            for pair in frame["points"].values())
        for index, frame in enumerate(frames)
    )
    matches = list(coincidences(triggers, tides, issued)) if complete else []
    status = ("coincidencia" if matches else "maré indisponível" if not complete
              else "previsão parcial" if not data_complete else "sem coincidência")
    return {"status": status, "rain": triggers, "matches": matches,
            "forecast_complete": data_complete, "tide_complete": complete}


def _max_metric(stations, field):
    best_val = None
    best_name = None
    for st in stations:
        val = st.get(field)
        if val is not None and (best_val is None or val > best_val):
            best_val = val
            best_name = st.get("name")
    return best_val, best_name


def _compute_certainty(
    has_telemetry,
    light_now,
    moderate_now,
    trigger_now,
    heavy_now,
    max_15m,
    saturated,
    near_high_tide,
    surge_risk,
    cloud_regime,
    propagation,
    cor_id,
    neighbors,
):
    """Calcula convergência de sinais físicos para estimar certeza e antecipação de notificação."""
    if not has_telemetry:
        return {
            "score": 0,
            "max_score": 5,
            "level": "indisponivel",
            "label": "Indisponível",
            "notify_early": False,
            "signals": [],
            "explanation": "Sem leitura telemétrica recente para calcular convergência.",
        }

    prop = propagation or {}
    prop_summary = (prop.get("summary") or "").lower()
    headwater_active = bool(prop.get("active")) and ("cabeceiras" in prop_summary or "setor" in prop_summary)
    steering_risk = bool(light_now) and cloud_regime in ("montante_jusante", "estacionario")
    local_rain_strong = bool(trigger_now or moderate_now or (max_15m is not None and max_15m >= 3.0))
    outlet_blocked = bool(near_high_tide or surge_risk == "alto")
    neigh = neighbors or {}
    regional_confirmed = bool(
        cor_id >= 2 or neigh.get("regional_saturation") or neigh.get("estuarine_confirm") or neigh.get("inea_alert")
    )

    signals = [
        {"name": "Chuva ativa na bacia", "active": local_rain_strong},
        {"name": "Saturação antecedente (24 h / 96 h)", "active": bool(saturated)},
        {"name": "Cabeceiras / deslocamento de nuvens", "active": bool(headwater_active or steering_risk)},
        {"name": "Foz restrita (maré alta ou vento S/SE)", "active": outlet_blocked},
        {"name": "Confirmação regional (COR / bacias vizinhas)", "active": regional_confirmed},
    ]
    score = sum(1 for s in signals if s["active"])
    active_names = [s["name"] for s in signals if s["active"]]

    if (score >= 4 and light_now) or (heavy_now and score >= 3):
        cert_level, cert_label = "muito_alta", "Muito alta"
    elif (score == 3 and light_now) or (trigger_now and score >= 2) or heavy_now:
        cert_level, cert_label = "alta", "Alta"
    elif score == 2 or moderate_now:
        cert_level, cert_label = "moderada", "Moderada"
    else:
        cert_level, cert_label = "baixa", "Baixa"

    notify_early = bool(
        light_now
        and (
            (headwater_active and outlet_blocked)
            or (max_15m is not None and max_15m >= 3.0 and (outlet_blocked or saturated))
            or (saturated and regional_confirmed and outlet_blocked)
            or (steering_risk and outlet_blocked and (saturated or regional_confirmed))
        )
    )

    explanation = (
        f"{score}/5 mecanismos convergindo: {', '.join(active_names)}."
        if active_names
        else "Nenhum mecanismo físico crítico convergindo no momento."
    )
    return {
        "score": score,
        "max_score": 5,
        "level": cert_level,
        "label": cert_label,
        "notify_early": notify_early,
        "signals": signals,
        "explanation": explanation,
    }


def evaluate_realtime(
    alerta_rio,
    cemaden,
    tide_info,
    tides_24h,
    silent_forecast,
    cor_stage,
    now,
    wind_data=None,
    propagation=None,
    neighbors=None,
    hydrology=None,
):
    """Diagnostica risco hidrometeorológico em tempo real com base em medições reais, maré, vento e bacias vizinhas."""
    stations = (alerta_rio or {}).get("stations") or []
    fresh_ar = bool((alerta_rio or {}).get("fresh")) and bool(stations)
    active_stations = stations if fresh_ar else []

    max_15m, st_15m = _max_metric(active_stations, "mm_15m")
    max_1h, st_1h = _max_metric(active_stations, "mm_1h")
    max_4h, st_4h = _max_metric(active_stations, "mm_4h")
    max_24h_ar, st_24h_ar = _max_metric(active_stations, "mm_24h")
    max_96h, st_96h = _max_metric(active_stations, "mm_96h")

    cem_entries = (cemaden or {}).get("entries") or []
    max_24h_cem = None
    st_24h_cem = None
    if (cemaden or {}).get("fresh"):
        for item in cem_entries:
            val = item.get("mm")
            if val is not None and (max_24h_cem is None or val > max_24h_cem):
                max_24h_cem = val
                st_24h_cem = item.get("name")

    current_tide = (tide_info or {}).get("current")
    near_high_tide = False
    tide_reason = None
    if current_tide:
        if "preamar" in current_tide["phase"] or (
            current_tide["phase"] == "enchente" and current_tide["height_m"] >= 0.85
        ):
            near_high_tide = True
            tide_reason = f"{current_tide['phase']} ({current_tide['height_m']:.2f} m)"
    for entry in tides_24h or []:
        if entry.get("kind") == "preamar":
            delta = abs((datetime.fromisoformat(entry["time"]) - now).total_seconds())
            if delta <= TIDE_WINDOW.total_seconds():
                near_high_tide = True
                tide_reason = f"preamar próxima ({entry['height']:.2f} m)"
                break

    saturated = (max_96h is not None and max_96h >= 100.0) or (max_24h_ar is not None and max_24h_ar >= 50.0)
    heavy_now = (max_1h is not None and max_1h >= 25.1) or (max_15m is not None and max_15m >= 10.0)
    trigger_now = heavy_now or (max_1h is not None and max_1h >= 15.0) or (max_4h is not None and max_4h >= 25.0)
    moderate_now = max_1h is not None and max_1h >= 5.1
    light_now = (max_1h is not None and max_1h >= 0.2) or (max_15m is not None and max_15m >= 0.2)
    cor_id = (cor_stage or {}).get("id") or 1
    model_match = bool((silent_forecast or {}).get("matches"))
    wind_cur = (wind_data or {}).get("current") or {}
    surge_risk = (wind_cur.get("bay_surge") or {}).get("risk", "baixo")
    cloud_regime = (wind_cur.get("level_700hpa") or {}).get("regime", "indisponivel")
    orographic = bool((wind_cur.get("level_850hpa") or {}).get("orographic_lift"))
    neigh = neighbors or {}
    regional_confirm = bool(neigh.get("regional_saturation") or neigh.get("estuarine_confirm") or neigh.get("inea_alert"))
    hydro_avail = bool((hydrology or {}).get("available"))
    hydro_risk = ((hydrology or {}).get("flood_risk") or {}) if hydro_avail else {}
    hydro_load = hydro_risk.get("load_ratio") or 0.0

    reasons = []
    if not active_stations and not cem_entries:
        level = "indisponivel"
        label = "Telemetria observada indisponível"
        reasons.append("Nenhuma estação pluviométrica com leitura recente válida.")
    elif (heavy_now and (near_high_tide or cor_id >= 3 or surge_risk == "alto" or neigh.get("estuarine_confirm") or hydro_load >= RISK_VERY_HIGH_LOAD)) or cor_id >= 4:
        level = "critico"
        label = "Crítico · chuva forte observada"
    elif trigger_now or hydro_load >= RISK_HIGH_LOAD or (moderate_now and (near_high_tide or saturated or surge_risk == "alto" or regional_confirm)) or cor_id >= 3:
        level = "atencao"
        label = "Atenção · chuva significativa medida"
    elif light_now or model_match or cor_id == 2:
        level = "observacao"
        label = "Observação · chuva leve ou gatilho previsto"
    else:
        level = "normal"
        label = "Normal · sem chuva significativa medida"

    certainty = _compute_certainty(
        bool(active_stations or cem_entries),
        light_now,
        moderate_now,
        trigger_now,
        heavy_now,
        max_15m,
        saturated,
        near_high_tide,
        surge_risk,
        cloud_regime,
        propagation,
        cor_id,
        neigh,
    )

    if max_1h is not None and max_1h >= 0.2:
        reasons.append(f"Máximo medido em 1 h: {max_1h:.1f} mm ({st_1h}).")
    if max_15m is not None and max_15m >= 0.2:
        reasons.append(f"Pico em 15 min: {max_15m:.1f} mm ({st_15m}).")
    if saturated:
        reasons.append(
            f"Solo/rede com acumulado antecedente elevado (96 h: {max_96h:.1f} mm em {st_96h})."
            if max_96h is not None and max_96h >= 100.0
            else f"Acumulado de 24 h elevado ({max_24h_ar:.1f} mm em {st_24h_ar})."
        )
    if near_high_tide and tide_reason:
        reasons.append(f"Maré desfavorável à drenagem por gravidade: {tide_reason}.")
    if surge_risk in ("alto", "moderado"):
        reasons.append(wind_cur["bay_surge"]["note"])
    if light_now and cloud_regime in ("montante_jusante", "estacionario"):
        reasons.append(wind_cur["level_700hpa"]["note"])
    if light_now and orographic:
        reasons.append(wind_cur["level_850hpa"]["note"])
    if (propagation or {}).get("active"):
        reasons.append(propagation["summary"])
    if hydro_avail and hydro_risk and hydro_load >= RISK_MODERATE_LOAD:
        hg = hydrology["hydrograph"]
        th = hydrology["tide_hydraulics"]
        text = (
            f"Modelo SCS-CN/Racional: Qp={hg['qp_effective_m3s']:.1f} m³/s vs. cap. foz {th['effective_capacity_m3s']:.1f} m³/s "
            f"(R={_trunc2(hydro_load):.2f}; risco do modelo {str(hydro_risk.get('risk_label', '')).lower()}, "
            f"faixa {hydro_risk.get('band_label', '')})."
        )
        if hydro_risk.get("tide_assumed"):
            text += " Maré sem dado: considerada alta por precaução."
        reasons.append(text)
    if neigh.get("summary") and (neigh.get("regional_saturation") or neigh.get("estuarine_confirm") or neigh.get("inea_alert")):
        reasons.append(neigh["summary"])
    if model_match:
        reasons.append("Modelo numérico prevê coincidência chuva + preamar nas próximas 24 h.")
    if cor_id >= 2:
        reasons.append(f"Cidade em {(cor_stage or {}).get('stage')} pelo COR Rio.")

    return {
        "level": level,
        "label": label,
        "reasons": reasons,
        "raining_now": bool(light_now),
        "saturated": saturated,
        "near_high_tide": near_high_tide,
        "certainty": certainty,
        "maxima": {
            "mm_15m": max_15m, "station_15m": st_15m,
            "mm_1h": max_1h, "station_1h": st_1h,
            "mm_4h": max_4h, "station_4h": st_4h,
            "mm_24h_alerta_rio": max_24h_ar, "station_24h_ar": st_24h_ar,
            "mm_96h": max_96h, "station_96h": st_96h,
            "mm_24h_cemaden": max_24h_cem, "station_24h_cemaden": st_24h_cem,
        },
        "limitation": (
            "Sem sensor fluviométrico público em tempo real no leito do Faria–Timbó; "
            "os sinais convergentes combinam chuva local, deslocamento/vento, maré de Ilha Fiscal, COR e contexto regional das bacias vizinhas."
        ),
    }
