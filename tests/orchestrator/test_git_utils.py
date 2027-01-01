from __future__ import annotations

import subprocess
from pathlib import Path

from meru.workspace import git_utils


def test_run_git_uses_filtered_env_and_terminal_prompt_override(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "super-secret-value")
    monkeypatch.setenv("GITHUB_TOKEN", "ghp_" + "A1b2" * 10)
    captured: dict[str, object] = {}

    def fake_run(argv, **kwargs):
        captured["argv"] = argv
        captured["kwargs"] = kwargs
        return subprocess.CompletedProcess(argv, 0, stdout="ok\n", stderr="")

    monkeypatch.setattr(git_utils.subprocess, "run", fake_run)
    result = git_utils._run_git(tmp_path, ["status", "--short"])
    assert result.returncode == 0
    kwargs = captured["kwargs"]
    env = kwargs["env"]
    assert kwargs["shell"] is False
    assert env["GIT_TERMINAL_PROMPT"] == "0"
    assert "OPENROUTER_API_KEY" not in env
    assert "GITHUB_TOKEN" not in env
    assert "super-secret-value" not in env.values()
    assert any(key.upper() == "PATH" for key in env)
