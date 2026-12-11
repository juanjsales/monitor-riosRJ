import json
import os
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit


ROOT = Path(__file__).resolve().parents[1]
PROJECT = ROOT / "Monitor-Faria-Timbo"
sys.path.insert(0, str(PROJECT))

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

_live_cache = {"captured": 0.0, "payload": None}


def collect_live():
    import monitor

    now = time.time()
    if _live_cache["payload"] is not None and now - _live_cache["captured"] < 240:
        return _live_cache["payload"]
    payload = monitor.collect()
    payload = monitor._enrich_live_payload(payload)
    _live_cache.update(captured=now, payload=payload)
    return payload


def app(environ, start_response):
    path = urlsplit(environ.get("PATH_INFO", "/")).path

    if path == "/api/stream":
        body = b"event: ready\ndata: 0\n\n"
        headers = [
            ("Content-Type", "text/event-stream; charset=utf-8"),
            ("Cache-Control", "no-store"),
            ("Content-Length", str(len(body))),
        ]
        start_response("200 OK", headers)
        return [body]

    if path in ARTIFACTS:
        source = PROJECT / ARTIFACTS[path]
        if not source.is_file():
            start_response("404 Not Found", [("Content-Type", "text/plain; charset=utf-8")])
            return [b"Not found"]
        body = source.read_bytes()
        start_response("200 OK", [
            ("Content-Type", "application/json"),
            ("Cache-Control", "public, max-age=300"),
            ("Content-Length", str(len(body))),
        ])
        return [body]

    if path == "/api/estado":
        try:
            live = collect_live()
            error = None
        except Exception as exc:
            live = None
            error = str(exc)

        import monitor
        body = json.dumps({
            "points": monitor.POINTS,
            "live": live,
            "error": error,
            "cor": monitor.COR,
            "hydro": monitor.HYDRO,
            "silent_count": 0,
            "default_mode": "live",
            "interval_seconds": 300,
        }, ensure_ascii=False).encode("utf-8")
        start_response("200 OK", [
            ("Content-Type", "application/json"),
            ("Cache-Control", "no-store"),
            ("Content-Length", str(len(body))),
        ])
        return [body]

    body = b"Not found"
    start_response("404 Not Found", [
        ("Content-Type", "text/plain; charset=utf-8"),
        ("Content-Length", str(len(body))),
    ])
    return [body]
