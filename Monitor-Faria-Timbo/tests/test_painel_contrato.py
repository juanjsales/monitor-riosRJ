import re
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


if __name__ == "__main__":
    unittest.main()
