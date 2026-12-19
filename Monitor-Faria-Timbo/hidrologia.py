"""Modelagem hidrológica e hidráulica determinística/probabilística para a bacia Faria–Timbó.

Equacionamento baseado em:
- Interpolação espacial por Inverso da Distância Ponderado (IDW, p = 2) sobre 10 pontos da bacia.
- Transformação chuva–vazão SCS-CN (USDA-NRCS) com ajuste de umidade antecedente (AMC I/II/III por 96 h).
- Tempo de concentração de Kirpich ajustado para macrodrenagem urbana e Hidrograma Unitário Triangular SCS.
- Método Racional Urbano (15 min) acoplado para núcleos convectivos sub-horários.
- Fator de deslocamento de tempestade (Tucci & Singh) a partir do fluxo diretor em 700 hPa.
- Atenuação hidráulica de descarga na foz por maré total (astronômica + maré meteorológica barométrica/S-SE).
- Classes qualitativas de risco (razão de carga) e checagem de consistência contra episódios documentados (2024 e 2026).
"""
from datetime import datetime, timedelta, timezone
import math

# Parâmetros morfométricos verificados da bacia (Borges et al.; hidrografia.json; referencias.json)
AREA_KM2 = 62.85
MAIN_THALWEG_M = 14800.0
MEAN_SLOPE = 0.012
URBAN_KIRPICH_FACTOR = 0.40

# Curve Number médio ponderado para bacia urbana consolidada (>80% impermeável na baixada + encostas)
CN_II = 86.0
# Escala de capacidade hidráulica crítica efetiva na calha baixa / Canal do Cunha (início de transbordamento)
Q_CAP_M3S = 95.0
# Cota hidráulica de referência acima do zero da tábua para cálculo de perda de carga gravitacional na foz
HEAD_REF_M = 2.20
TIDE_BASELINE_M = 0.50

# Contrato do payload de hidrologia (2 = classes qualitativas de risco, sem probabilidade numérica)
HYDROLOGY_SCHEMA = 2
# Estimativa SEPARADA por chuva prevista (fallback sem Alerta Rio): nunca alimenta risco em tempo real
FORECAST_HYDROLOGY_SCHEMA = 1
# Maior razão 15 min / 1 h dos casos de validate_historical_cases (18/42 mm do caso de 09 fev 2026)
FORECAST_PEAK_15M_FRACTION = 0.43
# Limiares da razão de carga R = Qp / (Q_cap * psi) que definem as classes de risco (não calibrados)
RISK_MODERATE_LOAD = 0.4
RISK_HIGH_LOAD = 1.0
RISK_VERY_HIGH_LOAD = 1.25
RISK_CLASSES = ("baixo", "moderado", "alto", "muito_alto")
RISK_LABELS = {"baixo": "Baixo", "moderado": "Moderado", "alto": "Alto", "muito_alto": "Muito alto"}
# Confirmação externa (COR/INEA) só vale com chuva medida minimamente relevante
EXTERNAL_CONFIRM_MIN_P1H_MM = 5.0
# Maré assumida (preamar, mesmo limiar de bacias_vizinhas) quando a tábua não tem dado
TIDE_UNKNOWN_ASSUMED_M = 0.85
TIDE_ASSUMED_NOTE = (
    "Tábua de maré sem dado para este horário: o cálculo considera maré alta (0,85 m) por precaução."
)
FLOOD_RISK_NOTE = (
    "Classe qualitativa pela razão entre a vazão de pico estimada e a capacidade da foz. "
    "Os limiares não são calibrados: foram conferidos em 3 cheias documentadas e 2 cenários sem cheia."
)


def risk_class(load_ratio):
    """Classe qualitativa de risco a partir da razão de carga (limiar inclusivo: >=)."""
    if load_ratio >= RISK_VERY_HIGH_LOAD:
        return "muito_alto"
    if load_ratio >= RISK_HIGH_LOAD:
        return "alto"
    if load_ratio >= RISK_MODERATE_LOAD:
        return "moderado"
    return "baixo"


def risk_band_label(min_class, max_class):
    """Rótulo de faixa ('moderado a alto'); palavra única quando as pontas coincidem."""
    lo = min_class.replace("_", " ")
    hi = max_class.replace("_", " ")
    return lo if lo == hi else f"{lo} a {hi}"

