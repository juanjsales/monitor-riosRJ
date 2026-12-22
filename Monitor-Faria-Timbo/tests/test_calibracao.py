import json
from pathlib import Path
import sqlite3
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import calibracao


def payload(captured, classe="baixo", load=0.1, p1h=0.0, available=True,
            stations=None, cor_id=1, tide=0.5):
    return {
        "captured": captured,
        "hydrology": {
            "available": available,
            "reason": None if available else "Sem leituras válidas do Alerta Rio.",
            "inputs": {"p15_idw_mm": p1h / 4, "p1h_idw_mm": p1h,
                       "p4h_idw_mm": p1h * 2, "p96_idw_mm": 20.0,
                       "station_count": 9} if available else None,
            "flood_risk": {"risk_class": classe, "load_ratio": load,
                           "load_ratio_band": [load * 0.8, load * 1.2]}
            if available else None,
        },
        "alerta_rio": {"fresh": bool(stations), "stations": stations or [], "error": None},
        "tide_state": {"current": {"height_m": tide}},
        "cor_stage": {"id": cor_id},
        "realtime": {"level": "normal"},
    }


class CalibracaoTest(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        calibracao.ensure_tables(self.db)

    def tearDown(self):
        self.db.close()

    def test_amostra_disponivel_e_indisponivel(self):
        calibracao.record_sample(self.db, payload("2026-12-17T10:00:00+00:00",
                                                  classe="alto", load=1.1, p1h=30))
        calibracao.record_sample(self.db, payload("2026-12-17T10:05:00+00:00",
                                                  available=False))
        rows = self.db.execute(
            "SELECT disponivel, classe, load_ratio, erro FROM amostras_calibracao "
            "ORDER BY captured").fetchall()
        self.assertEqual(rows[0], (1, "alto", 1.1, None))
        self.assertEqual(rows[1][0], 0)
        self.assertIsNone(rows[1][1])
        self.assertIn("Sem leituras", rows[1][3])

    def test_gatilho_chuva_medida(self):
        stations = [{"name": "Piedade", "mm_15m": 11.0, "mm_1h": 12.0}]
        sample = calibracao.sample_from_payload(
            payload("2026-12-17T10:00:00+00:00", stations=stations))
        self.assertEqual(sample[13], 1)
        stations = [{"name": "Penha", "mm_15m": 20.0, "mm_1h": 30.0}]
        sample = calibracao.sample_from_payload(
            payload("2026-12-17T10:00:00+00:00", stations=stations))
        self.assertEqual(sample[13], 0)

    def test_segmentacao_unifica_e_separa(self):
        for captured, classe, load in [
                ("2026-12-17T10:00:00+00:00", "moderado", 0.5),
                ("2026-12-17T10:30:00+00:00", "alto", 1.2),
                ("2026-12-17T12:30:00+00:00", "moderado", 0.6),
                ("2026-12-17T18:00:00+00:00", "baixo", 0.1)]:
            calibracao.record_sample(
                self.db, payload(captured, classe=classe, load=load, p1h=20))
        self.assertEqual(calibracao.rebuild_episodes(self.db), 2)
        rows = self.db.execute(
            "SELECT classe_maxima, load_ratio_max, amostras "
            "FROM episodios_calibracao WHERE id NOT LIKE 'hist-%' ORDER BY inicio").fetchall()
        self.assertEqual(rows, [("alto", 1.2, 2), ("moderado", 0.6, 1)])

    def test_rotulo_preservado_e_resumo(self):
        for captured, classe, load in [
                ("2026-12-17T10:00:00+00:00", "alto", 1.2),
                ("2026-12-18T10:00:00+00:00", "alto", 1.1),
                ("2026-12-19T10:00:00+00:00", "moderado", 0.5)]:
            calibracao.record_sample(
                self.db, payload(captured, classe=classe, load=load, p1h=25))
        calibracao.rebuild_episodes(self.db)
        ids = [r[0] for r in self.db.execute(
            "SELECT id FROM episodios_calibracao WHERE id NOT LIKE 'hist-%' ORDER BY inicio")]
        calibracao.label_episode(
            self.db, ids[0], "alagou", inicio="2026-12-17T10:45:00+00:00",
            fonte="Balanço do COR", nota="Manguinhos")
        calibracao.label_episode(self.db, ids[1], "nao_alagou")
        calibracao.label_episode(self.db, ids[2], "alagou")
        calibracao.rebuild_episodes(self.db)  # rótulos sobrevivem à reconstrução
        resumo = calibracao.summary(self.db)
        self.assertEqual(resumo["episodios"], 3)
        self.assertEqual(resumo["episodios_historicos_reconstruidos"], 2)
        self.assertEqual(resumo["episodios_rotulados"], 3)
        self.assertEqual(resumo["matriz_classe_alto_ou_acima"], {
            "acerto": 1, "falso_alarme": 1, "perdido": 1,
            "correto_sem_alerta": 0})
        self.assertEqual(resumo["antecedencia_min_episodios_rotulados"], [45])
        self.assertFalse(resumo["calibrado"])

    def test_rotulo_conhecido_19_12_aplicado_na_reconstrucao(self):
        # Episódio real de 19/12/2026: classe alto, rio no limite máximo em
        # Higienópolis segundo relato de campo, sem transbordamento.
        calibracao.record_sample(
            self.db, payload("2026-12-19T20:50:23.945786+00:00",
                             classe="alto", load=1.072, p1h=16.758))
        calibracao.rebuild_episodes(self.db)
        row = self.db.execute(
            "SELECT resultado, resultado_fonte, resultado_nota "
            "FROM episodios_calibracao WHERE id = '20261219T205023'").fetchone()
        self.assertEqual(row[0], "nao_alagou")
        self.assertIn("Higienópolis", row[1])
        self.assertIn("limite máximo", row[2])
        resumo = calibracao.summary(self.db)
        self.assertEqual(resumo["episodios_rotulados"], 1)
        self.assertEqual(resumo["episodios_aguardando_rotulo"], 0)
        self.assertEqual(resumo["matriz_classe_alto_ou_acima"]["falso_alarme"], 1)

    def test_backfill_das_coletas(self):
        self.db.execute(
            "CREATE TABLE coletas (captured TEXT PRIMARY KEY, payload TEXT NOT NULL)")
        for captured in ("2026-12-16T10:00:00+00:00", "2026-12-16T10:05:00+00:00"):
            self.db.execute("INSERT INTO coletas VALUES (?, ?)",
                            (captured, json.dumps(payload(captured))))
        self.assertEqual(calibracao.backfill(self.db), 2)
        self.assertEqual(calibracao.backfill(self.db), 0)

    def test_rotulo_invalido(self):
        with self.assertRaises(ValueError):
            calibracao.label_episode(self.db, "x", "talvez")
        with self.assertRaises(KeyError):
            calibracao.label_episode(self.db, "inexistente", "alagou")


if __name__ == "__main__":
    unittest.main()
