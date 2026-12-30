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
from typing import Callable, Optional

from meru import __version__
from meru.core.exceptions import MeruError
from meru.ui.console import Console
from meru.ui.live import truncate_line
from meru.workspace.git_utils import git_snapshot

MODES = ("plan", "build")

_SHORTCUTS = (
    "/agent",
    "/mode",
    "/doctor",
    "/scan",
    "/report",
    "/diff",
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
    ``/report``, ``/diff``, ``/clear``, ``/help``, ``/exit`` (``/quit`` is an
    alias).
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
    if name in {"doctor", "scan", "report", "diff", "clear"}:
        return Command("action", name)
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


def agent_rows(console: Console, agents: list) -> list[str]:
    """One compact row per verified adapter with a READY/MISSING badge."""
    rows: list[str] = []
    for info in agents:
        if not info.adapter_available:
            continue
        ready = bool(getattr(info, "usable", False))
        badge = console.paint("READY", "green") if ready else console.paint("MISSING", "yellow")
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

    adapters = agent_rows(console, agents)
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


def render_help(console: Console) -> None:
    console.section("LAUNCHER HELP")
    console.kv("/agent <opencode|copilot>", "switch the adapter for this session")
    console.kv("/mode <plan|build>", "choose what plain text does")
    console.kv("/doctor", "full environment diagnostics")
    console.kv("/scan", "regenerate .meru/REPO_MAP.md")
    console.kv("/report", "show the latest run report")
    console.kv("/diff", "show the redacted diff from the latest run")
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
    """Validate and apply ``/agent``. Returns False when the name is unusable."""
    from meru.adapters.registry import AgentRegistry
    from meru.core.exceptions import MeruError as _MeruError
    from meru.orchestration.executor import SubprocessRunner

    candidate = (name or "").strip().lower()
    if not candidate:
        console.warning(f"Current agent: {session.agent}. Usage: /agent <opencode|copilot>")
        return False
    registry = AgentRegistry(SubprocessRunner())
    try:
        registry.get_adapter(candidate)
    except _MeruError as exc:
        console.error(str(exc))
        return False
    session.agent = candidate
    console.success(f"Agent set to {candidate} (this session only).")
    return True


def run_action(session: Session, name: str, console: Console) -> int:
    """Run one of the read-mostly subcommands inside the launcher."""
    from meru import cli

    if name == "doctor":
        return cli.cmd_doctor(_namespace(session))
    if name == "scan":
        return cli.cmd_scan(_namespace(session))
    if name == "report":
        return cli.cmd_report(_namespace(session))
    if name == "diff":
        return cli.cmd_diff(_namespace(session))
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
            render_help(console)
            continue
        if command.kind == "agent":
            switch_agent(session, command.argument, console)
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
                run_action(session, command.value, console)
            except MeruError as exc:
                console.error(f"Error: {exc}")
            continue
        if command.kind == "text":
            try:
                run_text(session, command.value, console)
            except MeruError as exc:
                console.error(f"Error: {exc}")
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