BASIN_POINTS = (
    ("agua-santa", -22.913, -43.310),
    ("piedade", -22.893, -43.307),
    ("pilares", -22.878, -43.293),
    ("cavalcanti", -22.872, -43.318),
    ("tomas-coelho", -22.868, -43.307),
    ("engenho-da-rainha", -22.863, -43.296),
    ("inhauma", -22.872, -43.281),
    ("higienopolis", -22.866, -43.266),
    ("bonsucesso", -22.861, -43.255),
    ("manguinhos", -22.875, -43.248),
)


def haversine_km(lat1, lon1, lat2, lon2):
    """Distância geodésica aproximada em quilômetros."""
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2.0) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2.0) ** 2
    return 2.0 * r * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a)))


def idw_basin_rain(stations, control_points=BASIN_POINTS):
    """Calcula lâmina espacial média (IDW p=2) e dispersão espacial entre estações."""
    valid_geo = [st for st in (stations or []) if st.get("lat") is not None and st.get("lon") is not None]
    metrics = ("mm_15m", "mm_1h", "mm_4h", "mm_24h", "mm_96h")
    result = {}
    for key in metrics:
        vals = [st[key] for st in (stations or []) if isinstance(st.get(key), (int, float))]
        if not vals:
            result[key] = {"mean": None, "max": None, "std": None, "n": 0}
            continue
        point_estimates = []
        if valid_geo:
            for _, plat, plon in control_points:
                num, den = 0.0, 0.0
                for st in valid_geo:
                    v = st.get(key)
                    if not isinstance(v, (int, float)):
                        continue
                    d = haversine_km(plat, plon, float(st["lat"]), float(st["lon"]))
                    w = 1.0 / ((d + 0.5) ** 2)
                    num += w * float(v)
                    den += w
                if den > 0:
                    point_estimates.append(num / den)
        mean_val = sum(point_estimates) / len(point_estimates) if point_estimates else sum(vals) / len(vals)
        raw_mean = sum(vals) / len(vals)
        var = sum((v - raw_mean) ** 2 for v in vals) / len(vals)
        result[key] = {
            "mean": round(mean_val, 3),
            "max": round(max(vals), 3),
            "std": round(math.sqrt(var), 3),
            "n": len(vals),
        }
    return result


def adjust_cn_amc(p_96h, cn_ii=CN_II):
    """Ajusta o Curve Number pelo critério NRCS de umidade antecedente (AMC I/II/III)."""
    if p_96h is None:
        return cn_ii, "AMC II (padrão)"
    if p_96h < 12.7:
        cn_i = (4.2 * cn_ii) / (10.0 - 0.058 * cn_ii)
        return round(cn_i, 2), "AMC I (seco)"
    if p_96h >= 53.3:
        cn_iii = (23.0 * cn_ii) / (10.0 + 0.13 * cn_ii)
        return round(cn_iii, 2), "AMC III (saturado)"
    return cn_ii, "AMC II (normal)"


def scs_runoff(p_mm, cn, lam=0.10):
    """Retorna (escoamento efetivo Qe mm, retenção potencial S mm, abstração inicial Ia mm)."""
    s = 25400.0 / cn - 254.0
    ia = lam * s
    if p_mm is None or p_mm <= ia:
        return 0.0, round(s, 2), round(ia, 2)
    qe = ((p_mm - ia) ** 2) / (p_mm - ia + s)
    return round(qe, 3), round(s, 2), round(ia, 2)


def concentration_time_hours():
    """Tempo de concentração de Kirpich ajustado para rede urbana canalizada."""
    tc_min = URBAN_KIRPICH_FACTOR * 0.0195 * (MAIN_THALWEG_M ** 0.77) * (MEAN_SLOPE ** -0.385)
    return round(tc_min / 60.0, 3)


def storm_movement_factor(wind_data):
    """Fator adimensional de amplificação de pico por deslocamento das nuvens (Tucci & Singh)."""
    l7 = ((wind_data or {}).get("current") or {}).get("level_700hpa") or {}
    regime = l7.get("regime", "indisponivel")
    speed = l7.get("speed_kmh") or 0.0
    if regime == "montante_jusante":
        return round(1.0 + 0.15 * min(1.0, max(0.0, speed) / 30.0), 3)
    if regime == "estacionario":
        return 1.12
    if regime == "jusante_montante":
        return 0.90
    return 1.00


