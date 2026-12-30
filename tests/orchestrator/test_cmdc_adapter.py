from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from meru.adapters import cmdc as cmdc_module
from meru.adapters.base import AgentOptions
from meru.adapters.cmdc import CmdcAdapter, probe_help
from meru.adapters.registry import AgentRegistry
from meru.core.exceptions import UnsupportedAgentError
from meru.core.models import AgentInfo, CommandResult
from meru.orchestration.executor import SubprocessRunner

_AUTH_ENV_VARS = (
    "CMDC_API_KEY",
    "COMMAND_CODE_API_KEY",
    "DEEPSEEK_API_KEY",
    "OPENAI_API_KEY",
    "ANTHROPIC_API_KEY",
    "OPENROUTER_API_KEY",
)


def _clear_auth_env(monkeypatch) -> None:
    for name in _AUTH_ENV_VARS:
        monkeypatch.delenv(name, raising=False)


def _fake_home(monkeypatch, tmp_path: Path) -> Path:
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)

    class FakePath:
        @staticmethod
        def home() -> Path:
            return home

    monkeypatch.setattr(cmdc_module, "Path", FakePath)
    return home


class FakeRunner:
    def __init__(self, result: CommandResult) -> None:
        self.result = result
        self.calls: list[dict] = []

    def run(self, argv, workspace, **kwargs) -> CommandResult:
        self.calls.append({"argv": list(argv), "workspace": Path(workspace), **kwargs})
        return self.result


def test_cmdc_detect_missing_binary(monkeypatch):
    monkeypatch.setattr("meru.adapters.base.shutil.which", lambda _name: None)
    adapter = CmdcAdapter(SubprocessRunner())
    info = adapter.detect()
    assert info.name == "cmdc"
    assert info.installed is False
    assert info.adapter_available is True
    assert info.usable is False
    assert "not found" in info.notes.lower()


def test_cmdc_execute_missing_binary_fails_cleanly(monkeypatch, tmp_path: Path):
    monkeypatch.setattr("meru.adapters.base.shutil.which", lambda _name: None)
    adapter = CmdcAdapter(SubprocessRunner())
    result = adapter.execute(
        "do work",
        tmp_path,
        AgentOptions(timeout_seconds=10, allow_shell=False, run_id="r1"),
    )
    assert result.ok is False
    assert "not found" in result.error.lower()


def test_cmdc_detect_does_not_claim_configured_from_env_key(
    monkeypatch, tmp_path: Path
):
    _clear_auth_env(monkeypatch)
    _fake_home(monkeypatch, tmp_path)
    monkeypatch.setenv("CMDC_API_KEY", "configured-for-test")
    monkeypatch.setenv("OPENAI_API_KEY", "also-not-forwarded")
    monkeypatch.setattr(
        "meru.adapters.base.shutil.which", lambda name: "C:/tools/cmdc.cmd"
    )

    def fake_run(*args, **kwargs):
        return subprocess.CompletedProcess(
            args=args[0],
            returncode=0,
            stdout="1.100.3\n",
            stderr="",
        )

    monkeypatch.setattr("meru.adapters.base.subprocess.run", fake_run)
    adapter = CmdcAdapter(SubprocessRunner())
    info = adapter.detect()
    assert info.installed is True
    assert info.executable == "C:/tools/cmdc.cmd"
    assert info.version == "1.100.3"
    assert info.auth_status != "configured"
    assert info.auth_status == "not_configured"
    assert info.adapter_available is True
    assert info.usable is False


def test_cmdc_auth_status_ignores_env_keys_even_without_local_store(
    monkeypatch, tmp_path: Path
):
    _clear_auth_env(monkeypatch)
    _fake_home(monkeypatch, tmp_path)
    monkeypatch.setenv("CMDC_API_KEY", "configured-for-test")
    adapter = CmdcAdapter(SubprocessRunner())
    assert adapter._auth_status() == "not_configured"


def test_cmdc_auth_status_not_configured_without_env_or_home(
    monkeypatch, tmp_path: Path
):
    _clear_auth_env(monkeypatch)
    _fake_home(monkeypatch, tmp_path)
    adapter = CmdcAdapter(SubprocessRunner())
    assert adapter._auth_status() == "not_configured"


def test_cmdc_auth_status_unknown_when_commandcode_dir_exists(
    monkeypatch, tmp_path: Path
):
    _clear_auth_env(monkeypatch)
    home = _fake_home(monkeypatch, tmp_path)
    (home / ".commandcode").mkdir()
    adapter = CmdcAdapter(SubprocessRunner())
    assert adapter._auth_status() == "unknown"


