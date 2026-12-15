from datetime import datetime, timedelta
import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

PAINEL = Path(__file__).resolve().parent.parent / "painel.html"


class PainelContratoTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = PAINEL.read_text(encoding="utf-8")

    def test_identificadores_removidos_ausentes(self):
        for nome in ("prob_pct", "prob_band_pct", "error_halfwidth_pct", "floodPct", "floodProgress"):
            self.assertNotIn(nome, self.html, nome)

    def test_ids_da_classe_de_risco_existem(self):
        for ident in ("floodClass", "floodBand", "floodNotes", "floodHeading", "riskScope"):
            self.assertRegex(self.html, r'id="%s"' % ident)

    def test_container_acessivel(self):
        m = re.search(r'<div class="flood-estimate"[^>]*>', self.html)
        self.assertIsNotNone(m)
        tag = m.group(0)
        self.assertIn('role="group"', tag)
        self.assertIn('aria-labelledby="floodHeading"', tag)
        self.assertIn('aria-describedby="riskScope floodBand floodNotes"', tag)

    def test_js_usa_flood_risk(self):
        self.assertIn("flood_risk", self.html)
        self.assertIn("risk_label", self.html)

    def test_textos_do_card_hidro(self):
        for texto in ("Classe de risco do modelo", "assumida", "por precaução"):
            self.assertIn(texto, self.html, texto)

    def test_botao_atualizar(self):
        self.assertRegex(self.html, r'<button id="updateBtn" type="button" hidden>Atualizar</button>')
        self.assertRegex(self.html, r'<p id="updateStatus"[^>]*role="status"')
        self.assertIn('"/api/atualizar"', self.html)
        self.assertRegex(self.html, r"Date\.parse\(state\.live\?\.captured\)>=since")
        ids = re.search(r'for\(const id of (\[[^\]]*"notifyBtn"[^\]]*\])\)', self.html)
        self.assertIsNotNone(ids)
        self.assertNotIn("updateBtn", ids.group(1))

    def test_bloco_de_previsao_acessivel_e_separado(self):
        for ident in ("floodForecast", "floodForecastHeading", "floodForecastClass", "floodForecastBasis",
                      "floodForecastPeak", "floodForecastNotes"):
            self.assertRegex(self.html, r'id="%s"' % ident)
        m = re.search(r'<div class="flood-estimate" id="floodForecast"[^>]*>', self.html)
        self.assertIsNotNone(m)
        tag = m.group(0)
        self.assertIn('role="group"', tag)
        self.assertIn('aria-labelledby="floodForecastHeading"', tag)
        self.assertIn('aria-describedby="floodForecastMeasured floodForecastLow floodForecastBasis '
                      'floodForecastPeak floodForecastNotes"', tag)
        for ident in ("floodForecastMeasured", "floodForecastLow"):
            self.assertRegex(self.html, r'id="%s"' % ident)
        ordem = [self.html.index('id="%s"' % i) for i in (
            "floodForecastClass", "floodForecastMeasured", "floodForecastLow", "floodForecastBasis")]
        self.assertEqual(ordem, sorted(ordem))
        self.assertRegex(self.html, r"\.overview\{[^}]*grid-auto-rows:max-content")
        self.assertEqual(len(re.findall(r"(?m)^\.overview\{", self.html)), 1)
        self.assertRegex(tag, r"\bhidden\b")
        self.assertLess(self.html.index('id="floodEstimate"'), self.html.index('id="floodForecast"'))
        self.assertIn("#floodForecastHeading", self.html)

    def test_textos_da_previsao(self):
        for texto in (
            "Risco de cheia previsto", "Baixo na previsão", "Baseada em previsão, não em chuva medida. Previsão coletada em ",
            "Período mais crítico nas 24 h seguintes à coleta: ", "Média prevista na bacia: ",
            "A previsão para as 24 h seguintes à coleta não aponta um horário crítico.",
            "Resultado baixo não descarta cheia.",
            "A previsão é por hora e pode não captar pancadas fortes e localizadas. Classe qualitativa, sem calibração estatística.",
            "em 1 h às ", ", mais do que a previsão considera. O risco pode ser maior.",
            " em 24 h. O solo pode estar encharcado e o risco pode ser maior.",
            "Risco de cheia sem estimativa por chuva medida", " A estimativa abaixo usa a previsão do Open-Meteo.",
        ):
            self.assertIn(texto, self.html, texto)

    def test_helper_forecast_estimate_condicoes(self):
        m = re.search(r"function forecastEstimate\(live, quality\) \{.*?\n\}\n", self.html, re.S)
        self.assertIsNotNone(m)
        body = m.group(0)
        for trecho in (
            'state.mode!=="live"', "quality.usable", "quality.rain", "state.disconnected", "state.error",
            "fh.available!==true", "fh.schema!==1", "fr.band.length!==2", "age>=-5 && age<=180",
            "Date.parse(fh.window?.end)>now", "Date.parse(fh.peak.end)+3600000>now",
        ):
            self.assertIn(trecho, body, trecho)
        self.assertRegex(self.html, r"const fe=forecastEstimate\(live,quality\);\s*el\(\"floodForecast\"\)")
        self.assertLess(self.html.index("const fe=forecastEstimate(live,quality)"),
                        self.html.index("if(!quality.usable){\n      el(\"heroCard\")"))

    def test_selo_da_previsao_e_neutro(self):
        self.assertIn('el("floodForecastClass").className="pill";', self.html)
        trecho = self.html[self.html.index('el("floodForecastClass")'):self.html.index("const pk=fe.peak")]
        for cor in ("normal", "observacao", "atencao", "critico", "variants"):
            self.assertNotIn(cor, trecho)

    def test_notificacao_ignora_previsao(self):
        m = re.search(r"function maybeNotify\(rt, quality\) \{.*?\n\}\n", self.html, re.S)
        self.assertIsNotNone(m)
        self.assertNotIn("hydrology_forecast", m.group(0))
        self.assertNotIn("forecastEstimate", m.group(0))
        self.assertNotIn("quality.stale||", self.html[self.html.index("function forecastEstimate"):
                                                      self.html.index("function maybeNotify")])


