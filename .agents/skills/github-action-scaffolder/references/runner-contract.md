# Runner execution contract

How the adapter (`run_action.py`) reproduces the parts of the GitHub Actions
runner that matter for invoking an action outside a workflow.

## 1. INPUT_ environment variable naming

The runner exposes each input as an environment variable:

```
INPUT_<NAME>   where <NAME> = input name, UPPERCASED, spaces replaced with _
```

**Critical gotcha:** only **spaces** are replaced with `_`. **Hyphens are
preserved.** So `who-to-greet` becomes `INPUT_WHO-TO-GREET`, not
`INPUT_WHO_TO_GREET`.

| Input name      | Env var name        |
|-----------------|---------------------|
| `who-to-greet`  | `INPUT_WHO-TO-GREET`|
| `my input`      | `INPUT_MY_INPUT`    |
| `token`         | `INPUT_TOKEN`       |

Consequences by runtime:

- **JavaScript** — `@actions/core getInput('who-to-greet')` reads
  `process.env['INPUT_WHO-TO-GREET']`; hyphens are fine in Node env access.
- **Docker** — passed via `-e INPUT_WHO-TO-GREET=...`; fine.
- **Composite bash** — a hyphenated name **cannot** be read with
  `$INPUT_WHO_TO_GREET` or `$INPUT_WHO-TO-GREET`. Use
  `printenv 'INPUT_WHO-TO-GREET'` or `${!ref}` indirection. (See the example
  in `assets/example-composite/action.yml`.)

The adapter applies the action's declared `default` for any input the caller
omits, and refuses to run if a `required` input with no default is missing.

## 2. GITHUB_OUTPUT capture

Actions return structured data by **appending to a file**, not by printing to
stdout. The runner creates a temp file and points `$GITHUB_OUTPUT` at it. The
adapter does the same (`tempfile.mkstemp`), then parses it after the run.

Two formats are written to that file and both are parsed:

**Simple:**
```
name=value
```

**Heredoc (for multiline / values containing `=`):**
```
name<<EOF
line one
line two
EOF
```

> Never scrape stdout for outputs. stdout is polluted with logs, `::debug::`
> workflow commands, and ANSI color — capturing it instead of the
> `GITHUB_OUTPUT` file is the single most common mistake and it degrades the
> agent's downstream reasoning with noise.

## 3. Exit codes & error surfacing

The adapter captures the child process return code and `stderr`:

- exit `0` → `{"ok": true, "outputs": {...}}`
- exit `≠0` → `{"ok": false, "exit_code": N, "stderr": "...", "error": "..."}`,
  and the process itself exits `1`.

For **composite** actions, steps run in order and the run stops at the first
step that exits non-zero (mirroring `set -e` / fail-fast). Each step's `shell:`
selects the interpreter:

| `shell:` value      | argv used                  |
|---------------------|----------------------------|
| `bash` (default)    | `bash -e -c <script>`      |
| `sh`                | `sh -e -c <script>`        |
| `pwsh`              | `pwsh -Command <script>`   |
| `powershell`        | `powershell -Command ...`  |
| `cmd`               | `cmd /c <script>`          |
| `python`            | `python3 -c <script>`      |

`uses:` steps inside a composite action are **not** executed by this adapter
(it does not resolve nested actions); they are skipped with a note on stderr.

## 4. Runtime-specific notes

- **JavaScript (`using: node20`)** — runs `node <main>` with cwd set to the
  action directory.
- **Docker (`using: docker`)** —
  - A registry image (`image: docker://owner/img:tag` or a bare ref) is run
    directly via `docker run --rm -e ... -v <out>:/github/output <ref> <args>`.
  - A local `Dockerfile` must be **built first** (`docker build -t <tag> .`);
    the adapter refuses and tells you to re-run with a pinned tag, rather than
    silently building untrusted layers.
  - Docker actions only run on Linux hosts and incur image-pull startup latency.
- **Composite (`using: composite`)** — see exit-code table above.

## 5. Security posture

- Inputs are injected only as `INPUT_`-prefixed vars; the model's JSON never
  becomes shell. There is no string interpolation of payload values into a
  command line.
- The `GITHUB_OUTPUT` file is per-invocation and removed after parsing.
- Treat any action that needs a token (`INPUT_TOKEN`, `GITHUB_TOKEN`) as a
  secret-handling boundary: scope the token, never echo it, and never let it
  reach `GITHUB_OUTPUT` or stdout that flows back into the model context.
