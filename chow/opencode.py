"""Extrator de sessões do OpenCode (SQLite em ~/.local/share/opencode).

As mensagens do usuário e as respostas do agente (o par de interação) ficam
nas tabelas ``session`` (metadados), ``message`` (role em JSON) e ``part``
(texto em JSON, type = "text"), e nos esquemas v2 ``session_v2`` +
``session_message`` (texto direto no JSON de user; assistant em
``session_part``).

Cada registro devolvido é uma interação: ``text`` (mensagem do usuário) e
``reply`` (resposta do agente seguinte, truncada) — a análise orgânica precisa
do par, não da fala solta.

Dedupe por id de mensagem; sessões com ``parent_id`` (subagentes) excluídas.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Iterator

QUERY_V2_USER = """
SELECT s.id, s.directory, COALESCE(s.title, s.slug), m.id,
       m.time_created, m.data
FROM session_v2 s
JOIN session_message m ON m.session_id = s.id
WHERE (s.directory = ? OR s.directory LIKE ?)
  AND m.type = 'user'
  AND s.parent_id IS NULL
ORDER BY m.time_created
"""

QUERY_V2_ASSISTANT = """
SELECT s.id, p.time_created, p.data
FROM session_v2 s
JOIN session_message m ON m.session_id = s.id
JOIN session_part p    ON p.message_id = m.id
WHERE (s.directory = ? OR s.directory LIKE ?)
  AND m.type = 'assistant'
  AND p.type = 'text'
  AND s.parent_id IS NULL
ORDER BY p.time_created
"""

QUERY_LEGACY_USER = """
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

QUERY_LEGACY_ASSISTANT = """
SELECT s.id, m.time_created, p.data
FROM session s
JOIN message m ON m.session_id = s.id
JOIN part p    ON p.message_id = m.id
WHERE (s.directory = ? OR s.directory LIKE ?)
  AND json_extract(m.data, '$.role') = 'assistant'
  AND json_extract(p.data, '$.type') = 'text'
  AND s.parent_id IS NULL
ORDER BY m.time_created
"""

DEFAULT_DB = Path.home() / ".local/share/opencode/opencode.db"

REPLY_LIMIT = 600


def _user_text(data: str) -> str:
    try:
        obj = json.loads(data)
    except json.JSONDecodeError:
        return ""
    text = obj.get("text")
    return text if isinstance(text, str) else ""


def _truncate(text: str, limit: int = REPLY_LIMIT) -> str:
    t = " ".join(text.split())
    return t[:limit] + "…" if len(t) > limit else t


def extract_opencode(
    root: str,
    cutoff_ms: int,
    db_path: Path | None = None,
) -> Iterator[dict]:
    """Gera interações (user + reply) de sessões sob ``root`` após ``cutoff_ms``."""
    db_path = db_path or DEFAULT_DB
    if not db_path.is_file():
        return
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        merged: dict[str, dict] = {}

        # --- mensagens do usuário (v2 principal, legado fallback) ---
        for sid, directory, title, mid, mts, data in conn.execute(
            QUERY_V2_USER, (root, root + "/%")
        ):
            text = _user_text(data)
            if text.strip() and mid not in merged:
                merged[mid] = {
                    "source": "opencode",
                    "session_id": sid,
                    "session_title": title or "",
                    "directory": directory,
                    "time_ms": mts,
                    "text": text,
                    "reply": "",
                }

        for sid, directory, title, mid, mts, data in conn.execute(
            QUERY_LEGACY_USER, (root, root + "/%")
        ):
            text = _user_text(data)
            if not text.strip():
                continue
            if mid in merged:
                continue  # o texto já veio da v2 (a legada duplica o conteúdo)
            merged[mid] = {
                "source": "opencode",
                "session_id": sid,
                "session_title": title or "",
                "directory": directory,
                "time_ms": mts,
                "text": text,
                "reply": "",
            }

        # --- respostas do assistente: por sessão, emparelhadas por ordem ---
        asst_by_session: dict[str, list[tuple[int, str]]] = {}
        for sid, ts, data in conn.execute(
            QUERY_V2_ASSISTANT, (root, root + "/%")
        ):
            t = _user_text(data)  # mesmo formato {"type":"text","text":...}
            if t.strip():
                asst_by_session.setdefault(sid, []).append((ts, t))
        for sid, ts, data in conn.execute(
            QUERY_LEGACY_ASSISTANT, (root, root + "/%")
        ):
            t = _user_text(data)
            if t.strip():
                asst_by_session.setdefault(sid, []).append((ts, t))

        by_user_session: dict[str, list[dict]] = {}
        for rec in merged.values():
            by_user_session.setdefault(rec["session_id"], []).append(rec)
        for session_id, recs in by_user_session.items():
            recs.sort(key=lambda r: r["time_ms"])
            asst = sorted(asst_by_session.get(session_id, []))
            ai = 0
            for k, rec in enumerate(recs):
                # avança os textos do agente em tempo <= desta mensagem
                while ai < len(asst) and asst[ai][0] <= rec["time_ms"]:
                    ai += 1
                chunk: list[str] = []
                next_ms = recs[k + 1]["time_ms"] if k + 1 < len(recs) else None
                while ai < len(asst):
                    ts, t = asst[ai]
                    if next_ms is not None and ts >= next_ms:
                        break
                    chunk.append(t)
                    ai += 1
                if chunk:
                    rec["reply"] = _truncate(" ".join(chunk))

        for rec in sorted(merged.values(), key=lambda r: (r["time_ms"], r["session_id"])):
            if rec["time_ms"] >= cutoff_ms:
                yield rec
    finally:
        conn.close()
