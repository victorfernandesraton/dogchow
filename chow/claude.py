# SPDX-License-Identifier: GPL-3.0-or-later
"""Extrator de sessões do Claude Code (JSONL em ~/.claude/projects/<slug>).

Cada linha é um evento JSON com ``cwd``, ``type`` ("user"/"assistant"),
``timestamp`` ISO e ``message.content`` (string ou lista de blocos).
Mensagens de subagentes (``isSidechain``) e resultados de tool são ignorados.
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Iterator

DEFAULT_PROJECTS = Path.home() / ".claude" / "projects"

REPLY_LIMIT = 600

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
        dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except ValueError:
        return None
    return int(dt.timestamp() * 1000)


def extract_claude(
    root: str,
    cutoff_ms: int,
    projects_dir: Path | None = None,
) -> Iterator[dict]:
    """Gera mensagens do usuário de sessões cujo ``cwd`` fica sob ``root``."""
    base = projects_dir or DEFAULT_PROJECTS
    if not base.is_dir():
        return
    for project in sorted(base.iterdir()):
        if not project.is_dir():
            continue
        for f in sorted(project.glob("*.jsonl")):
            with f.open(encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        obj = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if obj.get("type") != "user" or obj.get("isSidechain"):
                        continue
                    msg = obj.get("message")
                    if not isinstance(msg, dict) or msg.get("role") != "user":
                        continue
                    ts = _iso_to_ms(obj.get("timestamp"))
                    if ts is None or ts < cutoff_ms:
                        continue
                    cwd = obj.get("cwd")
                    if not isinstance(cwd, str):
                        continue
                    text = _content_text(msg.get("content"))
                    if not text.strip():
                        continue
                    if text.lstrip().startswith(_SKIP_PREFIXES):
                        continue
                    yield {
                        "source": "claude",
                        "session_id": obj.get("sessionId", f.name),
                        "session_title": "",
                        "directory": cwd,
                        "time_ms": ts,
                        "text": text,
                    }
