"""Headless tests for the optional Textual TUI and its stdlib fallbacks.

Every TUI test runs through Textual's ``async with app.run_test()`` pilot.  No
real terminal, network call, paid AI provider, or Discord bot is involved.
"""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from meru import cli
from meru.cli import main
from meru.config import MeruConfig
from meru.core.models import AgentCapabilities, AgentInfo, GitSnapshot, RunReport
from meru.core.redaction import SecretRedactor
from meru.workspace.git_utils import remove_worktree

from .conftest import FakeAdapter, FakeRegistry, make_git_repo

REPO_ROOT = Path(__file__).resolve().parents[2]
SECRET = "sk-" + "a1B2" * 10


def _tui():
    pytest.importorskip("textual")
    from meru.ui import tui

    return tui


def _textual_widgets():
    from textual.containers import Vertical
    from textual.screen import ModalScreen
    from textual.widgets import Button, Input, OptionList

    return ModalScreen, Vertical, Button, Input, OptionList


def _agent(name: str, usable: bool) -> AgentInfo:
    return AgentInfo(
        name=name,
        executable=name if usable else None,
        installed=usable,
        version="1.2.3" if usable else "",
        auth_status="configured" if usable else "not_configured",
        capabilities=AgentCapabilities(
            non_interactive=True,
            text_output=True,
            file_editing=True,
            working_directory=True,
            exit_codes=True,
        ),
        adapter_available=True,
    )


def _agents() -> list[AgentInfo]:
    return [_agent("opencode", True), _agent("copilot", False)]


class StubActions:
    """In-memory TuiActions stand-in; never touches orchestration or network."""

    def __init__(self, *, verify: str = "pytest -q") -> None:
        self.calls: list[Any] = []
        self.verify = verify
        self.doctor_output = "MERU DOCTOR\nfake doctor output line"
        self.plan_output = "PLAN: generated deterministically\nT1 implement the request"
        self.scan_output = "SCAN COMPLETE\nfake scan output"
        self.report_output = "REPORT\nfake latest report"
        self.diff_output = "DIFF\nfake latest diff"
        self.status_output = "MERU STATUS\nfake status output"
        self.apply_output = "APPLY\nfake apply output"
        self.clean_output = "CLEAN\nfake clean output"
        self.disabled: set[str] = set()

    def detect_agents(self) -> list[AgentInfo]:
        self.calls.append("detect_agents")
        return _agents()

    def git(self) -> GitSnapshot:
        return GitSnapshot(is_repo=True, branch="main", commit="abc123", dirty=False)

    def default_verify_command(self) -> str:
        return self.verify

    def agent_statuses(self, agents: list[AgentInfo]) -> dict[str, str]:
        from meru.adapters.pool import fallback_statuses

        statuses = fallback_statuses(agents)
        for name in list(statuses):
            if name.lower() in self.disabled:
                statuses[name] = "DISABLED"
        return statuses

    def doctor_text(self) -> str:
        self.calls.append("doctor")
        return self.doctor_output

    def status_text(self) -> str:
        self.calls.append("status")
        return self.status_output

    def scan_text(self) -> str:
        self.calls.append("scan")
        return self.scan_output

    def plan_text(self, request: str) -> str:
        self.calls.append(("plan", request))
        return f"{self.plan_output}\nrequest={request}"

    def report_text(self) -> str:
        self.calls.append("report")
        return self.report_output

    def diff_text(self) -> str:
        self.calls.append("diff")
        return self.diff_output

    def apply_text(self, *, run_id: Any = None, keep_worktree: bool = False) -> str:
        self.calls.append(("apply", run_id, keep_worktree))
        return self.apply_output

    def clean_text(
        self,
        *,
        run_id: Any = None,
        all_worktrees: bool = False,
        dry_run: bool = False,
    ) -> str:
        self.calls.append(("clean", run_id, all_worktrees, dry_run))
        return self.clean_output

    def set_agent_enabled(self, agent_name: str, enabled: bool) -> list[str]:
        name = agent_name.strip().lower()
        self.calls.append(("agent_toggle", name, enabled))
        if enabled:
            self.disabled.discard(name)
        else:
            self.disabled.add(name)
        return sorted(self.disabled)

    def run_build(self, request: str, **kwargs: Any) -> RunReport:  # pragma: no cover
        raise AssertionError("build must never be executed by the plain stub")


async def _wait_until(pilot, predicate, timeout: float = 5.0) -> None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while loop.time() < deadline:
        if predicate():
            return
        await pilot.pause(0.02)
    assert predicate(), "condition was not met before timeout"


async def _type_text(pilot, text: str) -> None:
    keys = ["space" if char == " " else char for char in text]
    await pilot.press(*keys)
    await pilot.pause()


# ---------------------------------------------------------------------------
# Pure helpers
# ---------------------------------------------------------------------------


def test_short_verify_command_strips_venv_python_full_paths():
    tui = _tui()
    assert (
        tui.short_verify_command(
            [r"C:\repo\.venv\Scripts\python.exe", "-m", "pytest", "-q"]
        )
        == "pytest -q"
    )
    assert (
        tui.short_verify_command(["/repo/.venv/bin/python3.11", "-m", "pytest"])
        == "pytest"
    )
    assert tui.short_verify_command([r"C:\tools\ruff.exe", "check", "."]) == "ruff check ."
    assert tui.short_verify_command([r"C:\venv\python.exe", "-c", "pass"]) == "python -c ..."
    assert tui.short_verify_command([]) == "none detected"


def test_filter_slash_commands_matches_prefixes_only():
    tui = _tui()
    names = [name for name, _description in tui.SLASH_COMMANDS]
    assert names == [
        "agent",
        "mode",
        "status",
        "doctor",
        "scan",
        "report",
        "diff",
        "apply",
        "clean",
        "clear",
        "help",
        "exit",
    ]
    assert [name for name, _ in tui.filter_slash_commands("/")] == names
    assert [name for name, _ in tui.filter_slash_commands("/mo")] == ["mode"]
    assert [name for name, _ in tui.filter_slash_commands("/AG")] == ["agent"]
    assert tui.filter_slash_commands("/mode build") == []
    assert tui.filter_slash_commands("plain text") == []
    assert tui.filter_slash_commands("/zzz") == []


