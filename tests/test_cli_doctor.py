"""``acis doctor`` output must not contradict the dependency status."""

from __future__ import annotations

import acis.cli as cli


def test_doctor_reports_installed_optional_dependencies_correctly(monkeypatch, capsys):
    monkeypatch.setattr(cli, "_module_available", lambda _name: True)

    exit_code = cli.doctor()
    output = capsys.readouterr().out

    for name, _label in cli.OPTIONAL_MODULES:
        assert f"optional {name}" in output
    assert "not installed" not in output
    assert "installed" in output
    assert exit_code == 0


def test_doctor_warns_when_optional_dependency_is_missing(monkeypatch, capsys):
    monkeypatch.setattr(
        cli, "_module_available", lambda name: name != "openai"
    )

    exit_code = cli.doctor()
    output = capsys.readouterr().out

    assert "[WARN] optional openai (LLM Judge/Critic)" in output
    assert "not installed; runtime fallback applies" in output
    assert exit_code == 0

def _all_modules_available(monkeypatch):
    monkeypatch.setattr(cli, "_module_available", lambda _name: True)


def test_doctor_names_the_project_venv_interpreter(monkeypatch, capsys):
    """A non-venv interpreter must be called out with the command that fixes it."""
    _all_modules_available(monkeypatch)
    monkeypatch.setattr(cli, "_interpreter_matches_project_venv", lambda: False)

    exit_code = cli.doctor()
    output = capsys.readouterr().out

    assert "[WARN] project .venv interpreter" in output
    assert "python -m venv .venv" in output
    assert "pip install -r requirements.txt" in output
    assert exit_code == 0


def test_doctor_confirms_the_project_venv_interpreter(monkeypatch, capsys):
    _all_modules_available(monkeypatch)
    monkeypatch.setattr(cli, "_interpreter_matches_project_venv", lambda: True)

    cli.doctor()
    output = capsys.readouterr().out

    assert "[OK  ] project .venv interpreter" in output
    assert str(cli._project_venv_python()) in output


def test_doctor_fails_and_prints_install_command_for_missing_dependency(monkeypatch, capsys):
    monkeypatch.setattr(cli, "_module_available", lambda name: name != "fastapi")

    exit_code = cli.doctor()
    output = capsys.readouterr().out

    assert "[FAIL] dependency fastapi (fastapi)" in output
    assert "fix:" in output
    assert "pip install -r requirements.txt" in output
    assert exit_code == 1


def test_doctor_reports_api_key_state_and_required_length(monkeypatch, capsys):
    _all_modules_available(monkeypatch)
    monkeypatch.delenv("ACIS_API_KEY", raising=False)

    cli.doctor()
    output = capsys.readouterr().out
    assert "[WARN] ACIS_API_KEY" in output
    assert "not set" in output
    assert f">= {cli.MIN_API_KEY_LENGTH}" in output

    monkeypatch.setenv("ACIS_API_KEY", "k" * (cli.MIN_API_KEY_LENGTH - 1))
    cli.doctor()
    output = capsys.readouterr().out
    assert f"length {cli.MIN_API_KEY_LENGTH - 1} < {cli.MIN_API_KEY_LENGTH}" in output

    monkeypatch.setenv("ACIS_API_KEY", "k" * cli.MIN_API_KEY_LENGTH)
    cli.doctor()
    output = capsys.readouterr().out
    assert "[OK  ] ACIS_API_KEY" in output
    assert "configured" in output


def test_doctor_rejects_non_ascii_api_key(monkeypatch, capsys):
    _all_modules_available(monkeypatch)
    monkeypatch.setenv("ACIS_API_KEY", "密" * 40)

    cli.doctor()
    output = capsys.readouterr().out

    assert "[WARN] ACIS_API_KEY" in output
    assert "non-ASCII" in output


def test_doctor_fails_when_data_directory_is_not_writable(monkeypatch, capsys, tmp_path):
    _all_modules_available(monkeypatch)
    blocker = tmp_path / "blocker"
    blocker.write_text("not a directory", encoding="utf-8")
    monkeypatch.setattr(cli, "data_dir", lambda: blocker / "data")

    exit_code = cli.doctor()
    output = capsys.readouterr().out

    assert "[FAIL] data directory writable" in output
    assert "ACIS_DATA_DIR" in output
    assert exit_code == 1


def test_doctor_never_loads_dotenv(monkeypatch, capsys):
    """Loading .env belongs to the entry point, never to doctor itself."""
    _all_modules_available(monkeypatch)

    def _boom(*_args, **_kwargs):
        raise AssertionError("doctor must not call load_env()")

    monkeypatch.setattr(cli, "load_env", _boom)

    cli.doctor()
    assert "ACIS" in capsys.readouterr().out

