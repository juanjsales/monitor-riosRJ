"""Vercel API. The scheduled collector publishes the data on GitHub.

Every route is read-only except POST /api/atualizar, which asks GitHub Actions
to run the collection workflow on demand (needs the GITHUB_TOKEN variable).
"""
import http.client
import json
import os
from datetime import datetime, timezone
from pathlib import Path
import time
from urllib.parse import urlsplit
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
WORKFLOW_URL = f"https://api.github.com/repos/{REPOSITORY}/actions/workflows/coletar-chuva.yml"
REFRESH_COOLDOWN = 300
REFRESH_CACHE_SECONDS = 15
_cached_head = ("", 0.0)
_last_refresh = None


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


def _reply(status, payload, headers=()):
    return status, json.dumps(payload, ensure_ascii=False).encode("utf-8"), list(headers)


def _github_error():
    return _reply("502 Bad Gateway", {"codigo": "github", "error": "Falha ao solicitar a coleta"})


def _parse_time(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)


def handle_refresh(environ):
    """Return (status, body, extra headers) for /api/atualizar."""
    global _last_refresh
    if environ.get("REQUEST_METHOD", "GET") != "POST":
        return _reply("405 Method Not Allowed", {"codigo": "metodo", "error": "Use POST"}, [("Allow", "POST")])
    try:
        origin_host = urlsplit(environ.get("HTTP_ORIGIN", "")).netloc
    except ValueError:
        origin_host = ""
    if not origin_host or origin_host not in (environ.get("HTTP_HOST"), environ.get("HTTP_X_FORWARDED_HOST")):
        return _reply("403 Forbidden", {"codigo": "origem", "error": "Origem nao permitida"})
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    if not token:
        return _reply("503 Service Unavailable", {"codigo": "nao_configurado", "error": "Atualizacao sob demanda nao configurada"})
    now = time.monotonic()
    if _last_refresh and now < _last_refresh[1]:
        return _last_refresh[0]
    headers = {
        "Accept": "application/vnd.github+json",
        "Authorization": f"Bearer {token}",
        "User-Agent": "MonitorFariaTimbo",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    try:
        listing = Request(f"{WORKFLOW_URL}/runs?per_page=1", headers=headers)
        with urlopen(listing, timeout=3) as upstream:
            runs = json.load(upstream)["workflow_runs"]
        latest = runs[0] if runs else None
        if latest and latest["status"] != "completed":
            reply = _reply("202 Accepted", {"codigo": "em_andamento", "desde": latest["created_at"]})
        else:
            age = None
            if latest:
                age = (datetime.now(timezone.utc) - _parse_time(latest["created_at"])).total_seconds()
            if age is not None and age < REFRESH_COOLDOWN:
                wait = min(300, max(1, int(REFRESH_COOLDOWN - age)))
                reply = _reply("429 Too Many Requests",
                               {"codigo": "aguarde", "error": "Coleta recente", "aguarde_segundos": wait},
                               [("Retry-After", str(wait))])
            else:
                since = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                dispatch = Request(
                    f"{WORKFLOW_URL}/dispatches",
                    data=json.dumps({"ref": "main"}).encode("utf-8"),
                    headers={**headers, "Content-Type": "application/json"},
                    method="POST",
                )
                with urlopen(dispatch, timeout=5) as upstream:
                    code = getattr(upstream, "status", None)
                    if code is None:
                        code = upstream.getcode()
                    if not 200 <= code < 300:
                        raise OSError
                reply = _reply("202 Accepted", {"codigo": "iniciada", "desde": since})
                _last_refresh = (_reply("202 Accepted", {"codigo": "em_andamento", "desde": since}), now + REFRESH_CACHE_SECONDS)
                return reply
    except (OSError, http.client.HTTPException, KeyError, TypeError, ValueError, IndexError):
        reply = _github_error()
    _last_refresh = (reply, now + REFRESH_CACHE_SECONDS)
    return reply


def app(environ, start_response):
    path = environ.get("PATH_INFO", "/")
    if path == "/api/atualizar":
        status, body, extra = handle_refresh(environ)
        start_response(status, [
            ("Content-Type", "application/json; charset=utf-8"),
            ("Cache-Control", "no-store"),
            ("Content-Length", str(len(body))),
            *extra,
        ])
        return [body]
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
