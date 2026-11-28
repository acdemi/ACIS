"""Run an evaluation inside the reproducible one-off container.

The verification image ships neither ``tests/`` nor ``results/`` (``.dockerignore``)
and has no ``pytest``, so containerised evaluation requires bind-mounting the repo.
This entry point replaces the long hand-written ``docker run`` recipe with one
command and *refuses to start* when the datastores are empty - the quiet
degradation that ``scripts/init_datastores.py`` exists to catch.  The named
template container is only read (``docker inspect``) for its image, compose
network and environment; nothing is executed inside it.

    python -m scripts.run_container_eval -- \
        python -m acis.evaluation.evals.runner \
        --dataset acis/evaluation/benchmarks/datasets/enriched.json \
        --seed 7 --save-traces --output-dir results/docker-verify/launcher

Exit codes: ``0`` the command succeeded, any other value is the exit code of the
guard (``2`` store unreachable, ``3`` store empty) or of the command itself.
"""

from __future__ import annotations

import argparse
import json
import os
import shlex
import subprocess
import sys
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from acis import config as acis_config
from scripts.init_datastores import EXIT_EMPTY, EXIT_FAILED, EXIT_UNREACHABLE

DEFAULT_TEMPLATE = "acis-verify2-api-1"
ENV_PREFIXES = ("NEO4J_", "QDRANT_", "AGRI_AI_", "ACIS_")
SECRET_SUFFIXES = ("_API_KEY", "_TOKEN", "_SECRET")
GUARD_COMMAND = ("python", "-m", "scripts.init_datastores", "--check")
FORCED_ENV = {
    "PYTHONPATH": "/app",
    "PYTHONIOENCODING": "utf-8",
    "AGRI_AI_JUDGE_PROVIDER": "rules",
    "AGRI_AI_JUDGE_API_KEY": "",
    "NO_PROXY": "",
    "no_proxy": "",
}


@dataclass(frozen=True)
class ContainerSpec:
    """Image, compose network and environment of one running container."""

    image: str
    network: str
    env: Mapping[str, str]


def parse_inspect(payload: Any) -> ContainerSpec:
    """Extract the image, network and environment from ``docker inspect`` output."""
    data = payload[0] if isinstance(payload, list) else payload
    if not isinstance(data, dict):
        raise ValueError("docker inspect returned no container object")
    image = str((data.get("Config") or {}).get("Image") or "").strip()
    if not image:
        raise ValueError("container has no Config.Image")
    networks = (data.get("NetworkSettings") or {}).get("Networks") or {}
    if not isinstance(networks, dict) or not networks:
        raise ValueError("container is not attached to a network")
    env: dict[str, str] = {}
    for entry in (data.get("Config") or {}).get("Env") or []:
        key, sep, value = str(entry).partition("=")
        if sep:
            env[key] = value
    return ContainerSpec(image=image, network=next(iter(networks)), env=env)


def select_env(env: Mapping[str, str], extras: Mapping[str, str] | None = None) -> dict[str, str]:
    """Keep the store/runtime variables the evaluation needs; drop API secrets."""
    selected = {
        key: value
        for key, value in env.items()
        if key.startswith(ENV_PREFIXES) and not key.upper().endswith(SECRET_SUFFIXES)
    }
    selected.update(FORCED_ENV)
    if extras:
        selected.update(extras)
    return selected


def render_env_file(env: Mapping[str, str]) -> str:
    """Render ``docker run --env-file`` content; blank values are meaningful."""
    return "".join(f"{key}={env[key]}\n" for key in sorted(env))


def build_docker_argv(
    *,
    spec: ContainerSpec,
    repo: Path,
    env_file: Path,
    command: Sequence[str],
) -> list[str]:
    """Assemble the one-off ``docker run`` invocation for ``command``."""
    return [
        "docker",
        "run",
        "--rm",
        "--network",
        spec.network,
        "-v",
        f"{repo}:/app",
        "-w",
        "/app",
        "--env-file",
        str(env_file),
        "--entrypoint",
        "sh",
        spec.image,
        "-lc",
        shlex.join(list(command)),
    ]


def guard_hint(code: int) -> str:
    """Explain a non-zero guard exit code in terms of the next command to run."""
    if code == EXIT_UNREACHABLE:
        return "Qdrant or Neo4j is unreachable - start the compose stack, then re-run."
    if code == EXIT_EMPTY:
        return (
            "The datastores are reachable but empty; the evaluation would answer from "
            "built-in fallback data. Run `python -m scripts.init_datastores --run` first."
        )
    if code == EXIT_FAILED:
        return "The datastore probe failed - see its output above before evaluating."
    return ""


