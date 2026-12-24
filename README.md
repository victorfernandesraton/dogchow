# chow — dogfooding your agent sessions

[![License: GPL-3.0-or-later](https://img.shields.io/badge/license-GPL--3.0--or--later-blue.svg)](LICENSE)

Mines your **OpenCode** (SQLite at `~/.local/share/opencode/opencode.db`) and
**Claude Code** (JSONL at `~/.claude/projects/`) session history, extracts your
own messages, filters noise (approvals, multiple-choice answers, agent
boilerplate) and ranks **complaints and change requests by theme** — so you can
find out what to improve in your skills, AGENTS.md, docs and harness config.

**No hardcoded classification**: all rules (themes, weights, complaint markers,
noise) live in a TOML lexicon you can override, and a miner can **generate the
lexicon from your own history**. Zero dependencies — Python 3.12+ stdlib only.

## Install

```bash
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
  --json .chow/results.json        # JSON with every classified message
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

### Handoff to the harness (`chow brief`)

Every analysis also writes `.chow/brief.md` — a ready-made **prompt for the
harness** (OpenCode/Claude Code) that turns the feedback into permanent
improvements. The brief is **self-contained**: the CLI reads the report and embeds the
theme ranking, representative examples and the **full analysis report**
inline — the agent doesn't need to open any other file. The source files
(`results.json`, `lexicon.generated.toml`) are cited only as optional
references. It distills the data into **ready-made improvement directives** — grouped
by theme, with recurrence counts (54×, 28×…), affected repos and evidence
ids embedded. The agent does not write a proposal: it must first **clarify
its plan** (target file + exact wording per directive), **wait for your
explicit approval**, and only then apply — doc-only targets go straight to
the base branch, code follows the repo's own process.

```bash
chow brief               # regenerate .chow/brief.md from the last results.json
chow brief --stdout      # print the brief to stdout (no file)
chow brief --out -       # same, via the '-' convention
chow brief --stdout | wl-copy   # or pbcopy/xclip — paste straight into the prompt
# then tell the agent: "Read .chow/brief.md and do the task."
```

Localization via **gettext** (stdlib): instructions come out in English or
Portuguese.

```bash
chow brief --lang auto   # default: system locale (LC_ALL/LANG)
chow brief --lang pt     # force pt-BR
chow brief --lang en     # force English
```

Theme slugs and metadata (display/description/hint) are **English-only in
configs** — language-neutral data. Portuguese output comes from the gettext
catalog; a custom theme shows its slug until you add its metadata. Translations
live in `chow/locale/<locale>/LC_MESSAGES/chow.po` — compile with
`msgfmt chow.po -o chow.mo`.

### Evidence tables (csv/tsv)

Every analysis also writes `.chow/candidates.csv` — the evidence table
(columns: `id, date, repo, theme, score, terms, text`). Each candidate has a
**stable 8-char id**, so agents (and `chow brief`) cite evidence by id instead
of quoting text.

```bash
chow evidence                                   # csv to stdout (all candidates)
chow evidence --format tsv                      # tab-separated
chow evidence --theme testes --repo popapi      # scoped
chow evidence --theme testes --min-score 10 --limit 5
chow evidence --out .chow/evidence.tsv --format tsv
```

### Scoped brief

```bash
chow brief --theme testes --repo popapi --stdout    # focused handoff (~small)
chow brief --theme testes,estilo-de-codigo --stdout
chow brief --min-score 10 --stdout                  # only the loudest complaints
```

### Document the tool in the project (`chow init-agents`)

```bash
chow init-agents            # injects an idempotent block (between
chow init-agents --lang en  #   <!-- chow:start --> / <!-- chow:end --> markers)
chow init-agents --dry-run  #   into <root>/AGENTS.md so every agent in the repo
                            #   knows the tool, the artifacts and the commands
```

### Theme discovery (`chow discover`)

Proposes **new themes** from the messages that matched no theme — greedy
seed clustering over recurring n-grams (emotion/insults excluded, terms
already covered by existing themes filtered out), with rules weighted by
lift and **verified against the raw text** (stopword-bridged ghost rules
are dropped).

By default it is a **preview**: proposals are printed as TOML to stdout,
nothing is written. Writing is explicit:

```bash
chow discover                       # preview (stdout only)
chow discover --append              # append blocks to the target, dedupe by pattern
chow discover --overwrite           # replace target with only the discovered themes
chow discover --append --into .chow.toml   # adopt directly into the project layer
```

Adoption flow: run `discover` → rename the proposed themes (`name` is a
placeholder slug, `description` starts empty) → `--append --into .chow.toml`
(or paste) → next `chow update` classifies with the new themes and `mine`
keeps expanding them. The analysis prints a `[note]` in the output when the
no-theme pool grows past 50 messages.

Flags: `--min-support 4`, `--max-themes 5`, `--top 8`, `--min-score`.

### Helper commands

```bash
chow update                # one step: mine the lexicon from history + regenerate
                           #   report with base+mined lexicon (single extraction)
                           #   -> <root>/.chow/{lexicon.generated.toml,report.md,results.json}

chow clean                 # remove chow artifacts (<root>/.chow/:
chow clean --dry-run       #   report.md, results.json, lexicon.generated.toml);
                           #   removes the results/ dir too if left empty
```

Full cycle with the mined lexicon:

```bash
chow update                # or: chow mine -> review -> chow --lexicon …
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
(`<root>/.chow/report.md`, `results.json`, `lexicon.generated.toml`).
Tip: add `.chow/` to the root's `.gitignore` if you don't want the reports
versioned.

Env vars: `OPENCODE_DB` (OpenCode SQLite path), `CLAUDE_PROJECTS` (Claude Code
projects dir), `XDG_CONFIG_HOME` (user lexicon location).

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

## Mining the lexicon from your own history

Instead of hand-writing rules, let the tool derive them from your sessions:

```bash
chow mine --root ~/git/myproject
# writes <root>/.chow/lexicon.generated.toml

# review it (delete what doesn't make sense), then use it:
chow --root ~/git/myproject --lexicon .chow/lexicon.generated.toml
```

How the miner works (no hardcoded classification):

1. **Tokenizes** your kept messages (paths/URLs/numbers stripped), builds
   document frequencies for 1–3-grams.
2. **Per theme**: for messages already classified in that theme, finds terms
   **over-represented vs. the global corpus** (lift ≥ `--min-lift`, support ≥
   `--min-support`) and proposes theme rules weighted by lift.
3. **Complaint markers**: terms over-represented in messages with high
   `complaint_score` (≥ `--strong`) vs. the rest → new `[[complaint]]` rules.
4. **Template detection**: long messages whose 3-grams repeat across many
   sessions (agent prompt boilerplate with variable slots) are excluded from
   mining and listed in the generated file for review.
5. Already-covered terms (matching existing rules, complaint markers or noise)
   are skipped, so the mined layer only **adds** what the base lexicon misses.

Run `mine` again as history grows — it regenerates from the current sessions,
so your lexicon keeps up to date. The generated file is a **review artifact**:
nothing is applied automatically.

Tuning flags: `--min-support 4`, `--min-lift 2.0`, `--strong 6.0`,
`--max-per-theme 12`, `--max-complaint 12`, `--out …`.

## Output

* `report.md` — summary, theme ranking (with most common terms), real examples
  per theme (date, repo, session, quote), high-score recurring corrections,
  per-repo and per-month breakdown.
* `results.json` — every kept message and candidate with theme scores and
  matched terms, for further processing (e.g. LLM fine-classification).
* `lexicon.generated.toml` — mined lexicon (after `mine`).

## How it works

1. **Scope** — reads `repos.toml` at the root (plus first-level dirs on disk),
   excludes requested repos; sessions under `.git/modules/<repo>` and
   `worktrees/<repo>/*` map to the submodule.
2. **Extraction** — OpenCode: `session_v2` + `session_message` (current
   schema, full history) with legacy `session`+`message`+`part` fallback,
   deduped by message id; subagent sessions (`parent_id` set) are excluded.
   Claude Code: `type=user` lines whose `cwd` is in scope, skipping
   `tool_result` and sidechains.
3. **Noise** — approvals ("ok", "lgtm"…), bare numbers, multiple-choice
   answers (`(Recomendado)`), warmups; configurable via `[noise]`.
4. **Scoring** — weighted theme rules + complaint markers from the lexicon.

## Adjusting rules

Rules live in TOML (see "Lexicon" above). When the report shows false
positives/negatives, edit your lexicon layer — or run `mine` to let history
propose the fixes.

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
