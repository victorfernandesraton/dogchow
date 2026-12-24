"""Léxico de reclamações/pedidos de mudança e clustering temático.

Dois conjuntos de regras:

* ``THEME_RULES`` — padrões por tema, cada um com um rótulo legível para o
  relatório. Temas: arquitetura, local-de-arquivo, componentes, testes,
  processo (git/branches), skills-e-agents-md, harness.
* ``META_RULES`` — marcadores de reclamação ("de novo", "eu já falei",
  "não era pra", "nada de", "deveria"...), somados no ``complaint_score``.
"""

from __future__ import annotations

import re
from collections import Counter

THEMES = [
    "arquitetura",
    "local-de-arquivo",
    "componentes",
    "estilo-de-codigo",
    "testes",
    "processo",
    "skills-e-agents-md",
    "harness",
]


def _c(*patterns: str) -> re.Pattern[str]:
    """Compila um padrão alternado, case-insensitive."""
    return re.compile("|".join(patterns), re.IGNORECASE)


THEME_RULES: dict[str, list[tuple[float, re.Pattern[str], str]]] = {
    "arquitetura": [
        (3.0, _c(r"\barquitetur"), "arquitetura"),
        (2.5, _c(r"\bcamadas?\b"), "camada"),
        (2.0, _c(r"\bresponsabilid"), "responsabilidade"),
        (2.0, _c(r"\bdono\b"), "dono"),
        (2.0, _c(r"\bcontratos?\b"), "contrato"),
        (2.0, _c(r"\bdesacop|\bacopla"), "acoplamento"),
        (2.0, _c(r"subm[óo]dulos?\b"), "submódulo"),
        (2.0, _c(r"m[ée]todo privad|classe privad|expor tudo"), "encapsulamento"),
        (2.0, _c(r"\binje[çc][ãa]o|\bdi\b"), "injeção de dependência"),
        (1.5, _c(r"\bfluxos?\b"), "fluxo"),
        (1.5, _c(r"\bmonorepo\b"), "monorepo"),
        (1.5, _c(r"\borquestr"), "orquestração"),
        (1.0, _c(r"\bquem (chama|decide|valida)\b"), "quem decide"),
        (1.0, _c(r"\bservi[çc]os?\b"), "serviço"),
        (1.5, _c(r"\bdomain\b|\binfra\b|\bcore\b|\brotas?\b"), "camada de código (domain/infra)"),
    ],
    "estilo-de-codigo": [
        (3.0, _c(r"\bproibid"), "proibido"),
        (2.5, _c(r"export (de|const|interface|type|function)|import (do|direto|de domain)"), "export/import"),
        (2.0, _c(r"\binterface[s]?\b|\btype[s]?\b de c[óo]digo"), "interface/type"),
        (1.5, _c(r"\btypes?\b|\btipos?\b"), "type/tipo"),
        (1.5, _c(r"\bm[ée]todos?\b|\bclasses?\b"), "método/classe"),
        (2.0, _c(r"\btry ?catch|early return|\bif ?guard"), "try-catch/early-return"),
        (2.0, _c(r"constante|constant|hardcod"), "constante/hardcode"),
        (2.0, _c(r"\bomit\b|\bdestrutur"), "destructuring/omit"),
        (1.5, _c(r"sufixo|prefixo|nomenclatura|conven[çc][ãa]o|nome de (usu[áa]rio|arquivo|vari[áa]vel|classe|metodo|m[ée]todo)"), "nomes/sufixos"),
        (1.5, _c(r"switch case|tern[áa]rio|\bif mesmo\b"), "switch/ternário"),
        (1.0, _c(r"\bestilo\b|idiom[áa]tico|padr[ãa]o de c[óo]digo|boas pr[áa]ticas"), "estilo"),
    ],
    "local-de-arquivo": [
        (3.0, _c(r"lugar (certo|errado|correto|errada)"), "lugar certo/errado"),
        (3.0, _c(r"(onde|em qual|qual) (pasta|diret[óo]rio|lugar|arquivo|local)"), "onde fica"),
        (2.5, _c(r"no lugar errado|fora do lugar"), "no lugar errado"),
        (2.0, _c(r"\bmover?\b|\bmova\b|\bmoveu\b"), "mover"),
        (2.0, _c(r"\brenomea|nome errado"), "renomear"),
        (2.0, _c(r"\bcriou? (em|no|na)\b"), "criou em"),
        (1.5, _c(r"\bna pasta|\bna raiz|\bno diret[óo]rio"), "pasta/raiz"),
        (1.0, _c(r"\bpaths?\b|\bcaminhos?\b|\bdiret[óo]rios?\b"), "path/diretório"),
        (1.0, _c(r"\bestrutura de pasta"), "estrutura de pastas"),
    ],
    "componentes": [
        (2.0, _c(r"\bendpoints?\b"), "endpoint"),
        (2.0, _c(r"\brotas?\b"), "rota"),
        (2.0, _c(r"\bschemas?\b|\bpayloa"), "schema/payload"),
        (2.0, _c(r"\bmigra[çc]|migrat"), "migração"),
        (2.0, _c(r"\bworkers?\b|\bfilas?\b|\bqueue\b"), "fila/worker"),
        (2.0, _c(r"\bcompose\b"), "compose"),
        (2.0, _c(r"\bneo4j|postgres|keycloak|couchdb|valkey|rabbitmq"), "infra (db/queue)"),
        (1.5, _c(r"\brealm\b|\bclient[s]? (no )?realm|\bnsfw\b|secrets?\b"), "realm/nsfw/secrets"),
        (2.0, _c(r"\beventos?\b|exchange|fanout|dlq"), "evento/exchange"),
        (2.0, _c(r"\bcolunas?\b|\btabelas?\b|\bbanco (de dados|do|da)\b|\bdatabase\b"), "banco/tabela/coluna"),
        (1.5, _c(r"\benv\b|vari[áa]vel de ambiente|\.env\b"), "env"),
        (1.0, _c(r"\b(cache|thumbnail|hls|transcode|s3|upload)\b"), "mídia/cache"),
        (1.0, _c(r"\bnotifica[çc]"), "notificação"),
        (1.0, _c(r"\btokens?\b (de|do|da)"), "token"),
    ],
    "testes": [
        (2.5, _c(r"\bt?testes?\b"), "teste"),
        (2.5, _c(r"\be2e\b"), "e2e"),
        (2.0, _c(r"sufixo|randomiza|usu[áa]rios? de teste|sint[ée]ticos"), "usuários de teste"),
        (2.0, _c(r"\bmock(?:s|ar|ando|ado|ado)?\b"), "mock"),
        (2.0, _c(r"\bfixtur"), "fixture"),
        (1.5, _c(r"\bt\.(after|before)\b|promise\.resolve"), "setup de teste"),
        (2.0, _c(r"\bun[íi]tari"), "teste unitário"),
        (1.5, _c(r"cobertura|node:test|vitest|jest\b"), "runner/cobertura"),
        (1.5, _c(r"\bsuites?\b|assertion|✖"), "suite/assertion"),
        (1.5, _c(r"levantando o app|sobe o app|sem mock"), "teste real vs mock"),
    ],
    "processo": [
        (2.5, _c(r"cherry.?pick"), "cherry-pick"),
        (2.0, _c(r"\bconflitos?\b"), "conflito de merge"),
        (2.0, _c(r"\bbranch\b"), "branch"),
        (2.0, _c(r"\bdeploys?\b"), "deploy"),
        (1.5, _c(r"\brebase|\bmerges?\b|\bstash\b"), "rebase/merge/stash"),
        (1.5, _c(r"\bcommits?\b"), "commit"),
        (1.0, _c(r"\bpush\b|\bpull request|\bprs?\b"), "push/PR"),
    ],
    "skills-e-agents-md": [
        (3.0, _c(r"\bskills?\b"), "skill"),
        (3.0, _c(r"\bagents?\.md\b|\bclaude\.md\b"), "AGENTS.md/CLAUDE.md"),
        (2.5, _c(r"\bregras?\b"), "regra"),
        (2.5, _c(r"\bignor(o|ou|ando|e)\b|n[ãa]o (leu|seguiu|respeitou|olhou|viu|obedeceu)"), "ignorou"),
        (2.0, _c(r"\bdocument|\bdocs/|\breadme\b"), "documentação"),
        (2.0, _c(r"\bprompts?\b"), "prompt"),
        (1.5, _c(r"\blembra(r|)\b|\besquece|esqueceu"), "lembrar/esquecer"),
        (1.0, _c(r"\bagentes?\b"), "agente"),
    ],
    "harness": [
        (3.0, _c(r"\bopencode\b|\bclaude code\b"), "OpenCode/Claude"),
        (2.5, _c(r"\bpermissions?|permiss[ãa]o"), "permission"),
        (2.5, _c(r"\bharness\b"), "harness"),
        (2.0, _c(r"\bplan mode|\bsubagent|\bworktree"), "plan/subagent/worktree"),
        (2.0, _c(r"\bdocker|rootless|container"), "docker"),
        (1.5, _c(r"\btokens?\b|\bcontexto\b"), "tokens/contexto"),
        (1.5, _c(r"\btools?\b|ferramenta|tool ?calling"), "tool/ferramenta"),
        (1.0, _c(r"\bsess[ãa]os?\b"), "sessão"),
    ],
}