def test_hero_and_dock_text_helpers():
    tui = _tui()
    logo = tui.hero_logo()
    assert len(str(logo).splitlines()) == 5
    assert "\u2588" in str(logo)
    styles = {str(span.style) for span in logo.spans} if logo.spans else set()
    assert any("38bdf8" in style for style in styles)

    hero = str(tui.hero_status_text("demo-repo", "main", _agents()))
    assert "opencode READY" in hero
    assert "copilot MISSING" in hero
    assert "demo-repo" in hero and "main" in hero

    dock = str(tui.dock_status_text("build", "opencode", "pytest -q"))
    assert "BUILD" in dock and "opencode" in dock and "verify: pytest -q" in dock


def test_report_summary_redacts_secrets():
    tui = _tui()
    report = RunReport(
        run_id="20260101-000000-abcdef",
        request="demo",
        status="failed",
        started_at="now",
        finished_at="now",
        duration_seconds=1.0,
        repo_root=".",
        workspace_root=".",
        state_dir=".meru",
        warnings=[f"warning mentions {SECRET}"],
        errors=[f"error leaked {SECRET}"],
        manual_work=[f"rotate {SECRET}"],
    )
    summary = tui.format_report_summary(report)
    assert SECRET not in summary
    assert "[REDACTED]" in summary
    assert "RESULT: FAILED" in summary


# ---------------------------------------------------------------------------
# 1. Slash popup is live: "/" opens it and further typing filters it
# ---------------------------------------------------------------------------


def test_slash_popup_opens_and_filters_in_real_time(tmp_path: Path):
    tui = _tui()
    _modal, Vertical, _Button, Input, OptionList = _textual_widgets()

    async def scenario() -> None:
        actions = StubActions()
        app = tui.MeruTui(tmp_path, actions=actions)
        async with app.run_test(size=(120, 40)) as pilot:
            await _wait_until(pilot, lambda: app.detected_ready)
            prompt = app.query_one("#prompt", Input)
            prompt.focus()

            await pilot.press("/")
            await pilot.pause()
            popup = app.query_one("#slash-popup", Vertical)
            options = app.query_one("#slash-options", OptionList)
            assert popup.display is True
            assert app._slash_visible is True
            assert options.option_count == 12
            assert [name for name, _ in app._slash_matches] == [
                "agent",
                "mode",
                "status",
                "doctor",
                "scan",
                "report",
                "diff",
                "apply",
                "clean",
                "clear",
                "help",
                "exit",
            ]
            labels = [
                str(options.get_option_at_index(index).prompt) for index in range(12)
            ]
            assert "/agent" in labels[0] and "Switch active coding agent" in labels[0]
            assert "/diff" in labels[6] and "redacted diff" in labels[6]
            assert "/apply" in labels[7] and "/clean" in labels[8]
            assert "/exit" in labels[11] and "Exit Meru" in labels[11]

            await pilot.press("down")
            await pilot.pause()
            assert options.highlighted == 1
            assert app._highlighted_slash_name() == "mode"
            await pilot.press("up")
            await pilot.pause()
            assert options.highlighted == 0

            await pilot.press("m", "o")
            await pilot.pause()
            assert options.option_count == 1
            assert [name for name, _ in app._slash_matches] == ["mode"]
            assert "Switch execution mode" in str(options.get_option_at_index(0).prompt)

            # Tab fills the highlighted command and closes the popup.
            await pilot.press("tab")
            await pilot.pause()
            assert prompt.value == "/mode"
            assert app._slash_visible is False
            assert popup.display is False

            prompt.value = ""
            await pilot.pause()
            await pilot.press("/")
            await pilot.pause()
            assert popup.display is True
            await pilot.press("escape")
            await pilot.pause()
            assert app._slash_visible is False
            assert popup.display is False

    asyncio.run(scenario())


# ---------------------------------------------------------------------------
# 2. /mode picker modal: arrow + Enter changes plan -> build
# ---------------------------------------------------------------------------


def test_mode_picker_modal_changes_plan_to_build(tmp_path: Path):
    tui = _tui()
    ModalScreen, _Vertical, _Button, _Input, OptionList = _textual_widgets()

    async def scenario() -> None:
        actions = StubActions()
        app = tui.MeruTui(tmp_path, actions=actions)
        async with app.run_test(size=(120, 40)) as pilot:
            await _wait_until(pilot, lambda: app.detected_ready)
            assert app.mode == "plan"
            assert app.dock_status_line() == "plan · auto · verify: pytest -q"
            dock_text = str(app.query_one("#dock-status").render())
            assert "PLAN" in dock_text and "verify: pytest -q" in dock_text

            await pilot.press("/", "m", "o", "d", "e", "enter")
            await _wait_until(pilot, lambda: isinstance(app.screen, ModalScreen))
            assert type(app.screen).__name__ == "ModePickerScreen"
            options = app.screen.query_one("#picker-options", OptionList)
            assert options.highlighted == 0
            assert "Safe deterministic planning" in str(
                options.get_option_at_index(0).prompt
            )
            assert "isolated git worktree + approval" in str(
                options.get_option_at_index(1).prompt
            ).lower()

            await pilot.press("down")
            await pilot.pause()
            assert options.highlighted == 1
            await pilot.press("enter")
            await _wait_until(pilot, lambda: app.mode == "build")
            assert not isinstance(app.screen, ModalScreen)
            assert app.dock_status_line() == "build · auto · verify: pytest -q"
            assert "build" in str(app.query_one("#sidebar-mode").render())

    asyncio.run(scenario())


# ---------------------------------------------------------------------------
# 3. /agent picker modal shows READY/MISSING and changes active agent
# ---------------------------------------------------------------------------


