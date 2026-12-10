from __future__ import annotations

import io
from pathlib import Path
from types import SimpleNamespace

import pytest

from meru.ui import launcher
from meru.ui.launcher import (
    Command,
    Session,
    banner_lines,
    parse_command,
    run_launcher,
    should_launch,
    switch_agent,
)


class TtyStream(io.StringIO):
    encoding = "utf-8"

    def isatty(self) -> bool:
        return True


class FakeStdin(io.StringIO):
    def isatty(self) -> bool:
        return True


class FakeAgentInfo:
    def __init__(self, name: str, usable: bool, version: str = "1.0.0") -> None:
        self.name = name
        self.usable = usable
        self.version = version
        self.adapter_available = True


# ---------------------------------------------------------------------------
# Pure parsing
# ---------------------------------------------------------------------------


def test_parse_command_classifies_input():
    assert parse_command("") == Command("empty")
    assert parse_command("   ") == Command("empty")
    assert parse_command("add a feature") == Command("text", "add a feature")
    assert parse_command("/exit").kind == "exit"
    assert parse_command("/quit").kind == "exit"
    assert parse_command("/help").kind == "help"
    assert parse_command("/clear").kind == "action"
    assert parse_command("/clear").value == "clear"
    assert parse_command("/doctor").value == "doctor"
    assert parse_command("/scan").value == "scan"
    assert parse_command("/report").value == "report"


def test_parse_command_agent_and_mode_arguments():
    agent = parse_command("/agent opencode")
    assert agent.kind == "agent"
    assert agent.argument == "opencode"

    mode = parse_command("/MODE   build ")
    assert mode.kind == "mode"
    assert mode.argument == "build"


def test_parse_command_unknown_slash():
    result = parse_command("/nope something")
    assert result.kind == "unknown"
    assert result.value == "nope"
    assert result.argument == "something"


# ---------------------------------------------------------------------------
# Non-TTY safety
# ---------------------------------------------------------------------------


def test_should_launch_false_for_non_tty_stdout():
    args = SimpleNamespace(command=None, json=False)
    assert should_launch(args, stdin=FakeStdin(), stdout=io.StringIO()) is False


def test_should_launch_false_when_subcommand_present():
    args = SimpleNamespace(command="doctor", json=False)
    assert should_launch(args, stdin=FakeStdin(), stdout=TtyStream()) is False


def test_should_launch_false_for_json():
    args = SimpleNamespace(command=None, json=True)
    assert should_launch(args, stdin=FakeStdin(), stdout=TtyStream()) is False


def test_should_launch_true_only_for_tty_pair():
    args = SimpleNamespace(command=None, json=False)
    assert should_launch(args, stdin=FakeStdin(), stdout=TtyStream()) is True


def test_main_without_args_non_tty_prints_help(capsys):
    from meru.cli import main

    # Under pytest stdout is not a TTY, so this must not block on input().
    code = main([])
    assert code == 0
    out = capsys.readouterr().out
    assert "doctor" in out
    assert "build" in out
    assert "usage: meru" in out


# ---------------------------------------------------------------------------
# Banner / rendering
# ---------------------------------------------------------------------------


def test_banner_is_ascii_safe(capsys):
    from meru.ui import Console

    console = Console(stream=io.StringIO(), force_color=False, ascii_only=True)
    rows = banner_lines(console)
    text = "\n".join(rows)
    assert "MERU" in text
    assert all(ord(char) < 128 for char in text)


def test_banner_uses_blocks_on_utf8(capsys):
    from meru.ui import Console

    console = Console(stream=TtyStream(), force_color=False, ascii_only=False)
    rows = banner_lines(console)
    assert len(rows) == 5
    assert "\u2588" in "".join(rows)


def test_render_home_shows_context_and_shortcuts():
    from meru.ui import Console

    out = io.StringIO()
    console = Console(stream=out, force_color=False, ascii_only=True)
    session = Session(root=Path("/repo"), agent="opencode", mode="build", verify_command="pytest -q")
    git = SimpleNamespace(is_repo=True, branch="main")
    launcher.render_home(console, session, [FakeAgentInfo("opencode", True)], git=git)
    text = out.getvalue()
    assert "MERU" in text
    assert "build" in text
    assert "opencode" in text
    assert "pytest -q" in text
    assert "/agent" in text and "/exit" in text
    assert "READY" in text