def meteorological_surge_m(wind_data):
    """Estima sobre-elevação barométrica e por vento S/SE na Baía de Guanabara (metros)."""
    surf = ((wind_data or {}).get("current") or {}).get("surface") or {}
    pressure = surf.get("pressure_hpa")
    speed = surf.get("speed_kmh")
    direction = surf.get("from_deg")

    ib_m = 0.0
    if isinstance(pressure, (int, float)):
        ib_m = max(-0.08, min(0.18, 0.01 * (1013.25 - float(pressure))))

    wind_m = 0.0
    if isinstance(speed, (int, float)) and isinstance(direction, (int, float)):
        # Componente onshore alinhada ao eixo S/SSE (~165°) entrando na Baía de Guanabara
        onshore = max(0.0, float(speed) * math.cos(math.radians(float(direction) - 165.0)))
        wind_m = min(0.25, 0.00018 * (onshore ** 2))

    return round(ib_m + wind_m, 3)


def outlet_attenuation(total_tide_m):
    """Fator hidráulico sqrt(dH / dH0) de atenuação da vazão gravitacional no Canal do Cunha."""
    dh = max(0.10, HEAD_REF_M - total_tide_m)
    dh0 = HEAD_REF_M - TIDE_BASELINE_M
    return round(min(1.15, math.sqrt(dh / dh0)), 3)


def _rational_15m_peak(p_15m, cn_eff, tc_h):
    """Pico instantâneo pelo Método Racional Urbano acoplado à fração tempo-área de 15 min."""
    if p_15m is None or p_15m <= 1.5:
        return 0.0
    effective_depth = p_15m - 1.5
    intensity_mmh = effective_depth * 4.0
    c_urb = min(0.88, 0.55 + 0.30 * (cn_eff / 100.0))
    contributing_area = AREA_KM2 * min(1.0, 0.25 / max(0.25, tc_h))
    return round(0.278 * c_urb * intensity_mmh * contributing_area, 2)


def _hydro_load(p_15m, p_1h, p_4h, cn, lam, tc_h, storm_f, total_tide_m):
    qe_1h, s_mm, ia_mm = scs_runoff(p_1h, cn, lam=lam)
    qe_4h, _, _ = scs_runoff(p_4h, cn, lam=lam)
    tp_1h = 0.5 * 1.0 + 0.6 * tc_h
    tp_4h = 0.5 * 2.5 + 0.6 * tc_h
    qp_1h = 0.208 * AREA_KM2 * qe_1h / tp_1h
    qp_4h = 0.208 * AREA_KM2 * qe_4h / tp_4h
    qp_rat = _rational_15m_peak(p_15m, cn, tc_h)
    qp_raw = max(qp_1h, qp_4h, qp_rat)
    qp_eff = round(qp_raw * storm_f, 2)
    psi = outlet_attenuation(total_tide_m)
    load_ratio = round(qp_eff / (Q_CAP_M3S * psi), 3)
    return {
        "qe_1h_mm": qe_1h,
        "qe_4h_mm": qe_4h,
        "s_mm": s_mm,
        "ia_mm": ia_mm,
        "qp_scs_1h_m3s": round(qp_1h, 2),
        "qp_scs_4h_m3s": round(qp_4h, 2),
        "qp_rational_15m_m3s": qp_rat,
        "qp_effective_m3s": qp_eff,
        "psi_foz": psi,
        "load_ratio": load_ratio,
    }