def test_agent_picker_modal_changes_active_agent(tmp_path: Path):
    tui = _tui()
    ModalScreen, _Vertical, _Button, Input, OptionList = _textual_widgets()

    async def scenario() -> None:
        actions = StubActions()
        app = tui.MeruTui(tmp_path, actions=actions)
        async with app.run_test(size=(120, 40)) as pilot:
            await _wait_until(pilot, lambda: app.detected_ready)
            assert app.agent == "auto"

            await pilot.press("/", "a", "g", "e", "n", "t", "enter")
            await _wait_until(pilot, lambda: isinstance(app.screen, ModalScreen))
            assert type(app.screen).__name__ == "AgentPickerScreen"
            options = app.screen.query_one("#picker-options", OptionList)
            assert options.highlighted == 0
            auto_label = str(options.get_option_at_index(0).prompt)
            opencode_label = str(options.get_option_at_index(1).prompt)
            copilot_label = str(options.get_option_at_index(2).prompt)
            assert "auto" in auto_label
            assert "opencode" in opencode_label and "READY" in opencode_label
            assert "copilot" in copilot_label and "MISSING" in copilot_label

            await pilot.press("down")
            await pilot.pause()
            await pilot.press("enter")
            await _wait_until(pilot, lambda: app.agent == "opencode")
            assert not isinstance(app.screen, ModalScreen)
            assert app.dock_status_line() == "plan · opencode · verify: pytest -q"
            assert "opencode" in str(app.query_one("#sidebar-agent").render())

            # Direct argument form stays supported without a modal.
            prompt = app.query_one("#prompt", Input)
            prompt.focus()
            await pilot.press(
                "/", "a", "g", "e", "n", "t", "space", "c", "o", "p", "i", "l", "o", "t", "enter"
            )
            await _wait_until(pilot, lambda: app.agent == "copilot")
            assert not isinstance(app.screen, ModalScreen)
            assert app.dock_status_line() == "plan · copilot · verify: pytest -q"

    asyncio.run(scenario())


# ---------------------------------------------------------------------------
# 4. /doctor and plan tasks switch to Session View and render output
# ---------------------------------------------------------------------------


def test_doctor_runs_in_background_and_switches_to_session_view(tmp_path: Path):
    tui = _tui()
    _modal, _Vertical, _Button, _Input, _OptionList = _textual_widgets()

    async def scenario() -> None:
        actions = StubActions()
        app = tui.MeruTui(tmp_path, actions=actions)
        async with app.run_test(size=(120, 40)) as pilot:
            await _wait_until(pilot, lambda: app.detected_ready)
            assert app.view == "hero"
            assert app.query_one("#hero").display is True
            assert app.query_one("#session").display is False

            await pilot.press("/", "d", "o", "c", "t", "o", "r", "enter")
            await _wait_until(
                pilot,
                lambda: not app.worker_active and "fake doctor output line" in "\n".join(app.log_entries),
            )
            assert actions.calls.count("doctor") == 1
            assert app.view == "session"
            assert app.query_one("#hero").display is False
            assert app.query_one("#session").display is True
            joined = "\n".join(app.log_entries)
            assert "MERU DOCTOR" in joined
            assert "Doctor complete." in joined
            assert "IDLE" in str(app.query_one("#sidebar-worker").render())

            # Worker status transitions IDLE -> ACTIVE [MM:SS] -> IDLE.
            demo_id = app._new_job_id()
            app._begin_job(demo_id, "demo")
            active = str(app.query_one("#sidebar-worker").render())
            assert "ACTIVE [" in active
            assert "]:" in active or ":0" in active or ":1" in active
            app._end_job(demo_id)
            assert "IDLE" in str(app.query_one("#sidebar-worker").render())

    asyncio.run(scenario())


def test_diff_slash_command_renders_redacted_diff_in_session(tmp_path: Path):
    tui = _tui()
    _modal, _Vertical, _Button, Input, OptionList = _textual_widgets()

    async def scenario() -> None:
        actions = StubActions()
        actions.diff_output = f"DIFF\nleaked {SECRET}\n+ added line"
        app = tui.MeruTui(tmp_path, actions=actions)
        async with app.run_test(size=(120, 40)) as pilot:
            await _wait_until(pilot, lambda: app.detected_ready)
            prompt = app.query_one("#prompt", Input)
            prompt.focus()
            await _type_text(pilot, "/diff")
            await pilot.pause()
            options = app.query_one("#slash-options", OptionList)
            assert options.option_count == 1
            assert [name for name, _ in app._slash_matches] == ["diff"]
            assert "/diff" in str(options.get_option_at_index(0).prompt)
            await pilot.press("enter")
            await _wait_until(
                pilot,
                lambda: actions.calls.count("diff") == 1
                and not app.worker_active
                and "Diff complete." in "\n".join(app.log_entries),
            )
            assert app.view == "session"
            joined = "\n".join(app.log_entries)
            assert "DIFF" in joined and "+ added line" in joined
            assert SECRET not in joined
            assert "[REDACTED]" in joined

    asyncio.run(scenario())


def test_plan_task_switches_to_session_view_and_renders_plan(tmp_path: Path):
    tui = _tui()
    _modal, _Vertical, _Button, Input, _OptionList = _textual_widgets()

    async def scenario() -> None:
        actions = StubActions()
        app = tui.MeruTui(tmp_path, actions=actions)
        async with app.run_test(size=(120, 40)) as pilot:
            await _wait_until(pilot, lambda: app.detected_ready)
            prompt = app.query_one("#prompt", Input)
            prompt.focus()
            await _type_text(pilot, "add tests")
            await pilot.press("enter")
            await _wait_until(
                pilot,
                lambda: ("plan", "add tests") in actions.calls
                and not app.worker_active
                and "PLAN: generated deterministically" in "\n".join(app.log_entries),
            )
            assert app.mode == "plan"
            assert app.view == "session"
            assert app.query_one("#hero").display is False
            assert app.query_one("#session").display is True
            joined = "\n".join(app.log_entries)
            assert "request=add tests" in joined
            assert "Plan complete." in joined

    asyncio.run(scenario())


# ---------------------------------------------------------------------------
# 5. Build Approval Modal: Cancel denies, Approve & Build executes
# ---------------------------------------------------------------------------


