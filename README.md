# session-feedback

Analisa as sessões de **OpenCode** (SQLite em `~/.local/share/opencode/opencode.db`)
e **Claude Code** (JSONL em `~/.claude/projects/`) de um projeto, extrai as
mensagens do usuário, filtra ruído (aprovações, respostas de multiple-choice)
e ranqueia **reclamações e pedidos de mudança** por tema — para achar o que
melhorar em skills, AGENTS.md, docs e configuração do harness.

Zero dependências: Python 3.12+ stdlib puro (sqlite3, json, tomllib, argparse).

## Instalação

```bash
# com uv (recomendado)
uv tool install /caminho/para/session-feedback        # do caminho local
uv tool install git+https://github.com/voce/session-feedback  # do git

# ou pipx
pipx install /caminho/para/session-feedback

# ou sem instalar, de dentro do projeto
uv run session-feedback --help
```

## Uso

```bash
# análise completa do popapp, últimos 90 dias (defaults)
session-feedback --root ~/git/popapp

# opções
session-feedback --root ~/git/popapp \
  --since 90d \                        # janela: Nd / Nw / Nm / Ny / YYYY-MM-DD
  --source both \                      # opencode | claude | both
  --exclude app,metrics-hub \          # repos fora do escopo
  --threshold 2 \                      # complaint_score mínimo p/ candidata
  --min-len 15 \                       # tamanho mínimo de mensagem
  --top 10 \                           # exemplos por tema no relatório
  --out results/report.md \            # relatório Markdown
  --json results/results.json          # JSON com todas as mensagens classificadas
```

## Temas

| Tema | O que pega |
|---|---|
| `arquitetura` | camadas, fluxo entre serviços, responsabilidade, contratos |
| `local-de-arquivo` | "onde fica", pasta/diretório errado, mover/renomear |
| `componentes` | endpoints, schemas, eventos, migrações, infra (Neo4j, compose…) |
| `estilo-de-codigo` | exports, constantes, try/catch, nomes, convenções TS |
| `testes` | e2e vs mock, fixtures, organização de suite |
| `processo` | git, branches, conflitos, deploy |
| `skills-e-agents-md` | skills, AGENTS.md/CLAUDE.md, regras ignoradas, docs faltando |
| `harness` | OpenCode/Claude Code, permissions, docker, subagents, tokens |

## Saída

* `report.md` — resumo, ranking por tema (com termos mais comuns), exemplos
  reais por tema (data, repo, sessão, quote), correções recorrentes
  (score alto), breakdown por repositório e por mês.
* `results.json` — todas as mensagens mantidas e as candidatas, com scores
  por tema e termos casados. Útil para uma segunda passada (ex.: classificação
  fina por LLM).

## Como funciona

1. **Escopo** — lê `repos.toml` da raiz (mais subdiretórios de 1º nível em
   disco), exclui os repos pedidos; sessões em `.git/modules/<repo>` e
   `worktrees/<repo>/*` são atribuídas ao submódulo correspondente.
2. **Extração** — OpenCode: `session` + `message` + `part` (só `role=user`,
   parts `type=text`), leitura read-only; Claude Code: linhas `type=user`
   com `cwd` no escopo, ignorando `tool_result` e sidechains.
3. **Ruído** — descarta "sim", "ok", "continue", números soltos, respostas
   de multiple-choice (`(Recomendado)`), warmups.
4. **Scoring** — léxico PT-BR/EN ponderado por tema; marcadores de
   reclamação ("de novo", "eu já falei", "não era pra", "deveria"…)
   somam o `complaint_score`.

## Ajustar o léxico

As regras vivem em `session_feedback/lexicon.py` (`THEME_RULES` e
`META_RULES`). Quando o relatório mostrar falsos positivos/negativos,
ajuste pesos e padrões lá e rode de novo.
