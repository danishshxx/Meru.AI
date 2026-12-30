"""Interactive Textual TUI for ``meru`` (optional extra: ``pip install -e '.[tui]'``).

This module is imported lazily *only* when ``meru`` is invoked without a
subcommand on an interactive terminal.  Core subcommands (``doctor``, ``init``,
``scan``, ``plan``, ``build``, ``report``, ``diff``) never import Textual, and the
standard-library launcher in :mod:`meru.ui.launcher` remains the fallback when
Textual is not installed or when ``--no-tui`` is passed.

All CSS lives inline in this Python file so packaging works on every platform
without separate ``.tcss`` data files.
"""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any, Callable, Optional, Sequence

from rich.text import Text
from textual import events, work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, Input, OptionList, RichLog, Static
from textual.widgets.option_list import Option
from textual.worker import get_current_worker

from meru import __version__
from meru.adapters.pool import (
    compute_agent_statuses,
    fallback_statuses,
    status_badge_color,
)
from meru.adapters.registry import AgentRegistry
from meru.config import MeruConfig
from meru.core.events import (
    KIND_ATTEMPT,
    KIND_DONE,
    KIND_RETRY,
    KIND_STAGE_START,
    KIND_STATUS,
    KIND_TASK_START,
    KIND_VERIFICATION,
    KIND_WARNING,
    STAGE_EXECUTE,
    STAGE_PLAN,
    STAGE_PREPARE,
    ProgressEvent,
)
from meru.core.exceptions import MeruError
from meru.core.models import AgentInfo, ApprovalRequest, GitSnapshot, RunReport
from meru.core.redaction import SecretRedactor, redact_text
from meru.orchestration.executor import SubprocessRunner
from meru.orchestration.orchestrator import Orchestrator
from meru.orchestration.planner import generate_plan, render_plan_markdown, save_plan
from meru.orchestration.verifier import detect_verification_commands
from meru.reporting.diff_view import collect_run_diff
from meru.reporting.report_generator import ReportGenerator
from meru.ui.activity import activity_from_output
from meru.ui.console import Console
from meru.ui.launcher import parse_command
from meru.ui.live import format_clock
from meru.ui.summary import summary_rows
from meru.workspace.context_builder import build_context
from meru.workspace.git_utils import git_snapshot
from meru.workspace.protection import Workspace
from meru.workspace.scanner import scan_repository, write_repo_map, write_scan_metadata
from meru.workspace.worktree_ops import apply_run_worktree, clean_worktrees

# ---------------------------------------------------------------------------
# Palette & static content
# ---------------------------------------------------------------------------

_BG = "#0b1220"
_PANEL = "#0f172a"
_ACCENT = "#38bdf8"
_GREEN = "#22c55e"
_YELLOW = "#eab308"
_RED = "#ef4444"
_TEXT = "#e2e8f0"
_MUTED = "#94a3b8"
_DIM = "#64748b"

MODE_CHOICES = ("plan", "build")

SLASH_COMMANDS: tuple[tuple[str, str], ...] = (
    ("agent", "Switch active coding agent or enable/disable one"),
    ("mode", "Switch execution mode (plan, build)"),
    ("status", "Show agent pool, policy, and worktree status"),
    ("doctor", "Inspect environment, Git, agents, and verification"),
    ("scan", "Scan repository & update .meru/REPO_MAP.md"),
    ("report", "Show latest run report summary"),
    ("diff", "Show redacted diff of the latest run"),
    ("apply", "Merge the latest run worktree into the current branch"),
    ("clean", "Remove Meru worktrees safely"),
    ("clear", "Reset screen to home view"),
    ("help", "Show available commands & shortcuts"),
    ("exit", "Exit Meru"),
)

CB_BINDINGS = "Ctrl+P commands · /help · Ctrl+Q exit"

_STAGE_TITLES = {
    STAGE_PREPARE: "PREPARE",
    STAGE_PLAN: "PLAN & APPROVAL",
    STAGE_EXECUTE: "EXECUTE & VERIFY",
}

_LOGO_GLYPHS = {
    "M": (
        "#...#",
        "##.##",
        "#.#.#",
        "#...#",
        "#...#",
    ),
    "E": (
        "#####",
        "#....",
        "####.",
        "#....",
        "#####",
    ),
    "R": (
        "####.",
        "#...#",
        "####.",
        "#..#.",
        "#...#",
    ),
    "U": (
        "#...#",
        "#...#",
        "#...#",
        "#...#",
        ".###.",
    ),
}

# ---------------------------------------------------------------------------
# Pure helpers (unit-testable without a terminal)
# ---------------------------------------------------------------------------


def filter_slash_commands(value: str) -> list[tuple[str, str]]:
    """Return slash commands matching a partially typed ``/`` prefix."""
    raw = value or ""
    if not raw.startswith("/") or any(char.isspace() for char in raw):
        return []
    token = raw[1:].lower()
    return [(name, description) for name, description in SLASH_COMMANDS if name.startswith(token)]


def short_verify_command(argv: Sequence[str]) -> str:
    """Shorten a verification argv for the dock/sidebar.

    ``[C:\\repo\\.venv\\Scripts\\python.exe, "-m", "pytest", "-q"]`` becomes
    ``pytest -q``; executable paths are reduced to their basename.
    """
    parts = [str(part) for part in argv if str(part)]
    if not parts:
        return "none detected"
    # Normalise both Windows and POSIX separators so basename detection is
    # accurate regardless of the OS running Meru.
    exe = str(parts[0]).replace("\\", "/").rsplit("/", 1)[-1]
    stem = exe.lower()
    if stem.endswith(".exe"):
        stem = stem[:-4]
    short = exe[:-4] if exe.lower().endswith(".exe") else exe
    if stem in {"python", "python3", "py"} or stem.startswith("python3."):
        if "-m" in parts:
            index = parts.index("-m")
            if index + 1 < len(parts):
                module = parts[index + 1]
                if module == "pytest":
                    rest = [part for part in parts[index + 2 :] if part]
                    return " ".join(["pytest", *rest]).strip()
                return " ".join(parts[index + 1 :]).strip()
        if "-c" in parts:
            return f"{short} -c ..."
    return " ".join([short, *parts[1:]]).strip()


def hero_logo() -> Text:
    """Two-tone block wordmark used on the Hero view."""
    logo = Text(justify="center")
    for row in range(5):
        for index, letter in enumerate("MERU"):
            color = _ACCENT if index < 2 else _TEXT
            for cell in _LOGO_GLYPHS[letter][row]:
                logo.append("\u2588\u2588" if cell == "#" else "  ", style=color)
            if index < len("MERU") - 1:
                logo.append("  ")
        if row < 4:
            logo.append("\n")
    return logo


_STATUS_HEX = {
    "green": _GREEN,
    "red": _RED,
    "yellow": _YELLOW,
}


def agent_choices(agents: Sequence[AgentInfo]) -> tuple[str, ...]:
    """Return ``auto`` plus every registry adapter currently known."""
    names = [
        info.name for info in agents if getattr(info, "adapter_available", False)
    ]
    return ("auto", *names)


def _agent_status_map(
    agents: Sequence[AgentInfo],
    statuses: Optional[dict[str, str]] = None,
) -> dict[str, str]:
    resolved = dict(statuses) if statuses else fallback_statuses(agents)
    result: dict[str, str] = {}
    for info in agents:
        if not getattr(info, "adapter_available", False):
            continue
        result[info.name] = resolved.get(
            info.name, "READY" if getattr(info, "usable", False) else "MISSING"
        )
    return result


def hero_status_text(
    repo_name: str,
    branch: str,
    agents: Sequence[AgentInfo],
    statuses: Optional[dict[str, str]] = None,
) -> Text:
    text = Text(justify="center")
    text.append("repo ", style=f"bold {_ACCENT}")
    text.append(repo_name, style=_TEXT)
    text.append("  \u00b7  ", style="#475569")
    text.append("branch ", style=f"bold {_ACCENT}")
    text.append(branch or "not a git repo", style=_TEXT)
    text.append("\n")
    status_map = _agent_status_map(agents, statuses)
    if not status_map:
        text.append("no adapters detected", style=_MUTED)
        return text
    for index, (name, label) in enumerate(status_map.items()):
        color = _STATUS_HEX.get(status_badge_color(label), _YELLOW)
        text.append(f"{name} ", style=_TEXT)
        text.append(label, style=f"bold {color}")
        if index < len(status_map) - 1:
            text.append("   ", style=_DIM)
    return text