def _build_actions(tui, repo: Path, *, use_worktree: bool):
    adapter = FakeAdapter(
        lambda work: (work / "changed.txt").write_text("done\n", encoding="utf-8")
    )
    registry = FakeRegistry(adapter)
    config = MeruConfig(
        state_dir=".meru",
        use_worktree=use_worktree,
        verification_commands=[[sys.executable, "-c", "pass"]],
        agent_timeout_seconds=20,
        verification_timeout_seconds=20,
        max_retries=0,
    )

    class BuildActions(tui.TuiActions):
        def detect_agents(self) -> list[AgentInfo]:
            return [_agent("fake", True)]

        def git(self) -> GitSnapshot:
            return GitSnapshot(is_repo=True, branch="master", dirty=False)

        def default_verify_command(self) -> str:
            return "pytest -q"

    actions = BuildActions(repo, config=config, registry=registry)
    return actions, adapter


async def _open_build_approval(app, pilot, modal_cls):
    await _wait_until(pilot, lambda: app.detected_ready)
    app._prompt.focus()
    app._prompt.value = "/mode build"
    await pilot.press("enter")
    await pilot.pause()
    assert app.mode == "build"
    app._prompt.value = "create changed.txt"
    await pilot.press("enter")
    await _wait_until(
        pilot,
        lambda: isinstance(app.screen, modal_cls),
    )
    await pilot.pause(0.05)
    return app.screen


def test_build_approval_cancel_never_runs_executor(tmp_path: Path):
    tui = _tui()
    ModalScreen, _Vertical, Button, _Input, _OptionList = _textual_widgets()

    async def scenario() -> None:
        repo = make_git_repo(tmp_path / "cancelrepo")
        actions, adapter = _build_actions(tui, repo, use_worktree=False)
        app = tui.MeruTui(repo, actions=actions)
        async with app.run_test(size=(120, 40)) as pilot:
            screen = await _open_build_approval(app, pilot, ModalScreen)
            assert type(screen).__name__ == "BuildApprovalScreen"
            cancel = screen.query_one("#cancel", Button)
            approve = screen.query_one("#approve", Button)
            await _wait_until(pilot, lambda: app.focused is cancel)
            assert cancel.has_focus is True
            assert str(approve.label) == "Approve & Build"

            assert "fake" in str(screen.query_one("#approval-agent").render())
            assert "in-place" in str(screen.query_one("#approval-workspace").render())
            assert "T1" in str(screen.query_one("#approval-tasks").render())
            verify_text = str(screen.query_one("#approval-verify").render())
            assert "Verification" in verify_text and "python" in verify_text

            await pilot.click("#cancel")
            await _wait_until(
                pilot,
                lambda: app.last_report is not None and not app.worker_active,
            )
            report = app.last_report
            assert report.status == "aborted"
            assert adapter.calls == []
            assert not (repo / "changed.txt").exists()
            assert "RESULT: ABORTED" in "\n".join(app.log_entries)

    asyncio.run(scenario())


def test_build_approval_approve_runs_isolated_worktree_build(tmp_path: Path):
    tui = _tui()
    ModalScreen, _Vertical, Button, _Input, _OptionList = _textual_widgets()

    async def scenario() -> None:
        repo = make_git_repo(tmp_path / "approverepo")
        actions, adapter = _build_actions(tui, repo, use_worktree=True)
        app = tui.MeruTui(repo, actions=actions)
        report = None
        try:
            async with app.run_test(size=(120, 40)) as pilot:
                screen = await _open_build_approval(app, pilot, ModalScreen)
                assert type(screen).__name__ == "BuildApprovalScreen"
                await pilot.pause(0.05)
                workspace = str(
                    screen.query_one("#approval-workspace").render()
                )
                assert "worktree" in workspace

                await pilot.click("#approve")
                await _wait_until(
                    pilot,
                    lambda: app.last_report is not None and not app.worker_active,
                    timeout=10.0,
                )
                report = app.last_report
                assert report.status == "success"
                assert len(adapter.calls) == 1
                assert report.worktree is not None
                assert report.worktree.get("created") is True
                assert Path(report.worktree["path"]).joinpath("changed.txt").is_file()
                assert not (repo / "changed.txt").exists()
                joined = "\n".join(app.log_entries)
                assert "RESULT: SUCCESS (verified)" in joined
                assert "WORKTREE:" in joined
                assert "IDLE" in str(app.query_one("#sidebar-worker").render())
        finally:
            if report and report.worktree and report.worktree.get("created"):
                remove_worktree(repo, Path(report.worktree["path"]))

    asyncio.run(scenario())


# ---------------------------------------------------------------------------
# Additional UI contracts: hero/sidebar/footer, palette, redaction, narrow mode
# ---------------------------------------------------------------------------


def test_hero_sidebar_footer_and_command_palette(tmp_path: Path):
    tui = _tui()
    ModalScreen, _Vertical, _Button, _Input, OptionList = _textual_widgets()

    async def scenario() -> None:
        actions = StubActions()
        app = tui.MeruTui(tmp_path, actions=actions)
        async with app.run_test(size=(120, 40)) as pilot:
            await _wait_until(pilot, lambda: app.detected_ready)
            assert "\u2588" in str(app.query_one("#hero-logo").render())
            assert "v0.2.0" in str(app.query_one("#hero-subtitle").render())
            hero_status = str(app.query_one("#hero-status").render())
            assert "opencode READY" in hero_status
            assert "copilot MISSING" in hero_status
            assert tmp_path.name in hero_status

            sidebar = app.query_one("#sidebar")
            assert sidebar.display is True
            sidebar_text = "\n".join(
                str(app.query_one(f"#sidebar-{name}").render())
                for name in ("repo", "mode", "agent", "verify", "worker")
            )
            assert "REPO & BRANCH" in sidebar_text
            assert "MODE" in sidebar_text and "plan" in sidebar_text
            assert "ACTIVE AGENT" in sidebar_text and "auto" in sidebar_text
            assert "VERIFY" in sidebar_text and "pytest -q" in sidebar_text
            assert "WORKER STATUS" in sidebar_text and "IDLE" in sidebar_text

            assert str(app.query_one("#footer-left").render()) == f"{tmp_path.name}:main"
            assert (
                str(app.query_one("#footer-right").render())
                == "Ctrl+P commands \u00b7 /help \u00b7 Ctrl+Q exit"
            )

            await pilot.press("ctrl+p")
            await _wait_until(pilot, lambda: isinstance(app.screen, ModalScreen))
            assert type(app.screen).__name__ == "CommandPaletteScreen"
            palette = app.screen.query_one("#palette-options", OptionList)
            assert palette.option_count == 12
            await pilot.press("escape")
            await _wait_until(pilot, lambda: not isinstance(app.screen, ModalScreen))

    asyncio.run(scenario())


