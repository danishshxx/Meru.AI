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


# ---------------------------------------------------------------------------
# One-shot v0.2: status/apply/clean, pool control, dynamic adapters
# ---------------------------------------------------------------------------


def test_parse_command_supports_status_apply_clean_with_arguments():
    status = parse_command("/status")
    assert status.kind == "action"
    assert status.value == "status"
    assert status.argument == ""

    apply = parse_command("/apply --yes --keep-worktree --run 20260101-120000-abcdef")
    assert apply.kind == "action"
    assert apply.value == "apply"
    assert apply.argument == "--yes --keep-worktree --run 20260101-120000-abcdef"

    clean = parse_command("/CLEAN --all --dry-run")
    assert clean.kind == "action"
    assert clean.value == "clean"
    assert clean.argument == "--all --dry-run"


def test_launcher_help_and_rows_are_dynamic():
    from meru.ui import Console

    out = io.StringIO()
    console = Console(stream=out, force_color=False, ascii_only=True)
    launcher.render_help(console, ["cmdc", "copilot", "opencode"])
    text = out.getvalue()
    assert "/agent <cmdc|copilot|opencode>" in text
    assert "/agent on|off <name>" in text
    assert "/status" in text and "/apply" in text and "/clean" in text

    rows_out = io.StringIO()
    rows_console = Console(stream=rows_out, force_color=False, ascii_only=True)
    rows = launcher.agent_rows(
        rows_console,
        [
            FakeAgentInfo("cmdc", True, "1.100.3"),
            FakeAgentInfo("copilot", True, "1.0.0"),
            FakeAgentInfo("opencode", False, ""),
        ],
        {
            "cmdc": "COOLDOWN [1m 5s]",
            "copilot": "DISABLED",
            "opencode": "MISSING",
        },
    )
    joined = "\n".join(rows)
    assert "cmdc" in joined and "COOLDOWN [1m 5s]" in joined
    assert "copilot" in joined and "DISABLED" in joined
    assert "opencode" in joined and "MISSING" in joined
    for row in rows:
        for marker in ("\x1b[", "\u2588"):
            assert marker not in row


def test_switch_agent_supports_cmdc_and_disabled_fail_closed(tmp_path: Path):
    from meru.config import MeruConfig
    from meru.ui import Console

    err = io.StringIO()
    out = io.StringIO()
    console = Console(stream=out, error_stream=err, force_color=False)
    session = Session(root=tmp_path, agent="auto")

    assert switch_agent(session, "cmdc", console) is True
    assert session.agent == "cmdc"

    assert switch_agent(session, "off cmdc", console) is True
    assert session.agent == "auto"
    assert MeruConfig.load(tmp_path).disabled_agents == ["cmdc"]

    err.truncate(0)
    err.seek(0)
    assert switch_agent(session, "cmdc", console) is False
    assert session.agent == "auto"
    message = err.getvalue()
    assert (
        "Agent 'cmdc' is disabled in .meru/config.json. Enable with /agent on cmdc."
        in message
    )

    assert switch_agent(session, "on cmdc", console) is True
    assert MeruConfig.load(tmp_path).disabled_agents == []
    assert switch_agent(session, "cmdc", console) is True
    assert session.agent == "cmdc"


def test_switch_agent_on_off_rejects_bad_usage_and_unknown_name(tmp_path: Path):
    from meru.ui import Console

    err = io.StringIO()
    console = Console(stream=io.StringIO(), error_stream=err, force_color=False)
    session = Session(root=tmp_path, agent="auto")

    assert switch_agent(session, "off", console) is False
    assert switch_agent(session, "off nope", console) is False
    assert switch_agent(session, "on nope", console) is False
    assert session.agent == "auto"
    assert "Usage: /agent on|off" in err.getvalue()
    assert "No verified adapter for 'nope'" in err.getvalue()


