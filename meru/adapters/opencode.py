"""Adapter for the verified ``opencode`` non-interactive CLI (v2.x)."""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any

from meru.adapters.base import AgentAdapter, AgentOptions
from meru.core.models import AgentCapabilities, AgentExecutionResult, AgentInfo
from meru.orchestration.executor import safe_subprocess_env
from meru.orchestration.rate_limit import detect_rate_limit

_SECRET_READ_GLOBS = [
    "*.env",
    "*.env.*",
    "*.pem",
    "*.key",
    "*.p12",
    "*.pfx",
    "*.kdbx",
    "*.npmrc",
    "*.pypirc",
    "*id_rsa*",
    "*id_ed25519*",
    "*credentials*",
    "*secret*",
]


def _permission_config(allow_shell: bool) -> dict[str, Any]:
    """Return an OpenCode V2 config that locks down the ``meru`` agent.

    OpenCode appends agent-level rules after built-in and global rules, so the
    denies below always win. ``glob`` and ``grep`` are denied because they can
    expose the contents of secret files even when ``read`` is denied for the
    same paths.
    """
    permissions: list[dict[str, str]] = []
    for action in ("read", "edit"):
        for pattern in _SECRET_READ_GLOBS:
            permissions.append({"action": action, "resource": pattern, "effect": "deny"})
    permissions.extend(
        [
            {"action": "glob", "resource": "*", "effect": "deny"},
            {"action": "grep", "resource": "*", "effect": "deny"},
            {"action": "webfetch", "resource": "*", "effect": "deny"},
            {"action": "websearch", "resource": "*", "effect": "deny"},
            {"action": "external_directory", "resource": "*", "effect": "deny"},
            {"action": "subagent", "resource": "*", "effect": "deny"},
            {"action": "skill", "resource": "*", "effect": "deny"},
            {"action": "question", "resource": "*", "effect": "deny"},
            {"action": "execute", "resource": "*", "effect": "deny"},
        ]
    )
    if not allow_shell:
        permissions.append({"action": "shell", "resource": "*", "effect": "deny"})
    return {
        "$schema": "https://opencode.ai/config.json",
        "agents": {
            "meru": {
                "description": "Meru locked-down coding agent",
                "mode": "primary",
                "permissions": permissions,
            }
        },
    }


