"""CLI do chow — dogfooding your agent sessions.

Pipeline default (sem subcomando): curar — extrair interações (user + reply +
ações do agente), marcar ruído e gravar ``<root>/.chow/``: interactions.json,
dossier.md e brief.md (o handoff de julgamento orgânico). Toda a camada
heurística (mine/discover/report por temas) vive em ``chow signals``.
"""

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
from .brief import render_brief
from .claude import extract_claude
from .dossier import render_dossier, render_digest
from .evidence import (
    filter_candidates,
    make_id,
    render as render_evidence,
    write_candidates,
)
from .i18n import _, set_lang
from .interactions import (
    curated,
    load_interactions,
    mark_noise,
    write_interactions,
)
from .lexicon import (
    default_lexicon_path,
    discover_lexicon_paths,
    init_lexicon,
    load_lexicon,
)
from .mine import discover_themes, mine_lexicon, render_discovery
from .opencode import extract_opencode
from .report import render_markdown, theme_name, theme_title, write_json
from .scope import describe_context, git_toplevel, normalize_directory, resolve_scope

ARTIFACTS = ("interactions.json", "dossier.md", "brief.md", "signals.json",
             "signals-report.md", "lexicon.generated.toml", "candidates.csv")

SUBCOMMANDS: dict[str, str] = {
    "dossier": "regenerate/print the curated material (group by session or score)",
    "digest": "context onboarding for a repo (rules, recent decisions, neighbours)",
    "brief": "regenerate/print the judgment handoff (taxonomy + dossier + signals)",
    "evidence": "filterable evidence table (csv/tsv)",
    "signals": "heuristic layer: mine / discover / report (optional, not judgment)",
    "init": "copy the bundled lexicon.toml for editing",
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


def _add_analysis_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--root", type=Path, default=None,
                   help=_("project root to analyze (default: git toplevel of cwd; "
                          "artifacts go to <root>/.chow/)"))
    p.add_argument("--since", type=str, default="90d",
                   help=_("window: '90d', '12w', '6m', '1y' or YYYY-MM-DD (default: 90d)"))
    p.add_argument("--source", choices=["opencode", "claude", "both"], default="both",
                   help=_("session sources (default: both)"))
    p.add_argument("--exclude", type=str, default="app,metrics-hub",
                   help=_("excluded repos, comma-separated (default: app,metrics-hub)"))
    p.add_argument("--lang", choices=["auto", "pt", "en"], default="auto",
                   help=_("language of generated artifacts (default: auto = system "
                          "locale, via gettext)"))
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


def _prepare(args):
    """Resolve root/escopo/léxico comuns a todos os caminhos."""
    args.root = _resolve_root(args.root)
    cutoff_ms, since_desc = parse_since(args.since)
    exclude = [e.strip() for e in args.exclude.split(",") if e.strip()]
    sources = {"both": ["opencode", "claude"], "opencode": ["opencode"],
               "claude": ["claude"]}[args.source]
    scope = resolve_scope(args.root, exclude)
    lex = load_lexicon(discover_lexicon_paths(args.root, getattr(args, "lexicon", None)))
    return cutoff_ms, since_desc, exclude, sources, scope, lex


def _interactions_path(root: Path) -> Path:
    return root / ".chow" / "interactions.json"


def _curate(args, scope, lex, cutoff_ms: int, sources: list[str]) -> list[dict]:
    raw = _extract_messages(args, scope, cutoff_ms, sources)
    for m in raw:
        repo = normalize_directory(m["directory"], scope)
        m["repo"] = repo if repo is not None else "."
        m["id"] = make_id(m)
    mark_noise(raw, lex)
    return [m for m in raw if m.get("repo") is not None]


def _signals_payload(root: Path, lex) -> dict | None:
    """Signals.json (heurística opcional), se existir."""
    path = root / ".chow" / "signals.json"
    if not path.is_file():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    return {"candidates": data.get("candidates", [])}


# ------------------------------------------------------------- default: curar


