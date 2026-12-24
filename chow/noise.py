# SPDX-License-Identifier: GPL-3.0-or-later
"""Filtro de ruído — descarta aprovações, respostas de multiple-choice e lixo.

As listas de aprovações, os padrões de ruído e o tamanho mínimo vêm do
léxico TOML (``[noise]``); este módulo só aplica.
"""

from __future__ import annotations

from .lexicon import Lexicon


def is_noise(text: str, lex: Lexicon) -> bool:
    norm = " ".join(text.split()).strip().lower().rstrip(".!?")
    if not norm:
        return True
    if norm in lex.noise.approvals:
        return True
    if len(norm) < lex.noise.min_len:
        return True
    for pat in lex.noise.patterns:
        if pat.search(norm):
            return True
    return False
