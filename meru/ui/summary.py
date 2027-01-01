"""Final run summary rendering."""

from __future__ import annotations

from pathlib import Path

from meru.core.models import RunReport
from meru.ui.live import format_elapsed

_RESULT_COLORS = {
    "success": "green",
    "success_unverified": "yellow",
    "failed": "red",
    "aborted": "red",
    "blocked": "red",
}

_RESULT_LABELS = {
    "success": "SUCCESS (verified)",
    "success_unverified": "SUCCESS (unverified)",
}


def result_label(status: str) -> str:
    return _RESULT_LABELS.get(status, status.replace("_", " ").upper())


def result_color(status: str) -> str:
    return _RESULT_COLORS.get(status, "yellow")


def _verification_label(report: RunReport) -> str:
    verification = report.verification
    if verification is None:
        return "not run"
    if not getattr(verification, "available", False):
        return "not available"
    passed = sum(1 for command in verification.commands if command.exit_code == 0)
    total = len(verification.commands)
    if verification.ok:
        return f"passed ({passed}/{total} commands)"
    return f"failed ({passed}/{total} commands)"


def _changed_label(report: RunReport) -> str:
    if not report.files_changed:
        return "none"
    shown = report.files_changed[:10]
    summary = ", ".join(shown)
    if len(report.files_changed) > len(shown):
        summary += f" (+{len(report.files_changed) - len(shown)} more)"
    return f"{len(report.files_changed)} file(s): {summary}"


def summary_rows(report: RunReport) -> list[tuple[str, str, str]]:
    """Return (label, value, colour) rows for the final summary."""
    rows = [
        ("RESULT", result_label(report.status), result_color(report.status)),
        ("DURATION", format_elapsed(report.duration_seconds), ""),
        ("CHANGED FILES", _changed_label(report), ""),
        ("VERIFICATION", _verification_label(report), ""),
        ("REPORT", str(Path(report.state_dir) / "last_report.md"), "dim"),
    ]
    worktree = report.worktree or {}
    if worktree.get("created"):
        rows.append(("WORKTREE", f"{worktree.get('path')} ({worktree.get('branch')})", ""))
    else:
        rows.append(("WORKTREE", "in-place execution", ""))
    failovers = [
        str(item)
        for item in (report.environment or {}).get("failovers", [])
        if str(item).strip()
    ]
    if failovers:
        rows.append(("FAILOVER", "; ".join(failovers), "yellow"))
    return rows