def run_curate(args) -> int:
    set_lang(args.lang)
    cutoff_ms, since_desc, exclude, sources, scope, lex = _prepare(args)
    print(_("Context: {}").format(describe_context(scope)))

    interactions = _curate(args, scope, lex, cutoff_ms, sources)
    out_dir = args.root / ".chow"
    out_dir.mkdir(parents=True, exist_ok=True)
    write_interactions(_interactions_path(args.root), interactions, scope, since_desc)

    curated_list = curated(interactions)
    (out_dir / "dossier.md").write_text(
        render_dossier(curated_list, group="session",
                       title=f"{args.root.name} · {since_desc}"),
        encoding="utf-8")
    brief_path = out_dir / "brief.md"
    from .brief import write_brief
    write_brief(curated_list, args.root, brief_path, lex=lex,
                lang=args.lang, signals=_signals_payload(args.root, lex))

    noisy = len(interactions) - len(curated_list)
    print(_("Interactions: {total} (curated: {kept}, marked noisy: {noisy}) "
            "· Sessions: {sessions}").format(
        total=len(interactions), kept=len(curated_list), noisy=noisy,
        sessions=len({m.get("session_id") for m in interactions})))
    print()
    print(_("Interactions: {path}").format(
        path=(_interactions_path(args.root)).resolve()))
    print(_("Dossier: {path}").format(path=(out_dir / "dossier.md").resolve()))
    print(_("Brief:   {path}").format(path=brief_path.resolve()))
    return 0


# ------------------------------------------------------------------- dossier


def run_dossier(argv: list[str]) -> int:
    p = argparse.ArgumentParser(
        prog="chow dossier",
        description=_("Regenerate/print the curated material "
                      "(group by session or flat by recency)."))
    p.add_argument("--root", type=Path, default=None)
    p.add_argument("--json", type=Path, default=None,
                   help=_("input interactions.json (default: <root>/.chow/interactions.json)"))
    p.add_argument("--group", choices=["session", "score"], default="session",
                   help=_("grouping: by session (context) or flat (default: session)"))
    p.add_argument("--stdout", action="store_true",
                   help=_("print to stdout instead of writing dossier.md"))
    p.add_argument("--lang", choices=["auto", "pt", "en"], default="auto")
    args = p.parse_args(argv)
    set_lang(args.lang)
    root = _resolve_root(args.root)
    src = args.json or _interactions_path(root)
    if not src.is_file():
        p.error(f"{src} {_('does not exist — run')} 'chow' {_('first.')}")
    interactions, _meta = load_interactions(src)
    text = render_dossier(curated(interactions), group=args.group,
                          title=f"{root.name}")
    if args.stdout:
        sys.stdout.write(text)
        return 0
    out = root / ".chow" / "dossier.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    print(_("Dossier written: {path}").format(path=out.resolve()))
    return 0


# -------------------------------------------------------------------- digest


def run_digest(argv: list[str]) -> int:
    p = argparse.ArgumentParser(
        prog="chow digest",
        description=_("Context onboarding for a session in a repo: recent curated "
                      "decisions, rules already adopted (AGENTS.md) and stack "
                      "neighbours. Print or write digest.md."))
    p.add_argument("repo", nargs="?", default=None,
                   help=_("repo key to focus (default: whole root scope; '.' = root)"))
    p.add_argument("--root", type=Path, default=None)
    p.add_argument("--json", type=Path, default=None,
                   help=_("input interactions.json"))
    p.add_argument("--since", type=int, default=None,
                   help=_("only interactions from the last N days"))
    p.add_argument("--max", type=int, default=15,
                   help=_("max decisions embedded (default: 15)"))
    p.add_argument("--stdout", action="store_true")
    p.add_argument("--lang", choices=["auto", "pt", "en"], default="auto")
    args = p.parse_args(argv)
    set_lang(args.lang)
    root = _resolve_root(args.root)
    src = args.json or _interactions_path(root)
    if not src.is_file():
        p.error(f"{src} {_('does not exist — run')} 'chow' {_('first.')}")
    interactions, _meta = load_interactions(src)
    text = render_digest(interactions, root, repo=args.repo,
                         since_days=args.since, max_decisions=args.max)
    if args.stdout:
        sys.stdout.write(text)
        return 0
    name = (args.repo or "").strip(".") or "root"
    out = root / ".chow" / f"digest-{name}.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    print(_("Digest written: {path}").format(path=out.resolve()))
    return 0


# --------------------------------------------------------------------- brief


