"""Resiliência da coleta, sem falsa calma e cruzamento de sinais."""
import json
from datetime import datetime, timezone
from pathlib import Path
import unittest
from unittest import mock

import alerta_rio
import monitor
from cor_status import parse_cor_stage
from previos import aplicar_histerese, evaluate_realtime

NOW = datetime(2026, 12, 19, 21, 15, tzinfo=timezone.utc)
PAINEL = Path(__file__).resolve().parent.parent / "painel.html"


def ar_forte():
    return {"fresh": True, "stations": [
        {"id": "13", "name": "Piedade", "mm_5m": 1.0, "mm_15m": 4.0, "mm_1h": 21.2,
         "mm_4h": 22.6, "mm_24h": 22.6, "mm_96h": 75.8},
        {"id": "23", "name": "Grande Méier", "mm_5m": 0.2, "mm_15m": 0.2, "mm_1h": 19.0,
         "mm_4h": 23.4, "mm_24h": 23.4, "mm_96h": 84.8},
    ]}


def ar_fora():
    return {"fresh": False, "stations": [], "published": None,
            "error": "Leituras do Alerta Rio indisponíveis"}


def cem_sem_leitura():
    return {"fresh": True, "published": NOW.isoformat(),
            "entries": [{"code": "a", "name": "Abolição", "mm": None},
                        {"code": "b", "name": "Penha", "mm": None}]}


class CorStageIdTest(unittest.TestCase):
    def test_id_do_feed_e_indice_nao_numero_do_estagio(self):
        # Conferido ao vivo em 19/12/2026: Estágio 2 chega com id 1.
        stage = parse_cor_stage('{"cor":"#f2c94c","estagio":"Estágio 2","id":1,'
                                '"inicio":"2026-12-19T20:05:14Z","mensagem":"","mensagem2":""}')
        self.assertEqual(stage["id"], 2)
        self.assertEqual(stage["feed_id"], 1)

    def test_estagio_1_com_id_zero(self):
        stage = parse_cor_stage('{"estagio":"Estágio 1","id":0}')
        self.assertEqual(stage["id"], 1)


class SemFalsaCalmaTest(unittest.TestCase):
    def test_fonte_fora_e_reserva_sem_leitura_nunca_normal(self):
        rt = evaluate_realtime(ar_fora(), cem_sem_leitura(), None, [], {"matches": []},
                               {"id": 1, "stage": "Estágio 1"}, NOW)
        self.assertEqual(rt["level"], "indisponivel")
        self.assertIn("Sem dados suficientes", rt["label"])
        self.assertTrue(any("sem leitura não é sem chuva" in r for r in rt["reasons"]))

    def test_fonte_fora_com_estagio_2_vira_observacao(self):
        rt = evaluate_realtime(ar_fora(), cem_sem_leitura(), None, [], {"matches": []},
                               {"id": 2, "stage": "Estágio 2"}, NOW)
        self.assertEqual(rt["level"], "observacao")
        self.assertNotIn("Normal", rt["label"])

    def test_fonte_fora_com_estagio_3_vira_atencao_oficial(self):
        rt = evaluate_realtime(ar_fora(), cem_sem_leitura(), None, [], {"matches": []},
                               {"id": 3, "stage": "Estágio 3"}, NOW)
        self.assertEqual(rt["level"], "atencao")
        self.assertIn("aviso oficial", rt["label"])


