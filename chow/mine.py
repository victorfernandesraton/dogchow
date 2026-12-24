# SPDX-License-Identifier: GPL-3.0-or-later
"""Mineiro de léxico: gera regras estatisticamente a partir do próprio histórico.

Em vez de classificação hardcoded, este módulo compara a frequência de termos
e n-gramas nas mensagens do usuário dentro de cada grupo (tema, reclamações
fortes) contra a frequência global, e propõe regras com alto "lift"
(freq. no grupo ÷ freq. global). A saída é um TOML de **revisão** — nada é
aplicado automaticamente: revise, edite e use com ``--lexicon``.

Workflow:

    chow mine --root ~/seu/projeto          # gera/atualiza results/lexicon.generated.toml
    # revise o arquivo, apague o que não fizer sentido
    chow --root ~/seu/projeto --lexicon results/lexicon.generated.toml

Rodar ``mine`` de novo regenera o arquivo a partir do histórico atual —
é assim que o léxico "se atualiza" conforme novas sessões acontecem.
"""

from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

# stopword compacta PT-BR + EN — só filtra ruído de contagem, não classifica
STOPWORDS = frozenset("""
a o e de da do das dos em no na nos nas um uma uns umas para por com sem sob
sobre entre ao aos à às que se não nao sim ok mais menos muito pouco já ja
ainda então entao como quando onde qual quais isso isto aquilo ele ela eles
elas eu tu você voce vocês voces nós nos nós eles the and or of to in on for
with without is are was were be been this that these those it its as at by
from but not you your i we they he she them his her their what which who
quero pode pode fazer feito ter tinha foi ser sao são vai vao vão tá ta
pra para aqui lá la tudo todo toda todos todas cada vez vezes ou até ate
mesmo só so também tambem tanbem depois antes agora nunca sempre
""".split())


def _normalize(text: str) -> str:
    """Remove caminhos, URLs, hex e números — resíduo de logs colados."""
    t = text.lower()
    t = re.sub(r"https?://\S+", " ", t)
    t = re.sub(r"(/[\w.\-@]+){2,}/?", " ", t)
    t = re.sub(r"\b[0-9a-f]{12,}\b", " ", t)
    t = re.sub(r"\b\d+(\.\d+)?\b", " ", t)
    return t


def tokenize(text: str) -> list[str]:
    return [t for t in re.findall(r"\w{3,}", _normalize(text)) if t not in STOPWORDS
            and not t.isdigit()]


def _ngrams(tokens: list[str], n: int) -> list[str]:
    return [" ".join(tokens[i:i + n]) for i in range(len(tokens) - n + 1)]


def _lift(p_group: float, p_all: float) -> float:
    if p_all <= 0:
        return 0.0
    return p_group / p_all


def _weight_from_lift(lift: float, cap: float = 3.0) -> float:
    """Mapeia lift → peso: log2 do lift, limitado ao cap, mínimo 1.0."""
    if lift <= 1:
        return 1.0
    return round(min(cap, max(1.0, math.log2(lift) + 1.0)), 1)


class _Counter:
    """Frequência por documento (mensagem conta 1x por termo)."""

    def __init__(self) -> None:
        self.docs: dict[str, set[int]] = defaultdict(set)

    def add(self, term: str, doc: int) -> None:
        self.docs[term].add(doc)

    def df(self, term: str) -> int:
        return len(self.docs.get(term, ()))

    def size(self) -> int:
        return max((len(s) for s in self.docs.values()), default=0)


def _doc_freqs(messages: list[str], max_n: int = 3) -> tuple[_Counter, int]:
    counts = _Counter()
    for i, text in enumerate(messages):
        tokens = tokenize(text)
        for n in range(1, max_n + 1):
            for term in _ngrams(tokens, n):
                counts.add(term, i)
    return counts, len(messages)


