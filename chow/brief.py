# SPDX-License-Identifier: GPL-3.0-or-later
"""Renderizador do relatório unificado do chow (report.md).

Um único documento: tarefa de julgamento orgânico + taxonomia
(doc/agentic/harness/code/nothing) + estatísticas de dores recorrentes +
dossiê de interações (user + agent reply, por sessão) + referências.
"""

from __future__ import annotations

import os
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime
from multiprocessing import Pool
from pathlib import Path

from .dossier import render_groups
from .i18n import _, set_lang
from .lexicon import load_lexicon
from .report import theme_title

MIN_CANDIDATE_SCORE = 2.0  # limiar do complaint_score para estatísticas


def _quote(text: str, limit: int = 240) -> str:
    t = " ".join(text.split())
    if len(t) > limit:
        t = t[:limit] + "…"
    return t


def _directives(
    candidates: list[dict],
    top_per_theme: int,
) -> dict[str, list[dict]]:
    """Agrupa candidatas por (tema, termos dominantes) → dores recorrentes."""
    groups: dict[tuple, list[dict]] = defaultdict(list)
    for m in candidates:
        if not m.get("top_theme"):
            continue
        key = (
            m["top_theme"],
            tuple(sorted(set(m.get("matched_terms", [])))[:3]),
        )
        groups[key].append(m)
    per_theme: dict[str, list[dict]] = defaultdict(list)
    for (theme, _k), msgs in groups.items():
        rep = max(
            msgs,
            key=lambda m: (m.get("complaint_score", 0), m.get("date", "")),
        )
        repos = Counter(m["repo"] for m in msgs)
        ids = [
            m["id"]
            for m in sorted(msgs, key=lambda m: -m.get("complaint_score", 0))[
                :3
            ]
        ]
        per_theme[theme].append(
            {
                "text": _quote(rep["text"]),
                "count": len(msgs),
                "repos": repos,
                "ids": ids,
            },
        )
    for theme, group in list(per_theme.items()):
        group.sort(key=lambda d: -d["count"])
        per_theme[theme] = group[:top_per_theme]
    return per_theme


@dataclass
class ReportOptions:
    """Opções de renderização do report.md."""

    lang: str = "auto"
    group: str = "session"
    title: str | None = None
    scope_desc: str | None = None
    dossier_cap: int = 40
    top_per_theme: int = 6
    lex_paths: list[Path] | None = None  # para o pool de scoring
    workers: int | None = None  # None = auto


POOL_THRESHOLD = 800  # abaixo disso, scoring inline é mais rápido
DEFAULT_MAX_WORKERS = 4


def resolve_workers(flag: int | None = None) -> int:
    """Workers do pool: flag > env CHOW_WORKERS > auto (min(4, cpu_count)).

    <= 1 desliga o pool (scoring inline).
    """
    if flag:
        return max(1, flag)
    env = os.environ.get("CHOW_WORKERS")
    if env and env.isdigit():
        return max(1, int(env))
    return (
        DEFAULT_MAX_WORKERS
        if (os.cpu_count() or 2) > DEFAULT_MAX_WORKERS
        else (os.cpu_count() or 2)
    )


def _score_one(m: dict, lex) -> dict:
    m2 = dict(m)
    if lex:
        m2.update(lex.score(m2.get("text", "")))
    else:
        m2.update(
            {
                "top_theme": None,
                "complaint_score": 0,
                "matched_terms": [],
                "theme_scores": {},
            },
        )
    m2["complaint_score"] = m2.get("complaint_score", 0)
    return m2


