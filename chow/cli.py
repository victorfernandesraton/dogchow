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
from .brief import render_brief
from .agentsdoc import inject as inject_agents_doc, render_snippet
from .claude import extract_claude
from .lexicon import (
    default_lexicon_path,
    discover_lexicon_paths,
    init_lexicon,
    load_lexicon,
)
from .mine import mine_lexicon
from .i18n import set_lang
from .evidence import filter_candidates, make_id, render as render_evidence, write_candidates
from .noise import is_noise
from .opencode import extract_opencode
from .report import render_markdown, write_json
from .scope import describe_context, git_toplevel, normalize_directory, resolve_scope

ARTIFACTS = ("report.md", "results.json", "candidates.csv", "lexicon.generated.toml", "brief.md")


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


def _resolve_root(explicit: Path | None) -> Path:
    if explicit is not None:
        return explicit.expanduser().resolve()
    return git_toplevel(Path.cwd()) or Path.cwd().resolve()


def _add_analysis_args(p: argparse.ArgumentParser, *, with_out: bool) -> None:
    p.add_argument("--root", type=Path, default=None,
                   help="raiz do projeto a analisar (default: toplevel do git do cwd; "
                        "os artefatos vão para <root>/.chow/)")
    p.add_argument("--since", type=str, default="90d",
                   help="janela: '90d', '12w', '6m', '1y' ou YYYY-MM-DD (default: 90d)")
    p.add_argument("--source", choices=["opencode", "claude", "both"], default="both",
                   help="fontes de sessão (default: both)")
    p.add_argument("--exclude", type=str, default="app,metrics-hub",
                   help="repos excluídos, separados por vírgula (default: app,metrics-hub)")
    p.add_argument("--threshold", type=float, default=2.0,
                   help="complaint_score mínimo para virar candidata (default: 2)")
    if with_out:
        p.add_argument("--top", type=int, default=10,
                       help="exemplos por tema no relatório (default: 10)")
        p.add_argument("--out", type=Path, default=None,
                       help="caminho do relatório Markdown (default: <root>/results/report.md)")
        p.add_argument("--json", type=Path, default=None,
                       help="caminho do JSON com todos os candidatos (default: <root>/results/results.json)")
    p.add_argument("--db", type=Path, default=None,
                   help="caminho do DB do OpenCode (default: $OPENCODE_DB ou "
                        "~/.local/share/opencode/opencode.db)")
    p.add_argument("--claude-dir", type=Path, default=None,
                   help="diretório de projetos do Claude Code (default: $CLAUDE_PROJECTS "
                        "ou ~/.claude/projects)")
    p.add_argument("--lexicon", type=Path, default=None,
                   help="léxico TOML para estender/override (além dos defaults: pacote, "
                        "~/.config/chow/ e <root>/.chow.toml)")
    p.add_argument("--lang", choices=["auto", "pt", "en"], default="auto",
                   help="idioma dos artefatos gerados — brief (default: auto = "
                        "locale do sistema; via gettext)")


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


def _score_messages(raw: list[dict], scope, lex, min_len: int = 15) -> tuple[list[dict], set[str]]:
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

    print(f"Sessões: {len(sessions)} | Mensagens mantidas: {len(kept)} | "
          f"Candidatas: {len(candidates)}")
    themes = Counter(m["top_theme"] for m in candidates if m["top_theme"])
    for theme, count in themes.most_common(8):
        print(f"  {theme}: {count}")
    print(f"\nRelatório: {out.resolve()}")
    print(f"JSON:      {json_path.resolve()}")


def run_init(argv: list[str]) -> int:
    """`chow init [caminho]` — copia o léxico default para editar."""
    p = argparse.ArgumentParser(prog="chow init",
                                description="Copia o lexicon.toml embutido para edição.")
    p.add_argument("out", nargs="?", default="lexicon.toml",
                   help="onde gravar (default: ./lexicon.toml)")
    args = p.parse_args(argv)
    out = Path(args.out)
    if out.exists():
        p.error(f"{out} já existe — remova antes.")
    init_lexicon(out)
    print(f"Léxico default copiado para {out.resolve()}\n"
          f"Edite as regras e rode com --lexicon {out}")
    return 0