def dock_status_text(mode: str, agent: str, verify: str) -> Text:
    text = Text()
    text.append(mode.upper(), style=f"bold {_ACCENT if mode == 'plan' else _YELLOW}")
    text.append(" \u00b7 ", style="#475569")
    text.append(agent, style=_TEXT)
    text.append(" \u00b7 ", style="#475569")
    text.append("verify: ", style=_DIM)
    text.append(verify, style=_MUTED)
    return text


def _short_argv(argv: Sequence[str]) -> str:
    if not argv:
        return "none"
    return short_verify_command(argv)


def format_report_summary(report: RunReport, redactor: Optional[SecretRedactor] = None) -> str:
    """Plain, secret-free summary of a finished build run for the session log."""
    redactor = redactor or SecretRedactor()
    lines = [f"Run {report.run_id} finished."]
    for label, value, _color in summary_rows(report):
        lines.append(f"{label}: {value}")
    if report.warnings:
        lines.append("WARNINGS:")
        lines.extend(f"  - {warning}" for warning in report.warnings)
    if report.errors:
        lines.append("ERRORS:")
        lines.extend(f"  - {error}" for error in report.errors)
    if report.manual_work:
        lines.append("NEXT STEPS:")
        lines.extend(f"  - {item}" for item in report.manual_work)
    return redact_text("\n".join(lines), redactor)


# ---------------------------------------------------------------------------
# Execution backend (keeps Textual widgets free of orchestration details)
# ---------------------------------------------------------------------------


class TuiActions:
    """Operations triggered by the TUI.

    Tests can pass a config, a fake registry, or subclass and override the
    detection/command methods; production uses the same hardened core modules
    as the CLI (verifier, fail-closed worktree, config validation).
    """

    def __init__(
        self,
        root: Path,
        *,
        config: Optional[MeruConfig] = None,
        registry: Any = None,
        verbose: bool = False,
    ) -> None:
        self.root = Path(root).expanduser().resolve()
        self._config = config
        self._registry = registry
        self.verbose = verbose
        self.last_report: Optional[RunReport] = None

    def config(self) -> MeruConfig:
        return self._config if self._config is not None else MeruConfig.load(self.root)

    def registry(self) -> Any:
        if self._registry is not None:
            return self._registry
        self._registry = AgentRegistry(
            SubprocessRunner(max_output_chars=self.config().max_output_chars)
        )
        return self._registry

    def git(self) -> GitSnapshot:
        return git_snapshot(self.root)

    def detect_agents(self) -> list[AgentInfo]:
        return list(self.registry().detect_all())

    def agent_statuses(self, agents: Sequence[AgentInfo]) -> dict[str, str]:
        try:
            return compute_agent_statuses(self.root, self.config(), agents)
        except Exception:
            return fallback_statuses(agents)

    def default_verify_command(self) -> str:
        try:
            config = self.config()
            workspace = Workspace(self.root)
            scan = scan_repository(self.root, config)
            commands = detect_verification_commands(workspace, scan, config)
        except MeruError:
            return "auto-detect"
        if not commands:
            return "none detected"
        return _short_argv(commands[0].argv)

    def doctor_text(self) -> str:
        config = self.config()
        git = self.git()
        agents = self.detect_agents()
        statuses = self.agent_statuses(agents)
        lines = [
            "MERU DOCTOR",
            f"Meru version: {__version__}",
            f"Workspace: {self.root}",
            "Git: "
            + (
                f"repo, branch={git.branch}, dirty={'yes' if git.dirty else 'no'}"
                if git.is_repo
                else "not a repository"
            ),
            "",
            "Agents:",
        ]
        for info in agents:
            if not info.adapter_available:
                continue
            badge = statuses.get(
                info.name, "READY" if info.usable else "MISSING"
            )
            lines.append(
                f"  {info.name:<10} {badge:<16} {info.version or 'version unknown'} "
                f"(auth={info.auth_label()})"
            )
        if not any(info.adapter_available for info in agents):
            lines.append("  none detected")
        lines.append("")
        try:
            workspace = Workspace(self.root)
            scan = scan_repository(self.root, config)
            commands = detect_verification_commands(workspace, scan, config)
            languages = ", ".join(f"{name} ({count})" for name, count in scan.languages.items())
            lines.append(f"Files mapped: {len(scan.files)}")
            lines.append(f"Languages: {languages or 'none'}")
            lines.append(f"Manifests: {', '.join(scan.manifests) or 'none'}")
            lines.append("")
            lines.append("Verification:")
            if commands:
                for command in commands:
                    lines.append(
                        f"  {command.description}: {_short_argv(command.argv)} "
                        f"[{command.source}]"
                    )
            else:
                lines.append("  None detected (configure verification_commands in .meru/config.json)")
        except MeruError as exc:
            lines.append(f"Scan warning: {exc}")
        return "\n".join(lines)

    def scan_text(self) -> str:
        config = self.config()
        scan = scan_repository(self.root, config)
        state = config.state_path(self.root)
        state.mkdir(parents=True, exist_ok=True)
        map_path = write_repo_map(scan, state / "REPO_MAP.md")
        meta_path = write_scan_metadata(scan, state / "repo_metadata.json")
        languages = ", ".join(f"{name} ({count})" for name, count in scan.languages.items())
        lines = [
            "SCAN COMPLETE",
            f"Repository: {scan.root}",
            f"Files mapped: {len(scan.files)} "
            f"(excluded: {scan.excluded_count}, truncated: {'yes' if scan.truncated else 'no'})",
            f"Languages: {languages or 'none'}",
            f"REPO_MAP.md: {map_path}",
            f"Metadata: {meta_path}",
        ]
        lines.extend(f"Note: {note}" for note in scan.notes)
        return "\n".join(lines)

    def plan_text(self, request: str) -> str:
        config = self.config()
        workspace = Workspace(self.root)
        scan = scan_repository(self.root, config)
        context = build_context(workspace, scan, request, config)
        plan = generate_plan(request, scan, context, max_tasks=config.max_tasks)
        md_path, json_path = save_plan(plan, config.state_path(self.root))
        return (
            render_plan_markdown(plan).rstrip()
            + f"\n\nPlan written to: {md_path}\nStructured plan: {json_path}"
        )

    def report_text(self) -> str:
        config = self.config()
        generator = ReportGenerator(config.state_path(self.root))
        markdown = generator.latest_markdown()
        if markdown is None:
            return "No report found. Run a build first."
        return markdown

    def diff_text(self) -> str:
        redactor = SecretRedactor()
        payload = collect_run_diff(self.root)
        if not payload.get("ok"):
            message = str(payload.get("message") or "No diff available.")
            return redact_text(message, redactor)
        lines = [
            f"Run: {payload.get('run_id')}",
            f"Workspace: {payload.get('workspace_root')}",
        ]
        status = str(payload.get("status") or "").strip()
        if status:
            lines.append("Status:")
            lines.append(status)
        diff = str(payload.get("diff") or "").strip()
        lines.append(diff or "No uncommitted changes.")
        return redact_text("\n".join(lines), redactor)

    def status_text(self) -> str:
        from meru import cli

        redactor = SecretRedactor()
        payload = cli.build_status_payload(self.root)
        return cli._render_status_text(payload, redactor)

    def apply_text(
        self,
        *,
        run_id: Optional[str] = None,
        keep_worktree: bool = False,
    ) -> str:
        redactor = SecretRedactor()
        payload = apply_run_worktree(
            self.root,
            run_id=run_id,
            yes=True,
            keep_worktree=keep_worktree,
            redactor=redactor,
        )
        if not payload.get("ok"):
            message = str(
                payload.get("message") or payload.get("error") or "apply failed"
            )
            return redact_text(f"APPLY FAILED\n{message}", redactor)
        lines = [
            "APPLY",
            f"Run: {payload.get('run_id')}",
            f"Branch: {payload.get('branch')}",
            f"Merged: {'yes' if payload.get('merged') else 'no'}",
            f"Auto-committed: {'yes' if payload.get('committed') else 'no'}",
            f"Worktree removed: {'yes' if payload.get('worktree_removed') else 'no'}",
            f"Branch deleted: {'yes' if payload.get('branch_deleted') else 'no'}",
            str(payload.get("message") or ""),
        ]
        return redact_text("\n".join(lines), redactor)

    def clean_text(
        self,
        *,
        run_id: Optional[str] = None,
        all_worktrees: bool = False,
        dry_run: bool = False,
    ) -> str:
        redactor = SecretRedactor()
        payload = clean_worktrees(
            self.root,
            run_id=run_id,
            all_worktrees=all_worktrees,
            dry_run=dry_run,
            yes=True,
            redactor=redactor,
        )
        if not payload.get("ok"):
            message = str(
                payload.get("message") or payload.get("error") or "clean failed"
            )
            return redact_text(f"CLEAN FAILED\n{message}", redactor)
        lines = ["CLEAN" + (" (DRY RUN)" if dry_run else "")]
        for target in payload.get("targets") or []:
            suffix = "removed" if target.get("removed") else "listed"
            lines.append(
                f"- {target.get('path')} ({target.get('branch') or 'detached'}): {suffix}"
            )
        lines.append(f"Worktrees removed: {payload.get('removed_count', 0)}")
        deleted = payload.get("branch_deleted") or []
        if deleted:
            lines.append("Branches deleted: " + ", ".join(str(item) for item in deleted))
        lines.append(str(payload.get("message") or ""))
        return redact_text("\n".join(lines), redactor)

    def set_agent_enabled(self, agent_name: str, enabled: bool) -> list[str]:
        from meru.config import set_agent_enabled as _set

        disabled = _set(self.root, agent_name, enabled)
        if self._config is not None:
            self._config.disabled_agents = list(disabled)
        return disabled

    def run_build(
        self,
        request: str,
        *,
        agent: str = "auto",
        approve: Callable[[ApprovalRequest], bool],
        on_event: Optional[Callable[[ProgressEvent], None]] = None,
        on_output: Optional[Callable[[str, str], None]] = None,
    ) -> RunReport:
        config = self.config()
        orchestrator = Orchestrator(
            self.root,
            config=config,
            registry=self.registry(),
            on_event=on_event,
            agent_output=on_output,
        )
        report = orchestrator.run(
            request,
            approve=approve,
            agent_name=None if agent in {"", "auto"} else agent,
        )
        self.last_report = report
        return report


