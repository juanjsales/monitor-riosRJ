"""Testes automatizados offline para os módulos do Monitor Faria-Timbó."""
from contextlib import closing
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
import sys
import unittest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from alerta_rio import BRT, classify_rain_1h, parse_landslide_html, parse_mc_json
from avaliacao_medida import hourly_source_coverage
from bacias_vizinhas import evaluate_neighbor_basins, parse_inea_feed
from cartografia import orient_map
from cor_status import parse_cor_stage
from hidrologia import (
    BASIN_POINTS, FORECAST_HYDROLOGY_SCHEMA, HYDROLOGY_SCHEMA, RISK_CLASSES, TIDE_ASSUMED_NOTE,
    TIDE_UNKNOWN_ASSUMED_M, adjust_cn_amc, evaluate_forecast_hydrology, evaluate_hydrology, idw_basin_rain,
    risk_class, scs_runoff, validate_historical_cases,
)
from mares import TIDES_PATH, interpolate_tide, tide_state, tide_window
from medicoes import parse_hourly, parse_observed
from percurso import build_route
from monitor import _enrich_live_payload
from previos import evaluate, evaluate_realtime
from vento import analyze_station_propagation, analyze_wind_snapshot, compass_label, parse_wind_response


class AlertaRioTests(unittest.TestCase):
    def test_classify_rain_1h_official_thresholds(self):
        self.assertEqual(classify_rain_1h(None)["code"], "missing")
        self.assertEqual(classify_rain_1h(0.0)["code"], "seco")
        self.assertEqual(classify_rain_1h(0.2)["code"], "fraca")
        self.assertEqual(classify_rain_1h(5.0)["code"], "fraca")
        self.assertEqual(classify_rain_1h(5.1)["code"], "moderada")
        self.assertEqual(classify_rain_1h(25.1)["code"], "forte")
        self.assertEqual(classify_rain_1h(50.1)["code"], "muito-forte")

    def test_parse_mc_json_handles_nd_and_commas(self):
        sample = json.dumps({
            "data": {"dst": False, "data": "18:50 - 10/12/2026"},
            "13": {
                "name": "Piedade", "lat": -22.8918, "long": -43.3100,
                "horaLeitura": "10/12/2026 - 18:45",
                "ch05m": "1,2", "ch10m": "2,4", "ch15m": "4,6",
                "ch01h": "16,8", "ch04h": "22,0", "ch24h": "ND", "ch96h": "105,4", "mes": "120,0",
            },
        })
        now = datetime(2026, 12, 10, 18, 55, tzinfo=BRT).astimezone(timezone.utc)
        parsed = parse_mc_json(sample, now)
        self.assertTrue(parsed["fresh"])
        self.assertEqual(len(parsed["stations"]), 1)
        st = parsed["stations"][0]
        self.assertAlmostEqual(st["mm_15m"], 4.6)
        self.assertAlmostEqual(st["mm_1h"], 16.8)
        self.assertIsNone(st["mm_24h"])
        self.assertEqual(st["intensity"]["code"], "moderada")

    def test_parse_landslide_html(self):
        html = """
        <table><tbody>
          <tr><th>Baía de Guanabara</th><th>Baixa</th></tr>
          <tr><th>Zona Sul</th><th>Média</th></tr>
        </tbody></table>
        """
        parsed = parse_landslide_html(html)
        self.assertEqual(parsed["guanabara"], "Baixa")
        self.assertEqual(parsed["basins"]["Zona Sul"], "Média")


class CorAndCemadenTests(unittest.TestCase):
    def test_hourly_reserve_uses_recent_station_reading_across_utc_midnight(self):
        code = "330455732A"
        now = datetime(2026, 12, 11, 1, 10, tzinfo=timezone.utc)
        data = {"estacao": {"codEstacao": code}, "horarios": ["23h", "0h", "1h", "2h"],
                "datas": ["10/12/2026", "11/12/2026"],
                "acumulados": [[26, None, None, None], [None, 0, None, 25]]}
        reading = parse_hourly(data, code, now)
        self.assertEqual(reading["mm_1h"], 0)
        self.assertEqual(reading["end"], "2026-12-11T00:00:00+00:00")
        self.assertIsNone(parse_hourly(data, code, now + timedelta(minutes=6)))
        self.assertIsNone(parse_hourly(data, "330455733A", now))
        data["acumulados"][1][2] = 15
        self.assertEqual(parse_hourly(data, code, now, completed_only=True)["mm_1h"], 0)

    def test_source_coverage_counts_unique_hours_in_utc(self):
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute("CREATE TABLE estacoes_medidas (source TEXT, reading_time TEXT, mm_1h REAL)")
            db.executemany("INSERT INTO estacoes_medidas VALUES (?, ?, ?)", [
                ("alerta_rio", "2026-12-10T21:25:00-03:00", 0),
                ("alerta_rio", "2026-12-11T00:50:00+00:00", 2),
                ("cemaden_horario", "2026-12-11T00:00:00+00:00", 0),
                ("cemaden_horario", "2026-12-11T01:00:00+00:00", None),
                ("cemaden", "2026-12-11T01:30:00+00:00", 7),
            ])
            coverage = hourly_source_coverage(db)
        expected = {datetime(2026, 12, 11, tzinfo=timezone.utc)}
        self.assertEqual(coverage["alerta_rio"], expected)
        self.assertEqual(coverage["cemaden_horario"], expected)

    def test_parse_cor_stage(self):
        stage = parse_cor_stage('{"cor":"#228d46","estagio":"Estágio 2","id":2,"inicio":"2026-12-10T18:00:00Z"}')
        self.assertEqual(stage["id"], 2)
        self.assertEqual(stage["stage"], "Estágio 2")
        with self.assertRaises(ValueError):
            parse_cor_stage('{"id":9,"estagio":"Inválido"}')

    def test_parse_cemaden_observed(self):
        raw = 'estacoes([{"atualizado":"2026-12-10 21:40:00 UTC","estacao":[{"codestacao":"330455732A","acumulado":12.4,"latitude":-22.869,"longitude":-43.265}]}]);'
        now = datetime(2026, 12, 10, 21, 50, tzinfo=timezone.utc)
        obs = parse_observed(raw, now)
        self.assertTrue(obs["fresh"])
        self.assertEqual(obs["entries"][0]["mm"], 12.4)
        self.assertAlmostEqual(obs["age_minutes"], 10.0)


