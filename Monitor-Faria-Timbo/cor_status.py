"""Estágio operacional da cidade do Rio de Janeiro (COR Rio)."""
import json
import re
from urllib.request import Request, urlopen

COR_STAGE_URL = "https://appcor.cor-rio.work/estagio_cidade"
COR_INFO_URL = "https://cor.rio/estagios-operacionais-da-cidade/"


def parse_cor_stage(raw_text):
    """Interpreta o JSON oficial do estágio operacional do COR."""
    data = json.loads(raw_text)
    if not isinstance(data, dict) or "id" not in data or "estagio" not in data:
        raise ValueError("Formato inesperado no endpoint de estágio do COR")
    # O feed usa id como índice: Estágio 2 chega com id 1 (conferido ao vivo
    # em 19/12/2026). O número do estágio vem do texto oficial; tratar o id
    # como estágio rebaixava todo aviso em um nível e gerava falsa calma.
    match = re.search(r"(\d+)", str(data["estagio"]))
    stage_id = int(match.group(1)) if match else int(data["id"]) + 1
    if not 1 <= stage_id <= 5:
        raise ValueError(f"Estágio operacional fora da escala 1–5: {stage_id}")
    return {
        "source": "Centro de Operações Rio (COR)",
        "url": COR_INFO_URL,
        "feed_url": COR_STAGE_URL,
        "id": stage_id,
        "feed_id": data["id"],
        "stage": data["estagio"],
        "color": data.get("cor"),
        "since": data.get("inicio"),
        "message": (data.get("mensagem") or "").strip(),
        "message2": (data.get("mensagem2") or "").strip(),
        "error": None,
    }


def fetch_cor_stage():
    """Consulta o estágio operacional vigente do COR Rio."""
    try:
        req = Request(COR_STAGE_URL, headers={"User-Agent": "MonitorFariaTimbo/2.0"})
        with urlopen(req, timeout=10) as resp:
            return parse_cor_stage(resp.read().decode("utf-8", "replace"))
    except (OSError, ValueError, KeyError, TypeError):
        return {
            "source": "Centro de Operações Rio (COR)",
            "url": COR_INFO_URL,
            "feed_url": COR_STAGE_URL,
            "id": None,
            "stage": None,
            "color": None,
            "since": None,
            "message": "",
            "message2": "",
            "error": "Estágio operacional do COR indisponível",
        }