def _score_interactions(
    curated: list[dict],
    lex,
    lex_paths: list[Path] | None = None,
    workers: int | None = None,
) -> list[dict]:
    """Score inline com o léxico (estatística, não julgamento).

    Corpus grande → shards em multiprocessing (cada worker carrega o
    léxico uma vez; workers por flag/env/auto); corpus pequeno → inline.
    """
    if lex_paths and len(curated) >= POOL_THRESHOLD:
        n = resolve_workers(workers)
        chunks = [curated[i::n] for i in range(n)]
        with Pool(
            processes=n,
            initializer=_init_pool,
            initargs=(lex_paths,),
        ) as pool:
            scored_chunks = pool.map(_score_chunk, chunks)
        scored: list[dict] = []
        for chunk in scored_chunks:
            scored.extend(chunk)
        scored.sort(key=lambda m: m.get("time_ms", 0))
        return scored
    return [_score_one(m, lex) for m in curated]


_WORKER: dict = {"lex": None}


def _init_pool(lex_paths: list[Path]) -> None:
    _WORKER["lex"] = load_lexicon(lex_paths)


def _score_chunk(chunk: list[dict]) -> list[dict]:
    lex = _WORKER["lex"]
    return [_score_one(m, lex) for m in chunk]


def _statistics_lines(
    lex,
    candidates: list[dict],
    directives: dict[str, list[dict]],
) -> list[str]:
    """Ranking por tema + dores recorrentes com evidência."""
    by_theme: Counter[str] = Counter(
        m["top_theme"] for m in candidates if m.get("top_theme")
    )
    no_theme = sum(1 for m in candidates if not m.get("top_theme"))
    L: list[str] = [
        _("## Recurring pain points (statistics)"),
        "",
        _(
            "*Computed automatically from the interactions below — "
            "heuristic hints to prioritize your reading, not conclusions.*",
        ),
        "",
        _("| Theme | Messages |"),
        "|------|-----------|",
    ]
    themes_order = [t.name for t in lex.themes] if lex else sorted(by_theme)
    L.extend(
        f"| {theme_title(theme, lex)} | {by_theme[theme]} |"
        for theme in sorted(themes_order, key=lambda t: -by_theme[t])
    )
    if no_theme:
        L.append(f"| {_('no theme')} | {no_theme} |")
    L.append("")
    for theme in sorted(directives, key=lambda t: -by_theme[t]):
        L.append(f"### {theme_title(theme, lex)}")
        L.append("")
        for d in directives[theme]:
            repos = ", ".join(
                f"{r} ({n})" for r, n in d["repos"].most_common(3)
            )
            L.append(f"- “{d['text']}”")
            L.append(
                _("  {count}x · repos: {repos} · evidence: {evidence}").format(
                    count=d["count"],
                    repos=repos,
                    evidence=" ".join(f"[{i}]" for i in d["ids"]),
                ),
            )
        L.append("")
    return L


def _interactions_lines(dossier: list[dict], opts: ReportOptions) -> list[str]:
    """Dossiê embutido, agrupado por sessão (ou flat)."""
    L: list[str] = [
        _("## Interactions (curated, grouped by session)"),
        "",
        _("_Window: {title}_").format(title=opts.title or "—"),
        "",
    ]
    if not dossier:
        L.append(
            _(
                "No interactions embedded (raise --dossier or run "
                "a fresh analysis).",
            ),
        )
        L.append("")
        return L
    L.append(render_groups(dossier, group=opts.group))
    L.append("")
    return L


