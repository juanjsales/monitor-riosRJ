"""Compara gatilhos experimentais usando pluviômetros arquivados no SQLite."""
from datetime import datetime, timedelta
import json

from previos import TIDE_WINDOW

RAIN_LIMITS = (10.0, 15.0)
BIN = timedelta(minutes=15)
STATIONS = {"Piedade": "13", "Grande Méier": "23"}


def hourly_source_coverage(connection):
    """Conta horários em comum sem equiparar estações ou acumulados de 24 h."""
    hours = {"alerta_rio": set(), "cemaden_horario": set()}
    for source, stamp in connection.execute(
        "SELECT DISTINCT source, strftime('%Y-%m-%dT%H:00:00+00:00', reading_time) "
        "FROM estacoes_medidas WHERE source IN ('alerta_rio', 'cemaden_horario') AND mm_1h >= 0"
    ):
        if stamp:
            hours[source].add(datetime.fromisoformat(stamp))
    return hours


def evaluate_measured(connection, root):
    cases = json.loads((root / "episodios.json").read_text(encoding="utf-8"))
    replays = json.loads((root / "replays-2026.json").read_text(encoding="utf-8"))["events"]
    tides = json.loads((root / "mares.json").read_text(encoding="utf-8"))["periods"]
    documented_rain = {event["id"]: event["rain"] for event in replays}
    cases.extend({"id": event["id"], "label": event["label"], "start": event["from"],
                  "end": event["through"], "source": event.get("local_source", event["rain"]["source"]),
                  "evidence": event["summary"]}
                 for event in replays if event["id"] not in {case["id"] for case in cases})
    sources = hourly_source_coverage(connection)
    common_hours = sources["alerta_rio"] & sources["cemaden_horario"]
    rows = []
    for case in sorted(cases, key=lambda case: case["start"]):
        start, end = (datetime.fromisoformat(case[key]) for key in ("start", "end"))
        observations = connection.execute(
            "SELECT station_id, reading_time, mm_15m, mm_1h FROM estacoes_medidas "
            "WHERE source = 'alerta_rio' AND julianday(reading_time) > julianday(?) "
            "AND julianday(reading_time) <= julianday(?) AND station_id IN (?, ?)",
            (start.isoformat(), end.isoformat(), *STATIONS.values()),
        )
        periods = [period for period in tides
                   if datetime.fromisoformat(period["start"]) <= start - TIDE_WINDOW
                   and datetime.fromisoformat(period["end"]) >= end + TIDE_WINDOW]
        peaks = [datetime.fromisoformat(tide["time"]) for period in tides
                 for tide in period["tides"] if tide["kind"] == "preamar"]
        covered_by_station = {station: set() for station in STATIONS.values()}
        triggers, uncertain = set(), []
        rain = documented_rain.get(case["id"])
        readings = list(case.get("readings", []))
        if rain:
            rain_start, rain_end = (datetime.fromisoformat(rain[key]) for key in ("from", "through"))
            if start <= rain_start < rain_end <= end:
                readings.extend({"station": station, "mm": amount, "end": rain["through"],
                                 "minutes": int((rain_end - rain_start) / timedelta(minutes=1))}
                                for station, amount in rain["stations"])
        for record in readings:
            limit = {15: RAIN_LIMITS[0], 60: RAIN_LIMITS[1]}.get(record["minutes"])
            if record["station"] not in STATIONS or limit is None or record["mm"] < limit:
                continue
            if record.get("end"):
                instant = datetime.fromisoformat(record["end"])
                if start < instant <= end:
                    triggers.add(instant)
            else:
                earliest, latest = map(datetime.fromisoformat, record["search"])
                if start <= earliest <= latest <= end:
                    uncertain.append((earliest, latest))
        for station, stamp, short, hourly in observations:
            instant = datetime.fromisoformat(stamp)
            if short is not None and hourly is not None:
                covered_by_station[station].add(-((start - instant) // BIN))
            if any(value is not None and value >= limit
                   for value, limit in zip((short, hourly), RAIN_LIMITS)):
                triggers.add(instant)
        covered = set.intersection(*covered_by_station.values())
        paired = [instant for instant in triggers
                  if any(abs(instant - peak) <= TIDE_WINDOW for peak in peaks)]
        expected = -((start - end) // BIN)
        onset = datetime.fromisoformat(case["onset"]) if case.get("onset") else None
        paired_uncertain = [window for window in uncertain if any(
            peak - TIDE_WINDOW <= window[0] <= window[1] <= peak + TIDE_WINDOW for peak in peaks)]
        possibly_paired = any(
            earliest <= peak + TIDE_WINDOW and latest >= peak - TIDE_WINDOW
            for earliest, latest in uncertain for peak in peaks)

        def result(hits, available, without_time=()):
            if not hits and without_time:
                return {"status": "Gatilho documentado · horário exato indisponível", "triggered": True}
            if not hits:
                if not available:
                    return {"status": "Maré sem cobertura"}
                return {"status": "Sem gatilho" if len(covered) == expected else "Cobertura insuficiente"}
            before = [instant for instant in hits if onset and instant < onset]
            return {"status": "Gatilho", "triggered": True, "first": min(hits).isoformat(),
                    "lead_minutes": int((onset - min(before)).total_seconds() // 60) if before else None}

        paired_result = result(paired, bool(periods), paired_uncertain)
        if paired:
            first = min(paired)
            peak = min(peaks, key=lambda instant: abs(instant - first))
            paired_result["peak"] = peak.isoformat()
            paired_result["tide_source"] = next(
                period["source"] for period in tides
                if any(datetime.fromisoformat(tide["time"]) == peak and tide["kind"] == "preamar"
                       for tide in period["tides"]))
        trigger_windows = [(instant, instant) for instant in triggers] + uncertain
        if not paired_result.get("triggered") and possibly_paired:
            paired_result["status"] = "Coincidência indeterminada · horário exato indisponível"
        elif not paired_result.get("triggered") and trigger_windows and all(
            any(datetime.fromisoformat(period["start"]) <= earliest - TIDE_WINDOW
                and datetime.fromisoformat(period["end"]) >= latest + TIDE_WINDOW for period in tides)
            for earliest, latest in trigger_windows
        ):
            paired_result["status"] = ("Sem gatilho" if len(covered) == expected else
                                       "Leituras com gatilho fora da janela de preamar · cobertura parcial")

        rows.append({"label": case["label"], "source": case["source"], "evidence": case.get("evidence"),
                     "rain_source": case.get("rain_source") or (rain or {}).get("source"),
                     "readings": readings, "start": case["start"], "end": case["end"],
                     "control": case.get("control", False), "covered": len(covered), "expected": expected,
                     "shared_hours": sum(start <= stamp < end for stamp in common_hours),
                     "rain": result(triggers, True, uncertain), "paired": paired_result})
    return {"cases": rows, "source_coverage": {"alerta_rio": len(sources["alerta_rio"]),
                                               "cemaden": len(sources["cemaden_horario"]),
                                               "shared_hours": len(common_hours)}}
