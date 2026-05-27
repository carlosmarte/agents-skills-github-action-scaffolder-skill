#!/usr/bin/env python3
"""Execution adapter: run a GitHub Action from an LLM-supplied JSON payload and
return a structured result.

This is the secure scaffolding the skill generates conceptually, made concrete:

  1. INPUT injection  - merge the payload over the action's declared defaults,
     then expose each input as INPUT_<UPPERCASE_NAME> (spaces -> underscore),
     matching the runner's own convention. The model never sees raw env.
  2. Output capture    - synthesize a temp file, point GITHUB_OUTPUT at it, and
     after the run parse it back into a dict (both `k=v` and heredoc forms).
  3. Exit-code & state - capture the process return code and stderr; a non-zero
     exit is reported as an error result rather than raising, so the caller
     gets structured context instead of a stack trace.

Supported runtimes: javascript (node), docker, composite (run-steps).

Usage:
    python3 run_action.py <contract.json> --input '{"who-to-greet":"Mona"}'
    python3 run_action.py <contract.json> --input-file payload.json [--dry-run]

The contract is the output of parse_action.py. Inputs are resolved relative to
the contract's `source_path`. Prints a result JSON on stdout:

    {"ok": true, "exit_code": 0, "outputs": {...}, "stderr": "..."}
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile

# Composite step `shell:` -> argv prefix that runs a script string.
SHELL_RUNNERS = {
    "bash": ["bash", "-e", "-c"],
    "sh": ["sh", "-e", "-c"],
    "pwsh": ["pwsh", "-Command"],
    "powershell": ["powershell", "-Command"],
    "cmd": ["cmd", "/c"],
    "python": ["python3", "-c"],
}


def input_env_name(input_name: str) -> str:
    """Replicate the runner's INPUT_ naming: uppercase, spaces -> underscore."""
    return "INPUT_" + input_name.upper().replace(" ", "_")


def resolve_inputs(contract: dict, payload: dict) -> dict:
    """Merge the caller payload over declared defaults and stringify values.

    Returns a dict of INPUT_-prefixed env var names to string values. Raises
    ValueError if a required input (no default) is missing from the payload.
    """
    declared = contract.get("inputs", {})
    resolved: dict[str, str] = {}
    missing: list[str] = []

    for name, spec in declared.items():
        if name in payload and payload[name] is not None:
            value = payload[name]
        elif spec.get("has_default"):
            value = spec.get("default")
        elif spec.get("required"):
            missing.append(name)
            continue
        else:
            continue  # optional, no default, not supplied -> omit

        # The runner passes everything as a string; booleans become lower-case.
        if isinstance(value, bool):
            value = "true" if value else "false"
        resolved[input_env_name(name)] = str(value)

    if missing:
        raise ValueError(f"missing required input(s): {', '.join(missing)}")

    # Pass through any extra keys the caller sent that the action did not
    # declare, so loosely-specified actions still work, but flag them.
    for extra in set(payload) - set(declared):
        resolved[input_env_name(extra)] = str(payload[extra])

    return resolved


def parse_github_output(path: str) -> dict:
    """Parse a GITHUB_OUTPUT file: `name=value` lines and heredoc blocks.

    Heredoc form:
        name<<DELIMITER
        line one
        line two
        DELIMITER
    """
    outputs: dict[str, str] = {}
    if not os.path.isfile(path):
        return outputs

    with open(path, "r", encoding="utf-8") as fh:
        lines = fh.read().splitlines()

    i = 0
    heredoc = re.compile(r"^([^=<]+)<<(.+)$")
    while i < len(lines):
        line = lines[i]
        m = heredoc.match(line)
        if m:
            key, delim = m.group(1).strip(), m.group(2).strip()
            i += 1
            buf = []
            while i < len(lines) and lines[i] != delim:
                buf.append(lines[i])
                i += 1
            outputs[key] = "\n".join(buf)
            i += 1  # skip the closing delimiter
            continue
        if "=" in line:
            key, _, value = line.partition("=")
            outputs[key.strip()] = value
        i += 1
    return outputs


def build_command(contract: dict, action_dir: str) -> list[str]:
    """Build the argv for javascript / docker runtimes (composite handled apart)."""
    runs = contract.get("runs", {})
    kind = runs.get("kind")

    if kind == "javascript":
        main = runs.get("main")
        if not main:
            raise ValueError("javascript action has no `main` entry point")
        return ["node", os.path.join(action_dir, main)]

    if kind == "docker":
        image = runs.get("image")
        if not image:
            raise ValueError("docker action has no `image`")
        # 'Dockerfile' (or 'docker://ref') needs special handling; for a local
        # Dockerfile we build first. A registry ref is run directly.
        if image == "Dockerfile" or image.startswith("./") or image.startswith("Dockerfile"):
            raise ValueError(
                "docker action references a local Dockerfile; build it first "
                "(docker build -t <tag> <action_dir>) and re-run with a pinned image"
            )
        ref = image[len("docker://"):] if image.startswith("docker://") else image
        cmd = ["docker", "run", "--rm"]
        return cmd, ref  # type: ignore[return-value]

    raise ValueError(f"build_command does not handle runtime kind: {kind}")


