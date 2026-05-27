# YAML inputs → JSON Schema mapping

GitHub Action inputs are declared in `action.yml` under `inputs:` and are
**always strings at the runner boundary** — there is no native typing. To build
a useful LLM function-calling schema we infer a JSON type and carry the
human-facing description through so it guides the model.

## Input field mapping

| `action.yml` input field | JSON Schema location | Notes |
|--------------------------|----------------------|-------|
| `description`            | `properties.<name>.description` | Carried verbatim — this is what steers the model. |
| `required: true`         | top-level `required[]` | **Only** if there is no `default` (a default makes it satisfiable without the caller). |
| `default`                | `properties.<name>.default` | Coerced to the inferred type (see below). |
| `type` (non-standard)    | `properties.<name>.type` | Honored when present (`boolean`/`number`/`string`/`choice`). Not part of the official spec but seen in the wild. |
| `deprecationMessage`     | `properties.<name>.deprecated: true` | Signals the input should be avoided. |

The whole object is emitted with `additionalProperties: false` so the model
cannot hallucinate inputs the action does not declare.

## Type inference order

`generate_schema.py:infer_type` resolves the type with this precedence:

1. **Explicit `type:`** — if the action declared `boolean` / `number` / `string`
   (or `choice` → treated as `string`), use it.
2. **Shape of `default`** —
   - Python `bool` → `boolean`
   - `int` / `float` → `number`
   - string `"true"` / `"false"` (case-insensitive) → `boolean`
   - string matching `-?\d+(\.\d+)?` → `number`
3. **Fallback** → `string`.

## Default coercion

Because YAML defaults are strings, a naive copy produces an invalid schema
(`{"type": "boolean", "default": "false"}`). `coerce_default` converts the
string default to match the inferred type:

| Inferred type | `"false"` | `"7"` | `"1.5"` | `"World"` |
|---------------|-----------|-------|---------|-----------|
| boolean       | `false`   | —     | —       | —         |
| number        | —         | `7`   | `1.5`   | —         |
| string        | —         | —     | —       | `"World"` |

## Tool envelope

With `--tool-name`, the schema is wrapped for direct use as an
Anthropic/OpenAI tool definition:

```json
{ "name": "<tool>", "description": "<action description>", "input_schema": { ... } }
```

The Anthropic Messages API expects exactly this shape (`name`,
`description`, `input_schema`). For the OpenAI function-calling shape, rename
`input_schema` → `parameters` and nest under `{"type":"function","function":{...}}`.