class CruzamentoTest(unittest.TestCase):
    def test_divergencia_cor2_chuva_forte_modelo_calmo(self):
        # Pedido de Juan: fontes e modelos se interferem para o aviso.
        # COR Estágio 2 + chuva medida forte + modelo calmo => atenção com
        # divergência declarada, nunca normal.
        hydro_calmo = {"available": True, "flood_risk": {"load_ratio": 0.1, "risk_label": "Baixo"}}
        rt = evaluate_realtime(ar_forte(), cem_sem_leitura(), None, [], {"matches": []},
                               {"id": 2, "stage": "Estágio 2"}, NOW, hydrology=hydro_calmo)
        self.assertEqual(rt["level"], "atencao")
        self.assertNotIn("Normal", rt["label"])
        cruz = rt["cruzamento"]
        self.assertTrue(cruz["divergent"])
        sev = {s["name"]: s["severity"] for s in cruz["signals"]}
        self.assertEqual(sev["Chuva medida"], "grave")
        self.assertEqual(sev["Modelo de cheia"], "calmo")
        self.assertTrue(any("Sinais divergentes" in r for r in rt["reasons"]))

    def test_aviso_integrado_declara_papel_peso_e_contribuicao(self):
        hydro_calmo = {"available": True, "flood_risk": {"load_ratio": 0.1, "risk_label": "Baixo"}}
        rt = evaluate_realtime(ar_forte(), cem_sem_leitura(), None, [], {"matches": []},
                               {"id": 2, "stage": "Estágio 2"}, NOW, hydrology=hydro_calmo)
        integrado = rt["aviso_integrado"]
        self.assertEqual(integrado["level"], "atencao")
        self.assertIn("Chuva medida", integrado["contributed"])
        self.assertIn("Modelo de cheia", integrado["disagreed"])
        for sig in rt["cruzamento"]["signals"]:
            self.assertTrue(sig["role"], sig)
            self.assertTrue(sig["weight"], sig)

    def test_previsao_alta_sem_medicao_so_antecipa_observacao(self):
        forecast = {"available": True, "forecast_risk": {"risk_class": "alto"}}
        rt = evaluate_realtime(ar_fora(), cem_sem_leitura(), None, [], {"matches": []},
                               {"id": 1, "stage": "Estágio 1"}, NOW, hydrology_forecast=forecast)
        self.assertEqual(rt["level"], "observacao")
        self.assertIn("sem medição para confirmar", rt["label"])
        sev = {s["name"]: s["severity"] for s in rt["cruzamento"]["signals"]}
        self.assertEqual(sev["Previsão (modelo)"], "atencao")

    def test_divergencia_gfs_icon_reduz_confianca_declarada(self):
        compare = {"hourly": {"precipitation_gfs_seamless": [1.0] * 24,
                              "precipitation_icon_seamless": [0.0] * 24}}
        rt = evaluate_realtime(ar_forte(), cem_sem_leitura(), None, [], {"matches": []},
                               {"id": 2, "stage": "Estágio 2"}, NOW, models_compare=compare)
        self.assertTrue(rt["aviso_integrado"]["models_divergent"])
        self.assertTrue(any("GFS e ICON divergem" in r for r in rt["reasons"]))
        self.assertIn("sem estatística de acerto", rt["aviso_integrado"]["calibration"])

    def test_modelo_sozinho_sem_medicao_nao_vira_aviso(self):
        hydro_grave = {"available": True, "flood_risk": {"load_ratio": 2.0, "risk_label": "Muito alto"}}
        rt = evaluate_realtime(ar_fora(), cem_sem_leitura(), None, [], {"matches": []},
                               {"id": 1, "stage": "Estágio 1"}, NOW, hydrology=hydro_grave)
        self.assertIn(rt["level"], ("indisponivel", "observacao"))
        self.assertNotIn(rt["level"], ("atencao", "critico"))


class ColetaResilienteTest(unittest.TestCase):
    def test_previsao_fora_publica_sem_previsao(self):
        class Fut:
            def result(self):
                raise OSError("open-meteo fora")
        samples, error = monitor._forecast_samples(Fut())
        self.assertEqual(len(samples), len(monitor.POINTS))
        self.assertTrue(all(s == {} for s in samples))
        self.assertIn("Previsão indisponível", error)

    def test_fonte_quebrada_vira_ausencia_rotulada(self):
        class Fut:
            def result(self):
                raise RuntimeError("boom")
        self.assertEqual(monitor._safe_result(Fut(), [], "x"), [])

    def test_get_json_tenta_de_novo(self):
        calls = []

        class Resp:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self):
                return b'[{"ok": true}]'

        def fake_urlopen(req, timeout=None):
            calls.append(1)
            if len(calls) < 3:
                raise OSError("instável")
            return Resp()

        with mock.patch.object(monitor, "urlopen", fake_urlopen), \
                mock.patch.object(monitor.json, "load", lambda r: [{"ok": True}]):
            data = monitor.get_json("https://api.open-meteo.com/v1/forecast", {}, sleep=lambda s: None)
        self.assertEqual(data, [{"ok": True}])
        self.assertEqual(len(calls), 3)


