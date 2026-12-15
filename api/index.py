"""Read-only Vercel API. The scheduled collector publishes the data on GitHub."""
import json
from pathlib import Path
import time
from urllib.error import URLError
from urllib.request import Request, urlopen

PROJECT = Path(__file__).resolve().parents[1] / "Monitor-Faria-Timbo"
REPOSITORY = "juanjsales/monitor-riosRJ"
PUBLISHED = f"https://raw.githubusercontent.com/{REPOSITORY}"
HEAD_URL = f"https://api.github.com/repos/{REPOSITORY}/git/ref/heads/dados-monitor"
LIVE = {"/api/estado": "estado.json", "/api/avaliacao-medida": "avaliacao-medida.json"}
ARTIFACTS = {
    "/api/mapa": "hidrografia.json",
    "/api/bairros": "bairros.json",
    "/api/replays-2026": "replays-2026.json",
    "/api/percurso": "percurso.json",
    "/api/maracana": "maracana.json",
    "/api/guanabara": "guanabara.json",
    "/api/replay": "fevereiro-2024.json",
    "/api/avaliacao": "avaliacao.json",
    "/api/referencias": "referencias.json",
}
_cached_head = ("", 0.0)


def published_revision():
    global _cached_head
    now = time.monotonic()
    revision, expires = _cached_head
    if now < expires:
        return revision
    request = Request(HEAD_URL, headers={"Accept": "application/vnd.github+json", "User-Agent": "MonitorFariaTimbo"})
    try:
        with urlopen(request, timeout=3) as upstream:
            revision = json.load(upstream)["object"]["sha"]
    except (OSError, KeyError, ValueError):
        return "dados-monitor"
    _cached_head = (revision, now + 45)
    return revision


def app(environ, start_response):
    path = environ.get("PATH_INFO", "/")
    status = "200 OK"
    cache = "public, max-age=300"
    if path in LIVE:
        cache = "public, max-age=0, s-maxage=45"
        try:
            revision = published_revision()
            with urlopen(f"{PUBLISHED}/{revision}/{LIVE[path]}", timeout=6) as upstream:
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
