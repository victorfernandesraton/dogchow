# SPDX-License-Identifier: GPL-3.0-or-later
"""CLI do chow — dogfooding your agent sessions."""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path

from . import __version__
from .agentsdoc import inject as inject_agents_doc, render_snippet
from .brief import render_brief, write_brief
from .claude import extract_claude
from .evidence import (
    filter_candidates,
    make_id,
    render as render_evidence,
    write_candidates,
)
from .i18n import _, set_lang
from .lexicon import (
    default_lexicon_path,
    discover_lexicon_paths,
    init_lexicon,
    load_lexicon,
)
from .mine import discover_themes, mine_lexicon, render_discovery
from .noise import is_noise
from .opencode import extract_opencode
from .report import render_markdown, theme_name, write_json
from .scope import describe_context, git_toplevel, normalize_directory, resolve_scope

ARTIFACTS = ("report.md", "results.json", "candidates.csv",
             "lexicon.generated.toml", "brief.md")

SUBCOMMANDS: dict[str, str] = {
    "init": "copy the bundled lexicon.toml for editing",
    "mine": "mine a lexicon from session history (review artifact)",
    "update": "mine lexicon + regenerate report/brief in one step",
    "brief": "generate the self-contained handoff prompt (.chow/brief.md)",
    "evidence": "filterable evidence table (csv/tsv)",
    "discover": "propose new themes from the unclassified pool (preview by default)",
    "init-agents": "document chow in the project's AGENTS.md (idempotent)",
    "clean": "remove chow artifacts (.chow/)",
    "upgrade": "self-update (uv tool / pipx / local source)",
}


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
            _("invalid --since: {value!r} (use '90d', '12w', '6m', '1y' or "
              "YYYY-MM-DD)").format(value=value)
        )


def _resolve_root(explicit: Path | None) -> Path:
    if explicit is not None:
        return explicit.expanduser().resolve()
    return git_toplevel(Path.cwd()) or Path.cwd().resolve()


def _add_analysis_args(p: argparse.ArgumentParser, *, with_out: bool) -> None:
    p.add_argument("--root", type=Path, default=None,
                   help=_("project root to analyze (default: git toplevel of cwd; "
                          "artifacts go to <root>/.chow/)"))
    p.add_argument("--since", type=str, default="90d",
                   help=_("window: '90d', '12w', '6m', '1y' or YYYY-MM-DD (default: 90d)"))
    p.add_argument("--source", choices=["opencode", "claude", "both"], default="both",
                   help=_("session sources (default: both)"))
    p.add_argument("--exclude", type=str, default="app,metrics-hub",
                   help=_("excluded repos, comma-separated (default: app,metrics-hub)"))
    p.add_argument("--threshold", type=float, default=2.0,
                   help=_("min complaint_score to become a candidate (default: 2)"))
    p.add_argument("--lang", choices=["auto", "pt", "en"], default="auto",
                   help=_("language of generated artifacts (default: auto = system "
                          "locale, via gettext)"))
    if with_out:
        p.add_argument("--top", type=int, default=10,
                       help=_("examples per theme in the report (default: 10)"))
        p.add_argument("--out", type=Path, default=None,
                       help=_("Markdown report path (default: <root>/.chow/report.md)"))
        p.add_argument("--json", type=Path, default=None,
                       help=_("classified-messages JSON path (default: <root>/.chow/results.json)"))
    p.add_argument("--db", type=Path, default=None,
                   help=_("OpenCode DB path (default: $OPENCODE_DB or "
                          "~/.local/share/opencode/opencode.db)"))
    p.add_argument("--claude-dir", type=Path, default=None,
                   help=_("Claude Code projects dir (default: $CLAUDE_PROJECTS or "
                          "~/.claude/projects)"))
    p.add_argument("--lexicon", type=Path, default=None,
                   help=_("TOML lexicon to extend/override (on top of: package, "
                          "~/.config/chow/ and <root>/.chow.toml)"))


