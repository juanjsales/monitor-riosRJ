import io
import json
import os
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock
from urllib.error import HTTPError

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "api"))
import index  # noqa: E402

WORKFLOW = "https://api.github.com/repos/juanjsales/monitor-riosRJ/actions/workflows/coletar-chuva.yml"
SECRET = "ghp_segredo"


def iso(seconds_ago):
    moment = datetime.now(timezone.utc) - timedelta(seconds=seconds_ago)
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


class Response(io.BytesIO):
    status = 204

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def runs(status="completed", ago=1000, conclusion="success"):
    data = {"workflow_runs": [{"status": status, "conclusion": conclusion, "created_at": iso(ago)}]}
    return Response(json.dumps(data).encode())


def call(method="POST", origin="https://painel.example", host="painel.example", path="/api/atualizar", forwarded=None, extra=None):
    environ = {"REQUEST_METHOD": method, "PATH_INFO": path, "HTTP_HOST": host}
    if extra:
        environ.update(extra)
    if origin is not None:
        environ["HTTP_ORIGIN"] = origin
    if forwarded:
        environ["HTTP_X_FORWARDED_HOST"] = forwarded
    out = {}

    def start_response(status, headers):
        out["status"], out["headers"] = status, dict(headers)

    out["body"] = b"".join(index.app(environ, start_response))
    return out