def run_simple(contract: dict, env_inputs: dict, action_dir: str, output_path: str) -> dict:
    """Run a javascript or docker action and collect its result."""
    runs = contract.get("runs", {})
    kind = runs.get("kind")
    child_env = dict(os.environ)
    child_env.update(env_inputs)
    child_env["GITHUB_OUTPUT"] = output_path

    if kind == "javascript":
        cmd = build_command(contract, action_dir)
        proc = subprocess.run(
            cmd, cwd=action_dir, env=child_env,
            capture_output=True, text=True,
        )
    elif kind == "docker":
        base, ref = build_command(contract, action_dir)
        container_output = "/github/output"
        cmd = list(base)
        # Pass inputs and GITHUB_OUTPUT into the container, mount the temp file.
        for k, v in env_inputs.items():
            cmd += ["-e", f"{k}={v}"]
        cmd += ["-e", f"GITHUB_OUTPUT={container_output}"]
        cmd += ["-v", f"{output_path}:{container_output}"]
        if runs.get("entrypoint"):
            cmd += ["--entrypoint", runs["entrypoint"]]
        cmd += [ref]
        cmd += [str(a) for a in (runs.get("args") or [])]
        proc = subprocess.run(cmd, capture_output=True, text=True)
    else:
        raise ValueError(f"run_simple does not handle runtime kind: {kind}")

    return {
        "exit_code": proc.returncode,
        "stdout": proc.stdout,
        "stderr": proc.stderr,
    }


def run_composite(contract: dict, env_inputs: dict, action_dir: str, output_path: str) -> dict:
    """Run a composite action's `run` steps in order, stopping on first failure."""
    runs = contract.get("runs", {})
    child_env = dict(os.environ)
    child_env.update(env_inputs)
    child_env["GITHUB_OUTPUT"] = output_path

    combined_stdout, combined_stderr = [], []
    for idx, step in enumerate(runs.get("steps", [])):
        script = step.get("run")
        if not script:
            # `uses:` steps are not executed by this lightweight adapter.
            combined_stderr.append(f"[step {idx}] skipped non-run step (uses:)")
            continue
        shell = (step.get("shell") or "bash").lower()
        runner = SHELL_RUNNERS.get(shell)
        if runner is None:
            return {
                "exit_code": 1,
                "stdout": "\n".join(combined_stdout),
                "stderr": f"unsupported shell '{shell}' in step {idx}",
            }
        proc = subprocess.run(
            runner + [script],
            cwd=step.get("working-directory", action_dir),
            env=child_env, capture_output=True, text=True,
        )
        combined_stdout.append(proc.stdout)
        combined_stderr.append(proc.stderr)
        if proc.returncode != 0:
            return {
                "exit_code": proc.returncode,
                "stdout": "\n".join(combined_stdout),
                "stderr": "\n".join(combined_stderr),
            }

    return {
        "exit_code": 0,
        "stdout": "\n".join(combined_stdout),
        "stderr": "\n".join(combined_stderr),
    }


def execute(contract: dict, payload: dict, dry_run: bool = False) -> dict:
    action_dir = os.path.dirname(contract.get("source_path", "")) or "."
    env_inputs = resolve_inputs(contract, payload)
    kind = contract.get("runs", {}).get("kind")

    if dry_run:
        return {
            "ok": True,
            "dry_run": True,
            "runtime": kind,
            "action_dir": action_dir,
            "env": env_inputs,
        }

    fd, output_path = tempfile.mkstemp(prefix="gha_output_", suffix=".txt")
    os.close(fd)
    try:
        if kind in ("javascript", "docker"):
            run_result = run_simple(contract, env_inputs, action_dir, output_path)
        elif kind == "composite":
            run_result = run_composite(contract, env_inputs, action_dir, output_path)
        else:
            return {"ok": False, "error": f"unsupported runtime kind: {kind}"}

        outputs = parse_github_output(output_path)
    finally:
        try:
            os.unlink(output_path)
        except OSError:
            pass

    exit_code = run_result["exit_code"]
    result = {
        "ok": exit_code == 0,
        "runtime": kind,
        "exit_code": exit_code,
        "outputs": outputs,
        "stdout": run_result["stdout"],
        "stderr": run_result["stderr"],
    }
    if exit_code != 0:
        result["error"] = f"action exited with code {exit_code}"
    return result


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("contract", help="path to contract JSON from parse_action.py")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--input", help="JSON object string of input values")
    group.add_argument("--input-file", help="path to a JSON file of input values")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="resolve inputs and print the env that would be injected; do not run",
    )
    args = parser.parse_args(argv)

    try:
        with open(args.contract, "r", encoding="utf-8") as fh:
            contract = json.load(fh)
    except (OSError, json.JSONDecodeError) as exc:
        sys.stderr.write(f"error: could not read contract: {exc}\n")
        return 2

    if args.input_file:
        with open(args.input_file, "r", encoding="utf-8") as fh:
            payload = json.load(fh)
    elif args.input:
        payload = json.loads(args.input)
    else:
        payload = {}

    try:
        result = execute(contract, payload, dry_run=args.dry_run)
    except ValueError as exc:
        json.dump({"ok": False, "error": str(exc)}, sys.stdout, indent=2)
        sys.stdout.write("\n")
        return 1

    json.dump(result, sys.stdout, indent=2)
    sys.stdout.write("\n")
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
