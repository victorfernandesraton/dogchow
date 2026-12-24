"""CLI do session-feedback."""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime, timedelta
from pathlib import Path

from .claude import extract_claude
from .lexicon import score_message
from .noise import is_noise
from .opencode import extract_opencode
from .report import render_markdown, write_json
from .scope import normalize_directory, resolve_scope

__version__ = "0.1.0"


def parse_since(value: str) -> tuple[int, str]:
    """Aceita '90d', '12w', '6m', '1y' ou 'YYYY-MM-DD'. Retorna (cutoff_ms, descrição)."""
    value = value.strip().lower()
    m = re.fullmatch(r"(\d+)\s*(d|w|m|y)", value)
    if m:
        n, unit = int(m.group(1)), m.group(2)
        delta = {"d": timedelta(days=n), "w": timedelta(weeks=n),
                 "m": timedelta(days=n * 30), "y": timedelta(days=n * 365)}[unit]
        dt = datetime.now() - delta
        return int(dt.timestamp() * 1000), f"{n}{unit} ({dt:%Y-%m-%d})"
    try:
        dt = datetime.fromisoformat(value)
        return int(dt.timestamp() * 1000), value
    except ValueError:
        raise argparse.ArgumentTypeError(
            f"--since inválido: {value!r} (use '90d', '12w', '6m', '1y' ou YYYY-MM-DD)"
        )


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="session-feedback",
        description="Analisa sessões do OpenCode e Claude Code e ranqueia reclamações "
        "e pedidos de mudança do usuário por tema.",
    )
    p.add_argument("--root", type=Path, default=Path.cwd(),
                   help="raiz do projeto a analisar (default: cwd)")
    p.add_argument("--since", type=str, default="90d",
                   help="janela: '90d', '12w', '6m', '1y' ou YYYY-MM-DD (default: 90d)")
    p.add_argument("--source", choices=["opencode", "claude", "both"], default="both",
                   help="fontes de sessão (default: both)")
    p.add_argument("--exclude", type=str, default="app,metrics-hub",
                   help="repos excluídos, separados por vírgula (default: app,metrics-hub)")
    p.add_argument("--threshold", type=float, default=2.0,
                   help="complaint_score mínimo para virar candidata (default: 2)")
    p.add_argument("--min-len", type=int, default=15,
                   help="tamanho mínimo de mensagem (default: 15)")
    p.add_argument("--top", type=int, default=10,
                   help="exemplos por tema no relatório (default: 10)")
    p.add_argument("--out", type=Path, default=Path("results/report.md"),
                   help="caminho do relatório Markdown (default: results/report.md)")
    p.add_argument("--json", type=Path, default=Path("results/results.json"),
                   help="caminho do JSON com todos os candidatos (default: results/results.json)")
    p.add_argument("--db", type=Path, default=None,
                   help="caminho alternativo do DB do OpenCode")
    p.add_argument("--claude-dir", type=Path, default=None,
                   help="caminho alternativo de ~/.claude/projects")
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    cutoff_ms, since_desc = parse_since(args.since)
    exclude = [e.strip() for e in args.exclude.split(",") if e.strip()]
    sources = {"both": ["opencode", "claude"], "opencode": ["opencode"],
               "claude": ["claude"]}[args.source]

    scope = resolve_scope(args.root, exclude)

    # extração
    raw: list[dict] = []
    if "opencode" in sources:
        raw.extend(extract_opencode(str(scope.root), cutoff_ms, args.db))
    if "claude" in sources:
        raw.extend(extract_claude(str(scope.root), cutoff_ms, args.claude_dir))

    # normalização de escopo + filtro de ruído + scoring
    sessions: set[str] = set()
    kept: list[dict] = []
    for m in raw:
        repo = normalize_directory(m["directory"], scope)
        if repo is None:
            continue
        if is_noise(m["text"], args.min_len):
            continue
        m["repo"] = repo
        sessions.add(m["session_id"])
        m.update(score_message(m["text"]))
        kept.append(m)

    candidates = [m for m in kept if m["complaint_score"] >= args.threshold]
    candidates.sort(key=lambda m: (-m["complaint_score"], -m["time_ms"]))

    # saída
    out = args.out
    out.parent.mkdir(parents=True, exist_ok=True)
    report = render_markdown(
        kept, candidates, scope,
        {"since_desc": since_desc, "sources": sources, "exclude": exclude,
         "threshold": args.threshold, "top": args.top,
         "n_sessions": len(sessions)},
    )
    out.write_text(report, encoding="utf-8")

    json_path = args.json
    json_path.parent.mkdir(parents=True, exist_ok=True)
    write_json(json_path, kept, candidates)

    # resumo no stdout
    print(f"Sessões: {len(sessions)} | Mensagens mantidas: {len(kept)} | "
          f"Candidatas: {len(candidates)}")
    if candidates:
        from collections import Counter
        themes = Counter(m["top_theme"] for m in candidates if m["top_theme"])
        for theme, count in themes.most_common(5):
            print(f"  {theme}: {count}")
    print(f"\nRelatório: {out.resolve()}")
    print(f"JSON:      {json_path.resolve()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
