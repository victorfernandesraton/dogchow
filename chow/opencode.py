# SPDX-License-Identifier: GPL-3.0-or-later
"""Extrator de sessões do OpenCode (SQLite em ~/.local/share/opencode).

Cada registro devolvido é uma **interação**: ``text`` (mensagem do usuário) +
``reply`` (resposta do agente seguinte, truncada) + ``actions`` (resumo das
tool calls — só o que muda o mundo).

Modos de extração:

* **janela** (default): apenas interações com ``time >= cutoff_ms``;
* **incremental** (``only_sessions``): re-extrai SESSÕES INTEIRAS ativas
  desde a última colheita (respostas e ações podem ter crescido), para merge
  por id no corpus existente.

Dedupe por id de mensagem; sessões de subagente (``parent_id``) excluídas.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from pathlib import Path

from .log import operation

DEFAULT_DB = Path.home() / ".local/share/opencode/opencode.db"

REPLY_LIMIT = 600
MAX_ACTIONS = 8

# tools que mudam o mundo (read/grep/glob são apenas leitura — ruído de ação)
_ACTION_TOOLS = {"edit", "write", "shell", "bash", "task", "skill"}

_TPL_PROBE_V2 = """
SELECT DISTINCT s.id
FROM session_v2 s
JOIN session_message m ON m.session_id = s.id
WHERE (s.directory = ? OR s.directory LIKE ?)
  AND m.time_created >= ?
  AND s.parent_id IS NULL
"""

_TPL_PROBE_LEGACY = """
SELECT DISTINCT s.id
FROM session s
JOIN message m ON m.session_id = s.id
WHERE (s.directory = ? OR s.directory LIKE ?)
  AND json_extract(m.data, '$.role') = 'user'
  AND m.time_created >= ?
  AND s.parent_id IS NULL
"""

# templates: {time_clause}/{sess_clause} preenchidos por _query_args()
_TPL_V2_USER = """
SELECT s.id, s.directory, COALESCE(s.title, s.slug), m.id,
       m.time_created, m.data
FROM session_v2 s
JOIN session_message m ON m.session_id = s.id
WHERE (s.directory = ? OR s.directory LIKE ?)
{time_clause}{sess_clause}
  AND m.type = 'user'
  AND s.parent_id IS NULL
ORDER BY m.time_created
"""

_TPL_V2_ASSISTANT = """
SELECT s.id, p.time_created, p.data
FROM session_v2 s
JOIN session_message m ON m.session_id = s.id
JOIN session_part p    ON p.message_id = m.id
WHERE (s.directory = ? OR s.directory LIKE ?)
{time_clause}{sess_clause}
  AND m.type = 'assistant'
  AND p.type = 'text'
  AND s.parent_id IS NULL
ORDER BY p.time_created
"""

_TPL_V2_TOOLS = """
SELECT s.id, p.time_created, p.data
FROM session_v2 s
JOIN session_message m ON m.session_id = s.id
JOIN session_part p    ON p.message_id = m.id
WHERE (s.directory = ? OR s.directory LIKE ?)
{time_clause}{sess_clause}
  AND m.type = 'assistant'
  AND p.type = 'tool'
  AND s.parent_id IS NULL
ORDER BY p.time_created
"""

_TPL_LEGACY_USER = """
SELECT s.id, s.directory, s.title, m.id,
       m.time_created, p.data
FROM session s
JOIN message m ON m.session_id = s.id
JOIN part p    ON p.message_id = m.id
WHERE (s.directory = ? OR s.directory LIKE ?)
{time_clause}{sess_clause}
  AND json_extract(m.data, '$.role') = 'user'
  AND json_extract(p.data, '$.type') = 'text'
  AND s.parent_id IS NULL
ORDER BY m.time_created
"""

_TPL_LEGACY_ASSISTANT = """
SELECT s.id, m.time_created, p.data
FROM session s
JOIN message m ON m.session_id = s.id
JOIN part p    ON p.message_id = m.id
WHERE (s.directory = ? OR s.directory LIKE ?)
{time_clause}{sess_clause}
  AND json_extract(m.data, '$.role') = 'assistant'
  AND json_extract(p.data, '$.type') = 'text'
  AND s.parent_id IS NULL
