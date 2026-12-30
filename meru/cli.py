"""Command-line interface for the Meru local coding-agent orchestrator."""

from __future__ import annotations

import argparse
import json
import platform
import sys
from pathlib import Path
from typing import Any, Optional

from meru import __version__
from meru.adapters.registry import AgentRegistry
from meru.config import MeruConfig, save_default_config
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
from meru.core.logger import configure_logging
from meru.core.models import ApprovalRequest, Plan
from meru.core.redaction import SecretRedactor, redact_text
from meru.orchestration.executor import SubprocessRunner
from meru.orchestration.orchestrator import Orchestrator
from meru.orchestration.planner import generate_plan, load_plan, render_plan_markdown, save_plan
from meru.orchestration.verifier import detect_verification_commands
from meru.reporting.diff_view import (
    RunPathError,
    collect_run_diff,
    validate_run_directory,
)
from meru.reporting.report_generator import ReportGenerator, _redact_value
from meru.ui import Console, LiveStatus, activity_from_output, summary_rows
from meru.workspace.context_builder import build_context
from meru.workspace.git_utils import git_snapshot
from meru.workspace.protection import Workspace
from meru.workspace.scanner import scan_repository, write_repo_map, write_scan_metadata

_STAGE_TITLES = {
    STAGE_PREPARE: "PREPARE",
    STAGE_PLAN: "PLAN & APPROVAL",
    STAGE_EXECUTE: "EXECUTE & VERIFY",
}

_STAGE_STATUS = {
    STAGE_PREPARE: "Preparing workspace",
    STAGE_PLAN: "Building execution plan",
    STAGE_EXECUTE: "Executing tasks",
}


def _root(args: argparse.Namespace) -> Path:
    return Path(args.root).expanduser().resolve()


def _console(args: argparse.Namespace) -> Console:
    return Console(verbose=getattr(args, "verbose", False))


def _print_json(payload: Any) -> None:
    print(json.dumps(payload, indent=2, ensure_ascii=False))


def _load_config(root: Path, args: argparse.Namespace) -> MeruConfig:
    config = MeruConfig.load(root)
    if getattr(args, "timeout", None):
        config.agent_timeout_seconds = max(1, int(args.timeout))
    if getattr(args, "max_retries", None) is not None:
        config.max_retries = max(0, min(2, int(args.max_retries)))
    if getattr(args, "context_chars", None):
        config.max_context_chars = max(1000, int(args.context_chars))
    return config


# ---------------------------------------------------------------------------
# doctor
# ---------------------------------------------------------------------------