def evaluate_hydrology(alerta_rio, tide_info, wind_data=None, cor_stage=None, neighbors=None):
    """Executa o modelo acoplado IDW + SCS-CN + HU Triangular + Racional + Remanso e classifica o risco."""
    alerta_rio = alerta_rio if isinstance(alerta_rio, dict) else {}
    tide_info = tide_info if isinstance(tide_info, dict) else {}
    wind_data = wind_data if isinstance(wind_data, dict) else None
    cor_stage = cor_stage if isinstance(cor_stage, dict) else None
    neighbors = neighbors if isinstance(neighbors, dict) else None
    stations = (alerta_rio or {}).get("stations") or []
    fresh_ar = bool((alerta_rio or {}).get("fresh")) and bool(stations)
    active = stations if fresh_ar else []
    spatial = idw_basin_rain(active)

    p15_m = spatial["mm_15m"]["mean"]
    p1h_m = spatial["mm_1h"]["mean"]
    p4h_m = spatial["mm_4h"]["mean"]
    p96_m = spatial["mm_96h"]["mean"]

    cn_eff, amc_label = adjust_cn_amc(p96_m)
    tc_h = concentration_time_hours()
    storm_f = storm_movement_factor(wind_data)

    astro_tide = ((tide_info or {}).get("current") or {}).get("height_m")
    tide_available = (
        isinstance(astro_tide, (int, float)) and not isinstance(astro_tide, bool) and math.isfinite(astro_tide)
    )
    astro_val = float(astro_tide) if tide_available else None
    surge_m = meteorological_surge_m(wind_data)
    if tide_available:
        total_tide_m = round(astro_val + surge_m, 3)
        low_tide_m = max(0.0, total_tide_m - 0.06)
    else:
        total_tide_m = round(TIDE_UNKNOWN_ASSUMED_M + surge_m, 3)
        low_tide_m = max(0.0, TIDE_BASELINE_M + surge_m - 0.06)

    if not active or p1h_m is None:
        return {
            "schema": HYDROLOGY_SCHEMA,
            "available": False,
            "reason": "Sem leituras válidas do Alerta Rio para cálculo hidrológico.",
            "parameters": {
                "area_km2": AREA_KM2,
                "thalweg_km": round(MAIN_THALWEG_M / 1000.0, 2),
                "tc_h": tc_h,
                "cn_ii": CN_II,
                "q_cap_m3s": Q_CAP_M3S,
            },
        }

    # Estimativa central: IDW médio, lambda=0.10, maré total central
    center = _hydro_load(p15_m, p1h_m, p4h_m, cn_eff, 0.10, tc_h, storm_f, total_tide_m)

    # Banda inferior de incerteza: lambda=0.20 (mais abstração), margem barométrica -0.06 m
    low = _hydro_load(p15_m, p1h_m, p4h_m, cn_eff, 0.20, tc_h, storm_f, low_tide_m)

    # Banda superior de incerteza: incorpora dispersão espacial local + lambda=0.05 + +0.12 m de remanso
    std15 = spatial["mm_15m"]["std"] or 0.0
    std1h = spatial["mm_1h"]["std"] or 0.0
    std4h = spatial["mm_4h"]["std"] or 0.0
    p15_hi = min(spatial["mm_15m"]["max"] or 0.0, (p15_m or 0.0) + 0.65 * std15)
    p1h_hi = min(spatial["mm_1h"]["max"] or 0.0, (p1h_m or 0.0) + 0.65 * std1h)
    p4h_hi = min(spatial["mm_4h"]["max"] or 0.0, (p4h_m or 0.0) + 0.65 * std4h)
    hi_tide = total_tide_m + (0.06 if (neighbors or {}).get("estuarine_confirm") else 0.12)
    high = _hydro_load(p15_hi, p1h_hi, p4h_hi, cn_eff, 0.05, tc_h, storm_f, hi_tide)

    # Confirmação externa: sinal separado, nunca altera a classe do modelo
    cor_raw = (cor_stage or {}).get("id")
    cor_id = cor_raw if isinstance(cor_raw, (int, float)) and not isinstance(cor_raw, bool) and math.isfinite(cor_raw) and cor_raw else 1
    sources = []
    if p1h_m >= EXTERNAL_CONFIRM_MIN_P1H_MM:
        if cor_id >= 3:
            sources.append("cor")
        if (neighbors or {}).get("inea_alert"):
            sources.append("inea")
    parts = []
    if "cor" in sources:
        parts.append(f"COR em Estágio {int(cor_id)}")
    if "inea" in sources:
        parts.append("INEA com alerta em bacia vizinha")
    external = {
        "active": bool(sources),
        "sources": sources,
        "note": f"Confirmação externa: {'; '.join(parts)}. Não altera a classe do modelo." if sources else None,
    }

    classes = [risk_class(m["load_ratio"]) for m in (low, center, high)]
    idx = [RISK_CLASSES.index(c) for c in classes]
    band_min, band_max = RISK_CLASSES[min(idx)], RISK_CLASSES[max(idx)]
    center_class = classes[1]
    loads = [low["load_ratio"], center["load_ratio"], high["load_ratio"]]

    return {
        "schema": HYDROLOGY_SCHEMA,
        "available": True,
        "inputs": {
            "p15_idw_mm": p15_m,
            "p1h_idw_mm": p1h_m,
            "p4h_idw_mm": p4h_m,
            "p96_idw_mm": p96_m,
            "p1h_spatial_std_mm": spatial["mm_1h"]["std"],
            "station_count": spatial["mm_1h"]["n"],
        },
        "parameters": {
            "area_km2": AREA_KM2,
            "thalweg_km": round(MAIN_THALWEG_M / 1000.0, 2),
            "tc_h": tc_h,
            "tc_min": round(tc_h * 60.0, 1),
            "cn_ii": CN_II,
            "cn_effective": cn_eff,
            "amc_class": amc_label,
            "s_mm": center["s_mm"],
            "ia_mm": center["ia_mm"],
            "q_cap_m3s": Q_CAP_M3S,
            "storm_factor": storm_f,
        },
        "hydrograph": {
            "qe_1h_mm": center["qe_1h_mm"],
            "qe_4h_mm": center["qe_4h_mm"],
            "qp_scs_1h_m3s": center["qp_scs_1h_m3s"],
            "qp_scs_4h_m3s": center["qp_scs_4h_m3s"],
            "qp_rational_15m_m3s": center["qp_rational_15m_m3s"],
            "qp_effective_m3s": center["qp_effective_m3s"],
            "qp_band_m3s": [low["qp_effective_m3s"], high["qp_effective_m3s"]],
        },
        "tide_hydraulics": {
            "tide_available": tide_available,
            "astro_tide_m": round(astro_val, 3) if tide_available else None,
            "assumed_astro_tide_m": None if tide_available else TIDE_UNKNOWN_ASSUMED_M,
            "meteo_surge_m": surge_m,
            "total_tide_m": total_tide_m,
            "psi_foz": center["psi_foz"],
            "effective_capacity_m3s": round(Q_CAP_M3S * center["psi_foz"], 1),
        },
        "flood_risk": {
            "risk_class": center_class,
            "risk_label": RISK_LABELS[center_class],
            "band": [band_min, band_max],
            "band_label": risk_band_label(band_min, band_max),
            "load_ratio": center["load_ratio"],
            "load_ratio_band": [min(loads), max(loads)],
            "thresholds": {
                "moderado": RISK_MODERATE_LOAD,
                "alto": RISK_HIGH_LOAD,
                "muito_alto": RISK_VERY_HIGH_LOAD,
            },
            "tide_assumed": not tide_available,
            "tide_note": None if tide_available else TIDE_ASSUMED_NOTE,
            "external_confirmation": external,
            "calibrated": False,
            "note": FLOOD_RISK_NOTE,
        },
        "limitation": (
            "Modelo paramétrico acoplado (IDW + SCS-CN + HU Triangular + Racional 15m + Remanso): "
            "a ausência de régua/linígrafo público no Faria–Timbó gera faixa de incerteza em Ia e maré meteorológica; "
            "a classe de risco é qualitativa e não calibrada estatisticamente."
        ),
    }


