#!/usr/bin/env python3
"""Convert a normalized action contract (from parse_action.py) into a strict
JSON Schema suitable for LLM function-calling / tool definitions.

YAML inputs are untyped (everything is a string at the runner boundary), so we
infer a JSON type from, in priority order:
  1. an explicit non-standard `type:` field, if the action declared one
  2. the shape of the `default` value (true/false -> boolean, 1.5 -> number, ...)
  3. fallback to "string"

The resulting schema:
  - lists every input under `properties` with its description carried over
    (descriptions guide the model, so they are preserved verbatim)
  - marks `required: true` inputs without a default in the top-level `required`
  - sets `additionalProperties: false` so the model cannot invent inputs

Usage:
    python3 generate_schema.py <contract.json | -> [--tool-name NAME] [--pretty]
    python3 parse_action.py action.yml | python3 generate_schema.py -

Pass `-` to read the contract from stdin. With --tool-name, wraps the schema in
an Anthropic/OpenAI-style function-tool envelope.
"""
from __future__ import annotations

import argparse
import json
import re
import sys

_BOOL_STRINGS = {"true", "false"}


def infer_type(spec: dict) -> str:
    """Infer a JSON Schema scalar type for one input spec."""
    declared = (spec.get("declared_type") or "").strip().lower()
    if declared in ("boolean", "number", "string"):
        return declared
    if declared == "choice":
        return "string"

    default = spec.get("default")
    if isinstance(default, bool):
        return "boolean"
    if isinstance(default, (int, float)):
        return "number"
    if isinstance(default, str):
        low = default.strip().lower()
        if low in _BOOL_STRINGS:
            return "boolean"
        if re.fullmatch(r"-?\d+(\.\d+)?", default.strip()):
            return "number"
    return "string"


def coerce_default(value, json_type: str):
    """Coerce a YAML string default to match the inferred JSON type so the
    schema stays self-consistent (a `type: boolean` must not carry "false")."""
    if not isinstance(value, str):
        return value
    if json_type == "boolean":
        low = value.strip().lower()
        if low in _BOOL_STRINGS:
            return low == "true"
    elif json_type == "number":
        s = value.strip()
        if re.fullmatch(r"-?\d+", s):
            return int(s)
        if re.fullmatch(r"-?\d+\.\d+", s):
            return float(s)
    return value


def build_property(spec: dict) -> dict:
    json_type = infer_type(spec)
    prop: dict = {"type": json_type}
    description = spec.get("description") or ""
    if description:
        prop["description"] = description.strip()
    if spec.get("has_default") and spec.get("default") is not None:
        # Surface the action's own default so the model can omit the field,
        # coerced to the inferred type to keep the schema valid against itself.
        prop["default"] = coerce_default(spec["default"], json_type)
    if spec.get("deprecationMessage"):
        prop["deprecated"] = True
    return prop


def build_schema(contract: dict) -> dict:
    inputs = contract.get("inputs", {})
    properties = {}
    required = []
    for key, spec in inputs.items():
        properties[key] = build_property(spec)
        # An input is only truly required if it has no default to fall back on.
        if spec.get("required") and not spec.get("has_default"):
            required.append(key)

    schema = {
        "type": "object",
        "properties": properties,
        "additionalProperties": False,
    }
    if required:
        schema["required"] = required
    return schema


def _slug(name: str) -> str:
    slug = re.sub(r"[^a-z0-9_-]+", "_", (name or "action").lower()).strip("_-")
    return slug or "action"


def wrap_tool(contract: dict, schema: dict, tool_name: str | None) -> dict:
    name = tool_name or _slug(contract.get("name", ""))
    return {
        "name": name,
        "description": (contract.get("description") or "").strip(),
        "input_schema": schema,
    }


def load_contract(source: str) -> dict:
    if source == "-":
        return json.load(sys.stdin)
    with open(source, "r", encoding="utf-8") as fh:
        return json.load(fh)


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("contract", help="path to contract JSON, or - for stdin")
    parser.add_argument(
        "--tool-name",
        help="if set, wrap schema in a function-tool envelope with this name",
    )
    parser.add_argument("--pretty", action="store_true", help="pretty-print the JSON")
    args = parser.parse_args(argv)

    try:
        contract = load_contract(args.contract)
    except (OSError, json.JSONDecodeError) as exc:
        sys.stderr.write(f"error: could not read contract: {exc}\n")
        return 2

    schema = build_schema(contract)
    output = (
        wrap_tool(contract, schema, args.tool_name)
        if args.tool_name is not None
        else schema
    )

    json.dump(output, sys.stdout, indent=2 if args.pretty else None)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