def cmd_doctor(args: argparse.Namespace) -> int:
    root = _root(args)
    console = _console(args)
    config = MeruConfig.load(root)
    registry = AgentRegistry(SubprocessRunner(max_output_chars=config.max_output_chars))
    agents = registry.detect_all()
    git = git_snapshot(root)
    scan_error = ""
    verification = []
    languages: dict[str, int] = {}
    manifests: list[str] = []
    tests: list[str] = []
    try:
        workspace = Workspace(root)
        scan = scan_repository(root, config)
        languages = scan.languages
        manifests = scan.manifests
        tests = scan.tests
        verification = [
            {
                "command": c.argv,
                "description": c.description,
                "source": c.source,
            }
            for c in detect_verification_commands(workspace, scan, config)
        ]
    except MeruError as exc:
        scan_error = str(exc)

    payload = {
        "meru_version": __version__,
        "python": {
            "version": sys.version.split()[0],
            "executable": sys.executable,
        },
        "os": {
            "platform": platform.platform(),
            "system": platform.system(),
            "release": platform.release(),
        },
        "root": str(root),
        "state_dir": str(config.state_path(root)),
        "config_file": str(config.state_path(root) / "config.json"),
        "config_exists": (config.state_path(root) / "config.json").is_file(),
        "git": git.to_dict(),
        "project": {
            "languages": languages,
            "manifests": manifests,
            "tests": tests,
            "verification_commands": verification,
            "scan_error": scan_error,
        },
        "agents": [agent.to_dict() for agent in agents],
        "usable_agents": [agent.name for agent in agents if agent.usable],
    }
    if args.json:
        _print_json(payload)
        return 0

    console.section("MERU DOCTOR")
    console.kv("Meru version", __version__)
    console.kv("Python", f"{payload['python']['version']} ({payload['python']['executable']})")
    console.kv("OS", payload["os"]["platform"])
    console.kv("Workspace", str(root))
    console.kv("State dir", f"{payload['state_dir']} (config {'found' if payload['config_exists'] else 'not found'})")
    console.kv(
        "Git",
        ("repo" if git.is_repo else "not a repo")
        + (f", branch={git.branch}, dirty={'yes' if git.dirty else 'no'}" if git.is_repo else ""),
    )
    console.kv("Languages", ", ".join(f"{k} ({v})" for k, v in languages.items()) or "not detected")
    console.kv("Manifests", ", ".join(manifests) or "none")
    console.kv("Tests", ", ".join(tests[:8]) + (" ..." if len(tests) > 8 else "") if tests else "none")

    console.section("CODING AGENTS")
    for agent in agents:
        if not agent.installed:
            if agent.adapter_available:
                console.step(f"{agent.name}: not installed")
            continue
        status = "usable" if agent.usable else "not usable"
        adapter = "verified adapter" if agent.adapter_available else "no verified adapter"
        console.step(
            f"{agent.name}: installed ({agent.version or 'version unknown'}), "
            f"auth={agent.auth_label()}, {adapter}, {status}"
        )
        if agent.notes:
            console.status(f"    {agent.notes}")
    if not any(agent.installed for agent in agents):
        console.step("No coding-agent CLI detected.")

    console.section("VERIFICATION")
    if verification:
        for item in verification:
            console.step(f"{item['description']}: {' '.join(item['command'])}")
    else:
        console.status("None detected (configure verification_commands in .meru/config.json)")
    if scan_error:
        console.warning(f"Scan warning: {scan_error}")
    return 0


# ---------------------------------------------------------------------------
# init / scan / plan
# ---------------------------------------------------------------------------


def _write_scan_artifacts(root: Path, config: MeruConfig):
    scan = scan_repository(root, config)
    state = config.state_path(root)
    state.mkdir(parents=True, exist_ok=True)
    map_path = write_repo_map(scan, state / "REPO_MAP.md")
    meta_path = write_scan_metadata(scan, state / "repo_metadata.json")
    return scan, map_path, meta_path


def cmd_init(args: argparse.Namespace) -> int:
    root = _root(args)
    console = _console(args)
    config_path, created = save_default_config(root)
    config = MeruConfig.load(root)
    scan, map_path, meta_path = _write_scan_artifacts(root, config)
    if args.json:
        _print_json(
            {
                "config": str(config_path),
                "config_created": created,
                "repo_map": str(map_path),
                "metadata": str(meta_path),
                "files_mapped": len(scan.files),
            }
        )
        return 0
    console.section("INITIALIZE")
    console.kv("Config", f"{config_path} ({'created' if created else 'already exists, not overwritten'})")
    console.kv("Repository map", str(map_path))
    console.kv("Metadata", str(meta_path))
    console.kv("Files mapped", str(len(scan.files)))
    console.status('Next: meru plan "your task" or meru build "your task"')
    return 0


def cmd_scan(args: argparse.Namespace) -> int:
    root = _root(args)
    console = _console(args)
    config = _load_config(root, args)
    # A repository scan is in-process but can still take seconds on big trees;
    # the live line keeps the terminal responsive and visibly alive.
    live = LiveStatus(console, enabled=False if getattr(args, "json", False) else None)
    live.start("Scanning repository")
    try:
        scan, map_path, meta_path = _write_scan_artifacts(root, config)
    finally:
        live.stop()
    if args.json:
        _print_json(scan.to_dict())
        return 0
    console.section("SCAN")
    console.kv("Repository", str(scan.root))
    console.kv(
        "Files mapped",
        f"{len(scan.files)} (excluded: {scan.excluded_count}, truncated: {'yes' if scan.truncated else 'no'})",
    )
    console.kv("Languages", ", ".join(f"{k} ({v})" for k, v in scan.languages.items()) or "none")
    console.kv("REPO_MAP.md", str(map_path))
    console.kv("Metadata", str(meta_path))
    for note in scan.notes:
        console.status(f"Note: {note}")
    return 0


