"""Reproduz a triagem histórica sem usar reanálise como previsão."""
import argparse
from datetime import datetime
import json

from monitor import ROOT, POINTS, get_json, point_parameters
from previos import HOUR, coincidences, forecast_frames, rain_triggers, series

PREVIOUS = "https://previous-runs-api.open-meteo.com/v1/forecast"
VARIABLE = "precipitation_previous_day1"


def evaluate_cases():
    cases = json.loads((ROOT / "episodios.json").read_text(encoding="utf-8"))
    tide = json.loads((ROOT / "mares.json").read_text(encoding="utf-8"))
    cases = [case for case in cases if case.get("model") and not case.get("control")]
    for case in cases:
        start, end = map(datetime.fromisoformat, (case["start"], case["end"]))
        model = case.setdefault("model", "gfs_seamless")
        params = point_parameters(VARIABLE)
        params.update(models=model, start_date=(start - 2 * HOUR).date(), end_date=end.date())
        data = get_json(PREVIOUS, params)
        if not isinstance(data, list) or len(data) != len(POINTS):
            raise ValueError("O arquivo de previsões retornou quantidade inesperada de pontos")
        samples = [series(point, VARIABLE) for point in data]
        frames = forecast_frames(POINTS, samples, start, end)
        rain = list(rain_triggers(frames, POINTS))
        totals = [pair for frame in frames for pair in frame["points"].values()]
        periods = [period for period in tide["periods"]
                   if datetime.fromisoformat(period["start"]) <= start
                   and datetime.fromisoformat(period["end"]) >= end]
        peaks = [entry for period in periods for entry in period["tides"]
                 if start <= datetime.fromisoformat(entry["time"]) <= end]
        case.update(frames=frames, rain=rain, tides=peaks, tide_complete=bool(periods),
                    matches=list(coincidences(rain, peaks)),
                    coverage=sum(None not in pair for pair in totals),
                    expected=len(totals),
                    maxima=[max((pair[i] for pair in totals if pair[i] is not None), default=None)
                            for i in range(2)])
    return {
        "source": "Open-Meteo Previous Runs · GFS ou JMA, 24 h antes de cada hora válida",
        "url": "https://open-meteo.com/en/docs/previous-runs-api",
        "tide_source": tide["source_2024"],
        "cases": cases,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    payload = evaluate_cases()
    (ROOT / "avaliacao.json").write_text(
        json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    for case in payload["cases"]:
        print(case["id"], case["coverage"], "/", case["expected"],
              "horas de chuva:", len(case["rain"]), "coincidências:", len(case["matches"]),
              "máximos:", case["maxima"])