# ---------------------------------------------------------------------------
# CSS (inline so no data files are needed)
# ---------------------------------------------------------------------------

_MODAL_CSS = """
AgentPickerScreen, ModePickerScreen, CommandPaletteScreen, BuildApprovalScreen, ConfirmScreen {
    align: center middle;
    background: #020617 85%;
}
#picker-dialog, #palette-dialog, #approval-dialog, #confirm-dialog {
    height: auto;
    max-height: 90%;
    padding: 1 2;
    background: #0f172a;
    color: #e2e8f0;
    border: round #38bdf8;
}
#picker-dialog, #palette-dialog {
    width: 76;
    max-width: 100%;
}
#approval-dialog {
    width: 88;
    max-width: 100%;
}
#confirm-dialog {
    width: 72;
    max-width: 100%;
}
#picker-title, #palette-title, #approval-title, #confirm-title {
    height: auto;
    color: #38bdf8;
    text-style: bold;
    margin-bottom: 1;
}
#confirm-body {
    height: auto;
    margin-bottom: 1;
    color: #e2e8f0;
}
#confirm-buttons {
    height: auto;
    margin-top: 1;
}
#confirm-buttons Button {
    margin-right: 2;
}
#picker-options, #palette-options {
    height: auto;
    max-height: 12;
    background: #0f172a;
    border: none;
    padding: 0;
}
#picker-hint, #palette-hint {
    height: auto;
    margin-top: 1;
    color: #64748b;
}
.approval-block {
    height: auto;
    margin-bottom: 1;
    color: #e2e8f0;
}
#approval-tasks, #approval-verify {
    height: auto;
    max-height: 12;
}
#approval-buttons {
    height: auto;
    margin-top: 1;
}
#approval-buttons Button {
    margin-right: 2;
}
"""

_APP_CSS = """
Screen {
    layout: vertical;
    background: #0b1220;
    color: #e2e8f0;
}
#main {
    height: 1fr;
    width: 100%;
}
#hero {
    height: 1fr;
    width: 100%;
    align: center middle;
    padding: 1 2;
}
#hero-logo {
    width: 100%;
    height: auto;
    text-align: center;
}
#hero-subtitle {
    width: 100%;
    height: 1;
    text-align: center;
    color: #94a3b8;
    margin-bottom: 1;
}
#hero-status {
    width: 100%;
    height: auto;
    text-align: center;
}
#session {
    height: 1fr;
    width: 100%;
}
#log {
    width: 1fr;
    height: 1fr;
    background: #0b1220;
    color: #e2e8f0;
    padding: 1 2;
    scrollbar-size-vertical: 1;
}
#sidebar {
    width: 36;
    height: 1fr;
    background: #0f172a;
    border-left: solid #1e293b;
    padding: 1 1;
}
.sidebar-section {
    height: auto;
    margin-bottom: 1;
}
#slash-popup {
    display: none;
    height: auto;
    max-height: 10;
    width: 76;
    max-width: 100%;
    margin-left: 1;
    background: #0f172a;
    border-left: thick #38bdf8;
    border-top: tall #1e293b;
    border-right: tall #1e293b;
    border-bottom: tall #1e293b;
}
#slash-options {
    height: auto;
    max-height: 9;
    background: #0f172a;
    border: none;
    padding: 0 1;
}
#dock {
    height: auto;
    margin: 0 1;
    padding: 0 1;
    background: #0f172a;
    border-left: thick #38bdf8;
}
#prompt {
    height: 1;
    border: none;
    padding: 0;
    background: #0f172a;
    color: #f8fafc;
}
#prompt:focus {
    border: none;
    background: #0f172a;
}
#dock-status {
    height: 1;
    color: #94a3b8;
    padding: 0;
}
#footer {
    height: 1;
    width: 100%;
    padding: 0 1;
    background: #0b1220;
    color: #64748b;
}
#footer-left {
    width: 1fr;
    height: 1;
}
#footer-right {
    width: auto;
    height: 1;
}
"""

# ---------------------------------------------------------------------------
# Modal screens
# ---------------------------------------------------------------------------


class AgentPickerScreen(ModalScreen[Optional[str]]):
    DEFAULT_CSS = _MODAL_CSS
    BINDINGS = [Binding("escape", "cancel", "Cancel", show=False)]

    def __init__(
        self,
        agents: Sequence[AgentInfo],
        current: str = "auto",
        statuses: Optional[dict[str, str]] = None,
    ) -> None:
        super().__init__()
        self._agents = list(agents)
        self._current = current
        status = _agent_status_map(self._agents, statuses)
        rows: list[tuple[str, str, Optional[str]]] = [
            ("auto", "choose the first usable agent", None),
        ]
        for name, label in status.items():
            rows.append((name, f"{name} CLI adapter", label))
        self._options: list[Option] = []
        for name, description, status_label in rows:
            label = Text()
            label.append(f"{name:<10}", style=f"bold {_TEXT}")
            if status_label is None:
                label.append("AUTO    ", style=f"bold {_ACCENT}")
            else:
                color = _STATUS_HEX.get(status_badge_color(status_label), _YELLOW)
                label.append(f"{status_label:<14}", style=f"bold {color}")
            label.append(description, style=_MUTED)
            self._options.append(Option(label, id=name))

    def compose(self) -> ComposeResult:
        with Vertical(id="picker-dialog"):
            yield Static("Switch active coding agent", id="picker-title", markup=False)
            yield OptionList(*self._options, id="picker-options", markup=False)
            yield Static(
                "\u2191/\u2193 select \u00b7 Enter confirm \u00b7 Esc cancel",
                id="picker-hint",
                markup=False,
            )

    def on_mount(self) -> None:
        options = self.query_one("#picker-options", OptionList)
        names = [option.id for option in self._options]
        index = names.index(self._current) if self._current in names else 0
        options.focus()
        options.highlighted = index

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        event.stop()
        self.dismiss(event.option.id)

    def action_cancel(self) -> None:
        self.dismiss(None)