class TideAndRiskTests(unittest.TestCase):
    def test_tide_cross_year_boundary_coverage(self):
        issued = datetime(2026, 12, 31, 18, 0, tzinfo=BRT)
        upcoming, coverage, source = tide_window(issued, TIDES_PATH)
        self.assertIsNotNone(coverage)
        self.assertGreaterEqual(len(upcoming), 3)
        self.assertIn("2027-01-01", upcoming[-1]["time"])
        state = tide_state(issued, TIDES_PATH)
        self.assertIsNotNone(state["current"])
        self.assertGreater(len(state["curve"]), 40)

    def test_interpolate_tide_midpoint_and_phase(self):
        t0 = datetime(2026, 12, 10, 6, 0, tzinfo=BRT)
        t1 = datetime(2026, 12, 10, 12, 0, tzinfo=BRT)
        extremes = [
            (t0, {"time": t0.isoformat(), "height": 0.2, "kind": "baixa-mar"}),
            (t1, {"time": t1.isoformat(), "height": 1.2, "kind": "preamar"}),
        ]
        mid = interpolate_tide(datetime(2026, 12, 10, 9, 0, tzinfo=BRT), extremes)
        self.assertAlmostEqual(mid["height_m"], 0.7, places=2)
        self.assertEqual(mid["phase"], "enchente")

    def test_evaluate_realtime_escalation(self):
        now = datetime(2026, 12, 10, 19, 0, tzinfo=BRT).astimezone(timezone.utc)
        ar = {
            "fresh": True,
            "stations": [{"name": "Piedade", "mm_15m": 12.0, "mm_1h": 30.0, "mm_4h": 40.0, "mm_24h": 55.0, "mm_96h": 110.0}],
        }
        tide_info = {"current": {"phase": "estofo de preamar", "height_m": 1.0}}
        rt = evaluate_realtime(ar, {"fresh": True, "entries": []}, tide_info, [], {"matches": []}, {"id": 3, "stage": "Estágio 3"}, now)
        self.assertEqual(rt["level"], "critico")
        self.assertTrue(rt["raining_now"])
        self.assertTrue(rt["saturated"])
        self.assertTrue(rt["near_high_tide"])


class GeometryAndReferencesTests(unittest.TestCase):
    def test_water_route_connects_cleanly(self):
        hydro = json.loads((ROOT / "hidrografia.json").read_text(encoding="utf-8"))
        route = build_route(hydro)
        self.assertEqual([b["id"] for b in route["branches"]], ["Faria", "Timbó"])
        self.assertEqual(route["common"][-1]["kind"], "tidal")

    def test_references_catalog_valid(self):
        refs = json.loads((ROOT / "referencias.json").read_text(encoding="utf-8"))
        self.assertAlmostEqual(refs["basin_metrics"]["drainage_area_km2"], 62.85)
        self.assertGreaterEqual(len(refs["sections"]), 4)

    def test_all_watercourses_have_headwaters(self):
        hydro = json.loads((ROOT / "hidrografia.json").read_text(encoding="utf-8"))
        all_codes = {f["properties"].get("cod_hidro") for f in hydro["features"] if f["properties"].get("cod_hidro")}
        head_codes = {h.get("cod_hidro") for h in hydro.get("headwaters", [])}
        self.assertEqual(len(all_codes), 21)
        self.assertEqual(head_codes, all_codes)
        for head in hydro["headwaters"]:
            self.assertEqual(len(head["point"]), 2)
            self.assertTrue(head.get("region"))
            self.assertTrue(head.get("label"))
            self.assertIn(head.get("nature"), {"natural", "galeria", "canal", "confluencia"})
        reoriented = orient_map(hydro)
        self.assertEqual({h["cod_hidro"] for h in reoriented["headwaters"]}, all_codes)


