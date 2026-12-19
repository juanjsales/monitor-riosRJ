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
    cemaden_hourly=None,
    hydrology_forecast=None,
    models_compare=None,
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
    cem_readings = [e for e in cem_entries if e.get("mm") is not None] if (cemaden or {}).get("fresh") else []
    hourly_readings = [e for e in (cemaden_hourly or []) if e.get("mm_1h") is not None]
    max_hourly_cem = max((e["mm_1h"] for e in hourly_readings), default=None)
    # Cobertura de chuva recente: Alerta Rio fresco com leitura, ou reserva
    # Cemaden horária com pelo menos 2 estações lendo. Sem isso não há base
    # para concluir calma: sem leitura não é sem chuva.
    ar_readings = [st for st in active_stations if st.get("mm_1h") is not None or st.get("mm_15m") is not None]
    has_recent_measured = bool(ar_readings) or len(hourly_readings) >= 2
    has_any_measured = has_recent_measured or len(cem_readings) >= 3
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
    heavy_now = (max_1h is not None and max_1h >= 25.1) or (max_15m is not None and max_15m >= 10.0) or (max_hourly_cem is not None and max_hourly_cem >= 25.1)
    trigger_now = heavy_now or (max_1h is not None and max_1h >= 15.0) or (max_4h is not None and max_4h >= 25.0) or (max_hourly_cem is not None and max_hourly_cem >= 15.0)
    moderate_now = (max_1h is not None and max_1h >= 5.1) or (max_hourly_cem is not None and max_hourly_cem >= 5.1)
    light_now = (max_1h is not None and max_1h >= 0.2) or (max_15m is not None and max_15m >= 0.2) or (max_hourly_cem is not None and max_hourly_cem >= 0.2)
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
    # Cruzamento de fontes e modelos: cada sinal entra com sua gravidade e a
    # divergência aparece como divergência. Modelo calmo nunca rebaixa aviso
    # oficial nem chuva medida forte; modelo sozinho nunca vira aviso.
    def _signal(name, kind, severity, detail, role, weight):
        return {"name": name, "kind": kind, "severity": severity, "detail": detail,
                "role": role, "weight": weight}

    cor_sev = {1: "calmo", 2: "atencao", 3: "grave", 4: "grave", 5: "grave"}.get(cor_id, "sem_dado") if (cor_stage or {}).get("stage") else "sem_dado"
    if ar_readings:
        rain_sev = "grave" if trigger_now else "atencao" if moderate_now else "calmo"
        rain_detail = f"maior leitura {max_1h:.1f} mm em 1 h ({st_1h})" if max_1h is not None else "leituras recentes na bacia"
    elif len(hourly_readings) >= 2:
        rain_sev = "grave" if trigger_now else "atencao" if moderate_now else "calmo"
        rain_detail = f"reserva Cemaden: maior leitura {max_hourly_cem:.1f} mm em 1 h"
    else:
        rain_sev, rain_detail = "sem_dado", "fonte principal fora do ar e reserva sem cobertura da bacia"
    if hydro_avail:
        hydro_sev = "grave" if hydro_load >= RISK_HIGH_LOAD else "atencao" if hydro_load >= RISK_MODERATE_LOAD else "calmo"
        hydro_detail = f"carga {hydro_load:.2f} da capacidade do canal"
    else:
        hydro_sev, hydro_detail = "sem_dado", "sem chuva medida para alimentar o modelo"
    # Previsão entra como antecipação rotulada: eleva no máximo a observação
    # e nunca vira aviso sozinha, sem medição.
    fr = (hydrology_forecast or {}).get("forecast_risk") or {}
    if (hydrology_forecast or {}).get("available") and fr.get("risk_class"):
        forecast_sev = "atencao" if fr["risk_class"] in ("alto", "muito_alto", "moderado") else "calmo"
        forecast_detail = f"risco previsto {fr['risk_class'].replace('_', ' ')} nas próximas 24 h, sem medição"
    else:
        forecast_sev, forecast_detail = "sem_dado", "previsão indisponível nesta coleta"
    # Divergência GFS x ICON reduz a confiança declarada.
    models_divergent = False
    hourly = (models_compare or {}).get("hourly") or {}
    gfs = [v for v in (hourly.get("precipitation_gfs_seamless") or []) if isinstance(v, (int, float))]
    icon = [v for v in (hourly.get("precipitation_icon_seamless") or []) if isinstance(v, (int, float))]
    if gfs and icon:
        total_gfs, total_icon = sum(gfs[:24]), sum(icon[:24])
        models_divergent = abs(total_gfs - total_icon) >= max(5.0, 0.5 * max(total_gfs, total_icon))
    cruzamento_sinais = [
        _signal("Aviso oficial (COR)", "oficial", cor_sev,
                (cor_stage or {}).get("stage") or "estágio indisponível",
                "decisão oficial da Prefeitura para a cidade", "manda no aviso: estágio alto eleva sozinho"),
        _signal("Chuva medida", "medido", rain_sev, rain_detail,
                "o que já caiu na bacia, medido nas estações", "manda no aviso: chuva forte medida eleva sozinha"),
        _signal("Modelo de cheia", "modelo", hydro_sev, hydro_detail,
                "estimativa de quanto a água força o canal", "ajusta a confiança: nunca rebaixa oficial nem medição, sozinho não vira aviso"),
        _signal("Previsão (modelo)", "previsao", forecast_sev, forecast_detail,
                "antecipação do que pode cair nas próximas horas", "só antecipa observação: sozinha nunca vira aviso"),
        _signal("Maré e vento", "contexto", "atencao" if (near_high_tide or surge_risk == "alto") else "calmo",
                tide_reason or "sem restrição relevante na foz",
                "se a saída para a baía está livre ou tampada", "agrava ou alivia o cenário, não cria aviso sozinho"),
    ]
    sev_rank = {"sem_dado": -1, "calmo": 0, "atencao": 1, "grave": 2}
    known = [sig for sig in cruzamento_sinais if sig["severity"] != "sem_dado"]
    divergent = bool(known) and (max(sev_rank[sig["severity"]] for sig in known)
                                  - min(sev_rank[sig["severity"]] for sig in known) >= 2
                                  or (any(sig["severity"] == "grave" for sig in known)
                                      and any(sig["severity"] == "calmo" for sig in known)))
    agreeing = [sig["name"] for sig in known if sev_rank[sig["severity"]] == max(sev_rank[s2["severity"]] for s2 in known)] if known else []
    cruzamento = {
        "signals": cruzamento_sinais,
        "divergent": divergent,
        "agreeing": agreeing,
        "rule": ("Os sinais divergem: prevalece o mais grave, sem média que esconda o risco."
                 if divergent else
                 "Os sinais conhecidos apontam na mesma direção." if known else
                 "Sem sinais suficientes para cruzar."),
        "models_divergent": models_divergent,
    }

    if cor_id >= 4:
        level = "critico"
        label = f"Crítico · cidade em {(cor_stage or {}).get('stage')} (aviso oficial)"
    elif not has_recent_measured and cor_id >= 3:
        level = "atencao"
        label = f"Atenção · cidade em {(cor_stage or {}).get('stage')} (aviso oficial), sem leitura local"
    elif not has_recent_measured and cor_id == 2:
        level = "observacao"
        label = "Observação · cidade em Estágio 2 e fonte de chuva fora do ar"
    elif not has_recent_measured and forecast_sev == "atencao":
        level = "observacao"
        label = "Observação · previsão indica chuva, sem medição para confirmar"
    elif not has_recent_measured:
        level = "indisponivel"
        label = "Sem dados suficientes · fonte de chuva fora do ar"
    elif heavy_now and (near_high_tide or cor_id >= 3 or surge_risk == "alto" or neigh.get("estuarine_confirm") or hydro_load >= RISK_VERY_HIGH_LOAD):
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
    if not has_recent_measured:
        reasons.append("Sem leitura recente de chuva na bacia: sem leitura não é sem chuva, e a calma não pode ser concluída.")
    if models_divergent:
        reasons.append("Modelos GFS e ICON divergem na chuva prevista: confiança reduzida.")
    if divergent:
        reasons.append("Sinais divergentes entre fontes e modelos: " + "; ".join(
            f"{sig['name']} {sig['severity'].replace('_', ' ')} ({sig['detail']})" for sig in known)
            + ". Prevalece o sinal mais grave.")

    certainty = _compute_certainty(
        has_recent_measured,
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
    if hydro_avail and hydro_risk and hydro_load >= RISK_MODERATE_LOAD and hydrology.get("hydrograph") and hydrology.get("tide_hydraulics"):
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

    # Cartão "Por quê?": 3 a 5 linhas curtas, determinísticas, só com os
    # fatores que realmente pesaram no nível atual. Fator calmo não entra
    # como motivo de risco alto. Estrutura pronta para uma camada de IA
    # opcional apenas reescrever o texto depois, nunca decidir o nível.
    def _mm(value):
        return f"{value:.1f}".replace(".", ",")

    por_que = []
    elevado = level in ("atencao", "critico")
    if not has_recent_measured:
        por_que.append("⏳ sem leitura recente de chuva · fonte fora do ar")
    elif elevado or level == "observacao":
        if max_4h is not None and max_4h >= 25.0:
            por_que.append(f"🌧 {_mm(max_4h)} mm em 4 h · {st_4h}")
        elif max_1h is not None and max_1h >= 5.1:
            por_que.append(f"🌧 {_mm(max_1h)} mm em 1 h · {st_1h}")
        elif max_hourly_cem is not None and max_hourly_cem >= 5.1:
            por_que.append(f"🌧 {_mm(max_hourly_cem)} mm em 1 h · reserva Cemaden")
        elif light_now and max_1h is not None:
            por_que.append(f"🌧 chuva leve medida · {_mm(max_1h)} mm em 1 h · {st_1h}")
        if max_15m is not None and max_15m >= 10.0:
            por_que.append(f"🌧 pico de {_mm(max_15m)} mm em 15 min · {st_15m}")
        if saturated or (elevado and max_96h is not None and max_96h >= 75.0):
            por_que.append(f"💧 solo encharcado · {_mm(max_96h)} mm em 96 h · {st_96h}"
                           if max_96h is not None else
                           f"💧 solo encharcado · {_mm(max_24h_ar)} mm em 24 h · {st_24h_ar}")
    if cor_id >= 2 and (cor_stage or {}).get("stage"):
        por_que.append(f"🏛 COR {(cor_stage or {}).get('stage')} · aviso oficial")
    if hydro_avail and hydro_load >= RISK_MODERATE_LOAD:
        por_que.append(f"🌊 modelo de cheia · carga {hydro_load:.2f}".replace(".", ",")
                       + " da capacidade do canal")
    if near_high_tide and current_tide:
        proxima = next((e for e in tides_24h or [] if e.get("kind") == "preamar"), None)
        if proxima:
            hora = datetime.fromisoformat(proxima["time"]).strftime("%Hh%M")
            por_que.append(f"🌊 maré {current_tide['phase']} · preamar "
                           f"{proxima['height']:.1f}".replace(".", ",") + f" m às {hora}")
        else:
            por_que.append(f"🌊 maré {current_tide['phase']} · "
                           f"{current_tide['height_m']:.2f}".replace(".", ",") + " m")
    if surge_risk == "alto":
        por_que.append("💨 vento empilhando água na baía · foz restrita")
    if models_divergent and level != "normal":
        por_que.append("🔀 GFS e ICON divergem na previsão · confiança menor")
    if forecast_sev == "atencao" and not has_recent_measured:
        por_que.append("🔮 previsão indica cheia, sem medição para confirmar")
    if level == "normal":
        if max_1h is not None:
            por_que.append(f"🌧 sem chuva significativa · maior leitura {_mm(max_1h)} mm em 1 h")
        if (cor_stage or {}).get("stage"):
            por_que.append(f"🏛 COR {(cor_stage or {}).get('stage')} · sem aviso oficial")
        if hydro_avail:
            por_que.append(f"🌊 modelo de cheia · carga {hydro_load:.2f}".replace(".", ",")
                           + " da capacidade do canal")
        if current_tide and not near_high_tide:
            por_que.append(f"🌊 maré {current_tide['phase']} · saída livre para a baía")
    por_que = por_que[:5]

    # Conclusão integrada em uma frase: o que significa agora, onde e em
    # que janela. Determinística do nível, carga, maré e idade dos dados;
    # é conclusão do monitor, nunca aviso oficial da Prefeitura.
    confianca = certainty["label"].lower()
    if level == "critico":
        conclusao = ("canal no limite, transbordamento provável nos trechos baixos "
                     f"da bacia nas próximas 1–2 h (confiança {confianca}).")
    elif level == "atencao":
        conclusao = ("risco de alagamento nos pontos baixos da bacia "
                     f"nas próximas 1–2 h (confiança {confianca}).")
    elif level == "observacao" and not has_recent_measured:
        conclusao = ("sem sinal de cheia confirmado agora, mas a fonte de chuva "
                     "está fora, então não dá para confirmar calma.")
    elif level == "observacao":
        conclusao = ("sem sinal forte de cheia agora, mas vale acompanhar "
                     f"a bacia nas próximas horas (confiança {confianca}).")
    elif level == "indisponivel":
        conclusao = ("sem dados suficientes para concluir: a fonte de chuva "
                     "está fora e calma não pode ser afirmada.")
    else:
        conclusao = f"sem sinal de cheia agora na bacia (confiança {confianca})."

    return {
        "level": level,
        "label": label,
        "reasons": reasons,
        "por_que": por_que,
        "conclusao": conclusao,
        "raining_now": bool(light_now),
        "has_recent_measured": has_recent_measured,
        "cruzamento": cruzamento,
        "aviso_integrado": {
            "level": level,
            "label": label,
            "confidence": certainty["label"],
            "divergent": cruzamento["divergent"],
            "contributed": [sig["name"] for sig in cruzamento["signals"]
                            if sig["severity"] in ("atencao", "grave")],
            "disagreed": [sig["name"] for sig in cruzamento["signals"]
                          if cruzamento["divergent"] and sig["severity"] == "calmo"],
            "missing": [sig["name"] for sig in cruzamento["signals"]
                        if sig["severity"] == "sem_dado"],
            "rule": cruzamento["rule"],
            "models_divergent": models_divergent,
            "calibration": "Ainda sem estatística de acerto: classe qualitativa até haver episódios rotulados suficientes.",
        },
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


NIVEL_RANK = {"indisponivel": 0, "normal": 1, "observacao": 2, "atencao": 3, "critico": 4}
JANELA_MANTIDO_MIN = 60


def _idade_min(em, now):
    try:
        return max(0.0, (now - datetime.fromisoformat(str(em).replace("Z", "+00:00"))).total_seconds() / 60)
    except (ValueError, TypeError):
        return None


def aplicar_histerese(realtime, anterior, now):
    """Fonte que cai não derruba o aviso de uma vez (pedido de Juan).

    Sem leitura fresca, segura o último nível medido por até 60 min como
    não recente, com confiança caindo com a idade; depois desce em degraus.
    Leitura fresca sempre decide, inclusive para baixar.
    """
    if not isinstance(realtime, dict) or realtime.get("has_recent_measured"):
        return realtime
    if not isinstance(anterior, dict):
        return realtime
    prev = anterior.get("realtime") or {}
    prev_level = prev.get("level")
    if prev_level not in ("atencao", "critico"):
        return realtime
    ub = anterior.get("ultimos_bons") or {}
    chuva = ub.get("chuva_medida") or {}
    idade = _idade_min(chuva.get("em") or anterior.get("captured"), now)
    if idade is None or idade > JANELA_MANTIDO_MIN * 2:
        return realtime
    if idade <= JANELA_MANTIDO_MIN:
        mantido = prev_level
    else:  # degrau: um nível por janela, sem despencar
        mantido = "atencao" if prev_level == "critico" else "observacao"
    if NIVEL_RANK.get(mantido, 0) <= NIVEL_RANK.get(realtime.get("level"), 0):
        return realtime
    idade_txt = f"{int(round(idade))} min"
    realtime = dict(realtime)
    realtime["level"] = mantido
    realtime["label"] = (f"{'Crítico' if mantido == 'critico' else 'Atenção' if mantido == 'atencao' else 'Observação'}"
                         f" · mantido da última leitura há {idade_txt}, fonte fora do ar")
    realtime["mantido"] = True
    realtime["mantido_idade_min"] = round(idade)
    confianca = "moderada" if idade <= 20 else "baixa"
    realtime["conclusao"] = (
        ("risco de alagamento nos pontos baixos da bacia nas próximas 1–2 h, "
         if mantido in ("atencao", "critico") else
         "risco em queda, ainda em observação na bacia, ")
        + f"mantido da última leitura há {idade_txt}, fonte fora "
          f"(confiança {confianca} e caindo).")
    realtime["por_que"] = [f"⏳ mantido da última leitura há {idade_txt} · fonte fora"] + list(realtime.get("por_que") or [])
    realtime["por_que"] = realtime["por_que"][:5]
    cert = dict(realtime.get("certainty") or {})
    cert.update({"level": confianca, "label": confianca.capitalize(), "notify_early": False,
                 "explanation": f"Nível mantido sem leitura fresca há {idade_txt}; confiança cai com a idade."})
    realtime["certainty"] = cert
    integrado = dict(realtime.get("aviso_integrado") or {})
    integrado.update({"level": mantido, "label": realtime["label"], "confidence": confianca.capitalize(),
                      "mantido": True, "mantido_idade_min": round(idade)})
    realtime["aviso_integrado"] = integrado
    realtime["reasons"] = [f"Nível mantido da última leitura há {idade_txt}: fonte fora não derruba o aviso de uma vez."] + list(realtime.get("reasons") or [])
    return realtime
