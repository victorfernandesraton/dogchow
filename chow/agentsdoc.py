# SPDX-License-Identifier: GPL-3.0-or-later
"""`chow init-agents` — documenta a tool no AGENTS.md do projeto analisado.

Insere/atualiza um bloco delimitado por marcadores ``<!-- chow:start -->`` /
``<!-- chow:end -->`` no ``<root>/AGENTS.md`` (idempotente). Se o arquivo não
existir, cria. Texto localizado via gettext.
"""

from __future__ import annotations

from pathlib import Path

from .i18n import _

START = "<!-- chow:start -->"
END = "<!-- chow:end -->"


def render_snippet(root: Path) -> str:
    lines = [
        START,
        _("## chow — agent-session feedback (dogfooding) for {root}").format(
            root=root.name),
        _(
            "`chow` mines this project's agent sessions (OpenCode/Claude Code) for the "
            "user's complaints and change requests, ranks them by theme and turns "
            "them into improvement proposals."
        ),
        "",
        _(
            "- Artifacts in `.chow/`: `report.md` (summary), `results.json` "
            "(classified messages), `candidates.csv` (evidence table with stable ids), "
            "`brief.md` (self-contained handoff prompt), `lexicon.generated.toml` "
            "(mined lexicon)."
        ),
        _(
            "- `chow update` — refresh everything from history (mine lexicon + report + brief)."
        ),
        _(
            "- `chow brief [--theme T] [--repo R] --stdout` — scoped handoff prompt "
            "(example: `chow brief --theme testes --repo popapi --stdout`)."
        ),
        _(
            "- `chow evidence [--format csv|tsv] [--theme T] [--repo R] [--min-score N]` "
            "— filterable evidence table (cite evidence by `id`)."
        ),
        _("- `chow clean` — remove the `.chow/` artifacts."),
        "",
        _(
            "Before proposing changes to skills/AGENTS.md/docs, run `chow update` "
            "and follow `.chow/brief.md`. Cite evidence by id — every proposal "
            "needs ≥ 2 ids from `.chow/candidates.csv`."
        ),
        END,
    ]
    return "\n".join(lines) + "\n"


def inject(root: Path, path: Path) -> tuple[bool, str]:
    """Insere/atualiza o bloco no arquivo. Retorna (criou_arquivo, conteúdo)."""
    snippet = render_snippet(root)
    if not path.is_file():
        content = f"# {path.stem}\n\n" + snippet
        path.write_text(content, encoding="utf-8")
        return True, snippet
    content = path.read_text(encoding="utf-8")
    if START in content and END in content:
        # o snippet já vem delimitado; substitui o bloco inteiro
        pre, rest = content.split(START, 1)
        _, post = rest.split(END, 1)
        content = pre + snippet + post
    else:
        content = content.rstrip("\n") + "\n\n" + snippet
    path.write_text(content, encoding="utf-8")
    return False, snippet