def run_mine(argv: list[str]) -> int:
    """`chow mine` — gera/atualiza léxico a partir do histórico."""
    p = argparse.ArgumentParser(
        prog="chow mine",
        description="Minera o histórico de sessões e gera um léxico TOML de revisão "
        "(termos distintivos por tema + marcadores de reclamação, por lift).",
    )
    _add_analysis_args(p, with_out=False)
    p.add_argument("--strong", type=float, default=6.0,
                   help="score que define 'reclamação forte' p/ mineração de marcadores "
                        "(default: 6)")
    p.add_argument("--min-support", type=int, default=4,
                   help="mínimo de mensagens com o termo (default: 4)")
    p.add_argument("--min-lift", type=float, default=2.0,
                   help="lift mínimo (freq. no grupo ÷ global) (default: 2)")
    p.add_argument("--max-per-theme", type=int, default=12,
                   help="máximo de termos por tema (default: 12)")
    p.add_argument("--max-complaint", type=int, default=12,
                   help="máximo de marcadores de reclamação (default: 12)")
    p.add_argument("--out", type=Path, default=None,
                   help="saída do léxico minerado (default: <root>/results/lexicon.generated.toml)")
    args = p.parse_args(argv)
    args.root = _resolve_root(args.root)
    args.out = args.out or (args.root / ".chow" / "lexicon.generated.toml")

    cutoff_ms, since_desc = parse_since(args.since)
    exclude = [e.strip() for e in args.exclude.split(",") if e.strip()]
    scope = resolve_scope(args.root, exclude)
    print(f"Contexto: {describe_context(scope)}")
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

    print(f"Mensagens mineradas: {len(kept)}")
    print(f"Regras propostas: {sum(summary.values())}")
    for name, count in sorted(summary.items(), key=lambda kv: -kv[1]):
        print(f"  {name}: {count}")
    print(f"\nLéxico minerado: {args.out.resolve()}")
    print(f"Revise o arquivo e rode: chow --root {args.root} "
          f"--lexicon {args.out}")
    return 0


