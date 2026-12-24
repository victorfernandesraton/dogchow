# SPDX-License-Identifier: GPL-3.0-or-later
"""Extrator de sessões do Claude Code (JSONL em ~/.claude/projects/<slug>).

Cada registro devolvido é uma **interação**: ``text`` (mensagem do usuário) +
``reply`` (texto do agente seguinte, truncado) + ``actions`` (resumo das
tool_use blocks — só o que muda o mundo). Subagentes (``isSidechain``) e
resultados de tool são ignorados.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path

DEFAULT_PROJECTS = Path.home() / ".claude" / "projects"

REPLY_LIMIT = 600
MAX_ACTIONS = 8

_ACTION_TOOLS = {"edit", "write", "bash", "task", "skill"}

_SKIP_PREFIXES = (
    "<command-name>",
    "<command-message>",
    "<local-command",
    "<bash-input",
    "<bash-stdout",
    "Warmup",
    "[Request interrupted",
    "Caveat:",
)


def _truncate(text: str, limit: int = REPLY_LIMIT) -> str:
    t = " ".join(text.split())
    return t[:limit] + "…" if len(t) > limit else t


def _action_from_block(block: dict, base_dir: str) -> str | None:
    base_dir = base_dir.rstrip("/") + "/"
    name = str(block.get("name", "")).lower()
    inp = block.get("input") or {}
    if not isinstance(inp, dict):
        inp = {}
    path = inp.get("file_path") or inp.get("path") or ""
    if name in ("edit", "write") and path:
        rel = path.replace(base_dir, "") if path.startswith(base_dir) else path
        verb = "edit" if name == "edit" else "create"
        return f"{verb}: {rel}"
    if name == "bash":
        cmd = " ".join(str(inp.get("command", "")).split())[:80]
        return f"bash: {cmd}" if cmd else None
    if name in _ACTION_TOOLS:
        d = " ".join(
            str(inp.get("description", inp.get("prompt", ""))).split(),
        )[:60]
        return f"{name}: {d}" if d else None
    return None


def _content_text(content: object) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for block in content:
            if isinstance(block, dict) and block.get("type") == "text":
                t = block.get("text")
                if isinstance(t, str):
                    parts.append(t)
        return "\n".join(parts)
    return ""


def _iso_to_ms(ts: object) -> int | None:
    if not isinstance(ts, str):
        return None
    try:
        dt = datetime.fromisoformat(ts)
    except ValueError:
        return None
    return int(dt.timestamp() * 1000)


def _collect_actions(content: list, base_dir: str, pending: dict) -> None:
    """Resumo de ações (tool_use) na resposta — só o que muda o mundo."""
    for block in content:
        if not isinstance(block, dict) or block.get("type") != "tool_use":
            continue
        action = _action_from_block(block, base_dir)
        if not action or action in pending["actions"]:
            continue
        if len(pending["actions"]) < MAX_ACTIONS:
            pending["actions"].append(action)


def _interaction_from_user(
    obj: dict,
    filename: str,
    root: str,
    root_prefix: str,
    cutoff_ms: int,
) -> dict | None:
    """Linha user → interação nova (ou None se ruído/fora do escopo)."""
    msg = obj.get("message")
    if not isinstance(msg, dict) or msg.get("role") != "user":
        return None
    ts = _iso_to_ms(obj.get("timestamp"))
    if ts is None or ts < cutoff_ms:
        return None
    cwd = obj.get("cwd")
    if not isinstance(cwd, str):
        return None
    if cwd != root and not cwd.startswith(root_prefix):
        return None  # fora do escopo analisado
    text = _content_text(msg.get("content"))
    if not text.strip() or text.lstrip().startswith(_SKIP_PREFIXES):
        return None
    return {
        "source": "claude",
        "session_id": obj.get("sessionId", filename),
        "session_title": "",
        "directory": cwd,
        "time_ms": ts,
        "text": text,
        "reply": "",
        "actions": [],
    }


def _feed_assistant(obj: dict, pending: dict) -> None:
    """Linha assistant → reply (texto) + actions (tool_use) na interação."""
    msg = obj.get("message")
    if not isinstance(msg, dict):
        return
    text = _content_text(msg.get("content"))
    if text.strip() and len(pending["reply"]) < REPLY_LIMIT:
        pending["reply"] = _truncate((pending["reply"] + " " + text).strip())
    content = msg.get("content")
    if isinstance(content, list):
        base_dir = pending["directory"].rstrip("/") + "/"
        _collect_actions(content, base_dir, pending)


def _extract_file(path: Path, root: str, cutoff_ms: int) -> Iterator[dict]:
    """Percorre um .jsonl emitindo as interações em ordem."""
    root_prefix = root.rstrip("/") + "/"
    pending: dict | None = None
    with path.open(encoding="utf-8", errors="replace") as fh:
        for raw in fh:
            line = raw.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                continue
            kind = obj.get("type")
            if kind == "user" and not obj.get("isSidechain"):
                if pending is not None:
                    yield pending
                    pending = None
                pending = _interaction_from_user(
                    obj,
                    path.name,
                    root,
                    root_prefix,
                    cutoff_ms,
                )
            elif kind == "assistant" and not obj.get("isSidechain") and pending:
                _feed_assistant(obj, pending)
    if pending is not None:
        yield pending


def extract_claude(
    root: str,
    cutoff_ms: int,
    projects_dir: Path | None = None,
) -> Iterator[dict]:
    """Gera interações (user + reply + actions) de sessões sob ``root``."""
    base_projects = projects_dir or DEFAULT_PROJECTS
    if not base_projects.is_dir():
        return
    for project in sorted(base_projects.iterdir()):
        if not project.is_dir():
            continue
        for path in sorted(project.glob("*.jsonl")):
            yield from _extract_file(path, root, cutoff_ms)
