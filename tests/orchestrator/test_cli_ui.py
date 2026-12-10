from __future__ import annotations

import io

from meru.core.models import CommandResult, RunReport, VerificationResult
from meru.ui import Console, LiveStatus, format_elapsed, summary_rows


class TtyStream(io.StringIO):
    encoding = "utf-8"

    def isatty(self) -> bool:
        return True


def test_non_tty_and_no_color_emit_no_ansi():
    out = io.StringIO()
    console = Console(stream=out, force_color=False)
    console.section("PREPARE")
    console.success("ok")
    text = out.getvalue()
    assert "PREPARE" in text
    assert "\x1b[" not in text


def test_forced_color_emits_ansi():
    out = io.StringIO()
    console = Console(stream=out, force_color=True)
    console.section("PREPARE")
    assert "\x1b[36m" in out.getvalue()
    assert "\x1b[0m" in out.getvalue()


def test_no_color_environment_disables_color(monkeypatch):
    monkeypatch.setenv("NO_COLOR", "1")
    console = Console(stream=TtyStream())
    assert console.color is False


def test_ascii_fallback_framing_and_spinner():
    out = io.StringIO()
    console = Console(stream=out, force_color=False, ascii_only=True)
    console.rule()
    assert set(out.getvalue().strip()) == {"-"}
    assert console.spinner_frames() == ("|", "/", "-", "\\")


def test_elapsed_formatting():
    assert format_elapsed(0) == "0s"
    assert format_elapsed(65) == "1m 05s"
    assert format_elapsed(3661) == "1h 01m"


def test_non_tty_live_status_prints_readable_lines():
    err = io.StringIO()
    console = Console(stream=io.StringIO(), error_stream=err, force_color=False)
    live = LiveStatus(console, enabled=False)
    live.start("Scanning repository")
    live.update("Building execution plan")
    live.update("Building execution plan")
    live.stop("Ready")
    text = err.getvalue()
    assert "Scanning repository" in text
    assert text.count("Building execution plan") == 1
    assert "Ready" in text


def test_verbose_agent_output_goes_to_stderr():
    out = io.StringIO()
    err = io.StringIO()
    console = Console(stream=out, error_stream=err, verbose=True, force_color=False)
    console.agent_output("stdout", "working on task\n")
    assert "agent: working on task" in err.getvalue()
    assert "working on task" not in out.getvalue()


def _report(status: str = "success_unverified") -> RunReport:
    verification = VerificationResult(
        ok=False,
        available=True,
        commands=[
            CommandResult(
                argv=["python", "-m", "pytest"],
                cwd="/repo",
                exit_code=1,
                command_display="python -m pytest",
            )
        ],
    )
    return RunReport(
        run_id="run-1",
        request="demo",
        status=status,
        started_at="2026-01-01T00:00:00+00:00",
        finished_at="2026-01-01T00:00:10+00:00",
        duration_seconds=10.0,
        repo_root="/repo",
        workspace_root="/repo",
        state_dir="/repo/.meru",
        files_changed=["a.py", "b.py"],
        verification=verification,
        worktree={"path": "/tmp/wt", "branch": "meru/run-1", "created": True},
    )


def test_summary_keeps_unverified_distinct_from_success():
    rows = {label: (value, color) for label, value, color in summary_rows(_report())}
    assert "unverified" in rows["RESULT"][0].lower()
    assert rows["RESULT"][1] == "yellow"
    assert "2 file(s)" in rows["CHANGED FILES"][0]
    assert "failed" in rows["VERIFICATION"][0]
    assert rows["WORKTREE"][0] == "/tmp/wt (meru/run-1)"


def test_verified_success_is_green():
    report = _report("success")
    report.verification = VerificationResult(
        ok=True,
        available=True,
        commands=[
            CommandResult(
                argv=["python", "-m", "pytest"],
                cwd="/repo",
                exit_code=0,
                command_display="python -m pytest",
            )
        ],
    )
    rows = {label: (value, color) for label, value, color in summary_rows(report)}
    assert "verified" in rows["RESULT"][0].lower()
    assert rows["RESULT"][1] == "green"
    assert "passed" in rows["VERIFICATION"][0]