class WindAndCloudSteeringTests(unittest.TestCase):
    def test_compass_and_upstream_to_downstream_steering(self):
        self.assertEqual(compass_label(180), "S")
        # Vento em 700 hPa soprando DE WSW (252°) -> nuvem vai PARA ENE (72°), eixo montante->jusante
        snap = analyze_wind_snapshot({
            "time": "2026-12-10T21:00:00+00:00",
            "wind_speed_10m": 24.0, "wind_direction_10m": 160.0, "wind_gusts_10m": 38.0, "pressure_msl": 1007.0,
            "wind_speed_850hPa": 22.0, "wind_direction_850hPa": 150.0,
            "wind_speed_700hPa": 30.0, "wind_direction_700hPa": 252.0,
        })
        self.assertEqual(snap["bay_surge"]["risk"], "alto")
        self.assertEqual(snap["level_700hpa"]["regime"], "montante_jusante")
        self.assertTrue(snap["level_850hpa"]["orographic_lift"])

    def test_station_propagation_identifies_upstream_focus(self):
        ar = {
            "fresh": True,
            "stations": [
                {"id": "13", "mm_15m": 8.4, "mm_1h": 18.0},
                {"id": "9", "mm_15m": 0.2, "mm_1h": 0.4},
            ],
        }
        prop = analyze_station_propagation(ar)
        self.assertTrue(prop["active"])
        self.assertIn("cabeceiras", prop["summary"])

    def test_parse_wind_response_and_risk_escalation(self):
        payload = {
            "hourly": {
                "time": ["2026-12-10T21:00"],
                "wind_speed_10m": [25.0], "wind_direction_10m": [170.0], "wind_gusts_10m": [40.0],
                "pressure_msl": [1006.0], "wind_speed_850hPa": [20.0], "wind_direction_850hPa": [140.0],
                "wind_speed_700hPa": [28.0], "wind_direction_700hPa": [250.0],
            }
        }
        now = datetime(2026, 12, 10, 21, 10, tzinfo=timezone.utc)
        wind = parse_wind_response(payload, now)
        self.assertIsNone(wind["error"])
        ar = {"fresh": True, "stations": [{"name": "Piedade", "mm_15m": 3.0, "mm_1h": 8.0, "mm_4h": 10.0, "mm_24h": 12.0, "mm_96h": 20.0}]}
        rt = evaluate_realtime(ar, {"fresh": True, "entries": []}, {"current": None}, [], {"matches": []}, {"id": 1}, now, wind_data=wind)
        self.assertEqual(rt["level"], "atencao")
        self.assertTrue(any("empilhamento" in r.lower() for r in rt["reasons"]))


class NeighborBasinsAndCertaintyTests(unittest.TestCase):
    def test_neighbor_basins_estuarine_confirm_and_inea_parser(self):
        sample = json.dumps({
            "data": {"dst": False, "data": "19:30 - 10/12/2026"},
            "13": {"name": "Piedade", "ch15m": "0,0", "ch01h": "0,0", "ch04h": "0,0", "ch24h": "0,0", "ch96h": "5,0"},
            "4": {"name": "Alto da Boa Vista", "ch15m": "8,0", "ch01h": "28,0", "ch04h": "35,0", "ch24h": "60,0", "ch96h": "115,0"},
            "18": {"name": "Anchieta", "ch15m": "4,0", "ch01h": "12,0", "ch04h": "18,0", "ch24h": "30,0", "ch96h": "40,0"},
        })
        now = datetime(2026, 12, 10, 19, 35, tzinfo=BRT).astimezone(timezone.utc)
        ar = parse_mc_json(sample, now)
        self.assertGreaterEqual(len(ar["regional_stations"]["maracana_mangue"]), 1)
        inea_parsed = parse_inea_feed('[{"name":"São Cristóvão","level_m":2.4,"status":"alerta"}]')
        nb = evaluate_neighbor_basins(
            ar,
            wind_data={"current": {"bay_surge": {"risk": "alto"}}},
            tide_info={"current": {"phase": "preamar", "height_m": 1.05}},
            inea_data={"configured": True, "readings": inea_parsed},
        )
        self.assertTrue(nb["regional_saturation"])
        self.assertTrue(nb["estuarine_confirm"])
        self.assertTrue(nb["inea_alert"])

        # Chuva zerada no Faria-Timbo não deve gerar falso positivo mesmo com vizinhas cheias
        rt_dry = evaluate_realtime(ar, {"fresh": True, "entries": []}, {"current": {"phase": "preamar", "height_m": 1.05}}, [], {"matches": []}, {"id": 1}, now, neighbors=nb)
        self.assertEqual(rt_dry["level"], "normal")
        self.assertFalse(rt_dry["certainty"]["notify_early"])

    def test_early_notification_and_high_certainty_convergence(self):
        now = datetime(2026, 12, 10, 19, 40, tzinfo=BRT).astimezone(timezone.utc)
        ar = {
            "fresh": True,
            "stations": [
                {"id": "13", "name": "Piedade", "mm_15m": 4.2, "mm_1h": 4.8, "mm_4h": 12.0, "mm_24h": 55.0, "mm_96h": 108.0},
                {"id": "9", "name": "Penha", "mm_15m": 0.0, "mm_1h": 0.0, "mm_4h": 0.0, "mm_24h": 10.0, "mm_96h": 20.0},
            ],
            "regional_stations": {
                "maracana_mangue": [{"name": "Tijuca", "mm_15m": 5.0, "mm_1h": 18.0, "mm_24h": 62.0, "mm_96h": 110.0}],
                "acari_zona_norte": [],
            },
        }
        prop = analyze_station_propagation(ar)
        wind = {"current": {"bay_surge": {"risk": "alto", "note": "Vento SE"}, "level_700hpa": {"regime": "montante_jusante", "note": "700 hPa"}, "level_850hpa": {"orographic_lift": True, "note": "850 hPa"}}}
        tide = {"current": {"phase": "estofo de preamar", "height_m": 1.1}}
        nb = evaluate_neighbor_basins(ar, wind_data=wind, tide_info=tide)
        rt = evaluate_realtime(ar, {"fresh": True, "entries": []}, tide, [], {"matches": []}, {"id": 2, "stage": "Estágio 2"}, now, wind_data=wind, propagation=prop, neighbors=nb)
        self.assertEqual(rt["level"], "observacao")
        self.assertTrue(rt["certainty"]["notify_early"])
        self.assertEqual(rt["certainty"]["score"], 5)
        self.assertEqual(rt["certainty"]["level"], "muito_alta")


