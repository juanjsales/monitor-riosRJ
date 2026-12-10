"""Orienta os segmentos usando as ligações de foz da camada municipal."""
from collections import defaultdict
from heapq import heappop, heappush
from math import dist

LINK_DISTANCE = 0.00023

# Catálogo de nascentes e origens cartografadas dos 21 cursos d'água (Data.Rio / Fundação Rio-Águas).
HEADWATER_CATALOG = {
    "001782": {
        "label": "Rio Faria",
        "region": "Serra dos Pretos Forros (Água Santa / Piedade)",
        "kind": "nascente cartografada",
        "nature": "natural",
    },
    "001773": {
        "label": "Rio Timbó",
        "region": "Serra do Juramento / Misericórdia (Cavalcanti)",
        "kind": "nascente cartografada",
        "nature": "natural",
    },
    "001827": {
        "label": "Rio Jacaré (Manguinhos)",
        "region": "Serra dos Pretos Forros (alto Lins de Vasconcelos)",
        "kind": "nascente cartografada",
        "nature": "natural",
    },
    "001818": {
        "label": "Rio dos Frangos",
        "region": "Serra dos Pretos Forros (Engenho de Dentro)",
        "kind": "nascente cartografada",
        "nature": "natural",
    },
    "001809": {
        "label": "Rio Méier",
        "region": "Morro da Boca do Mato / Serra dos Pretos Forros",
        "kind": "nascente cartografada",
        "nature": "natural",
    },
    "001791": {
        "label": "Rio Faleiro",
        "region": "Cabeceira urbana Piedade / Abolição–Pilares",
        "kind": "limite cartografado (galeria)",
        "nature": "galeria",
    },
    "001836": {
        "label": "Rio Salgado",
        "region": "Serra dos Pretos Forros / galerias Méier–Cachambi",
        "kind": "limite cartografado (galeria)",
        "nature": "galeria",
    },
    "002502": {
        "label": "Rio Dom Carlos",
        "region": "Baixada de São Cristóvão / Caju (galeria)",
        "kind": "galeria / canalização urbana",
        "nature": "galeria",
    },
    "001764": {
        "label": "Canal Faria–Timbó",
        "region": "Confluência dos rios Faria e Timbó (Inhaúma / Higienópolis)",
        "kind": "confluência formadora",
        "nature": "confluencia",
    },
    "001755": {
        "label": "Canal do Cunha",
        "region": "Galerias de Benfica / Leopoldo Bulhões",
        "kind": "galeria / canalização urbana",
        "nature": "galeria",
    },
    "002574": {
        "label": "Canal de Manguinhos",
        "region": "Planície Benfica / Manguinhos",
        "kind": "canal / galeria urbana",
        "nature": "canal",
    },
    "002592": {
        "label": "Canal de Benfica",
        "region": "Galeria coberta no limite Caju–Benfica",
        "kind": "galeria coberta",
        "nature": "galeria",
    },
    "005544": {
        "label": "Canal do Eixo 300",
        "region": "Drenagem marginal Caju / Linha Amarela–Maré",
        "kind": "canal de drenagem",
        "nature": "canal",
    },
    "005499": {
        "label": "Canal da Vila do João",
        "region": "Planície da Maré · Vila do João",
        "kind": "canal de drenagem",
        "nature": "canal",
    },
    "005517": {
        "label": "Canal do Conjunto Esperança",
        "region": "Drenagem do Conjunto Esperança · Maré",
        "kind": "canal de drenagem",
        "nature": "canal",
    },
    "005589": {
        "label": "Rio (tributário do Timbó · Alemão)",
        "region": "Serra da Misericórdia (Complexo do Alemão)",
        "kind": "nascente cartografada",
        "nature": "natural",
    },
    "005571": {
        "label": "Canal (tributário do Timbó · Alemão)",
        "region": "Vertente da Serra da Misericórdia (Alemão)",
        "kind": "canal / drenagem de encosta",
        "nature": "canal",
    },
    "005706": {
        "label": "Canal (tributário dos Frangos · Água Santa)",
        "region": "Encosta de Água Santa (Serra dos Pretos Forros)",
        "kind": "canal / drenagem de encosta",
        "nature": "canal",
    },
    "005598": {
        "label": "Canal (tributário do Méier · Todos os Santos)",
        "region": "Drenagem urbana de Todos os Santos / Méier",
        "kind": "canal / galeria urbana",
        "nature": "canal",
    },
    "005562": {
        "label": "Canal (tributário do Salgado · Cachambi)",
        "region": "Drenagem urbana do Cachambi",
        "kind": "canal / galeria urbana",
        "nature": "canal",
    },
    "005535": {
        "label": "Canal (tributário do Dom Carlos · Caju)",
        "region": "Planície portuária do Caju",
        "kind": "canal de drenagem",
        "nature": "canal",
    },
}

