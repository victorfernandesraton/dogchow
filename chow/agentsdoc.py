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
            root=root.name,
        ),
        _(
            "`chow` curates this project's agent sessions (OpenCode/Claude "
            "Code): your messages paired with the agent's replies, ranked by "
            "recurring pain points, into one judgment report.",
        ),
        "",
        _(
            "- Artifacts in `.chow/`: `report.md` (the single judgment "
            "document) and `interactions.json` (every interaction, including "
            "the marked-noisy ones).",
        ),
        _("- `chow` — curate: refresh the report from the session history."),
        _(
            "- `chow report --stdout` — print the report "
            "(--group session|score).",
        ),
        _(
            "- `chow digest [repo] [--since N]` — context onboarding "
            "for a new session in a repo.",
        ),
        _(
            "- `chow evidence [--format csv|tsv] [--min-score N]` — "
            "filterable evidence table (cite evidence by `id`).",
        ),
        _("- `chow clean` — remove the `.chow/` artifacts."),
        "",
        _(
            "Before changing skills/AGENTS.md/docs, run `chow` and follow the "
            "report: it embeds the recurring pain points (statistics) and the "
            "interaction dossier. The report defines the judgment taxonomy "
            "(doc / agentic / harness / code / nothing) and the approval flow.",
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
