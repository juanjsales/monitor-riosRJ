"""Registro de episódios para calibração futura do risco de cheia.

Cada coleta grava uma amostra compacta (classe, razão de carga, chuva, maré,
estágio do COR e disponibilidade da fonte), sem prazo de expiração: são
poucas centenas de linhas por dia e é essa série que permite, depois de uma
estação chuvosa, medir falso alarme, antecedência e transformar a classe
qualitativa em probabilidade calibrada.

Episódios são segmentados automaticamente das amostras relevantes (classe
moderado ou acima, ou gatilho de chuva medida), unindo amostras separadas
por até 90 minutos. O desfecho de cada episódio (alagou / não alagou, hora
de início, fonte) é rotulado manualmente pela linha de comando:

    python calibracao.py listar
    python calibracao.py rotular <id> alagou --inicio 2026-12-20T21:40-03:00 \
        --fonte "Balanço do COR" --nota "Rua Leopoldo Bulhões"
    python calibracao.py resumo
"""
import argparse
from contextlib import closing
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
import sys

ROOT = Path(__file__).resolve().parent
DATABASE = ROOT / "historico.db"
CLASSES = ("baixo", "moderado", "alto", "muito_alto")
RELEVANT_CLASSES = {"moderado", "alto", "muito_alto"}
MERGE_GAP = timedelta(minutes=90)
# Mesmo gatilho experimental da avaliação histórica (Piedade e Grande Méier)
TRIGGER_STATIONS = ("piedade", "grande meier", "grande méier")
RESULTS = ("alagou", "nao_alagou")


def ensure_tables(connection):
    connection.execute(
        "CREATE TABLE IF NOT EXISTS amostras_calibracao ("
        "captured TEXT PRIMARY KEY, disponivel INTEGER NOT NULL, classe TEXT, "
        "load_ratio REAL, load_min REAL, load_max REAL, "
        "p15_mm REAL, p1h_mm REAL, p4h_mm REAL, p96_mm REAL, estacoes INTEGER, "
        "mare_m REAL, cor_id INTEGER, gatilho_chuva INTEGER NOT NULL DEFAULT 0, "
        "realtime_level TEXT, erro TEXT)"
    )
    connection.execute(
        "CREATE TABLE IF NOT EXISTS episodios_calibracao ("
        "id TEXT PRIMARY KEY, inicio TEXT NOT NULL, fim TEXT NOT NULL, "
        "amostras INTEGER NOT NULL, classe_maxima TEXT, load_ratio_max REAL, "
        "p15_max REAL, p1h_max REAL, p4h_max REAL, p96_max REAL, "
        "mare_max REAL, cor_max INTEGER, gatilho_chuva INTEGER NOT NULL DEFAULT 0, "
        "resultado TEXT, resultado_inicio TEXT, resultado_fonte TEXT, "
        "resultado_nota TEXT, rotulado_em TEXT)"
    )


def _num(value):
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _trigger(alerta_rio):
    if not (alerta_rio or {}).get("fresh"):
        return 0  # leitura velha não é observação válida para calibração
    for station in (alerta_rio or {}).get("stations") or []:
        name = (station.get("name") or "").strip().lower()
        if name not in TRIGGER_STATIONS:
            continue
        mm15, mm1h = _num(station.get("mm_15m")), _num(station.get("mm_1h"))
        if (mm15 is not None and mm15 >= 10) or (mm1h is not None and mm1h >= 15):
            return 1
    return 0


def sample_from_payload(payload):
    """Extrai a amostra compacta de um payload de coleta (nunca levanta)."""
    hydrology = payload.get("hydrology") or {}
    risk = hydrology.get("flood_risk") or {}
    inputs = hydrology.get("inputs") or {}
    band = risk.get("load_ratio_band") or [None, None]
    alerta_rio = payload.get("alerta_rio") or {}
    tide = ((payload.get("tide_state") or {}).get("current") or {})
    cor = payload.get("cor_stage") or {}
    realtime = payload.get("realtime") or {}
    available = bool(hydrology.get("available"))
    return (
        payload["captured"],
        1 if available else 0,
        risk.get("risk_class") if available else None,
        _num(risk.get("load_ratio")),
        _num(band[0]) if len(band) > 0 else None,
        _num(band[1]) if len(band) > 1 else None,
        _num(inputs.get("p15_idw_mm")),
        _num(inputs.get("p1h_idw_mm")),
        _num(inputs.get("p4h_idw_mm")),
        _num(inputs.get("p96_idw_mm")),
        inputs.get("station_count") if isinstance(inputs.get("station_count"), int) else None,
        _num(tide.get("height_m")),
        cor.get("id") if isinstance(cor.get("id"), int) else None,
        _trigger(alerta_rio),
        realtime.get("level") if isinstance(realtime.get("level"), str) else None,
        None if available else (hydrology.get("reason") or alerta_rio.get("error")),
    )


