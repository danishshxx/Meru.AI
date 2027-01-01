"""Final Markdown/JSON report generation."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Optional

from meru.core.models import Plan, RunReport
from meru.core.redaction import SecretRedactor, redact_text

_RUN_ID_RE = re.compile(r"\d{8}-\d{6}-[0-9a-f]{6}")


def _inside(child: Path, parent: Path) -> bool:
    try:
        child.relative_to(parent)
    except ValueError:
        return False
    return True


def _safe_contained_file(path: Path, root: Path) -> Optional[Path]:
    """Return a resolved regular file inside ``root``; reject symlinks/escapes."""
    try:
        if path.is_symlink():
            return None
        if not path.exists():
            return None
        resolved = path.resolve()
        root_resolved = root.resolve()
    except (OSError, ValueError):
        return None
    if resolved == root_resolved or not _inside(resolved, root_resolved):
        return None
    try:
        if not resolved.is_file():
            return None
    except OSError:
        return None
    return resolved


def _run_dir_stamp(path: Path) -> int:
    for candidate in (
        path / "report.json",
        path / "flight_recorder.json",
        path,
    ):
        try:
            if candidate.is_symlink():
                continue
            if candidate.exists():
                return candidate.stat().st_mtime_ns
        except OSError:
            continue
    return 0


def _duration(seconds: float) -> str:
    if seconds < 60:
        return f"{seconds:.2f}s"
    minutes, remainder = divmod(int(seconds), 60)
    return f"{minutes}m {remainder}s"


def _fence(text: str, *, limit: int = 4000, redactor: SecretRedactor) -> str:
    content = redact_text(text or "", redactor).strip()
    if len(content) > limit:
        content = content[:limit] + "\n... [truncated in report]"
    return "```text\n" + content + "\n```" if content else "_No output._"


def _redact_value(value: Any, redactor: SecretRedactor) -> Any:
    """Recursively redact strings while keeping the JSON structure valid."""
    if isinstance(value, str):
        return redact_text(value, redactor)
    if isinstance(value, dict):
        return {key: _redact_value(item, redactor) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_redact_value(item, redactor) for item in value]
    return value


class ReportGenerator:
    def __init__(self, state_dir: Path) -> None:
        self.state_dir = Path(state_dir)
        self.redactor = SecretRedactor()

    def new_run_dir(self, run_id: str) -> Path:
        run_dir = self.state_dir / "runs" / run_id
        run_dir.mkdir(parents=True, exist_ok=True)
        return run_dir

    def write_plan(self, plan: Plan, run_dir: Path) -> None:
        from meru.orchestration.planner import render_plan_markdown

        run_dir.mkdir(parents=True, exist_ok=True)
        (run_dir / "plan.json").write_text(
            json.dumps(plan.to_dict(), indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        (run_dir / "PLAN.md").write_text(render_plan_markdown(plan), encoding="utf-8")
        # Keep the latest reviewable plan in the state root as well.
        (self.state_dir / "plan.json").write_text(
            json.dumps(plan.to_dict(), indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        (self.state_dir / "PLAN.md").write_text(render_plan_markdown(plan), encoding="utf-8")

    def write(self, report: RunReport, run_dir: Path) -> None:
        run_dir.mkdir(parents=True, exist_ok=True)
        markdown = self.render_markdown(report)
        (run_dir / "report.md").write_text(markdown, encoding="utf-8")
        payload = (
            json.dumps(
                _redact_value(report.to_dict(), self.redactor),
                indent=2,
                ensure_ascii=False,
            )
            + "\n"
        )
        (run_dir / "report.json").write_text(payload, encoding="utf-8")
        (self.state_dir / "last_report.md").write_text(markdown, encoding="utf-8")
        (self.state_dir / "last_report.json").write_text(payload, encoding="utf-8")

    # ------------------------------------------------------------------
    def render_markdown(self, report: RunReport) -> str:
        redactor = self.redactor
        lines: list[str] = [
            "# Meru Execution Report",
            "",
            f"**Run ID:** `{report.run_id}`  ",
            f"**Status:** `{report.status.upper()}`  ",
            f"**Started:** {report.started_at}  ",
            f"**Finished:** {report.finished_at}  ",
            f"**Duration:** {_duration(report.duration_seconds)}  ",
            f"**Retries used:** {report.retries_used}/{2}",
            "",
            "## Original task",
            "",
            report.request or "_No request recorded._",
            "",
            "## Repository detected",
            "",
            f"- Repository root: `{report.repo_root}`",
            f"- Execution workspace: `{report.workspace_root}`",
            f"- State directory: `{report.state_dir}`",
            f"- Agent execution mode: `{report.environment.get('agent_mode', 'unknown')}`",
        ]
        if report.environment:
            lines.append(f"- Python: `{report.environment.get('python', 'unknown')}`")
            lines.append(f"- Platform: `{report.environment.get('platform', 'unknown')}`")
            lines.append(
                f"- Original repository dirty: "
                f"{'yes' if report.environment.get('original_git_dirty') else 'no'}"
            )
            lines.append(
                f"- Shell enabled for agent: "
                f"{'yes' if report.environment.get('shell_enabled_for_agent') else 'no'}"
            )
        if report.worktree:
            lines.append(f"- Worktree path: `{report.worktree.get('path')}`")
            lines.append(f"- Worktree branch: `{report.worktree.get('branch')}`")
            if report.worktree.get("created"):
                lines.append(
                    "- Worktree changes: uncommitted (Meru does not commit, merge, or delete worktrees)"
                )
            if report.worktree.get("error"):
                lines.append(f"- Worktree error: {report.worktree['error']}")
        if report.git_before:
            lines.append(f"- Git branch: `{report.git_before.branch or 'n/a'}`")
            lines.append(f"- Git commit: `{report.git_before.commit or 'n/a'}`")
            lines.append(f"- Git dirty before execution: {'yes' if report.git_before.dirty else 'no'}")
        lines.extend(["", "## Agent selected", ""])
        if report.agent:
            agent = report.agent
            caps = agent.capabilities
            lines.extend(
                [
                    f"- Name: `{agent.name}`",
                    f"- Executable: `{agent.executable or 'n/a'}`",
                    f"- Version: `{agent.version or 'unknown'}`",
                    f"- Authentication: {agent.auth_label()}",
                    f"- Non-interactive: {'yes' if caps.non_interactive else 'no'}",
                    f"- JSON output: {'yes' if caps.json_output else 'no'}",
                    f"- File editing: {'yes' if caps.file_editing else 'no'}",
                    f"- Permission control: {'yes' if caps.permission_control else 'no'}",
                    f"- Session continuation: {'yes' if caps.session_continuation else 'no'}",
                ]
            )
        else:
            lines.append("_No agent was selected._")

        lines.extend(["", "## Plan summary", ""])
        if report.plan:
            lines.extend(
                [
                    f"- Planner mode: `{report.plan.planner_mode}`",
                    f"- Tasks: {len(report.plan.tasks)}",
                    "",
                    "| ID | Description | Risk | Status | Attempts |",
                    "|---|---|---|---|---|",
                ]
            )
            by_id = {run.task.task_id: run for run in report.task_runs}
            for task in report.plan.tasks:
                run = by_id.get(task.task_id)
                status = run.status if run else "not started"
                attempts = len(run.attempts) if run else 0
                desc = task.description.replace("|", "\\|")
                lines.append(f"| {task.task_id} | {desc} | {task.risk_level} | {status} | {attempts} |")
        else:
            lines.append("_No plan was generated._")

        lines.extend(["", "## Execution and retry history", ""])
        if not report.task_runs:
            lines.append("_No task was executed._")
        for run in report.task_runs:
            lines.extend([f"### {run.task.task_id} - {run.status}", ""])
            if run.failure_summary:
                lines.extend(["**Failure summary:**", "", _fence(run.failure_summary, redactor=redactor), ""])
            for attempt in run.attempts:
                lines.extend(
                    [
                        f"#### Attempt {attempt.number} ({attempt.failure_kind or 'success'})",
                        "",
                        f"- Duration: {_duration(attempt.duration_seconds)}",
                        f"- Files changed: {', '.join(f'`{p}`' for p in attempt.files_changed) or 'none detected'}",
                        f"- Prompt artifact: `{attempt.prompt_path or 'n/a'}`",
                        "",
                    ]
                )
                if attempt.agent_result:
                    lines.extend(
                        [
                            f"**Agent command:** `{attempt.agent_result.command_display or 'n/a'}`",
                            "",
                            f"**Agent output (exit={attempt.agent_result.exit_code}, "
                            f"timed_out={attempt.agent_result.timed_out}):**",
                            "",
                            _fence(attempt.agent_result.final_output, limit=5000, redactor=redactor),
                            "",
                        ]
                    )
                    if attempt.agent_result.policy_notes:
                        lines.extend(
                            f"- Policy note: {note}" for note in attempt.agent_result.policy_notes
                        )
                        lines.append("")
                if attempt.verification:
                    lines.extend(["**Verification:**", ""])
                    if not attempt.verification.available:
                        lines.append("- No verification command available.")
                    for command in attempt.verification.commands:
                        lines.extend(
                            [
                                f"- `{command.command_display or ' '.join(command.argv)}` -> "
                                f"exit {command.exit_code}, {_duration(command.duration_seconds)}, "
                                f"timed_out={command.timed_out}",
                                "",
                                _fence(
                                    (command.stdout + "\n" + command.stderr).strip(),
                                    limit=3000,
                                    redactor=redactor,
                                ),
                                "",
                            ]
                        )
                    for note in attempt.verification.notes:
                        lines.append(f"- {note}")
                    lines.append("")

        lines.extend(["", "## Files changed", ""])
        if report.files_changed:
            lines.extend(f"- `{path}`" for path in report.files_changed)
        else:
            lines.append("- No file changes detected.")
        if report.git_after and report.git_after.diff_stat:
            lines.extend(["", "**Git diff stat after execution:**", "", _fence(report.git_after.diff_stat, redactor=redactor)])

        lines.extend(["", "## Verification results", ""])
        if report.verification and report.verification.available:
            lines.append(f"- Overall: {'PASS' if report.verification.ok else 'FAIL'}")
            for command in report.verification.commands:
                lines.append(
                    f"- `{command.command_display or ' '.join(command.argv)}` -> "
                    f"exit {command.exit_code}, {_duration(command.duration_seconds)}"
                )
        else:
            lines.append("- No automated verification command was available or executed.")

        lines.extend(["", "## Token usage and cost", ""])
        usage_found = False
        for run in report.task_runs:
            for attempt in run.attempts:
                if attempt.agent_result and attempt.agent_result.usage:
                    usage_found = True
                    lines.append(
                        f"- {run.task.task_id} attempt {attempt.number} "
                        f"({attempt.agent_result.agent}, agent-reported, unverified): "
                        f"`{json.dumps(attempt.agent_result.usage, ensure_ascii=False)}`"
                    )
        if not usage_found:
            lines.append(
                "- Not reported. The selected agent did not expose reliable usage/cost data."
            )

        failovers = [
            str(item)
            for item in (report.environment or {}).get("failovers", [])
            if str(item).strip()
        ]
        if failovers:
            lines.extend(["", "## Failover history", ""])
            lines.extend(f"- {item}" for item in failovers)

        lines.extend(["", "## Warnings", ""])
        lines.extend(f"- {warning}" for warning in report.warnings) if report.warnings else lines.append(
            "- None."
        )
        lines.extend(["", "## Errors", ""])
        lines.extend(f"- {error}" for error in report.errors) if report.errors else lines.append("- None.")

        lines.extend(["", "## Remaining manual work", ""])
        lines.extend(f"- {item}" for item in report.manual_work) if report.manual_work else lines.append(
            "- None recorded."
        )
        lines.extend(
            [
                "",
                "---",
                "",
                "_This report contains only observed command results. Meru does not claim code is "
                "correct when verification was unavailable or failed._",
                "",
            ]
        )
        return redact_text("\n".join(lines), redactor)

    # ------------------------------------------------------------------
    def _state_root(self) -> Optional[Path]:
        try:
            return self.state_dir.resolve()
        except (OSError, ValueError):
            return None

    def _runs_dir(self) -> Optional[Path]:
        state_root = self._state_root()
        if state_root is None:
            return None
        runs = self.state_dir / "runs"
        try:
            if runs.is_symlink():
                return None
            resolved = runs.resolve()
        except (OSError, ValueError):
            return None
        if resolved == state_root or not _inside(resolved, state_root):
            return None
        try:
            if not resolved.is_dir():
                return None
        except OSError:
            return None
        return resolved

    def latest_run_dir(self) -> Optional[Path]:
        runs = self._runs_dir()
        if runs is None:
            return None
        try:
            children = list(runs.iterdir())
        except OSError:
            return None
        directories: list[Path] = []
        for path in children:
            if not _RUN_ID_RE.fullmatch(path.name):
                continue
            try:
                if path.is_symlink() or not path.is_dir():
                    continue
                resolved = path.resolve()
            except (OSError, ValueError):
                continue
            if not _inside(resolved, runs):
                continue
            directories.append(resolved)
        if not directories:
            return None
        return max(directories, key=_run_dir_stamp)

    def latest_markdown(self) -> Optional[str]:
        state_root = self._state_root()
        if state_root is not None:
            latest_file = _safe_contained_file(
                self.state_dir / "last_report.md", state_root
            )
            if latest_file is not None:
                try:
                    return latest_file.read_text(encoding="utf-8")
                except (OSError, ValueError, UnicodeDecodeError):
                    return None
        run_dir = self.latest_run_dir()
        if run_dir is not None:
            report_file = _safe_contained_file(run_dir / "report.md", run_dir)
            if report_file is not None:
                try:
                    return report_file.read_text(encoding="utf-8")
                except (OSError, ValueError, UnicodeDecodeError):
                    return None
        return None

    def latest_json(self) -> Optional[dict[str, Any]]:
        state_root = self._state_root()
        if state_root is not None:
            latest_file = _safe_contained_file(
                self.state_dir / "last_report.json", state_root
            )
            if latest_file is not None:
                try:
                    return json.loads(latest_file.read_text(encoding="utf-8"))
                except (OSError, ValueError, UnicodeDecodeError, json.JSONDecodeError):
                    return None
        run_dir = self.latest_run_dir()
        if run_dir is not None:
            report_file = _safe_contained_file(run_dir / "report.json", run_dir)
            if report_file is not None:
                try:
                    return json.loads(report_file.read_text(encoding="utf-8"))
                except (OSError, ValueError, UnicodeDecodeError, json.JSONDecodeError):
                    return None
        return None
