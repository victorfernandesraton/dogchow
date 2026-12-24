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
├── cli.py          # CLI: default = curar (interactions.json + report.md);
│                   # subcomandos report/digest/evidence/init/init-agents/clean/upgrade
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
├── report.py       # helpers de tema + relatório da camada de estatísticas
│                   # (ranking por tema — NÃO é o report.md default)
├── brief.py        # brief prescritivo (diretrizes com contagem/alvo/evidência)
├── evidence.py     # ids estáveis + candidatos.csv/tsv com filtros
├── agentsdoc.py    # bloco idempotente no AGENTS.md do projeto analisado
└── i18n.py         # gettext + current_lang() para metadados bilíngues do TOML
```

Saída dos artefatos: **`<root>/.chow/`** do projeto analisado —
`interactions.json` (dado, escrita ATÔMICA) e `report.md` (documento
único: estatísticas automáticas de dores recorrentes por tema + dossiê
de interações por sessão + taxonomia de julgamento). NÃO existem mais
`results.json`, `lexicon.generated.toml`, `dossier.md` nem `brief.md` —
se um agente citar esses arquivos, está desatualizado.

Scoring pool: workers automáticos (`min(4, cpu_count)`); override por
`--workers N` ou env `CHOW_WORKERS=N` (precedência flag > env > auto);
`1` desliga o pool. Pool só dispara em corpus >= 800 interações.

Colheita INCREMENTAL: `state.json` guarda o watermark da última colheita;
por padrão só as SESSÕES ATIVAS desde então são re-extraídas e mescladas
por id (fresh vence — interações crescem). `--full` re-extrai a janela
toda (--since). NUNCA deixe o set vazio de sessões degradar para
extração total (bug dos 12k); escrita de JSON sempre atômica (kill no
meio truncava o corpus).

## Comandos essenciais

```bash
uv sync                                  # setup (hatchling; runtime zero deps;
                                         #   ruff + ty no [dependency-groups] dev)
uv run chow --version
uv run ruff check .                      # lint — obrigatório antes de commit
uv run ruff format .                     # formatação
uv run ty check .                        # type-check — obrigatório antes de commit
```

### install.sh (curl | bash)

A forma principal de instalação é o instalador `install.sh` na raiz:
`curl -fsSL https://raw.githubusercontent.com/victorfernandesraton/dogchow/main/install.sh | bash`
— resolve a última tag pela API do GitHub (ou `CHOW_VERSION`), exige Python
3.12+ e instala por **pipx > uv tool > venv isolada** (fallback em
`~/.local/share/chow/venv`, bin em `~/.local/bin/chow`). Qualquer mudança que
quebre `pip install .` ou o layout do pacote **quebra o instalador** — rode o
script num HOME de teste antes de commitar (`CHOW_INSTALL=venv`).

### requirements.txt (suporte a pip — REGENERAR sempre que deps mudarem)

O runtime do chow é zero-dep, mas o projeto é instalável também por **pip**
(`pip install .`, `pip install git+…`, `pip install -r requirements-dev.txt`).
Os dois arquivos são gerados pelo **uv** e precisam acompanhar qualquer
mudança de dependência — adicione/remova/atualize com `uv add --group dev …`
ou `uv lock --upgrade` e rode:

```bash
uv export --format requirements-txt --no-hashes --no-dev --no-emit-project \
    -o requirements.txt
uv export --format requirements-txt --no-hashes --group dev --no-emit-project \
    -o requirements-dev.txt
```

`requirements.txt` fica vazio de deps (prova do zero-dep); `requirements-dev.txt`
traz ruff + ty para quem desenvolve com pip. **Commitar os dois junto** do
commit que mexeu na dependência — sem isso, quem instala por pip fica com
versão desalinhada do ferramental.
uv run chow --root <projeto>             # análise completa
uv tool install --reinstall --force ~/git/personal/dogchow   # propagar p/ global
```

## Regras invariantes (não negociáveis)

1. **Zero dependências de runtime** — stdlib Python (>= 3.12) apenas; `ruff`
   e `ty` vivem no grupo dev (`[dependency-groups]`) e não tocam o runtime.
   Qualquer PR que introduz dependência de runtime precisa justificar por que
   stdlib não resolve.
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
8. **Log via `logging`** — debug/timing com `chow/log.py` (`--verbose` ou
   env `CHOW_VERBOSE=1`); nada de `print` de debug no código. A saída do
   usuário fica no `print` (stdout), o log vai para **stderr**.
9. **Estatísticas são parte do report, heurística nunca é julgamento** — o
   report.md embute, automaticamente no primeiro comando, o ranking de dores
   recorrentes por tema (léxico de classificação = dado no TOML), sempre
   rotulado como pistas de leitura, nunca conclusões. Nada exige segundo
   comando; preferência de desenho: análise orgânica (dossiê + taxonomia).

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

- **Sem `# noqa`, `# type: ignore` ou arquivos de exceção** — problemas de
  lint/tipo se consertam no código (tipagem real, import limpo, narrowing com
  `if x is None: self.fail(...)`); a config de tool é única no pyproject.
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

`tests/` (56 testes unittest): fixtures sintéticas de sessões (JSONL +
SQL dump mínimo) cobrindo extração/pairing/ações, escopo git, merge de
léxico em camadas, ruído, curadoria, dossier/digest/report nos dois
idiomas, evidence e os COMANDOS da CLI (`tests/test_cli.py`, in-process
com stdout capturado). Sem rede, sem dependências. Rodar:
`uv run python -m unittest discover -s tests -t .`

## Dívidas e roadmap

[TODO.md](TODO.md) — mantenha atualizado: tarefa concluída sai do todo e o
changelog (quando existir) ganha a linha.
