# SPDX-License-Identifier: GPL-3.0-or-later
"""Fixtures sintéticas para os testes do chow (sem rede, sem deps)."""

from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path

SCHEMA = """
CREATE TABLE session_v2 (
  id TEXT PRIMARY KEY, project_id TEXT NOT NULL, parent_id TEXT,
  slug TEXT NOT NULL, directory TEXT NOT NULL, path TEXT, title TEXT,
  version TEXT NOT NULL DEFAULT 'x', cost REAL DEFAULT 0, metadata TEXT,
  revert TEXT, permission TEXT, agent TEXT, model TEXT,
  time_created INTEGER NOT NULL, time_updated INTEGER NOT NULL,
  time_compacting INTEGER, time_archived INTEGER, time_suspended INTEGER,
  resume_attempts INTEGER DEFAULT 0, time_idle INTEGER, time_viewed INTEGER,
  idle_outcome TEXT, time_busy INTEGER, doorbell INTEGER DEFAULT 0
);
CREATE TABLE session_message (
  id TEXT PRIMARY KEY, session_id TEXT NOT NULL, type TEXT NOT NULL,
  seq INTEGER NOT NULL, time_created INTEGER NOT NULL,
  time_updated INTEGER NOT NULL, data TEXT NOT NULL
);
CREATE TABLE session_part (
  message_id TEXT NOT NULL, session_id TEXT NOT NULL, ordinal INTEGER NOT NULL,
  type TEXT NOT NULL, call_id TEXT, time_created INTEGER NOT NULL,
  time_updated INTEGER NOT NULL, data TEXT NOT NULL,
  PRIMARY KEY (message_id, ordinal)
);
CREATE TABLE session (
  id TEXT PRIMARY KEY, project_id TEXT NOT NULL, parent_id TEXT,
  slug TEXT NOT NULL, directory TEXT NOT NULL, title TEXT NOT NULL,
  version TEXT NOT NULL DEFAULT 'x', time_created INTEGER NOT NULL,
  time_updated INTEGER NOT NULL
);
CREATE TABLE message (
  id TEXT PRIMARY KEY, session_id TEXT NOT NULL, time_created INTEGER NOT NULL,
  time_updated INTEGER NOT NULL, data TEXT NOT NULL
);
CREATE TABLE part (
  id TEXT PRIMARY KEY, message_id TEXT NOT NULL, session_id TEXT NOT NULL,
  time_created INTEGER NOT NULL, time_updated INTEGER NOT NULL,
  data TEXT NOT NULL
);
"""