def render_report(
    curated: list[dict],
    root: Path,
    lex=None,
    options: ReportOptions | None = None,
) -> str:
    """Gera o report.md: material de julgamento orgânico, sem heurística."""
    opts = options or ReportOptions()
    code = set_lang(opts.lang)

    scored = _score_interactions(
        curated,
        lex,
        lex_paths=opts.lex_paths,
    )
    candidates = [
        m for m in scored if m["complaint_score"] >= MIN_CANDIDATE_SCORE
    ]
    candidates.sort(key=lambda m: (-m["complaint_score"], -m.get("time_ms", 0)))
    directives = _directives(candidates, opts.top_per_theme)
    dossier = sorted(curated, key=lambda m: -m.get("time_ms", 0))[
        : opts.dossier_cap
    ]

    L: list[str] = [
        _(
            "# chow report — from real interactions "
            "to rules, configs and harness",
        ),
        "",
        _(
            "Generated by `chow` on {when} for project `{name}` (`{root}`). "
            "Language: {lang}.",
        ).format(
            when=f"{datetime.now().astimezone():%Y-%m-%d %H:%M}",
            name=root.name,
            root=root,
            lang=code,
        ),
    ]
    if opts.scope_desc:
        L.append(_("Scope: {scope}.").format(scope=opts.scope_desc))
    L.append("")
    L.append(
        _(
            "> **How to use:** point your agent at this file "
            "(“Read `.chow/report.md` and do the task”) or paste it "
            "directly into the prompt. Everything the agent needs is "
            "embedded below.",
        ),
    )
    L.append("")
    L.extend(
        [
            _("## How to use this report"),
            "",
            _(
                "This tool does not classify anything for you: chow "
                "curates the material and the judgment is organic — "
                "yours, reading the real "
                "interactions. Below: the **interaction dossier** "
                "(user + agent reply pairs) for your own reading.",
            ),
            "",
            _(
                "1. **Read the interactions** in the dossier below — "
                "always the pair (what the user said + what the agent "
                "did), never the "
                "user's line alone.",
            ),
            _(
                "2. **Judge organically**: for each finding, decide its "
                "category using the taxonomy below (doc / agentic / "
                "harness / code / "
                "nothing), citing the interaction id.",
            ),
            _(
                "3. **First, clarify your plan**: for each finding you "
                "intend to apply, state the target file and the exact "
                "wording you will "
                "add or change. **Do not edit anything yet.**",
            ),
            _(
                "4. **Wait for the user's explicit approval** before "
                "making any change; adjust the plan as they respond.",
            ),
            _(
                "5. **Do not soften, generalize or invent**: every finding is "
                "backed by real quotes (ids, dates and repos embedded). If a "
                "finding conflicts with a documented decision, flag the "
                "conflict instead of silently dropping it.",
            ),
            "",
            _("## Judgment taxonomy: what each category means"),
            "",
            _(
                "- **doc** — written rules and conventions for humans "
                "and agents: AGENTS.md/CLAUDE.md, `docs/agents/*.md`, "
                "instructional skills "
                "(.md). Lives in the analyzed repo; doc-only → direct "
                "commit to the base branch.",
            ),
            _(
                "- **agentic** — agent behavior and instructions: "
                "agent prompts, subagent definitions, behavioral rules "
                "inside skills, agent "
                "permissions policy. Lives in the harness config / `.agents/`, "
                "affects how the AI acts on this repo.",
            ),
            _(
                "- **harness** — the AI tooling itself: OpenCode/Claude Code "
                "config, plugins, MCP servers, models, keybinds, global "
                "permissions. Lives in `~/.config/opencode` / "
                "`opencode.jsonc`; "
                "affects every repo, so propose it as config, not repo rule.",
            ),
            _(
                "- **code** — changes to the project's own source: features, "
                "refactors, migrations. Follows the repo's process "
                "(own branch + PR, deploy order for cross-service contracts).",
            ),
            _(
                "- **nothing** — one-off incident or task-specific "
                "instruction: note it in the plan, do not propose.",
            ),
            _(
                "*Litmus test: affects how the AI acts on THIS repo → doc or "
                "agentic; affects the tooling across repos → harness; changes "
                "the software being built → code.*",
            ),
            "",
        ],
    )
    L.extend(_statistics_lines(lex, candidates, directives))
    L.extend(_interactions_lines(dossier, opts))
    L.append(
        _(
            "Optional references in the same folder: `interactions.json` "
            "(every interaction, including the marked-noisy ones).",
        ),
    )
    L.append("")
    L.append(
        _(
            "When done, report the files changed and the findings applied "
            "(cite them by id).",
        ),
    )
    L.append("")
    return "\n".join(L)


def write_report(
    curated: list[dict],
    root: Path,
    out: Path,
    lex=None,
    options: ReportOptions | None = None,
) -> Path:
    out.write_text(
        render_report(curated, root, lex=lex, options=options),
        encoding="utf-8",
    )
    return out
