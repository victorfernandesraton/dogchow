# chow — dogfooding your agent sessions

[![CI](https://github.com/victorfernandesraton/dogchow/actions/workflows/ci.yml/badge.svg)](https://github.com/victorfernandesraton/dogchow/actions/workflows/ci.yml)

[![License: GPL-3.0-or-later](https://img.shields.io/badge/license-GPL--3.0--or--later-blue.svg)](LICENSE)


## Why

Every time you correct an AI agent — "no, don't mock that", "I told you to run
the real tests" — that feedback evaporates with the session. A week later a
different session (or a different agent) makes the same mistake, and you
explain it again. The knowledge exists, but it lives locked inside your session
history instead of inside the rules your agents actually follow.

chow closes that loop. It reads your **real user interactions** (your message +
the agent's reply, the pair) from **OpenCode** (`~/.local/share/opencode`)
and **Claude Code** (`~/.claude/projects/*`) sessions, curates out the noise
(approvals, warmups, menu picks) and produces a single self-contained
**dossier** for organic judgment: for each recurring pain, you decide what it
should become —

* **doc** — a rule in `AGENTS.md`/`README.md`
* **agentic** — a subagent/agent instruction
* **harness** — a config change in OpenCode
* **code** — an actual fix in the codebase
* or **nothing** — a one-off that doesn't generalize

The thesis: **the material is already there** — you've been writing the
requirements document all along, one complaint at a time. chow curates it;
the judgment is yours, from reading. No mandatory heuristic decides for you:
the built-in lexicon only surfaces *hints* (recurring-pain statistics by
theme), and every claim in the report is backed by evidence ids you can
inspect and reject.

## Install

```bash
curl -fsSL https://raw.githubusercontent.com/victorfernandesraton/dogchow/main/install.sh | bash
#    ↑ installs from GitHub (pipx > uv tool > isolated venv fallback);
#      pin a version with: CHOW_VERSION=v1.1.0 curl -fsSL … | bash
pip install /path/to/dogchow                # pip works too (zero runtime deps)
pip install git+https://github.com/victorfernandesraton/dogchow.git
pip install -r requirements-dev.txt         # dev tooling (ruff + ty) from a checkout
uv tool install /path/to/dogchow            # from a local path
uv tool install git+https://github.com/you/dogchow  # dist name: dogchow  # from git

# or pipx
pipx install /path/to/dogchow

# or without installing
uv run chow --help
```

## Usage

```bash
# full analysis of the git repo you're standing in (results go to <root>/.chow/)
chow

# options
chow --root ~/git/myproject \
  --since 90d \                      # window: Nd / Nw / Nm / Ny / YYYY-MM-DD
  --source both \                    # opencode | claude | both
  --exclude app,metrics-hub \        # repos out of scope
  --threshold 2 \                    # min complaint_score to be a candidate
  --top 10 \                         # examples per theme in the report
  --out .chow/report.md \          # Markdown report (default: <root>/.chow/report.md)
  --lexicon my-lexicon.toml          # extra lexicon layer (see below)
```

### Self-update

```bash
chow upgrade            # detects how it was installed and upgrades itself:
                        #   uv tool install -> uv tool upgrade dogchow
                        #   pipx            -> pipx upgrade dogchow
                        #   local repo      -> git pull --ff-only + uv sync
chow upgrade --check    # show install method + current version only
```

### Evidence tables (csv/tsv)

The evidence table (`chow evidence`) covers every interaction with a
(columns: `id, date, repo, theme, score, terms, text`). Each candidate has a
**stable 8-char id**, so agents (and the report) cite evidence by id instead
of quoting text.

```bash
chow evidence                                   # csv to stdout (all candidates)
chow evidence --format tsv                      # tab-separated
chow evidence --theme testes --repo popapi      # scoped
chow evidence --theme testes --min-score 10 --limit 5
chow evidence --out .chow/evidence.tsv --format tsv
```

```bash
chow report --stdout                  # print the report instead of writing
chow digest popbff --since 14d        # context onboarding for a new session
chow evidence --repo popapi           # filterable evidence table (csv/tsv)
chow --full --since 90d               # ignore the watermark, re-extract all
chow clean                            # remove .chow/ artifacts
chow --verbose                        # log: startup time + per-op timings
```

### Document the tool in the project (`chow init-agents`)

```bash
chow init-agents            # injects an idempotent block (between
chow init-agents --lang en  #   <!-- chow:start --> / <!-- chow:end --> markers)
chow init-agents --dry-run  #   into <root>/AGENTS.md so every agent in the repo
                            #   knows the tool, the artifacts and the commands
```

### Helper commands

```bash
chow report --stdout [--group session|score]   # regenerate/print report.md
chow digest [repo] [--since N]                 # context onboarding for a new session
chow evidence [--format csv|tsv] [--theme T] [--repo R] [--min-score N]
chow clean [--dry-run]                         # remove .chow/ artifacts
```

Full cycle:

```bash
chow                       # one command: interactions.json + report.md
chow clean                 # start over
```

### Git context detection

The tool detects what kind of root it is analyzing and adapts the scope:

| Context | Detection | Scope |
|---|---|---|
| **Superproject** with submodules | `.git/` dir + `.gitmodules` | root + submodules (from `.gitmodules`, `repos.toml`, and first-level dirs on disk) |
| **Submodule root** | `.git` is a *file* pointing to `<super>/.git/modules/<name>` | only that repo (its subdirectories are not repos) |
| **Plain repo** | `.git/` dir, no submodules | the root |
| **Outside a repo** | no `.git` found walking up | the given directory |

The detected context is printed in the first line of the run, and the default
output location is always the analyzed root's `.chow/` directory
(`<root>/.chow/report.md` and `interactions.json`).
Tip: add `.chow/` to the root's `.gitignore` if you don't want the reports
versioned.

Env vars: `OPENCODE_DB` (OpenCode SQLite path), `CLAUDE_PROJECTS` (Claude Code
projects dir), `XDG_CONFIG_HOME` (user lexicon location),
`CHOW_WORKERS` (scoring pool workers; `1` disables the pool),
`CHOW_VERBOSE=1` (verbose log to stderr).

Scoring pool: automatic (`min(4, cpu_count)`) on large corpora; override with
`--workers N` or `CHOW_WORKERS=N`; `--workers 1` = inline scoring.

## Lexicon: no hardcoded rules

All classification lives in TOML. Resolution order (later layers win):

1. **bundled** default shipped with the package (`chow/lexicon.toml`)
2. **user**: `~/.config/chow/lexicon.toml`
3. **project**: `<root>/.chow.toml`
4. **explicit**: `--lexicon <path>` (repeatable by chaining runs)

Merge semantics between layers:

* `[[complaint]]` — rules **accumulate** (every layer counts);
* `[[theme]]` — new themes are added; existing themes get new rules
  **accumulated**, and `description`/`hint` overwritten when non-empty;
* `[noise]` — `approvals`/`patterns` accumulate; `min_len` overrides.

Start from the default and edit:

```bash
chow init               # copies the bundled lexicon.toml to ./
# edit lexicon.toml: add/remove rules per theme, weights, complaint markers…
chow --root ~/git/myproject --lexicon lexicon.toml
```

Lexicon format:

```toml
schema = 1

[[complaint]]                       # complaint markers -> complaint_score
weight = 4.0
pattern = 'eu j[áa] falei'

[[theme]]
name = "testes"
description = "Tests (e2e vs mock, fixtures, suite organization)"
hint = "improves: test skills, AGENTS.md test sections"

  [[theme.rules]]
  weight = 2.5
  pattern = '\bt?testes?\b'
  label = "teste"

[noise]                             # what gets discarded before scoring
min_len = 15
approvals = ["sim", "ok", "lgtm"]
patterns = ['^\s*\d{1,2}\s*$', '\(Recomendado\)']
```

## Output

* `report.md` — the single document: judgment task, taxonomy
  (doc/agentic/harness/code/nothing), automatic recurring-pain statistics by
  theme (with counts and evidence ids) and the interaction dossier
  (user + agent reply + actions, grouped by session).
* `interactions.json` — every interaction, including the marked-noisy ones,
  for further processing (e.g. LLM fine-classification).

## How it works

1. **Scope** — reads `repos.toml` at the root (plus first-level dirs on disk),
   excludes requested repos; sessions under `.git/modules/<repo>` and
   `worktrees/<repo>/*` map to the submodule.
2. **Extraction** — OpenCode: `session_v2` + `session_message` (current
   schema, full history) with legacy `session`+`message`+`part` fallback,
   deduped by message id; subagent sessions (`parent_id` set) are excluded.
   Claude Code: `type=user` lines whose `cwd` is in scope, skipping
   `tool_result` and sidechains.
3. **Curation** — noise is MARKED (never dropped): "ok", "lgtm"…, bare
   numbers, multiple-choice answers (`(Recomendado)`), warmups; configurable
   via `[noise]`. Marked interactions stay in `interactions.json` and are
   simply left out of the report.
4. **Statistics** — the report embeds, automatically, the recurring-pain
   ranking by theme (weighted theme rules + complaint markers from the
   lexicon) — hints for your reading, never the judgment.

## Adjusting rules

Rules live in TOML (see "Lexicon" above). When the report shows false
positives/negatives, edit your lexicon layer — the report's statistics are
computed from it on every run.

## License

GPL-3.0-or-later — see [`LICENSE`](LICENSE). Contributions are
inbound=outbound: by contributing you agree your code is released under the
same license.

What is **yours** (not covered by this license):

* the **TOML lexicons** you write (including your `.chow.toml` and custom
  lexicon layers) — they are your data;
* the **artifacts** chow generates in your project's `.chow/` directory
  (reports, evidence tables, briefs) — they come from your own session
  history.

These are data the tool reads/writes, not derivatives of the tool, so no
license of this project applies to them.