_HYDRO_AR = {
    "fresh": True,
    "stations": [
        {"id": "13", "name": "Piedade", "lat": -22.8918, "lon": -43.3100, "mm_15m": 8.0, "mm_1h": 24.0, "mm_4h": 34.0, "mm_24h": 48.0, "mm_96h": 75.0},
        {"id": "23", "name": "Grande Méier", "lat": -22.8980, "lon": -43.2850, "mm_15m": 6.0, "mm_1h": 20.0, "mm_4h": 28.0, "mm_24h": 40.0, "mm_96h": 65.0},
    ],
}
_HYDRO_WIND = {"current": {"surface": {"speed_kmh": 24.0, "from_deg": 165.0, "pressure_hpa": 1006.0}, "level_700hpa": {"regime": "montante_jusante", "speed_kmh": 30.0}}}


class HydrologicalMathTests(unittest.TestCase):
    def test_amc_cn_and_scs_runoff_equations(self):
        cn_dry, cls_dry = adjust_cn_amc(5.0)
        cn_norm, cls_norm = adjust_cn_amc(30.0)
        cn_wet, cls_wet = adjust_cn_amc(90.0)
        self.assertLess(cn_dry, cn_norm)
        self.assertGreater(cn_wet, cn_norm)
        self.assertIn("AMC I", cls_dry)
        self.assertIn("AMC III", cls_wet)
        qe_dry, _, _ = scs_runoff(20.0, cn_dry, lam=0.10)
        qe_wet, _, _ = scs_runoff(20.0, cn_wet, lam=0.10)
        self.assertGreater(qe_wet, qe_dry)

    def test_idw_and_coupled_hydrology_with_uncertainty_band(self):
        ar = {
            "fresh": True,
            "stations": [
                {"id": "13", "name": "Piedade", "lat": -22.8918, "lon": -43.3100, "mm_15m": 8.0, "mm_1h": 24.0, "mm_4h": 34.0, "mm_24h": 48.0, "mm_96h": 75.0},
                {"id": "23", "name": "Grande Méier", "lat": -22.8980, "lon": -43.2850, "mm_15m": 6.0, "mm_1h": 20.0, "mm_4h": 28.0, "mm_24h": 40.0, "mm_96h": 65.0},
            ],
        }
        spatial = idw_basin_rain(ar["stations"])
        self.assertTrue(20.0 <= spatial["mm_1h"]["mean"] <= 24.0)
        wind = {"current": {"surface": {"speed_kmh": 24.0, "from_deg": 165.0, "pressure_hpa": 1006.0}, "level_700hpa": {"regime": "montante_jusante", "speed_kmh": 30.0}}}
        tide = {"current": {"height_m": 1.05, "phase": "preamar"}}
        hy = evaluate_hydrology(ar, tide, wind_data=wind)
        self.assertTrue(hy["available"])
        self.assertGreater(hy["tide_hydraulics"]["meteo_surge_m"], 0.05)
        self.assertLess(hy["tide_hydraulics"]["psi_foz"], 0.90)
        self.assertEqual(hy["schema"], 2)
        self.assertNotIn("flood_probability", hy)
        fr = hy["flood_risk"]
        lo, hi = fr["band"]
        self.assertLessEqual(RISK_CLASSES.index(lo), RISK_CLASSES.index(fr["risk_class"]))
        self.assertLessEqual(RISK_CLASSES.index(fr["risk_class"]), RISK_CLASSES.index(hi))
        self.assertEqual(hy["tide_hydraulics"]["astro_tide_m"], 1.05)
        self.assertFalse(fr["tide_assumed"])
        self.assertFalse(fr["calibrated"])

    def test_risk_class_boundaries(self):
        expected = [(0, "baixo"), (0.399, "baixo"), (0.4, "moderado"), (0.999, "moderado"),
                    (1.0, "alto"), (1.249, "alto"), (1.25, "muito_alto")]
        for ratio, cls in expected:
            self.assertEqual(risk_class(ratio), cls, ratio)

    def test_missing_tide_assumes_high_tide_never_lowers_risk(self):
        ref = evaluate_hydrology(_HYDRO_AR, {"current": {"height_m": 0.65}}, wind_data=_HYDRO_WIND)
        for tide in (None, {"current": None}, {"current": {"height_m": None}}, {"current": {"height_m": "1.0"}},
                     {"current": {"height_m": True}}):
            hy = evaluate_hydrology(_HYDRO_AR, tide, wind_data=_HYDRO_WIND)
            fr, th = hy["flood_risk"], hy["tide_hydraulics"]
            self.assertTrue(fr["tide_assumed"], tide)
            self.assertTrue(fr["tide_note"])
            self.assertFalse(th["tide_available"])
            self.assertIsNone(th["astro_tide_m"])
            self.assertEqual(th["assumed_astro_tide_m"], 0.85)
            self.assertGreaterEqual(fr["load_ratio"], ref["flood_risk"]["load_ratio"])
            band = fr["load_ratio_band"]
            self.assertLessEqual(band[0], fr["load_ratio"])
            self.assertLessEqual(fr["load_ratio"], band[1])
        zero = evaluate_hydrology(_HYDRO_AR, {"current": {"height_m": 0.0}}, wind_data=_HYDRO_WIND)
        self.assertFalse(zero["flood_risk"]["tide_assumed"])
        self.assertEqual(zero["tide_hydraulics"]["astro_tide_m"], 0.0)
        self.assertIsNone(zero["tide_hydraulics"]["assumed_astro_tide_m"])

    def test_external_confirmation_does_not_change_class(self):
        tide = {"current": {"height_m": 0.8}}
        base = evaluate_hydrology(_HYDRO_AR, tide, wind_data=_HYDRO_WIND)
        conf = evaluate_hydrology(_HYDRO_AR, tide, wind_data=_HYDRO_WIND, cor_stage={"id": 3},
                                  neighbors={"inea_alert": True})
        self.assertEqual(base["flood_risk"]["risk_class"], conf["flood_risk"]["risk_class"])
        self.assertEqual(base["flood_risk"]["load_ratio"], conf["flood_risk"]["load_ratio"])
        self.assertFalse(base["flood_risk"]["external_confirmation"]["active"])
        ext = conf["flood_risk"]["external_confirmation"]
        self.assertTrue(ext["active"])
        self.assertEqual(ext["sources"], ["cor", "inea"])
        self.assertIn("Não altera a classe", ext["note"])
        weak_ar = {"fresh": True, "stations": [dict(_HYDRO_AR["stations"][0], mm_1h=3.0, mm_15m=1.0, mm_4h=4.0)]}
        weak = evaluate_hydrology(weak_ar, tide, cor_stage={"id": 3}, neighbors={"inea_alert": True})
        self.assertFalse(weak["flood_risk"]["external_confirmation"]["active"])
        self.assertIsNone(weak["flood_risk"]["external_confirmation"]["note"])

    def test_external_confirmation_ignores_non_finite_cor_id(self):
        tide = {"current": {"height_m": 0.8}}
        for bad in (float("inf"), float("-inf"), float("nan")):
            hy = evaluate_hydrology(_HYDRO_AR, tide, wind_data=_HYDRO_WIND, cor_stage={"id": bad})
            self.assertNotIn("cor", hy["flood_risk"]["external_confirmation"]["sources"])
            self.assertFalse(hy["flood_risk"]["external_confirmation"]["active"])

    def test_unavailable_branch_carries_schema(self):
        hy = evaluate_hydrology({"fresh": False, "stations": []}, None)
        self.assertFalse(hy["available"])
        self.assertEqual(hy["schema"], 2)

    def test_previos_reasons_use_class_without_percent(self):
        now = datetime(2026, 12, 10, 19, 0, tzinfo=BRT).astimezone(timezone.utc)
        ar = {"fresh": True, "stations": [{"name": "Piedade", "mm_15m": 0.0, "mm_1h": 1.0, "mm_4h": 1.0, "mm_24h": 1.0, "mm_96h": 1.0}]}
        hydro = {
            "schema": 2, "available": True,
            "hydrograph": {"qp_effective_m3s": 95.0},
            "tide_hydraulics": {"effective_capacity_m3s": 95.0},
            "flood_risk": {"load_ratio": 1.0, "risk_class": "alto", "risk_label": "Alto",
                           "band_label": "moderado a alto", "tide_assumed": True},
        }
        tide = {"current": {"phase": "vazante", "height_m": 0.3}}
        rt = evaluate_realtime(ar, {"fresh": True, "entries": []}, tide, [], {"matches": []}, {"id": 1}, now, hydrology=hydro)
        self.assertEqual(rt["level"], "atencao")
        text = " ".join(rt["reasons"])
        self.assertIn("risco do modelo alto", text)
        self.assertIn("faixa moderado a alto", text)
        self.assertIn("Maré sem dado", text)
        self.assertNotIn("%", text)
        hydro["flood_risk"]["load_ratio"] = 0.999
        rt = evaluate_realtime(ar, {"fresh": True, "entries": []}, tide, [], {"matches": []}, {"id": 1}, now, hydrology=hydro)
        self.assertNotEqual(rt["level"], "atencao")
        self.assertIn("R=0.99;", " ".join(rt["reasons"]))
        hydro["flood_risk"]["load_ratio"] = 0.496
        rt = evaluate_realtime(ar, {"fresh": True, "entries": []}, tide, [], {"matches": []}, {"id": 1}, now, hydrology=hydro)
        self.assertIn("R=0.49;", " ".join(rt["reasons"]))
        legacy = {"available": True, "flood_probability": {"load_ratio": 2.0}}
        rt = evaluate_realtime(ar, {"fresh": True, "entries": []}, tide, [], {"matches": []}, {"id": 1}, now, hydrology=legacy)
        self.assertIn("level", rt)

    def test_neighbor_basins_tolerate_missing_tide_height(self):
        nb = evaluate_neighbor_basins({"fresh": True, "stations": []}, tide_info={"current": {"phase": "vazante", "height_m": None}})
        self.assertFalse(nb["estuarine_confirm"])

    def test_historical_flood_backtest_consistency(self):
        results = validate_historical_cases()
        self.assertEqual(len(results), 5)
        self.assertTrue(all(r["hit"] for r in results), f"Backtest falhou: {results}")
        nov = next(r for r in results if "07 nov 2026" in r["label"])
        fev = next(r for r in results if "09 fev 2026" in r["label"])
        self.assertGreater(fev["qp_m3s"], nov["qp_m3s"])
        self.assertTrue(all("prob_pct" not in r and r["risk_class"] in RISK_CLASSES for r in results))