def run_brief(argv: list[str]) -> int:
    p = argparse.ArgumentParser(
        prog="chow brief",
        description=_("Regenerate/print the judgment handoff: organic task, "
                      "taxonomy (doc/agentic/harness/code), dossier and optional "
                      "signals."),
    )
    p.add_argument("--root", type=Path, default=None)
    p.add_argument("--json", type=Path, default=None,
                   help=_("input interactions.json"))
    p.add_argument("--group", choices=["session", "score"], default="session")
    p.add_argument("--dossier", type=int, default=40,
                   help=_("max interactions embedded in the dossier (default: 40)"))
    p.add_argument("--stdout", action="store_true")
    p.add_argument("--lang", choices=["auto", "pt", "en"], default="auto")
    args = p.parse_args(argv)
    set_lang(args.lang)
    root = _resolve_root(args.root)
    src = args.json or _interactions_path(root)
    if not src.is_file():
        p.error(f"{src} {_('does not exist — run')} 'chow' {_('first.')}")
    interactions, _meta = load_interactions(src)
    lex = load_lexicon(discover_lexicon_paths(root, None))
    text = render_brief(curated(interactions), root, lex=lex,
                        group=args.group, dossier_cap=args.dossier,
                        signals=_signals_payload(root, lex))
    if args.stdout:
        sys.stdout.write(text)
        return 0
    out = root / ".chow" / "brief.md"
    out.write_text(text, encoding="utf-8")
    print(_("Brief written: {path}").format(path=out.resolve()))
    return 0


# ------------------------------------------------------------------ evidence


def run_evidence(argv: list[str]) -> int:
    p = argparse.ArgumentParser(
        prog="chow evidence",
        description=_("Filterable evidence table (csv/tsv) — scores interactions "
                      "with the signal layer; cite evidence by `id`."),
    )
    p.add_argument("--root", type=Path, default=None)
    p.add_argument("--json", type=Path, default=None,
                   help=_("input interactions.json"))
    p.add_argument("--format", choices=["csv", "tsv"], default="csv")
    p.add_argument("--theme", type=str, default=None,
                   help=_("only candidates of these themes (comma-separated)"))
    p.add_argument("--repo", type=str, default=None,
                   help=_("only candidates of these repos (comma-separated)"))
    p.add_argument("--min-score", type=float, default=2.0,
                   help=_("min complaint_score (default: 2)"))
    p.add_argument("--limit", type=int, default=0, help=_("max rows (0 = all)"))
    p.add_argument("--out", type=Path, default=None,
                   help=_("write to file instead of stdout"))
    p.add_argument("--lang", choices=["auto", "pt", "en"], default="auto")
    args = p.parse_args(argv)
    set_lang(args.lang)
    root = _resolve_root(args.root)
    src = args.json or _interactions_path(root)
    if not src.is_file():
        p.error(f"{src} {_('does not exist — run')} 'chow' {_('first.')}")
    interactions, _meta = load_interactions(src)
    lex = load_lexicon(discover_lexicon_paths(root, None))
    scored = []
    for m in interactions:
        if m.get("noisy"):
            continue
        m.update(lex.score(m.get("text", "")))
        m["complaint_score"] = m.get("complaint_score", 0)
        if m["complaint_score"] >= args.min_score:
            scored.append(m)
    scored.sort(key=lambda m: (-m["complaint_score"], m.get("date", ""), m.get("id", "")))
    scored = filter_candidates(scored, theme=args.theme, repo=args.repo)
    if args.limit:
        scored = scored[:args.limit]
    text = render_evidence(scored, fmt=args.format)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text, encoding="utf-8")
        print(_("{n} evidence rows written to {path}").format(
            n=len(scored), path=args.out.resolve()))
    else:
        sys.stdout.write(text)
    return 0


# ------------------------------------------------------------------- signals


