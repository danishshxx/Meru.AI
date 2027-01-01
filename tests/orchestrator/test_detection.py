from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from meru.adapters.base import AgentOptions
from meru.adapters.copilot import CopilotAdapter
from meru.adapters.opencode import OpencodeAdapter
from meru.adapters.registry import AgentRegistry
from meru.core.exceptions import AgentNotFoundError, UnsupportedAgentError
from meru.orchestration.executor import SubprocessRunner


def test_missing_agent_selection_fails_clearly(monkeypatch):
    monkeypatch.setattr("meru.adapters.base.shutil.which", lambda _name: None)
    monkeypatch.setattr("meru.adapters.registry.shutil.which", lambda _name: None)
    registry = AgentRegistry(SubprocessRunner())
    with pytest.raises(AgentNotFoundError) as exc:
        registry.select("auto")
    assert "No compatible coding agent" in str(exc.value)


def test_installed_unsupported_agent_is_reported_but_not_adapted(monkeypatch):
    monkeypatch.setattr("meru.adapters.base.shutil.which", lambda _name: None)
    monkeypatch.setattr(
        "meru.adapters.registry.shutil.which",
        lambda name: r"C:\fake\claude.exe" if name == "claude" else None,
    )
    registry = AgentRegistry(SubprocessRunner())
    infos = registry.detect_all()
    claude = next(info for info in infos if info.name == "claude")
    assert claude.installed
    assert claude.adapter_available is False
    assert "no verified adapter" in claude.notes.lower()
    with pytest.raises(UnsupportedAgentError):
        registry.select("claude")


def test_opencode_capabilities_and_default_command_are_safe():
    adapter = OpencodeAdapter(SubprocessRunner())
    caps = adapter.capabilities()
    assert caps.non_interactive and caps.json_output and caps.file_editing
    assert caps.permission_control
    options = AgentOptions(timeout_seconds=10, allow_shell=False, run_id="test")
    argv = adapter.build_command("hello", Path("."), options)
    assert "run" in argv and "--format" in argv and "json" in argv
    assert "--standalone" in argv
    assert argv[argv.index("--agent") + 1] == "meru"
    assert "--auto" not in argv
    # Prompt is sent over stdin so the Windows .cmd shim cannot truncate it.
    assert "hello" not in argv


def test_opencode_shell_flag_is_explicit_only():
    adapter = OpencodeAdapter(SubprocessRunner())
    argv = adapter.build_command(
        "hello", Path("."), AgentOptions(timeout_seconds=10, allow_shell=True, run_id="test")
    )
    assert "--auto" in argv


def test_copilot_command_uses_explicit_permissions_and_denies_shell():
    adapter = CopilotAdapter(SubprocessRunner())
    argv = adapter.build_command(
        "do work", Path("."), AgentOptions(timeout_seconds=10, allow_shell=False, run_id="test")
    )
    assert "-p" not in argv  # prompt is sent over stdin
    assert "do work" not in argv
    assert "--no-custom-instructions" in argv
    assert "--allow-tool" in argv and "read" in argv and "write" in argv
    assert "--deny-tool" in argv
    assert "shell" in argv
    assert "write(*.env)" in argv


def test_opencode_auth_status_uses_safe_auth_list(monkeypatch):
    adapter = OpencodeAdapter(SubprocessRunner())

    def fake_run(*args, **kwargs):
        return subprocess.CompletedProcess(
            args=args[0], returncode=0, stdout="DeepSeek  API key  stored\n", stderr=""
        )

    monkeypatch.setattr("meru.adapters.opencode.subprocess.run", fake_run)
    assert adapter._auth_status("opencode") == "configured"

    def fake_empty(*args, **kwargs):
        return subprocess.CompletedProcess(args=args[0], returncode=0, stdout="", stderr="")

    monkeypatch.setattr("meru.adapters.opencode.subprocess.run", fake_empty)
    assert adapter._auth_status("opencode") == "not_configured"
