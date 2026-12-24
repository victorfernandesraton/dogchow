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

from .i18n import _, current_lang
from .lexicon import Lexicon
from .scope import Scope, display_name


def _pick(meta: dict[str, str]) -> str:
    """Texto do idioma atual: dado do TOML é EN; PT sai do catálogo gettext."""
    lang = current_lang()
    value = meta.get(lang) or meta.get("en") or ""
    if lang == "pt" and value:
        return _(value)
    return value


def theme_name(theme: str, lex: Lexicon | None = None) -> str:
    """Nome de exibição do tema — do TOML (display), nunca do código."""
    t = lex.theme(theme) if lex else None
    return _pick(t.display) if (t and t.display) else theme


def theme_title(theme: str, lex: Lexicon | None = None) -> str:
    """Nome de exibição + descrição do tema — ambos do TOML."""
    t = lex.theme(theme) if lex else None
    name = theme_name(theme, lex)
    desc = _pick(t.description) if t else ""
    return f"{name} — {desc}" if desc else name


def theme_hint(theme: str, lex: Lexicon | None = None) -> str:
    t = lex.theme(theme) if lex else None
    hint = _pick(t.hint) if t else ""
    return _("→ improves: {hint}").format(hint=hint) if hint else ""


def _fmt_date(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000).astimezone().strftime("%Y-%m-%d")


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


def _report_head(args: dict) -> list[str]:
    return [
        _("# Agent-session feedback analysis"),
        "",
        _("Generated on {when} by `chow`.").format(
            when=f"{datetime.now().astimezone():%Y-%m-%d %H:%M}",
        ),
        "",
        _("## Parameters"),
        "",
        _("- **Root:** `{root}`").format(root=args["root"]),
        _("- **Window:** since {since}").format(since=args["since_desc"]),
        _("- **Sources:** {sources}").format(
            sources=", ".join(args["sources"]),
        ),
        _("- **Excluded:** {excluded}").format(
            excluded=", ".join(args["exclude"]) or "—",
        ),
        _("- **Complaint threshold:** {threshold}").format(
            threshold=args["threshold"],
        ),
        "",
        _("## Summary"),
        "",
        _("- {n} sessions considered").format(n=args["n_sessions"]),
        _("- {n} of your messages kept (after noise filtering)").format(
            n=len(args["msgs"]),
        ),
        _("- **{n} candidates** for complaint / change request").format(
            n=len(args["candidates"]),
        ),
        "",
    ]


def _ranking_lines(
    candidates: list[dict],
    lex: Lexicon | None,
    top: int,
) -> list[str]:
    by_theme_cands: Counter[str] = Counter(
        m["top_theme"] for m in candidates if m["top_theme"]
    )
    theme_terms: dict[str, Counter[str]] = defaultdict(Counter)
    for m in candidates:
        if m["top_theme"]:
            theme_terms[m["top_theme"]].update(m["matched_terms"])
    themes_order = (
        [t.name for t in lex.themes] if lex else sorted(by_theme_cands)
    )
    ranked = sorted(themes_order, key=lambda t: -by_theme_cands[t])
    lines = [
        _("## Ranking by theme"),
        "",
        _("| # | Theme | Messages | Most common terms |"),
        "|---|------|-----------|--------------------|",
    ]
    for i, theme in enumerate(ranked, 1):
        terms = (
            ", ".join(_(t) for t, _c in theme_terms[theme].most_common(6))
            or "—"
        )
        lines.append(
            f"| {i} | {theme_title(theme, lex)} | {by_theme_cands[theme]} "
            f"| {terms} |",
        )
    no_theme = sum(1 for m in candidates if not m["top_theme"])
    if no_theme:
        lines.append(f"| — | {_('no theme')} | {no_theme} | — |")
    lines.append("")
    lines.extend(_theme_detail_lines(candidates, ranked, lex, top))
    return lines


def _theme_detail_lines(
    candidates: list[dict],
    ranked: list[str],
    lex: Lexicon | None,
    top: int,
) -> list[str]:
    lines = [_("## Theme detail"), ""]
    for theme in ranked:
        cands = sorted(
            (m for m in candidates if m["top_theme"] == theme),
            key=lambda m: (-m["complaint_score"], -m["time_ms"]),
        )
        examples = _dedupe(cands)[:top]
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
            title = m.get("session_title") or m["session_id"]
            lines.append(
                f"- [{m.get('id', '')}] **{m['repo']}** · "
                f"{_fmt_date(m['time_ms'])} · "
                f"{_('session')} “{title}” · "
                f"{_('complaint')} {m['complaint_score']}",
            )
            lines.append(f"  > “{_quote(m['text'])}”")
        lines.append("")
    return lines


def _recurring_lines(candidates: list[dict], threshold: float) -> list[str]:
    strong = sorted(
        (m for m in candidates if m["complaint_score"] >= threshold + 2),
        key=lambda m: (-m["complaint_score"], -m["time_ms"]),
    )
    strong = _dedupe(strong)[:10]
    if not strong:
        return []
    lines = [_("## Recurring corrections (high score)"), ""]
    for m in strong:
        lines.append(
            f"- [{m.get('id', '')}] **{m['repo']}** · "
            f"{_fmt_date(m['time_ms'])}",
        )
        lines.append(f"  > “{_quote(m['text'], 300)}”")
    lines.append("")
    return lines


def _repos_lines(
    msgs: list[dict],
    candidates: list[dict],
    scope: Scope,
) -> list[str]:
    by_repo_msgs: Counter[str] = Counter(m["repo"] for m in msgs)
    by_repo_cands: Counter[str] = Counter(m["repo"] for m in candidates)
    lines = [
        _("## By repository"),
        "",
        _("| Repository | Kept messages | Candidates |"),
        "|-------------|--------------------|------------|",
    ]
    lines.extend(
        f"| {display_name(repo, scope)} | {by_repo_msgs[repo]} | "
        f"{by_repo_cands[repo]} |"
        for repo in sorted(
            set(by_repo_msgs) | set(by_repo_cands),
            key=lambda r: -by_repo_cands[r],
        )
    )
    lines.append("")
    return lines


def _monthly_lines(candidates: list[dict]) -> list[str]:
    by_month: Counter[str] = Counter(
        _fmt_date(m["time_ms"])[:7] for m in candidates
    )
    if not by_month:
        return []
    lines = [
        _("## Monthly trend (candidates)"),
        "",
        _("| Month | Candidates |"),
        "|-----|------------|",
    ]
    lines.extend(
        f"| {month} | {by_month[month]} |" for month in sorted(by_month)
    )
    lines.append("")
    return lines


def render_markdown(
    msgs: list[dict],
    candidates: list[dict],
    scope: Scope,
    args: dict,
    lex: Lexicon | None = None,
) -> str:
    """Relatório da camada de sinais (temas/ranking), montado por seções."""
    args = {**args, "root": scope.root, "msgs": msgs, "candidates": candidates}
    lines: list[str] = []
    lines.extend(_report_head(args))
    lines.extend(_ranking_lines(candidates, lex, args["top"]))
    lines.extend(_recurring_lines(candidates, args["threshold"]))
    lines.extend(_repos_lines(msgs, candidates, scope))
    lines.extend(_monthly_lines(candidates))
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
            "reply": m.get("reply", ""),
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
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
