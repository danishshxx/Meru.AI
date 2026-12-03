from __future__ import annotations

import sys
from pathlib import Path

from meru.config import MeruConfig
from meru.core.models import VerificationCommand
from meru.orchestration.executor import SubprocessRunner
from meru.orchestration.verifier import (
    _python_executable,
    detect_verification_commands,
    run_verification,
    verification_failure_context,
)
from meru.workspace.protection import Workspace
from meru.workspace.scanner import scan_repository


def test_verification_success(tmp_path: Path):
    workspace = Workspace(tmp_path)
    commands = [
        VerificationCommand([sys.executable, "-c", "print('verified')"], "custom success")
    ]
    result = run_verification(commands, workspace, SubprocessRunner(), timeout_seconds=10)
    assert result.ok is True
    assert result.available is True
    assert result.commands[0].stdout.strip() == "verified"


def test_verification_failure_and_context(tmp_path: Path):
    workspace = Workspace(tmp_path)
    commands = [
        VerificationCommand(
            [sys.executable, "-c", "import sys; print('assert failed'); sys.exit(2)"],
            "custom failure",
        )
    ]
    result = run_verification(commands, workspace, SubprocessRunner(), timeout_seconds=10)
    assert result.ok is False
    context = verification_failure_context(result)
    assert "Verification failed" in context
    assert "assert failed" in context
    assert "exit=2" in context


def test_no_verification_commands_is_not_a_false_success(tmp_path: Path):
    result = run_verification([], Workspace(tmp_path), SubprocessRunner())
    assert result.available is False
    assert "No verification command" in result.notes[0]


def test_configured_commands_take_precedence(tmp_path: Path):
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_x.py").write_text("def test_x(): pass\n", encoding="utf-8")
    config = MeruConfig(verification_commands=[[sys.executable, "-c", "print('configured')"]])
    scan = scan_repository(tmp_path, config)
    commands = detect_verification_commands(Workspace(tmp_path), scan, config)
    assert len(commands) == 1
    assert commands[0].source == ".meru/config.json"
    assert commands[0].argv[-1] == "print('configured')"


def test_python_pytest_command_is_detected(tmp_path: Path, monkeypatch):
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_x.py").write_text("def test_x(): pass\n", encoding="utf-8")
    config = MeruConfig()
    scan = scan_repository(tmp_path, config)
    monkeypatch.setattr("meru.orchestration.verifier._python_executable", lambda root: sys.executable)
    monkeypatch.setattr("meru.orchestration.verifier._module_available", lambda *args: True)
    commands = detect_verification_commands(Workspace(tmp_path), scan, config)
    assert any(command.argv[1:] == ["-m", "pytest", "-q"] for command in commands)


def test_python_executable_falls_back_to_current_interpreter(tmp_path: Path):
    # No .venv/venv in this repository: verification must not assume a bare
    # "python" is on PATH (it may be "py" on Windows or "python3" on macOS).
    assert _python_executable(tmp_path) == sys.executable


def test_python_executable_detects_posix_venv(tmp_path: Path):
    candidate = tmp_path / ".venv" / "bin" / "python"
    candidate.parent.mkdir(parents=True)
    candidate.write_text("", encoding="utf-8")
    assert _python_executable(tmp_path) == str(candidate)


def test_python_executable_detects_windows_venv(tmp_path: Path):
    candidate = tmp_path / ".venv" / "Scripts" / "python.exe"
    candidate.parent.mkdir(parents=True)
    candidate.write_text("", encoding="utf-8")
    assert _python_executable(tmp_path) == str(candidate)