def make_opencode_db(
    path: Path,
    directory: str = "/tmp/proj",
    base_ts: int | None = None,
) -> Path:
    """SQLite sintético: uma sessão principal com 2 interações
    (reply + actions), uma sessão de subagente (a excluir) e uma duplicata
    legada (a deduplicar). Timestamps relativos a ``base_ts`` (epoch real
    por padrão — alinhado com o watermark wall-clock da colheita)."""
    base_ts = base_ts if base_ts is not None else int(time.time() * 1000)
    conn = sqlite3.connect(path)
    conn.executescript(SCHEMA)

    # sessão principal
    conn.execute(
        "INSERT INTO session_v2 (id, project_id, parent_id, slug, "
        "directory, title, time_created, time_updated) "
        "VALUES ('ses_A', 'p', NULL, 'sess-a', ?, "
        "'Ajustar testes do app', ?, ?)",
        (directory, base_ts, base_ts),
    )
    msgs = [
        # user 1: reclamação real
        (
            "m_u1",
            "ses_A",
            "user",
            1,
            base_ts + 1000,
            {
                "text": "nao cara vamos la de novo, nada de mock, "
                "teste levantando o app",
            },
        ),
        # assistant 1: reply + tools + texto em parts do MESMO message_id
        ("m_a1", "ses_A", "assistant", 2, base_ts + 1500, {}),
        # user 2: curta, ruidosa ("ok")
        ("m_u2", "ses_A", "user", 3, base_ts + 2000, {"text": "ok"}),
        # assistant 2: reply + shell tool
        ("m_a2", "ses_A", "assistant", 4, base_ts + 2500, {}),
    ]
    for mid, sid, typ, seq, ts, data in msgs:
        conn.execute(
            "INSERT INTO session_message (id, session_id, type, seq, "
            "time_created, time_updated, data) VALUES (?,?,?,?,?,?,?)",
            (mid, sid, typ, seq, ts, ts, json.dumps(data)),
        )

    parts = [
        (
            "m_a1",
            1,
            "text",
            base_ts + 1500,
            {"type": "text", "text": "Entendido, ajusto o teste."},
        ),
        (
            "m_a1",
            2,
            "tool",
            base_ts + 1600,
            {
                "type": "tool",
                "name": "edit",
                "state": {
                    "status": "completed",
                    "input": {
                        "path": directory + "/src/app.ts",
                        "oldString": "x",
                        "newString": "y",
                    },
                },
            },
        ),
        (
            "m_a1",
            3,
            "tool",
            base_ts + 1650,
            {
                "type": "tool",
                "name": "edit",
                "state": {
                    "status": "completed",
                    "input": {
                        "path": directory + "/src/app.ts",
                        "oldString": "x2",
                        "newString": "y2",
                    },
                },
            },
        ),
        (
            "m_a1",
            4,
            "text",
            base_ts + 1700,
            {"type": "text", "text": "Pronto, teste reescrito."},
        ),
        (
            "m_a2",
            1,
            "text",
            base_ts + 2500,
            {"type": "text", "text": "Rodando os testes agora."},
        ),
        (
            "m_a2",
            2,
            "tool",
            base_ts + 2600,
            {
                "type": "tool",
                "name": "shell",
                "state": {
                    "status": "completed",
                    "input": {"command": "npm run test:all"},
                },
            },
        ),
    ]
    for mid, ordi, typ, ts, data in parts:
        conn.execute(
            "INSERT INTO session_part (message_id, session_id, ordinal, "
            "type, call_id, time_created, time_updated, data) "
            "VALUES (?,?,?,?,NULL,?,?,?)",
            (mid, "ses_A", ordi, typ, ts, ts, json.dumps(data)),
        )

    # sessão de subagente (parent_id) — deve ser excluída
    conn.execute(
        "INSERT INTO session_v2 (id, project_id, parent_id, slug, "
        "directory, title, time_created, time_updated) "
        "VALUES ('ses_SUB', 'p', 'ses_A', 'sess-sub', ?, 'sub', ?, ?)",
        (directory, base_ts + 950, base_ts + 950),
    )
    conn.execute(
        "INSERT INTO session_message (id, session_id, type, seq, "
        "time_created, time_updated, data) "
        "VALUES ('m_sub_u', 'ses_SUB', 'user', 1, ?, ?, ?)",
        (
            base_ts + 1100,
            base_ts + 1100,
            json.dumps({"text": "prompt de subagente"}),
        ),
    )

    # legado: duplicata da m_u1 (mesmo id → dedupe) com o mesmo texto
    conn.execute(
        "INSERT INTO session (id, project_id, parent_id, slug, directory, "
        "title, time_created, time_updated) "
        "VALUES ('ses_A', 'p', NULL, 'sess-a', ?, "
        "'Ajustar testes do app', ?, ?)",
        (directory, base_ts, base_ts),
    )
    conn.execute(
        "INSERT INTO message (id, session_id, time_created, time_updated, "
        "data) VALUES ('m_u1', 'ses_A', ?, ?, ?)",
        (base_ts + 1000, base_ts + 1000, json.dumps({"role": "user"})),
    )
    conn.execute(
        "INSERT INTO part (id, message_id, session_id, time_created, "
        "time_updated, data) VALUES ('p_u1', 'm_u1', 'ses_A', ?, ?, ?)",
        (
            base_ts + 1000,
            base_ts + 1000,
            json.dumps(
                {
                    "type": "text",
                    "text": "nao cara vamos la de novo, nada de mock, "
                    "teste levantando o app",
                },
            ),
        ),
    )
    conn.commit()
    conn.close()
    return path


def make_claude_jsonl(path: Path) -> Path:
    """JSONL sintético do Claude Code em projects/<proj>/uuid.jsonl.

    ``path`` = arquivo destino; cria o diretório de projeto pai.
    """
    base = "/tmp/claude-proj"
    lines = [
        {
            "type": "user",
            "isSidechain": False,
            "cwd": base,
            "sessionId": "uuid-1",
            "timestamp": "2026-12-01T10:00:00Z",
            "message": {
                "role": "user",
                "content": "esse arquivo devia morar em docs/agents",
            },
        },
        {
            "type": "assistant",
            "isSidechain": False,
            "cwd": base,
            "sessionId": "uuid-1",
            "timestamp": "2026-12-01T10:01:00Z",
            "message": {
                "role": "assistant",
                "content": [
                    {"type": "text", "text": "Verdade, movo agora."},
                    {
                        "type": "tool_use",
                        "name": "Write",
                        "input": {
                            "file_path": f"{base}/docs/agents/nota.md",
                            "content": "x",
                        },
                    },
                ],
            },
        },
        {
            "type": "user",
            "isSidechain": False,
            "cwd": base,
            "sessionId": "uuid-1",
            "timestamp": "2026-12-01T10:02:00Z",
            "message": {"role": "user", "content": "ok"},
            "toolUseResult": None,
        },
        # sidechain: deve ser ignorado
        {
            "type": "user",
            "isSidechain": True,
            "cwd": base,
            "sessionId": "uuid-1",
            "timestamp": "2026-12-01T10:03:00Z",
            "message": {"role": "user", "content": "prompt de sidechain"},
        },
    ]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "\n".join(json.dumps(entry) for entry in lines),
        encoding="utf-8",
    )
    return path
