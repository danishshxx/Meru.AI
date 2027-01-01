"""Adapter for the verified GitHub Copilot CLI non-interactive mode."""

from __future__ import annotations

import os
import time
from pathlib import Path

from meru.adapters.base import AgentAdapter, AgentOptions
from meru.core.models import AgentCapabilities, AgentExecutionResult, AgentInfo
from meru.orchestration.rate_limit import detect_rate_limit

_SECRET_TOOL_DENIES = [
    *(f"read({pattern})" for pattern in (
        "*.env", "*.env.*", "*.pem", "*.key", "*.p12", "*.pfx", "*.kdbx",
        "*credentials*", "*secret*", "*id_rsa*", "*id_ed25519*",
    )),
    *(f"write({pattern})" for pattern in (
        "*.env", "*.env.*", "*.pem", "*.key", "*.p12", "*.pfx", "*.kdbx",
        "*credentials*", "*secret*", "*id_rsa*", "*id_ed25519*",
    )),
]


class CopilotAdapter(AgentAdapter):
    name = "copilot"
    executable_names = ("copilot",)

    def capabilities(self) -> AgentCapabilities:
        return AgentCapabilities(
            non_interactive=True,
            text_output=True,
            json_output=True,
            file_editing=True,
            working_directory=True,
            permission_control=True,
            exit_codes=True,
            session_continuation=True,
            auth_check=False,
            notes=(
                "Verified with copilot -p. Meru pre-approves read/write, denies shell, URLs, "
                "built-in MCP servers, secret paths and the temp directory, and skips "
                "repository custom instructions. Repository hooks are skipped because the "
                "folder is not granted persistent trust."
            ),
        )

    def _auth_status(self) -> str:
        for name in ("COPILOT_GITHUB_TOKEN", "GH_TOKEN", "GITHUB_TOKEN"):
            if os.environ.get(name):
                return "configured"
        home = Path.home() / ".copilot"
        if home.exists():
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
                notes="copilot executable not found on PATH.",
            )
        return AgentInfo(
            name=self.name,
            executable=executable,
            installed=True,
            version=self.read_version(executable),
            auth_status=self._auth_status(),
            capabilities=self.capabilities(),
            adapter_available=True,
            notes="Authentication can only be confirmed by an actual run; Meru does not inspect tokens.",
        )

    def build_command(self, prompt: str, workspace: Path, options: AgentOptions) -> list[str]:
        executable = self.find_executable(self.executable_names) or "copilot"
        # The prompt is delivered over stdin. The Windows npm shim truncates
        # multi-line argv values, and piping stdin also avoids command-line
        # length limits.
        argv = [
            executable,
            "-C",
            str(workspace),
            "--output-format",
            "text",
            "--silent",
            "--no-auto-update",
            "--disable-client-telemetry",
            "--no-custom-instructions",
            "--disallow-temp-dir",
            "--disable-builtin-mcps",
            "--allow-tool",
            "read",
            "--allow-tool",
            "write",
            "--deny-tool",
            "url(*)",
        ]
        for denial in _SECRET_TOOL_DENIES:
            argv.extend(["--deny-tool", denial])
        if options.allow_shell:
            argv.extend(["--allow-tool", "shell"])
        else:
            argv.extend(["--deny-tool", "shell"])
        return argv

    def execute(self, prompt: str, workspace: Path, options: AgentOptions) -> AgentExecutionResult:
        executable = self.find_executable(self.executable_names)
        if not executable:
            return AgentExecutionResult(
                agent=self.name,
                ok=False,
                exit_code=None,
                error="copilot executable not found on PATH.",
            )
        workspace = workspace.resolve()
        argv = self.build_command(prompt, workspace, options)
        started = time.monotonic()
        result = self.runner.run(
            argv,
            workspace,
            timeout=options.timeout_seconds,
            execution_id=options.run_id or f"copilot-{int(started)}",
            input_text=prompt,
            on_output=options.on_output,
        )
        stderr_lower = result.stderr.lower()
        policy_notes: list[str] = []
        rate_limit = detect_rate_limit(result.stderr, result.stdout, result.error)
        if rate_limit:
            policy_notes.append(rate_limit)
        if "permission denied" in stderr_lower or "denied" in stderr_lower:
            policy_notes.append("Copilot reported a denied tool permission; see stderr.")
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