class AlertaRioRetryTest(unittest.TestCase):
    def test_retry_com_diagnostico(self):
        calls = []

        class Resp:
            status = 200
            headers = mock.Mock(get_content_type=lambda: "application/json")

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self):
                return json.dumps({"data": {"data": "18:13 - 19/12/2026"},
                                   "13": {"name": "Piedade", "ch01h": "21,2",
                                          "horaLeitura": "19/12/2026 - 18:10"}}).encode()

        def fake_urlopen(req, timeout=None):
            calls.append(req.headers.get("User-agent", ""))
            if len(calls) < 3:
                raise OSError("bloqueio")
            return Resp()

        with mock.patch.object(alerta_rio, "urlopen", fake_urlopen):
            text, diag = alerta_rio._fetch_text(alerta_rio.MC_URL, sleep=lambda s: None)
        self.assertIn("Piedade", text)
        self.assertEqual(diag["attempts"], 3)
        self.assertEqual(diag["http_status"], 200)
        self.assertTrue(all("Mozilla" in ua for ua in calls))


class PorQueTest(unittest.TestCase):
    """Cartão 'Por quê?' determinístico: só fatores que pesaram."""

    def test_risco_alto_lista_fatores_que_pesaram(self):
        ar = {"fresh": True, "stations": [
            {"id": "10", "name": "Madureira", "mm_15m": 2.0, "mm_1h": 8.0,
             "mm_4h": 35.6, "mm_24h": 35.6, "mm_96h": 95.0}]}
        tide = {"current": {"phase": "enchente", "height_m": 0.9}}
        tides = [{"time": "2026-12-19T23:29:00-03:00", "height": 1.1, "kind": "preamar"}]
        hydro = {"available": True, "flood_risk": {"load_ratio": 1.1, "risk_label": "Alto"}}
        rt = evaluate_realtime(ar, cem_sem_leitura(), tide, tides, {"matches": []},
                               {"id": 2, "stage": "Estágio 2"}, NOW, hydrology=hydro)
        self.assertEqual(rt["level"], "atencao")
        texto = "\n".join(rt["por_que"])
        self.assertIn("35,6 mm em 4 h · Madureira", texto)
        self.assertIn("solo encharcado · 95,0 mm em 96 h", texto)
        self.assertIn("COR Estágio 2", texto)
        self.assertIn("preamar 1,1 m às 23h29", texto)
        self.assertLessEqual(len(rt["por_que"]), 5)
        self.assertIn("risco de alagamento nos pontos baixos", rt["conclusao"])
        self.assertIn("1–2 h", rt["conclusao"])

    def test_observacao_fonte_fora_explica_sem_falsa_calma(self):
        rt = evaluate_realtime(ar_fora(), cem_sem_leitura(), None, [], {"matches": []},
                               {"id": 2, "stage": "Estágio 2"}, NOW)
        self.assertEqual(rt["level"], "observacao")
        texto = "\n".join(rt["por_que"])
        self.assertIn("sem leitura recente", texto)
        self.assertIn("COR Estágio 2", texto)
        self.assertNotIn("sem chuva significativa", texto)
        self.assertIn("não dá para confirmar calma", rt["conclusao"])

    def test_normal_explica_calma_com_numero(self):
        ar = {"fresh": True, "stations": [
            {"id": "13", "name": "Piedade", "mm_15m": 0.0, "mm_1h": 0.0,
             "mm_4h": 0.0, "mm_24h": 0.0, "mm_96h": 10.0}]}
        tide = {"current": {"phase": "vazante", "height_m": 0.4}}
        rt = evaluate_realtime(ar, cem_sem_leitura(), tide, [], {"matches": []},
                               {"id": 1, "stage": "Estágio 1"}, NOW)
        self.assertEqual(rt["level"], "normal")
        texto = "\n".join(rt["por_que"])
        self.assertIn("sem chuva significativa", texto)
        self.assertIn("COR Estágio 1", texto)
        self.assertNotIn("encharcado", texto)
        self.assertIn("sem sinal de cheia agora", rt["conclusao"])