def _prepare_plan(root: Path, request: str, args: argparse.Namespace):
    config = _load_config(root, args)
    workspace = Workspace(root)
    scan = scan_repository(root, config)
    context = build_context(workspace, scan, request, config)
    plan = generate_plan(
        request,
        scan,
        context,
        manual=getattr(args, "manual", False),
        max_tasks=config.max_tasks,
    )
    return config, plan


def cmd_plan(args: argparse.Namespace) -> int:
    root = _root(args)
    console = _console(args)
    config, plan = _prepare_plan(root, args.request, args)
    state = config.state_path(root)
    md_path, json_path = save_plan(plan, state)
    if getattr(args, "output", None):
        output = Path(args.output).expanduser()
        if not output.is_absolute():
            output = Path.cwd() / output
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(render_plan_markdown(plan), encoding="utf-8")
        md_path = output.resolve()
    if args.json:
        _print_json({"plan": plan.to_dict(), "markdown": str(md_path), "json": str(json_path)})
        return 0
    console.section("PLAN")
    console.write(render_plan_markdown(plan))
    console.kv("Plan written to", str(md_path))
    console.kv("Structured plan", str(json_path))
    console.status('Review the plan before running: meru build "..." (or --plan-file)')
    return 0


# ---------------------------------------------------------------------------
# build
# ---------------------------------------------------------------------------


def _print_approval_request(approval: ApprovalRequest, console: Console) -> None:
    # The PLAN & APPROVAL section header is already printed by the event
    # renderer, so only the approval details are added here.
    console.write()
    console.write(console.paint("Approval required", "yellow"))
    console.kv("Agent", f"{approval.agent.name} ({approval.agent.executable or 'n/a'})")
    console.kv("Auth", approval.agent.auth_label())
    console.kv("Workspace", approval.workspace_root)
    if approval.worktree:
        console.kv("Isolated worktree", str(approval.worktree.get("path")))
        console.kv("Worktree branch", str(approval.worktree.get("branch")))
    console.write("Tasks:")
    for task in approval.plan.tasks:
        console.step(f"{task.task_id} [{task.risk_level}] {task.description}")
    console.write("Verification:")
    if approval.verification_commands:
        for command in approval.verification_commands:
            console.step(f"{command.description}: {' '.join(command.argv)}")
    else:
        console.warning("none detected (run will be unverified unless configured)")
    if approval.warnings:
        console.write("Warnings:")
        for warning in approval.warnings:
            console.warning(f"  - {warning}")


def _ask_approval(console: Console) -> bool:
    if not sys.stdin.isatty():
        console.error(
            "Approval is required but stdin is not interactive. "
            "Re-run with --yes after reviewing the plan."
        )
        return False
    try:
        answer = input("\nType 'yes' to approve execution, anything else to abort: ").strip().lower()
    except EOFError:
        return False
    return answer == "yes"


def _render_event(event: ProgressEvent, console: Console, live: LiveStatus) -> None:
    if event.kind == KIND_STAGE_START:
        live.stop()
        live.set_activity("")
        console.section(_STAGE_TITLES.get(event.stage, event.stage.upper()))
        live.start(_STAGE_STATUS.get(event.stage, event.message))
    elif event.kind == KIND_TASK_START:
        live.update(f"Executing task {event.current}/{event.total}: {event.message}")
    elif event.kind == KIND_ATTEMPT:
        # A new attempt means the previous activity summary is stale.
        live.set_activity("")
        live.update(f"{event.message}...")
    elif event.kind == KIND_VERIFICATION:
        live.set_activity("")
        live.update(f"Task {event.current}/{event.total}: running verification...")
    elif event.kind == KIND_RETRY:
        live.stop()
        console.warning(event.message)
        live.start(event.message)
    elif event.kind == KIND_WARNING:
        live.stop()
        console.warning(event.message)
        live.start("Continuing...")
    elif event.kind == KIND_STATUS:
        live.update(event.message)
    elif event.kind == KIND_DONE:
        live.stop()


