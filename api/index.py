"""Vercel API. The scheduled collector publishes the data on GitHub.

Every route is read-only except POST /api/atualizar (panel button) and
/api/coletar (external clock / Vercel Schedule heartbeat), which ask GitHub
Actions to run the collection workflow on demand (needs the GITHUB_TOKEN
variable). GET /api/estado also dispatches a collection when the published
state is stale, so an open panel heals itself even if every clock fails:
GitHub's own schedule is only a backup, it drops most */5 runs in practice.
"""
import hmac
import http.client
import json
import os
from datetime import datetime, timezone
from pathlib import Path
import time
from urllib.parse import urlsplit
from urllib.error import HTTPError, URLError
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
# 4 min, below the 5-min clock: an equal cooldown would make the clock
# skip a tick whenever a run starts a few seconds late.
REFRESH_COOLDOWN = 240
REFRESH_CACHE_SECONDS = 15
STALE_AFTER_SECONDS = 360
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


def _github_error(upstream_status=None):
    payload = {"codigo": "github", "error": "Falha ao solicitar a coleta"}
    if upstream_status:
        # Status only (401 token invalido, 403 sem permissao, 404 repo ou
        # workflow fora do alcance do token); never the token or the body.
        payload["github_status"] = upstream_status
    return _reply("502 Bad Gateway", payload)


def _parse_time(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)


def handle_refresh(environ):
    """Return (status, body, extra headers) for /api/atualizar."""
    if environ.get("REQUEST_METHOD", "GET") != "POST":
        return _reply("405 Method Not Allowed", {"codigo": "metodo", "error": "Use POST"}, [("Allow", "POST")])
    try:
        origin_host = urlsplit(environ.get("HTTP_ORIGIN", "")).netloc
    except ValueError:
        origin_host = ""
    if not origin_host or origin_host not in (environ.get("HTTP_HOST"), environ.get("HTTP_X_FORWARDED_HOST")):
        return _reply("403 Forbidden", {"codigo": "origem", "error": "Origem nao permitida"})
    return _dispatch_collection()


def handle_coletar(environ):
    """Return (status, body, extra headers) for /api/coletar.

    Lightweight trigger for an external 5-minute clock (cron-job.org) and the
    Vercel Schedule heartbeat. When CRON_SECRET is set, the caller must send
    it as a Bearer token or X-Cron-Secret header; without it, the 4-minute
    cooldown in _dispatch_collection is the only guard, same as the button.
    """
    if environ.get("REQUEST_METHOD", "GET") not in ("GET", "POST"):
        return _reply("405 Method Not Allowed", {"codigo": "metodo", "error": "Use GET ou POST"}, [("Allow", "GET, POST")])
    secret = os.environ.get("CRON_SECRET", "").strip()
    if secret:
        sent = environ.get("HTTP_X_CRON_SECRET", "")
        authorization = environ.get("HTTP_AUTHORIZATION", "")
        if authorization.startswith("Bearer "):
            sent = authorization[len("Bearer "):]
        if not hmac.compare_digest(sent, secret):
            return _reply("403 Forbidden", {"codigo": "segredo", "error": "Segredo invalido"})
    return _dispatch_collection()


def _maybe_dispatch_if_stale(body):
    """Dispatch a collection when the published state is too old.

    The panel polls /api/estado every minute, so a stale state heals itself
    within a minute of someone opening it, whatever happened to the clocks.
    """
    try:
        captured = json.loads(body)["live"]["captured"]
        age = (datetime.now(timezone.utc) - _parse_time(captured)).total_seconds()
    except (ValueError, KeyError, TypeError):
        return
    if age > STALE_AFTER_SECONDS:
        _dispatch_collection()


def _dispatch_collection():
    global _last_refresh
    # Drop whitespace anywhere: a token pasted from a phone can carry a
    # line break in the middle, which GitHub rejects as invalid.
    token = "".join(os.environ.get("GITHUB_TOKEN", "").split())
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
                wait = min(REFRESH_COOLDOWN, max(1, int(REFRESH_COOLDOWN - age)))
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
    except HTTPError as exc:
        reply = _github_error(exc.code)
    except (OSError, http.client.HTTPException, KeyError, TypeError, ValueError, IndexError):
        reply = _github_error()
    _last_refresh = (reply, now + REFRESH_CACHE_SECONDS)
    return reply


def app(environ, start_response):
    path = environ.get("PATH_INFO", "/")
    if path in ("/api/atualizar", "/api/coletar"):
        handler = handle_refresh if path == "/api/atualizar" else handle_coletar
        status, body, extra = handler(environ)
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
            if path == "/api/estado":
                _maybe_dispatch_if_stale(body)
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
