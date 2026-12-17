"""Atualiza os dados do painel publicado e preserva o histórico SQLite."""
import argparse
from contextlib import closing
import gzip
import json
from pathlib import Path
import shutil
import sqlite3

import calibracao
import monitor


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--seed", action="store_true", help="Importa a base local sem coletar")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    archive = args.output / "historico.db.gz"
    if not args.seed:
        with gzip.open(archive, "rb") as source, monitor.DATABASE.open("wb") as target:
            shutil.copyfileobj(source, target)
    if not args.seed:
        monitor.collect(compare_rain_sources=True)

    copy = args.output / "historico.db"
    with closing(monitor.database()) as source, closing(sqlite3.connect(copy)) as database:
        source.backup(database)
        row = database.execute("SELECT payload FROM coletas ORDER BY captured DESC LIMIT 1").fetchone()
        count = database.execute("SELECT COUNT(*) FROM previos").fetchone()[0]
        study = monitor.evaluate_measured(database, monitor.ROOT)
        calibration = calibracao.summary(database)
        # O painel hospedado usa somente o estado mais recente. Leituras, eventos
        # históricos e pré-avisos permanecem na base para as próximas coletas.
        with database:
            database.execute("DELETE FROM coletas WHERE captured < (SELECT MAX(captured) FROM coletas)")
        database.execute("PRAGMA journal_mode=DELETE")
        database.execute("VACUUM")
    if not row:
        raise RuntimeError("Base sem coleta para publicação")
    state = {
        "points": monitor.POINTS, "live": monitor._enrich_live_payload(json.loads(row[0])),
        "error": None, "cor": monitor.COR, "hydro": monitor.HYDRO,
        "silent_count": count, "default_mode": "live", "interval_seconds": 300,
        "calibracao": calibration,
    }
    for name, payload in (("estado", state), ("avaliacao-medida", study)):
        (args.output / f"{name}.json").write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    with copy.open("rb") as source, gzip.open(archive, "wb") as target:
        shutil.copyfileobj(source, target)
    copy.unlink()


if __name__ == "__main__":
    main()