def _extract_messages(args, scope, cutoff_ms: int, sources: list[str]) -> list[dict]:
    raw: list[dict] = []
    if "opencode" in sources:
        db = args.db or Path(os.environ.get(
            "OPENCODE_DB", "~/.local/share/opencode/opencode.db")).expanduser()
        raw.extend(extract_opencode(str(scope.root), cutoff_ms, db))
    if "claude" in sources:
        cdir = args.claude_dir or (
            Path(os.environ["CLAUDE_PROJECTS"]) if os.environ.get("CLAUDE_PROJECTS")
            else Path("~/.claude/projects").expanduser()
        )
        raw.extend(extract_claude(str(scope.root), cutoff_ms, cdir))
    return raw


def _score_messages(raw: list[dict], scope, lex) -> tuple[list[dict], set[str]]:
    sessions: set[str] = set()
    kept: list[dict] = []
    for m in raw:
        repo = normalize_directory(m["directory"], scope)
        if repo is None:
            continue
        if is_noise(m["text"], lex):
            continue
        m["repo"] = repo
        sessions.add(m["session_id"])
        m.update(lex.score(m["text"]))
        m["id"] = make_id(m)
        kept.append(m)
    return kept, sessions


def _render_and_write(args, scope, lex, kept, sessions, since_desc, exclude, sources) -> None:
    candidates = [m for m in kept if m["complaint_score"] >= args.threshold]
    candidates.sort(key=lambda m: (-m["complaint_score"], -m["time_ms"]))

    out = args.out
    out.parent.mkdir(parents=True, exist_ok=True)
    report = render_markdown(
        kept, candidates, scope,
        {"since_desc": since_desc, "sources": sources, "exclude": exclude,
         "threshold": args.threshold, "top": args.top,
         "n_sessions": len(sessions)},
        lex=lex,
    )
    out.write_text(report, encoding="utf-8")

    json_path = args.json
    json_path.parent.mkdir(parents=True, exist_ok=True)
    write_json(json_path, kept, candidates)
    write_candidates(out.parent / "candidates.csv", candidates)

    brief_path = out.parent / "brief.md"
    write_brief(json_path, args.root, brief_path, lex=lex,
                top_per_theme=args.top, lang=getattr(args, "lang", "auto"),
                report_path=out)

    print(_("Sessions: {sessions} | Kept messages: {kept} | Candidates: {cands}")
          .format(sessions=len(sessions), kept=len(kept), cands=len(candidates)))
    themes = Counter(m["top_theme"] for m in candidates if m["top_theme"])
    for theme, count in themes.most_common(8):
        print(f"  {theme_name(theme, lex)}: {count}")
    no_theme = sum(1 for m in candidates if not m.get("top_theme"))
    if no_theme >= 50:
        print(_("[note] {n} messages without a theme — run `chow discover` "
                "to propose new themes").format(n=no_theme))
    print()
    print(_("Report: {}").format(out.resolve()))
    print(_("JSON: {}").format(json_path.resolve()))
    print(_("Brief: {}").format(brief_path.resolve()))


def run_init(argv: list[str]) -> int:
    """`chow init [caminho]` — copia o léxico default para editar."""
    p = argparse.ArgumentParser(prog="chow init",
                                description=_("Copy the bundled lexicon.toml for editing."))
    p.add_argument("out", nargs="?", default="lexicon.toml",
                   help=_("where to write (default: ./lexicon.toml)"))
    args = p.parse_args(argv)
    out = Path(args.out)
    if out.exists():
        p.error(f"{out} {_('already exists — remove it first.')}")
    init_lexicon(out)
    print(_("Default lexicon copied to {}").format(out.resolve()))
    print(_("Edit the rules and run with --lexicon {}").format(out))
    return 0


