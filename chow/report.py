# SPDX-License-Identifier: GPL-3.0-or-later
"""Geração do relatório (Markdown) e do JSON com todos os candidatos.

Localizado via gettext (msgids em inglês, catálogo pt_BR). As descrições e
hints *default* dos temas vivem aqui (traduzíveis); se o usuário definir
``description``/``hint`` no léxico TOML, o valor dele vence (dado do usuário).
"""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

from .i18n import _
from .lexicon import Lexicon
from .scope import Scope, display_name

# nomes de exibição dos temas embutidos (gettext); o slug do léxico é
# identificador (usado em --theme e nas chaves do results.json) e não muda
DEFAULT_THEME_NAME = {
    "arquitetura": "architecture",
    "local-de-arquivo": "file location",
    "componentes": "components",
    "estilo-de-codigo": "code style",
    "testes": "tests",
    "processo": "process",
    "skills-e-agents-md": "skills & AGENTS.md",
    "harness": "harness",
}

# descrições/hints default dos temas embutidos (traduzíveis via gettext)
DEFAULT_THEME_DESC = {
    "arquitetura": "Architecture (layers, service flow, ownership)",
    "local-de-arquivo": "File location (where to create/move, wrong folder/directory)",
    "componentes": "Components (endpoints, schemas, events, infra, services)",
    "estilo-de-codigo": "Code style (exports, constants, try/catch, naming, conventions)",
    "testes": "Tests (e2e vs mock, fixtures, suite organization)",
    "processo": "Process (git, branches, conflicts, deploy)",
    "skills-e-agents-md": "Skills and AGENTS.md (ignored rules, missing docs, prompts)",
    "harness": "Harness (OpenCode/Claude Code, permissions, docker, agents)",
}

DEFAULT_THEME_HINT = {
    "arquitetura": "AGENTS.md (architecture), architecture docs, design skills",
    "local-de-arquivo": "AGENTS.md (artifact locations), structure skills",
    "componentes": "service-specific skills, contract/event docs",
    "estilo-de-codigo": "code rules in each repo's AGENTS.md / TS conventions skill",
    "testes": "test skills (node-tests, django-tests), AGENTS.md test section",
    "processo": "AGENTS.md (git/deploy), process skills",
    "skills-e-agents-md": "the skills and AGENTS.md themselves (rules not being followed)",
    "harness": "OpenCode config (agents, permissions, harness skills)",
}


def theme_name(theme: str, lex: Lexicon | None = None) -> str:
    """Nome de exibição do tema: _(DEFAULT_THEME_NAME[slug]) ou o próprio slug."""
    if theme in DEFAULT_THEME_NAME:
        return _(DEFAULT_THEME_NAME[theme])
    return theme


def theme_title(theme: str, lex: Lexicon | None = None) -> str:
    """Nome de exibição + descrição do tema (ambos localizáveis)."""
    t = lex.theme(theme) if lex else None
    name = theme_name(theme, lex)
    if t and t.description:
        return f"{name} — {t.description}"
    default = DEFAULT_THEME_DESC.get(theme)
    return f"{name} — {_(default)}" if default else name


def theme_hint(theme: str, lex: Lexicon | None = None) -> str:
    t = lex.theme(theme) if lex else None
    if t and t.hint:
        return _("→ improves: {hint}").format(hint=t.hint)
    default = DEFAULT_THEME_HINT.get(theme)
    if default:
        return _("→ improves: {hint}").format(hint=_(default))
    return ""


def _fmt_date(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000).strftime("%Y-%m-%d")


def _quote(text: str, limit: int = 400) -> str:
    t = " ".join(text.split())
    if len(t) > limit:
        t = t[:limit] + "…"
    return t


def _dedupe(msgs: list[dict]) -> list[dict]:
    seen: set[str] = set()
    out = []
    for m in msgs:
        key = " ".join(m["text"].split()).lower()[:120]
        if key in seen:
            continue
        seen.add(key)
        out.append(m)
    return out