def run_update(argv: list[str]) -> int:
    """`chow update` — mineia o léxico do histórico e regenera tudo em um passo."""
    p = argparse.ArgumentParser(
        prog="chow update",
        description="Atualiza tudo: minera o léxico do histórico e regenera o relatório "
        "usando base + léxico minerado (extração única).",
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
    print(f"Contexto: {describe_context(scope)}")

    # extração única
    lex_base = load_lexicon(discover_lexicon_paths(args.root, None))
    raw = _extract_messages(args, scope, cutoff_ms, sources)

    # passo 1: minera o léxico
    kept_raw, _ = _score_messages(raw, scope, lex_base)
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
    print(f"[mine] Léxico minerado: {generated.resolve()} ({n_rules} regras propostas)")

    # passo 2: relatório com base + léxico minerado
    lex = load_lexicon(discover_lexicon_paths(args.root, generated))
    kept, sessions = _score_messages(raw, scope, lex)
    print(f"[update] Relatório com base + léxico minerado:")
    _render_and_write(args, scope, lex, kept, sessions, since_desc, exclude, sources)
    return 0


def run_brief(argv: list[str]) -> int:
    """`chow brief` — gera o prompt de handoff a partir do results.json."""
    p = argparse.ArgumentParser(
        prog="chow brief",
        description="Gera .chow/brief.md — prompt pronto para o harness transformar "
        "o feedback em melhorias (skills, AGENTS.md, docs, harness config).",
    )
    p.add_argument("--root", type=Path, default=None,
                   help="raiz do projeto (default: toplevel do git do cwd)")
    p.add_argument("--json", type=Path, default=None,
                   help="results.json de entrada (default: <root>/.chow/results.json)")
    p.add_argument("--out", type=Path, default=None,
                   help="saída (default: <root>/.chow/brief.md; '-' imprime no stdout)")
    p.add_argument("--top", type=int, default=6,
                   help="exemplos por tema no brief (default: 6)")
    p.add_argument("--theme", type=str, default=None,
                   help="escopo: só candidatas desses temas (vírgula-separado)")
    p.add_argument("--repo", type=str, default=None,
                   help="escopo: só candidatas desses repos (vírgula-separado)")
    p.add_argument("--min-score", type=float, default=0.0,
                   help="escopo: só candidatas com score >= N")
    p.add_argument("--stdout", action="store_true",
                   help="imprime o brief no stdout em vez de gravar arquivo")
    p.add_argument("--lang", choices=["auto", "pt", "en"], default="auto",
                   help="idioma do brief (default: auto = locale do sistema)")
    args = p.parse_args(argv)
    root = _resolve_root(args.root)
    src = args.json or (root / ".chow" / "results.json")
    if not src.is_file():
        p.error(f"{src} não existe — rode 'chow update' (ou 'chow') primeiro.")
    out = args.out or (root / ".chow" / "brief.md")
    out.parent.mkdir(parents=True, exist_ok=True)
    lex = load_lexicon(discover_lexicon_paths(root, None))
    report = src.parent / "report.md"
    data = json.loads(src.read_text(encoding="utf-8"))
    data["candidates"] = filter_candidates(
        data.get("candidates", []), theme=args.theme, repo=args.repo,
        min_score=args.min_score)
    report_text = report.read_text(encoding="utf-8") if report.is_file() else None
    if args.theme or args.repo or args.min_score:
        scope_desc = []
        if args.theme: scope_desc.append(f"theme={args.theme}")
        if args.repo: scope_desc.append(f"repo={args.repo}")
        if args.min_score: scope_desc.append(f"min-score={args.min_score}")
        report_text = None  # relatório integral não vale para escopo reduzido
        text = render_brief(
            data, root, lex=lex, top_per_theme=args.top, lang=args.lang,
            scope_desc=", ".join(scope_desc))
    else:
        text = render_brief(data, root, lex=lex, top_per_theme=args.top,
                            lang=args.lang, report_text=report_text)
    to_stdout = args.stdout or args.out == Path("-")
    if to_stdout:
        sys.stdout.write(text)
        return 0
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    print(f"Brief gerado: {out.resolve()}")
    print("Passe ao agente: 'Leia .chow/brief.md e execute a tarefa.'")
    return 0


def run_evidence(argv: list[str]) -> int:
    """`chow evidence` — tabela de evidências filtrável (csv/tsv)."""
    p = argparse.ArgumentParser(
        prog="chow evidence",
        description="Tabela de evidências (candidates) filtrável por tema, repo e "
        "score — cite evidências pelo `id`.",
    )
    p.add_argument("--root", type=Path, default=None)
    p.add_argument("--json", type=Path, default=None,
                   help="results.json de entrada (default: <root>/.chow/results.json)")
    p.add_argument("--format", choices=["csv", "tsv"], default="csv")
    p.add_argument("--theme", type=str, default=None,
                   help="só candidatas desses temas (vírgula-separado)")
    p.add_argument("--repo", type=str, default=None,
                   help="só candidatas desses repos (vírgula-separado)")
    p.add_argument("--min-score", type=float, default=0.0)
    p.add_argument("--limit", type=int, default=0,
                   help="máximo de linhas (0 = todas)")
    p.add_argument("--out", type=Path, default=None,
                   help="grava no arquivo em vez do stdout")
    args = p.parse_args(argv)
    root = _resolve_root(args.root)
    src = args.json or (root / ".chow" / "results.json")
    if not src.is_file():
        p.error(f"{src} não existe — rode 'chow update' (ou 'chow') primeiro.")
    data = json.loads(src.read_text(encoding="utf-8"))
    cands = filter_candidates(
        data.get("candidates", []), theme=args.theme, repo=args.repo,
        min_score=args.min_score)
    cands.sort(key=lambda m: (-m.get("complaint_score", 0), m.get("date", ""), m.get("id", "")))
    if args.limit:
        cands = cands[:args.limit]
    text = render_evidence(cands, fmt=args.format)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text, encoding="utf-8")
        print(f"{len(cands)} evidências em {args.out.resolve()}")
    else:
        sys.stdout.write(text)
    return 0


def run_agents_doc(argv: list[str]) -> int:
    """`chow init-agents` — documenta o chow no AGENTS.md do projeto."""
    p = argparse.ArgumentParser(
        prog="chow init-agents",
        description="Insere/atualiza (idempotente, entre marcadores) um bloco "
        "documentando o chow no AGENTS.md do projeto.",
    )
    p.add_argument("--root", type=Path, default=None)
    p.add_argument("--file", type=Path, default=None,
                   help="arquivo-alvo (default: <root>/AGENTS.md)")
    p.add_argument("--lang", choices=["auto", "pt", "en"], default="auto")
    p.add_argument("--dry-run", action="store_true",
                   help="mostra o bloco sem gravar")
    args = p.parse_args(argv)
    set_lang(args.lang)
    root = _resolve_root(args.root)
    target = args.file or (root / "AGENTS.md")
    if args.dry_run:
        print(render_snippet(root), end="")
        print(f"[dry-run] alvo: {target}")
        return 0
    created, _ = inject_agents_doc(root, target)
    print(f"{'criado' if created else 'atualizado'}: {target.resolve()}")
    print("Bloco entre <!-- chow:start --> e <!-- chow:end --> (idempotente).")
    return 0


