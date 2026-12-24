# AGENTS.md — dogchow (chow)

**Quando ler:** qualquer tarefa neste repo. Este arquivo define as regras do
projeto, o mapa do código e as armadilhas conhecidas.

← Roadmap e dívidas: [TODO.md](TODO.md)

## O que é

`chow` (distribuição PyPI: `dogchow`) — dogfooding para agentes de IA: extrai as
**interações reais do usuário** (mensagem + resposta do agente, o par) das
sessões em **OpenCode** (SQLite em `~/.local/share/opencode/opencode.db`,
esquemas `session_v2`/`session_message` + fallback legado
`session`/`message`/`part`) e **Claude Code** (`~/.claude/projects/*/*.jsonl`),
e entrega ao harness um **dossiê autocontido** para **julgamento orgânico**: o
que deve virar regra (doc), instrução de agente (agentic), configuração
(harness) ou código. A tese do projeto: o material já existe; chow curadoria,
o julgamento é de leitura — **sem eurística obrigatória**.

Licença GPL-3.0-or-later (inbound=outbound; SPDX header em todos os fontes).

## Mapa do código

```
chow/
├── cli.py          # CLI: default = curar (interactions.json + dossier.md +
│                   # brief.md); subcomandos dossier/digest/brief/evidence/
│                   # signals(mine|discover|report)/init/init-agents/clean/upgrade
├── opencode.py     # extrator OpenCode: INTERAÇÃO (user + reply + actions de
│                   # tool parts) — v2 + legado, dedupe por id, subagente fora
├── claude.py       # extrator Claude Code: interação com actions de tool_use
├── interactions.py # curadoria: marca noisy (não descarta), interactions.json
├── dossier.py      # dossiê por sessão/flat + digest de onboarding
├── scope.py        # contexto git (superprojeto/submódulo/repo simples),
│                   # .gitmodules, repos.toml, normalização de caminhos
├── noise.py        # filtro de ruído (approvals/patterns/min_len do TOML)
├── lexicon.py      # carrega léxico TOML em camadas com merge; scoring
├── lexicon.toml    # léxico embutido (DEFAULTS do projeto — fonte da verdade)
├── lexicon       /locale/pt_BR/LC_MESSAGES/chow.{po,mo}  # gettext (msgids EN)
├── mine.py         # mineração por lift + detector de templates + discover
├── report.py       # report.md + results.json + helpers de tema (dados do TOML)
├── brief.py        # brief prescritivo (diretrizes com contagem/alvo/evidência)
├── evidence.py     # ids estáveis + candidatos.csv/tsv com filtros
├── agentsdoc.py    # bloco idempotente no AGENTS.md do projeto analisado
└── i18n.py         # gettext + current_lang() para metadados bilíngues do TOML
```

Saída dos artefatos: **`<root>/.chow/`** do projeto analisado
(interactions.json, dossier.md, brief.md; signals: signals.json,
signals-report.md, lexicon.generated.toml, candidates.csv).

## Comandos essenciais

```bash
uv sync                                  # setup (hatchling, zero deps)
uv run chow --version
uv run chow --root <projeto>             # análise completa
uv tool install --reinstall --force ~/git/personal/dogchow   # propagar p/ global
```

## Regras invariantes (não negociáveis)

1. **Zero dependências** — stdlib Python (>= 3.12) apenas. Qualquer PR que
   introduz dependência precisa justificar por que stdlib não resolve.
2. **Configs 100% em EN** — slugs de tema, labels, patterns,
   display/description/hint do TOML: inglês. Português aparece **somente na
   saída**, via catálogo gettext (EN→PT). Nada de chaves de tema no código:
   `Theme.display/description/hint` vêm do TOML (`_pick` em `report.py`
   traduz via gettext quando lang=pt).
3. **Todo texto de UI novo passa por `_()`** (msgids em EN) e entra no
   `chow.po` + `msgfmt` → `.mo`. Verificações: rodar `--lang pt` e `--lang en`
   e conferir que não há resíduo do outro idioma fora de citações.
4. **Regras propostas precisam casar no texto cru** — `raw_support > 0` no
   `_distinctive`. Bigramas formados por stopword-bridging ("nada de usar" →
   "nada usar") são regras fantasma e já causaram bugs; nunca reintroduzir.
5. **Configs/sessões são sensíveis** — `.chow/` e `results/` nunca são
   commitados; o que o chow lê (histórico de sessões) fica local.
6. **Dedupes comparam o termo cru**, não `re.escape(term)` (que escapa o
   espaço e quebra o match).
7. **Python puro e legível** — sem ORM/abstrações antecipadas; funções
   compartilhadas (`_extract_messages`, `_score_messages`, `_render_and_write`)
   são o ponto de extensão.
8. **Julgamento é orgânico; heurística é opcional** — a camada de sinais
   (temas, complaint_score, lift, discover) nunca filtra nem decide o caminho
   default; no brief ela entra rotulada como "Signals" (pistas, não conclusões).
   Prefira análise orgânica (dossiê + taxonomia doc/agentic/harness/code) a nova
   eurística quando houver dúvida de desenho.

## Versionamento e release

- `pyproject.toml` (`version`) e `chow/__init__.py` (`__version__`) sempre
  juntos; bump só em mudança visível.
- **Tag assinada por release**: `git tag -s vX.Y.Z -m "vX.Y.Z — resumo"` —
  o repo tem config local de assinatura (chave GitHub do dono).
- **Bump de versão NÃO é necessário para propagar código**: `chow upgrade`
  lê o `uv-receipt.toml` e reinstala da fonte original (`--reinstall --force`).
- O binário global (`~/.local/share/uv/tools/dogchow`) **envelhece silenciosamente**
  — depois de mudar código, sempre rodar `chow upgrade` ou reinstall antes de
  testar pelo comando global. Erros de "código não aplicado" quase sempre são isto.

## Armadilhas conhecidas

- **Shadowing de `_`** (gettext): variáveis descartadas `_, x = ...` ou
  `for _, y in ...` em funções que usam `_()` quebram o runtime com
  `UnboundLocalError`/`TypeError`. Descartes nomeados (`_kept`, `_c`).
- **`re.escape` escapa espaço** (`"nada usar"` → `"nada\ usar"`) — use o termo
  cru para comparações e `.replace("\\ ", " ")` ao construir patterns.
- **Herde do esquema v2 + legado do OpenCode** — o legado para de escrever em
  algum momento histórico; dedupe por id de mensagem é obrigatório.
- **`uv tool upgrade` só reinstala quando a versão muda** — por isso o
  receipt flow do `chow upgrade`.
- **Detectores de template** (`_find_templates`) usam trigramas repetidos entre
  sessões — não "otimizar" sem rodar contra um corpus real (falsos positivos
  engolem feedback legítimo).

## Testes (a criar — ver TODO.md)

Ao introduzir `tests/`: fixtures sintéticas de sessões (JSONL + SQL dump
mínimo), cobrindo noise filter, merge de léxico em camadas, lift/mining,
render de report/brief nos dois idiomas e `normalize_directory`. Sem rede,
sem dependências.

## Dívidas e roadmap

[TODO.md](TODO.md) — mantenha atualizado: tarefa concluída sai do todo e o
changelog (quando existir) ganha a linha.