class PainelDashboardTest(unittest.TestCase):
    """Feedback de Juan (19/12/2026): dashboard visual, cor e número primeiro."""

    @classmethod
    def setUpClass(cls):
        cls.html = PAINEL.read_text(encoding="utf-8")

    def test_dashboard_no_topo(self):
        for ident in ("dashboardTopo", "avisoIntegrado", "statusWord", "statusChips",
                      "porQue", "porQueLista", "conclusaoMonitor",
                      "kpiRain", "kpiCor", "kpiTide", "kpiWind", "kpiRiskValue",
                      "cmpBars", "semaforo", "fontesStatus"):
            self.assertIn(f'id="{ident}"', self.html, ident)
        for texto in ("NORMAL", "OBSERVAÇÃO", "ATENÇÃO", "CRÍTICO", "SEM DADOS",
                      "Chuva medida", "medido × previsão", "Fontes"):
            self.assertIn(texto, self.html, texto)

    def test_status_tem_cor_por_nivel(self):
        for nivel in ("normal", "observacao", "atencao", "critico", "indisponivel"):
            self.assertIn(f".status-banner.{nivel}", self.html, nivel)

    def test_explicacao_longa_recolhivel_no_fim(self):
        self.assertIn('<details class="como-funciona wide" id="comoFunciona">', self.html)
        self.assertIn("<summary>Como funciona</summary>", self.html)
        self.assertLess(self.html.index('id="dashboardTopo"'),
                        self.html.index('id="comoFunciona"'))

    def test_sem_textao_no_topo(self):
        topo = self.html[self.html.index('id="dashboardTopo"'):self.html.index('class="layout"')]
        self.assertNotIn("<p>", topo)
        self.assertLess(len(topo), 3000)


if __name__ == "__main__":
    unittest.main()


class UltimoDadoBomTest(unittest.TestCase):
    """Pedido de Juan: fonte que para mantém último valor com idade."""

    def _atual_bom(self):
        return {
            "alerta_rio": {**ar_forte(), "published": NOW.isoformat()},
            "measured": {"fresh": True, "published": NOW.isoformat(),
                         "entries": [{"code": "a", "name": "Higienópolis", "mm": 12.0}]},
            "cor_stage": {"id": 2, "stage": "Estágio 2", "since": NOW.isoformat()},
            "tide_state": {"current": {"height_m": 0.9, "phase": "enchente",
                                       "next": None, "time": NOW.isoformat()}},
            "wind": {"current": {"time": NOW.isoformat(), "surface": {
                "speed_kmh": 14.0, "gusts_kmh": 22.0, "from_cardinal": "S"}}},
            "hydrology": {"available": True, "flood_risk": {
                "risk_class": "alto", "load_ratio": 1.1}},
            "models_compare": {"hourly": {
                "time": ["2026-12-19T21:00"],
                "precipitation_gfs_seamless": [3.0],
                "precipitation_icon_seamless": [1.0]}},
        }

    def test_fonte_que_para_mantem_ultimo_valor_com_idade(self):
        bons = monitor.ultimos_bons(None, self._atual_bom(), NOW)
        depois = datetime(2026, 12, 19, 21, 40, tzinfo=timezone.utc)
        vazio = {"alerta_rio": ar_fora(), "measured": cem_sem_leitura(),
                 "cor_stage": {"id": None, "stage": None},
                 "tide_state": None, "wind": None,
                 "hydrology": {"available": False}, "models_compare": {"error": "x"}}
        mantidos = monitor.ultimos_bons({"ultimos_bons": bons}, vazio, depois)
        self.assertEqual(mantidos["chuva_medida"]["mm_1h"], 21.2)
        self.assertEqual(mantidos["chuva_medida"]["em"], NOW.isoformat())
        self.assertEqual(mantidos["cor"]["stage"], "Estágio 2")
        self.assertEqual(mantidos["risco_cheia"]["risk_class"], "alto")
        self.assertEqual(mantidos["vento"]["speed_kmh"], 14.0)
        self.assertEqual(mantidos["chuva_prevista"]["gfs_mm_1h"], 3.0)

    def test_dado_velho_nao_gera_normal_confiante(self):
        # Último dado bom é só exibição: sem leitura atual, nada de normal.
        rt = evaluate_realtime(ar_fora(), cem_sem_leitura(), None, [], {"matches": []},
                               {"id": 1, "stage": "Estágio 1"}, NOW)
        self.assertNotEqual(rt["level"], "normal")
        html = PAINEL.read_text(encoding="utf-8")
        self.assertIn("não é recente", html)
        self.assertIn("ultimos_bons", html)
        self.assertIn("dash-card.velho", html)

    def test_modelo_e_risco_de_cheia_nao_de_chuva(self):
        html = PAINEL.read_text(encoding="utf-8")
        self.assertIn("🌊 Risco de cheia · modelo", html)
        self.assertIn("carga do canal", html)
        self.assertIn("entrada: medido × previsão", html)
        self.assertNotIn("⚠ Risco do modelo", html)


