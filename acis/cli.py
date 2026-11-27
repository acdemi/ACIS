"""Unified command-line entry point for ACIS.

Subcommands::

    python -m acis                     # same CLI as ``python orchestrator.py``
    python -m acis tui                 # Rich terminal UI
    python -m acis eval [options]      # offline delivery evaluation
    python -m acis doctor              # environment self-check

The legacy ``python orchestrator.py ...`` launcher keeps working through a
thin compatibility shim at the repository root.
"""

from __future__ import annotations

import importlib.util
import os
import platform
import sys
from pathlib import Path
from typing import Callable

from acis import __version__
from acis.config import data_dir, db_path, load_env, project_root, upload_dir, web_dist_dir

MIN_PYTHON = (3, 11)
MIN_API_KEY_LENGTH = 32

#: Import names checked by ``doctor``. Missing required deps fail the check;
#: optional deps only warn because the runtime degrades gracefully.
REQUIRED_MODULES: tuple[tuple[str, str], ...] = (
    ("pydantic", "pydantic"),
    ("rich", "rich"),
    ("httpx", "httpx"),
    ("fastapi", "fastapi"),
    ("uvicorn", "uvicorn"),
    ("PIL", "pillow"),
)
OPTIONAL_MODULES: tuple[tuple[str, str], ...] = (
    ("openai", "LLM Judge/Critic"),
    ("langgraph", "LangGraph workflow"),
    ("neo4j", "Neo4j knowledge graph"),
    ("qdrant_client", "Qdrant RAG backend"),
    ("numpy", "numeric backends"),
    ("sklearn", "confidence calibration"),
    ("torch", "vision model"),
    ("transformers", "vision model"),
)


def _module_available(name: str) -> bool:
    return importlib.util.find_spec(name) is not None


def _api_key_valid(value: str) -> bool:
    try:
        return len(value.encode("ascii")) >= MIN_API_KEY_LENGTH
    except UnicodeEncodeError:
        return False


def _check(
    label: str,
    ok: bool,
    detail: str = "",
    required: bool = True,
    fixes: list[str] | None = None,
    fix: str = "",
) -> bool:
    status = "OK  " if ok else ("FAIL" if required else "WARN")
    suffix = f"  {detail}" if detail else ""
    print(f"[{status}] {label}{suffix}")
    if not ok and fix and fixes is not None and fix not in fixes:
        fixes.append(fix)
    return ok or not required


def _project_venv_python() -> Path:
    """Interpreter path that the repository-local `.venv` is expected to expose."""
    venv = project_root() / ".venv"
    if os.name == "nt":
        return venv / "Scripts" / "python.exe"
    return venv / "bin" / "python"


def _interpreter_matches_project_venv() -> bool:
    """True when the running interpreter is the repository-local `.venv` one."""
    try:
        return Path(sys.executable).resolve() == _project_venv_python().resolve()
    except OSError:
        return False


def _venv_fix() -> str:
    if os.name == "nt":
        return (
            "python -m venv .venv; .\\.venv\\Scripts\\Activate.ps1; "
            "pip install -r requirements.txt"
        )
    return "python -m venv .venv && source .venv/bin/activate && pip install -r requirements.txt"


def _api_key_detail(api_key: str) -> str:
    """Explain what is wrong with `ACIS_API_KEY`; an empty value means unset."""
    if not api_key:
        return (
            "not set; protected API routes return 503 "
            f"(needs >= {MIN_API_KEY_LENGTH} ASCII chars)"
        )
    if not api_key.isascii():
        return "contains non-ASCII characters; protected API routes return 503"
    return f"length {len(api_key)} < {MIN_API_KEY_LENGTH}; protected API routes return 503"


