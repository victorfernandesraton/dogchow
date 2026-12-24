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
from collections.abc import Iterator
from pathlib import Path

QUERY_V2_USER = """
SELECT s.id, s.directory, COALESCE(s.title, s.slug), m.id,
       m.time_created, m.data
FROM session_v2 s
JOIN session_message m ON m.session_id = s.id
WHERE (s.directory = ? OR s.directory LIKE ?)
  AND m.type = 'user'
  AND m.time_created >= ?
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
  AND p.time_created >= ?
  AND s.parent_id IS NULL
ORDER BY p.time_created
"""

QUERY_V2_TOOLS = """
SELECT s.id, p.time_created, p.data
FROM session_v2 s
JOIN session_message m ON m.session_id = s.id
JOIN session_part p    ON p.message_id = m.id
WHERE (s.directory = ? OR s.directory LIKE ?)
  AND m.type = 'assistant'
  AND p.type = 'tool'
  AND p.time_created >= ?
  AND s.parent_id IS NULL
ORDER BY p.time_created
"""

QUERY_LEGACY_TOOLS = """
SELECT s.id, m.time_created, p.data
FROM session s
JOIN message m ON m.session_id = s.id
JOIN part p    ON p.message_id = m.id
WHERE (s.directory = ? OR s.directory LIKE ?)
  AND json_extract(m.data, '$.role') = 'assistant'
  AND json_extract(p.data, '$.type') = 'tool'
  AND m.time_created >= ?
  AND s.parent_id IS NULL
ORDER BY m.time_created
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
  AND m.time_created >= ?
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
  AND m.time_created >= ?
  AND s.parent_id IS NULL
ORDER BY m.time_created
"""

DEFAULT_DB = Path.home() / ".local/share/opencode/opencode.db"

REPLY_LIMIT = 600
MAX_ACTIONS = 8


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


# tools que mudam o mundo (read/grep/glob são apenas leitura — ruído de ação)
_ACTION_TOOLS = {"edit", "write", "shell", "bash", "task", "skill"}


def _interaction(
    sid: str,
    directory: str,
    title: str,
    mts: int,
    text: str,
) -> dict:
    return {
        "source": "opencode",
        "session_id": sid,
        "session_title": title or "",
        "directory": directory,
        "time_ms": mts,
        "text": text,
        "reply": "",
        "actions": [],
    }


def _action_from_tool(data: str, base_dir: str) -> str | None:
    """Resume uma tool call em 'ação: alvo' (só o que muda o mundo)."""
    base_dir = base_dir.rstrip("/") + "/"
    try:
        obj = json.loads(data)
    except json.JSONDecodeError:
        return None
    name = str(obj.get("name", "")).lower()
    state = obj.get("state") or {}
    inp = state.get("input") or {}
    path = inp.get("path") or inp.get("file_path") or ""
    if name in ("edit", "write") and path:
        rel = path.replace(base_dir, "") if path.startswith(base_dir) else path
        verb = "edit" if name == "edit" else "create"
        return f"{verb}: {rel}"
    if name in ("shell", "bash"):
        cmd = " ".join(str(inp.get("command", "")).split())[:80]
        return f"bash: {cmd}" if cmd else None
    if name in _ACTION_TOOLS:
        desc = _truncate(
            " ".join(
                str(inp.get("description", inp.get("prompt", ""))).split(),
            ),
            60,
        )
        return f"{name}: {desc}"
    return None


def _shorten_reply(text: str, limit: int = REPLY_LIMIT) -> str:
    """Head + tail: o começo e o fim importam no julgamento."""
    t = " ".join(text.split())
    if len(t) <= limit:
        return t
    head, tail = limit * 2 // 3, limit // 3
    return t[:head] + " … " + t[-tail:]


def _load_users_v2(
    conn: sqlite3.Connection,
    root: str,
    cutoff_ms: int,
) -> dict[str, dict]:
    merged: dict[str, dict] = {}
    for sid, directory, title, mid, mts, data in conn.execute(
        QUERY_V2_USER,
        (root, root + "/%", cutoff_ms),
    ):
        text = _user_text(data)
        if text.strip() and mid not in merged:
            merged[mid] = _interaction(sid, directory, title, mts, text)
    return merged