def test_sidebar_hidden_on_narrow_terminal(tmp_path: Path):
    tui = _tui()

    async def scenario() -> None:
        actions = StubActions()
        app = tui.MeruTui(tmp_path, actions=actions)
        async with app.run_test(size=(90, 30)) as pilot:
            await _wait_until(pilot, lambda: app.detected_ready)
            assert app.size.width == 90
            assert app.query_one("#sidebar").display is False

    asyncio.run(scenario())


def test_tui_log_redacts_secrets_and_warns_on_rate_limit(tmp_path: Path):
    tui = _tui()

    async def scenario() -> None:
        actions = StubActions()
        app = tui.MeruTui(tmp_path, actions=actions)
        async with app.run_test(size=(120, 40)) as pilot:
            await _wait_until(pilot, lambda: app.detected_ready)
            app._ensure_session()
            app._handle_agent_output(
                "stderr", f"HTTP 429 Too Many Requests token={SECRET}"
            )
            app._append_log(f"leaked {SECRET}")
            joined = "\n".join(app.log_entries)
            assert SECRET not in joined
            assert "[REDACTED]" in joined
            assert "rate-limit warning (429)" in joined

    asyncio.run(scenario())


# ---------------------------------------------------------------------------
# 6. Fallback: missing Textual, --no-tui, non-TTY and --json
# ---------------------------------------------------------------------------


def test_main_non_tty_and_json_print_help_without_launching(capsys):
    assert main([]) == 0
    out = capsys.readouterr().out
    assert "usage: meru" in out and "doctor" in out and "build" in out

    assert main(["--json"]) == 0
    out = capsys.readouterr().out
    assert "usage: meru" in out and "doctor" in out

    assert main(["--no-tui"]) == 0
    out = capsys.readouterr().out
    assert "usage: meru" in out and "doctor" in out


def test_missing_textual_falls_back_cleanly_to_stdlib_launcher(monkeypatch, tmp_path, capsys):
    called: dict[str, Any] = {}

    def fake_should_launch(args, *a, **k):
        return True

    def fake_run_launcher(root, console):
        called["root"] = Path(root)
        return 0

    # Simulate an environment without the optional Textual TUI module.
    monkeypatch.setitem(sys.modules, "meru.ui.tui", None)
    monkeypatch.setattr("meru.ui.launcher.should_launch", fake_should_launch)
    monkeypatch.setattr("meru.ui.launcher.run_launcher", fake_run_launcher)

    code = main(["--root", str(tmp_path)])
    assert code == 0
    assert called["root"] == tmp_path.resolve()
    captured = capsys.readouterr()
    assert "Traceback" not in captured.out
    assert "Traceback" not in captured.err


def test_no_tui_flag_skips_textual_import_and_uses_launcher(monkeypatch, tmp_path):
    called: dict[str, Any] = {}

    def fake_should_launch(args, *a, **k):
        return True

    def fake_run_launcher(root, console):
        called["root"] = Path(root)
        return 0

    def forbidden_import():
        raise AssertionError("TUI must not be imported when --no-tui is set")

    monkeypatch.setattr("meru.ui.launcher.should_launch", fake_should_launch)
    monkeypatch.setattr("meru.ui.launcher.run_launcher", fake_run_launcher)
    monkeypatch.setattr(cli, "_import_tui", forbidden_import)

    assert main(["--no-tui", "--root", str(tmp_path)]) == 0
    assert called["root"] == tmp_path.resolve()


def test_tui_import_error_from_import_helper_falls_back(monkeypatch, tmp_path):
    called: dict[str, Any] = {}

    def fake_should_launch(args, *a, **k):
        return True

    def fake_run_launcher(root, console):
        called["root"] = Path(root)
        return 0

    def broken_import():
        raise ImportError("textual is not installed")

    monkeypatch.setattr("meru.ui.launcher.should_launch", fake_should_launch)
    monkeypatch.setattr("meru.ui.launcher.run_launcher", fake_run_launcher)
    monkeypatch.setattr(cli, "_import_tui", broken_import)

    assert main(["--root", str(tmp_path)]) == 0
    assert called["root"] == tmp_path.resolve()


# ---------------------------------------------------------------------------
# 7. Core subcommands stay 100% stdlib / Textual-free
# ---------------------------------------------------------------------------


def test_core_doctor_and_plan_never_import_textual(tmp_path: Path):
    (tmp_path / "README.md").write_text("# Demo\n", encoding="utf-8")
    script = r"""
import contextlib
import io
import json
import sys
from meru.cli import main


def snapshot():
    return {
        "textual": "textual" in sys.modules,
        "meru.ui.tui": "meru.ui.tui" in sys.modules,
    }


before = snapshot()
with contextlib.redirect_stdout(io.StringIO()):
    doctor_code = main(["--root", sys.argv[1], "doctor", "--json"])
after_doctor = snapshot()
with contextlib.redirect_stdout(io.StringIO()):
    plan_code = main(["--root", sys.argv[1], "plan", "add tests", "--json"])
after_plan = snapshot()
print(json.dumps({
    "before": before,
    "doctor_code": doctor_code,
    "after_doctor": after_doctor,
    "plan_code": plan_code,
    "after_plan": after_plan,
}))
"""
    result = subprocess.run(
        [sys.executable, "-c", script, str(tmp_path)],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout.strip().splitlines()[-1])
    assert payload["doctor_code"] == 0
    assert payload["plan_code"] == 0
    for key in ("before", "after_doctor", "after_plan"):
        assert payload[key] == {"textual": False, "meru.ui.tui": False}, key