def _finite_rain(value):
    return (
        isinstance(value, (int, float)) and not isinstance(value, bool)
        and math.isfinite(value) and value >= 0
    )


def _forecast_unavailable():
    return {
        "schema": FORECAST_HYDROLOGY_SCHEMA,
        "available": False,
        "reason": "Previsão incompleta para as próximas 24 h.",
    }


def _forecast_tide_height(curve, hour):
    """Maior altura astronômica da curva dentro de ±1 h da hora (None sem dado)."""
    best = None
    for item in curve if isinstance(curve, list) else []:
        try:
            stamp = datetime.fromisoformat(item["time"])
            height = item["height"]
        except (KeyError, TypeError, ValueError):
            continue
        if (
            stamp.tzinfo is None or isinstance(height, bool)
            or not isinstance(height, (int, float)) or not math.isfinite(height)
        ):
            continue
        if abs((stamp - hour).total_seconds()) <= 3600 and (best is None or height > best):
            best = float(height)
    return best


def evaluate_forecast_hydrology(samples_by_point, end, tide_state=None, wind_data=None):
    """Estimativa SEPARADA de risco por chuva prevista (Open-Meteo/GFS) para as 24 h seguintes.

    Função pura e independente de evaluate_hydrology: nunca alimenta o risco em tempo real,
    notificações ou a tabela de previsões. As amostras são somas horárias terminadas em cada instante
    (mesma convenção de monitor.readings_at).
    """
    # Entradas validadas explicitamente; erros de programação não são mascarados como dado incompleto.
    if not isinstance(samples_by_point, dict) or not isinstance(end, datetime) or end.tzinfo is None:
        return _forecast_unavailable()
    end = end.astimezone(timezone.utc)
    hour = timedelta(hours=1)
    series = {}
    for pid, _, _ in BASIN_POINTS:
        data = samples_by_point.get(pid)
        if not isinstance(data, dict):
            return _forecast_unavailable()
        series[pid] = data
        for offset in range(-2, 25):
            if not _finite_rain(data.get(end + offset * hour)):
                return _forecast_unavailable()

    tide_state = tide_state if isinstance(tide_state, dict) else {}
    wind_data = wind_data if isinstance(wind_data, dict) else None
    curve = tide_state.get("curve")
    surge_m = max(0.0, meteorological_surge_m(wind_data))
    for item in ((wind_data or {}).get("next_hours") or []):
        if isinstance(item, dict):
            surge_m = max(surge_m, meteorological_surge_m({"current": item}))
    tc_h = concentration_time_hours()

    rows = []
    point_max_window = 0.0
    for step in range(1, 25):
        h = end + step * hour
        stations = []
        for pid, lat, lon in BASIN_POINTS:
            data = series[pid]
            stations.append({
                "lat": lat, "lon": lon,
                "mm_1h": float(data[h]),
                "mm_4h": sum(float(data[h - k * hour]) for k in range(4)),
            })
        spatial = idw_basin_rain(stations)
        p1h_mean, p4h_mean = spatial["mm_1h"]["mean"], spatial["mm_4h"]["mean"]
        p1h_hi, p4h_hi = spatial["mm_1h"]["max"], spatial["mm_4h"]["max"]
        point_max_window = max(point_max_window, p1h_hi)

        # Antecedente: soma parcial (limite inferior) das amostras disponíveis em (h-96h, h]
        floor_96 = h - 96 * hour
        known = sum(
            sum(float(v) for stamp, v in data.items() if floor_96 < stamp <= h and _finite_rain(v))
            for data in series.values()
        ) / len(series)
        cn_eff, amc_label = adjust_cn_amc(max(12.7, known))

        astro = _forecast_tide_height(curve, h)
        assumed = astro is None
        if assumed:
            total_tide = TIDE_UNKNOWN_ASSUMED_M + surge_m
            low_tide = max(0.0, TIDE_BASELINE_M + surge_m - 0.06)
        else:
            total_tide = astro + surge_m
            low_tide = max(0.0, total_tide - 0.06)

        low = _hydro_load(None, p1h_mean, p4h_mean, cn_eff, 0.20, tc_h, 1.0, low_tide)
        centre = _hydro_load(None, p1h_mean, p4h_mean, cn_eff, 0.10, tc_h, 1.0, total_tide)
        high = _hydro_load(
            FORECAST_PEAK_15M_FRACTION * p1h_hi, p1h_hi, p4h_hi, cn_eff, 0.05, tc_h, 1.0, total_tide + 0.12,
        )
        rows.append({
            "h": h, "low": low["load_ratio"], "centre": centre["load_ratio"], "high": high["load_ratio"],
            "p1h": p1h_mean, "p4h": p4h_mean, "known": known, "amc": amc_label,
            "tide": total_tide, "assumed": assumed,
        })

    max_low = max(r["low"] for r in rows)
    max_centre = max(r["centre"] for r in rows)
    max_high = max(r["high"] for r in rows)
    peak_row = max(rows, key=lambda r: (r["centre"], r["high"])) if max_high > 0 else None

    classes = [risk_class(v) for v in (max_low, max_centre, max_high)]
    idx = [RISK_CLASSES.index(c) for c in classes]
    band_min, band_max = RISK_CLASSES[min(idx)], RISK_CLASSES[max(idx)]
    loads = [max_low, max_centre, max_high]
    # Maré assumida se qualquer hora que determina a faixa baixa, central ou alta (ou o pico) a assumiu
    deciding = [peak_row, max(rows, key=lambda r: r["low"]), max(rows, key=lambda r: r["centre"]),
                max(rows, key=lambda r: r["high"])] if peak_row else []
    assumed = any(r["assumed"] for r in deciding)

    return {
        "schema": FORECAST_HYDROLOGY_SCHEMA,
        "available": True,
        "source": "Open-Meteo · GFS (modelo)",
        "window": {"start": end.isoformat(), "end": (end + 24 * hour).isoformat()},
        "peak": {
            "start": (peak_row["h"] - hour).isoformat(),
            "end": peak_row["h"].isoformat(),
            "p1h_mm": round(peak_row["p1h"], 2),
            "p4h_mm": round(peak_row["p4h"], 2),
            "tide_total_m": round(peak_row["tide"], 3),
        } if peak_row else None,
        "inputs": {
            "p1h_point_max_mm": round(point_max_window, 2),
            "antecedent_known_mm": round(peak_row["known"], 1) if peak_row else None,
            "amc_class": peak_row["amc"] if peak_row else None,
        },
        "forecast_risk": {
            "risk_class": classes[1],
            "band": [band_min, band_max],
            "band_label": risk_band_label(band_min, band_max),
            "load_ratio": max_centre,
            "load_ratio_band": [min(loads), max(loads)],
            "tide_assumed": assumed,
            "tide_note": TIDE_ASSUMED_NOTE if assumed else None,
            "calibrated": False,
        },
        "limitation": (
            "Estimativa separada, baseada em previsão horária do modelo GFS (não em chuva medida): "
            "não capta pancadas curtas e localizadas; entra no aviso só como antecipação rotulada, nunca sozinha. "
            "Classe qualitativa, sem calibração estatística."
        ),
    }