def test_render_home_marks_missing_agent():
    from meru.ui import Console

    out = io.StringIO()
    console = Console(stream=out, force_color=False, ascii_only=True)
    session = Session(root=Path("/repo"))
    git = SimpleNamespace(is_repo=False, branch="")
    launcher.render_home(console, session, [FakeAgentInfo("copilot", False)], git=git)
    text = out.getvalue()
    assert "MISSING" in text
    assert "not a git repo" in text


# ---------------------------------------------------------------------------
# Session mutation
# ---------------------------------------------------------------------------


def test_switch_agent_rejects_unknown(tmp_path: Path):
    from meru.ui import Console

    err = io.StringIO()
    console = Console(stream=io.StringIO(), error_stream=err, force_color=False)
    session = Session(root=tmp_path, agent="auto")
    assert switch_agent(session, "definitely-not-an-agent", console) is False
    assert session.agent == "auto"


def test_switch_agent_accepts_verified_adapter(tmp_path: Path):
    from meru.ui import Console

    console = Console(stream=io.StringIO(), error_stream=io.StringIO(), force_color=False)
    session = Session(root=tmp_path, agent="auto")
    assert switch_agent(session, "opencode", console) is True
    assert session.agent == "opencode"


def test_session_mode_validation():
    session = Session(root=Path("."))
    assert session.set_mode("build") is True
    assert session.mode == "build"
    assert session.set_mode("nonsense") is False
    assert session.mode == "build"


# ---------------------------------------------------------------------------
# Loop dispatch
# ---------------------------------------------------------------------------


def test_launcher_dispatches_slash_commands(monkeypatch, tmp_path: Path):
    from meru.ui import Console

    monkeypatch.setattr(launcher, "_default_verify_command", lambda session: "pytest -q")
    console = Console(stream=io.StringIO(), error_stream=io.StringIO(), force_color=False)

    lines = iter(["/mode build", "/agent opencode", "/nope", "/exit"])

    def fake_input(_prompt: str = "") -> str:
        return next(lines)

    code = run_launcher(tmp_path, console, input_func=fake_input, agents=[])
    assert code == 0
    out = console.stream.getvalue()
    assert "Mode set to build" in out
    assert "Agent set to opencode" in out
    assert "Unknown command" in out


def test_launcher_eof_exits_cleanly(monkeypatch, tmp_path: Path):
    from meru.ui import Console

    monkeypatch.setattr(launcher, "_default_verify_command", lambda session: "none")
    console = Console(stream=io.StringIO(), error_stream=io.StringIO(), force_color=False)

    def boom(_prompt: str = "") -> str:
        raise EOFError

    assert run_launcher(tmp_path, console, input_func=boom, agents=[]) == 0


def test_launcher_plain_text_uses_active_mode(monkeypatch, tmp_path: Path):
    from meru.ui import Console
    from meru import cli

    monkeypatch.setattr(launcher, "_default_verify_command", lambda session: "pytest")
    calls: list[str] = []

    def fake_plan(args):
        calls.append("plan:" + args.request)
        return 0

    def fake_build(args):
        calls.append("build:" + args.request)
        return 0

    monkeypatch.setattr(cli, "cmd_plan", fake_plan)
    monkeypatch.setattr(cli, "cmd_build", fake_build)

    console = Console(stream=io.StringIO(), error_stream=io.StringIO(), force_color=False)
    lines = iter(["first task", "/mode build", "second task", "/exit"])

    code = run_launcher(tmp_path, console, input_func=lambda _p="": next(lines), agents=[])
    assert code == 0
    assert calls == ["plan:first task", "build:second task"]


def test_build_dispatch_never_auto_approves(monkeypatch, tmp_path: Path):
    from meru.ui import Console
    from meru import cli

    monkeypatch.setattr(launcher, "_default_verify_command", lambda session: "pytest")
    captured = {}

    def fake_build(args):
        captured["yes"] = args.yes
        captured["agent"] = args.agent
        return 0

    monkeypatch.setattr(cli, "cmd_build", fake_build)

    session = Session(root=tmp_path, agent="copilot", mode="build")
    console = Console(stream=io.StringIO(), error_stream=io.StringIO(), force_color=False)
    launcher.run_text(session, "do it", console)
    assert captured["yes"] is False
    assert captured["agent"] == "copilot"