def _print_report_notes(report, console: Console) -> None:
    if report.warnings:
        console.section("WARNINGS")
        for warning in report.warnings:
            console.warning(f"- {warning}")
    if report.errors:
        console.section("ERRORS")
        for error in report.errors:
            console.error(f"- {error}")
    if report.manual_work:
        console.section("NEXT STEPS")
        for item in report.manual_work:
            console.step(item)


def cmd_build(args: argparse.Namespace) -> int:
    root = _root(args)
    console = _console(args)
    request = (args.request or "").strip()
    if not request and args.plan_file:
        plan = load_plan(args.plan_file)
        request = plan.request
    if not request:
        console.error("Error: provide a task request or --plan-file.")
        return 2

    config = _load_config(root, args)
    if args.dry_run:
        _, plan = _prepare_plan(root, request, args)
        console.section("PLAN")
        console.write(render_plan_markdown(plan))
        console.warning("Dry run only: no approval requested and no code was executed.")
        return 0

    json_mode = bool(args.json)
    live = LiveStatus(console, enabled=False if (json_mode or args.verbose) else None)

    def on_event(event: ProgressEvent) -> None:
        if json_mode:
            return
        _render_event(event, console, live)

    def on_agent_output(stream_name: str, text: str) -> None:
        if json_mode:
            return
        if args.verbose:
            # Verbose keeps the raw stream (no in-place overwrite).
            console.agent_output(stream_name, text)
            return
        activity = activity_from_output(stream_name, text)
        if activity:
            live.set_activity(activity)

    orchestrator = Orchestrator(
        root,
        config=config,
        on_event=on_event,
        agent_output=on_agent_output,
    )

    def approve(approval: ApprovalRequest) -> bool:
        live.stop()
        if json_mode:
            return True if args.yes else _ask_approval(console)
        _print_approval_request(approval, console)
        if args.yes:
            console.status("Approval auto-granted by --yes.")
            return True
        return _ask_approval(console)

    try:
        report = orchestrator.run(
            request,
            approve=approve,
            agent_name=args.agent,
            plan_path=args.plan_file,
            no_verify=args.no_verify,
            no_worktree=args.no_worktree,
            allow_dirty=args.allow_dirty,
            manual_plan=args.manual_plan,
        )
    except MeruError as exc:
        console.error(f"Error: {exc}")
        return 1
    finally:
        live.stop()

    if json_mode:
        _print_json(_redact_value(report.to_dict(), SecretRedactor()))
    else:
        console.section("SUMMARY")
        for label, value, color in summary_rows(report):
            console.kv(label, value, color=color)
        _print_report_notes(report, console)
    return {
        "success": 0,
        "success_unverified": 0,
        "failed": 1,
        "aborted": 2,
        "blocked": 3,
    }.get(report.status, 1)


# ---------------------------------------------------------------------------
# report
# ---------------------------------------------------------------------------


