# SPDX-License-Identifier: GPL-3.0-or-later
"""Extrator de sessões do OpenCode (SQLite em ~/.local/share/opencode).

O DB tem dois esquemas, e o mesmo ``id`` de mensagem aparece nos dois:

* **v2** (histórico completo, dez/2025 → hoje): ``session_v2`` +
  ``session_message`` (type = "user", texto direto no JSON) — fonte principal;
* **legado** (até out/2026): ``session`` + ``message`` + ``part``
  (role no JSON de message, texto em parts type = "text") — fallback.

Dedupe por id de mensagem; sessões com ``parent_id`` (subagentes, cujas
mensagens "user" são prompts do agente principal) são excluídas.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Iterator

QUERY_V2 = """
SELECT s.id, s.directory, COALESCE(s.title, s.slug), m.id,
       m.time_created, m.data
FROM session_v2 s
JOIN session_message m ON m.session_id = s.id
WHERE (s.directory = ? OR s.directory LIKE ?)
  AND m.type = 'user'
  AND s.parent_id IS NULL
ORDER BY m.time_created
"""

QUERY_LEGACY = """
SELECT s.id, s.directory, s.title, m.id,
       m.time_created, p.data
FROM session s
JOIN message m ON m.session_id = s.id
JOIN part p    ON p.message_id = m.id
WHERE (s.directory = ? OR s.directory LIKE ?)
  AND json_extract(m.data, '$.role') = 'user'
  AND json_extract(p.data, '$.type') = 'text'
  AND s.parent_id IS NULL
ORDER BY m.time_created
"""

DEFAULT_DB = Path.home() / ".local/share/opencode/opencode.db"


def _v2_text(data: str) -> str:
    try:
        obj = json.loads(data)
    except json.JSONDecodeError:
        return ""
    text = obj.get("text")
    return text if isinstance(text, str) else ""


def _legacy_text(data: str) -> str:
    try:
        obj = json.loads(data)
    except json.JSONDecodeError:
        return ""
    text = obj.get("text")
    return text if isinstance(text, str) else ""


def extract_opencode(
    root: str,
    cutoff_ms: int,
    db_path: Path | None = None,
) -> Iterator[dict]:
    """Gera mensagens do usuário de sessões sob ``root`` com ``time >= cutoff_ms``."""
    db_path = db_path or DEFAULT_DB
    if not db_path.is_file():
        return
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        # coleta v2 (principal) e legado (fallback), dedupe por id de mensagem
        merged: dict[str, dict] = {}

        for sid, directory, title, mid, mts, data in conn.execute(
            QUERY_V2, (root, root + "/%")
        ):
            text = _v2_text(data)
            if not text.strip():
                continue
            if mid in merged:
                continue
            merged[mid] = {
                "source": "opencode",
                "session_id": sid,
                "session_title": title or "",
                "directory": directory,
                "time_ms": mts,
                "text": text,
            }

        for sid, directory, title, mid, mts, data in conn.execute(
            QUERY_LEGACY, (root, root + "/%")
        ):
            text = _legacy_text(data)
            if not text.strip():
                continue
            if mid in merged:
                # o texto já veio da v2 (a legada duplica o conteúdo completo)
                continue
            merged[mid] = {
                "source": "opencode",
                "session_id": sid,
                "session_title": title or "",
                "directory": directory,
                "time_ms": mts,
                "text": text,
            }

        for rec in sorted(merged.values(), key=lambda r: (r["time_ms"], r["session_id"])):
            if rec["time_ms"] >= cutoff_ms:
                yield rec
    finally:
        conn.close()