class ModePickerScreen(ModalScreen[Optional[str]]):
    DEFAULT_CSS = _MODAL_CSS
    BINDINGS = [Binding("escape", "cancel", "Cancel", show=False)]

    def __init__(self, current: str = "plan") -> None:
        super().__init__()
        self._current = current
        rows = [
            ("plan", "Safe deterministic planning", _ACCENT),
            ("build", "Isolated Git worktree + approval", _YELLOW),
        ]
        self._options: list[Option] = []
        for name, description, color in rows:
            label = Text()
            label.append(f"{name:<8}", style=f"bold {color}")
            label.append(description, style=_MUTED)
            self._options.append(Option(label, id=name))

    def compose(self) -> ComposeResult:
        with Vertical(id="picker-dialog"):
            yield Static("Switch execution mode", id="picker-title", markup=False)
            yield OptionList(*self._options, id="picker-options", markup=False)
            yield Static(
                "\u2191/\u2193 select \u00b7 Enter confirm \u00b7 Esc cancel",
                id="picker-hint",
                markup=False,
            )

    def on_mount(self) -> None:
        options = self.query_one("#picker-options", OptionList)
        names = [option.id for option in self._options]
        index = names.index(self._current) if self._current in names else 0
        options.focus()
        options.highlighted = index

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        event.stop()
        self.dismiss(event.option.id)

    def action_cancel(self) -> None:
        self.dismiss(None)


class CommandPaletteScreen(ModalScreen[Optional[str]]):
    DEFAULT_CSS = _MODAL_CSS
    BINDINGS = [Binding("escape", "cancel", "Cancel", show=False)]

    _ACTIONS: tuple[tuple[str, str], ...] = (
        ("agent", "Switch agent..."),
        ("mode", "Switch mode..."),
        ("status", "Show status"),
        ("doctor", "Run doctor"),
        ("scan", "Scan repository"),
        ("report", "Show latest report"),
        ("diff", "Show latest diff"),
        ("apply", "Apply latest worktree..."),
        ("clean", "Clean Meru worktrees..."),
        ("clear", "Clear screen (home)"),
        ("help", "Show help"),
        ("exit", "Exit Meru"),
    )

    def __init__(self) -> None:
        super().__init__()
        self._options: list[Option] = []
        for name, description in self._ACTIONS:
            label = Text()
            label.append(f"{name:<10}", style=f"bold {_ACCENT}")
            label.append(description, style=_MUTED)
            self._options.append(Option(label, id=name))

    def compose(self) -> ComposeResult:
        with Vertical(id="palette-dialog"):
            yield Static("Command palette", id="palette-title", markup=False)
            yield OptionList(*self._options, id="palette-options", markup=False)
            yield Static(
                "\u2191/\u2193 select \u00b7 Enter run \u00b7 Esc close",
                id="palette-hint",
                markup=False,
            )

    def on_mount(self) -> None:
        options = self.query_one("#palette-options", OptionList)
        options.focus()
        options.highlighted = 0

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        event.stop()
        self.dismiss(event.option.id)

    def action_cancel(self) -> None:
        self.dismiss(None)


class ConfirmScreen(ModalScreen[bool]):
    """Explicit confirmation modal for destructive/side-effecting TUI actions."""

    DEFAULT_CSS = _MODAL_CSS
    BINDINGS = [Binding("escape", "cancel", "Cancel", show=False)]

    def __init__(
        self,
        title: str,
        body: str,
        *,
        redactor: Optional[SecretRedactor] = None,
    ) -> None:
        super().__init__()
        self._title = str(title)
        self._body = str(body)
        self.redactor = redactor or SecretRedactor()

    def compose(self) -> ComposeResult:
        with Vertical(id="confirm-dialog"):
            yield Static(
                redact_text(self._title, self.redactor),
                id="confirm-title",
                markup=False,
            )
            yield Static(
                redact_text(self._body, self.redactor),
                id="confirm-body",
                markup=False,
            )
            with Horizontal(id="confirm-buttons"):
                yield Button("Cancel", id="cancel", variant="default")
                yield Button("Confirm", id="confirm", variant="error")

    def on_mount(self) -> None:
        self.query_one("#cancel", Button).focus()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        if event.button.id == "confirm":
            self.dismiss(True)
        elif event.button.id == "cancel":
            self.dismiss(False)

    def action_cancel(self) -> None:
        self.dismiss(False)


class BuildApprovalScreen(ModalScreen[bool]):
    """Explicit approval gate shown before any build execution starts."""

    DEFAULT_CSS = _MODAL_CSS
    BINDINGS = [Binding("escape", "cancel", "Cancel", show=False)]

    def __init__(
        self,
        approval: ApprovalRequest,
        *,
        redactor: Optional[SecretRedactor] = None,
    ) -> None:
        super().__init__()
        self.approval = approval
        self.redactor = redactor or SecretRedactor()

    def _clean(self, value: Any) -> str:
        return redact_text(str(value), self.redactor)

    def compose(self) -> ComposeResult:
        approval = self.approval
        plan = approval.plan
        worktree = approval.worktree or {}
        workspace_mode = (
            f"worktree {worktree.get('branch')} \u2192 {worktree.get('path')}"
            if worktree
            else "in-place (no worktree)"
        )
        tasks = "\n".join(
            f"{task.task_id} [{task.risk_level}] {task.description}" for task in plan.tasks
        )
        if approval.verification_commands:
            verify = "\n".join(
                f"{command.description}: {_short_argv(command.argv)}"
                for command in approval.verification_commands
            )
        else:
            verify = "None detected (the run will be unverified unless configured)"
        warnings = "\n".join(f"- {warning}" for warning in approval.warnings)
        with Vertical(id="approval-dialog"):
            yield Static("Approve & Build", id="approval-title", markup=False)
            yield Static(
                Text(self._clean(f"Request: {plan.request}")),
                id="approval-request",
                classes="approval-block",
                markup=False,
            )
            yield Static(
                Text(self._clean(f"Target agent: {approval.agent.name} ({approval.agent.auth_label()})")),
                id="approval-agent",
                classes="approval-block",
                markup=False,
            )
            yield Static(
                Text(self._clean(f"Workspace: {workspace_mode}")),
                id="approval-workspace",
                classes="approval-block",
                markup=False,
            )
            yield Static(
                Text(self._clean(f"Tasks ({len(plan.tasks)}):\n{tasks}")),
                id="approval-tasks",
                classes="approval-block",
                markup=False,
            )
            yield Static(
                Text(self._clean(f"Verification:\n{verify}")),
                id="approval-verify",
                classes="approval-block",
                markup=False,
            )
            if warnings:
                yield Static(
                    Text(self._clean(f"Warnings:\n{warnings}")),
                    id="approval-warnings",
                    classes="approval-block",
                    markup=False,
                )
            with Horizontal(id="approval-buttons"):
                yield Button("Cancel", id="cancel", variant="default")
                yield Button("Approve & Build", id="approve", variant="success")

    def on_mount(self) -> None:
        self.query_one("#cancel", Button).focus()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        if event.button.id == "approve":
            self.dismiss(True)
        elif event.button.id == "cancel":
            self.dismiss(False)

    def action_cancel(self) -> None:
        self.dismiss(False)


# ---------------------------------------------------------------------------
# Main application
# ---------------------------------------------------------------------------


