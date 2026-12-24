# TODO — dogchow (chow)

Roadmap para evoluir o chow de "análise" para "telemetria de qualidade de
agente com assinatura própria". Ordem por valor; marque ao concluir.

## 1. Fundamentos — matar a cara de teste

- [x] **`tests/` com fixtures sintéticas** (37 testes unittest: extração/pairing/ações, escopo, léxico, ruído, dossiê, digest, brief, evidence) — JSONL mínimo + dump SQLite mínimo
      cobrindo: `noise.is_noise`, merge de léxico em camadas (incl. `remove`
      futuro), `_distinctive` (raw_support), `_score_messages`,
      `report.render_markdown` + `brief.render_brief` nos dois idiomas,
      `scope.normalize_directory` (superprojeto/submódulo/repo simples/fora).
      Sem rede, sem dependências.
- [x] **CI GitHub Actions** — roda em push de `main` e toda tag `v*` (e
      manual): ruff check, ruff format --check, ty e unittest nas versões
      3.12/3.13/3.14, com badge.
- [x] **Lint + type-check** — ruff + ty no grupo dev, zero avisos;
      falta só o CI rodá-los.
- [ ] **`CHANGELOG.md`** — narrativa por release, à mão (as tags assinadas
      v0.1.0 → v0.11.0 já contam a história).
- [ ] **Publicar no PyPI** (aguardando decisão de nome público) — `pipx/uvx install` direto do registro; primeira
      versão pública é marco.
- [ ] **Demo no README** — asciinema/GIF do `chow → chow digest popbff`.

## 2. Identidade — a cara do cachorro

- [ ] **Voz no UI** — a nota do update deixa de ser `[note]` e vira 🐕 `bark:`;
      evidências = `kibble`, brief = `bowl` (jerga leve no README, não no CLI).
- [ ] **Output com craft** — barra de proporção ANSI por tema no stdout;
      rodapé `— chow v0.11.0 · 3.102 msgs farejadas`.
- [ ] **`chow retrospective --year 2026`** — a feature-assinatura: "este ano
      seus agentes te irritaram N vezes; pecado nº1: mock (54×); a regra que
      mais te salvou: …". Conteúdo pessoal publicável (post de blog).
- [ ] **README com a história** — "your agents eat your patience. this tool
      turns it into dogfood." + demo.

## 3. Ritual — o que faz virar seu ao longo do tempo

- [x] **Colheita incremental** — watermark em `state.json`, merge por id,
      sessões ativas re-extraídas por inteiro (growth-safe), pool de scoring
      em corpus grande (6,4s → 2,3s no popapp).
- [ ] **Colheita mensal agendada** — `chow` na primeira sexta (cron do
      OpenCode ou dotfiles); o report cai no repo para o ciclo de julgamento.
      O histórico das colheitas = diário do projeto.
- [ ] **Léxico pessoal nos dotfiles** — `~/.config/chow/lexicon.toml`
      versionado no `.dotfiles`: irritações recorrentes que seguem entre
      máquinas.
- [ ] **`.chow.toml` do popapp commitado** — config do repo como contrato,
      revisada por PR como qualquer código.
- [ ] **`chow trend`** — sparkline ANSI de reclamações/semana por tema; sua
      curva, seu dado.

## 4. Telemetria (futura) — medir violação, não só reclamação  ★

- [ ] **Detector de violação** — cada regra adotada vira um
      padrão verificável no *comportamento do agente*: "nada de mock, levanta o
      app" → chow varre as sessões e detecta o agente usando mock → violação,
      com id de evidência. Nunca filtra o caminho default (invariante 8).
- [ ] **Métrica `violations/mês` por regra** — ao lado de
      reclamações/mês; responde "depois de codificar a regra, o agente parou?".
- [ ] **Pass LLM sobre `interactions.json`** — destilação por intenção + dedupe
      semântico dos candidatos (o campo JSON existe para isso desde v0.5.0 e
      nada o usa); classificação fina onde o determinístico tem teto.

## 5. Universal — multi-usuário e integração

- [ ] **Multi-usuário** — merge de histórias de devs do mesmo time, dedupe
      entre vozes, "este erro custou a 4 devs".
- [ ] **MCP server** — `list_candidates`, `theme_stats`, `get_message(id)`,
      `verify(proposal)` como tools para os harnesses consultarem sob demanda.
- [ ] **`chow lexicon`** — imprime o léxico efetivo mesclado, com origem de
      cada regra (`pacote | ~/.config | .chow.toml | --lexicon`).
- [ ] **`remove = true` no merge de temas** — remover tema embutido via
      camada do usuário (hoje o merge é aditivo; zerar pesos é gambiarra).
- [x] **`chow digest`** — onboarding de contexto por repo (regras adotadas,
      decisões recentes, vizinhos do stack) — concluído no v1.0.
- [ ] **Export** — relatórios → Markdown para o site pessoal / Obsidian.

## 6. Dívidas pequenas

- [ ] **Tema `processo` fino** — faltam patterns: ordem de deploy, contrato
      entre serviços, force-push (EN existe; PT não).
- [ ] **`harness` patterns mais bilíngues** — "ferramenta"/"sessão" PT sem
      par EN além de tool calling.
- [ ] **Tradução no catálogo para temas customizados** — documentar/automatizar
      a adição de entradas `chow.po` quando um tema novo é adotado.
- [ ] **`discover` em outros idiomas** — EMOTION regex e stopwords PT/EN
      específicos por locale (`chow/locale/<lang>/stopwords.txt`?).