def run_mine(argv: list[str]) -> int:
    """`chow mine` — gera/atualiza léxico a partir do histórico."""
    p = argparse.ArgumentParser(
        prog="chow mine",
        description=_("Mine the session history and generate a review TOML lexicon "
                      "(distinctive terms per theme + complaint markers, by lift)."),
    )
    _add_analysis_args(p, with_out=False)
    p.add_argument("--strong", type=float, default=6.0,
                   help=_("score that defines a 'strong complaint' for marker mining "
                          "(default: 6)"))
    p.add_argument("--min-support", type=int, default=4,
                   help=_("minimum messages containing the term (default: 4)"))
    p.add_argument("--min-lift", type=float, default=2.0,
                   help=_("minimum lift (group freq ÷ global freq) (default: 2)"))
    p.add_argument("--max-per-theme", type=int, default=12,
                   help=_("max terms per theme (default: 12)"))
    p.add_argument("--max-complaint", type=int, default=12,
                   help=_("max complaint markers (default: 12)"))
    p.add_argument("--out", type=Path, default=None,
                   help=_("mined lexicon output (default: <root>/.chow/lexicon.generated.toml)"))
    args = p.parse_args(argv)
    args.root = _resolve_root(args.root)
    args.out = args.out or (args.root / ".chow" / "lexicon.generated.toml")

    cutoff_ms, since_desc = parse_since(args.since)
    exclude = [e.strip() for e in args.exclude.split(",") if e.strip()]
    scope = resolve_scope(args.root, exclude)
    print(_("Context: {}").format(describe_context(scope)))
    lex = load_lexicon(discover_lexicon_paths(args.root, None))

    raw = _extract_messages(args, scope, cutoff_ms, ["opencode", "claude"])
    kept, _sessions = _score_messages(raw, scope, lex)

    params = (f"--since {since_desc}, --min-support {args.min_support}, "
              f"--min-lift {args.min_lift}, strong >= {args.strong}")
    toml_text, summary = mine_lexicon(
        kept, lex,
        threshold=args.threshold, strong=args.strong,
        min_support=args.min_support, min_lift=args.min_lift,
        max_per_theme=args.max_per_theme, max_complaint=args.max_complaint,
        params_desc=params,
    )
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(toml_text, encoding="utf-8")

    print(_("Mined messages: {n}").format(n=len(kept)))
    print(_("Proposed rules: {n}").format(n=sum(summary.values())))
    for name, count in sorted(summary.items(), key=lambda kv: -kv[1]):
        print(f"  {name}: {count}")
    print()
    print(_("Mined lexicon: {}").format(args.out.resolve()))
    print(_("Review the file and run: chow --root {root} --lexicon {lex}").format(
        root=args.root, lex=args.out))
    return 0


def run_update(argv: list[str]) -> int:
    """`chow update` — mineia o léxico do histórico e regenera tudo em um passo."""
    p = argparse.ArgumentParser(
        prog="chow update",
        description=_("Update everything: mine the lexicon from history and regenerate "
                      "the report using base + mined lexicon (single extraction)."),
    )
    _add_analysis_args(p, with_out=True)
    p.add_argument("--strong", type=float, default=6.0)
    p.add_argument("--min-support", type=int, default=4)
    p.add_argument("--min-lift", type=float, default=2.0)
    p.add_argument("--max-per-theme", type=int, default=12)
    p.add_argument("--max-complaint", type=int, default=12)
    args = p.parse_args(argv)
    args.root = _resolve_root(args.root)
    args.out = args.out or (args.root / ".chow" / "report.md")
    args.json = args.json or (args.root / ".chow" / "results.json")
    generated = args.root / ".chow" / "lexicon.generated.toml"

    cutoff_ms, since_desc = parse_since(args.since)
    exclude = [e.strip() for e in args.exclude.split(",") if e.strip()]
    sources = {"both": ["opencode", "claude"], "opencode": ["opencode"],
               "claude": ["claude"]}[args.source]
    scope = resolve_scope(args.root, exclude)
    print(_("Context: {}").format(describe_context(scope)))

    # extração única
    lex_base = load_lexicon(discover_lexicon_paths(args.root, None))
    raw = _extract_messages(args, scope, cutoff_ms, sources)

    # passo 1: minera o léxico
    kept_raw, _kept_sessions = _score_messages(raw, scope, lex_base)
    params = (f"--since {since_desc}, --min-support {args.min_support}, "
              f"--min-lift {args.min_lift}, strong >= {args.strong}")
    toml_text, summary = mine_lexicon(
        kept_raw, lex_base,
        threshold=args.threshold, strong=args.strong,
        min_support=args.min_support, min_lift=args.min_lift,
        max_per_theme=args.max_per_theme, max_complaint=args.max_complaint,
        params_desc=params,
    )
    generated.parent.mkdir(parents=True, exist_ok=True)
    generated.write_text(toml_text, encoding="utf-8")
    n_rules = sum(summary.values())
    print(_("[mine] Mined lexicon: {path} ({n} rules proposed)").format(
        path=generated.resolve(), n=n_rules))

    # passo 2: relatório com base + léxico minerado
    lex = load_lexicon(discover_lexicon_paths(args.root, generated))
    set_lang(args.lang)
    kept, sessions = _score_messages(raw, scope, lex)
    print(_("[update] Report with base + mined lexicon:"))
    _render_and_write(args, scope, lex, kept, sessions, since_desc, exclude, sources)
    return 0


