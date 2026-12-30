"""Interactive home launcher for ``meru`` with no subcommand.

Design goals:

* Never hang a script: when stdout is not a TTY (or ``--json`` is used) the
  caller must fall back to ``--help`` instead of entering this loop.
* Keep dispatch pure and testable: :func:`parse_command` only classifies input,
  it never touches the terminal.
* Reuse the existing ``cmd_*`` handlers so slash commands behave exactly like
  the regular subcommands (same exit codes, same reports).
"""

from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Callable, Optional, Sequence

from meru import __version__
from meru.core.exceptions import MeruError
from meru.core.redaction import SecretRedactor, redact_text
from meru.ui.console import Console
from meru.ui.live import truncate_line
from meru.workspace.git_utils import git_snapshot

MODES = ("plan", "build")

_ACTION_COMMANDS = ("doctor", "scan", "report", "diff", "status", "apply", "clean")

_SHORTCUTS = (
    "/agent",
    "/mode",
    *("/" + name for name in _ACTION_COMMANDS),
    "/help",
    "/exit",
)

# 5x5 blocky bitmaps for the MERU wordmark ('#' = ink, '.' = space).
_GLYPHS = {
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

_WORDMARK = "MERU"


# ---------------------------------------------------------------------------
# Pure parsing (unit-testable without a terminal)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Command:
    """A classified line of launcher input."""

    kind: str  # text | agent | mode | action | exit | help | empty | unknown
    value: str = ""
    argument: str = ""


def parse_command(line: str) -> Command:
    """Classify one launcher input line.

    Supported slash commands: ``/agent``, ``/mode``, ``/doctor``, ``/scan``,
    ``/report``, ``/diff``, ``/status``, ``/apply``, ``/clean``, ``/clear``,
    ``/help``, ``/exit`` (``/quit`` is an alias).
    Anything not starting with ``/`` is free text for the active mode.
    """
    raw = (line or "").strip()
    if not raw:
        return Command("empty")
    if not raw.startswith("/"):
        return Command("text", raw)

    head, _, rest = raw.partition(" ")
    name = head[1:].strip().lower()
    argument = rest.strip()

    if name in {"exit", "quit"}:
        return Command("exit")
    if name == "help":
        return Command("help")
    if name in {"agent", "mode"}:
        return Command(name, argument, argument)
    if name == "clear" or name in _ACTION_COMMANDS:
        return Command("action", name, argument)
    return Command("unknown", name, argument)


# ---------------------------------------------------------------------------
# Session state
# ---------------------------------------------------------------------------


@dataclass
class Session:
    """Mutable per-launch state; nothing here is persisted to disk."""

    root: Path
    agent: str = "auto"
    mode: str = "plan"
    verbose: bool = False
    verify_command: str = ""

    def set_mode(self, value: str) -> bool:
        candidate = value.strip().lower()
        if candidate not in MODES:
            return False
        self.mode = candidate
        return True


# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------


def banner_lines(console: Console) -> list[str]:
    """Return the wordmark rows, ASCII-safe when the terminal cannot show blocks."""
    if console.ascii_only:
        top = "+" + "-" * (len(_WORDMARK) + 2) + "+"
        return [top, f"| {_WORDMARK} |", top]
    rows: list[str] = []
    for index in range(5):
        cells = []
        for letter in _WORDMARK:
            bitmap = _GLYPHS[letter][index]
            cells.append("".join("\u2588\u2588" if cell == "#" else "  " for cell in bitmap))
        rows.append("  ".join(cells))
    return rows


def safe_banner_lines(console: Console) -> list[str]:
    """Banner rows that are guaranteed encodable by the active stream.

    ``Console`` already forces ASCII when it detects a non-UTF stream, but a
    caller can construct a UTF-capable ``StringIO`` while the real process
    stdout is cp1252.  This guard keeps the launcher from crashing there.
    """
    rows = banner_lines(console)
    encodings = []
    for stream in (console.stream, sys.stdout):
        encoding = (getattr(stream, "encoding", "") or "").strip()
        if encoding:
            encodings.append(encoding)
    for encoding in encodings:
        try:
            for row in rows:
                row.encode(encoding)
        except (UnicodeEncodeError, LookupError):
            ascii_console = Console(
                stream=console.stream,
                error_stream=console.error_stream,
                verbose=console.verbose,
                force_color=False,
                ascii_only=True,
            )
            return banner_lines(ascii_console)
    return rows


def _agent_statuses(session: Session, agents: Sequence) -> dict[str, str]:
    from meru.adapters.pool import compute_agent_statuses, fallback_statuses

    try:
        return compute_agent_statuses(session.root, None, agents)
    except Exception:
        return fallback_statuses(agents)


def agent_rows(
    console: Console,
    agents: Sequence,
    statuses: Optional[dict[str, str]] = None,
) -> list[str]:
    """One compact row per verified adapter with a dynamic status badge."""
    from meru.adapters.pool import fallback_statuses, status_badge_color

    resolved = statuses if statuses is not None else fallback_statuses(agents)
    rows: list[str] = []
    for info in agents:
        if not getattr(info, "adapter_available", False):
            continue
        status = resolved.get(info.name)
        if not status:
            status = "READY" if getattr(info, "usable", False) else "MISSING"
        badge = console.paint(status, status_badge_color(status))
        version = getattr(info, "version", "") or "version unknown"
        rows.append(f"{info.name} {badge} {console.paint(version, 'dim')}")
    return rows


def render_home(
    console: Console,
    session: Session,
    agents: list,
    *,
    git=None,
) -> None:
    """Print the centred welcome screen: banner, metadata, prompt box, footer."""
    console.clear_screen()
    console.write()

    for line in safe_banner_lines(console):
        console.write(line)

    console.write()
    console.write(console.paint(f"Meru {__version__} {console.dot} local coding-agent orchestrator", "dim"))

    git = git if git is not None else git_snapshot(session.root)
    try:
        repo = session.root.expanduser().resolve().name or str(session.root)
    except (OSError, ValueError):
        repo = str(session.root)
    branch = git.branch if getattr(git, "is_repo", False) else "not a git repo"
    console.write(f"{console.paint('#', 'cyan')} repo   {repo} {console.dot} {branch}")

    adapters = agent_rows(console, agents, _agent_statuses(session, agents))
    if adapters:
        console.write(f"{console.paint('#', 'cyan')} agent  " + "  ".join(adapters))
    else:
        console.write(f"{console.paint('#', 'cyan')} agent  " + console.paint("none detected", "yellow"))

    # Prompt box with the active context.
    bar = console.vbar
    console.write()
    console.write(console.paint(bar + " " * 44, "cyan"))
    console.write(f"{console.paint(bar, 'cyan')} Mode    {console.paint(session.mode, 'green')}")
    console.write(f"{console.paint(bar, 'cyan')} Agent   {session.agent}")
    verify = session.verify_command or "auto-detect"
    verify_width = max(10, console.terminal_width() - 12)
    verify = truncate_line(verify, verify_width, ellipsis=console.ellipsis)
    console.write(f"{console.paint(bar, 'cyan')} Verify  {console.paint(verify, 'dim')}")
    console.write(console.paint(bar + " " * 44, "cyan"))
    console.write()
    console.write(console.paint(" ".join(_SHORTCUTS), "dim"))
    console.write(console.paint("Type a task, or /help for commands.", "dim"))


def render_help(
    console: Console,
    agent_names: Optional[Sequence[str]] = None,
) -> None:
    if agent_names is None:
        try:
            from meru.adapters.registry import AgentRegistry

            agent_names = AgentRegistry().adapter_names()
        except Exception:
            agent_names = []
    names = [str(name) for name in agent_names if name]
    usage = "|".join(names) if names else "agent"
    console.section("LAUNCHER HELP")
    console.kv(f"/agent <{usage}>", "switch the adapter for this session")
    console.kv("/agent on|off <name>", "enable or disable an agent in .meru/config.json")
    console.kv("/mode <plan|build>", "choose what plain text does")
    console.kv("/status", "show agent pool, policy and worktree status")
    console.kv("/doctor", "full environment diagnostics")
    console.kv("/scan", "regenerate .meru/REPO_MAP.md")
    console.kv("/report", "show the latest run report")
    console.kv("/diff", "show the redacted diff from the latest run")
    console.kv("/apply", "merge the latest run worktree into the current branch")
    console.kv("/clean", "remove Meru worktrees safely")
    console.kv("/clear", "redraw this screen")
    console.kv("/help", "show this help")
    console.kv("/exit", "leave the launcher (or Ctrl-D)")
    console.status("Plain text runs `meru plan` or `meru build` for the active mode.")


# ---------------------------------------------------------------------------
# Dispatch
# ---------------------------------------------------------------------------


def _namespace(session: Session, **overrides) -> SimpleNamespace:
    values = {
        "root": str(session.root),
        "json": False,
        "verbose": session.verbose,
        "timeout": None,
        "max_retries": None,
        "context_chars": None,
        "run": None,
        "stat": False,
        "yes": False,
        "keep_worktree": False,
        "all": False,
        "dry_run": False,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def _detect_agents(session: Session) -> list:
    from meru.adapters.registry import AgentRegistry
    from meru.config import MeruConfig
    from meru.orchestration.executor import SubprocessRunner

    config = MeruConfig.load(session.root)
    registry = AgentRegistry(SubprocessRunner(max_output_chars=config.max_output_chars))
    return registry.detect_all()


def _default_verify_command(session: Session) -> str:
    from meru.config import MeruConfig
    from meru.orchestration.verifier import detect_verification_commands
    from meru.workspace.protection import Workspace
    from meru.workspace.scanner import scan_repository

    try:
        config = MeruConfig.load(session.root)
        workspace = Workspace(session.root)
        scan = scan_repository(session.root, config)
        commands = detect_verification_commands(workspace, scan, config)
    except MeruError:
        return "auto-detect"
    if not commands:
        return "none detected"
    return " ".join(commands[0].argv)


def switch_agent(session: Session, name: str, console: Console) -> bool:
    """Validate and apply ``/agent`` or ``/agent on|off <name>``.

    Returns False when the request is rejected.  Disabled agents live in
    ``.meru/config.json`` and are fail-closed until re-enabled.
    """
    from meru.adapters.registry import AgentRegistry
    from meru.config import MeruConfig, set_agent_enabled
    from meru.core.exceptions import MeruError as _MeruError
    from meru.orchestration.executor import SubprocessRunner

    try:
        registry = AgentRegistry(SubprocessRunner())
        names = registry.adapter_names()
    except (MeruError, OSError) as exc:
        console.error(redact_text(str(exc), SecretRedactor()))
        return False
    usage = "|".join(names) if names else "agent"
    parts = (name or "").strip().split()
    if not parts:
        console.warning(f"Current agent: {session.agent}. Usage: /agent <{usage}>")
        return False
    head = parts[0].lower()
    if head in {"on", "off"}:
        if len(parts) != 2:
            console.error(f"Usage: /agent on|off <{usage}>")
            return False
        target = parts[1].lower()
        if target not in names:
            console.error(
                f"No verified adapter for '{target}'. Verified adapters: "
                + ", ".join(names)
            )
            return False
        try:
            set_agent_enabled(session.root, target, enabled=(head == "on"))
        except (_MeruError, OSError) as exc:
            console.error(redact_text(str(exc), SecretRedactor()))
            return False
        if head == "off" and session.agent.strip().lower() == target:
            session.agent = "auto"
        state = "enabled" if head == "on" else "disabled"
        console.success(f"Agent '{target}' {state} in .meru/config.json.")
        return True
    if len(parts) != 1:
        console.error(f"Usage: /agent <{usage}> or /agent on|off <{usage}>")
        return False
    candidate = head
    try:
        registry.get_adapter(candidate)
    except (_MeruError, OSError) as exc:
        console.error(redact_text(str(exc), SecretRedactor()))
        return False
    try:
        config = MeruConfig.load(session.root)
        disabled = {str(item).strip().lower() for item in config.disabled_agents}
    except (_MeruError, OSError) as exc:
        console.error(redact_text(str(exc), SecretRedactor()))
        return False
    if candidate in disabled:
        console.error(
            f"Agent '{candidate}' is disabled in .meru/config.json. "
            f"Enable with /agent on {candidate}."
        )
        return False
    session.agent = candidate
    console.success(f"Agent set to {candidate} (this session only).")
    return True


def _worktree_action_options(name: str, argument: str) -> dict:
    allowed = {
        "apply": {"--yes": "yes", "--keep-worktree": "keep_worktree"},
        "clean": {
            "--yes": "yes",
            "--dry-run": "dry_run",
            "--all": "all",
        },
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
                raise MeruError(f"{token} requires a run ID")
            options["run"] = tokens[index + 1]
            index += 1
        else:
            raise MeruError(f"Unknown option for /{name}: {token}")
        index += 1
    return options


def run_action(session: Session, name: str, console: Console, argument: str = "") -> int:
    """Run one of the subcommands inside the launcher."""
    from meru import cli

    if name == "doctor":
        return cli.cmd_doctor(_namespace(session))
    if name == "scan":
        return cli.cmd_scan(_namespace(session))
    if name == "report":
        return cli.cmd_report(_namespace(session))
    if name == "diff":
        return cli.cmd_diff(_namespace(session))
    if name == "status":
        return cli.cmd_status(_namespace(session))
    if name in {"apply", "clean"}:
        options = _worktree_action_options(name, argument)
        namespace = _namespace(session, **options)
        return cli.cmd_apply(namespace) if name == "apply" else cli.cmd_clean(namespace)
    return 0


def run_text(session: Session, text: str, console: Console) -> int:
    """Run free text through the active mode (plan or build)."""
    from meru import cli

    if session.mode == "build":
        args = _namespace(
            session,
            request=text,
            yes=False,
            agent=None if session.agent == "auto" else session.agent,
            plan_file=None,
            manual_plan=False,
            no_verify=False,
            no_worktree=False,
            allow_dirty=False,
            dry_run=False,
        )
        # ``build`` keeps the explicit approval prompt; never auto-approve here.
        return cli.cmd_build(args)

    args = _namespace(session, request=text, manual=False, output=None)
    return cli.cmd_plan(args)


# ---------------------------------------------------------------------------
# Loop
# ---------------------------------------------------------------------------


def run_launcher(
    root: Path,
    console: Console,
    *,
    input_func: Optional[Callable[[str], str]] = None,
    agents: Optional[list] = None,
) -> int:
    """Interactive shell. Returns a process exit code (always 0 on clean exit)."""
    session = Session(root=Path(root).expanduser().resolve(), verbose=console.verbose)
    read = input_func or input

    detected = agents if agents is not None else _detect_agents(session)
    session.verify_command = _default_verify_command(session)

    def redraw() -> None:
        render_home(console, session, detected)

    redraw()

    while True:
        try:
            line = read(f"\n{console.paint('meru', 'green')} {console.paint('>', 'dim')} ")
        except (EOFError, KeyboardInterrupt):
            console.write()
            console.status("Bye.")
            return 0

        command = parse_command(line)

        if command.kind == "empty":
            continue
        if command.kind == "exit":
            console.status("Bye.")
            return 0
        if command.kind == "help":
            names = [
                info.name
                for info in detected
                if getattr(info, "adapter_available", False)
            ]
            render_help(console, names or None)
            continue
        if command.kind == "agent":
            try:
                switch_agent(session, command.argument, console)
            except (MeruError, OSError) as exc:
                console.error(
                    "Error: " + redact_text(str(exc), SecretRedactor())
                )
            continue
        if command.kind == "mode":
            if not command.argument:
                console.warning(f"Current mode: {session.mode}. Usage: /mode <plan|build>")
            elif session.set_mode(command.argument):
                console.success(f"Mode set to {session.mode}.")
            else:
                console.error(f"Unknown mode '{command.argument}'. Use plan or build.")
            continue
        if command.kind == "unknown":
            console.warning(f"Unknown command '/{command.value}'. Try /help.")
            continue
        if command.kind == "action":
            if command.value == "clear":
                redraw()
                continue
            try:
                run_action(session, command.value, console, command.argument)
            except MeruError as exc:
                console.error(
                    "Error: " + redact_text(str(exc), SecretRedactor())
                )
            continue
        if command.kind == "text":
            try:
                run_text(session, command.value, console)
            except MeruError as exc:
                console.error(
                    "Error: " + redact_text(str(exc), SecretRedactor())
                )
            except KeyboardInterrupt:
                console.error("Interrupted.")
            continue

    return 0


def should_launch(args, stdin=None, stdout=None) -> bool:
    """True only for an interactive TTY invocation with no subcommand."""
    stdin = stdin or sys.stdin
    stdout = stdout or sys.stdout
    if getattr(args, "command", None) is not None:
        return False
    if getattr(args, "json", False):
        return False
    try:
        if not stdout.isatty():
            return False
    except (AttributeError, OSError, ValueError):
        return False
    try:
        return bool(stdin.isatty())
    except (AttributeError, OSError, ValueError):
        return False