# ---------------------------------------------------------------------------
# 8. Micro-fix regressions: path portability, markup safety, stale jobs,
#    and clean shutdown while the build approval modal is open
# ---------------------------------------------------------------------------


def test_short_verify_command_handles_windows_and_posix_paths():
    tui = _tui()
    assert (
        tui.short_verify_command(
            [r"C:\repo\.venv\Scripts\python.exe", "-m", "pytest", "-q"]
        )
        == "pytest -q"
    )
    assert (
        tui.short_verify_command(
            ["C:/repo/.venv/Scripts/python.exe", "-m", "pytest", "-q"]
        )
        == "pytest -q"
    )
    assert (
        tui.short_verify_command(["/repo/.venv/bin/python3", "-m", "pytest", "-q"])
        == "pytest -q"
    )
    assert tui.short_verify_command(["/usr/bin/python3.11", "-m", "pytest"]) == "pytest"
    assert tui.short_verify_command(["/usr/local/bin/ruff", "check", "."]) == "ruff check ."
    assert tui.short_verify_command([r"C:\tools\ruff.exe", "check", "."]) == "ruff check ."


def test_repo_name_with_brackets_renders_literally(tmp_path: Path):
    tui = _tui()

    async def scenario() -> None:
        repo = tmp_path / "repo[copy]"
        repo.mkdir()
        app = tui.MeruTui(repo, actions=StubActions())
        async with app.run_test(size=(120, 40)) as pilot:
            await _wait_until(pilot, lambda: app.detected_ready)
            assert str(app.query_one("#footer-left").render()) == "repo[copy]:main"
            assert "repo[copy]" in str(app.query_one("#sidebar-repo").render())
            assert "repo[copy]" in str(app.query_one("#hero-status").render())

    asyncio.run(scenario())


def test_stale_worker_callback_does_not_reset_active_job(tmp_path: Path):
    tui = _tui()

    async def scenario() -> None:
        app = tui.MeruTui(tmp_path, actions=StubActions())
        async with app.run_test(size=(120, 40)) as pilot:
            await _wait_until(pilot, lambda: app.detected_ready)
            app._ensure_session()
            first_id = app._new_job_id()
            second_id = app._new_job_id()
            assert second_id > first_id
            app._begin_job(first_id, "first job")
            app._begin_job(second_id, "second job")
            assert app.worker_active is True

            # The replaced worker finishes late and reports its old job token.
            app._end_job(first_id)
            await pilot.pause()
            assert app.worker_active is True
            assert app._worker_label == "second job"
            assert app._active_job_id == second_id
            assert "ACTIVE" in str(app.query_one("#sidebar-worker").render())

            app._end_job(second_id)
            await pilot.pause()
            assert app.worker_active is False
            assert app._active_job_id is None
            assert "IDLE" in str(app.query_one("#sidebar-worker").render())

    asyncio.run(scenario())


def test_quit_while_build_approval_open_denies_cleanly(tmp_path: Path):
    tui = _tui()
    ModalScreen, _Vertical, _Button, _Input, _OptionList = _textual_widgets()

    async def scenario() -> None:
        repo = make_git_repo(tmp_path / "quitrepo")
        actions, adapter = _build_actions(tui, repo, use_worktree=False)
        captured: dict[str, Any] = {}
        original_run_build = actions.run_build

        def tracked_run_build(request: str, **kwargs: Any):
            approve = kwargs["approve"]

            def tracked_approve(approval):
                decision = approve(approval)
                captured["approved"] = decision
                return decision

            kwargs["approve"] = tracked_approve
            return original_run_build(request, **kwargs)

        actions.run_build = tracked_run_build  # type: ignore[method-assign]
        app = tui.MeruTui(repo, actions=actions)
        async with app.run_test(size=(120, 40)) as pilot:
            screen = await _open_build_approval(app, pilot, ModalScreen)
            assert type(screen).__name__ == "BuildApprovalScreen"
            await pilot.press("ctrl+q")

        loop = asyncio.get_running_loop()
        deadline = loop.time() + 5.0
        while "approved" not in captured and loop.time() < deadline:
            await asyncio.sleep(0.02)
        assert captured.get("approved") is False
        assert adapter.calls == []
        assert not (repo / "changed.txt").exists()

    asyncio.run(asyncio.wait_for(scenario(), timeout=20.0))


# ---------------------------------------------------------------------------
# 9. Audit regression: stale job tokens and worker callback gating
# ---------------------------------------------------------------------------


def test_begin_job_ignores_stale_job_id(tmp_path: Path):
    tui = _tui()

    async def scenario() -> None:
        app = tui.MeruTui(tmp_path, actions=StubActions())
        async with app.run_test(size=(120, 40)) as pilot:
            await _wait_until(pilot, lambda: app.detected_ready)
            app._ensure_session()
            newer = app._new_job_id()
            older = newer - 1
            app._begin_job(newer, "newer job")
            assert app._active_job_id == newer
            assert app._worker_label == "newer job"

            # A late callback from an older job must not replace active state.
            app._begin_job(older, "older job")
            assert app._active_job_id == newer
            assert app.worker_active is True
            assert app._worker_label == "newer job"
            app._end_job(older)
            assert app._active_job_id == newer
            assert app.worker_active is True

            app._end_job(newer)
            assert app._active_job_id is None
            assert app.worker_active is False

            # After the newer job finished, a late callback from the older
            # worker must still be rejected by the high-water mark.
            app._begin_job(older, "late older job")
            assert app._active_job_id is None
            assert app.worker_active is False
            assert app._last_job_id == newer

    asyncio.run(scenario())


