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
from meru.core.exceptions import MeruError
from meru.core.logger import configure_logging
from meru.core.models import ApprovalRequest, Plan
from meru.orchestration.executor import SubprocessRunner
from meru.orchestration.orchestrator import Orchestrator
from meru.orchestration.planner import generate_plan, load_plan, render_plan_markdown, save_plan
from meru.orchestration.verifier import detect_verification_commands
from meru.reporting.report_generator import ReportGenerator
from meru.workspace.context_builder import build_context
from meru.workspace.git_utils import git_snapshot
from meru.workspace.protection import Workspace
from meru.workspace.scanner import scan_repository, write_repo_map, write_scan_metadata


def _root(args: argparse.Namespace) -> Path:
    return Path(args.root).expanduser().resolve()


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

    print("Meru.ai Local Orchestrator - Doctor")
    print("=" * 44)
    print(f"Meru version: {__version__}")
    print(f"Python: {payload['python']['version']} ({payload['python']['executable']})")
    print(f"OS: {payload['os']['platform']}")
    print(f"Workspace: {root}")
    print(f"State dir: {payload['state_dir']} (config {'found' if payload['config_exists'] else 'not found'})")
    print(
        f"Git: {'repo' if git.is_repo else 'not a repo'}"
        + (f", branch={git.branch}, dirty={'yes' if git.dirty else 'no'}" if git.is_repo else "")
    )
    print(
        "Languages: "
        + (", ".join(f"{k} ({v})" for k, v in languages.items()) or "not detected")
    )
    print("Manifests: " + (", ".join(manifests) or "none"))
    print("Tests: " + (", ".join(tests[:8]) + (" ..." if len(tests) > 8 else "") or "none"))
    print("")
    print("Coding agents:")
    for agent in agents:
        if not agent.installed:
            if agent.adapter_available:
                print(f"  - {agent.name}: not installed")
            continue
        status = "usable" if agent.usable else "not usable"
        adapter = "verified adapter" if agent.adapter_available else "no verified adapter"
        print(
            f"  - {agent.name}: installed ({agent.version or 'version unknown'}), "
            f"auth={agent.auth_label()}, {adapter}, {status}"
        )
        if agent.notes:
            print(f"      {agent.notes}")
    if not any(agent.installed for agent in agents):
        print("  - No coding-agent CLI detected.")
    print("")
    if verification:
        print("Detected verification:")
        for item in verification:
            print(f"  - {item['description']}: {' '.join(item['command'])}")
    else:
        print("Detected verification: none (configure verification_commands in .meru/config.json)")
    if scan_error:
        print(f"Scan warning: {scan_error}")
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
    print(f"Config: {config_path} ({'created' if created else 'already exists, not overwritten'})")
    print(f"Repository map: {map_path}")
    print(f"Metadata: {meta_path}")
    print(f"Files mapped: {len(scan.files)}")
    print("Next: meru plan \"your task\" or meru build \"your task\"")
    return 0


def cmd_scan(args: argparse.Namespace) -> int:
    root = _root(args)
    config = _load_config(root, args)
    scan, map_path, meta_path = _write_scan_artifacts(root, config)
    if args.json:
        _print_json(scan.to_dict())
        return 0
    print(f"Repository: {scan.root}")
    print(f"Files mapped: {len(scan.files)} (excluded: {scan.excluded_count}, truncated: {scan.truncated})")
    print("Languages: " + (", ".join(f"{k} ({v})" for k, v in scan.languages.items()) or "none"))
    print(f"REPO_MAP.md: {map_path}")
    print(f"Metadata: {meta_path}")
    for note in scan.notes:
        print(f"Note: {note}")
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
    print(render_plan_markdown(plan))
    print(f"\nPlan written to: {md_path}")
    print(f"Structured plan: {json_path}")
    print("Review the plan before running: meru build \"...\" (or --plan-file)")
    return 0


# ---------------------------------------------------------------------------
# build
# ---------------------------------------------------------------------------


def _print_approval_request(approval: ApprovalRequest) -> None:
    print("")
    print("Planned execution")
    print("=" * 44)
    print(f"Agent: {approval.agent.name} ({approval.agent.executable or 'n/a'})")
    print(f"Auth: {approval.agent.auth_label()}")
    print(f"Workspace: {approval.workspace_root}")
    if approval.worktree:
        print(f"Isolated worktree: {approval.worktree.get('path')}")
        print(f"Worktree branch: {approval.worktree.get('branch')}")
    print("Tasks:")
    for task in approval.plan.tasks:
        print(f"  - {task.task_id} [{task.risk_level}] {task.description}")
    print("Verification:")
    if approval.verification_commands:
        for command in approval.verification_commands:
            print(f"  - {command.description}: {' '.join(command.argv)}")
    else:
        print("  - none detected (run will be unverified unless configured)")
    if approval.warnings:
        print("Warnings:")
        for warning in approval.warnings:
            print(f"  - {warning}")


