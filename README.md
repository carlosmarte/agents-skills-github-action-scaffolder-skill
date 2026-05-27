# agents-skills-github-action-scaffolder-skill

An [agentskills.io](https://agentskills.io) skill repo that ships
**`github-action-scaffolder`** — a skill that turns a GitHub Action's
`action.yml` / `action.yaml` into an LLM function-calling JSON Schema and the
secure scaffolding to execute that action from an agent. It bridges the
structured world of GitHub Actions and the semantic world of LLM tool calls:
parse metadata → derive a strict tool schema → run the action from a JSON
payload with `INPUT_` env injection, `GITHUB_OUTPUT` capture, and exit-code
handling — without ever exposing a raw shell to the model.

The skill lives under `.agents/skills/<name>/` (the source of truth) and is
mirrored into `.claude/skills/<name>` as a relative symlink so the Claude Code
harness auto-discovers it.

## Skills

| Skill | What it does |
|-------|--------------|
| [`github-action-scaffolder`](.agents/skills/github-action-scaffolder/SKILL.md) | Translate a GitHub Action's `action.yml`/`action.yaml` into an LLM function-calling JSON Schema and the secure scaffolding to execute the action from an agent. |

### What's inside the skill

```
.agents/skills/github-action-scaffolder/
├── SKILL.md                          # the pipeline: parse → schema → execute
├── scripts/
│   ├── parse_action.py               # action.yml/.yaml → normalized contract JSON
│   ├── generate_schema.py            # contract → strict JSON Schema / tool envelope
│   └── run_action.py                 # adapter: INPUT_ injection, GITHUB_OUTPUT capture, exit codes
├── references/
│   ├── yaml-to-jsonschema.md         # type inference + default coercion + tool-envelope shapes
│   └── runner-contract.md            # INPUT_ naming, GITHUB_OUTPUT formats, shell/exit-code matrix, security
└── assets/example-composite/         # runnable sample action for end-to-end testing
```

The three scripts are Python 3 and require **PyYAML** (`python3 -m pip install pyyaml`).
They support all three action runtimes: **javascript** (`node20`), **docker**, and **composite**.

## Quick start

From a checkout of this repo:

```bash
SKILL=.agents/skills/github-action-scaffolder

# 1. Parse an action's metadata into a normalized contract
python3 $SKILL/scripts/parse_action.py path/to/action.yml --pretty > contract.json

# 2. Derive an Anthropic-style tool schema
python3 $SKILL/scripts/generate_schema.py contract.json --tool-name my_tool --pretty

# 3. Execute the action from an LLM-style JSON payload
python3 $SKILL/scripts/run_action.py contract.json --input '{"who-to-greet":"Mona","excited":true}'
```

Try it against the bundled example:

```bash
python3 $SKILL/scripts/parse_action.py $SKILL/assets/example-composite | \
  python3 $SKILL/scripts/run_action.py /dev/stdin --input '{"who-to-greet":"Agent"}'
```

## Install

### Per skill — `npx skills add`

Install the skill into Claude Code from this repo:

```bash
npx skills add carlosmarte/agents-skills-github-action-scaffolder-skill \
  --skill github-action-scaffolder -a claude-code
```

### Manual — clone and symlink

If you'd rather vendor it directly:

```bash
git clone https://github.com/carlosmarte/agents-skills-github-action-scaffolder-skill.git
cd agents-skills-github-action-scaffolder-skill
# the .claude/skills symlink is already committed; the harness discovers it on launch
ls -l .claude/skills/github-action-scaffolder
```

To add the symlink to a *different* repo that has the skill under `.agents/skills/`,
use the companion `claude-symlink-agent-individual-skills` skill, which creates the
`.claude/skills/<name> -> ../../.agents/skills/<name>` link idempotently.

## Layout

```
.agents/skills/<name>/SKILL.md                          # source of truth for each skill
.claude/skills/<name> -> ../../.agents/skills/<name>    # relative symlink (harness-discovered)
```

This repo also vendors the `agent-skill-kit-*` authoring/validation toolkit under
`.claude/skills/` (git-ignored, tracked in `skills-lock.json`); those are tooling,
not part of what this repo ships.
