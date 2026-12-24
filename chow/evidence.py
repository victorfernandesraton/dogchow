# SPDX-License-Identifier: GPL-3.0-or-later
"""Evidências: IDs estáveis por candidata + exportação CSV/TSV filtrável.

O ``id`` curto (8 hex) permite que o agente cite evidências sem colar o
texto inteiro, e permite verificação posterior contra o ``results.json``.
"""

from __future__ import annotations

import csv
import hashlib
from pathlib import Path

COLUMNS = ["id", "date", "repo", "theme", "score", "terms", "text"]
TEXT_LIMIT = 240


def make_id(m: dict) -> str:
    key = (
        f"{m.get('source', '')}|{m.get('session_id', '')}|{m.get('time_ms', '')}"
        f"|{' '.join(m.get('text', '').split())[:200].lower()}"
    )
    return hashlib.sha1(key.encode("utf-8")).hexdigest()[:8]


def clean_text(text: str, limit: int = TEXT_LIMIT) -> str:
    t = " ".join(text.split())
    return t[:limit] + "…" if len(t) > limit else t


def filter_candidates(
    candidates: list[dict],
    theme: str | None = None,
    repo: str | None = None,
    min_score: float = 0.0,
) -> list[dict]:
    out = candidates
    if theme:
        wanted = [t.strip().lower() for t in theme.split(",") if t.strip()]
        out = [
            m
            for m in out
            if m.get("top_theme")
            and any(
                w == m["top_theme"].lower() or w in m["top_theme"].lower()
                for w in wanted
            )
        ]
    if repo:
        wanted = [r.strip() for r in repo.split(",") if r.strip()]
        out = [m for m in out if any(w == m.get("repo", "") for w in wanted)]
    if min_score:
        out = [m for m in out if m.get("complaint_score", 0) >= min_score]
    return out


def rows(candidates: list[dict]) -> list[list[str]]:
    rows = []
    for m in candidates:
        rows.append(
            [
                m.get("id", ""),
                m.get("date", ""),
                m.get("repo", ""),
                m.get("top_theme") or "",
                str(m.get("complaint_score", "")),
                "; ".join(m.get("matched_terms", [])),
                clean_text(m.get("text", "")),
            ]
        )
    return rows


def render(candidates: list[dict], fmt: str = "csv") -> str:
    """Renderiza a tabela de evidências como CSV ou TSV."""
    from io import StringIO

    buf = StringIO()
    delim = "\t" if fmt == "tsv" else ","
    writer = csv.writer(
        buf,
        delimiter=delim,
        lineterminator="\n",
        quoting=csv.QUOTE_MINIMAL if fmt == "csv" else csv.QUOTE_NONE,
        escapechar="\\" if fmt == "tsv" else None,
    )
    writer.writerow(COLUMNS)
    for row in rows(candidates):
        writer.writerow(row)
    return buf.getvalue()


def write_candidates(path: Path, candidates: list[dict], fmt: str = "csv") -> None:
    path.write_text(render(candidates, fmt), encoding="utf-8")