def _load_users_legacy(
    conn: sqlite3.Connection,
    root: str,
    merged: dict[str, dict],
    cutoff_ms: int,
) -> None:
    for sid, directory, title, mid, mts, data in conn.execute(
        QUERY_LEGACY_USER,
        (root, root + "/%", cutoff_ms),
    ):
        text = _user_text(data)
        if not text.strip() or mid in merged:
            continue  # o texto já veio da v2 (a legada duplica o conteúdo)
        merged[mid] = _interaction(sid, directory, title, mts, text)


def _load_assistant_texts(
    conn: sqlite3.Connection,
    root: str,
    cutoff_ms: int,
) -> dict[str, list]:
    asst: dict[str, list] = {}
    for sid, ts, data in conn.execute(
        QUERY_V2_ASSISTANT,
        (root, root + "/%", cutoff_ms),
    ):
        t = _user_text(data)  # mesmo formato {"type":"text","text":...}
        if t.strip():
            asst.setdefault(sid, []).append((ts, t))
    for sid, ts, data in conn.execute(
        QUERY_LEGACY_ASSISTANT,
        (root, root + "/%", cutoff_ms),
    ):
        t = _user_text(data)
        if t.strip():
            asst.setdefault(sid, []).append((ts, t))
    return asst


def _load_actions(
    conn: sqlite3.Connection,
    root: str,
    base_dir: str,
    cutoff_ms: int,
) -> dict[str, list]:
    tools: dict[str, list] = {}
    for sid, ts, data in conn.execute(
        QUERY_V2_TOOLS,
        (root, root + "/%", cutoff_ms),
    ):
        a = _action_from_tool(data, base_dir)
        if a:
            tools.setdefault(sid, []).append((ts, a))
    for sid, ts, data in conn.execute(
        QUERY_LEGACY_TOOLS,
        (root, root + "/%", cutoff_ms),
    ):
        a = _action_from_tool(data, base_dir)
        if a:
            tools.setdefault(sid, []).append((ts, a))
    return tools


def _pair_session(
    recs: list[dict],
    asst: list[tuple[int, str]],
    tools: list[tuple[int, str]],
) -> None:
    """Emparelha reply + ações de cada interação, na janela entre users."""
    recs.sort(key=lambda r: r["time_ms"])
    asst = sorted(asst)
    tools = sorted(tools)
    ai = ti = 0
    for k, rec in enumerate(recs):
        while ai < len(asst) and asst[ai][0] <= rec["time_ms"]:
            ai += 1
        while ti < len(tools) and tools[ti][0] <= rec["time_ms"]:
            ti += 1
        chunk: list[str] = []
        acts: list[str] = []
        next_ms = recs[k + 1]["time_ms"] if k + 1 < len(recs) else None
        while ai < len(asst):
            ts, t = asst[ai]
            if next_ms is not None and ts >= next_ms:
                break
            chunk.append(t)
            ai += 1
        while ti < len(tools):
            ts, a = tools[ti]
            if next_ms is not None and ts >= next_ms:
                break
            if a not in acts and len(acts) < MAX_ACTIONS:
                acts.append(a)
            ti += 1
        if chunk:
            rec["reply"] = _shorten_reply(" ".join(chunk))
        rec["actions"] = acts


def extract_opencode(
    root: str,
    cutoff_ms: int,
    db_path: Path | None = None,
) -> Iterator[dict]:
    """Gera interações (user + reply + actions) de sessões sob ``root``."""
    db_path = db_path or DEFAULT_DB
    if not db_path.is_file():
        return
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        merged = _load_users_v2(conn, root, cutoff_ms)
        _load_users_legacy(conn, root, merged, cutoff_ms)
        asst = _load_assistant_texts(conn, root, cutoff_ms)
        base_dir = root.rstrip("/") + "/"
        tools = _load_actions(conn, root, base_dir, cutoff_ms)

        by_user_session: dict[str, list[dict]] = {}
        for rec in merged.values():
            by_user_session.setdefault(rec["session_id"], []).append(rec)
        for session_id, recs in by_user_session.items():
            _pair_session(
                recs,
                asst.get(session_id, []),
                tools.get(session_id, []),
            )

        for rec in sorted(
            merged.values(),
            key=lambda r: (r["time_ms"], r["session_id"]),
        ):
            if rec["time_ms"] >= cutoff_ms:
                yield rec
    finally:
        conn.close()