class LivePayloadUpgradeTests(unittest.TestCase):
    def _live(self, hydrology):
        return {
            "captured": "2026-12-10T22:00:00+00:00",
            "alerta_rio": _HYDRO_AR,
            "tide_state": {"current": {"phase": "preamar", "height_m": 1.05}},
            "wind": {"current": {"surface": _HYDRO_WIND["current"]["surface"], "level_700hpa": {"regime": "montante_jusante", "speed_kmh": 30.0, "note": "700 hPa"}}},
            "cor_stage": {"id": 1},
            "neighbors": {},
            "hydrology": hydrology,
            "realtime": {"level": "normal", "certainty": {"score": 0}, "reasons": [], "cruzamento": {"signals": []}},
        }

    def test_legacy_snapshot_is_upgraded_and_realtime_recomputed(self):
        live = self._live({"available": True, "flood_probability": {"load_ratio": 0.5, "prob_pct": 30.0}})
        out = _enrich_live_payload(live)
        self.assertEqual(out["hydrology"]["schema"], HYDROLOGY_SCHEMA)
        self.assertNotIn("flood_probability", out["hydrology"])
        self.assertIn("flood_risk", out["hydrology"])
        self.assertIn("maxima", out["realtime"])

    def test_schema2_snapshot_left_untouched(self):
        hy = {"schema": 2, "available": True, "marker": "keep"}
        live = self._live(hy)
        before = json.dumps(live, sort_keys=True)
        out = _enrich_live_payload(live)
        # Só ganha ultimos_bons (último dado bom p/ exibição com idade).
        self.assertIn("ultimos_bons", out)
        sem_novo = {k: v for k, v in out.items() if k != "ultimos_bons"}
        self.assertEqual(json.dumps(sem_novo, sort_keys=True), before)

    def test_non_dict_hydrology_and_missing_alerta_rio_do_not_crash(self):
        for bad in ("x", [1]):
            live = self._live(bad)
            live.pop("alerta_rio")
            out = _enrich_live_payload(live)
            self.assertEqual(out["hydrology"]["schema"], HYDROLOGY_SCHEMA)
            self.assertFalse(out["hydrology"]["available"])

    def test_non_dict_inputs_do_not_crash(self):
        for bad in (["a"], "texto"):
            live = self._live({"available": True, "flood_probability": {}})
            live["alerta_rio"] = bad
            live["tide_state"] = bad
            live["cor_stage"] = bad
            live.pop("neighbors")
            out = _enrich_live_payload(live)
            self.assertEqual(out["hydrology"]["schema"], HYDROLOGY_SCHEMA)
            self.assertIsInstance(out["neighbors"], dict)