def _distinctive(
    subset_msgs: list[str],
    subset_size: int,
    global_counts: _Counter,
    global_size: int,
    existing: list[re.Pattern[str]],
    min_support: int,
    min_lift: float,
    max_terms: int,
    min_n: int = 1,
    max_n: int = 3,
) -> list[tuple[str, float, int]]:
    """Termos sobre-representados no subconjunto vs. global.

    Retorna [(termo, lift, suporte)] ordenado por (lift, suporte).
    """
    sub_counts, _sub_size = _doc_freqs(subset_msgs, max_n)
    candidates: list[tuple[str, float, int]] = []
    for term, docs in sub_counts.docs.items():
        support = len(docs)
        if support < min_support:
            continue
        if "\n" in term:
            continue
        n_words = len(term.split())
        if n_words < min_n:
            continue
        escaped = re.escape(term)
        if any(p.search(escaped) for p in existing):
            continue  # já coberto por regra existente
        lift = _lift(support / subset_size, global_counts.df(term) / global_size)
        if lift < min_lift:
            continue
        candidates.append((term, round(lift, 2), support))
    candidates.sort(key=lambda t: (-t[1], -t[2], t[0]))
    # subsumeção: se um termo maior já cobre outro, mantém só o maior
    selected: list[tuple[str, float, int]] = []
    for term, lift, support in candidates:
        if any(term in other or other in term for other, *_ in selected):
            continue
        selected.append((term, lift, support))
        if len(selected) >= max_terms:
            break
    return selected


def _skeleton(text: str, width: int = 150) -> str:
    """Esqueleto normalizado: caminhos, URLs, números e aspas viram placeholders.

    Se o esqueleto se repete em várias sessões, a mensagem é template
    (prompt de agente/boilerplate), não frase espontânea do usuário.
    """
    t = text.lower()
    t = re.sub(r"https?://\S+", "<url>", t)
    t = re.sub(r"(/[\w.\-@]+){2,}/?", "<path>", t)
    t = re.sub(r"\b[0-9a-f]{12,}\b", "<hex>", t)
    t = re.sub(r"\b\d+(\.\d+)?\b", "<n>", t)
    return " ".join(t.split())[:width]


def _find_templates(
    messages: list[dict], min_sessions: int
) -> tuple[set[str], list[tuple[str, int]]]:
    """Detecta mensagens-template estatisticamente, sem heurística de idioma.

    Um 3-grama é "espalhado" se aparece em muitas sessões distintas. Uma
    mensagem longa cuja maioria dos seus 3-gramas é espalhada é template de
    prompt (ex.: boilerplate de agente com slots variáveis) — feedback
    espontâneo usa fraseado próprio e não atinge a cobertura.
    """
    n_sessions = len({m["session_id"] for m in messages})
    sess_df: dict[str, set[str]] = defaultdict(set)
    for m in messages:
        toks = tokenize(m["text"])
        for tg in _ngrams(toks, 3):
            sess_df[tg].add(m["session_id"])
    thr = max(min_sessions, math.ceil(n_sessions * 0.01))
    high = {tg for tg, ss in sess_df.items() if len(ss) >= thr}

    template_sessions: list[int] = []  # ids dos objetos-mensagem marcados como template
    count = 0
    example = ""
    for m in messages:
        if len(m["text"]) < 80:
            continue
        toks = tokenize(m["text"])
        tgs = _ngrams(toks, 3)
        if len(tgs) < 5:
            continue
        cov = sum(1 for tg in tgs if tg in high) / len(tgs)
        if cov >= 0.5:
            template_sessions.append(id(m))
            count += 1
            if not example:
                example = " ".join(m["text"].split())[:90]
    return template_sessions, [(example, count)] if count else []


def _q(s: str) -> str:
    return "'" + s.replace("'", "''") + "'"