# Compatibilidade com referências anteriores por nome.
RIVER_NAMES = {
    "RIO FARIA": HEADWATER_CATALOG["001782"]["region"],
    "RIO TIMBO": HEADWATER_CATALOG["001773"]["region"],
    "RIO DOS FRANGOS": HEADWATER_CATALOG["001818"]["region"],
    "RIO JACARE (MANGUINHOS)": HEADWATER_CATALOG["001827"]["region"],
}


def orient_map(collection):
    groups = defaultdict(list)
    for feature in collection["features"]:
        prop, geom = feature["properties"], feature["geometry"]
        paths = geom["coordinates"] if geom["type"] == "MultiLineString" else [geom["coordinates"]]
        prop["flow"] = [0] * len(paths)
        for index, coordinates in enumerate(paths):
            if len(coordinates) > 1:
                groups[prop.get("cod_hidro")].append((prop, index, coordinates))

    by_code = {code: paths[0][0].get("nom_hidro") or "" for code, paths in groups.items()}
    sources = []
    for code, paths in groups.items():
        if not code:
            continue
        endpoints = [point for _, _, path in paths for point in (path[0], path[-1])]
        parent = paths[0][0].get("hidro_foz")
        name = paths[0][0].get("nom_hidro") or ""
        outlet = [point for _, _, path in groups.get(parent, []) for point in path] if parent != code else []
        if name == "CANAL DO CUNHA":
            outlet = [[-43.232821, -22.869131]]
        if not outlet:
            continue
        nearest = [min(dist(end, point) for point in outlet) for end in endpoints]
        mouth = min(range(len(endpoints)), key=nearest.__getitem__)
        if nearest[mouth] > LINK_DISTANCE:
            continue

        neighbors = defaultdict(list)
        for index, endpoint in enumerate(endpoints):
            for other in range(index):
                length = dist(endpoint, endpoints[other])
                if length <= LINK_DISTANCE:
                    neighbors[index].append((other, length))
                    neighbors[other].append((index, length))
        for index, (_, _, path) in enumerate(paths):
            length = sum(dist(a, b) for a, b in zip(path, path[1:]))
            left, right = 2 * index, 2 * index + 1
            neighbors[left].append((right, length))
            neighbors[right].append((left, length))

        distances = {mouth: 0}
        queue = [(0, mouth)]
        while queue:
            length, node = heappop(queue)
            if length != distances[node]:
                continue
            for other, cost in neighbors[node]:
                candidate = length + cost
                if candidate < distances.get(other, float("inf")):
                    distances[other] = candidate
                    heappush(queue, (candidate, other))
        for index, (prop, part, _) in enumerate(paths):
            left, right = distances.get(2 * index), distances.get(2 * index + 1)
            if left is not None and right is not None and abs(left - right) > 0.000005:
                prop["flow"][part] = 1 if left > right else -1
        if len(distances) > 1:
            upstream = max(distances, key=distances.__getitem__)
            meta = HEADWATER_CATALOG.get(code)
            foz_name = by_code.get(parent) or "Baía de Guanabara"
            sources.append({
                "cod_hidro": code,
                "river": name,
                "label": meta["label"] if meta else (name.title() or f"Curso {code}"),
                "region": meta["region"] if meta else f"Limite cartografado (foz em {foz_name})",
                "point": endpoints[upstream],
                "kind": meta["kind"] if meta else "limite cartografado",
                "nature": meta["nature"] if meta else "canal",
                "foz": foz_name,
            })
    collection["headwaters"] = sources
    return collection