def test_build_worker_callbacks_ignored_when_stale_or_cancelled(
    tmp_path: Path, monkeypatch
):
    tui = _tui()
    from meru.core.events import KIND_WARNING, STAGE_EXECUTE, ProgressEvent

    class CapturingBuildActions(StubActions):
        def __init__(self) -> None:
            super().__init__()
            self.app: Any = None
            self.captured: dict[str, Any] = {}
            self.active_log = ""
            self.stale_added = 0
            self.report = RunReport(
                run_id="20260101-000000-abcdef",
                request="req",
                status="success",
                started_at="now",
                finished_at="now",
                duration_seconds=1.0,
                repo_root=str(tmp_path),
                workspace_root=str(tmp_path),
                state_dir=".meru",
            )

        def run_build(self, request: str, **kwargs: Any) -> RunReport:
            self.captured.update(kwargs)
            on_event = kwargs["on_event"]
            on_output = kwargs["on_output"]
            on_event(
                ProgressEvent(
                    stage=STAGE_EXECUTE,
                    kind=KIND_WARNING,
                    message="active warning",
                )
            )
            on_output("stderr", f"active output {SECRET}")
            self.active_log = "\n".join(self.app.log_entries)
            newer = self.app._new_job_id()
            self.app._begin_job(newer, "newer job")
            before = len(self.app.log_entries)
            on_event(
                ProgressEvent(
                    stage=STAGE_EXECUTE,
                    kind=KIND_WARNING,
                    message="stale warning",
                )
            )
            on_output("stderr", "stale output")
            self.stale_added = len(self.app.log_entries) - before
            return self.report

    async def scenario() -> None:
        actions = CapturingBuildActions()
        app = tui.MeruTui(tmp_path, actions=actions)
        actions.app = app
        async with app.run_test(size=(120, 40)) as pilot:
            await _wait_until(pilot, lambda: app.detected_ready)
            app._ensure_session()
            job_id = app._new_job_id()
            app._begin_job(job_id, "build: req")
            raw_run_build = tui.MeruTui.__dict__["_run_build_job"].__wrapped__
            raw_run_build(app, job_id, "req")
            await pilot.pause()

            assert "active warning" in actions.active_log
            assert "active output" in actions.active_log
            assert SECRET not in actions.active_log
            assert "[REDACTED]" in actions.active_log
            assert actions.stale_added == 0
            assert "stale warning" not in "\n".join(app.log_entries)
            # Completion of the replaced worker does not clear the newer job.
            assert app.worker_active is True
            assert app._worker_label == "newer job"

            # Cancelled workers must also not forward events/output even when
            # the job token still matches.
            app._active_job_id = job_id
            before = len(app.log_entries)
            monkeypatch.setattr(
                tui.MeruTui,
                "_worker_is_cancelled",
                staticmethod(lambda: True),
            )
            actions.captured["on_event"](
                ProgressEvent(
                    stage=STAGE_EXECUTE,
                    kind=KIND_WARNING,
                    message="cancelled warning",
                )
            )
            actions.captured["on_output"]("stderr", "cancelled output")
            assert len(app.log_entries) == before

    asyncio.run(scenario())

# ---------------------------------------------------------------------------
# 10. One-shot v0.2: /status, confirmed /apply + /clean, /agent on|off
# ---------------------------------------------------------------------------


def test_tui_status_text_displays_version_and_handles_legacy_payloads(
    tmp_path: Path, monkeypatch
):
    tui = _tui()
    payload = {
        "meru_version": "0.2.0",
        "agents": [
            {
                "name": "opencode",
                "status": "READY",
                "version": "1.2.3",
                "auth_label": "configured",
            }
        ],
        "policy": {"loaded": False, "path": str(tmp_path / ".meru" / "policy.toml")},
        "runs": [],
    }
    monkeypatch.setattr(
        "meru.cli.build_status_payload", lambda root: dict(payload)
    )
    text = tui.TuiActions(tmp_path).status_text()
    assert "Meru version: 0.2.0" in text
    assert "opencode" in text and "READY" in text

    legacy = cli._render_status_text({}, SecretRedactor())
    assert "MERU STATUS" in legacy
    assert "Meru version:" not in legacy
    incomplete = cli._render_status_text(
        {"agents": [], "meru_version": ""}, SecretRedactor()
    )
    assert "Meru version:" not in incomplete


def test_status_slash_runs_in_background_and_redacts(tmp_path: Path):
    tui = _tui()
    _modal, _Vertical, _Button, Input, _OptionList = _textual_widgets()

    async def scenario() -> None:
        actions = StubActions()
        actions.status_output = f"MERU STATUS\nleaked {SECRET}\ncmdc DISABLED"
        app = tui.MeruTui(tmp_path, actions=actions)
        async with app.run_test(size=(120, 40)) as pilot:
            await _wait_until(pilot, lambda: app.detected_ready)
            prompt = app.query_one("#prompt", Input)
            prompt.focus()
            await _type_text(pilot, "/status")
            await pilot.press("enter")
            await _wait_until(
                pilot,
                lambda: actions.calls.count("status") == 1
                and not app.worker_active
                and "Status complete." in "\n".join(app.log_entries),
            )
            joined = "\n".join(app.log_entries)
            assert app.view == "session"
            assert "MERU STATUS" in joined
            assert "cmdc DISABLED" in joined
            assert SECRET not in joined
            assert "[REDACTED]" in joined

    asyncio.run(scenario())


def test_apply_confirm_modal_cancel_is_default_and_confirm_runs(tmp_path: Path):
    tui = _tui()
    ModalScreen, _Vertical, Button, Input, _OptionList = _textual_widgets()

    async def scenario() -> None:
        actions = StubActions()
        app = tui.MeruTui(tmp_path, actions=actions)
        async with app.run_test(size=(120, 40)) as pilot:
            await _wait_until(pilot, lambda: app.detected_ready)
            prompt = app.query_one("#prompt", Input)
            prompt.focus()
            await _type_text(pilot, "/apply")
            await pilot.press("enter")
            await _wait_until(pilot, lambda: isinstance(app.screen, ModalScreen))
            screen = app.screen
            assert type(screen).__name__ == "ConfirmScreen"
            cancel = screen.query_one("#cancel", Button)
            await _wait_until(pilot, lambda: app.focused is cancel)
            assert cancel.has_focus is True
            assert "Confirm Apply" in str(screen.query_one("#confirm-title").render())
            assert (
                screen.query_one("#confirm-title", tui.Static)._render_markup is False
            )
            assert (
                screen.query_one("#confirm-body", tui.Static)._render_markup is False
            )
            assert not any(
                isinstance(call, tuple) and call[0] == "apply"
                for call in actions.calls
            )

            # Default Enter activates Cancel and never starts a worker job.
            await pilot.press("enter")
            await _wait_until(pilot, lambda: not isinstance(app.screen, ModalScreen))
            await pilot.pause()
            assert app.view == "hero"
            assert app.worker_active is False
            assert not any(
                isinstance(call, tuple) and call[0] == "apply"
                for call in actions.calls
            )

            prompt.focus()
            await _type_text(
                pilot, "/apply --keep-worktree --run 20260101-120000-abcdef"
            )
            await pilot.press("enter")
            await _wait_until(pilot, lambda: isinstance(app.screen, ModalScreen))
            await pilot.click("#confirm")
            await _wait_until(
                pilot,
                lambda: ("apply", "20260101-120000-abcdef", True) in actions.calls
                and not app.worker_active
                and "Apply complete." in "\n".join(app.log_entries),
            )
            assert not isinstance(app.screen, ModalScreen)
            assert app.view == "session"
            assert "APPLY" in "\n".join(app.log_entries)

    asyncio.run(scenario())