def test_cmdc_build_command_defaults_are_safe(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(
        "meru.adapters.base.shutil.which", lambda name: "C:/tools/cmdc.cmd"
    )
    adapter = CmdcAdapter(SubprocessRunner())
    argv = adapter.build_command(
        "secret prompt text",
        Path("."),
        AgentOptions(timeout_seconds=10, allow_shell=False, run_id="r1"),
    )
    assert argv[0] == "C:/tools/cmdc.cmd"
    assert "--print" in argv
    assert argv[argv.index("--output-format") + 1] == "text"
    assert "--no-session" in argv
    assert "--no-auto-update" in argv
    assert "--skip-onboarding" in argv
    assert "--safe-mode" in argv
    assert argv[argv.index("--permission-mode") + 1] == "accept-edits"
    assert "--yolo" not in argv
    assert "secret prompt text" not in argv


def test_cmdc_shell_flag_only_with_explicit_allow_shell(monkeypatch):
    monkeypatch.setattr(
        "meru.adapters.base.shutil.which", lambda name: "C:/tools/cmdc.cmd"
    )
    adapter = CmdcAdapter(SubprocessRunner())
    argv = adapter.build_command(
        "prompt",
        Path("."),
        AgentOptions(timeout_seconds=10, allow_shell=True, run_id="r1"),
    )
    assert argv.count("--yolo") == 1
    assert argv[argv.index("--permission-mode") + 1] == "accept-edits"


def test_cmdc_execute_sends_prompt_via_stdin(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(
        "meru.adapters.base.shutil.which", lambda name: "C:/tools/cmdc.cmd"
    )
    runner_result = CommandResult(
        argv=["cmdc", "--print"],
        cwd=str(tmp_path),
        exit_code=0,
        stdout="done\n",
        stderr="",
        duration_seconds=0.2,
        command_display="cmdc --print",
    )
    runner = FakeRunner(runner_result)
    adapter = CmdcAdapter(runner)  # type: ignore[arg-type]
    options = AgentOptions(timeout_seconds=12, allow_shell=False, run_id="run-1")

    result = adapter.execute("fix the bug", tmp_path, options)

    assert result.ok is True
    assert result.final_output == "done"
    assert result.agent == "cmdc"
    assert len(runner.calls) == 1
    call = runner.calls[0]
    assert call["argv"] == adapter.build_command("fix the bug", tmp_path, options)
    assert "fix the bug" not in call["argv"]
    assert call["input_text"] == "fix the bug"
    assert call["timeout"] == 12
    assert call["execution_id"] == "run-1"


def test_cmdc_execute_reports_timeout_and_rate_limit(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(
        "meru.adapters.base.shutil.which", lambda name: "C:/tools/cmdc.cmd"
    )
    runner_result = CommandResult(
        argv=["cmdc", "--print"],
        cwd=str(tmp_path),
        exit_code=None,
        stdout="",
        stderr="HTTP 429 Too Many Requests",
        timed_out=True,
        error="timed out",
        command_display="cmdc --print",
    )
    adapter = CmdcAdapter(FakeRunner(runner_result))  # type: ignore[arg-type]
    result = adapter.execute(
        "do work",
        tmp_path,
        AgentOptions(timeout_seconds=1, allow_shell=False, run_id="r2"),
    )
    assert result.ok is False
    assert result.timed_out is True
    assert result.error == "timed out"
    assert any("rate limit" in note.lower() for note in result.policy_notes)


def test_cmdc_probe_help_uses_shell_false_and_safe_env(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "should-not-forward")
    captured: dict = {}

    def fake_run(argv, **kwargs):
        captured["argv"] = argv
        captured.update(kwargs)
        return subprocess.CompletedProcess(
            args=argv,
            returncode=0,
            stdout="Usage: cmdc\n  -p, --print [query]\n  --output-format <format>\n",
            stderr="",
        )

    monkeypatch.setattr(cmdc_module.subprocess, "run", fake_run)
    verified, text = probe_help("C:/tools/cmdc.cmd")
    assert verified is True
    assert "--print" in text
    assert captured["argv"] == ["C:/tools/cmdc.cmd", "--help"]
    assert captured["shell"] is False
    assert "OPENAI_API_KEY" not in captured["env"]


def test_cmdc_probe_help_rejects_missing_flags(monkeypatch):
    def fake_run(argv, **kwargs):
        return subprocess.CompletedProcess(
            args=argv, returncode=0, stdout="interactive only\n", stderr=""
        )

    monkeypatch.setattr(cmdc_module.subprocess, "run", fake_run)
    verified, text = probe_help("C:/tools/cmdc.cmd")
    assert verified is False
    assert "interactive only" in text


def test_registry_includes_cmdc_and_keeps_cmd_alias_unsupported():
    registry = AgentRegistry(SubprocessRunner())
    names = registry.adapter_names()
    assert names == ["cmdc", "copilot", "opencode"]
    assert isinstance(registry.get_adapter("cmdc"), CmdcAdapter)
    with pytest.raises(UnsupportedAgentError):
        registry.get_adapter("cmd")


def test_registry_detect_all_ignores_windows_cmd_exe(monkeypatch):
    registry = AgentRegistry(SubprocessRunner())
    for name, adapter in registry._adapters.items():
        monkeypatch.setattr(
            adapter,
            "detect",
            lambda name=name: AgentInfo(
                name=name,
                installed=False,
                auth_status="not_checked",
                adapter_available=True,
            ),
        )
    monkeypatch.setattr(
        "meru.adapters.registry.shutil.which",
        lambda name: "C:/Windows/System32/cmd.exe" if name == "cmd" else None,
    )
    infos = registry.detect_all()
    names = {info.name for info in infos}
    assert "cmd" not in names
    assert {"cmdc", "copilot", "opencode"} <= names


def test_registry_select_cmdc_returns_cmdc_adapter(monkeypatch, tmp_path: Path):
    _clear_auth_env(monkeypatch)
    home = _fake_home(monkeypatch, tmp_path)
    (home / ".commandcode").mkdir()
    fake_bin = tmp_path / "cmdc.cmd"
    fake_bin.write_text("@echo off\n", encoding="utf-8")
    monkeypatch.setattr(
        "meru.adapters.base.shutil.which",
        lambda name: str(fake_bin) if name == "cmdc" else None,
    )

    def fake_run(*args, **kwargs):
        return subprocess.CompletedProcess(
            args=args[0], returncode=0, stdout="1.100.3\n", stderr=""
        )

    monkeypatch.setattr("meru.adapters.base.subprocess.run", fake_run)
    registry = AgentRegistry(SubprocessRunner())
    info, adapter = registry.select("cmdc")
    assert info.name == "cmdc"
    assert info.usable is True
    assert isinstance(adapter, CmdcAdapter)
