from __future__ import annotations

from pathlib import Path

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