def _inspect(template: str) -> ContainerSpec:
    """Read image/network/env from a running container (needs Docker access)."""
    completed = subprocess.run(
        ["docker", "inspect", template],
        capture_output=True,
        text=True,
        check=False,
    )
    if completed.returncode != 0:
        raise ValueError(completed.stderr.strip() or f"docker inspect {template} failed")
    return parse_inspect(json.loads(completed.stdout))


def _exec(argv: Sequence[str], *, dry_run: bool) -> int:
    print("+ " + shlex.join(argv))
    if dry_run:
        return 0
    return subprocess.run(list(argv), check=False).returncode


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python -m scripts.run_container_eval",
        description="Guard the datastores, then run a command in a one-off container.",
        epilog="pass the target command after `--`, e.g. `-- python -m acis.evaluation.evals.runner ...`",
    )
    parser.add_argument("--template-container", default=DEFAULT_TEMPLATE, help="running container to copy image/network/env from")
    parser.add_argument("--repo", default=None, help="host repository root bind-mounted at /app (default: project root)")
    parser.add_argument("--inspect-json", default=None, metavar="PATH", help="read a saved 'docker inspect' payload instead of querying Docker")
    parser.add_argument("--env-file-out", default=None, metavar="PATH", help="write the generated env file here and keep it (default: temporary, deleted)")
    parser.add_argument("--set", action="append", default=[], metavar="KEY=VALUE", help="extra environment override (repeatable)")
    parser.add_argument("--no-guard", action="store_true", help="skip the empty-datastore probe (not recommended)")
    parser.add_argument("--dry-run", action="store_true", help="print the docker command instead of running it")
    parser.add_argument("command", nargs="*", help="command to run inside the container (after `--`)")
    return parser.parse_args(list(argv) if argv is not None else None)


def _extras(raw: Sequence[str]) -> dict[str, str]:
    extras: dict[str, str] = {}
    for item in raw:
        key, sep, value = item.partition("=")
        if not sep or not key:
            raise ValueError(f"--set expects KEY=VALUE, got {item!r}")
        extras[key] = value
    return extras


def _load_spec(args: argparse.Namespace) -> ContainerSpec:
    """Prefer a saved inspect payload (offline replay), else query the daemon."""
    if args.inspect_json:
        payload = Path(args.inspect_json).read_text(encoding="utf-8")
        return parse_inspect(json.loads(payload))
    return _inspect(args.template_container)


def _env_file(out: str | None) -> tuple[Path, bool]:
    """Return the env-file path and whether the caller wants to keep it."""
    if out:
        return Path(out), True
    fd, raw_path = tempfile.mkstemp(prefix="acis-container-env-", suffix=".txt")
    os.close(fd)
    return Path(raw_path), False


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(argv)
    if not args.command:
        print("ERROR: no command given; pass it after `--`.", file=sys.stderr)
        return EXIT_FAILED
    try:
        spec = _load_spec(args)
        extras = _extras(args.set)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return EXIT_FAILED

    repo = Path(args.repo) if args.repo else acis_config.project_root()
    env = select_env(spec.env, extras)
    print(f"image   : {spec.image}")
    print(f"network : {spec.network}")
    print(f"repo    : {repo} -> /app")
    keys = ', '.join(sorted(env))
    print(f"env     : {len(env)} variables ({keys})")

    env_file, keep = _env_file(args.env_file_out)
    try:
        env_file.parent.mkdir(parents=True, exist_ok=True)
        env_file.write_text(render_env_file(env), encoding="utf-8", newline="\n")
        if not args.no_guard:
            guard = build_docker_argv(spec=spec, repo=repo, env_file=env_file, command=GUARD_COMMAND)
            code = _exec(guard, dry_run=args.dry_run)
            if code != 0:
                print()
                print(f"ERROR: datastore guard exited {code}. {guard_hint(code)}".rstrip(), file=sys.stderr)
                return code
        target = build_docker_argv(spec=spec, repo=repo, env_file=env_file, command=args.command)
        return _exec(target, dry_run=args.dry_run)
    finally:
        if not keep:
            env_file.unlink(missing_ok=True)


if __name__ == "__main__":
    raise SystemExit(main())