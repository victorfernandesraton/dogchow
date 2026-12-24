"""CLI do chow — dogfooding your agent sessions.

Pipeline default (sem subcomando): curar — extrair interações (user + reply +
ações do agente), marcar ruído e gravar ``<root>/.chow/``: interactions.json,
dossier.md e report.md (o documento único de julgamento orgânico).
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tomllib
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from . import __version__
from .agentsdoc import inject as inject_agents_doc
from .agentsdoc import render_snippet
from .brief import ReportOptions, render_report, write_report
from .claude import extract_claude
from .dossier import render_digest
from .evidence import (
    filter_candidates,
    make_id,
)
from .evidence import render as render_evidence
from .i18n import _, set_lang
from .interactions import (
    curated,
    load_interactions,
    load_state,
    mark_noise,
    merge_interactions,
    write_interactions,
    write_state,
)
from .lexicon import (
    discover_lexicon_paths,
    init_lexicon,
    load_lexicon,
)
from .log import logged, operation, setup_logging, summary, timing
from .opencode import _active_session_ids, _Scope, extract_opencode
from .scope import (
    describe_context,
    git_toplevel,
    normalize_directory,
    resolve_scope,
)

ARTIFACTS = ("interactions.json", "report.md", "state.json")

SUBCOMMANDS: dict[str, str] = {
    "report": "regenerate/print report.md (the single judgment document)",
    "digest": "context onboarding for a repo "
    "(rules, recent decisions, neighbours)",
    "evidence": "filterable evidence table (csv/tsv)",
    "init": "copy the bundled lexicon.toml for editing",
    "init-agents": "document chow in the project's AGENTS.md (idempotent)",
    "clean": "remove chow artifacts (.chow/)",
    "upgrade": "self-update (uv tool / pipx / local source)",
}


def parse_since(value: str) -> tuple[int, str]:
    """Aceita '90d', '12w', '6m', '1y' ou 'YYYY-MM-DD'.
    Retorna (cutoff_ms, descrição)."""
    value = value.strip().lower()
    m = re.fullmatch(r"(\d+)\s*(d|w|m|y)", value)
    if m:
        n, unit = int(m.group(1)), m.group(2)
        delta = {
            "d": timedelta(days=n),
            "w": timedelta(weeks=n),
            "m": timedelta(days=n * 30),
            "y": timedelta(days=n * 365),
        }[unit]
        dt = datetime.now().astimezone() - delta
        return int(dt.timestamp() * 1000), f"{n}{unit} ({dt:%Y-%m-%d})"
    try:
        dt = datetime.fromisoformat(value)
        return int(dt.timestamp() * 1000), value
    except ValueError:
        msg = _(
            "invalid --since: {value!r} "
            "(use '90d', '12w', '6m', '1y' or YYYY-MM-DD)",
        ).format(
            value=value,
        )
        raise argparse.ArgumentTypeError(msg) from None


def _resolve_root(explicit: Path | None) -> Path:
    if explicit is not None:
        return explicit.expanduser().resolve()
    return git_toplevel(Path.cwd()) or Path.cwd().resolve()


def _verbose_parent() -> argparse.ArgumentParser:
    """Parser pai com --verbose — reusado por todos os subcomandos."""
    p = argparse.ArgumentParser(add_help=False)
    p.add_argument(
        "--verbose",
        action="store_true",
        help=_(
            "verbose log to stderr: startup time and per-operation timings "
            "(also CHOW_VERBOSE=1)",
        ),
    )
    return p


def _add_analysis_args(p: argparse.ArgumentParser) -> None:
    p.add_argument(
        "--root",
        type=Path,
        default=None,
        help=_(
            "project root to analyze (default: git toplevel of cwd; "
            "artifacts go to <root>/.chow/)",
        ),
    )
    p.add_argument(
        "--since",
        type=str,
        default="90d",
        help=_("window: '90d', '12w', '6m', '1y' or YYYY-MM-DD (default: 90d)"),
    )
    p.add_argument(
        "--source",
        choices=["opencode", "claude", "both"],
        default="both",
        help=_("session sources (default: both)"),
    )
    p.add_argument(
        "--exclude",
        type=str,
        default="app,metrics-hub",
        help=_("excluded repos, comma-separated (default: app,metrics-hub)"),
    )
    p.add_argument(
        "--workers",
        type=int,
        default=None,
        help=_(
            "workers do pool de scoring "
            "(default: $CHOW_WORKERS ou automático; 1 = sem pool)",
        ),
    )
    p.add_argument(
        "--verbose",
        action="store_true",
        help=_(
            "verbose log to stderr: startup time and per-operation timings "
            "(also CHOW_VERBOSE=1)",
        ),
    )
    p.add_argument(
        "--full",
        action="store_true",
        help=_(
            "full harvest: ignore the incremental watermark and re-extract "
            "the whole window (--since)",
        ),
    )
    p.add_argument(
        "--lang",
        choices=["auto", "pt", "en"],
        default="auto",
        help=_(
            "language of generated artifacts "
            "(default: auto = system locale, via gettext)",
        ),
    )
    p.add_argument(
        "--db",
        type=Path,
        default=None,
        help=_(
            "OpenCode DB path (default: $OPENCODE_DB or "
            "~/.local/share/opencode/opencode.db)",
        ),
    )
    p.add_argument(
        "--claude-dir",
        type=Path,
        default=None,
        help=_(
            "Claude Code projects dir "
            "(default: $CLAUDE_PROJECTS or ~/.claude/projects)",
        ),
    )
    p.add_argument(
        "--lexicon",
        type=Path,
        default=None,
        help=_(
            "TOML lexicon to extend/override (on top of: package, "
            "~/.config/chow/ and <root>/.chow.toml)",
        ),
    )


def _extract_messages(
    args,
    scope,
    cutoff_ms: int,
    sources: list[str],
) -> list[dict]:
    raw: list[dict] = []
    if "opencode" in sources:
        db = (
            args.db
            or Path(
                os.environ.get(
                    "OPENCODE_DB",
                    "~/.local/share/opencode/opencode.db",
                ),
            ).expanduser()
        )
        raw.extend(extract_opencode(str(scope.root), cutoff_ms, db))
    if "claude" in sources:
        cdir = args.claude_dir or (
            Path(os.environ["CLAUDE_PROJECTS"])
            if os.environ.get("CLAUDE_PROJECTS")
            else Path("~/.claude/projects").expanduser()
        )
        raw.extend(extract_claude(str(scope.root), cutoff_ms, cdir))
    return raw


def _prepare(args):
    """Resolve root/escopo/léxico comuns a todos os caminhos."""
    args.root = _resolve_root(args.root)
    cutoff_ms, since_desc = parse_since(args.since)
    exclude = [e.strip() for e in args.exclude.split(",") if e.strip()]
    sources = {
        "both": ["opencode", "claude"],
        "opencode": ["opencode"],
        "claude": ["claude"],
    }[args.source]
    scope = resolve_scope(args.root, exclude)
    lex = load_lexicon(
        discover_lexicon_paths(args.root, getattr(args, "lexicon", None)),
    )
    return cutoff_ms, since_desc, exclude, sources, scope, lex


def _interactions_path(root: Path) -> Path:
    return root / ".chow" / "interactions.json"


@dataclass
class CurateOptions:
    """Parâmetros de uma colheita (janela, fontes, escopo incremental)."""

    cutoff_ms: int
    sources: list[str]
    only_sessions: set[str] | None = None


def _curate(
    args,
    scope,
    lex,
    opts: CurateOptions,
) -> list[dict]:
    cutoff_ms = opts.cutoff_ms
    sources = opts.sources
    only_sessions = opts.only_sessions
    raw = []
    if only_sessions is not None:
        # incremental: opencode entra SOMENTE pelas sessões ativas —
        # set VAZIO = nada a extrair (não degradar para extração total)
        if only_sessions and "opencode" in sources:
            db = (
                args.db
                or Path(
                    os.environ.get(
                        "OPENCODE_DB",
                        "~/.local/share/opencode/opencode.db",
                    ),
                ).expanduser()
            )
            raw.extend(
                extract_opencode(
                    str(scope.root),
                    cutoff_ms,
                    db,
                    only_sessions=only_sessions,
                ),
            )
        sources = [src for src in sources if src != "opencode"]
    raw.extend(_extract_messages(args, scope, cutoff_ms, sources))
    with operation(
        "normalize scope + ids",
        detail=f"{len(raw)} raw interactions",
    ):
        for m in raw:
            repo = normalize_directory(m["directory"], scope)
            m["repo"] = repo if repo is not None else "."
            m["id"] = make_id(m)
        mark_noise(raw, lex)
    noisy = sum(1 for m in raw if m.get("noisy"))
    timing(f"noise-marked {noisy} of {len(raw)}")
    return [m for m in raw if m.get("repo") is not None]


@logged("curate")
def run_curate(args) -> int:
    timing("startup")
    cutoff_ms, since_desc, _exclude, sources, scope, lex = _prepare(args)
    timing("prepared (scope + lexicon loaded)")
    print(_("Context: {}").format(describe_context(scope)))

    out_dir = args.root / ".chow"
    out_dir.mkdir(parents=True, exist_ok=True)
    state = load_state(args.root)
    existing: list[dict] = []
    incremental = (
        not args.full
        and state is not None
        and _interactions_path(args.root).is_file()
    )

    if incremental:
        existing, _meta = load_interactions(_interactions_path(args.root))
        # delta: re-extrai as sessões ATIVAS desde a última colheita
        # (interações antigas podem ter ganhado reply/actions)
        active = _active_sessions(args, scope, sources, state)
        opts = CurateOptions(cutoff_ms=0, sources=sources, only_sessions=active)
        fresh = _curate(args, scope, lex, opts)
        interactions, replaced = merge_interactions(existing, fresh)
        mode_desc = _(
            "incremental (active sessions: {n}, replaced: {r})",
        ).format(
            n=len(active),
            r=replaced,
        )
    else:
        c_opts = CurateOptions(cutoff_ms=cutoff_ms, sources=sources)
        interactions = _curate(args, scope, lex, c_opts)
        mode_desc = _("full (window: {w})").format(w=since_desc)

    write_interactions(
        _interactions_path(args.root),
        interactions,
        scope,
        since_desc,
    )

    curated_list = curated(interactions)
    report_path = out_dir / "report.md"
    window = (
        f"{args.root.name} · {since_desc}"
        if not incremental
        else f"{args.root.name} · {mode_desc}"
    )
    options = ReportOptions(lang=args.lang, title=window)
    options.lex_paths = discover_lexicon_paths(
        args.root,
        getattr(args, "lexicon", None),
    )
    write_report(curated_list, args.root, report_path, lex=lex, options=options)
    timing("report rendered")
    write_state(args.root, int(datetime.now().astimezone().timestamp() * 1000))

    noisy = len(interactions) - len(curated_list)
    print(
        _(
            "Interactions: {total} (curated: {kept}, marked noisy: {noisy}) "
            "· Sessions: {sessions}",
        ).format(
            total=len(interactions),
            kept=len(curated_list),
            noisy=noisy,
            sessions=len({m.get("session_id") for m in interactions}),
        ),
    )
    print(_("Harvest mode: {mode}").format(mode=mode_desc))
    print()
    print(_("Report: {path}").format(path=report_path.resolve()))
    print(
        _("Data:    {path}").format(
            path=(_interactions_path(args.root)).resolve(),
        ),
    )
    summary()
    return 0


def _active_sessions(args, scope, sources: list[str], state: dict) -> set[str]:
    """Sessões do OpenCode com atividade >= última colheita
    (vazio = só claude)."""
    active: set[str] = set()
    if "opencode" not in sources:
        return active
    db = (
        args.db
        or Path(
            os.environ.get(
                "OPENCODE_DB",
                "~/.local/share/opencode/opencode.db",
            ),
        ).expanduser()
    )
    if not db.is_file():
        return active
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        probe = _Scope(
            root=str(scope.root),
            cutoff_ms=int(state["last_harvest_ms"]),
        )
        active = _active_session_ids(conn, probe)
    finally:
        conn.close()
    return active


# ------------------------------------------------------------------- dossier


@logged("report")
def run_report(argv: list[str]) -> int:
    p = argparse.ArgumentParser(
        prog="chow report",
        parents=[_verbose_parent()],
        description=_(
            "Regenerate/print report.md — the single judgment "
            "document (task, taxonomy, interactions).",
        ),
    )
    p.add_argument("--root", type=Path, default=None)
    p.add_argument(
        "--json",
        type=Path,
        default=None,
        help=_(
            "input interactions.json (default: <root>/.chow/interactions.json)",
        ),
    )
    p.add_argument(
        "--group",
        choices=["session", "score"],
        default="session",
        help=_("interactions grouped by session or flat (default: session)"),
    )
    p.add_argument(
        "--dossier",
        type=int,
        default=40,
        help=_("max interactions embedded (default: 40)"),
    )
    p.add_argument(
        "--stdout",
        action="store_true",
        help=_("print to stdout instead of writing report.md"),
    )
    p.add_argument("--lang", choices=["auto", "pt", "en"], default="auto")
    args = p.parse_args(argv)
    set_lang(args.lang)
    root = _resolve_root(args.root)
    src = args.json or _interactions_path(root)
    if not src.is_file():
        p.error(f"{src} {_('does not exist — run')} 'chow' {_('first.')}")
    interactions, _meta = load_interactions(src)
    lex = load_lexicon(discover_lexicon_paths(root, None))
    options = ReportOptions(
        lang=args.lang,
        group=args.group,
        dossier_cap=args.dossier,
    )
    text = render_report(curated(interactions), root, lex=lex, options=options)
    if args.stdout:
        sys.stdout.write(text)
        return 0
    out = root / ".chow" / "report.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    print(_("Report written: {path}").format(path=out.resolve()))
    return 0


@logged("digest")
def run_digest(argv: list[str]) -> int:
    p = argparse.ArgumentParser(
        prog="chow digest",
        parents=[_verbose_parent()],
        description=_(
            "Context onboarding for a session in a repo: recent curated "
            "decisions, rules already adopted (AGENTS.md) and stack "
            "neighbours. Print or write digest.md.",
        ),
    )
    p.add_argument(
        "repo",
        nargs="?",
        default=None,
        help=_("repo key to focus (default: whole root scope; '.' = root)"),
    )
    p.add_argument("--root", type=Path, default=None)
    p.add_argument(
        "--json",
        type=Path,
        default=None,
        help=_("input interactions.json"),
    )
    p.add_argument(
        "--since",
        type=int,
        default=None,
        help=_("only interactions from the last N days"),
    )
    p.add_argument(
        "--max",
        type=int,
        default=15,
        help=_("max decisions embedded (default: 15)"),
    )
    p.add_argument("--stdout", action="store_true")
    p.add_argument("--lang", choices=["auto", "pt", "en"], default="auto")
    args = p.parse_args(argv)
    set_lang(args.lang)
    root = _resolve_root(args.root)
    src = args.json or _interactions_path(root)
    if not src.is_file():
        p.error(f"{src} {_('does not exist — run')} 'chow' {_('first.')}")
    with operation("load interactions.json"):
        interactions, _meta = load_interactions(src)
    text = render_digest(
        interactions,
        root,
        repo=args.repo,
        since_days=args.since,
        max_decisions=args.max,
    )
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


@logged("evidence")
def run_evidence(argv: list[str]) -> int:
    p = argparse.ArgumentParser(
        prog="chow evidence",
        parents=[_verbose_parent()],
        description=_(
            "Filterable evidence table (csv/tsv) — scores interactions "
            "with the signal layer; cite evidence by `id`.",
        ),
    )
    p.add_argument("--root", type=Path, default=None)
    p.add_argument(
        "--json",
        type=Path,
        default=None,
        help=_("input interactions.json"),
    )
    p.add_argument("--format", choices=["csv", "tsv"], default="csv")
    p.add_argument(
        "--theme",
        type=str,
        default=None,
        help=_("only candidates of these themes (comma-separated)"),
    )
    p.add_argument(
        "--repo",
        type=str,
        default=None,
        help=_("only candidates of these repos (comma-separated)"),
    )
    p.add_argument(
        "--min-score",
        type=float,
        default=2.0,
        help=_("min complaint_score (default: 2)"),
    )
    p.add_argument("--limit", type=int, default=0, help=_("max rows (0 = all)"))
    p.add_argument(
        "--out",
        type=Path,
        default=None,
        help=_("write to file instead of stdout"),
    )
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
    scored.sort(
        key=lambda m: (
            -m["complaint_score"],
            m.get("date", ""),
            m.get("id", ""),
        ),
    )
    scored = filter_candidates(scored, theme=args.theme, repo=args.repo)
    if args.limit:
        scored = scored[: args.limit]
    text = render_evidence(scored, fmt=args.format)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text, encoding="utf-8")
        print(
            _("{n} evidence rows written to {path}").format(
                n=len(scored),
                path=args.out.resolve(),
            ),
        )
    else:
        sys.stdout.write(text)
    return 0


def run_init(argv: list[str]) -> int:
    p = argparse.ArgumentParser(
        prog="chow init",
        parents=[_verbose_parent()],
        description=_("Copy the bundled lexicon.toml for editing."),
    )
    p.add_argument(
        "out",
        nargs="?",
        default="lexicon.toml",
        help=_("where to write (default: ./lexicon.toml)"),
    )
    args = p.parse_args(argv)
    out = Path(args.out)
    if out.exists():
        p.error(f"{out} {_('already exists — remove it first.')}")
    init_lexicon(out)
    print(_("Default lexicon copied to {}").format(out.resolve()))
    print(_("Edit the rules and run with --lexicon {}").format(out))
    return 0


@logged("init-agents")
def run_agents_doc(argv: list[str]) -> int:
    p = argparse.ArgumentParser(
        prog="chow init-agents",
        parents=[_verbose_parent()],
        description=_(
            "Insert/update (idempotently, between markers) a block "
            "documenting chow in the project's AGENTS.md.",
        ),
    )
    p.add_argument("--root", type=Path, default=None)
    p.add_argument(
        "--file",
        type=Path,
        default=None,
        help=_("target file (default: <root>/AGENTS.md)"),
    )
    p.add_argument("--lang", choices=["auto", "pt", "en"], default="auto")
    p.add_argument(
        "--dry-run",
        action="store_true",
        help=_("show the block without writing"),
    )
    args = p.parse_args(argv)
    set_lang(args.lang)
    root = _resolve_root(args.root)
    target = args.file or (root / "AGENTS.md")
    if args.dry_run:
        print(render_snippet(root), end="")
        print(f"[dry-run] {_('target')}: {target}")
        return 0
    created, _snippet = inject_agents_doc(root, target)
    print(
        _("{}: {}").format(
            _("created") if created else _("updated"),
            target.resolve(),
        ),
    )
    print(
        _(
            "Block between <!-- chow:start --> and <!-- chow:end --> "
            "(idempotent).",
        ),
    )
    return 0


@logged("clean")
def run_clean(argv: list[str]) -> int:
    p = argparse.ArgumentParser(
        prog="chow clean",
        parents=[_verbose_parent()],
        description=_(
            "Remove the artifacts generated by chow (<root>/.chow/).",
        ),
    )
    p.add_argument(
        "--root",
        type=Path,
        default=None,
        help=_("project root (default: git toplevel of cwd)"),
    )
    p.add_argument(
        "--dry-run",
        action="store_true",
        help=_("only show what would be removed"),
    )
    args = p.parse_args(argv)
    root = _resolve_root(args.root)
    resdir = root / ".chow"
    targets = [f for f in (resdir / name for name in ARTIFACTS) if f.is_file()]
    if not targets:
        print(_("Nothing to clean in {path}").format(path=resdir))
        return 0
    for f in targets:
        print(
            ("{}: {}").format(
                _("[dry-run] would remove") if args.dry_run else _("removed"),
                f,
            ),
        )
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
        if (project / "pyproject.toml").is_file() and (
            project / "chow"
        ).is_dir():
            return "source", project
    return "unknown", None


def _run_stream(cmd: list[str]) -> int:
    print(f"$ {' '.join(cmd)}")
    return subprocess.run(cmd, check=False).returncode


def run_upgrade(argv: list[str]) -> int:
    p = argparse.ArgumentParser(
        prog="chow upgrade",
        parents=[_verbose_parent()],
        description=_(
            "Update chow itself (detects whether it was installed via "
            "uv tool, pipx or is running from its own repo).",
        ),
    )
    p.add_argument(
        "--check",
        action="store_true",
        help=_("only show the install method and current version"),
    )
    args = p.parse_args(argv)
    return _upgrade(args)


def _print_install_method(method: str, project: Path | None) -> int:
    print(_("Current version: chow {v}").format(v=__version__))
    if method == "uv":
        print(_("Install method: uv tool install dogchow"))
    elif method == "pipx":
        print(_("Install method: pipx install dogchow"))
    elif method == "source":
        print(
            _("Install method: local source ({project})").format(
                project=project,
            ),
        )
    else:
        print(_("Install method: unknown"))
        print(
            _(
                "Update manually: uv tool upgrade dogchow "
                "| pipx upgrade dogchow",
            ),
        )
        return 1
    return 0


def _upgrade_uv() -> int:
    # uv tool upgrade só reinstala se a *versão* mudar; para código novo com
    # mesma versão, reinstala direto da fonte original (receipt)
    source = _uv_receipt_source()
    if source:
        rc = _run_stream(
            ["uv", "tool", "install", "--reinstall", "--force", source],
        )
    else:
        rc = _run_stream(["uv", "tool", "upgrade", "dogchow"])
    if rc != 0:
        print(_("Fallback: reinstall pointing at the current source:"))
        print("  uv tool install --reinstall dogchow <path-or-url>")
    return rc


def _upgrade_pipx() -> int:
    rc = _run_stream(["pipx", "upgrade", "dogchow"])
    if rc != 0:
        print(_("Fallback: pipx install --force dogchow <path-or-url>"))
    return rc


def _upgrade_source(project: Path) -> int:
    has_remote = (
        subprocess.run(
            ["git", "-C", str(project), "remote", "get-url", "origin"],
            capture_output=True,
            check=False,
        ).returncode
        == 0
    )
    if has_remote:
        rc = _run_stream(["git", "-C", str(project), "pull", "--ff-only"])
        if rc != 0:
            return rc
    return _run_stream(["uv", "sync", "--project", str(project)])


def _upgrade(args) -> int:
    method, project = _detect_install()
    rc = _print_install_method(method, project)
    if rc != 0:
        return rc
    if args.check:
        return 0
    if method == "uv":
        rc = _upgrade_uv()
    elif method == "pipx":
        rc = _upgrade_pipx()
    else:
        if project is None:
            return 1
        rc = _upgrade_source(project)
    if rc != 0:
        return rc
    which = shutil.which("chow")
    if which:
        subprocess.run([which, "--version"], check=False)
    return 0


def build_parser() -> argparse.ArgumentParser:
    epilog_lines = [_("commands:")]
    epilog_lines += [
        f"  {name:<13} {_(help_)}" for name, help_ in SUBCOMMANDS.items()
    ]
    epilog_lines += [
        "",
        _(
            "Run `chow <command> --help` for details on each command. "
            "With no command, `chow` curates: interactions.json + "
            "dossier.md + brief.md.",
        ),
    ]
    p = argparse.ArgumentParser(
        prog="chow",
        description=_(
            "Dogfooding for AI agents: curates your real agentic "
            "interactions (user + agent reply + actions) into a "
            "self-contained dossier — the judgment of what becomes "
            "rule, agent instruction, harness config or code is "
            "organic (no heuristics).",
        ),
        epilog="\n".join(epilog_lines),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("--version", action="version", version=f"chow {__version__}")
    _add_analysis_args(p)
    p.add_argument(
        "subcommand",
        nargs="?",
        choices=list(SUBCOMMANDS),
        metavar="command",
        help=_("subcommand to run (see list above); omitting it curates"),
    )
    return p


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    set_lang("auto")  # help já sai no idioma do ambiente
    if argv and argv[0] in SUBCOMMANDS:
        return {
            "report": run_report,
            "digest": run_digest,
            "evidence": run_evidence,
            "init": run_init,
            "init-agents": run_agents_doc,
            "clean": run_clean,
            "upgrade": run_upgrade,
        }[argv[0]](argv[1:])

    args = build_parser().parse_args(argv)
    return run_curate(args)


if __name__ == "__main__":
    sys.exit(main())