def test_clean_confirm_modal_cancel_then_confirm_passes_options(tmp_path: Path):
    tui = _tui()
    ModalScreen, _Vertical, _Button, Input, _OptionList = _textual_widgets()

    async def scenario() -> None:
        actions = StubActions()
        app = tui.MeruTui(tmp_path, actions=actions)
        async with app.run_test(size=(120, 40)) as pilot:
            await _wait_until(pilot, lambda: app.detected_ready)
            prompt = app.query_one("#prompt", Input)
            prompt.focus()
            await _type_text(pilot, "/clean --all --dry-run")
            await pilot.press("enter")
            await _wait_until(pilot, lambda: isinstance(app.screen, ModalScreen))
            screen = app.screen
            assert type(screen).__name__ == "ConfirmScreen"
            await pilot.click("#cancel")
            await _wait_until(pilot, lambda: not isinstance(app.screen, ModalScreen))
            await pilot.pause()
            assert app.worker_active is False
            assert not any(
                isinstance(call, tuple) and call[0] == "clean"
                for call in actions.calls
            )

            prompt.focus()
            await _type_text(pilot, "/clean --all --dry-run")
            await pilot.press("enter")
            await _wait_until(pilot, lambda: isinstance(app.screen, ModalScreen))
            await pilot.click("#confirm")
            await _wait_until(
                pilot,
                lambda: ("clean", None, True, True) in actions.calls
                and not app.worker_active
                and "Clean complete." in "\n".join(app.log_entries),
            )
            assert app.view == "session"
            assert "CLEAN" in "\n".join(app.log_entries)

    asyncio.run(scenario())


def test_agent_off_on_toggles_pool_and_fails_closed_when_disabled(tmp_path: Path):
    tui = _tui()
    _modal, _Vertical, _Button, Input, _OptionList = _textual_widgets()

    async def scenario() -> None:
        actions = StubActions()
        app = tui.MeruTui(tmp_path, actions=actions)
        async with app.run_test(size=(120, 40)) as pilot:
            await _wait_until(pilot, lambda: app.detected_ready)
            prompt = app.query_one("#prompt", Input)
            prompt.focus()
            await _type_text(pilot, "/agent off copilot")
            await pilot.press("enter")
            await _wait_until(
                pilot, lambda: app.agent_statuses.get("copilot") == "DISABLED"
            )
            assert ("agent_toggle", "copilot", False) in actions.calls
            hero = str(app.query_one("#hero-status").render())
            assert "copilot DISABLED" in hero

            prompt.focus()
            await _type_text(pilot, "/agent copilot")
            await pilot.press("enter")
            await _wait_until(
                pilot,
                lambda: "Agent 'copilot' is disabled in .meru/config.json. "
                "Enable with /agent on copilot." in "\n".join(app.log_entries),
            )
            assert app.agent == "auto"
            joined = "\n".join(app.log_entries)
            assert "Agent 'copilot' is disabled" in joined

            prompt.focus()
            await _type_text(pilot, "/agent on copilot")
            await pilot.press("enter")
            await _wait_until(
                pilot, lambda: app.agent_statuses.get("copilot") == "MISSING"
            )
            assert ("agent_toggle", "copilot", True) in actions.calls

            # Disabling the active agent resets selection to auto.
            prompt.focus()
            await _type_text(pilot, "/agent opencode")
            await pilot.press("enter")
            await _wait_until(pilot, lambda: app.agent == "opencode")
            prompt.focus()
            await _type_text(pilot, "/agent off opencode")
            await pilot.press("enter")
            await _wait_until(
                pilot,
                lambda: app.agent_statuses.get("opencode") == "DISABLED"
                and app.agent == "auto",
            )

    asyncio.run(scenario())


def test_tui_adapter_list_and_badges_are_dynamic(tmp_path: Path):
    tui = _tui()
    ModalScreen, _Vertical, _Button, Input, OptionList = _textual_widgets()

    class ThreeAgentActions(StubActions):
        def detect_agents(self):
            self.calls.append("detect_agents")
            return [
                _agent("opencode", True),
                _agent("copilot", False),
                _agent("cmdc", True),
            ]

    async def scenario() -> None:
        actions = ThreeAgentActions()
        actions.disabled = {"cmdc"}
        app = tui.MeruTui(tmp_path, actions=actions)
        async with app.run_test(size=(120, 40)) as pilot:
            await _wait_until(pilot, lambda: app.detected_ready)
            hero = str(app.query_one("#hero-status").render())
            assert "opencode READY" in hero
            assert "copilot MISSING" in hero
            assert "cmdc DISABLED" in hero

            prompt = app.query_one("#prompt", Input)
            prompt.focus()
            await _type_text(pilot, "/agent")
            await pilot.press("enter")
            await _wait_until(pilot, lambda: isinstance(app.screen, ModalScreen))
            assert type(app.screen).__name__ == "AgentPickerScreen"
            options = app.screen.query_one("#picker-options", OptionList)
            assert options.option_count == 4
            cmdc_label = str(options.get_option_at_index(3).prompt)
            assert "cmdc" in cmdc_label and "DISABLED" in cmdc_label

    asyncio.run(scenario())