_FH = timedelta(hours=1)
_FEND = datetime(2026, 12, 15, 12, tzinfo=timezone.utc)


def _forecast_samples(overrides=None, base=0.0, back=2, past=None):
    """Séries horárias por ponto: end-back h .. end+24 h; `past` = {deslocamento_h: mm} para chuva anterior."""
    overrides = overrides or {}
    out = {}
    for pid, _, _ in BASIN_POINTS:
        data = {_FEND + k * _FH: overrides.get(k, base) for k in range(-back, 25)}
        for k, v in (past or {}).items():
            data[_FEND + k * _FH] = v
        out[pid] = data
    return out


def _flat_curve(height, hours_back=4):
    return {"curve": [
        {"time": (_FEND + timedelta(minutes=30 * i) - hours_back * _FH).isoformat(), "height": height}
        for i in range(0, 2 * (24 + hours_back) + 3)
    ]}


class ForecastHydrologyTests(unittest.TestCase):
    def test_uniform_30mm_reference_value_and_peak_hour(self):
        out = evaluate_forecast_hydrology(_forecast_samples({5: 30.0}), _FEND, _flat_curve(0.50))
        self.assertTrue(out["available"])
        self.assertEqual(out["schema"], FORECAST_HYDROLOGY_SCHEMA)
        fr = out["forecast_risk"]
        self.assertAlmostEqual(fr["load_ratio"], 1.145, places=2)
        self.assertEqual(fr["risk_class"], "alto")
        self.assertFalse(fr["calibrated"])
        self.assertNotIn("flood_risk", out)
        self.assertEqual(out["peak"]["start"], (_FEND + 4 * _FH).isoformat())
        self.assertEqual(out["peak"]["end"], (_FEND + 5 * _FH).isoformat())
        self.assertAlmostEqual(out["peak"]["p1h_mm"], 30.0, places=1)
        self.assertEqual(out["window"], {"start": _FEND.isoformat(), "end": (_FEND + 24 * _FH).isoformat()})
        lo, hi = fr["band"]
        self.assertLessEqual(RISK_CLASSES.index(lo), RISK_CLASSES.index(fr["risk_class"]))
        self.assertGreaterEqual(RISK_CLASSES.index(hi), RISK_CLASSES.index(fr["risk_class"]))
        self.assertLessEqual(fr["load_ratio_band"][0], fr["load_ratio"])
        self.assertGreaterEqual(fr["load_ratio_band"][1], fr["load_ratio"])
        self.assertEqual(out["inputs"]["p1h_point_max_mm"], 30.0)

    def test_zero_rain_is_available_baixo_without_peak(self):
        out = evaluate_forecast_hydrology(_forecast_samples(), _FEND, _flat_curve(0.50))
        self.assertTrue(out["available"])
        self.assertEqual(out["forecast_risk"]["risk_class"], "baixo")
        self.assertEqual(out["forecast_risk"]["band"], ["baixo", "baixo"])
        self.assertIsNone(out["peak"])
        self.assertIsNone(out["inputs"]["antecedent_known_mm"])
        self.assertIsNone(out["inputs"]["amc_class"])
        self.assertFalse(out["forecast_risk"]["tide_assumed"])

    def test_incomplete_input_is_unavailable_without_forecast_risk(self):
        missing_hour = _forecast_samples({5: 30.0})
        del missing_hour["piedade"][_FEND + 10 * _FH]
        missing_point = _forecast_samples({5: 30.0})
        del missing_point["manguinhos"]
        short_tail = _forecast_samples({5: 30.0})
        del short_tail["pilares"][_FEND + 24 * _FH]
        no_past = _forecast_samples({5: 30.0}, back=1)
        for bad in (missing_hour, missing_point, short_tail, no_past, {}, None, "x"):
            out = evaluate_forecast_hydrology(bad, _FEND, _flat_curve(0.50))
            self.assertFalse(out["available"])
            self.assertEqual(out["schema"], FORECAST_HYDROLOGY_SCHEMA)
            self.assertEqual(out["reason"], "Previsão incompleta para as próximas 24 h.")
            self.assertNotIn("forecast_risk", out)
        self.assertFalse(evaluate_forecast_hydrology(_forecast_samples(), datetime(2026, 12, 15, 12))["available"])

    def test_hour_in_progress_is_part_of_the_window(self):
        out = evaluate_forecast_hydrology(_forecast_samples({1: 30.0}), _FEND, _flat_curve(0.50))
        self.assertEqual(out["peak"]["end"], (_FEND + _FH).isoformat())
        self.assertEqual(out["forecast_risk"]["risk_class"], "alto")

    def test_antecedent_rain_selects_amc(self):
        wet = evaluate_forecast_hydrology(
            _forecast_samples({5: 30.0}, back=48, past={-48: 60.0}), _FEND, _flat_curve(0.50))
        dry = evaluate_forecast_hydrology(_forecast_samples({5: 30.0}, back=48), _FEND, _flat_curve(0.50))
        self.assertTrue(wet["inputs"]["amc_class"].startswith("AMC III"))
        self.assertTrue(dry["inputs"]["amc_class"].startswith("AMC II "))
        self.assertGreater(wet["forecast_risk"]["load_ratio"], dry["forecast_risk"]["load_ratio"])

    def test_high_tide_increases_load(self):
        low = evaluate_forecast_hydrology(_forecast_samples({5: 30.0}), _FEND, _flat_curve(0.20))
        high = evaluate_forecast_hydrology(_forecast_samples({5: 30.0}), _FEND, _flat_curve(1.10))
        self.assertGreater(high["forecast_risk"]["load_ratio"], low["forecast_risk"]["load_ratio"])

    def test_missing_curve_assumes_tide_with_note(self):
        for tide in (None, {}, {"curve": []}):
            out = evaluate_forecast_hydrology(_forecast_samples({5: 30.0}), _FEND, tide)
            fr = out["forecast_risk"]
            self.assertTrue(fr["tide_assumed"])
            self.assertEqual(fr["tide_note"], TIDE_ASSUMED_NOTE)
            self.assertEqual(out["peak"]["tide_total_m"], TIDE_UNKNOWN_ASSUMED_M)

    def test_partial_tide_coverage_flags_assumed_when_a_deciding_hour_lacks_it(self):
        # Curva cobre só as primeiras 3 h: a hora do pico (end+5h) fica sem maré -> assumida
        partial = {"curve": [
            {"time": (_FEND + timedelta(minutes=30 * i)).isoformat(), "height": 0.50} for i in range(0, 7)
        ]}
        out = evaluate_forecast_hydrology(_forecast_samples({5: 30.0}), _FEND, partial)
        self.assertTrue(out["forecast_risk"]["tide_assumed"])
        self.assertEqual(out["forecast_risk"]["tide_note"], TIDE_ASSUMED_NOTE)
        # Chuva só nas horas cobertas: nenhuma hora decisiva usa maré assumida
        covered = evaluate_forecast_hydrology(_forecast_samples({2: 30.0}), _FEND, partial)
        self.assertFalse(covered["forecast_risk"]["tide_assumed"])
        self.assertIsNone(covered["forecast_risk"]["tide_note"])

    def test_high_band_exceeds_centre_for_uniform_rain(self):
        out = evaluate_forecast_hydrology(_forecast_samples({5: 30.0}), _FEND, _flat_curve(0.50))
        self.assertGreater(out["forecast_risk"]["load_ratio_band"][1], out["forecast_risk"]["load_ratio"])

    def test_wind_surge_never_lowers_the_load(self):
        wind = {"current": {"surface": {"pressure_hpa": 1000.0, "speed_kmh": 30.0, "from_deg": 165}}, "next_hours": []}
        calm = evaluate_forecast_hydrology(_forecast_samples({5: 30.0}), _FEND, _flat_curve(0.50))
        windy = evaluate_forecast_hydrology(_forecast_samples({5: 30.0}), _FEND, _flat_curve(0.50), wind)
        self.assertGreater(windy["forecast_risk"]["load_ratio"], calm["forecast_risk"]["load_ratio"])