def _interactive_approval(approval: ApprovalRequest) -> bool:
    _print_approval_request(approval)
    if not sys.stdin.isatty():
        print(
            "\nApproval is required but stdin is not interactive. "
            "Re-run with --yes after reviewing the plan.",
            file=sys.stderr,
        )
        return False
    answer = input("\nType 'yes' to approve execution, anything else to abort: ").strip().lower()
    return answer == "yes"


def cmd_build(args: argparse.Namespace) -> int:
    root = _root(args)
    request = (args.request or "").strip()
    if not request and args.plan_file:
        plan = load_plan(args.plan_file)
        request = plan.request
    if not request:
        print("Error: provide a task request or --plan-file.", file=sys.stderr)
        return 2

    config = _load_config(root, args)
    if args.dry_run:
        _, plan = _prepare_plan(root, request, args)
        print(render_plan_markdown(plan))
        print("\nDry run only: no approval requested and no code was executed.")
        return 0

    orchestrator = Orchestrator(root, config=config)
    if args.yes:
        def approve(_approval: ApprovalRequest) -> bool:
            _print_approval_request(_approval)
            print("\nApproval auto-granted by --yes.")
            return True
    else:
        approve = _interactive_approval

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
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    if args.json:
        _print_json(report.to_dict())
    else:
        print("")
        print(f"Run status: {report.status.upper()}")
        print(f"Run ID: {report.run_id}")
        print(f"Duration: {report.duration_seconds:.2f}s")
        if report.worktree and report.worktree.get("created"):
            print(f"Worktree: {report.worktree.get('path')} ({report.worktree.get('branch')})")
        print(f"Report: {Path(report.state_dir) / 'last_report.md'}")
        if report.errors:
            print("Errors:")
            for error in report.errors:
                print(f"  - {error}")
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
    config = MeruConfig.load(root)
    state = config.state_path(root)
    generator = ReportGenerator(state)
    if args.run:
        run_dir = state / "runs" / args.run
        markdown_path = run_dir / "report.md"
        json_path = run_dir / "report.json"
        if not markdown_path.is_file() and not json_path.is_file():
            print(f"Error: report '{args.run}' not found in {run_dir}", file=sys.stderr)
            return 1
        if args.json:
            print(json_path.read_text(encoding="utf-8") if json_path.is_file() else "{}")
        else:
            print(markdown_path.read_text(encoding="utf-8"))
        return 0
    if args.json:
        payload = generator.latest_json()
        if payload is None:
            print("No report found. Run meru build first.", file=sys.stderr)
            return 1
        _print_json(payload)
        return 0
    markdown = generator.latest_markdown()
    if markdown is None:
        print("No report found. Run meru build first.", file=sys.stderr)
        return 1
    print(markdown)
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
    parser.add_argument("--verbose", action="store_true", help="Verbose logging")
    sub = parser.add_subparsers(dest="command", required=True)

    doctor = sub.add_parser("doctor", help="Inspect Python, OS, agents, auth and project status")
    doctor.add_argument("--json", action="store_true")
    doctor.set_defaults(func=cmd_doctor)

    init = sub.add_parser("init", help="Create .meru/config.json and repository metadata")
    init.add_argument("--json", action="store_true")
    init.set_defaults(func=cmd_init)

    scan = sub.add_parser("scan", help="Generate .meru/REPO_MAP.md")
    scan.add_argument("--json", action="store_true")
    scan.add_argument("--context-chars", type=int, default=None)
    scan.set_defaults(func=cmd_scan)

    plan = sub.add_parser("plan", help="Generate .meru/PLAN.md without modifying source")
    plan.add_argument("request", help="Natural-language development request")
    plan.add_argument("--manual", action="store_true", help="Mark the plan as a manual template")
    plan.add_argument("--output", help="Additional path for the rendered PLAN.md")
    plan.add_argument("--context-chars", type=int, default=None)
    plan.add_argument("--json", action="store_true")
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
    build.add_argument("--json", action="store_true")
    build.set_defaults(func=cmd_build)

    report = sub.add_parser("report", help="Show the latest execution report")
    report.add_argument("--run", help="Show a specific run ID")
    report.add_argument("--json", action="store_true")
    report.set_defaults(func=cmd_report)
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    configure_logging(getattr(args, "verbose", False))
    try:
        return int(args.func(args))
    except KeyboardInterrupt:
        print("\nInterrupted.", file=sys.stderr)
        return 130
    except MeruError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