def run_brief(argv: list[str]) -> int:
    """`chow brief` — gera o prompt de handoff a partir do results.json."""
    p = argparse.ArgumentParser(
        prog="chow brief",
        description=_("Generate .chow/brief.md — a ready-made prompt for the harness "
                      "to turn the feedback into improvements (skills, AGENTS.md, "
                      "docs, harness config)."),
    )
    p.add_argument("--root", type=Path, default=None)
    p.add_argument("--json", type=Path, default=None,
                   help=_("input results.json (default: <root>/.chow/results.json)"))
    p.add_argument("--out", type=Path, default=None,
                   help=_("output (default: <root>/.chow/brief.md; '-' prints to stdout)"))
    p.add_argument("--top", type=int, default=6,
                   help=_("examples per theme in the brief (default: 6)"))
    p.add_argument("--dossier", type=int, default=25,
                   help=_("max interactions embedded in the dossier (default: 25)"))
    p.add_argument("--theme", type=str, default=None,
                   help=_("scope: only candidates of these themes (comma-separated)"))
    p.add_argument("--repo", type=str, default=None,
                   help=_("scope: only candidates of these repos (comma-separated)"))
    p.add_argument("--min-score", type=float, default=0.0,
                   help=_("scope: only candidates with score >= N"))
    p.add_argument("--stdout", action="store_true",
                   help=_("print the brief to stdout instead of writing a file"))
    p.add_argument("--lang", choices=["auto", "pt", "en"], default="auto",
                   help=_("brief language (default: auto = system locale)"))
    args = p.parse_args(argv)
    root = _resolve_root(args.root)
    src = args.json or (root / ".chow" / "results.json")
    if not src.is_file():
        p.error(f"{src} {_('does not exist — run')} 'chow update' {_('(or')} 'chow') "
                f"{_('first.')}")
    out = args.out or (root / ".chow" / "brief.md")
    lex = load_lexicon(discover_lexicon_paths(root, None))
    report = src.parent / "report.md"
    data = json.loads(src.read_text(encoding="utf-8"))
    report_text = report.read_text(encoding="utf-8") if report.is_file() else None
    if args.theme or args.repo or args.min_score:
        scope_desc = []
        if args.theme:
            scope_desc.append(f"theme={args.theme}")
        if args.repo:
            scope_desc.append(f"repo={args.repo}")
        if args.min_score:
            scope_desc.append(f"min-score={args.min_score}")
        report_text = None  # relatório integral não vale para escopo reduzido
        data["candidates"] = filter_candidates(
            data.get("candidates", []), theme=args.theme, repo=args.repo,
            min_score=args.min_score)
        text = render_brief(data, root, lex=lex, top_per_theme=args.top,
                            lang=args.lang, scope_desc=", ".join(scope_desc))
    else:
        text = render_brief(data, root, lex=lex, top_per_theme=args.top,
                            lang=args.lang, report_text=report_text,
                            dossier_cap=args.dossier)
    if args.stdout or args.out == Path("-"):
        sys.stdout.write(text)
        return 0
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    print(_("Brief generated: {}").format(out.resolve()))
    print(_("Hand it to the agent: 'Read .chow/brief.md and do the task.'"))
    return 0