def run_signals(argv: list[str]) -> int:
    p = argparse.ArgumentParser(
        prog="chow signals",
        description=_("Optional heuristic layer (mine / discover / report). "
                      "Signals are leads, not judgment — never part of the "
                      "default path."),
    )
    sub = p.add_subparsers(dest="mode", required=True, metavar="mode")

    sp_mine = sub.add_parser("mine", help=_("mine rules from classified interactions"))
    sp_mine.add_argument("--root", type=Path, default=None)
    sp_mine.add_argument("--strong", type=float, default=6.0)
    sp_mine.add_argument("--min-support", type=int, default=4)
    sp_mine.add_argument("--min-lift", type=float, default=2.0)
    sp_mine.add_argument("--max-per-theme", type=int, default=12)
    sp_mine.add_argument("--max-complaint", type=int, default=12)

    sp_disc = sub.add_parser("discover", help=_("propose new themes from the "
                                                "unclassified pool (preview by default)"))
    sp_disc.add_argument("--root", type=Path, default=None)
    sp_disc.add_argument("--append", action="store_true")
    sp_disc.add_argument("--overwrite", action="store_true")
    sp_disc.add_argument("--into", type=Path, default=None)
    sp_disc.add_argument("--min-support", type=int, default=4)
    sp_disc.add_argument("--max-themes", type=int, default=5)
    sp_disc.add_argument("--min-score", type=float, default=0.0)
    sp_disc.add_argument("--top", type=int, default=8)

    sp_rep = sub.add_parser("report", help=_("theme-ranked report + signals.json"))
    sp_rep.add_argument("--root", type=Path, default=None)
    sp_rep.add_argument("--top", type=int, default=10)

    args = p.parse_args(argv)
    root = _resolve_root(args.root)
    src = _interactions_path(root)
    if not src.is_file():
        p.error(f"{src} {_('does not exist — run')} 'chow' {_('first.')}")
    interactions, _meta = load_interactions(src)
    lex = load_lexicon(discover_lexicon_paths(root, None))

    if args.mode == "mine":
        # score tudo (signals), mina as classificadas
        scored = []
        for m in interactions:
            if m.get("noisy"):
                continue
            m.update(lex.score(m.get("text", "")))
            scored.append(m)
        params = f"--strong {args.strong}, --min-support {args.min_support}, " \
                 f"--min-lift {args.min_lift}"
        toml_text, summary = mine_lexicon(scored, lex,
                                          threshold=2.0, strong=args.strong,
                                          min_support=args.min_support,
                                          min_lift=args.min_lift,
                                          max_per_theme=args.max_per_theme,
                                          max_complaint=args.max_complaint,
                                          params_desc=params)
        out = root / ".chow" / "lexicon.generated.toml"
        out.write_text(toml_text, encoding="utf-8")
        print(_("Mined messages: {n}").format(n=len(scored)))
        print(_("Proposed rules: {n}").format(n=sum(summary.values())))
        for name, count in sorted(summary.items(), key=lambda kv: -kv[1]):
            print(f"  {name}: {count}")
        print(_("Mined lexicon: {}").format(out.resolve()))
        return 0

    if args.mode == "discover":
        scored = []
        for m in interactions:
            if m.get("noisy"):
                continue
            m.update(lex.score(m.get("text", "")))
            scored.append(m)
        pool = [m for m in scored
                if not m.get("top_theme") and m.get("complaint_score", 0) >= args.min_score]
        proposals, summary = discover_themes(
            pool, [m["text"] for m in scored], lex,
            min_support=args.min_support, max_themes=args.max_themes,
            max_rules=args.top)
        params = (f"min-support={args.min_support}, max-themes={args.max_themes}")
        text = render_discovery(proposals, summary, params)
        covered = summary.get("covered", 0)
        print(_("{n} themes proposed covering {m} of {total} pool messages "
                "({pct}%).").format(
            n=len(proposals), m=covered, total=summary.get("pool", len(pool)),
            pct=round(100 * covered / summary["pool"]) if summary.get("pool") else 0))
        for prop in proposals:
            print(f"  {prop['name']}: {prop['count']} {_('messages')}")
        target = args.into or (root / ".chow" / "lexicon.generated.toml")
        if not args.append and not args.overwrite:
            sys.stdout.write(text)
            return 0
        existing_patterns = []
        if target.is_file():
            try:
                tdata = json.loads(json.dumps(
                    __import__("tomllib").loads(target.read_text(encoding="utf-8"))))
                for t in tdata.get("theme", []):
                    for r in t.get("rules", []):
                        existing_patterns.append(re.compile(r["pattern"], re.IGNORECASE))
            except Exception:
                pass
        kept = []
        n_new = 0
        for prop in proposals:
            new_rules = [r for r in prop["rules"]
                         if not any(pat.search(r[0]) for pat in existing_patterns)]
            if not new_rules:
                continue
            kept.append({**prop, "rules": new_rules})
            n_new += len(new_rules)
        if not kept:
            print(_("Nothing new to add — all discovered rules already exist "
                    "in {path}.").format(path=target.resolve()))
            return 0
        text = render_discovery(kept, summary, params, header=False)
        mode = "a" if args.append else "w"
        pre = "\\n" if (args.append and target.is_file() and target.stat().st_size) else ""
        with target.open(mode, encoding="utf-8") as fh:
            if pre:
                fh.write("\n")
            fh.write(text)
        print(_("Appended {n} rules for {t} themes into {path}").format(
            n=n_new, t=len(kept), path=target.resolve()) if args.append
            else _("Overwrote {path} with {n} discovered themes.").format(
                path=target.resolve(), n=len(kept)))
        return 0

    # report
    scored = []
    for m in interactions:
        if m.get("noisy"):
            continue
        m.update(lex.score(m.get("text", "")))
        scored.append(m)
    candidates = [m for m in scored if m.get("complaint_score", 0) >= 2.0]
    candidates.sort(key=lambda m: (-m["complaint_score"], -m.get("time_ms", 0)))
    out_dir = root / ".chow"
    out_dir.mkdir(parents=True, exist_ok=True)
    report = render_markdown(scored, candidates, resolve_scope(root, []),
                             {"since_desc": "all curated", "sources": ["signals"],
                              "exclude": [], "threshold": 2.0,
                              "top": args.top, "n_sessions":
                                  len({m.get("session_id") for m in scored})},
                             lex=lex)
    (out_dir / "signals-report.md").write_text(report, encoding="utf-8")
    write_json(out_dir / "signals.json", scored, candidates)
    write_candidates(out_dir / "candidates.csv", candidates)
    print(_("Signals report: {path}").format(
        path=(out_dir / "signals-report.md").resolve()))
    print(_("Candidates: {n} (brief now embeds the signals section)").format(
        n=len(candidates)))
    return 0


