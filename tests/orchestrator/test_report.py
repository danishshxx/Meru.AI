from __future__ import annotations

import json
from pathlib import Path

import pytest

from meru.core.exceptions import ConfigError
from meru.core.models import (
    AgentCapabilities,
    AgentExecutionResult,
    AgentInfo,
    AttemptRecord,
    Plan,
    RunReport,
    Task,
    TaskRun,
    VerificationCommand,
    VerificationResult,
    CommandResult,
)
from meru.reporting.report_generator import ReportGenerator


def _report(tmp_path: Path) -> RunReport:
    task = Task("T1", "Implement feature", "Implement feature", relevant_files=["app.py"])
    task_run = TaskRun(task=task, status="success")
    command = CommandResult(
        argv=["pytest", "-q"],
        cwd=str(tmp_path),
        exit_code=0,
        stdout="1 passed",
        duration_seconds=1.2,
        command_display="pytest -q",
    )
    verification = VerificationResult(
        ok=True, available=True, commands=[command], notes=[]
    )
    attempt = AttemptRecord(
        number=1,
        started_at="now",
        duration_seconds=2.0,
        agent_result=AgentExecutionResult(
            agent="opencode",
            ok=True,
            exit_code=0,
            final_output="Done. Secret sk-abcdefghijklmnopqrstuvwx should be redacted.",
            command_display="opencode run ...",
        ),
        verification=verification,
        failure_kind="",
        prompt_path="prompts/T1-attempt-1.md",
        git_after=None,
    )
    task_run.attempts.append(attempt)
    return RunReport(
        run_id="run-1",
        request="Implement feature",
        status="success",
        started_at="start",
        finished_at="end",
        duration_seconds=2.0,
        repo_root=str(tmp_path),
        workspace_root=str(tmp_path),
        state_dir=str(tmp_path / ".meru"),
        agent=AgentInfo(
            name="opencode",
            executable="opencode",
            installed=True,
            version="v2",
            auth_status="configured",
            capabilities=AgentCapabilities(
                non_interactive=True,
                json_output=True,
                file_editing=True,
                permission_control=True,
                exit_codes=True,
            ),
            adapter_available=True,
        ),
        plan=Plan(
            request="Implement feature",
            planner_mode="deterministic",
            repo_root=str(tmp_path),
            generated_at="now",
            tasks=[task],
        ),
        task_runs=[task_run],
        verification=verification,
        files_changed=["app.py"],
        manual_work=["Review the change."],
    )


def test_report_contains_required_sections_and_redacts(tmp_path: Path):
    generator = ReportGenerator(tmp_path / ".meru")
    markdown = generator.render_markdown(_report(tmp_path))
    for section in [
        "## Original task",
        "## Repository detected",
        "## Agent selected",
        "## Plan summary",
        "## Execution and retry history",
        "## Files changed",
        "## Verification results",
        "## Token usage and cost",
        "## Remaining manual work",
    ]:
        assert section in markdown
    assert "sk-abcdefghijklmnopqrstuvwx" not in markdown
    assert "[REDACTED]" in markdown
    assert "PASS" in markdown
    assert "Not reported" in markdown


def test_report_files_are_written(tmp_path: Path):
    generator = ReportGenerator(tmp_path / ".meru")
    run_dir = generator.new_run_dir("run-1")
    report = _report(tmp_path)
    generator.write(report, run_dir)
    assert (run_dir / "report.md").is_file()
    assert (run_dir / "report.json").is_file()
    assert (tmp_path / ".meru" / "last_report.md").is_file()
    assert generator.latest_markdown() is not None
    assert generator.latest_json()["run_id"] == "run-1"


def test_report_latest_rejects_invalid_run_names_and_symlinks(tmp_path: Path):
    state = tmp_path / ".meru"
    generator = ReportGenerator(state)
    runs = state / "runs"
    runs.mkdir(parents=True)

    # Invalid directory names are ignored even when newest.
    invalid = runs / "not-a-run"
    invalid.mkdir()
    (invalid / "report.md").write_text("bad\n", encoding="utf-8")
    (invalid / "report.json").write_text('{"run_id": "bad"}\n', encoding="utf-8")
    assert generator.latest_run_dir() is None
    assert generator.latest_markdown() is None
    assert generator.latest_json() is None

    valid = runs / "20260101-120000-abcdef"
    valid.mkdir()
    (valid / "report.md").write_text("good\n", encoding="utf-8")
    (valid / "report.json").write_text('{"run_id": "ok"}\n', encoding="utf-8")
    assert generator.latest_run_dir() == valid.resolve()
    assert generator.latest_markdown() == "good\n"
    assert generator.latest_json() == {"run_id": "ok"}

    outside = tmp_path / "outside.txt"
    outside.write_text("escaped\n", encoding="utf-8")
    link_dir = runs / "20260102-120000-abcdef"
    try:
        link_dir.symlink_to(valid, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks are not available on this platform")
    assert generator.latest_run_dir() == valid.resolve()
    link_dir.unlink()
    assert generator.latest_run_dir() == valid.resolve()

    (state / "last_report.md").symlink_to(outside)
    assert generator.latest_markdown() == "good\n"
    valid_md = valid / "report.md"
    valid_md.unlink()
    try:
        valid_md.symlink_to(outside)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks are not available on this platform")
    assert generator.latest_markdown() is None
    (state / "last_report.md").unlink()
    try:
        (state / "last_report.md").symlink_to(outside)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks are not available on this platform")
    assert generator.latest_markdown() is None
    outside_json = tmp_path / "outside.json"
    outside_json.write_text('{"run_id": "escaped"}\n', encoding="utf-8")
    try:
        (state / "last_report.json").symlink_to(outside_json)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks are not available on this platform")
    assert generator.latest_json() == {"run_id": "ok"}
    (state / "last_report.json").unlink()
    (valid / "report.json").unlink()
    try:
        (valid / "report.json").symlink_to(outside_json)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks are not available on this platform")
    assert generator.latest_json() is None


def test_report_latest_rejects_symlinked_runs_dir(tmp_path: Path):
    state = tmp_path / ".meru"
    state.mkdir(parents=True)
    outside = tmp_path / "outside_runs"
    outside.mkdir()
    run = outside / "20260101-120000-abcdef"
    run.mkdir()
    (run / "report.md").write_text("escaped\n", encoding="utf-8")
    try:
        (state / "runs").symlink_to(outside, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks are not available on this platform")
    generator = ReportGenerator(state)
    assert generator.latest_run_dir() is None
    assert generator.latest_markdown() is None
    assert generator.latest_json() is None


def test_report_latest_handles_non_utf8_files(tmp_path: Path):
    state = tmp_path / ".meru"
    runs = state / "runs"
    run = runs / "20260101-120000-abcdef"
    run.mkdir(parents=True)
    (state / "last_report.md").write_bytes(b"\xff\xfe\x80\x81")
    (state / "last_report.json").write_bytes(b"\xff\xfe\x80\x81")
    (run / "report.md").write_bytes(b"\xff\xfe\x80\x81")
    (run / "report.json").write_bytes(b"\xff\xfe\x80\x81")

    generator = ReportGenerator(state)
    assert generator.latest_run_dir() == run.resolve()
    assert generator.latest_markdown() is None
    assert generator.latest_json() is None
