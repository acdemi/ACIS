"""Every ``acis`` subpackage must be importable after the package refactor."""

from __future__ import annotations

import importlib
import pkgutil
from pathlib import Path

import acis


def test_import_every_acis_submodule() -> None:
    failures: list[tuple[str, str]] = []
    for module_info in pkgutil.walk_packages(acis.__path__, acis.__name__ + "."):
        try:
            importlib.import_module(module_info.name)
        except Exception as exc:  # noqa: BLE001 - report every failing import
            failures.append((module_info.name, f"{type(exc).__name__}: {exc}"))
    assert failures == []


def test_public_entry_modules_import() -> None:
    importlib.import_module("acis.cli")
    importlib.import_module("acis.core.orchestrator")
    importlib.import_module("acis.api.app")
    importlib.import_module("acis.ui.tui")


def test_importing_tui_does_not_mutate_environment() -> None:
    """The package refactor design forbids import-time ``os.environ`` writes."""
    import os
    import subprocess
    import sys

    watched = ("NEO4J_URI", "NEO4J_USER", "HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE")
    env = {key: value for key, value in os.environ.items() if key not in watched}
    code = (
        "import os, acis.ui.tui\n"
        "print(os.environ.get('NEO4J_URI', '<unset>'))\n"
        "print(os.environ.get('NEO4J_USER', '<unset>'))\n"
        "print(os.environ.get('HF_HUB_OFFLINE', '<unset>'))\n"
        "print(os.environ.get('TRANSFORMERS_OFFLINE', '<unset>'))\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(Path(__file__).resolve().parent.parent),
        env=env,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr[-2000:]
    assert proc.stdout.splitlines() == ["<unset>"] * 4
