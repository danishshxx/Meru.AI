"""Adapter for the verified ``cmdc`` (Command Code) non-interactive CLI.

Local verification basis (``cmdc --version`` / ``cmdc --help``, Command Code
v1.100.3):

* ``-p, --print [query]`` runs in non-interactive mode, prints the response and
  exits.
* ``--output-format <text|json>`` selects text or NDJSON output.
* ``--max-turns <number>`` caps conversation turns in ``-p`` mode.
* ``--permission-mode <default|plan|accept-edits|yolo|dont-ask>`` and
  ``--accept-edits`` control file editing/command permissions.
* ``--no-session`` avoids persisting Sessions; ``--skip-onboarding`` avoids
  interactive first-run onboarding; ``--safe-mode`` disables extensions.

Meru never defaults to ``--yolo``.  Prompts are delivered over stdin instead of
argv so Windows npm shims cannot truncate multi-line input and the prompt does
not appear in the process list.
"""

from __future__ import annotations

import subprocess
import time
from pathlib import Path
from typing import Any

from meru.adapters.base import AgentAdapter, AgentOptions
from meru.core.models import AgentCapabilities, AgentExecutionResult, AgentInfo
from meru.orchestration.executor import safe_subprocess_env
from meru.orchestration.rate_limit import detect_rate_limit


class CmdcAdapter(AgentAdapter):
    name = "cmdc"
    executable_names = ("cmdc",)

    def capabilities(self) -> AgentCapabilities:
        return AgentCapabilities(
            non_interactive=True,
            text_output=True,
            json_output=True,
            file_editing=True,
            working_directory=True,
            permission_control=True,
            exit_codes=True,
            session_continuation=False,
            auth_check=False,
            notes=(
                "Verified locally with cmdc 1.100.3: `-p/--print` runs headless and "
                "`--output-format text|json` emits text or NDJSON. Meru runs with "
                "`--no-session`, `--safe-mode`, `--permission-mode accept-edits` "
                "unless shell execution is explicitly enabled, and delivers the "
                "prompt over stdin rather than argv."
            ),
        )

    def _auth_status(self) -> str:
        # Environment API keys are intentionally stripped by safe_subprocess_env,
        # so they cannot be trusted as proof that the child CLI is authenticated.
        home = Path.home() / ".commandcode"
        try:
            exists = home.is_dir()
        except OSError:
            exists = False
        if exists:
            # Meru does not inspect credential stores or config secrets.
            return "unknown"
        return "not_configured"

    def detect(self) -> AgentInfo:
        executable = self.find_executable(self.executable_names)
        if not executable:
            return AgentInfo(
                name=self.name,
                installed=False,
                auth_status="not_checked",
                capabilities=self.capabilities(),
                adapter_available=True,
                notes="cmdc executable not found on PATH.",
            )
        return AgentInfo(
            name=self.name,
            executable=executable,
            installed=True,
            version=self.read_version(executable),
            auth_status=self._auth_status(),
            capabilities=self.capabilities(),
            adapter_available=True,
            notes=(
                "Headless mode verified locally (cmdc -p --output-format text). "
                "Authentication is only confirmed by a real run."
            ),
        )

    def build_command(self, prompt: str, workspace: Path, options: AgentOptions) -> list[str]:
        executable = self.find_executable(self.executable_names) or "cmdc"
        # The prompt is delivered over stdin; ``--print`` is passed without a
        # query argument so nothing user-authored appears in the process list.
        argv = [
            executable,
            "--print",
            "--output-format",
            "text",
            "--no-session",
            "--no-auto-update",
            "--skip-onboarding",
            "--safe-mode",
            "--permission-mode",
            "accept-edits",
        ]
        if options.allow_shell:
            # Never the default; explicit user configuration only.
            argv.extend(["--yolo"])
        return argv

    def execute(self, prompt: str, workspace: Path, options: AgentOptions) -> AgentExecutionResult:
        executable = self.find_executable(self.executable_names)
        if not executable:
            return AgentExecutionResult(
                agent=self.name,
                ok=False,
                exit_code=None,
                error="cmdc executable not found on PATH.",
            )
        workspace = workspace.resolve()
        argv = self.build_command(prompt, workspace, options)
        started = time.monotonic()
        result = self.runner.run(
            argv,
            workspace,
            timeout=options.timeout_seconds,
            execution_id=options.run_id or f"cmdc-{int(started)}",
            input_text=prompt,
            on_output=options.on_output,
        )
        stderr_lower = result.stderr.lower()
        policy_notes: list[str] = []
        rate_limit = detect_rate_limit(result.stderr, result.stdout, result.error)
        if rate_limit:
            policy_notes.append(rate_limit)
        if "permission denied" in stderr_lower or "not permitted" in stderr_lower:
            policy_notes.append("cmdc reported a denied tool permission; see stderr.")
        ok = result.exit_code == 0 and not result.timed_out
        return AgentExecutionResult(
            agent=self.name,
            ok=ok,
            exit_code=result.exit_code,
            stdout=result.stdout,
            stderr=result.stderr,
            duration_seconds=result.duration_seconds,
            timed_out=result.timed_out,
            error=result.error,
            final_output=result.stdout.strip(),
            usage=None,
            command_display=result.command_display,
            policy_notes=policy_notes,
        )


def probe_help(executable: str) -> tuple[bool, str]:
    """Read-only check that ``cmdc --help`` advertises headless ``--print``."""
    try:
        result = subprocess.run(
            [executable, "--help"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=25,
            shell=False,
            env=safe_subprocess_env(),
        )
    except (OSError, subprocess.SubprocessError):  # pragma: no cover - defensive
        return False, ""
    text = (result.stdout or "") + (result.stderr or "")
    verified = result.returncode == 0 and "--print" in text and "--output-format" in text
    return verified, text[:2000]


__all__ = ["CmdcAdapter", "probe_help"]