META_RULES: list[tuple[float, re.Pattern[str]]] = [
    (4.0, re.compile(r"eu j[áa] falei|eu j[áa] disse|eu j[áa] pedi|eu j[áa] explico", re.IGNORECASE)),
    (4.0, re.compile(r"\bj[áa] falei\b|\bj[áa] disse\b|\bj[áa] pedi\b", re.IGNORECASE)),
    (4.0, re.compile(r"idiota|merda|\banta\b|burro|porra|droga|pqp|caralho", re.IGNORECASE)),
    (3.5, re.compile(r"de novo\b", re.IGNORECASE)),
    (3.0, re.compile(r"n[ãa]o era (pra|para)\b", re.IGNORECASE)),
    (3.0, re.compile(r"\bignor(o|ou|ando|e)\b|n[ãa]o (leu|seguiu|respeitou|olhou)", re.IGNORECASE)),
    (3.0, re.compile(r"\breverta|\breverte\b|\bdesfa[çc]a\b", re.IGNORECASE)),
    (2.5, re.compile(r"n[ãa]o [ée] (pra|para)\b", re.IGNORECASE)),
    (2.5, re.compile(r"\bnada de\b", re.IGNORECASE)),
    (2.5, re.compile(r"errado|errada", re.IGNORECASE)),
    (2.5, re.compile(r"por que voc|pq voc|porque voc", re.IGNORECASE)),
    (2.0, re.compile(r"\bdeveria\b|\bdevia\b|\bdev[êe]\b", re.IGNORECASE)),
    (2.0, re.compile(r"v[óo]c[êe] (n[ãa]o|nao)", re.IGNORECASE)),
    (2.0, re.compile(r"\bpq\b|por que\b", re.IGNORECASE)),
    (2.0, re.compile(r"nunca (as |use|usei|fa[çc]|crie|p[õo]e|importe|toque|mex)", re.IGNORECASE)),
    (2.0, re.compile(r"t[áa] dando erro|ta dando errado|dando erro", re.IGNORECASE)),
    (2.0, re.compile(r"\bfalta\b|\bfaltou\b", re.IGNORECASE)),
    (2.0, re.compile(r"sempre.*(errad|esquece|ignora)", re.IGNORECASE)),
    (1.5, re.compile(r"n[ãa]o quero\b", re.IGNORECASE)),
    (1.5, re.compile(r"\bquero\b", re.IGNORECASE)),
    (1.5, re.compile(r"ainda (da|d[á]|est[áa]|ta|fica)\b", re.IGNORECASE)),
    (1.5, re.compile(r"sempre (gere|use|prefira|consulte|coloque|fa[çc]a|implemente|mantenha|apague)", re.IGNORECASE)),
    (1.5, re.compile(r"\bcorrig|\barruma|\bconserta|\brefaz", re.IGNORECASE)),
    (1.0, re.compile(r"\bprecis(a|o)\b", re.IGNORECASE)),
    (1.0, re.compile(r"\bpode (tirar|remover|adicionar|acrescentar|colocar|mudar|trocar)\b", re.IGNORECASE)),
    (1.0, re.compile(r"\bnunca\b", re.IGNORECASE)),
    (1.0, re.compile(r"\bsempre\b", re.IGNORECASE)),
    (1.0, re.compile(r"\bmudar|\btrocar\b", re.IGNORECASE)),
]


def score_message(text: str) -> dict:
    """Classifica a mensagem: score por tema, tema dominante e complaint_score."""
    theme_scores = {t: 0.0 for t in THEMES}
    matched: dict[str, list[str]] = {t: [] for t in THEMES}
    for theme, rules in THEME_RULES.items():
        for weight, pat, label in rules:
            if pat.search(text):
                theme_scores[theme] += weight
                matched[theme].append(label)
    complaint = sum(w for w, pat in META_RULES if pat.search(text))
    top_theme = max(theme_scores, key=lambda t: theme_scores[t])
    if theme_scores[top_theme] == 0.0:
        top_theme = None
    terms = Counter(t for ts in matched.values() for t in ts)
    return {
        "theme_scores": theme_scores,
        "top_theme": top_theme,
        "matched_terms": [t for t, _ in terms.most_common(5)],
        "complaint_score": round(complaint, 1),
    }