def test_run_action_dispatches_status_apply_clean_flags(monkeypatch, tmp_path: Path):
    from meru import cli
    from meru.ui import Console

    captured: list[tuple[str, object]] = []

    def fake_status(args):
        captured.append(("status", args))
        return 0

    def fake_apply(args):
        captured.append(("apply", args))
        return 0

    def fake_clean(args):
        captured.append(("clean", args))
        return 0

    monkeypatch.setattr(cli, "cmd_status", fake_status)
    monkeypatch.setattr(cli, "cmd_apply", fake_apply)
    monkeypatch.setattr(cli, "cmd_clean", fake_clean)

    console = Console(stream=io.StringIO(), error_stream=io.StringIO(), force_color=False)
    session = Session(root=tmp_path, agent="auto")
    assert launcher.run_action(session, "status", console) == 0
    assert (
        launcher.run_action(
            session, "apply", console, "--yes --keep-worktree --run 20260101-120000-abcdef"
        )
        == 0
    )
    assert launcher.run_action(session, "clean", console, "--all --dry-run") == 0

    kinds = [kind for kind, _ in captured]
    assert kinds == ["status", "apply", "clean"]
    status_args = captured[0][1]
    assert status_args.root == str(tmp_path)
    assert status_args.json is False
    apply_args = captured[1][1]
    assert apply_args.yes is True
    assert apply_args.keep_worktree is True
    assert apply_args.run == "20260101-120000-abcdef"
    clean_args = captured[2][1]
    assert clean_args.all is True
    assert clean_args.dry_run is True
    assert clean_args.yes is False


def test_run_action_rejects_unknown_worktree_option(tmp_path: Path):
    from meru.core.exceptions import MeruError
    from meru.ui import Console

    console = Console(stream=io.StringIO(), error_stream=io.StringIO(), force_color=False)
    session = Session(root=tmp_path, agent="auto")
    with pytest.raises(MeruError, match="Unknown option"):
        launcher.run_action(session, "clean", console, "--bogus")
    with pytest.raises(MeruError, match="requires a run ID"):
        launcher.run_action(session, "apply", console, "--run")


def test_launcher_status_dispatch_and_error_redaction(monkeypatch, tmp_path: Path):
    from meru import cli
    from meru.core.exceptions import MeruError
    from meru.ui import Console

    secret = "sk-" + "Q7w8" * 10
    monkeypatch.setattr(launcher, "_default_verify_command", lambda session: "none")
    calls: list[str] = []

    def fake_status(args):
        calls.append("status")
        return 0

    monkeypatch.setattr(cli, "cmd_status", fake_status)
    out = io.StringIO()
    err = io.StringIO()
    console = Console(stream=out, error_stream=err, force_color=False)
    lines = iter(["/status", "/exit"])
    code = run_launcher(
        tmp_path, console, input_func=lambda _p="": next(lines), agents=[]
    )
    assert code == 0
    assert calls == ["status"]

    def broken_status(args):
        raise MeruError(f"boom {secret}")

    monkeypatch.setattr(cli, "cmd_status", broken_status)
    err.truncate(0)
    err.seek(0)
    lines = iter(["/status", "/exit"])
    code = run_launcher(
        tmp_path, console, input_func=lambda _p="": next(lines), agents=[]
    )
    assert code == 0
    text = err.getvalue()
    assert secret not in text
    assert "[REDACTED]" in text


def test_switch_agent_redacts_oserror_from_config_write(monkeypatch, tmp_path: Path):
    import meru.config as config_module
    from meru.ui import Console

    secret = "sk-" + "R4d5" * 10
    err = io.StringIO()
    console = Console(stream=io.StringIO(), error_stream=err, force_color=False)
    session = Session(root=tmp_path, agent="auto")

    def boom(root, agent_name, enabled):
        raise OSError(f"disk full at {secret}")

    monkeypatch.setattr(config_module, "set_agent_enabled", boom)
    assert switch_agent(session, "off opencode", console) is False
    assert session.agent == "auto"
    text = err.getvalue()
    assert secret not in text
    assert "[REDACTED]" in text


def test_run_launcher_catches_agent_oserror_and_redacts(monkeypatch, tmp_path: Path):
    from meru.ui import Console

    secret = "sk-" + "T6e7" * 10
    monkeypatch.setattr(launcher, "_default_verify_command", lambda session: "none")

    def boom(session, name, console):
        raise OSError(f"broken {secret}")

    monkeypatch.setattr(launcher, "switch_agent", boom)
    out = io.StringIO()
    err = io.StringIO()
    console = Console(stream=out, error_stream=err, force_color=False)
    lines = iter(["/agent opencode", "/exit"])
    code = run_launcher(
        tmp_path, console, input_func=lambda _p="": next(lines), agents=[]
    )
    assert code == 0
    text = err.getvalue()
    assert secret not in text
    assert "[REDACTED]" in text