class MeruTui(App[int]):
    TITLE = "Meru"
    CSS = _APP_CSS
    DEFAULT_CSS = _APP_CSS
    BINDINGS = [
        Binding("ctrl+q", "quit", "Exit", show=False, priority=True),
        Binding("ctrl+c", "quit", "Exit", show=False, priority=True),
        Binding("ctrl+p", "command_palette", "Commands", show=False, priority=True),
    ]

    def __init__(
        self,
        root: str | Path,
        *,
        actions: Optional[TuiActions] = None,
        console: Optional[Console] = None,
        verbose: bool = False,
    ) -> None:
        super().__init__()
        self.root_path = Path(root).expanduser().resolve()
        # NB: ``App.console`` is Textual's own Rich console; keep ours separate.
        self.meru_console = console or Console(verbose=verbose)
        self.verbose = bool(verbose or getattr(console, "verbose", False))
        self.actions = actions or TuiActions(self.root_path, verbose=self.verbose)
        self.redactor = SecretRedactor()
        self._ui_thread_id = threading.get_ident()

        self.mode = "plan"
        self.agent = "auto"
        self.view = "hero"
        self.agents: list[AgentInfo] = []
        self.agent_statuses: dict[str, str] = {}
        self.git: Optional[GitSnapshot] = None
        self.verify_short = "auto-detect"
        self.detected_ready = False
        self.detect_error = ""
        self.log_entries: list[str] = []
        self.last_report: Optional[RunReport] = None
        self.worker_active = False
        self._worker_started: Optional[float] = None
        self._worker_label = ""
        self._job_lock = threading.Lock()
        self._job_seq = 0
        self._active_job_id: Optional[int] = None
        self._last_job_id = 0
        self._last_activity = ""
        self._slash_visible = False
        self._slash_matches: list[tuple[str, str]] = []
        self._slash_tab_value: Optional[str] = None

        self._hero: Optional[Vertical] = None
        self._session: Optional[Horizontal] = None
        self._sidebar: Optional[Vertical] = None
        self._prompt: Optional[Input] = None
        self._log: Optional[RichLog] = None
        self._slash_popup: Optional[Vertical] = None
        self._slash_options: Optional[OptionList] = None
        self._dock_status: Optional[Static] = None
        self._hero_status: Optional[Static] = None
        self._footer_left: Optional[Static] = None
        self._footer_right: Optional[Static] = None
        self._sidebar_widgets: dict[str, Static] = {}

    # ------------------------------------------------------------------
    # Layout
    # ------------------------------------------------------------------
    def compose(self) -> ComposeResult:
        with Vertical(id="main"):
            with Vertical(id="hero"):
                yield Static(hero_logo(), id="hero-logo", markup=False)
                yield Static(
                    f"v{__version__} \u00b7 local coding-agent orchestrator",
                    id="hero-subtitle",
                    markup=False,
                )
                yield Static(
                    Text("detecting agents...", style=_MUTED),
                    id="hero-status",
                    markup=False,
                )
            with Horizontal(id="session"):
                yield RichLog(id="log", markup=False, highlight=False, wrap=True, auto_scroll=True)
                with Vertical(id="sidebar"):
                    yield Static("", id="sidebar-repo", classes="sidebar-section", markup=False)
                    yield Static("", id="sidebar-mode", classes="sidebar-section", markup=False)
                    yield Static("", id="sidebar-agent", classes="sidebar-section", markup=False)
                    yield Static("", id="sidebar-verify", classes="sidebar-section", markup=False)
                    yield Static("", id="sidebar-worker", classes="sidebar-section", markup=False)
        with Vertical(id="slash-popup"):
            yield OptionList(id="slash-options", markup=False)
        with Vertical(id="dock"):
            yield Input(placeholder="Ask Meru or type / for commands", id="prompt")
            yield Static("", id="dock-status", markup=False)
        with Horizontal(id="footer"):
            yield Static("", id="footer-left", markup=False)
            yield Static(CB_BINDINGS, id="footer-right", markup=False)

    def on_mount(self) -> None:
        self._hero = self.query_one("#hero", Vertical)
        self._session = self.query_one("#session", Horizontal)
        self._sidebar = self.query_one("#sidebar", Vertical)
        self._prompt = self.query_one("#prompt", Input)
        self._log = self.query_one("#log", RichLog)
        self._slash_popup = self.query_one("#slash-popup", Vertical)
        self._slash_options = self.query_one("#slash-options", OptionList)
        self._dock_status = self.query_one("#dock-status", Static)
        self._hero_status = self.query_one("#hero-status", Static)
        self._footer_left = self.query_one("#footer-left", Static)
        self._footer_right = self.query_one("#footer-right", Static)
        self._sidebar_widgets = {
            "repo": self.query_one("#sidebar-repo", Static),
            "mode": self.query_one("#sidebar-mode", Static),
            "agent": self.query_one("#sidebar-agent", Static),
            "verify": self.query_one("#sidebar-verify", Static),
            "worker": self.query_one("#sidebar-worker", Static),
        }
        self._slash_popup.display = False
        self._session.display = False
        self._hero.display = True
        self._sidebar.display = self.size.width >= 100
        self._prompt.focus()
        self._update_chrome()
        self.set_interval(0.25, self._tick_clock)
        self._detect_worker()

    def on_resize(self, event: events.Resize) -> None:
        if self._sidebar is not None:
            self._sidebar.display = event.size.width >= 100

    # ------------------------------------------------------------------
    # Cross-thread UI marshalling
    # ------------------------------------------------------------------
    def _call_ui(self, fn: Callable[..., Any], *args: Any, **kwargs: Any) -> None:
        try:
            if threading.get_ident() == self._ui_thread_id:
                fn(*args, **kwargs)
            else:
                self.call_from_thread(fn, *args, **kwargs)
        except Exception:
            # The app may be shutting down while a background worker finishes.
            return

    def _call_ui_sync(self, fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        if threading.get_ident() == self._ui_thread_id:
            return fn(*args, **kwargs)
        try:
            return self.call_from_thread(fn, *args, **kwargs)
        except Exception:
            return None

    # ------------------------------------------------------------------
    # Agent / git / verification detection
    # ------------------------------------------------------------------
    @work(thread=True, exclusive=True, group="detect")
    def _detect_worker(self) -> None:
        agents: list[AgentInfo] = []
        git: Optional[GitSnapshot] = None
        verify = "auto-detect"
        error = ""
        try:
            agents = list(self.actions.detect_agents())
        except Exception as exc:  # detection must never crash the UI
            error = f"{type(exc).__name__}: {exc}"
        try:
            git = self.actions.git()
        except Exception:
            git = None
        try:
            verify = self.actions.default_verify_command()
        except Exception:
            verify = "auto-detect"
        self._call_ui(self._apply_detected, agents, git, verify, error)

    def _compute_agent_statuses(self, agents: Sequence[AgentInfo]) -> dict[str, str]:
        getter = getattr(self.actions, "agent_statuses", None)
        try:
            if callable(getter):
                resolved = getter(agents)
                if isinstance(resolved, dict):
                    return {str(key): str(value) for key, value in resolved.items()}
            return compute_agent_statuses(self.root_path, None, agents)
        except Exception:
            return fallback_statuses(agents)

    def _refresh_agent_statuses(self) -> None:
        self.agent_statuses = self._compute_agent_statuses(self.agents)
        self._update_chrome()

    def _apply_detected(
        self,
        agents: list[AgentInfo],
        git: Optional[GitSnapshot],
        verify: str,
        error: str,
    ) -> None:
        self.agents = list(agents)
        self.agent_statuses = self._compute_agent_statuses(self.agents)
        self.git = git
        self.verify_short = verify or "auto-detect"
        self.detected_ready = True
        self.detect_error = redact_text(error, self.redactor) if error else ""
        self._update_chrome()
        if self.detect_error:
            self._append_log(f"Detection warning: {self.detect_error}", _YELLOW)

    # ------------------------------------------------------------------
    # Chrome rendering
    # ------------------------------------------------------------------
    def _repo_name(self) -> str:
        return self.root_path.name or str(self.root_path)

    def _branch_name(self) -> str:
        if self.git is not None and self.git.is_repo:
            return self.git.branch or "detached"
        return "not a git repo"

    def dock_status_line(self) -> str:
        return f"{self.mode} \u00b7 {self.agent} \u00b7 verify: {self.verify_short or 'auto-detect'}"

    def _update_chrome(self) -> None:
        if self._hero_status is not None:
            if self.detected_ready:
                self._hero_status.update(
                    hero_status_text(
                        self._repo_name(),
                        self._branch_name(),
                        self.agents,
                        self.agent_statuses,
                    )
                )
            else:
                self._hero_status.update(Text("detecting agents...", style=_MUTED))
        if self._dock_status is not None:
            self._dock_status.update(
                dock_status_text(self.mode, self.agent, self.verify_short or "auto-detect")
            )
        if self._footer_left is not None:
            self._footer_left.update(f"{self._repo_name()}:{self._branch_name()}")
        if self._footer_right is not None:
            self._footer_right.update(CB_BINDINGS)
        self._update_sidebar()

    def _sidebar_block(self, title: str, value: Text | str) -> Text:
        block = Text()
        block.append(title.upper(), style=f"bold {_ACCENT}")
        block.append("\n")
        if isinstance(value, Text):
            block.append_text(value)
        else:
            block.append(str(value), style=_TEXT)
        return block

    def _update_sidebar(self) -> None:
        if not self._sidebar_widgets:
            return
        repo_value = Text()
        repo_value.append(self._repo_name(), style=f"bold {_TEXT}")
        repo_value.append("\n")
        repo_value.append(self._branch_name(), style=_MUTED)
        self._sidebar_widgets["repo"].update(self._sidebar_block("Repo & Branch", repo_value))
        mode_desc = (
            "safe deterministic planning" if self.mode == "plan" else "isolated worktree + approval"
        )
        mode_value = Text()
        mode_value.append(self.mode, style=f"bold {_ACCENT if self.mode == 'plan' else _YELLOW}")
        mode_value.append(f"\n{mode_desc}", style=_MUTED)
        self._sidebar_widgets["mode"].update(self._sidebar_block("Mode", mode_value))
        self._sidebar_widgets["agent"].update(
            self._sidebar_block("Active Agent", Text(self.agent, style=f"bold {_TEXT}"))
        )
        self._sidebar_widgets["verify"].update(
            self._sidebar_block(
                "Verify", Text(self.verify_short or "auto-detect", style=_MUTED)
            )
        )
        self._update_worker_widget()

    def _update_worker_widget(self) -> None:
        widget = self._sidebar_widgets.get("worker")
        if widget is None:
            return
        if self.worker_active and self._worker_started is not None:
            elapsed = time.monotonic() - self._worker_started
            value = Text(f"ACTIVE {format_clock(elapsed)}", style=f"bold {_ACCENT}")
        else:
            value = Text("IDLE", style=f"bold {_MUTED}")
        widget.update(self._sidebar_block("Worker Status", value))

    def _tick_clock(self) -> None:
        if self.worker_active:
            self._update_worker_widget()

    # ------------------------------------------------------------------
    # Log
    # ------------------------------------------------------------------
    def _ensure_session(self) -> None:
        if self.view != "session":
            self.view = "session"
            if self._hero is not None:
                self._hero.display = False
            if self._session is not None:
                self._session.display = True
            if self._sidebar is not None:
                self._sidebar.display = self.size.width >= 100

    def _show_home(self) -> None:
        self.view = "hero"
        if self._hero is not None:
            self._hero.display = True
        if self._session is not None:
            self._session.display = False
        if self._log is not None:
            self._log.clear()
        self.log_entries.clear()
        self._last_activity = ""
        self._update_chrome()

    def _append_log(self, text: Any, style: str = _TEXT) -> None:
        clean = redact_text(str(text), self.redactor)
        for line in clean.splitlines() or [""]:
            self.log_entries.append(line)
            if self._log is not None:
                self._log.write(Text(line, style=style or _TEXT))

    def _append_log_block(self, text: Any, style: str = _TEXT) -> None:
        self._append_log(text, style)

    # ------------------------------------------------------------------
    # Slash popup
    # ------------------------------------------------------------------
    def on_input_changed(self, event: Input.Changed) -> None:
        if event.input.id != "prompt":
            return
        if self._slash_tab_value is not None and event.value == self._slash_tab_value:
            # Tab-completion filled the command; keep the popup closed.
            self._slash_tab_value = None
            self._hide_slash_popup()
            return
        self._slash_tab_value = None
        self._update_slash_popup(event.value)

    def _update_slash_popup(self, value: str) -> None:
        if self._slash_options is None or self._slash_popup is None:
            return
        matches = filter_slash_commands(value)
        if not matches:
            self._hide_slash_popup()
            return
        self._slash_matches = matches
        self._slash_options.clear_options()
        options: list[Option] = []
        for name, description in matches:
            label = Text()
            label.append(f"/{name:<9}", style=f"bold {_ACCENT}")
            label.append(description, style=_MUTED)
            options.append(Option(label, id=name))
        self._slash_options.add_options(options)
        self._slash_options.highlighted = 0
        self._slash_options.display = True
        self._slash_popup.display = True
        self._slash_visible = True

    def _hide_slash_popup(self) -> None:
        self._slash_visible = False
        self._slash_matches = []
        if self._slash_popup is not None:
            self._slash_popup.display = False
        if self._slash_options is not None:
            self._slash_options.display = False

    def _highlighted_slash_name(self) -> Optional[str]:
        if not self._slash_matches:
            return None
        index = 0
        if self._slash_options is not None and self._slash_options.highlighted is not None:
            index = int(self._slash_options.highlighted)
        if not 0 <= index < len(self._slash_matches):
            index = 0
        return self._slash_matches[index][0]

    def _move_slash_highlight(self, step: int) -> None:
        if self._slash_options is None or not self._slash_matches:
            return
        current = self._slash_options.highlighted or 0
        target = max(0, min(len(self._slash_matches) - 1, int(current) + step))
        self._slash_options.highlighted = target

    def on_key(self, event: events.Key) -> None:
        if not self._slash_visible:
            return
        if isinstance(self.screen, ModalScreen):
            return
        if event.key == "down":
            self._move_slash_highlight(1)
            event.stop()
            event.prevent_default()
        elif event.key == "up":
            self._move_slash_highlight(-1)
            event.stop()
            event.prevent_default()
        elif event.key == "escape":
            self._hide_slash_popup()
            event.stop()
            event.prevent_default()
        elif event.key == "tab":
            name = self._highlighted_slash_name()
            if name and self._prompt is not None:
                self._slash_tab_value = f"/{name}"
                self._prompt.value = self._slash_tab_value
                self._prompt.cursor_position = len(self._prompt.value)
                self._hide_slash_popup()
                self._prompt.focus()
            event.stop()
            event.prevent_default()

    # ------------------------------------------------------------------
    # Input submission & command dispatch
    # ------------------------------------------------------------------
    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id != "prompt":
            return
        if self._slash_visible:
            name = self._highlighted_slash_name()
            self._hide_slash_popup()
            event.input.value = ""
            if name:
                self._execute_slash(name, "")
            return
        raw = event.value
        event.input.value = ""
        self._submit_line(raw)

    def _submit_line(self, raw: str) -> None:
        command = parse_command(raw)
        if command.kind == "empty":
            return
        if command.kind == "text":
            self._start_task(command.value)
        elif command.kind == "exit":
            self.exit(0)
        elif command.kind == "help":
            self._show_help()
        elif command.kind == "agent":
            if command.argument:
                self._set_agent(command.argument)
            else:
                self._open_agent_picker()
        elif command.kind == "mode":
            if command.argument:
                self._set_mode(command.argument)
            else:
                self._open_mode_picker()
        elif command.kind == "action":
            self._execute_slash(command.value, command.argument)
        else:
            self._ensure_session()
            self._append_log(f"Unknown command '/{command.value}'. Try /help.", _RED)

    def _execute_slash(self, name: str, argument: str) -> None:
        name = (name or "").strip().lower()
        argument = (argument or "").strip()
        if name in {"exit", "quit"}:
            self.exit(0)
        elif name == "help":
            self._show_help()
        elif name == "clear":
            self._show_home()
        elif name == "agent":
            if argument:
                self._set_agent(argument)
            else:
                self._open_agent_picker()
        elif name == "mode":
            if argument:
                self._set_mode(argument)
            else:
                self._open_mode_picker()
        elif name == "status":
            self._start_simple_job("status", "Status", self.actions.status_text)
        elif name == "doctor":
            self._start_simple_job("doctor", "Doctor", self.actions.doctor_text)
        elif name == "scan":
            self._start_simple_job("scan", "Scan", self.actions.scan_text)
        elif name == "report":
            self._start_simple_job("report", "Report", self.actions.report_text)
        elif name == "diff":
            self._start_simple_job("diff", "Diff", self.actions.diff_text)
        elif name in {"apply", "clean"}:
            self._confirm_and_run(name, argument)
        else:
            self._ensure_session()
            self._append_log(f"Unknown command '/{name}'. Try /help.", _RED)

    def _parse_worktree_action(self, name: str, argument: str) -> Optional[dict]:
        allowed = {
            "apply": {"--keep-worktree": "keep_worktree"},
            "clean": {"--dry-run": "dry_run", "--all": "all"},
        }[name]
        options: dict = {}
        tokens = (argument or "").split()
        index = 0
        while index < len(tokens):
            token = tokens[index]
            if token in allowed:
                options[allowed[token]] = True
            elif token == "--run":
                if index + 1 >= len(tokens):
                    self._ensure_session()
                    self._append_log(f"/{name}: --run requires a run ID", _RED)
                    return None
                options["run"] = tokens[index + 1]
                index += 1
            else:
                self._ensure_session()
                self._append_log(f"/{name}: unknown option '{token}'", _RED)
                return None
            index += 1
        return options

    def _confirm_and_run(self, name: str, argument: str) -> None:
        if isinstance(self.screen, ModalScreen):
            return
        options = self._parse_worktree_action(name, argument)
        if options is None:
            return
        if name == "apply":
            title = "Confirm Apply"
            body = (
                "Merge the latest run's worktree branch into the current branch. "
                "The worktree and meru/* branch are removed afterward unless "
                "--keep-worktree is set."
            )
        else:
            title = "Confirm Clean"
            details = []
            if options.get("all"):
                details.append("all registered Meru worktrees")
            elif options.get("run"):
                details.append(f"the worktree for run {options['run']}")
            else:
                details.append("the latest run's worktree")
            if options.get("dry_run"):
                details.append("(dry run only)")
            body = "Remove " + " ".join(details) + " and delete meru/* branches. This changes the local repository."

        def handle(confirmed: Optional[bool]) -> None:
            if not confirmed:
                if self.view == "session":
                    self._append_log(f"{name.capitalize()} cancelled.", _MUTED)
                return
            try:
                self._start_confirmed_action(name, options)
            except Exception:
                # The app may be shutting down while the modal resolves.
                return

        self.push_screen(
            ConfirmScreen(title, body, redactor=self.redactor),
            handle,
        )

    def _start_confirmed_action(self, name: str, options: dict) -> None:
        if name == "apply":
            label = "Apply"
            run_id = options.get("run")
            keep = bool(options.get("keep_worktree"))

            def fn() -> str:
                return self.actions.apply_text(run_id=run_id, keep_worktree=keep)
        else:
            label = "Clean"
            run_id = options.get("run")
            all_worktrees = bool(options.get("all"))
            dry_run = bool(options.get("dry_run"))

            def fn() -> str:
                return self.actions.clean_text(
                    run_id=run_id,
                    all_worktrees=all_worktrees,
                    dry_run=dry_run,
                )

        self._start_simple_job(name, label, fn)

    def _show_help(self) -> None:
        self._ensure_session()
        lines = ["HELP", ""]
        for name, description in SLASH_COMMANDS:
            lines.append(f"/{name:<9} {description}")
        lines.extend(
            [
                "",
                "Shortcuts:",
                "  / opens the slash command popup (Up/Down, Tab/Enter, Esc)",
                "  Ctrl+P opens the command palette",
                "  Ctrl+Q or Ctrl+C exits Meru",
                "",
                "Plain text runs `plan` in plan mode, or an explicitly approved `build` in build mode.",
            ]
        )
        self._append_log_block("\n".join(lines), _TEXT)

    # ------------------------------------------------------------------
    # Mode / agent selection
    # ------------------------------------------------------------------
    def _adapter_names(self) -> list[str]:
        names = [
            info.name
            for info in self.agents
            if getattr(info, "adapter_available", False)
        ]
        if not names and self.agent_statuses:
            names = list(self.agent_statuses)
        if not names:
            try:
                names = list(self.actions.registry().adapter_names())
            except Exception:
                names = []
        return names

    def _open_agent_picker(self) -> None:
        self.push_screen(
            AgentPickerScreen(self.agents, self.agent, self.agent_statuses),
            self._on_agent_picked,
        )

    def _on_agent_picked(self, result: Optional[str]) -> None:
        if result:
            self._set_agent(result)

    def _open_mode_picker(self) -> None:
        self.push_screen(ModePickerScreen(self.mode), self._on_mode_picked)

    def _on_mode_picked(self, result: Optional[str]) -> None:
        if result:
            self._set_mode(result)

    def _set_agent(self, value: str) -> None:
        raw = (value or "").strip()
        parts = raw.split()
        names = self._adapter_names()
        choices = "auto" + (", " + ", ".join(names) if names else "")
        if not parts:
            self._ensure_session()
            self._append_log(
                f"Unknown agent '{value}'. Use {choices}.", _RED
            )
            return
        head = parts[0].lower()
        if head in {"on", "off"}:
            if len(parts) != 2:
                self._ensure_session()
                self._append_log(
                    f"Usage: /agent on|off <{ '|'.join(names) or 'agent' }>", _RED
                )
                return
            target = parts[1].lower()
            if target not in names:
                self._ensure_session()
                self._append_log(
                    f"Unknown agent '{target}'. Use {choices}.", _RED
                )
                return
            enabled = head == "on"
            setter = getattr(self.actions, "set_agent_enabled", None)
            if not callable(setter):
                self._ensure_session()
                self._append_log("Agent pool control is unavailable.", _RED)
                return
            try:
                setter(target, enabled)
            except Exception as exc:
                self._ensure_session()
                self._append_log(
                    redact_text(f"Agent update failed: {exc}", self.redactor), _RED
                )
                return
            if not enabled and self.agent.lower() == target:
                self.agent = "auto"
            self._refresh_agent_statuses()
            if self.view == "session":
                state = "enabled" if enabled else "disabled"
                self._append_log(f"Agent '{target}' {state}.", _GREEN)
            return
        if len(parts) != 1:
            self._ensure_session()
            self._append_log(f"Usage: /agent <{choices}>", _RED)
            return
        candidate = head
        allowed = set(names) | {"auto"}
        if candidate not in allowed:
            self._ensure_session()
            self._append_log(
                f"Unknown agent '{value}'. Use {choices}.", _RED
            )
            return
        if candidate != "auto" and self.agent_statuses.get(candidate) == "DISABLED":
            self._ensure_session()
            self._append_log(
                f"Agent '{candidate}' is disabled in .meru/config.json. "
                f"Enable with /agent on {candidate}.",
                _RED,
            )
            return
        self.agent = candidate
        self._update_chrome()
        if self.view == "session":
            self._append_log(f"Agent set to {candidate}.", _GREEN)

    def _set_mode(self, value: str) -> None:
        candidate = (value or "").strip().lower()
        if candidate not in MODE_CHOICES:
            self._ensure_session()
            self._append_log(f"Unknown mode '{value}'. Use plan or build.", _RED)
            return
        self.mode = candidate
        self._update_chrome()
        if self.view == "session":
            self._append_log(f"Mode set to {candidate}.", _GREEN)

    # ------------------------------------------------------------------
    # Command palette / quit
    # ------------------------------------------------------------------
    def action_command_palette(self) -> None:
        if isinstance(self.screen, ModalScreen):
            return
        self.push_screen(CommandPaletteScreen(), self._on_palette_picked)

    def _on_palette_picked(self, result: Optional[str]) -> None:
        if result:
            self._execute_slash(result, "")

    def action_quit(self) -> None:
        self.exit(0)

    # ------------------------------------------------------------------
    # Jobs (non-blocking thread workers)
    # ------------------------------------------------------------------
    def _new_job_id(self) -> int:
        with self._job_lock:
            self._job_seq += 1
            return self._job_seq

    @staticmethod
    def _worker_is_cancelled() -> bool:
        try:
            worker = get_current_worker()
        except Exception:
            return False
        return bool(getattr(worker, "is_cancelled", False))

    def _start_simple_job(self, kind: str, label: str, fn: Callable[[], str]) -> None:
        self._ensure_session()
        self._append_log(f"{label}: starting...", _DIM)
        self._run_simple_job(self._new_job_id(), label, fn)

    @work(thread=True, exclusive=True, group="job")
    def _run_simple_job(self, job_id: int, label: str, fn: Callable[[], str]) -> None:
        if self._worker_is_cancelled():
            return
        self._call_ui(self._begin_job, job_id, label)
        try:
            output = fn()
        except Exception as exc:
            if self._worker_is_cancelled():
                return
            message = redact_text(f"{type(exc).__name__}: {exc}", self.redactor)
            self._call_ui(self._append_log, f"{label} failed: {message}", _RED)
            self._call_ui(self._end_job, job_id)
            return
        if self._worker_is_cancelled():
            return
        self._call_ui(self._append_log_block, str(output or ""), _TEXT)
        self._call_ui(self._append_log, f"{label} complete.", _GREEN)
        self._call_ui(self._end_job, job_id)

    def _start_task(self, request: str) -> None:
        self._ensure_session()
        self._append_log(f"\u203a {request}", f"bold {_ACCENT}")
        if self.mode == "build":
            self._run_build_job(self._new_job_id(), request)
        else:
            self._append_log("Planning (no source modifications)...", _DIM)
            self._run_simple_job(
                self._new_job_id(), "Plan", lambda: self.actions.plan_text(request)
            )

    @work(thread=True, exclusive=True, group="job")
    def _run_build_job(self, job_id: int, request: str) -> None:
        if self._worker_is_cancelled():
            return
        self._call_ui(self._begin_job, job_id, f"build: {request}")

        def on_event(event: ProgressEvent) -> None:
            if self._worker_is_cancelled() or job_id != self._active_job_id:
                return
            self._call_ui(self._handle_event, event)

        def on_output(stream: str, text: str) -> None:
            if self._worker_is_cancelled() or job_id != self._active_job_id:
                return
            self._call_ui(self._handle_agent_output, stream, text)

        try:
            report = self.actions.run_build(
                request,
                agent=self.agent,
                approve=self._approve_threadsafe,
                on_event=on_event,
                on_output=on_output,
            )
        except Exception as exc:
            if self._worker_is_cancelled():
                return
            message = redact_text(f"{type(exc).__name__}: {exc}", self.redactor)
            self._call_ui(self._append_log, f"build failed: {message}", _RED)
            self._call_ui(self._end_job, job_id)
            return
        if self._worker_is_cancelled():
            return
        summary = format_report_summary(report, self.redactor)
        self._call_ui(self._apply_report, report, summary)
        self._call_ui(self._end_job, job_id)

    def _apply_report(self, report: RunReport, summary: str) -> None:
        self.last_report = report
        color = _GREEN if report.status == "success" else (
            _YELLOW if report.status == "success_unverified" else _RED
        )
        self._append_log_block(summary, color)
        self._update_chrome()

    def _approve_threadsafe(self, approval: ApprovalRequest) -> bool:
        """Bridge the Orchestrator approval callback to the modal screen.

        Called from the build worker thread.  Returns ``True`` only after the
        user explicitly activates "Approve & Build"; Cancel/Esc/teardown all
        deny approval.
        """
        done = threading.Event()
        decision = {"approved": False}
        shown = {"ok": False}

        def handle(result: Optional[bool]) -> None:
            decision["approved"] = bool(result)
            done.set()

        def show_modal() -> None:
            try:
                self.push_screen(
                    BuildApprovalScreen(approval, redactor=self.redactor), handle
                )
                shown["ok"] = True
            except Exception:
                decision["approved"] = False
                done.set()

        self._call_ui_sync(show_modal)
        if not shown["ok"] and not done.is_set():
            # The UI thread is gone (shutdown); never approve implicitly.
            return False
        while not done.wait(0.05):
            try:
                worker = get_current_worker()
            except Exception:
                worker = None
            if worker is not None and getattr(worker, "is_cancelled", False):
                return False
        return decision["approved"]

    def _begin_job(self, job_id: int, label: str) -> None:
        if job_id < self._last_job_id:
            return
        if self._active_job_id is not None and job_id < self._active_job_id:
            return
        self._last_job_id = max(self._last_job_id, job_id)
        self._active_job_id = job_id
        self.worker_active = True
        self._worker_started = time.monotonic()
        self._worker_label = label
        self._last_activity = ""
        self._update_worker_widget()

    def _end_job(self, job_id: int) -> None:
        # A stale worker (cancelled/replaced by a newer job) must never clear
        # the active job's state or sidebar status.
        if job_id != self._active_job_id:
            return
        self.worker_active = False
        self._worker_started = None
        self._worker_label = ""
        self._active_job_id = None
        self._update_worker_widget()

    # ------------------------------------------------------------------
    # Live events / output
    # ------------------------------------------------------------------
    def _handle_event(self, event: ProgressEvent) -> None:
        if event.kind == KIND_STAGE_START:
            title = _STAGE_TITLES.get(event.stage, event.stage.upper())
            self._append_log("")
            self._append_log(f"\u2500\u2500 {title} \u2500\u2500", f"bold {_ACCENT}")
        elif event.kind in {KIND_WARNING, KIND_RETRY}:
            self._append_log(f"! {event.message}", f"bold {_YELLOW}")
        elif event.kind == KIND_DONE:
            self._append_log(event.message, f"bold {_GREEN}")
        elif event.kind == KIND_TASK_START:
            label = event.detail or "task"
            self._append_log(
                f"[{event.current}/{event.total}] {label}: {event.message}", _TEXT
            )
        elif event.kind == KIND_ATTEMPT:
            self._append_log(f"  {event.message}...", _MUTED)
        elif event.kind == KIND_VERIFICATION:
            self._append_log(
                f"  task {event.current}/{event.total}: running verification...", _ACCENT
            )
        elif event.kind == KIND_STATUS:
            self._append_log(f"  {event.message}", _MUTED)
        else:
            self._append_log(f"  {event.message}", _MUTED)

    def _handle_agent_output(self, stream_name: str, text: str) -> None:
        raw = text or ""
        clean = redact_text(raw, self.redactor)
        if self.verbose:
            for line in clean.splitlines():
                if line.strip():
                    self._append_log(f"  \u2502 {line}", _MUTED)
            return
        previous_activity = self._last_activity
        activity = activity_from_output(stream_name, raw)
        if activity:
            activity = redact_text(activity, self.redactor)
            if activity != self._last_activity:
                self._last_activity = activity
                self._append_log(f"  \u00b7 {activity}", _DIM)
        if "429" in clean and "429" not in previous_activity:
            hint = activity or "rate limit response"
            self._append_log(f"  ! rate-limit warning (429): {hint}", f"bold {_YELLOW}")


def run_tui(
    root: str | Path,
    console: Optional[Console] = None,
    *,
    verbose: bool = False,
    actions: Optional[TuiActions] = None,
) -> int:
    """Launch the interactive Textual app and return its exit code."""
    app = MeruTui(root, actions=actions, console=console, verbose=verbose)
    result = app.run()
    return int(result) if isinstance(result, int) else 0
