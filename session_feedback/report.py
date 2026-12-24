"""Geração do relatório (Markdown) e do JSON com todos os candidatos."""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

from .lexicon import THEMES
from .scope import Scope, display_name

_THEME_LABELS = {
    "arquitetura": "Arquitetura (camadas, fluxo entre serviços, responsabilidade)",
    "local-de-arquivo": "Local de arquivo (onde criar/mover, pasta/diretório errado)",
    "componentes": "Componentes (endpoints, schemas, eventos, infra, serviços)",
    "estilo-de-codigo": "Estilo de código (exports, constantes, try/catch, nomes, convenções)",
    "testes": "Testes (e2e vs mock, fixtures, organização de suite)",
    "processo": "Processo (git, branches, conflitos, deploy)",
    "skills-e-agents-md": "Skills e AGENTS.md (regras ignoradas, docs faltando, prompts)",
    "harness": "Harness (OpenCode/Claude Code, permissions, docker, agentes)",
}

_THEME_HINTS = {
    "arquitetura": "→ melhora em: AGENTS.md (arquitetura), docs de arquitetura, skills de design",
    "local-de-arquivo": "→ melhora em: AGENTS.md (localização de artefatos), skills de estrutura",
    "componentes": "→ melhora em: skills específicas de serviço, docs de contratos/eventos",
    "estilo-de-codigo": "→ melhora em: regras de código no AGENTS.md de cada repo / skill de convenções TS",
    "testes": "→ melhora em: skills de teste (node-tests, django-tests), AGENTS.md de teste",
    "processo": "→ melhora em: AGENTS.md (git/deploy), skills de processo",
    "skills-e-agents-md": "→ melhora em: as próprias skills e AGENTS.md (regras não estão sendo seguidas)",
    "harness": "→ melhora em: config do OpenCode (agentes, permissions, skills de harness)",
}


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
    lines.append("# Análise de feedback das sessões de agente")
    lines.append("")
    lines.append(f"Gerado em {datetime.now():%Y-%m-%d %H:%M} por `session-feedback`.")
    lines.append("")
    lines.append("## Parâmetros")
    lines.append("")
    lines.append(f"- **Raiz:** `{scope.root}`")
    lines.append(f"- **Janela:** desde {args['since_desc']}")
    lines.append(f"- **Fontes:** {', '.join(args['sources'])}")
    lines.append(f"- **Excluídos:** {', '.join(args['exclude']) or '—'}")
    lines.append(f"- **Limiar de reclamação:** {args['threshold']}")
    lines.append("")
    lines.append("## Resumo")
    lines.append("")
    lines.append(f"- {args['n_sessions']} sessões consideradas")
    lines.append(f"- {len(msgs)} mensagens suas mantidas (após filtro de ruído)")
    lines.append(f"- **{len(candidates)} candidatas** a reclamação / pedido de mudança")
    lines.append("")

    # Ranking por tema
    lines.append("## Ranking por tema")
    lines.append("")
    lines.append("| # | Tema | Mensagens | Termos mais comuns |")
    lines.append("|---|------|-----------|--------------------|")
    ranked = sorted(THEMES, key=lambda t: -by_theme_cands[t])
    for i, theme in enumerate(ranked, 1):
        terms = ", ".join(
            t for t, _ in theme_terms[theme].most_common(6)
        ) or "—"
        lines.append(f"| {i} | [{theme}](#{theme}) | {by_theme_cands[theme]} | {terms} |")
    no_theme = sum(1 for m in candidates if not m["top_theme"])
    if no_theme:
        lines.append(f"| — | sem tema | {no_theme} | — |")
    lines.append("")

    # Detalhe por tema
    lines.append("## Detalhe por tema")
    lines.append("")
    for theme in ranked:
        cands = [m for m in candidates if m["top_theme"] == theme]
        cands.sort(key=lambda m: (-m["complaint_score"], -m["time_ms"]))
        examples = _dedupe(cands)[: args["top"]]
        lines.append(f"### {theme}")
        lines.append("")
        lines.append(_THEME_LABELS[theme])
        lines.append("")
        lines.append(_THEME_HINTS[theme])
        lines.append("")
        if not examples:
            lines.append("_Nenhuma mensagem candidata neste tema._")
            lines.append("")
            continue
        for m in examples:
            repo = display_name(m["repo"], scope)
            title = m["session_title"] or m["session_id"]
            lines.append(
                f"- **{repo}** · {_fmt_date(m['time_ms'])} · sessão “{title}” · "
                f"reclamação {m['complaint_score']}"
            )
            lines.append(f"  > “{_quote(m['text'])}”")
        lines.append("")

    # Correções recorrentes
    strong = [m for m in candidates if m["complaint_score"] >= args["threshold"] + 2]
    strong.sort(key=lambda m: (-m["complaint_score"], -m["time_ms"]))
    strong = _dedupe(strong)[:10]
    if strong:
        lines.append("## Correções recorrentes (score alto)")
        lines.append("")
        for m in strong:
            repo = display_name(m["repo"], scope)
            lines.append(f"- **{repo}** · {_fmt_date(m['time_ms'])}")
            lines.append(f"  > “{_quote(m['text'], 300)}”")
        lines.append("")

    # Por repo
    lines.append("## Por repositório")
    lines.append("")
    lines.append("| Repositório | Mensagens mantidas | Candidatas |")
    lines.append("|-------------|--------------------|------------|")
    for repo in sorted(set(by_repo_msgs) | set(by_repo_cands), key=lambda r: -by_repo_cands[r]):
        lines.append(
            f"| {display_name(repo, scope)} | {by_repo_msgs[repo]} | {by_repo_cands[repo]} |"
        )
    lines.append("")

    # Por mês
    if by_month:
        lines.append("## Tendência por mês (candidatas)")
        lines.append("")
        lines.append("| Mês | Candidatas |")
        lines.append("|-----|------------|")
        for month in sorted(by_month):
            lines.append(f"| {month} | {by_month[month]} |")
        lines.append("")

    return "\n".join(lines)


def write_json(path: Path, msgs: list[dict], candidates: list[dict]) -> None:
    def slim(m: dict) -> dict:
        return {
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