def run_clean(argv: list[str]) -> int:
    """`chow clean` — remove os artefatos gerados pelo chow no rootdir."""
    p = argparse.ArgumentParser(
        prog="chow clean",
        description="Remove os artefatos gerados pelo chow (<root>/.chow/): "
        "report.md, results.json e lexicon.generated.toml.",
    )
    p.add_argument("--root", type=Path, default=None,
                   help="raiz do projeto (default: toplevel do git do cwd)")
    p.add_argument("--dry-run", action="store_true",
                   help="só mostra o que seria removido")
    args = p.parse_args(argv)
    root = _resolve_root(args.root)
    resdir = root / ".chow"
    targets = [f for f in (resdir / name for name in ARTIFACTS) if f.is_file()]
    if not targets:
        print(f"Nada para limpar em {resdir}")
        return 0
    for f in targets:
        print(f"{'[dry-run] removeria' if args.dry_run else 'removido'}: {f}")
    if not args.dry_run:
        for f in targets:
            f.unlink()
        try:
            resdir.rmdir()  # só remove se tiver ficado vazia
            print(f"diretório vazio removido: {resdir}")
        except OSError:
            pass
    return 0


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
        description="Atualiza o chow (detecta se foi instalado via uv tool, pipx "
        "ou está rodando do próprio repo).",
    )
    p.add_argument("--check", action="store_true",
                   help="só mostra o método de instalação e a versão atual")
    args = p.parse_args(argv)

    method, project = _detect_install()
    print(f"Versão atual: chow {__version__}")
    if method == "uv":
        print("Instalação: uv tool install dogchow")
    elif method == "pipx":
        print("Instalação: pipx install dogchow")
    elif method == "source":
        print(f"Instalação: fonte local ({project})")
    else:
        print("Instalação: desconhecida")
        print("Atualize manualmente: uv tool upgrade dogchow | pipx upgrade dogchow")
        return 1
    if args.check:
        return 0

    if method == "uv":
        rc = _run_stream(["uv", "tool", "upgrade", "dogchow"])
        if rc != 0:
            print("\nFallback: reinstale apontando a fonte atual:")
            print("  uv tool install --reinstall dogchow <caminho-ou-url>")
            return rc
    elif method == "pipx":
        rc = _run_stream(["pipx", "upgrade", "dogchow"])
        if rc != 0:
            print("\nFallback: pipx install --force dogchow <caminho-ou-url>")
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


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] == "init":
        return run_init(argv[1:])
    if argv and argv[0] == "mine":
        return run_mine(argv[1:])
    if argv and argv[0] == "update":
        return run_update(argv[1:])
    if argv and argv[0] == "clean":
        return run_clean(argv[1:])
    if argv and argv[0] == "brief":
        return run_brief(argv[1:])
    if argv and argv[0] == "evidence":
        return run_evidence(argv[1:])
    if argv and argv[0] == "init-agents":
        return run_agents_doc(argv[1:])
    if argv and argv[0] == "upgrade":
        return run_upgrade(argv[1:])

    p = argparse.ArgumentParser(
        prog="chow",
        description="Analisa sessões do OpenCode e Claude Code e ranqueia reclamações "
        "e pedidos de mudança do usuário por tema. Regras em TOML — veja "
        "`chow init` para gerar um léxico editável, `chow update` para "
        "minear o léxico do histórico e `chow upgrade` para se auto-atualizar.",
    )
    _add_analysis_args(p, with_out=True)
    p.add_argument("--version", action="version",
                   version=f"chow {__version__}")
    args = p.parse_args(argv)
    args.root = _resolve_root(args.root)
    args.out = args.out or (args.root / ".chow" / "report.md")
    args.json = args.json or (args.root / ".chow" / "results.json")

    cutoff_ms, since_desc = parse_since(args.since)
    exclude = [e.strip() for e in args.exclude.split(",") if e.strip()]
    sources = {"both": ["opencode", "claude"], "opencode": ["opencode"],
               "claude": ["claude"]}[args.source]

    scope = resolve_scope(args.root, exclude)
    print(f"Contexto: {describe_context(scope)}")

    lex_paths = discover_lexicon_paths(args.root, args.lexicon)
    lex = load_lexicon(lex_paths)
    print(f"Léxico: {' + '.join(str(p) for p in lex_paths)}")

    raw = _extract_messages(args, scope, cutoff_ms, sources)
    kept, sessions = _score_messages(raw, scope, lex)
    _render_and_write(args, scope, lex, kept, sessions, since_desc, exclude, sources)
    return 0


if __name__ == "__main__":
    sys.exit(main())