class HistereseFonteForaTest(unittest.TestCase):
    """Fonte que cai não derruba nível nem risco de uma vez."""

    def _anterior_atencao(self, minutos_atras=15):
        from datetime import timedelta
        em = (NOW - timedelta(minutes=minutos_atras)).isoformat()
        return {"captured": em, "realtime": {"level": "atencao"},
                "ultimos_bons": {"chuva_medida": {"mm_1h": 21.2, "em": em}}}

    def test_fonte_cai_tres_coletas_mantem_atencao_nao_recente(self):
        anterior = self._anterior_atencao(15)
        for _ in range(3):
            rt = evaluate_realtime(ar_fora(), cem_sem_leitura(), None, [], {"matches": []},
                                   {"id": 2, "stage": "Estágio 2"}, NOW)
            rt = aplicar_histerese(rt, anterior, NOW)
            self.assertEqual(rt["level"], "atencao")
            self.assertTrue(rt["mantido"])
            self.assertIn("mantido da última leitura há 15 min", rt["conclusao"])
            anterior = {**anterior, "realtime": rt}

    def test_fonte_volta_fraca_desce_com_dado_fresco(self):
        ar_fraco = {"fresh": True, "stations": [
            {"id": "13", "name": "Piedade", "mm_15m": 0.0, "mm_1h": 0.0,
             "mm_4h": 1.0, "mm_24h": 5.0, "mm_96h": 20.0}]}
        rt = evaluate_realtime(ar_fraco, cem_sem_leitura(), None, [], {"matches": []},
                               {"id": 1, "stage": "Estágio 1"}, NOW)
        rt = aplicar_histerese(rt, self._anterior_atencao(15), NOW)
        self.assertEqual(rt["level"], "normal")
        self.assertFalse(rt.get("mantido"))

    def test_depois_da_janela_desce_em_degrau(self):
        rt = evaluate_realtime(ar_fora(), cem_sem_leitura(), None, [], {"matches": []},
                               {"id": 2, "stage": "Estágio 2"}, NOW)
        rt = aplicar_histerese(rt, self._anterior_atencao(90), NOW)
        self.assertEqual(rt["level"], "observacao")

    def test_risco_previsto_nao_sobrescreve_risco_medido(self):
        anterior = {"ultimos_bons": {"risco_cheia": {
            "risk_class": "alto", "load_ratio": 1.1, "base": "chuva medida",
            "em": NOW.isoformat()}}}
        atual = {"hydrology": {"available": False},
                 "hydrology_forecast": {"forecast_risk": {"risk_class": "baixo", "load_ratio": 0.0}}}
        bons = monitor.ultimos_bons(anterior, atual, NOW)
        self.assertEqual(bons["risco_cheia"]["risk_class"], "alto")
        self.assertEqual(bons["risco_cheia"]["base"], "chuva medida")
        self.assertEqual(bons["risco_previsto"]["risk_class"], "baixo")

    def test_vizinhas_sem_telemetria_nao_dizem_normal(self):
        from bacias_vizinhas import evaluate_neighbor_basins
        nb = evaluate_neighbor_basins(ar_fora())
        self.assertEqual(nb["maracana_mangue"]["status"], "sem_dado")
        self.assertIn("sem telemetria", nb["summary"])
        self.assertNotIn("sem chuva intensa", nb["summary"])

    def test_calibracao_sem_fonte_nao_e_observacao_valida(self):
        import calibracao
        payload = {"captured": NOW.isoformat(), "hydrology": {"available": False, "reason": "fora"},
                   "alerta_rio": {"fresh": False, "error": "fora",
                                  "stations": [{"name": "Piedade", "mm_15m": 20.0, "mm_1h": 30.0}]},
                   "realtime": {"level": "atencao"}}
        amostra = calibracao.sample_from_payload(payload)
        self.assertEqual(amostra[1], 0)       # available
        self.assertIsNone(amostra[2])         # classe
        self.assertEqual(amostra[13], 0)      # gatilho: leitura velha não conta
