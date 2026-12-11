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
from hidrologia import adjust_cn_amc, evaluate_hydrology, idw_basin_rain, scs_runoff, validate_historical_cases
from mares import TIDES_PATH, interpolate_tide, tide_state, tide_window
from medicoes import parse_hourly, parse_observed
from percurso import build_route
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
        lo, hi = hy["flood_probability"]["prob_band_pct"]
        self.assertLessEqual(lo, hy["flood_probability"]["prob_pct"])
        self.assertLessEqual(hy["flood_probability"]["prob_pct"], hi)

    def test_historical_flood_backtest_consistency(self):
        results = validate_historical_cases()
        self.assertEqual(len(results), 5)
        self.assertTrue(all(r["hit"] for r in results), f"Backtest falhou: {results}")
        nov = next(r for r in results if "07 nov 2026" in r["label"])
        fev = next(r for r in results if "09 fev 2026" in r["label"])
        self.assertGreater(fev["qp_m3s"], nov["qp_m3s"])


if __name__ == "__main__":
    unittest.main()