def record_sample(connection, payload):
    ensure_tables(connection)
    connection.execute(
        "INSERT OR IGNORE INTO amostras_calibracao VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        sample_from_payload(payload),
    )


def backfill(connection):
    """Importa amostras das coletas já guardadas, uma única vez."""
    ensure_tables(connection)
    if connection.execute("SELECT COUNT(*) FROM amostras_calibracao").fetchone()[0]:
        return 0
    if not connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'coletas'"
    ).fetchone():
        return 0
    imported = 0
    for (raw,) in connection.execute("SELECT payload FROM coletas ORDER BY captured"):
        try:
            record_sample(connection, json.loads(raw))
            imported += 1
        except (ValueError, KeyError, TypeError):
            continue
    return imported


def _relevant(row):
    return row["classe"] in RELEVANT_CLASSES or bool(row["gatilho_chuva"])


def _episode_id(inicio):
    return inicio.replace("-", "").replace(":", "")[:15]


HISTORICAL_EPISODES = (
    # Reconstruídos de boletins (RESULTADOS.md); os limiares do modelo foram
    # conferidos nestes casos, então eles ficam fora da matriz de calibração.
    ("hist-20260209", "2026-02-09T13:00:00-03:00", "2026-02-10T01:00:00-03:00",
     0, "muito_alto", 5.372, 18.0, 42.0, 75.0, 159.0, 0.97, 3, 1,
     "alagou", None,
     "Balanço do COR e Voz das Comunidades (transbordamento já relatado às 20h10; "
     "hora de início não publicada)",
     "Manguinhos, Rua Leopoldo Bulhões. Entradas reconstruídas de boletins; "
     "fora da matriz de calibração.", None),
    ("hist-20261107", "2026-11-07T15:00:00-03:00", "2026-11-07T16:00:00-03:00",
     0, "muito_alto", 1.341, 10.0, 31.3, 34.2, 25.0, 0.75, 2, 1,
     "alagou", None,
     "Alerta Rio via O Dia (28,4 mm em Piedade e 34,2 mm no Grande Méier das "
     "15h às 16h) e balanço do COR; relato de morador de transbordamento",
     "Faria–Timbó. Entradas reconstruídas de boletins; fora da matriz de "
     "calibração.", None),
)


KNOWN_LABELS = {
    # Desfechos confirmados em campo, versionados no código para o rótulo
    # sobreviver à reconstrução dos episódios e à troca da base publicada.
    # Um rótulo manual já gravado na base tem precedência sobre estes.
    "20261219T205023": {
        "resultado": "nao_alagou",
        "resultado_inicio": None,
        "resultado_fonte": (
            "Reel do Facebook da página O Grito de Higienópolis, "
            "19/12/2026 às 18h21 BRT "
            "(https://facebook.com/reel/1183919944605703/); comentário "
            "às 19h52 BRT registrou que não transbordou"),
        "resultado_nota": (
            "Higienópolis, trecho baixo do Faria–Timbó: rio no limite "
            "máximo às 18h20 BRT, aviso a moradores de áreas de "
            "alagamento; sem transbordamento registrado. Quase-evento: "
            "não foi calma, foi limite sem transbordar."),
        "rotulado_em": "2026-12-21T23:47:00-03:00",
    },
}


def seed_historical(connection):
    ensure_tables(connection)
    connection.executemany(
        "INSERT OR IGNORE INTO episodios_calibracao "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        HISTORICAL_EPISODES,
    )


def rebuild_episodes(connection):
    """Segmenta episódios das amostras, preservando rótulos já dados."""
    ensure_tables(connection)
    connection.row_factory = sqlite3.Row
    rows = [dict(r) for r in connection.execute(
        "SELECT * FROM amostras_calibracao ORDER BY captured")]
    labels = {
        r["id"]: dict(r) for r in connection.execute(
            "SELECT id, resultado, resultado_inicio, resultado_fonte, "
            "resultado_nota, rotulado_em FROM episodios_calibracao "
            "WHERE resultado IS NOT NULL")
    }
    groups = []
    for row in rows:
        if not _relevant(row):
            continue
        moment = datetime.fromisoformat(row["captured"])
        if groups and moment - groups[-1][-1][0] <= MERGE_GAP:
            groups[-1].append((moment, row))
        else:
            groups.append([(moment, row)])
    connection.execute(
        "DELETE FROM episodios_calibracao WHERE id NOT LIKE 'hist-%'")
    for group in groups:
        samples = [row for _, row in group]
        inicio, fim = samples[0]["captured"], samples[-1]["captured"]
        classes = [s["classe"] for s in samples if s["classe"] in CLASSES]
        episode_id = _episode_id(inicio)
        label = labels.get(episode_id) or KNOWN_LABELS.get(episode_id, {})
        def peak(key):
            values = [s[key] for s in samples if s[key] is not None]
            return max(values) if values else None
        connection.execute(
            "INSERT INTO episodios_calibracao VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                episode_id, inicio, fim, len(samples),
                max(classes, key=CLASSES.index) if classes else None,
                peak("load_ratio"), peak("p15_mm"), peak("p1h_mm"),
                peak("p4h_mm"), peak("p96_mm"), peak("mare_m"), peak("cor_id"),
                1 if any(s["gatilho_chuva"] for s in samples) else 0,
                label.get("resultado"), label.get("resultado_inicio"),
                label.get("resultado_fonte"), label.get("resultado_nota"),
                label.get("rotulado_em"),
            ),
        )
    seed_historical(connection)
    connection.row_factory = None
    return len(groups)