class AtualizarTest(unittest.TestCase):
    def setUp(self):
        index._last_refresh = None
        patcher = mock.patch.dict(os.environ, {"GITHUB_TOKEN": SECRET})
        patcher.start()
        self.addCleanup(patcher.stop)

    def run_with(self, *effects, **kwargs):
        with mock.patch.object(index, "urlopen", side_effect=list(effects)) as fake:
            out = call(**kwargs)
        return out, fake

    def json(self, out):
        return json.loads(out["body"])

    def test_metodo(self):
        out, fake = self.run_with(method="GET")
        self.assertTrue(out["status"].startswith("405"))
        self.assertEqual(out["headers"]["Allow"], "POST")
        self.assertEqual(self.json(out)["codigo"], "metodo")
        self.assertEqual(out["headers"]["Cache-Control"], "no-store")
        self.assertNotIn("Access-Control-Allow-Origin", out["headers"])
        fake.assert_not_called()

    def test_origem(self):
        for kwargs in ({"origin": None}, {"origin": ""}, {"origin": "https://outro.example"}, {"origin": "http://[x"}):
            out, fake = self.run_with(**kwargs)
            self.assertTrue(out["status"].startswith("403"), kwargs)
            self.assertEqual(self.json(out)["codigo"], "origem")
            fake.assert_not_called()

    def test_origem_encaminhada(self):
        out, fake = self.run_with(runs(ago=1000), Response(), host="interno", forwarded="painel.example")
        self.assertTrue(out["status"].startswith("202"))

    def test_sem_token(self):
        for value in ("", "   "):
            with mock.patch.dict(os.environ, {"GITHUB_TOKEN": value}):
                out, fake = self.run_with()
            self.assertTrue(out["status"].startswith("503"))
            self.assertEqual(self.json(out)["codigo"], "nao_configurado")
            fake.assert_not_called()

    def test_execucao_ativa(self):
        out, fake = self.run_with(runs(status="in_progress", ago=30))
        self.assertTrue(out["status"].startswith("202"))
        body = self.json(out)
        self.assertEqual(body["codigo"], "em_andamento")
        self.assertIn("desde", body)
        self.assertEqual(fake.call_count, 1)

    def test_coleta_recente(self):
        for conclusion in ("success", "failure"):
            index._last_refresh = None
            out, fake = self.run_with(runs(ago=100, conclusion=conclusion))
            self.assertTrue(out["status"].startswith("429"))
            body = self.json(out)
            self.assertEqual(body["codigo"], "aguarde")
            self.assertEqual(out["headers"]["Retry-After"], str(body["aguarde_segundos"]))
            self.assertIn(body["aguarde_segundos"], range(198, 201))
            self.assertEqual(fake.call_count, 1)

    def test_dispara(self):
        for listing in (runs(ago=301), Response(b'{"workflow_runs":[]}')):
            index._last_refresh = None
            out, fake = self.run_with(listing, Response())
            self.assertTrue(out["status"].startswith("202"))
            body = self.json(out)
            self.assertEqual(body["codigo"], "iniciada")
            self.assertTrue(body["desde"].endswith("Z"))
            first, second = (c.args[0] for c in fake.call_args_list)
            self.assertEqual(first.full_url, f"{WORKFLOW}/runs?per_page=1")
            self.assertEqual(first.get_method(), "GET")
            self.assertEqual(second.full_url, f"{WORKFLOW}/dispatches")
            self.assertEqual(second.get_method(), "POST")
            self.assertEqual(json.loads(second.data), {"ref": "main"})
            self.assertEqual(second.get_header("Authorization"), f"Bearer {SECRET}")

    def test_cache_de_15_segundos(self):
        out, fake = self.run_with(runs(ago=1000), Response())
        self.assertEqual(fake.call_count, 2)
        again, fake2 = self.run_with()
        fake2.assert_not_called()
        self.assertEqual(self.json(again)["codigo"], "em_andamento")
        self.assertEqual(self.json(again)["desde"], self.json(out)["desde"])

    def test_falha_na_listagem(self):
        for error in (OSError("x"), HTTPError("u", 500, "m", {}, None), TimeoutError()):
            index._last_refresh = None
            out, fake = self.run_with(error)
            self.assertTrue(out["status"].startswith("502"))
            self.assertEqual(self.json(out)["codigo"], "github")
            self.assertEqual(fake.call_count, 1)
        index._last_refresh = None
        out, fake = self.run_with(Response(b"nao json"))
        self.assertTrue(out["status"].startswith("502"))
        self.assertEqual(fake.call_count, 1)

    def test_falha_no_disparo(self):
        errors = [HTTPError("u", code, "m", {}, io.BytesIO(b"corpo-upstream")) for code in (401, 403, 422)]
        errors.append(TimeoutError())
        for error in errors:
            index._last_refresh = None
            out, fake = self.run_with(runs(ago=1000), error)
            self.assertTrue(out["status"].startswith("502"))
            self.assertEqual(self.json(out)["codigo"], "github")
            self.assertEqual(fake.call_count, 2)
            self.assertNotIn(b"corpo-upstream", out["body"])
            self.assertNotIn(SECRET.encode(), out["body"])


    def test_coletar_dispara_sem_origem(self):
        for method in ("GET", "POST"):
            index._last_refresh = None
            out, fake = self.run_with(runs(ago=1000), Response(), method=method, origin=None, path="/api/coletar")
            self.assertTrue(out["status"].startswith("202"), method)
            self.assertEqual(self.json(out)["codigo"], "iniciada")
            self.assertEqual(fake.call_count, 2)

    def test_coletar_metodo(self):
        out, fake = self.run_with(method="DELETE", origin=None, path="/api/coletar")
        self.assertTrue(out["status"].startswith("405"))
        fake.assert_not_called()

    def test_coletar_com_segredo(self):
        with mock.patch.dict(os.environ, {"CRON_SECRET": "segredo-cron"}):
            out, fake = self.run_with(method="POST", origin=None, path="/api/coletar")
            self.assertTrue(out["status"].startswith("403"))
            self.assertEqual(self.json(out)["codigo"], "segredo")
            fake.assert_not_called()
            for extra in ({"HTTP_X_CRON_SECRET": "segredo-cron"},
                          {"HTTP_AUTHORIZATION": "Bearer segredo-cron"}):
                index._last_refresh = None
                out, fake = self.run_with(runs(ago=1000), Response(), method="POST",
                                          origin=None, path="/api/coletar", extra=extra)
                self.assertTrue(out["status"].startswith("202"), extra)
                self.assertEqual(fake.call_count, 2)

    def test_estado_velho_dispara_coleta(self):
        estado = json.dumps({"live": {"captured": iso(3600)}}).encode()
        with mock.patch.object(index, "published_revision", return_value="abc"), \
                mock.patch.object(index, "urlopen", side_effect=[Response(estado), runs(ago=1000), Response()]) as fake:
            out = call(method="GET", path="/api/estado")
        self.assertTrue(out["status"].startswith("200"))
        self.assertEqual(out["body"], estado)
        self.assertEqual(fake.call_count, 3)

    def test_estado_novo_nao_dispara(self):
        estado = json.dumps({"live": {"captured": iso(60)}}).encode()
        with mock.patch.object(index, "published_revision", return_value="abc"), \
                mock.patch.object(index, "urlopen", side_effect=[Response(estado)]) as fake:
            out = call(method="GET", path="/api/estado")
        self.assertTrue(out["status"].startswith("200"))
        self.assertEqual(fake.call_count, 1)

    def test_erro_github_devolve_status(self):
        from urllib.error import HTTPError
        erro = HTTPError("https://api.github.com", 401, "Bad credentials", None, None)
        with mock.patch.object(index, "urlopen", side_effect=erro):
            out = call()
        self.assertTrue(out["status"].startswith("502"))
        self.assertEqual(json.loads(out["body"])["github_status"], 401)

    def test_token_com_quebra_de_linha(self):
        with mock.patch.dict(os.environ, {"GITHUB_TOKEN": "abc\ndef "}):
            out, fake = self.run_with(runs(ago=1000), Response())
        self.assertTrue(out["status"].startswith("202"))
        listing = fake.call_args_list[0].args[0]
        self.assertEqual(listing.headers["Authorization"], "Bearer abcdef")

    def test_regressao_rotas(self):
        with mock.patch.object(index, "published_revision", return_value="abc"), \
                mock.patch.object(index, "urlopen", return_value=Response(b'{"live":{}}')):
            out = call(method="GET", path="/api/estado")
        self.assertTrue(out["status"].startswith("200"))
        self.assertEqual(out["body"], b'{"live":{}}')
        out = call(method="GET", path="/api/referencias")
        self.assertTrue(out["status"].startswith("200"))
        self.assertTrue(json.loads(out["body"]))
        out = call(method="GET", path="/api/inexistente")
        self.assertTrue(out["status"].startswith("404"))


if __name__ == "__main__":
    unittest.main()
