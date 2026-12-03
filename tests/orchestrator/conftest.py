from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from meru.config import MeruConfig
from meru.core.models import AgentCapabilities, AgentExecutionResult, AgentInfo


@pytest.fixture
def sample_repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    (root / "src").mkdir()
    (root / "tests").mkdir()
    (root / "ignored").mkdir()
    (root / "src" / "app.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    (root / "tests" / "test_app.py").write_text(
        "from src.app import add\n\ndef test_add():\n    assert add(1, 2) == 3\n",
        encoding="utf-8",
    )
    (root / "requirements.txt").write_text("pytest>=7\n", encoding="utf-8")
    (root / "README.md").write_text("# Demo\n\nA sample project.\n", encoding="utf-8")
    (root / ".gitignore").write_text("ignored/\n*.log\n", encoding="utf-8")
    (root / "ignored" / "secret.py").write_text("SHOULD_NOT_APPEAR = True\n", encoding="utf-8")
    (root / ".env").write_text("SUPER_SECRET_VALUE=do-not-leak\n", encoding="utf-8")
    (root / "id_rsa").write_text("PRIVATE KEY PLACEHOLDER\n", encoding="utf-8")
    (root / "logo.png").write_bytes(b"\x00\x01\x02PNGDATA")
    return root


@pytest.fixture
def fast_config(tmp_path: Path) -> MeruConfig:
    return MeruConfig(
        state_dir=".meru",
        use_worktree=False,
        verification_commands=[],
        max_context_chars=5000,
        agent_timeout_seconds=30,
        verification_timeout_seconds=30,
        max_retries=2,
    )


def make_git_repo(root: Path, *, dirty: bool = False) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "README.md").write_text("# Git demo\n", encoding="utf-8")
    run = lambda *args: subprocess.run(  # noqa: E731
        ["git", "-C", str(root), *args],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    run("init", "-q")
    run("config", "user.email", "meru@example.invalid")
    run("config", "user.name", "Meru Test")
    run("add", ".")
    run("commit", "-q", "-m", "initial")
    if dirty:
        (root / "README.md").write_text("# Git demo\n\nuncommitted user change\n", encoding="utf-8")
    return root


def fake_agent_info(name: str = "fake") -> AgentInfo:
    return AgentInfo(
        name=name,
        executable="/fake/agent",
        installed=True,
        version="fake 1.0",
        auth_status="configured",
        capabilities=AgentCapabilities(
            non_interactive=True,
            text_output=True,
            file_editing=True,
            working_directory=True,
            permission_control=True,
            exit_codes=True,
            session_continuation=False,
            auth_check=True,
        ),
        adapter_available=True,
    )


class FakeAdapter:
    def __init__(self, action=None, *, ok: bool = True) -> None:
        self.action = action
        self.ok = ok
        self.calls: list[str] = []

    def execute(self, prompt, workspace, options) -> AgentExecutionResult:
        self.calls.append(prompt)
        if self.action:
            self.action(Path(workspace))
        return AgentExecutionResult(
            agent="fake",
            ok=self.ok,
            exit_code=0 if self.ok else 1,
            final_output="fake agent output",
            duration_seconds=0.01,
            command_display="fake-agent run",
        )


class FakeRegistry:
    def __init__(self, adapter: FakeAdapter, info: AgentInfo | None = None) -> None:
        self.adapter = adapter
        self.info = info or fake_agent_info()

    def select(self, preferred="auto"):
        return self.info, self.adapter


@pytest.fixture
def write_verification_command() -> list[str]:
    import sys

    return [
        sys.executable,
        "-c",
        "import pathlib,sys; sys.exit(0 if pathlib.Path('changed.txt').exists() else 1)",
    ]
