"""Filtro de ruído: descarta aprovações, respostas de multiple-choice e lixo."""

from __future__ import annotations

import re

# aprovações/confirmações que não carregam feedback
_APPROVALS = {
    "sim", "s", "ok", "ok ok", "okok", "blz", "beleza", "ta bom", "tá bom",
    "tá", "tranquilo", "certo", "correto", "perfeito", "isso", "isso mesmo",
    "pode", "pode sim", "manda", "manda ver", "vai", "vai sim", "continua",
    "continue", "prossegue", "prossiga", "segue", "seguir", "next", "go",
    "yes", "yep", "y", "yeah", "yup", "no", "nope", "n", "nao", "não",
    "confirmado", "confirmo", "concordo", "fechado", "combinado", "aprovado",
    "aprove", "approve", "lgtm", "ship", "faz", "faz isso", "do it", "run",
    "roda", "executa", "executar", "ver", "testa", "testar", "nada",
    "nada mais", "so isso", "só isso", "pronto", "ready", "done", "fechou",
    "show", "top", "boa", "otimo", "ótimo", "legal", " massa", "👌", "👍",
}

# respostas do harness (multiple-choice, opções, warmups)
_NOISE_PATTERNS = [
    re.compile(r"\(Recomendado\)"),
    re.compile(r"type your own answer", re.IGNORECASE),
    re.compile(r"^\s*\d{1,2}\s*$"),
    re.compile(r"^\s*option\s*\d+\s*$", re.IGNORECASE),
    re.compile(r"^\s*[\[\(]?\d[\]\)]?(\s*[.:)-]\s*)?$"),
    re.compile(r"^\s*https?://\S+\s*$"),
    re.compile(r"^\s*/[\w.\-]+(\s+[\w.\-]+)*\s*$"),  # caminho de arquivo solto
    re.compile(r"^\s*@?\w{1,20}\s*$"),  # menção/apelido solto
]


def is_noise(text: str, min_len: int = 15) -> bool:
    norm = " ".join(text.split()).strip().lower().rstrip(".!?")
    if not norm:
        return True
    if norm in _APPROVALS:
        return True
    if len(norm) < min_len:
        return True
    for pat in _NOISE_PATTERNS:
        if pat.search(norm):
            return True
    return False