def run_evidence(argv: list[str]) -> int:
    """`chow evidence` — tabela de evidências filtrável (csv/tsv)."""
    p = argparse.ArgumentParser(
        prog="chow evidence",
        description=_("Filterable evidence table (candidates) by theme, repo and "
                      "score — cite evidence by `id`."),
    )
    p.add_argument("--root", type=Path, default=None)
    p.add_argument("--json", type=Path, default=None,
                   help=_("input results.json (default: <root>/.chow/results.json)"))
    p.add_argument("--format", choices=["csv", "tsv"], default="csv")
    p.add_argument("--theme", type=str, default=None,
                   help=_("only candidates of these themes (comma-separated)"))
    p.add_argument("--repo", type=str, default=None,
                   help=_("only candidates of these repos (comma-separated)"))
    p.add_argument("--min-score", type=float, default=0.0)
    p.add_argument("--limit", type=int, default=0,
                   help=_("max rows (0 = all)"))
    p.add_argument("--out", type=Path, default=None,
                   help=_("write to file instead of stdout"))
    args = p.parse_args(argv)
    root = _resolve_root(args.root)
    src = args.json or (root / ".chow" / "results.json")
    if not src.is_file():
        p.error(f"{src} {_('does not exist — run')} 'chow update' {_('(or')} 'chow') "
                f"{_('first.')}")
    data = json.loads(src.read_text(encoding="utf-8"))
    cands = filter_candidates(
        data.get("candidates", []), theme=args.theme, repo=args.repo,
        min_score=args.min_score)
    cands.sort(key=lambda m: (-m.get("complaint_score", 0),
                              m.get("date", ""), m.get("id", "")))
    if args.limit:
        cands = cands[:args.limit]
    text = render_evidence(cands, fmt=args.format)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text, encoding="utf-8")
        print(_("{n} evidence rows written to {path}").format(
            n=len(cands), path=args.out.resolve()))
    else:
        sys.stdout.write(text)
    return 0