def cmd_report(args: argparse.Namespace) -> int:
    root = _root(args)
    console = _console(args)
    config = MeruConfig.load(root)
    state = config.state_path(root)
    generator = ReportGenerator(state)
    if args.run:
        try:
            run_dir = validate_run_directory(root, config, args.run)
        except RunPathError as exc:
            console.error("Error: " + redact_text(str(exc), SecretRedactor()))
            return 1
        markdown_path = run_dir / "report.md"
        json_path = run_dir / "report.json"
        try:
            for candidate in (markdown_path, json_path):
                if candidate.is_symlink():
                    console.error("Error: report path escapes the run directory.")
                    return 1
                if candidate.exists():
                    candidate.resolve().relative_to(run_dir)
        except (OSError, ValueError):
            console.error("Error: report path escapes the run directory.")
            return 1
        if not markdown_path.is_file() and not json_path.is_file():
            console.error(f"Error: report '{args.run}' not found in {run_dir}")
            return 1
        try:
            if args.json:
                print(json_path.read_text(encoding="utf-8") if json_path.is_file() else "{}")
            else:
                console.write(markdown_path.read_text(encoding="utf-8"))
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            console.error("Error: " + redact_text(str(exc), SecretRedactor()))
            return 1
        return 0
    if args.json:
        payload = generator.latest_json()
        if payload is None:
            console.error("No report found. Run meru build first.")
            return 1
        _print_json(payload)
        return 0
    markdown = generator.latest_markdown()
    if markdown is None:
        console.error("No report found. Run meru build first.")
        return 1
    console.write(markdown)
    return 0


# ---------------------------------------------------------------------------
# diff
# ---------------------------------------------------------------------------


def cmd_diff(args: argparse.Namespace) -> int:
    root = _root(args)
    console = _console(args)
    run_id = getattr(args, "run", None)
    config = MeruConfig.load(root)
    if run_id is not None:
        try:
            validate_run_directory(root, config, run_id)
        except RunPathError as exc:
            console.error("Error: " + redact_text(str(exc), SecretRedactor()))
            return 1

    payload = collect_run_diff(root, run_id=run_id, stat=bool(getattr(args, "stat", False)))
    if getattr(args, "json", False):
        _print_json(payload)
        return 0 if payload.get("ok") else 1

    if not payload.get("ok"):
        message = str(payload.get("message") or payload.get("error") or "diff unavailable")
        console.error("Error: " + redact_text(message, SecretRedactor()))
        return 1

    console.section("DIFF")
    console.kv("Run", str(payload.get("run_id") or ""))
    mode = "worktree" if payload.get("is_worktree") else "in-place"
    console.kv("Workspace", f"{payload.get('workspace_root')} ({mode})")
    if getattr(args, "stat", False):
        console.write(str(payload.get("stat") or "No uncommitted changes."))
    else:
        status = str(payload.get("status") or "")
        if status:
            console.write("Status:")
            console.write(status)
            console.write()
        console.write(str(payload.get("diff") or "No uncommitted changes."))
    return 0