def label_episode(connection, episode_id, resultado, inicio=None, fonte=None, nota=None):
    if resultado not in RESULTS:
        raise ValueError(f"resultado deve ser um de {RESULTS}")
    ensure_tables(connection)
    cursor = connection.execute(
        "UPDATE episodios_calibracao SET resultado = ?, resultado_inicio = ?, "
        "resultado_fonte = ?, resultado_nota = ?, rotulado_em = ? WHERE id = ?",
        (resultado, inicio, fonte, nota,
         datetime.now(timezone.utc).isoformat(), episode_id),
    )
    if cursor.rowcount == 0:
        raise KeyError(f"episódio não encontrado: {episode_id}")


def summary(connection):
    ensure_tables(connection)
    connection.row_factory = sqlite3.Row
    total, first, unavailable = connection.execute(
        "SELECT COUNT(*), MIN(captured), SUM(1 - disponivel) "
        "FROM amostras_calibracao").fetchone()
    episodes = [dict(r) for r in connection.execute(
        "SELECT * FROM episodios_calibracao ORDER BY inicio")]
    connection.row_factory = None
    historical = [e for e in episodes if e["id"].startswith("hist-")]
    episodes = [e for e in episodes if not e["id"].startswith("hist-")]
    labeled = [e for e in episodes if e["resultado"]]
    matrix = {"acerto": 0, "falso_alarme": 0, "perdido": 0, "correto_sem_alerta": 0}
    lead_minutes = []
    for episode in labeled:
        alerted = episode["classe_maxima"] in ("alto", "muito_alto")
        flooded = episode["resultado"] == "alagou"
        if alerted and flooded:
            matrix["acerto"] += 1
        elif alerted:
            matrix["falso_alarme"] += 1
        elif flooded:
            matrix["perdido"] += 1
        else:
            matrix["correto_sem_alerta"] += 1
        if flooded and episode["resultado_inicio"]:
            start = datetime.fromisoformat(episode["inicio"])
            onset = datetime.fromisoformat(episode["resultado_inicio"])
            lead_minutes.append(round((onset - start).total_seconds() / 60))
    return {
        "amostras": total or 0,
        "desde": first,
        "amostras_sem_fonte": unavailable or 0,
        "episodios": len(episodes),
        "episodios_historicos_reconstruidos": len(historical),
        "episodios_rotulados": len(labeled),
        "episodios_aguardando_rotulo": len(episodes) - len(labeled),
        "matriz_classe_alto_ou_acima": matrix if labeled else None,
        "antecedencia_min_episodios_rotulados": lead_minutes,
        "calibrado": False,
        "nota": ("Registro para calibração futura: a classe continua qualitativa "
                 "até haver episódios rotulados suficientes."),
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=DATABASE)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("listar", help="Lista episódios segmentados")
    sub.add_parser("resumo", help="Resumo do registro e da matriz de acerto")
    rotular = sub.add_parser("rotular", help="Rotula o desfecho de um episódio")
    rotular.add_argument("id")
    rotular.add_argument("resultado", choices=RESULTS)
    rotular.add_argument("--inicio", help="Hora de início do alagamento (ISO 8601)")
    rotular.add_argument("--fonte", help="Fonte do desfecho (ex.: balanço do COR)")
    rotular.add_argument("--nota", help="Local e observação")
    args = parser.parse_args(argv)
    with closing(sqlite3.connect(args.db)) as connection, connection:
        ensure_tables(connection)
        backfill(connection)
        rebuild_episodes(connection)
        if args.command == "listar":
            connection.row_factory = sqlite3.Row
            for row in connection.execute(
                    "SELECT * FROM episodios_calibracao ORDER BY inicio"):
                episode = dict(row)
                print(f"{episode['id']}  {episode['inicio']} → {episode['fim']}  "
                      f"classe máx. {episode['classe_maxima']}  "
                      f"R máx. {episode['load_ratio_max']}  "
                      f"p1h máx. {episode['p1h_max']} mm  "
                      f"resultado: {episode['resultado'] or 'aguardando rótulo'}")
        elif args.command == "rotular":
            label_episode(connection, args.id, args.resultado,
                          inicio=args.inicio, fonte=args.fonte, nota=args.nota)
            print(f"Episódio {args.id} rotulado como {args.resultado}.")
        else:
            print(json.dumps(summary(connection), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