def doctor() -> int:
    """Check the interpreter, dependencies, paths and API configuration.

    Every failing or warning check records a concrete fix command, printed under
    a trailing `fix:` block, so the output says what to run instead of only what
    is broken.  `doctor` never loads `.env` itself (AGENTS.md red line 1).
    """
    print(f"ACIS {__version__} doctor")
    print(f"  python:  {platform.python_version()} ({sys.executable})")
    print(f"  repo:    {project_root()}")
    print()

    failures = 0
    fixes: list[str] = []

    if sys.version_info >= MIN_PYTHON:
        print(f"[OK  ] Python >= {MIN_PYTHON[0]}.{MIN_PYTHON[1]}")
    else:
        print(f"[FAIL] Python {MIN_PYTHON[0]}.{MIN_PYTHON[1]}+ required")
        failures += 1
        fixes.append(f"install Python {MIN_PYTHON[0]}.{MIN_PYTHON[1]}+ and recreate the venv")

    venv_python = _project_venv_python()
    in_venv = _interpreter_matches_project_venv()
    _check(
        "project .venv interpreter",
        in_venv,
        str(venv_python) if in_venv else f"running {sys.executable}; expected {venv_python}",
        required=False,
        fixes=fixes,
        fix=_venv_fix(),
    )

    for name, label in REQUIRED_MODULES:
        if not _check(
            f"dependency {name} ({label})",
            _module_available(name),
            fixes=fixes,
            fix="pip install -r requirements.txt",
        ):
            failures += 1
    for name, label in OPTIONAL_MODULES:
        available = _module_available(name)
        _check(
            f"optional {name} ({label})",
            available,
            "installed" if available else "not installed; runtime fallback applies",
            required=False,
        )

    data = data_dir()
    try:
        data.mkdir(parents=True, exist_ok=True)
        probe = data / ".acis-write-probe"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink(missing_ok=True)
        writable = True
        detail = str(data)
    except OSError as exc:
        writable = False
        detail = f"{data} ({type(exc).__name__})"
    if not _check(
        "data directory writable",
        writable,
        detail,
        fixes=fixes,
        fix=f'make "{data}" writable, or set ACIS_DATA_DIR to a writable path',
    ):
        failures += 1

    _check("database path", True, str(db_path()), required=False)
    _check("upload directory", True, str(upload_dir()), required=False)
    dist = web_dist_dir()
    _check(
        "frontend bundle",
        dist.is_dir(),
        str(dist),
        required=False,
        fixes=fixes,
        fix="npm --prefix web ci; npm --prefix web run build",
    )

    api_key = os.environ.get("ACIS_API_KEY", "").strip()
    _check(
        "ACIS_API_KEY",
        _api_key_valid(api_key),
        "configured" if _api_key_valid(api_key) else _api_key_detail(api_key),
        required=False,
        fixes=fixes,
        fix=f'$env:ACIS_API_KEY="<{MIN_API_KEY_LENGTH}+ ASCII chars>"  (or set it in .env)',
    )
    judge_key = (
        os.environ.get("AGRI_AI_JUDGE_API_KEY", "").strip()
        or os.environ.get("DEEPSEEK_API_KEY", "").strip()
    )
    _check(
        "LLM Judge/Critic key",
        bool(judge_key),
        "rules-only mode" if not judge_key else "configured",
        required=False,
        fixes=fixes,
        fix="optional: set AGRI_AI_JUDGE_API_KEY to enable the LLM Judge",
    )

    print()
    if fixes:
        print("fix:")
        for fix in fixes:
            print(f"  - {fix}")
        print()
    if failures:
        print(f"doctor: {failures} required check(s) failed")
        return 1
    print("doctor: OK")
    return 0


def _run_tui(_args: list[str]) -> int:
    from acis.ui.tui import main as tui_main

    tui_main()
    return 0


def _run_eval(args: list[str]) -> int:
    sys.path.insert(0, str(project_root()))
    from scripts.run_delivery_eval import main as eval_main

    result = eval_main(args)
    return int(result) if isinstance(result, int) else 0


def _run_orchestrator(args: list[str]) -> int:
    from acis.core.orchestrator import main as orchestrator_main

    orchestrator_main(args)
    return 0


_SUBCOMMANDS: dict[str, Callable[[list[str]], int]] = {
    "tui": _run_tui,
    "doctor": lambda _args: doctor(),
    "eval": _run_eval,
}


def main(argv: list[str] | None = None) -> int:
    """Dispatch ``python -m acis`` and the ``acis`` console script."""
    args = list(sys.argv[1:] if argv is None else argv)
    load_env()
    if args and args[0] in _SUBCOMMANDS:
        command = args.pop(0)
        return _SUBCOMMANDS[command](args)
    return _run_orchestrator(args)


if __name__ == "__main__":
    raise SystemExit(main())