# ---------------------------------------------------------------------------
# parser
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="meru",
        description="Meru.ai local coding-agent orchestrator (POC)",
    )
    parser.add_argument("--version", action="version", version=f"meru {__version__}")
    parser.add_argument("--root", default=".", help="Repository/workspace root (default: .)")
    parser.add_argument("--verbose", action="store_true", help="Verbose logging and agent output")
    parser.add_argument(
        "--no-tui",
        action="store_true",
        help="Force the built-in (stdlib) interactive launcher instead of the Textual TUI",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Machine-readable output where supported (disables the interactive UI)",
    )
    sub = parser.add_subparsers(dest="command", required=False)

    doctor = sub.add_parser("doctor", help="Inspect Python, OS, agents, auth and project status")
    doctor.add_argument("--json", action="store_true", default=argparse.SUPPRESS)
    doctor.set_defaults(func=cmd_doctor)

    init = sub.add_parser("init", help="Create .meru/config.json and repository metadata")
    init.add_argument("--json", action="store_true", default=argparse.SUPPRESS)
    init.set_defaults(func=cmd_init)

    scan = sub.add_parser("scan", help="Generate .meru/REPO_MAP.md")
    scan.add_argument("--json", action="store_true", default=argparse.SUPPRESS)
    scan.add_argument("--context-chars", type=int, default=None)
    scan.set_defaults(func=cmd_scan)

    plan = sub.add_parser("plan", help="Generate .meru/PLAN.md without modifying source")
    plan.add_argument("request", help="Natural-language development request")
    plan.add_argument("--manual", action="store_true", help="Mark the plan as a manual template")
    plan.add_argument("--output", help="Additional path for the rendered PLAN.md")
    plan.add_argument("--context-chars", type=int, default=None)
    plan.add_argument("--json", action="store_true", default=argparse.SUPPRESS)
    plan.set_defaults(func=cmd_plan)

    build = sub.add_parser("build", help="Plan, approve, execute and verify a task")
    build.add_argument("request", nargs="?", help="Natural-language development request")
    build.add_argument("--yes", action="store_true", help="Approve without an interactive prompt")
    build.add_argument("--agent", help="Explicit agent name (opencode, copilot)")
    build.add_argument("--plan-file", help="Use a reviewed plan JSON instead of generating one")
    build.add_argument("--manual-plan", action="store_true", help="Label a generated plan as manual")
    build.add_argument("--no-verify", action="store_true", help="Skip project verification")
    build.add_argument("--no-worktree", action="store_true", help="Run in the current checkout")
    build.add_argument(
        "--allow-dirty",
        action="store_true",
        help="Allow in-place execution when uncommitted changes exist",
    )
    build.add_argument("--timeout", type=int, default=None, help="Agent timeout in seconds")
    build.add_argument("--max-retries", type=int, default=None, help="0-2 retries after first attempt")
    build.add_argument("--context-chars", type=int, default=None)
    build.add_argument("--dry-run", action="store_true", help="Generate and show the plan only")
    build.add_argument("--json", action="store_true", default=argparse.SUPPRESS)
    build.set_defaults(func=cmd_build)

    report = sub.add_parser("report", help="Show the latest execution report")
    report.add_argument("--run", help="Show a specific run ID")
    report.add_argument("--json", action="store_true", default=argparse.SUPPRESS)
    report.set_defaults(func=cmd_report)

    diff = sub.add_parser(
        "diff",
        help="Show the redacted uncommitted diff for the latest or selected run",
    )
    diff.add_argument("--run", help="Show the diff for a specific run ID")
    diff.add_argument(
        "--stat",
        action="store_true",
        help="Show the diff stat summary instead of the full patch",
    )
    diff.add_argument("--json", action="store_true", default=argparse.SUPPRESS)
    diff.set_defaults(func=cmd_diff)
    return parser


def _import_tui():
    """Lazily import the optional Textual UI.

    Keeping this inside a function guarantees that none of the core
    subcommands (doctor, init, scan, plan, build, report, diff) ever import
    ``textual``.  Raises ``ImportError`` when the optional extra is absent.
    """
    import importlib

    return importlib.import_module("meru.ui.tui")


def _launch_interactive(root: Path, console: Console, args: argparse.Namespace) -> int:
    """Run the Textual TUI when available; otherwise use the stdlib launcher."""
    from meru.ui.launcher import run_launcher

    if not getattr(args, "no_tui", False):
        try:
            tui = _import_tui()
        except ImportError:
            tui = None
        if tui is not None:
            try:
                result = tui.run_tui(
                    root, console, verbose=bool(getattr(args, "verbose", False))
                )
                return int(result or 0)
            except ImportError:
                pass
    return run_launcher(root, console)


def main(argv: Optional[list[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    configure_logging(getattr(args, "verbose", False))
    console = _console(args)

    # No subcommand: interactive TUI/launcher on a TTY, otherwise plain help.
    # Scripts, pipes, CI, and --json must never enter the interactive loop.
    from meru.ui.launcher import should_launch

    if getattr(args, "command", None) is None:
        if not should_launch(args):
            parser.print_help()
            return 0
        try:
            return _launch_interactive(_root(args), console, args)
        except KeyboardInterrupt:
            console.error("\nInterrupted.")
            return 130

    try:
        return int(args.func(args))
    except KeyboardInterrupt:
        console.error("\nInterrupted.")
        return 130
    except MeruError as exc:
        console.error(f"Error: {exc}")
        return 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