def render_markdown(
    msgs: list[dict],
    candidates: list[dict],
    scope: Scope,
    args: dict,
    lex: Lexicon | None = None,
) -> str:
    root_name = scope.root.name
    by_repo_msgs: Counter[str] = Counter(m["repo"] for m in msgs)
    by_repo_cands: Counter[str] = Counter(m["repo"] for m in candidates)
    by_theme_cands: Counter[str] = Counter(
        m["top_theme"] for m in candidates if m["top_theme"]
    )
    by_month: Counter[str] = Counter(
        _fmt_date(m["time_ms"])[:7] for m in candidates
    )
    theme_terms: dict[str, Counter[str]] = defaultdict(Counter)
    for m in candidates:
        if m["top_theme"]:
            theme_terms[m["top_theme"]].update(m["matched_terms"])

    lines: list[str] = []
    lines.append(_("# Agent-session feedback analysis"))
    lines.append("")
    lines.append(_("Generated on {when} by `chow`.").format(
        when=f"{datetime.now():%Y-%m-%d %H:%M}"))
    lines.append("")
    lines.append(_("## Parameters"))
    lines.append("")
    lines.append(_("- **Root:** `{root}`").format(root=scope.root))
    lines.append(_("- **Window:** since {since}").format(since=args["since_desc"]))
    lines.append(_("- **Sources:** {sources}").format(sources=", ".join(args["sources"])))
    lines.append(_("- **Excluded:** {excluded}").format(
        excluded=", ".join(args["exclude"]) or "—"))
    lines.append(_("- **Complaint threshold:** {threshold}").format(
        threshold=args["threshold"]))
    lines.append("")
    lines.append(_("## Summary"))
    lines.append("")
    lines.append(_("- {n} sessions considered").format(n=args["n_sessions"]))
    lines.append(_("- {n} of your messages kept (after noise filtering)").format(n=len(msgs)))
    lines.append(_("- **{n} candidates** for complaint / change request").format(n=len(candidates)))
    lines.append("")

    # Ranking por tema
    lines.append(_("## Ranking by theme"))
    lines.append("")
    lines.append(_("| # | Theme | Messages | Most common terms |"))
    lines.append("|---|------|-----------|--------------------|")
    themes_order = [t.name for t in lex.themes] if lex else []
    ranked = sorted(themes_order, key=lambda t: -by_theme_cands[t])
    for i, theme in enumerate(ranked, 1):
        terms = ", ".join(
            _(t) for t, _c in theme_terms[theme].most_common(6)
        ) or "—"
        display = theme_name(theme, lex)
        lines.append(f"| {i} | {display} | {by_theme_cands[theme]} | {terms} |")
    no_theme = sum(1 for m in candidates if not m["top_theme"])
    if no_theme:
        lines.append(f"| — | {_('no theme')} | {no_theme} | — |")
    lines.append("")

    # Detalhe por tema
    lines.append(_("## Theme detail"))
    lines.append("")
    for theme in ranked:
        cands = [m for m in candidates if m["top_theme"] == theme]
        cands.sort(key=lambda m: (-m["complaint_score"], -m["time_ms"]))
        examples = _dedupe(cands)[: args["top"]]
        lines.append(f"### {theme_title(theme, lex)}")
        lines.append("")
        hint = theme_hint(theme, lex)
        if hint:
            lines.append(hint)
            lines.append("")
        if not examples:
            lines.append(_("_No candidate messages in this theme._"))
            lines.append("")
            continue
        for m in examples:
            repo = display_name(m["repo"], scope)
            title = m["session_title"] or m["session_id"]
            lines.append(
                f"- [{m.get('id', '')}] **{repo}** · {_fmt_date(m['time_ms'])} · "
                f"{_('session')} “{title}” · {_('complaint')} {m['complaint_score']}"
            )
            lines.append(f"  > “{_quote(m['text'])}”")
        lines.append("")

    # Correções recorrentes
    strong = [m for m in candidates if m["complaint_score"] >= args["threshold"] + 2]
    strong.sort(key=lambda m: (-m["complaint_score"], -m["time_ms"]))
    strong = _dedupe(strong)[:10]
    if strong:
        lines.append(_("## Recurring corrections (high score)"))
        lines.append("")
        for m in strong:
            repo = display_name(m["repo"], scope)
            lines.append(f"- [{m.get('id', '')}] **{repo}** · {_fmt_date(m['time_ms'])}")
            lines.append(f"  > “{_quote(m['text'], 300)}”")
        lines.append("")

    # Por repo
    lines.append(_("## By repository"))
    lines.append("")
    lines.append(_("| Repository | Kept messages | Candidates |"))
    lines.append("|-------------|--------------------|------------|")
    for repo in sorted(set(by_repo_msgs) | set(by_repo_cands), key=lambda r: -by_repo_cands[r]):
        lines.append(
            f"| {display_name(repo, scope)} | {by_repo_msgs[repo]} | {by_repo_cands[repo]} |"
        )
    lines.append("")

    # Por mês
    if by_month:
        lines.append(_("## Monthly trend (candidates)"))
        lines.append("")
        lines.append(_("| Month | Candidates |"))
        lines.append("|-----|------------|")
        for month in sorted(by_month):
            lines.append(f"| {month} | {by_month[month]} |")
        lines.append("")

    return "\n".join(lines)


def write_json(path: Path, msgs: list[dict], candidates: list[dict]) -> None:
    def slim(m: dict) -> dict:
        return {
            "id": m.get("id", ""),
            "source": m["source"],
            "date": _fmt_date(m["time_ms"]),
            "repo": m["repo"],
            "directory": m["directory"],
            "session_id": m["session_id"],
            "session_title": m["session_title"],
            "text": m["text"],
            "top_theme": m["top_theme"],
            "theme_scores": m["theme_scores"],
            "complaint_score": m["complaint_score"],
            "matched_terms": m["matched_terms"],
        }

    payload = {
        "candidates": [slim(m) for m in candidates],
        "messages": [slim(m) for m in msgs],
    }
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
