"""Extrator de sessões do Claude Code (JSONL em ~/.claude/projects/<slug>).

Cada linha é um evento JSON com ``cwd``, ``type`` ("user"/"assistant"),
``timestamp`` ISO e ``message.content`` (string ou lista de blocos).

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

_ACTION_TOOLS = {"edit", "write", "bash", "task", "skill"}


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
        d = " ".join(str(inp.get("description", inp.get("prompt", ""))).split())[:60]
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


def extract_claude(
    root: str,
    cutoff_ms: int,
    projects_dir: Path | None = None,
) -> Iterator[dict]:
    """Gera interações (user + reply + actions) de sessões sob ``root``."""
    base_projects = projects_dir or DEFAULT_PROJECTS
    if not base_projects.is_dir():
        return
    root_prefix = root.rstrip("/") + "/"
    for project in sorted(base_projects.iterdir()):
        if not project.is_dir():
            continue
        for f in sorted(project.glob("*.jsonl")):
            pending: dict | None = None
            with f.open(encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    line = line.strip()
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
                        msg = obj.get("message")
                        if not isinstance(msg, dict) or msg.get("role") != "user":
                            continue
                        ts = _iso_to_ms(obj.get("timestamp"))
                        if ts is None or ts < cutoff_ms:
                            continue
                        cwd = obj.get("cwd")
                        if not isinstance(cwd, str):
                            continue
                        if cwd != root and not cwd.startswith(root_prefix):
                            continue  # fora do escopo analisado
                        text = _content_text(msg.get("content"))
                        if not text.strip() or text.lstrip().startswith(_SKIP_PREFIXES):
                            continue
                        pending = {
                            "source": "claude",
                            "session_id": obj.get("sessionId", f.name),
                            "session_title": "",
                            "directory": cwd,
                            "time_ms": ts,
                            "text": text,
                            "reply": "",
                            "actions": [],
                        }
                    elif (
                        kind == "assistant"
                        and not obj.get("isSidechain")
                        and pending is not None
                    ):
                        msg = obj.get("message")
                        if not isinstance(msg, dict):
                            continue
                        t = _content_text(msg.get("content"))
                        if t.strip() and len(pending["reply"]) < REPLY_LIMIT:
                            pending["reply"] = _truncate(
                                (pending["reply"] + " " + t).strip()
                            )
                        content = msg.get("content")
                        if isinstance(content, list):
                            base_dir = pending["directory"].rstrip("/") + "/"
                            for block in content:
                                if (
                                    isinstance(block, dict)
                                    and block.get("type") == "tool_use"
                                ):
                                    a = _action_from_block(block, base_dir)
                                    if (
                                        a
                                        and a not in pending["actions"]
                                        and len(pending["actions"]) < 8
                                    ):
                                        pending["actions"].append(a)
            if pending is not None:
                yield pending