class OpencodeAdapter(AgentAdapter):
    name = "opencode"
    executable_names = ("opencode",)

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
            auth_check=True,
            notes=(
                "Verified with opencode run --standalone --agent meru --format json. Meru "
                "supplies a temporary OPENCODE_CONFIG defining a locked-down 'meru' agent that "
                "denies shell, web, external directories, execute/glob/grep and secret paths; "
                "agent-level rules are appended last so they win."
            ),
        )

    def _auth_status(self, executable: str) -> str:
        try:
            result = subprocess.run(
                [executable, "auth", "list"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=25,
                shell=False,
                env=safe_subprocess_env(),
            )
        except (OSError, subprocess.SubprocessError):
            return "unknown"
        text = (result.stdout or "").lower()
        if result.returncode == 0 and "stored" in text:
            return "configured"
        if result.returncode == 0:
            return "not_configured"
        return "unknown"

    def detect(self) -> AgentInfo:
        executable = self.find_executable(self.executable_names)
        if not executable:
            return AgentInfo(
                name=self.name,
                installed=False,
                auth_status="not_checked",
                capabilities=self.capabilities(),
                adapter_available=True,
                notes="opencode executable not found on PATH.",
            )
        version = self.read_version(executable)
        auth = self._auth_status(executable)
        return AgentInfo(
            name=self.name,
            executable=executable,
            installed=True,
            version=version,
            auth_status=auth,
            capabilities=self.capabilities(),
            adapter_available=True,
            notes="Non-interactive JSON mode verified locally.",
        )

    def build_command(self, prompt: str, workspace: Path, options: AgentOptions) -> list[str]:
        # The prompt is delivered over stdin, not argv. On Windows the npm
        # ``opencode.cmd`` shim truncates multi-line arguments, so argv must stay
        # single-line and short.
        executable = self.find_executable(self.executable_names) or "opencode"
        argv = [
            executable,
            "run",
            # A private server guarantees the temporary OPENCODE_CONFIG is read;
            # a shared background server ignores it for per-invocation runs.
            "--standalone",
            "--agent",
            "meru",
            "--format",
            "json",
            "--title",
            f"meru-{options.run_id or 'run'}",
        ]
        if options.allow_shell:
            # This is never the default; it is an explicit user configuration.
            argv.append("--auto")
        return argv

    def execute(self, prompt: str, workspace: Path, options: AgentOptions) -> AgentExecutionResult:
        executable = self.find_executable(self.executable_names)
        if not executable:
            return AgentExecutionResult(
                agent=self.name,
                ok=False,
                exit_code=None,
                error="opencode executable not found on PATH.",
            )
        workspace = workspace.resolve()
        temp_dir = Path(tempfile.mkdtemp(prefix="meru-opencode-"))
        config_path = temp_dir / "opencode.json"
        config_path.write_text(
            json.dumps(_permission_config(options.allow_shell), indent=2),
            encoding="utf-8",
        )
        argv = self.build_command(prompt, workspace, options)
        started = time.monotonic()
        try:
            result = self.runner.run(
                argv,
                workspace,
                timeout=options.timeout_seconds,
                env={
                    "OPENCODE_CONFIG": str(config_path),
                    "OPENCODE_DISABLE_AUTOUPDATE": "1",
                    "OPENCODE_DISABLE_PROJECT_CONFIG": "1",
                    "OPENCODE_DISABLE_EXTERNAL_SKILLS": "1",
                    "OPENCODE_DISABLE_TERMINAL_TITLE": "1",
                },
                execution_id=options.run_id or f"opencode-{int(started)}",
                input_text=prompt,
                on_output=options.on_output,
            )
        finally:
            shutil.rmtree(temp_dir, ignore_errors=True)

        texts: list[str] = []
        plain: list[str] = []
        errors: list[str] = []
        policy_notes: list[str] = []
        usage: dict[str, Any] = {}
        tool_counts: dict[str, int] = {}
        for line in result.stdout.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                plain.append(line)
                continue
            event_type = event.get("type")
            part = event.get("part") or {}
            if event_type == "text" and isinstance(part.get("text"), str):
                texts.append(part["text"])
            elif event_type == "tool_use":
                tool = str(part.get("tool", "unknown"))
                tool_counts[tool] = tool_counts.get(tool, 0) + 1
                state = part.get("state") or {}
                if state.get("status") == "error":
                    message = str(state.get("error") or "tool error")
                    if "permission denied" in message.lower():
                        policy_notes.append(f"Agent tool permission denied: {tool}")
                    else:
                        errors.append(f"Agent tool {tool} failed: {message[:500]}")
            elif event_type == "error":
                message = part.get("error") or event.get("error") or "agent error event"
                errors.append(str(message)[:1000])
            elif event_type == "step_finish":
                tokens = part.get("tokens") or {}
                if tokens:
                    usage["input_tokens"] = usage.get("input_tokens", 0) + int(
                        tokens.get("input", 0) or 0
                    )
                    usage["output_tokens"] = usage.get("output_tokens", 0) + int(
                        tokens.get("output", 0) or 0
                    )
                    usage["reasoning_tokens"] = usage.get("reasoning_tokens", 0) + int(
                        tokens.get("reasoning", 0) or 0
                    )
                if "cost" in part:
                    try:
                        usage["reported_cost"] = round(
                            float(usage.get("reported_cost", 0.0)) + float(part["cost"]), 6
                        )
                    except (TypeError, ValueError):
                        pass

        if tool_counts:
            usage["tool_calls"] = tool_counts
        final_output = "\n".join(texts).strip() or "\n".join(plain).strip()
        rate_limit = detect_rate_limit(result.stderr, result.stdout, result.error)
        if rate_limit:
            policy_notes.append(rate_limit)
        ok = result.exit_code == 0 and not result.timed_out and not errors
        error_text = result.error
        if errors:
            error_text = (error_text + "\n" if error_text else "") + "\n".join(errors)
        if not final_output and ok:
            policy_notes.append("Agent exited successfully but produced no textual output.")
        return AgentExecutionResult(
            agent=self.name,
            ok=ok,
            exit_code=result.exit_code,
            stdout=result.stdout,
            stderr=result.stderr,
            duration_seconds=result.duration_seconds,
            timed_out=result.timed_out,
            error=error_text,
            final_output=final_output,
            usage=usage or None,
            command_display=result.command_display,
            policy_notes=policy_notes,
        )
