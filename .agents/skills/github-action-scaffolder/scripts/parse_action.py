#!/usr/bin/env python3
"""Parse a GitHub Action metadata file (action.yml / action.yaml) into a
normalized JSON contract.

The output is a stable, machine-readable description of the action's inputs,
outputs, and runtime that the other scripts in this skill consume:

  - generate_schema.py  turns the `inputs` block into an LLM JSON Schema
  - run_action.py       uses `runs` + `inputs` to execute the action

Usage:
    python3 parse_action.py <path-to-action.yml | path-to-action-dir> [--pretty]

If given a directory, looks for action.yml then action.yaml inside it.
Emits the normalized contract as JSON on stdout. Exit 0 on success, 2 on a
metadata/parse error (with a human message on stderr).
"""
from __future__ import annotations

import argparse
import json
import os
import sys

try:
    import yaml
except ImportError:  # pragma: no cover - environment guard
    sys.stderr.write(
        "error: PyYAML is required. Install with: python3 -m pip install pyyaml\n"
    )
    sys.exit(2)


def resolve_metadata_path(target: str) -> str:
    """Resolve a file or directory argument to a concrete action metadata file."""
    if os.path.isdir(target):
        for name in ("action.yml", "action.yaml"):
            candidate = os.path.join(target, name)
            if os.path.isfile(candidate):
                return candidate
        raise FileNotFoundError(
            f"no action.yml or action.yaml found in directory: {target}"
        )
    if os.path.isfile(target):
        return target
    raise FileNotFoundError(f"metadata path does not exist: {target}")


def normalize_inputs(raw_inputs: dict) -> dict:
    """Normalize the `inputs:` block.

    YAML treats every value as a string at the runner boundary, so we preserve
    the declared `type` hint when present (some actions add a non-standard
    `type:`) and otherwise infer it downstream from the `default` value.
    """
    normalized = {}
    for key, spec in (raw_inputs or {}).items():
        spec = spec or {}
        normalized[key] = {
            "description": spec.get("description", ""),
            "required": bool(spec.get("required", False)),
            "default": spec.get("default"),
            "has_default": "default" in spec,
            # Non-standard but seen in the wild; preserved for type inference.
            "declared_type": spec.get("type"),
            "deprecationMessage": spec.get("deprecationMessage"),
        }
    return normalized


def normalize_outputs(raw_outputs: dict, runtime_kind: str) -> dict:
    """Normalize the `outputs:` block.

    Composite actions reference a step output via `value:`; JS/Docker actions
    declare outputs the action writes to GITHUB_OUTPUT at runtime.
    """
    normalized = {}
    for key, spec in (raw_outputs or {}).items():
        spec = spec or {}
        normalized[key] = {
            "description": spec.get("description", ""),
            # Only meaningful for composite actions.
            "value": spec.get("value") if runtime_kind == "composite" else None,
        }
    return normalized


def normalize_runs(raw_runs: dict) -> dict:
    """Extract the execution contract from the `runs:` block."""
    raw_runs = raw_runs or {}
    using = (raw_runs.get("using") or "").strip()

    runs: dict = {"using": using}

    if using.startswith("node"):
        runs["kind"] = "javascript"
        runs["main"] = raw_runs.get("main")
        runs["pre"] = raw_runs.get("pre")
        runs["post"] = raw_runs.get("post")
        runs["node_version"] = using  # e.g. node20
    elif using == "docker":
        runs["kind"] = "docker"
        runs["image"] = raw_runs.get("image")  # 'Dockerfile' or a registry ref
        runs["args"] = raw_runs.get("args", [])
        runs["entrypoint"] = raw_runs.get("entrypoint")
        runs["env"] = raw_runs.get("env", {})
    elif using == "composite":
        runs["kind"] = "composite"
        runs["steps"] = raw_runs.get("steps", [])
    else:
        runs["kind"] = "unknown"

    return runs


def parse_action(path: str) -> dict:
    with open(path, "r", encoding="utf-8") as fh:
        data = yaml.safe_load(fh) or {}

    if not isinstance(data, dict):
        raise ValueError("action metadata did not parse to a mapping")

    runs = normalize_runs(data.get("runs"))

    return {
        "source_path": os.path.abspath(path),
        "name": data.get("name", ""),
        "description": data.get("description", ""),
        "author": data.get("author"),
        "inputs": normalize_inputs(data.get("inputs")),
        "outputs": normalize_outputs(data.get("outputs"), runs["kind"]),
        "runs": runs,
        "branding": data.get("branding"),
    }


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", help="path to action.yml/action.yaml or its directory")
    parser.add_argument("--pretty", action="store_true", help="pretty-print the JSON")
    args = parser.parse_args(argv)

    try:
        metadata_path = resolve_metadata_path(args.target)
        contract = parse_action(metadata_path)
    except (FileNotFoundError, ValueError) as exc:
        sys.stderr.write(f"error: {exc}\n")
        return 2

    indent = 2 if args.pretty else None
    json.dump(contract, sys.stdout, indent=indent)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
