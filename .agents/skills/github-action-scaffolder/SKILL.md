---
name: github-action-scaffolder
description: Translate a GitHub Action's action.yml/action.yaml into an LLM function-calling JSON Schema and the secure scaffolding to execute the action from an agent. Use when wrapping a GitHub Action as an agent tool, converting action metadata into a tool/function schema, or running an action from a JSON payload with INPUT_ env injection, GITHUB_OUTPUT capture, and exit-code handling. Triggers include "wrap this action as a skill", "turn action.yml into a tool schema", and "run a GitHub Action from an agent".
---

# GitHub Action → Agent Skill Scaffolder

Bridge the structured world of GitHub Actions and the semantic world of LLM
agents. Given an action's metadata contract, this skill (1) derives a strict
JSON Schema the model can call as a tool, and (2) provides a secure adapter that
injects the model's JSON payload as `INPUT_` environment variables, captures
structured returns from `GITHUB_OUTPUT`, and surfaces exit codes as structured
errors — without ever exposing a raw shell to the model.

## When to use

- Wrapping a GitHub Action (`action.yml` / `action.yaml`) as an agent-callable
  tool / function.
- Converting an action's `inputs:` block into an Anthropic/OpenAI tool schema.
- Executing an action from a JSON payload and getting back its named outputs.

Supports the three runtime kinds: **javascript** (`node20`), **docker**, and
**composite**.

## Workflow

The three scripts compose as a pipeline. Run them with `python3` (requires
PyYAML — `python3 -m pip install pyyaml`).

### 1. Parse the metadata → normalized contract

```bash
python3 scripts/parse_action.py <path-to-action.yml | action-dir> --pretty > contract.json
```

Extracts `inputs`, `outputs`, and the `runs` execution contract (JS `main`,
Docker `image`/`args`/`entrypoint`, or composite `steps`) into a stable JSON
shape the other scripts consume.

### 2. Generate the LLM tool schema

```bash
python3 scripts/generate_schema.py contract.json --tool-name my_tool --pretty
# or pipe straight through:
python3 scripts/parse_action.py action.yml | python3 scripts/generate_schema.py - --tool-name my_tool
```

Produces a strict JSON Schema (`additionalProperties: false`, descriptions
carried over, types inferred, required computed). With `--tool-name` it wraps
the schema in the `{name, description, input_schema}` envelope the Anthropic
Messages API expects. See `references/yaml-to-jsonschema.md` for the type
inference and default-coercion rules.

### 3. Execute the action from a payload

```bash
# Inspect the env that would be injected, without running:
python3 scripts/run_action.py contract.json --input '{"who-to-greet":"Mona"}' --dry-run

# Run for real:
python3 scripts/run_action.py contract.json --input '{"who-to-greet":"Mona","excited":true}'
```

The adapter:

1. Merges the payload over the action's declared defaults and refuses to run if
   a required input (with no default) is missing.
2. Exposes each input as `INPUT_<NAME>` — **uppercased, spaces→`_`, hyphens
   preserved** (the runner's real convention; this trips people up — see
   `references/runner-contract.md`).
3. Points `GITHUB_OUTPUT` at a per-run temp file and parses it back afterward
   (both `name=value` and heredoc forms).
4. Returns `{"ok": true, "outputs": {...}}` on success, or
   `{"ok": false, "exit_code": N, "stderr": "..."}` on failure.

A worked example lives in `assets/example-composite/action.yml`.

## Critical correctness rules

- **Read outputs from the `GITHUB_OUTPUT` file, never from stdout.** stdout is
  polluted with logs and workflow commands; scraping it poisons the model's
  context. This is the most common mistake.
- **Hyphens stay in `INPUT_` names.** `who-to-greet` → `INPUT_WHO-TO-GREET`.
  In composite bash steps read these with `printenv 'INPUT_WHO-TO-GREET'`, not
  `$INPUT_WHO_TO_GREET`.
- **Local Dockerfiles must be built first.** The adapter refuses to build
  untrusted layers implicitly; pass a pinned image tag.

## Limitations

- YAML inputs are untyped strings; types are *inferred* (explicit `type:`,
  then default shape, then `string`). Verify the schema for ambiguous inputs.
- Docker actions run on Linux only and pay image-pull startup cost.
- Composite `uses:` steps (nested actions) are skipped — only `run:` steps
  execute. Secret resolution for caller-supplied secrets is out of scope.

## Files

- `scripts/parse_action.py` — `action.yml` → normalized contract JSON.
- `scripts/generate_schema.py` — contract → strict JSON Schema / tool envelope.
- `scripts/run_action.py` — execution adapter (INPUT_ injection, output capture, exit codes).
- `references/yaml-to-jsonschema.md` — type inference + default coercion + tool-envelope shapes.
- `references/runner-contract.md` — INPUT_ naming, GITHUB_OUTPUT formats, exit-code/shell matrix, security posture.
- `assets/example-composite/` — runnable sample action for end-to-end testing.