def mine_lexicon(
    kept: list[dict],
    lex,
    *,
    threshold: float,
    strong: float,
    min_support: int,
    min_lift: float,
    max_per_theme: int,
    max_complaint: int,
    params_desc: str,
) -> tuple[str, dict]:
    """Gera (toml_text, resumo) com regras candidatas a partir do histórico."""
    seen: set[str] = set()
    deduped: list[dict] = []
    for m in kept:
        key = " ".join(m["text"].split()).lower()[:300]
        if key in seen:
            continue
        seen.add(key)
        deduped.append(m)
    kept = deduped

    # templates (prompts de agente/boilerplate repetido) saem da mineração
    boilerplate_ids, templates = _find_templates(kept, min_sessions=3)
    n_boiler = len(boilerplate_ids)
    kept = [m for m in kept if id(m) not in boilerplate_ids]

    all_texts = [m["text"] for m in kept]
    global_counts, global_size = _doc_freqs(all_texts)

    by_theme: dict[str, list[dict]] = defaultdict(list)
    for m in kept:
        if m.get("top_theme"):
            by_theme[m["top_theme"]].append(m)

    existing_theme_pats = [
        r.pattern for t in lex.themes for r in t.rules
    ] + lex.noise.patterns + [r.pattern for r in lex.complaint]
    existing_complaint_pats = [r.pattern for r in lex.complaint]

    lines: list[str] = [
        f"# Lexicon mined from session history — generated by `chow mine` "
        f"on {datetime.now():%Y-%m-%d %H:%M}",
        f"# Parameters: {params_desc}",
        "#",
        "# REVIEW ARTIFACT: delete the rules that don't make sense and use this",
        "# file with --lexicon. Re-running mine regenerates it from current history.",
        "",
        "schema = 1",
        "",
    ]
    if templates:
        lines += [f"# {n_boiler} messages excluded from mining: they look like "
                  "agent-prompt templates (repeated skeleton across sessions):", ""]
        for ex, n in templates[:5]:
            lines.append(f"#   ({n}x) “{ex}…”")
        lines.append("")
    summary: dict[str, int] = {}

    # regras por tema: termos distintivos das mensagens daquele tema
    for theme in lex.themes:
        msgs = by_theme.get(theme.name, [])
        if len(msgs) < min_support:
            continue
        found = _distinctive(
            [m["text"] for m in msgs], len(msgs),
            global_counts, global_size,
            existing_theme_pats,
            min_support, min_lift, max_per_theme,
        )
        if not found:
            continue
        summary[theme.name] = len(found)
        lines += ["[[theme]]", f'name = "{theme.name}"',
                  'description = ""', 'hint = ""', ""]
        for term, lift, support in found:
            lines += [
                f"# suporte {support} · lift {lift}",
                "[[theme.rules]]",
                f"weight = {_weight_from_lift(lift)}",
                f"pattern = {_q(r'\b' + re.escape(term).replace(r'\\ ', ' ') + r'\b')}",
                f'label = "{term} (minerado)"',
                "",
            ]

    # marcadores de reclamação: termos distintivos das mensagens mais fortes
    strong_msgs = [m["text"] for m in kept if m["complaint_score"] >= strong]
    other_msgs = [m["text"] for m in kept if m["complaint_score"] < strong]
    if len(strong_msgs) >= min_support and len(other_msgs) >= global_size // 4:
        found = _distinctive(
            strong_msgs, len(strong_msgs),
            global_counts, global_size,
            existing_complaint_pats,
            min_support, min_lift, max_complaint,
        )
        if found:
            summary["<complaint>"] = len(found)
            lines += ["# Complaint markers (high-score messages)", ""]
            for term, lift, support in found:
                lines += [
                    f"# suporte {support} · lift {lift}",
                    "[[complaint]]",
                    f"weight = {_weight_from_lift(lift, cap=4.0)}",
                    f"pattern = {_q(r'\b' + re.escape(term).replace(r'\\ ', ' ') + r'\b')}",
                    "",
                ]

    return "\n".join(lines), summary
