"""Curadoria: marca ruído, escreve/lê interactions.json, seleciona curado.

A curadoria não apaga nada: interações ruidosas entram no JSON marcadas
(``noisy: true``) e ficam de fora apenas do dossiê — o julgamento orgânico
pode consultá-las sob demanda.
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from .lexicon import Lexicon
from .noise import is_noise
from .scope import Scope


def mark_noise(interactions: list[dict], lex: Lexicon) -> int:
    """Marca ``noisy`` (não descarta). Retorna quantas marcadas."""
    n = 0
    for m in interactions:
        m["noisy"] = is_noise(m.get("text", ""), lex)
        n += int(m["noisy"])
    return n


def write_interactions(
    path: Path,
    interactions: list[dict],
    scope: Scope,
    cutoff_desc: str = "",
) -> None:
    payload = {
        "schema": 2,
        "generated": datetime.now().astimezone().strftime("%Y-%m-%d %H:%M"),
        "window": cutoff_desc,
        "root": str(scope.root),
        "counts": {
            "total": len(interactions),
            "noisy": sum(1 for m in interactions if m.get("noisy")),
        },
        "interactions": [
            {
                "id": m.get("id", ""),
                "source": m.get("source", ""),
                "session_id": m.get("session_id", ""),
                "session_title": m.get("session_title", ""),
                "repo": m.get("repo", ""),
                "directory": m.get("directory", ""),
                "date": datetime.fromtimestamp(m["time_ms"] / 1000)
                .astimezone()
                .strftime("%Y-%m-%d"),
                "time_ms": m["time_ms"],
                "text": m.get("text", ""),
                "reply": m.get("reply", ""),
                "actions": m.get("actions", []),
                "noisy": bool(m.get("noisy")),
            }
            for m in interactions
        ],
    }
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def load_interactions(path: Path) -> tuple[list[dict], dict]:
    data = json.loads(path.read_text(encoding="utf-8"))
    return data.get("interactions", []), {
        k: v for k, v in data.items() if k != "interactions"
    }


def curated(interactions: list[dict]) -> list[dict]:
    """Só as não-ruidosas (o material do dossiê)."""
    return [m for m in interactions if not m.get("noisy")]
