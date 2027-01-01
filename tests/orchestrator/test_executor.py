from __future__ import annotations

import sys
from pathlib import Path

from meru.orchestration.executor import SubprocessRunner, safe_subprocess_env


def test_subprocess_success_capture(tmp_path: Path):
    runner = SubprocessRunner()
    result = runner.run(
        [sys.executable, "-c", "import sys; print('hello'); print('warn', file=sys.stderr)"],
        tmp_path,
        timeout=10,
    )
    assert result.exit_code == 0
    assert "hello" in result.stdout
    assert "warn" in result.stderr
    assert result.duration_seconds >= 0
    assert result.error == ""


def test_subprocess_failure_capture(tmp_path: Path):
    runner = SubprocessRunner()
    result = runner.run(
        [sys.executable, "-c", "import sys; print('bad', file=sys.stderr); sys.exit(3)"],
        tmp_path,
        timeout=10,
    )
    assert result.exit_code == 3
    assert "bad" in result.stderr


def test_subprocess_receives_stdin_prompt(tmp_path: Path):
    runner = SubprocessRunner()
    result = runner.run(
        [sys.executable, "-c", "import sys; data = sys.stdin.read(); print(len(data)); print(data.strip())"],
        tmp_path,
        timeout=10,
        input_text="line one\nline two\n",
    )
    assert result.exit_code == 0
    assert "line one" in result.stdout
    assert "line two" in result.stdout


def test_subprocess_timeout_is_terminated(tmp_path: Path):
    runner = SubprocessRunner()
    result = runner.run(
        [sys.executable, "-c", "import time; time.sleep(10)"],
        tmp_path,
        timeout=0.5,
    )
    assert result.timed_out is True
    assert result.exit_code not in (0,)
    assert "timeout" in result.error.lower()


def test_output_is_truncated(tmp_path: Path):
    runner = SubprocessRunner(max_output_chars=50)
    result = runner.run(
        [sys.executable, "-c", "print('x' * 500)"],
        tmp_path,
        timeout=10,
    )
    assert result.truncated is True
    assert len(result.stdout) < 200
    assert "truncated" in result.stdout


def test_invalid_argv_is_rejected(tmp_path: Path):
    runner = SubprocessRunner()
    result = runner.run([], tmp_path, timeout=5)
    assert result.exit_code is None
    assert "Invalid argv" in result.error


def test_secret_environment_is_not_passed_to_children(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "super-secret-value")
    runner = SubprocessRunner()
    result = runner.run(
        [
            sys.executable,
            "-c",
            "import os; print(os.getenv('OPENROUTER_API_KEY', 'MISSING'))",
        ],
        tmp_path,
        timeout=10,
    )
    assert "MISSING" in result.stdout
    assert "super-secret-value" not in result.stdout


def test_safe_environment_keeps_runtime_paths(monkeypatch):
    monkeypatch.setenv("OPENCODE_CONFIG", "C:/tmp/config.json")
    env = safe_subprocess_env()
    assert "PATH" in env or "Path" in env
    assert env.get("OPENCODE_CONFIG") == "C:/tmp/config.json"
