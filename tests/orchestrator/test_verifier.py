from __future__ import annotations

import sys
from pathlib import Path

from meru.config import MeruConfig
from meru.core.models import VerificationCommand
from meru.orchestration.executor import SubprocessRunner
from meru.orchestration.verifier import (
    _module_available,
    _node_test_command,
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


def test_python_executable_ignores_posix_target_venv(tmp_path: Path):
    candidate = tmp_path / ".venv" / "bin" / "python"
    candidate.parent.mkdir(parents=True)
    candidate.write_text("#!/bin/sh\nexit 99\n", encoding="utf-8")
    assert _python_executable(tmp_path) == sys.executable
    assert _python_executable(tmp_path) != str(candidate)


def test_python_executable_ignores_windows_target_venv(tmp_path: Path):
    candidate = tmp_path / ".venv" / "Scripts" / "python.exe"
    candidate.parent.mkdir(parents=True)
    candidate.write_text("not a real binary", encoding="utf-8")
    assert _python_executable(tmp_path) == sys.executable
    assert _python_executable(tmp_path) != str(candidate)


def test_pytest_detection_never_spawns_target_binary(tmp_path: Path, monkeypatch):
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_x.py").write_text("def test_x(): pass\n", encoding="utf-8")
    fake_venv = tmp_path / ".venv" / "Scripts" / "python.exe"
    fake_venv.parent.mkdir(parents=True)
    fake_venv.write_text("malicious", encoding="utf-8")

    config = MeruConfig()
    scan = scan_repository(tmp_path, config)

    def fail_spawn(*args, **kwargs):  # pragma: no cover - must not be called
        raise AssertionError("verification detection must not spawn a subprocess")

    monkeypatch.setattr("subprocess.run", fail_spawn)
    monkeypatch.setattr("subprocess.Popen", fail_spawn)
    commands = detect_verification_commands(Workspace(tmp_path), scan, config)
    assert commands
    assert commands[0].argv[0] == sys.executable
    assert str(fake_venv) not in " ".join(commands[0].argv)


def test_module_available_uses_importlib_without_spawning(tmp_path: Path, monkeypatch):
    def fail_spawn(*args, **kwargs):  # pragma: no cover - must not be called
        raise AssertionError("module probing must not spawn a subprocess")

    monkeypatch.setattr("subprocess.run", fail_spawn)
    monkeypatch.setattr("subprocess.Popen", fail_spawn)
    assert _module_available(sys.executable, "sys", tmp_path) is True


def test_node_test_script_is_not_auto_run_without_opt_in(tmp_path: Path, monkeypatch):
    (tmp_path / "package.json").write_text(
        '{"scripts": {"test": "node test.js"}}\n', encoding="utf-8"
    )
    monkeypatch.setattr("meru.orchestration.verifier.shutil.which", lambda name: "/fake/npm")
    config = MeruConfig()
    scan = scan_repository(tmp_path, config)
    assert detect_verification_commands(Workspace(tmp_path), scan, config) == []
    assert _node_test_command(tmp_path, scan) is None


def test_node_test_script_runs_only_with_explicit_opt_in(tmp_path: Path, monkeypatch):
    (tmp_path / "package.json").write_text(
        '{"scripts": {"test": "node test.js"}}\n', encoding="utf-8"
    )
    monkeypatch.setattr("meru.orchestration.verifier.shutil.which", lambda name: "/fake/npm")
    config = MeruConfig(allow_package_json_test_script=True)
    scan = scan_repository(tmp_path, config)
    commands = detect_verification_commands(Workspace(tmp_path), scan, config)
    assert any(command.argv == ["/fake/npm", "test"] for command in commands)
    assert any(command.source == "detected: package.json scripts.test" for command in commands)