@unittest.skipUnless(shutil.which("node"), "node não disponível")
class AvisoDeChuvaMedidaTest(unittest.TestCase):
    """Executa measuredRainWarning (função pura) no node, sem relógio nem DOM."""

    CAPTURED = "2026-12-15T15:00:00+00:00"

    @classmethod
    def setUpClass(cls):
        html = PAINEL.read_text(encoding="utf-8")
        m = re.search(r"function measuredRainWarning\(live, forecast\) \{.*?\n\}\n", html, re.S)
        assert m, "measuredRainWarning ausente"
        cls.source = m.group(0)

    def run_cases(self, cases):
        script = (
            "const formatMM=v=>v+' mm';const shortClock={format:d=>d.toISOString().slice(11,16)};\n"
            + self.source +
            "\nconst cases=JSON.parse(require('fs').readFileSync(0,'utf8'));\n"
            "console.log(JSON.stringify(cases.map(c=>measuredRainWarning(c.live,c.forecast))));\n"
        )
        done = subprocess.run(["node", "-e", script], input=json.dumps(cases), capture_output=True,
                              text=True, encoding="utf-8", timeout=30)
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)

    def live(self, **extra):
        return {"captured": self.CAPTURED, **extra}

    @staticmethod
    def ago(minutes):
        return (datetime.fromisoformat("2026-12-15T15:00:00+00:00") - timedelta(minutes=minutes)).isoformat()

    def test_casos(self):
        fc = {"inputs": {"p1h_point_max_mm": 10.0}}
        cem = lambda mm, age: {"cemaden_hourly": [{"name": "X", "end": self.ago(age), "mm_1h": mm}]}
        ar = lambda mm, age: {"alerta_rio": {"published": self.ago(age), "stations": [
            {"reading_time": self.ago(age), "mm_1h": mm}]}}
        cases = [
            {"live": self.live(**cem(45.0, 60)), "forecast": fc},     # 0 Cemaden dentro da janela
            {"live": self.live(**cem(45.0, 80)), "forecast": fc},     # 1 leitura 80 min antes da coleta
            {"live": {"captured": "2026-12-15T18:00:00+00:00", "cemaden_hourly": [
                {"end": "2026-12-15T17:00:00+00:00", "mm_1h": 45.0}]}, "forecast": fc},  # 2 independe do relógio
            {"live": self.live(**ar(35.0, 40)), "forecast": fc},      # 3 Alerta Rio
            {"live": self.live(**cem(4.0, 10)), "forecast": fc},      # 4 abaixo de 5 mm
            {"live": self.live(**cem(8.0, 10)), "forecast": fc},      # 5 abaixo da previsão
            {"live": self.live(cemaden_hourly=[{"end": self.ago(5), "mm_1h": None}],
                               alerta_rio={"stations": [None, {"mm_1h": None}]}), "forecast": fc},  # 6 nulos
            {"live": self.live(**cem(45.0, 100)), "forecast": fc},    # 7 antiga demais
            {"live": self.live(measured={"fresh": True, "published": self.ago(30), "entries": [
                {"mm": 62.0}, {"mm": None}]}), "forecast": fc},       # 8 24 h
            {"live": self.live(measured={"fresh": True, "published": self.ago(30), "entries": [{"mm": 49.0}]}),
             "forecast": fc},                                         # 9 24 h abaixo
            {"live": self.live(measured={"fresh": False, "published": self.ago(30), "entries": [{"mm": 90.0}]}),
             "forecast": fc},                                         # 10 24 h não fresco
            {"live": self.live(**cem(45.0, 10), measured={"fresh": True, "published": self.ago(30),
                                                         "entries": [{"mm": 90.0}]}), "forecast": fc},  # 11 1 h prevalece
            {"live": self.live(**cem(45.0, 10)), "forecast": None},   # 12 sem previsão
            {"live": None, "forecast": fc},                           # 13 sem live
        ]
        out = self.run_cases(cases)
        self.assertRegex(out[0], r"^O Cemaden mediu 45 mm em 1 h às 14:00, mais do que a previsão considera\. O risco pode ser maior\.$")
        self.assertIsNone(out[1])
        self.assertIn("O Cemaden mediu 45 mm em 1 h", out[2])
        self.assertRegex(out[3], r"^O Alerta Rio mediu 35 mm em 1 h às 14:20,")
        for i in (4, 5, 6, 7, 9, 10, 13):
            self.assertIsNone(out[i], i)
        self.assertEqual(out[8], "O Cemaden mediu 62 mm em 24 h. O solo pode estar encharcado e o risco pode ser maior.")
        self.assertIn("em 1 h às", out[11])
        self.assertIn("O Cemaden mediu 45 mm em 1 h", out[12])


if __name__ == "__main__":
    unittest.main()