ORDER BY m.time_created
"""

_TPL_LEGACY_TOOLS = """
SELECT s.id, m.time_created, p.data
FROM session s
JOIN message m ON m.session_id = s.id
JOIN part p    ON p.message_id = m.id
WHERE (s.directory = ? OR s.directory LIKE ?)
{time_clause}{sess_clause}
  AND json_extract(m.data, '$.role') = 'assistant'
  AND json_extract(p.data, '$.type') = 'tool'
  AND s.parent_id IS NULL
ORDER BY m.time_created
"""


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


def _shorten_reply(text: str, limit: int = REPLY_LIMIT) -> str:
    """Head + tail: o começo e o fim importam no julgamento."""
    t = " ".join(text.split())
    if len(t) <= limit:
        return t
    head, tail = limit * 2 // 3, limit // 3
    return t[:head] + " … " + t[-tail:]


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


class _Scope:
    """Filtros de janela/sessão para os templates de query."""

    def __init__(
        self,
        root: str,
        cutoff_ms: int,
        session_ids: set[str] | None = None,
        ignore_cutoff: bool = False,
    ) -> None:
        self.root = root
        self.cutoff_ms = cutoff_ms
        self.session_ids = session_ids
        self.ignore_cutoff = ignore_cutoff

    def clauses_and_params(self) -> tuple[str, tuple]:
        time_clause = "" if self.ignore_cutoff else " AND m.time_created >= ?"
        if self.ignore_cutoff:
            time_params: tuple = ()
        elif self.session_ids:
            # dentro das sessões ativas não há corte de tempo
            time_params = ()
        else:
            time_params = (self.cutoff_ms,)
        if self.session_ids:
            placeholders = ",".join("?" for _ in self.session_ids)
            sess_clause = f" AND s.id IN ({placeholders})"
            sess_params = tuple(self.session_ids)
        else:
            sess_clause = ""
            sess_params = ()
        return time_clause + sess_clause, (*time_params, *sess_params)


def _active_session_ids(conn: sqlite3.Connection, sc: _Scope) -> set[str]:
    """Sessões do escopo com QUALQUER atividade >= cutoff (para incremental)."""
    ids: set[str] = set()
    params = (sc.root, sc.root + "/%", sc.cutoff_ms)
    conn.execute("BEGIN")  # snapshot contra a sessão viva
    for (sid,) in conn.execute(_TPL_PROBE_V2, params).fetchall():
        ids.add(sid)
    for (sid,) in conn.execute(_TPL_PROBE_LEGACY, params).fetchall():
        ids.add(sid)
    conn.rollback()
    return ids


class _Loader:
    """Executa os templates e agrega usuários, respostas e ações."""

    def __init__(self, conn: sqlite3.Connection, sc: _Scope) -> None:
        self.conn = conn
        self.sc = sc
        self.base_dir = sc.root.rstrip("/") + "/"
        self.merged: dict[str, dict] = {}
        self.asst: dict[str, list] = {}
        self.tools: dict[str, list] = {}

    def users_v2(self) -> None:
        sql = _TPL_V2_USER.format(**self._parts())
        for sid, directory, title, mid, mts, data in self.conn.execute(
            sql,
            self._params(),
        ):
            text = _user_text(data)
            if text.strip() and mid not in self.merged:
                self.merged[mid] = _interaction(
                    sid,
                    directory,
                    title,
                    mts,
                    text,
                )

    def users_legacy(self) -> None:
        sql = _TPL_LEGACY_USER.format(**self._parts())
        for sid, directory, title, mid, mts, data in self.conn.execute(
            sql,
            self._params(),
        ):
            text = _user_text(data)
            if not text.strip() or mid in self.merged:
                continue  # o texto já veio da v2 (a legada duplica o conteúdo)
            self.merged[mid] = _interaction(sid, directory, title, mts, text)

    def assistant_texts(self) -> None:
        with operation(
            "load agent replies",
            detail_end=lambda: (
                f"{sum(len(v) for v in self.asst.values())} texts"
            ),
        ):
            for tpl in (_TPL_V2_ASSISTANT, _TPL_LEGACY_ASSISTANT):
                sql = tpl.format(**self._parts())
                rows = self.conn.execute(sql, self._params()).fetchall()
                for sid, ts, data in rows:
                    t = _user_text(data)  # {"type":"text","text":…}
                    if t.strip():
                        self.asst.setdefault(sid, []).append((ts, t))

    def tool_actions(self) -> None:
        with operation(
            "load agent actions (tool parts)",
            detail_end=lambda: (
                f"{sum(len(v) for v in self.tools.values())} actions"
            ),
        ):
            for tpl in (_TPL_V2_TOOLS, _TPL_LEGACY_TOOLS):
                sql = tpl.format(**self._parts())
                rows = self.conn.execute(sql, self._params()).fetchall()
                for sid, ts, data in rows:
                    a = _action_from_tool(data, self.base_dir)
                    if a:
                        self.tools.setdefault(sid, []).append((ts, a))

    def _parts(self) -> dict[str, str]:
        clause, _params = self.sc.clauses_and_params()
        # separa cláusula de sessão (sem params de tempo dentro dela)
        time_clause = (
            " AND m.time_created >= ?"
            if "m.time_created >= ?" in clause and not self.sc.session_ids
            else ""
        )
        sess_clause = ""
        if self.sc.session_ids:
            placeholders = ",".join("?" for _ in self.sc.session_ids)
            sess_clause = f" AND s.id IN ({placeholders})"
        elif not self.sc.ignore_cutoff:
            pass
        return {"time_clause": time_clause, "sess_clause": sess_clause}

    def _params(self) -> tuple:
        params: list = [self.sc.root, self.sc.root + "/%"]
        if not self.sc.session_ids and not self.sc.ignore_cutoff:
            params.append(self.sc.cutoff_ms)
        if self.sc.session_ids:
            params.extend(sorted(self.sc.session_ids))
        return tuple(params)

    def pair_sessions(self) -> None:
        with operation(
            "pair interactions (user + reply + actions)",
            detail_end=lambda: f"{len(self.merged)} paired",
        ):
            self._pair_all()

    def _pair_all(self) -> None:
        by_user_session: dict[str, list[dict]] = {}
        for rec in self.merged.values():
            by_user_session.setdefault(rec["session_id"], []).append(rec)
        for session_id, recs in by_user_session.items():
            recs.sort(key=lambda r: r["time_ms"])
            asst = sorted(self.asst.get(session_id, []))
            tools = sorted(self.tools.get(session_id, []))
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
    only_sessions: set[str] | None = None,
) -> Iterator[dict]:
    """Gera interações de sessões sob ``root``.

    * janela: ``cutoff_ms`` filtra no SQL (o gargalo era ler tudo);
    * ``only_sessions``: re-extrai essas sessões SEM corte de tempo
      (colheita incremental — sessões crescem), para merge por id.
    """
    db_path = db_path or DEFAULT_DB
    if not db_path.is_file():
        return
    ignore_cutoff = only_sessions is not None
    sc = _Scope(
        root=root,
        cutoff_ms=cutoff_ms,
        session_ids=only_sessions,
        ignore_cutoff=ignore_cutoff,
    )
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        # snapshot: a sessão viva do OpenCode é escrita em tempo real —
        # sem transação, o cursor persegue as linhas novas (loop infinito)
        conn.execute("BEGIN")
        loader = _Loader(conn, sc)
        loader.users_v2()
        loader.users_legacy()
        loader.assistant_texts()
        loader.tool_actions()
        loader.pair_sessions()

        for rec in sorted(
            loader.merged.values(),
            key=lambda r: (r["time_ms"], r["session_id"]),
        ):
            if rec["time_ms"] >= cutoff_ms:
                yield rec
    finally:
        conn.rollback()  # encerra o snapshot
        conn.close()