class CollectForecastIsolationTests(unittest.TestCase):
    def test_forecast_enters_only_as_anticipation_never_as_warning(self):
        import tempfile
        from unittest import mock
        import monitor

        def dataset():
            start = _FEND - timedelta(hours=48)
            times = [(start + k * _FH).strftime("%Y-%m-%dT%H:%M") for k in range(0, 48 + 24 * 3 + 2)]
            return {"hourly_units": {"precipitation": "mm"}, "utc_offset_seconds": 0,
                    "hourly": {"time": times, "precipitation": [50.0] * len(times)}}

        unavailable_rain = {"source": "x", "url": "x", "feed_url": "x", "published": None, "fresh": False,
                            "stations": [], "error": "indisponível", "landslide": {"guanabara": None, "basins": {}}}
        wind_down = {"source": "x", "url": "x", "radars": [], "current": None, "next_hours": [],
                     "limitation": "indisponível", "error": "Vento indisponível"}
        seen = {}
        real_realtime = monitor.evaluate_realtime

        def spy(*args, **kwargs):
            seen["args"], seen["kwargs"] = args, kwargs
            return real_realtime(*args, **kwargs)

        class FixedDatetime(datetime):
            @classmethod
            def now(cls, tz=None):
                return (_FEND + timedelta(minutes=20)).astimezone(tz)

        with tempfile.TemporaryDirectory() as tmp, mock.patch.multiple(
            monitor, DATABASE=Path(tmp) / "teste.db", evaluate_realtime=spy, datetime=FixedDatetime,
            precipitation=lambda historical: [dataset() for _ in monitor.POINTS],
            short_models=lambda: {"error": "x"}, fetch_cptec_condition=lambda *a: None,
        ), mock.patch("alerta_rio.fetch_alerta_rio", lambda now: dict(unavailable_rain)), \
                mock.patch("cor_status.fetch_cor_stage", lambda: {"id": None, "stage": None, "error": "x"}), \
                mock.patch("medicoes.fetch_observed", lambda now: {"entries": [], "error": "x"}), \
                mock.patch("medicoes.fetch_hourly", lambda now, completed_only=False: []), \
                mock.patch("vento.fetch_wind", lambda now: dict(wind_down)), \
                mock.patch("bacias_vizinhas.fetch_inea_optional",
                           lambda: {"configured": False, "readings": {}, "error": None}):
            payload = monitor.collect()
            with closing(sqlite3.connect(Path(tmp) / "teste.db")) as connection:
                previos = [row[0] for row in connection.execute("SELECT payload FROM previos")]

        self.assertFalse(payload["hydrology"]["available"])
        self.assertTrue(payload["hydrology_forecast"]["available"])
        self.assertIn(payload["hydrology_forecast"]["forecast_risk"]["risk_class"], ("alto", "muito_alto"))
        self.assertIs(seen["kwargs"]["hydrology"], payload["hydrology"])
        # Integração pedida por Juan (19/12/2026): previsão entra no aviso
        # integrado só como antecipação rotulada, sem virar aviso sozinha.
        self.assertIn("hydrology_forecast", seen["kwargs"])
        self.assertEqual(payload["realtime"]["level"], "observacao")
        self.assertIn("sem medição para confirmar", payload["realtime"]["label"])
        self.assertTrue(previos, "o cenário precisa gravar linhas em previos para o teste não ser vazio")
        for row in previos:
            self.assertNotIn("hydrology_forecast", row)


if __name__ == "__main__":
    unittest.main()