def run_discover(argv: list[str]) -> int:
    """`chow discover` — propõe temas novos a partir do pool sem tema.

    Preview por padrão (nada é escrito); `--append`/`--overwrite` escrevem
    no alvo (--into), com dedupe por pattern.
    """
    p = argparse.ArgumentParser(
        prog="chow discover",
        description=_("Propose new themes from the unclassified message pool "
                      "(greedy seed clustering + lift). Preview by default — "
                      "nothing is written."),
    )
    p.add_argument("--root", type=Path, default=None)
    p.add_argument("--json", type=Path, default=None,
                   help=_("input results.json (default: <root>/.chow/results.json)"))
    p.add_argument("--append", action="store_true",
                   help=_("append the proposed blocks to the target (dedupe by pattern)"))
    p.add_argument("--overwrite", action="store_true",
                   help=_("replace the target with only the discovered themes"))
    p.add_argument("--into", type=Path, default=None,
                   help=_("write target (default: <root>/.chow/lexicon.generated.toml; "
                          "use .chow.toml to adopt directly into the project layer)"))
    p.add_argument("--min-support", type=int, default=4,
                   help=_("minimum pool messages containing the seed term (default: 4)"))
    p.add_argument("--max-themes", type=int, default=5,
                   help=_("maximum proposed themes (default: 5)"))
    p.add_argument("--min-score", type=float, default=0.0,
                   help=_("pool filter: only candidates with score >= N"))
    p.add_argument("--top", type=int, default=8,
                   help=_("max rules per proposed theme (default: 8)"))
    p.add_argument("--lang", choices=["auto", "pt", "en"], default="auto")
    args = p.parse_args(argv)
    set_lang(args.lang)
    if args.append and args.overwrite:
        p.error(_("--append and --overwrite are mutually exclusive."))
    mode = "append" if args.append else "overwrite" if args.overwrite else "preview"

    root = _resolve_root(args.root)
    src = args.json or (root / ".chow" / "results.json")
    if not src.is_file():
        p.error(f"{src} {_('does not exist — run')} 'chow update' {_('(or')} 'chow') "
                f"{_('first.')}")
    data = json.loads(src.read_text(encoding="utf-8"))
    pool = [m for m in data.get("candidates", [])
            if not m.get("top_theme") and m.get("complaint_score", 0) >= args.min_score]
    all_msgs = data.get("messages", [])
    lex = load_lexicon(discover_lexicon_paths(root, None))

    params = (f"min-support={args.min_support}, max-themes={args.max_themes}, "
              f"min-score={args.min_score}")
    proposals, summary = discover_themes(
        pool, [m["text"] for m in all_msgs], lex,
        min_support=args.min_support, max_themes=args.max_themes,
        max_rules=args.top)

    text = render_discovery(proposals, summary, params)
    covered = summary.get("covered", 0)
    print(_("{n} themes proposed covering {m} of {total} pool messages "
            "({pct}%).").format(
        n=len(proposals), m=covered, total=summary.get("pool", len(pool)),
        pct=round(100 * covered / summary["pool"]) if summary.get("pool") else 0))
    for prop in proposals:
        print(f"  {prop['name']}: {prop['count']} mensagens")

    target = args.into or (root / ".chow" / "lexicon.generated.toml")
    if mode == "preview":
        sys.stdout.write(text)
        return 0

    if mode == "append":
        existing_patterns = []
        if target.is_file():
            import tomllib
            try:
                tdata = tomllib.loads(target.read_text(encoding="utf-8"))
                for t in tdata.get("theme", []):
                    for r in t.get("rules", []):
                        existing_patterns.append(re.compile(r["pattern"], re.IGNORECASE))
            except Exception:
                pass
        kept_blocks = []
        n_new = 0
        for prop in proposals:
            new_rules = [
                r for r in prop["rules"]
                if not any(pat.search(r[0]) for pat in existing_patterns)
            ]
            if not new_rules:
                continue
            kept_blocks.append({**prop, "rules": new_rules})
            n_new += len(new_rules)
        if not kept_blocks:
            print(_("Nothing new to add — all discovered rules already exist "
                    "in {path}.").format(path=target.resolve()))
            return 0
        text = render_discovery(kept_blocks, summary, params, header=False)
        with target.open("a", encoding="utf-8") as fh:
            if target.stat().st_size:
                fh.write("\n")
            fh.write(text)
        print(_("Appended {n} rules for {t} themes into {path}").format(
            n=n_new, t=len(kept_blocks), path=target.resolve()))
        return 0

    # overwrite
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    print(_("Overwrote {path} with {n} discovered themes.").format(
        path=target.resolve(), n=len(proposals)))
    return 0


def run_agents_doc(argv: list[str]) -> int:
    """`chow init-agents` — documenta o chow no AGENTS.md do projeto."""
    p = argparse.ArgumentParser(
        prog="chow init-agents",
        description=_("Insert/update (idempotently, between markers) a block "
                      "documenting chow in the project's AGENTS.md."),
    )
    p.add_argument("--root", type=Path, default=None)
    p.add_argument("--file", type=Path, default=None,
                   help=_("target file (default: <root>/AGENTS.md)"))
    p.add_argument("--lang", choices=["auto", "pt", "en"], default="auto")
    p.add_argument("--dry-run", action="store_true",
                   help=_("show the block without writing"))
    args = p.parse_args(argv)
    set_lang(args.lang)
    root = _resolve_root(args.root)
    target = args.file or (root / "AGENTS.md")
    if args.dry_run:
        print(render_snippet(root), end="")
        print(f"[dry-run] {_('target')}: {target}")
        return 0
    created, _snippet = inject_agents_doc(root, target)
    print(_("{}: {}").format(_("created") if created else _("updated"),
                             target.resolve()))
    print(_("Block between <!-- chow:start --> and <!-- chow:end --> (idempotent)."))
    return 0