# ------------------------------------------------------------------ utilities


def run_init(argv: list[str]) -> int:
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


def run_agents_doc(argv: list[str]) -> int:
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
    p = argparse.ArgumentParser(
        prog="chow clean",
        description=_("Remove the artifacts generated by chow (<root>/.chow/)."),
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
            resdir.rmdir()
            print(_("empty directory removed: {path}").format(path=resdir))
        except OSError:
            pass
    return 0


def _uv_receipt_source() -> str | None:
    receipt = Path.home() / ".local/share/uv/tools/dogchow/uv-receipt.toml"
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
    exe = Path(sys.argv[0]).resolve()
    s = str(exe)
    if ".local/share/uv/tools" in s:
        return "uv", None
    if "pipx" in s and "venvs" in s:
        return "pipx", None
    if ".venv" in exe.parts:
        project = exe.parents[2]
        if (project / "pyproject.toml").is_file() and (project / "chow").is_dir():
            return "source", project
    return "unknown", None


def _run_stream(cmd: list[str]) -> int:
    print(f"$ {' '.join(cmd)}")
    return subprocess.run(cmd).returncode


def run_upgrade(argv: list[str]) -> int:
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
    else:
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

    which = shutil.which("chow")
    if which:
        subprocess.run([which, "--version"])
    return 0


def build_parser() -> argparse.ArgumentParser:
    epilog_lines = [_("commands:")]
    epilog_lines += [f"  {name:<13} {_(help_)}" for name, help_ in SUBCOMMANDS.items()]
    epilog_lines += ["", _("Run `chow <command> --help` for details on each command. "
                          "With no command, `chow` curates: interactions.json + "
                          "dossier.md + brief.md.")]
    p = argparse.ArgumentParser(
        prog="chow",
        description=_("Dogfooding for AI agents: curates your real agentic "
                      "interactions (user + agent reply + actions) into a "
                      "self-contained dossier — the judgment of what becomes "
                      "rule, agent instruction, harness config or code is "
                      "organic (no heuristics)."),
        epilog="\n".join(epilog_lines),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("--version", action="version",
                   version=f"chow {__version__}")
    _add_analysis_args(p)
    p.add_argument("subcommand", nargs="?", choices=list(SUBCOMMANDS),
                   metavar="command", help=_("subcommand to run (see list above); "
                                             "omitting it curates"))
    return p


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    set_lang("auto")  # help já sai no idioma do ambiente
    if argv and argv[0] in SUBCOMMANDS:
        return {
            "dossier": run_dossier,
            "digest": run_digest,
            "brief": run_brief,
            "evidence": run_evidence,
            "signals": run_signals,
            "init": run_init,
            "init-agents": run_agents_doc,
            "clean": run_clean,
            "upgrade": run_upgrade,
        }[argv[0]](argv[1:])

    args = build_parser().parse_args(argv)
    return run_curate(args)


if __name__ == "__main__":
    sys.exit(main())
