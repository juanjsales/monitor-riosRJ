"""Gera os itinerários dirigidos publicados no modo Caminho da água."""
from collections import defaultdict
from heapq import heappop, heappush
import json
from math import dist
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CONFLUENCE = (-43.265579, -22.871638)
CUNHA_OUTLET = (-43.232821, -22.869131)
BRANCHES = {"RIO FARIA": "Faria", "RIO TIMBO": "Timbó"}
COMMON = {"CANAL FARIA-TIMBO", "RIO JACARE (MANGUINHOS)", "CANAL DO CUNHA"}
LABELS = {
    "RIO FARIA": "Rio Faria",
    "RIO TIMBO": "Rio Timbó",
    "CANAL FARIA-TIMBO": "Canal Faria–Timbó",
    "RIO JACARE (MANGUINHOS)": "Rio Jacaré · trecho final",
    "CANAL DO CUNHA": "Canal do Cunha",
}
MANUAL = ("https://fundacaorioaguas.prefeitura.rio/wp-content/uploads/sites/48/"
          "2022/05/Arte_Livro_Rios_do_Rio_28x28CM_Fechado_Final_Atualizado_Abr_2021_final.pdf#page=84")
TIDAL_STUDY = ("https://jgeotec.com.br/wp-content/uploads/2023/05/"
               "IDENTIFICACAO-DE-POLUICAO-HIDRICA-A-PARTIR-DE-TECNICAS-DE-SENSORIAMENTO-REMOTO-CASO-DE-ESTUDO-DO.pdf#page=3")
# Eixo esquemático digitalizado entre as margens públicas do OpenStreetMap.
# A abertura sul e a ligação com o Cunha são documentadas no estudo acima.
FUNDAO = [
    CUNHA_OUTLET, (-43.2323487, -22.8681994), (-43.23210, -22.86725),
    (-43.23125, -22.86705), (-43.22985, -22.86692), (-43.22845, -22.86738),
    (-43.22725, -22.86796), (-43.22610, -22.86882), (-43.22500, -22.87005),
    (-43.22380, -22.87103), (-43.22235, -22.87165), (-43.22050, -22.87152),
    (-43.21870, -22.87192), (-43.21660, -22.87204), (-43.21512, -22.87167),
    (-43.21428, -22.87080), (-43.21352, -22.86974),
]


def directed_edges(collection, names):
    edges = defaultdict(list)
    for feature in collection["features"]:
        props, geometry = feature["properties"], feature["geometry"]
        name = props.get("nom_hidro")
        if name not in names:
            continue
        paths = geometry["coordinates"] if geometry["type"] == "MultiLineString" else [geometry["coordinates"]]
        for path, direction in zip(paths, props["flow"], strict=True):
            if not direction:
                continue
            points = [tuple(point) for point in (path if direction > 0 else reversed(path))]
            for start, end in zip(points, points[1:]):
                if start != end:
                    edges[start].append((end, name))
    return edges


def itinerary(edges, start, outlet):
    best, previous = {start: 0}, {}
    queue = [(0, start)]
    while queue:
        length, point = heappop(queue)
        if length != best[point]:
            continue
        if point == outlet:
            break
        for target, name in edges[point]:
            distance = length + dist(point, target)
            if distance < best.get(target, float("inf")):
                best[target] = distance
                previous[target] = (point, name)
                heappush(queue, (distance, target))
    if outlet not in previous:
        raise ValueError(f"O traçado municipal não conecta {start} a {outlet}")
    track = []
    point = outlet
    while point != start:
        parent, name = previous[point]
        track.append((parent, point, name))
        point = parent
    result = []
    for parent, point, name in reversed(track):
        label = LABELS[name]
        if result and result[-1]["name"] == label:
            result[-1]["coordinates"].append(point)
        else:
            result.append({"name": label, "coordinates": [parent, point], "kind": "municipal"})
    return result


def build_route(collection):
    headwaters = {head["river"]: head for head in collection["headwaters"]}
    branches = []
    for name, label in BRANCHES.items():
        head = headwaters[name]
        branches.append({"id": label, "headwater": head,
                         "segments": itinerary(directed_edges(collection, {name}),
                                               tuple(head["point"]), CONFLUENCE)})
    common = itinerary(directed_edges(collection, COMMON), CONFLUENCE, CUNHA_OUTLET)
    common.append({"name": "Canal do Fundão · saída sul", "coordinates": FUNDAO, "kind": "tidal"})
    return {"branches": branches, "common": common, "confluence": CONFLUENCE,
            "mouth": FUNDAO[-1], "headwater_source": MANUAL, "tidal_source": TIDAL_STUDY,
            "coast_source": "https://www.openstreetmap.org/copyright"}


def download_route():
    collection = json.loads((ROOT / "hidrografia.json").read_text(encoding="utf-8"))
    (ROOT / "percurso.json").write_text(
        json.dumps(build_route(collection), ensure_ascii=False, separators=(",", ":")), encoding="utf-8")


if __name__ == "__main__":
    download_route()