def run_clean(argv: list[str]) -> int:
    """`chow clean` — remove os artefatos gerados pelo chow no rootdir."""
    p = argparse.ArgumentParser(
        prog="chow clean",
        description=_("Remove the artifacts generated by chow (<root>/.chow/): "
                      "report.md, results.json, candidates.csv, "
                      "lexicon.generated.toml and brief.md."),
    )
    p.add_argument("--root", type=Path, default=None,
                   help=_("project root (default: git toplevel of cwd)"))
    p.add_argument("--dry-run", action="store_true",
                   help=_("only show what would be removed"))
    args = p.parse_args(argv)
    root = _resolve_root(args.root)
    resdir = root / ".chow"
    targets = [f for f in (resdir / name for name in ARTIFACTS) if f.is_file()]
    if not targets:
        print(_("Nothing to clean in {path}").format(path=resdir))
        return 0
    for f in targets:
        print(("{}: {}").format(_("[dry-run] would remove") if args.dry_run
                                else _("removed"), f))
    if not args.dry_run:
        for f in targets:
            f.unlink()
        try:
            resdir.rmdir()  # só remove se tiver ficado vazia
            print(_("empty directory removed: {path}").format(path=resdir))
        except OSError:
            pass
    return 0


def _uv_receipt_source() -> str | None:
    """Fonte original da instalação uv (path ou URL) do receipt, se houver."""
    receipt = (Path.home() / ".local/share/uv/tools/dogchow/uv-receipt.toml")
    if not receipt.is_file():
        return None
    try:
        import tomllib
        data = tomllib.loads(receipt.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError):
        return None
    reqs = data.get("tool", {}).get("requirements", [])
    for req in reqs:
        if req.get("name") == "dogchow":
            if req.get("directory"):
                return req["directory"]
            if req.get("url"):
                return req["url"]
    return None


def _detect_install() -> tuple[str, Path | None]:
    """Detecta como o chow em execução foi instalado.

    Retorna (método, projeto) onde projeto só preenche no modo fonte:
    "uv" (uv tool install), "pipx", "source" (repo local) ou "unknown".
    """
    exe = Path(sys.argv[0]).resolve()
    s = str(exe)
    if ".local/share/uv/tools" in s:
        return "uv", None
    if "pipx" in s and "venvs" in s:
        return "pipx", None
    if ".venv" in exe.parts:
        # uv run / python -m dentro do repo do próprio chow
        project = exe.parents[2]  # .venv/bin/chow -> raiz do projeto
        if (project / "pyproject.toml").is_file() and (project / "chow").is_dir():
            return "source", project
    return "unknown", None


def _run_stream(cmd: list[str]) -> int:
    print(f"$ {' '.join(cmd)}")
    return subprocess.run(cmd).returncode


def run_upgrade(argv: list[str]) -> int:
    """`chow upgrade` — atualiza a própria ferramenta."""
    p = argparse.ArgumentParser(
        prog="chow upgrade",
        description=_("Update chow itself (detects whether it was installed via "
                      "uv tool, pipx or is running from its own repo)."),
    )
    p.add_argument("--check", action="store_true",
                   help=_("only show the install method and current version"))
    args = p.parse_args(argv)

    method, project = _detect_install()
    print(_("Current version: chow {v}").format(v=__version__))
    if method == "uv":
        print(_("Install method: uv tool install dogchow"))
    elif method == "pipx":
        print(_("Install method: pipx install dogchow"))
    elif method == "source":
        print(_("Install method: local source ({project})").format(project=project))
    else:
        print(_("Install method: unknown"))
        print(_("Update manually: uv tool upgrade dogchow | pipx upgrade dogchow"))
        return 1
    if args.check:
        return 0

    if method == "uv":
        # uv tool upgrade só reinstala se a *versão* mudar; para código novo
        # com mesma versão, reinstala direto da fonte original (receipt)
        source = _uv_receipt_source()
        if source:
            rc = _run_stream(["uv", "tool", "install", "--reinstall", "--force", source])
        else:
            rc = _run_stream(["uv", "tool", "upgrade", "dogchow"])
        if rc != 0:
            print(_("Fallback: reinstall pointing at the current source:"))
            print("  uv tool install --reinstall dogchow <path-or-url>")
            return rc
    elif method == "pipx":
        rc = _run_stream(["pipx", "upgrade", "dogchow"])
        if rc != 0:
            print(_("Fallback: pipx install --force dogchow <path-or-url>"))
            return rc
    else:  # source
        if project is None:
            return 1
        has_remote = subprocess.run(
            ["git", "-C", str(project), "remote", "get-url", "origin"],
            capture_output=True,
        ).returncode == 0
        if has_remote:
            rc = _run_stream(["git", "-C", str(project), "pull", "--ff-only"])
            if rc != 0:
                return rc
        rc = _run_stream(["uv", "sync", "--project", str(project)])
        if rc != 0:
            return rc

    # mostra a versão pós-atualização
    which = shutil.which("chow")
    if which:
        subprocess.run([which, "--version"])
    return 0