def validate_historical_cases():
    """Checagem de consistência sobre casos documentados (2024 e 2026) + cenários sem cheia.

    Não é uma calibração: verifica apenas que a classe de risco do modelo é "alto" ou
    superior nos casos com cheia e inferior a "alto" nos cenários sem cheia.
    """
    alto_idx = RISK_CLASSES.index("alto")
    tc_h = concentration_time_hours()
    cases = [
        ("Tempo seco (0 mm)", 0.0, 0.0, 0.0, 5.0, 0.45, 1.0, False),
        ("Chuva fraca (3 mm/1h)", 1.0, 3.0, 4.0, 5.0, 0.60, 1.0, False),
        ("07 nov 2026 · Faria–Timbó", 10.0, 31.3, 34.2, 25.0, 0.75, 1.0, True),
        ("04 fev 2024 · Fiocruz/Av. Brasil", 16.0, 38.0, 48.0, 40.0, 0.40, 1.0, True),
        ("09 fev 2026 · Manguinhos (preamar + AMC III)", 18.0, 42.0, 75.0, 159.0, 0.97, 1.10, True),
    ]
    results = []
    for label, p15, p1h, p4h, p96, tide_m, storm_f, expected_flood in cases:
        cn, amc = adjust_cn_amc(p96)
        res = _hydro_load(p15, p1h, p4h, cn, 0.10, tc_h, storm_f, tide_m)
        cls = risk_class(res["load_ratio"])
        predicted = RISK_CLASSES.index(cls) >= alto_idx
        results.append({
            "label": label,
            "amc": amc,
            "qp_m3s": res["qp_effective_m3s"],
            "load_ratio": res["load_ratio"],
            "risk_class": cls,
            "expected_flood": expected_flood,
            "hit": predicted == expected_flood,
        })
    return results
