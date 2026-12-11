"""Read-only Vercel API. The scheduled collector publishes the data on GitHub."""
from pathlib import Path
import time
from urllib.error import URLError
from urllib.request import urlopen

PROJECT = Path(__file__).resolve().parents[1] / "Monitor-Faria-Timbo"
PUBLISHED = "https://raw.githubusercontent.com/juanjsales/monitor-riosRJ/dados-monitor"
LIVE = {"/api/estado": "estado.json", "/api/avaliacao-medida": "avaliacao-medida.json"}
ARTIFACTS = {
    "/api/mapa": "hidrografia.json",
    "/api/bairros": "bairros.json",
    "/api/replays-2026": "replays-2026.json",
    "/api/percurso": "percurso.json",
    "/api/guanabara": "guanabara.json",
    "/api/replay": "fevereiro-2024.json",
    "/api/avaliacao": "avaliacao.json",
    "/api/referencias": "referencias.json",
}


def app(environ, start_response):
    path = environ.get("PATH_INFO", "/")
    status = "200 OK"
    cache = "public, max-age=300"
    if path in LIVE:
        cache = "public, max-age=0, s-maxage=45"
        try:
            with urlopen(f"{PUBLISHED}/{LIVE[path]}?minute={int(time.time()) // 60}", timeout=6) as upstream:
                body = upstream.read()
        except (URLError, OSError):
            status, cache, body = "503 Service Unavailable", "no-store", b'{"error":"Coleta indisponivel"}'
    elif path in ARTIFACTS:
        body = (PROJECT / ARTIFACTS[path]).read_bytes()
    else:
        status, cache, body = "404 Not Found", "no-store", b'{"error":"Rota inexistente"}'
    start_response(status, [
        ("Content-Type", "application/json; charset=utf-8"),
        ("Cache-Control", cache),
        ("Content-Length", str(len(body))),
    ])
    return [body]