def build_parser() -> argparse.ArgumentParser:
    epilog_lines = [_("commands:")]
    epilog_lines += [f"  {name:<13} {_(help_)}" for name, help_ in SUBCOMMANDS.items()]
    epilog_lines += ["", _("Run `chow <command> --help` for details on each command. "
                          "With no command, `chow` runs the full analysis.")]
    p = argparse.ArgumentParser(
        prog="chow",
        description=_("Analyzes OpenCode and Claude Code sessions and ranks the "
                      "user's complaints and change requests by theme. Rules live "
                      "in a TOML lexicon (gettext-localized output) — see "
                      "`chow init` and `chow mine`."),
        epilog="\n".join(epilog_lines),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("--version", action="version",
                   version=f"chow {__version__}")
    _add_analysis_args(p, with_out=True)
    p.add_argument("subcommand", nargs="?", choices=list(SUBCOMMANDS),
                   metavar="command", help=_("subcommand to run (see list above); "
                                             "omitting it runs the full analysis"))
    return p


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    set_lang("auto")  # help já sai no idioma do ambiente
    # subcomando como primeiro argumento: parser dele tem precedência
    # (assim `chow brief --help` mostra o help do brief, não o principal)
    if argv and argv[0] in SUBCOMMANDS:
        return {
            "init": run_init, "mine": run_mine, "update": run_update,
            "brief": run_brief, "evidence": run_evidence,
            "discover": run_discover,
            "init-agents": run_agents_doc, "clean": run_clean,
            "upgrade": run_upgrade,
        }[argv[0]](argv[1:])

    args = build_parser().parse_args(argv)
    set_lang(args.lang)  # afeta os artefatos gerados

    if args.subcommand:
        idx = argv.index(args.subcommand)
        return {
            "init": run_init,
            "mine": run_mine,
            "update": run_update,
            "brief": run_brief,
            "evidence": run_evidence,
            "init-agents": run_agents_doc,
            "clean": run_clean,
            "upgrade": run_upgrade,
        }[args.subcommand](argv[idx + 1:])

    # análise completa (sem subcomando)
    args.root = _resolve_root(args.root)
    args.out = args.out or (args.root / ".chow" / "report.md")
    args.json = args.json or (args.root / ".chow" / "results.json")

    cutoff_ms, since_desc = parse_since(args.since)
    exclude = [e.strip() for e in args.exclude.split(",") if e.strip()]
    sources = {"both": ["opencode", "claude"], "opencode": ["opencode"],
               "claude": ["claude"]}[args.source]

    scope = resolve_scope(args.root, exclude)
    print(_("Context: {}").format(describe_context(scope)))

    lex_paths = discover_lexicon_paths(args.root, args.lexicon)
    lex = load_lexicon(lex_paths)
    print(_("Lexicon: {}").format(" + ".join(str(p) for p in lex_paths)))

    raw = _extract_messages(args, scope, cutoff_ms, sources)
    kept, sessions = _score_messages(raw, scope, lex)
    _render_and_write(args, scope, lex, kept, sessions, since_desc, exclude, sources)
    return 0


if __name__ == "__main__":
    sys.exit(main())
