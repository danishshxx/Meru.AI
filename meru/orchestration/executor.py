"""Safe subprocess execution primitives.

Every child process is launched with an argument array (``shell=False``), an
explicit working directory, a timeout, captured output and a filtered
environment.
"""

from __future__ import annotations

import os
import re
import subprocess
import threading
import time
from pathlib import Path
from typing import Iterable, Optional

from meru.core.models import CommandResult
from meru.core.redaction import SecretRedactor

_SECRET_ENV = re.compile(
    r"(?i)(API[_-]?KEY|ACCESS[_-]?TOKEN|AUTH[_-]?TOKEN|SECRET|PASSWORD|PASSWD|"
    r"PRIVATE[_-]?KEY|GITHUB_TOKEN|GH_TOKEN|COPILOT_GITHUB_TOKEN|OPENROUTER_API_KEY|"
    r"OPENAI_API_KEY|ANTHROPIC_API_KEY|GOOGLE_API_KEY|GEMINI_API_KEY|AWS_SECRET_ACCESS_KEY)"
)

# Variables that CLIs commonly need to find their own configuration.
_ENV_KEEP = {
    "PATH",
    "PATHEXT",
    "HOME",
    "USERPROFILE",
    "HOMEDRIVE",
    "HOMEPATH",
    "APPDATA",
    "LOCALAPPDATA",
    "SYSTEMROOT",
    "WINDIR",
    "COMSPEC",
    "TEMP",
    "TMP",
    "TMPDIR",
    "SHELL",
    "TERM",
    "LANG",
    "LC_ALL",
    "OS",
    "USERNAME",
    "USER",
    "COMPUTERNAME",
    "PROCESSOR_ARCHITECTURE",
    "NUMBER_OF_PROCESSORS",
    "PROGRAMFILES",
    "PROGRAMFILES(X86)",
    "PROGRAMDATA",
    "XDG_CONFIG_HOME",
    "XDG_DATA_HOME",
    "XDG_CACHE_HOME",
}

# Explicitly allowed non-secret prefixes needed by agent runtimes.
_ENV_KEEP_PREFIXES = ("OPENCODE_", "NODE_", "NPM_", "PYTHON", "VIRTUAL_ENV", "CONDA_")


def safe_subprocess_env(
    overrides: Optional[dict[str, str]] = None,
    *,
    strip_secrets: bool = True,
    redactor: Optional[SecretRedactor] = None,
) -> dict[str, str]:
    """Return a clean child environment without credential-looking variables."""
    result: dict[str, str] = {}
    for name, value in os.environ.items():
        if name.upper() in _ENV_KEEP or name.upper().startswith(_ENV_KEEP_PREFIXES):
            result[name] = value
        elif not strip_secrets and not _SECRET_ENV.search(name):
            result[name] = value
    if overrides:
        result.update(overrides)
    # Never allow a caller override to reintroduce a known secret variable.
    if strip_secrets:
        for name in list(result):
            if _SECRET_ENV.search(name):
                result.pop(name, None)
    return result


def _decode(raw: bytes) -> str:
    return raw.decode("utf-8", errors="replace")


def _display_command(argv: Iterable[str], redactor: SecretRedactor) -> str:
    try:
        display = subprocess.list2cmdline(list(argv))
    except (TypeError, ValueError):
        display = " ".join(str(part) for part in argv)
    display = redactor.redact(display)
    if len(display) > 600:
        display = display[:600] + " ... [truncated]"
    return display


class SubprocessRunner:
    """Run commands with timeouts, capture and cancellation support."""

    def __init__(
        self,
        *,
        max_output_chars: int = 100_000,
        strip_secrets: bool = True,
        redactor: Optional[SecretRedactor] = None,
    ) -> None:
        self.max_output_chars = max_output_chars
        self.strip_secrets = strip_secrets
        self.redactor = redactor or SecretRedactor()
        self._processes: dict[str, subprocess.Popen[bytes]] = {}
        self._lock = threading.Lock()

    def run(
        self,
        argv: list[str],
        cwd: str | Path,
        *,
        timeout: float = 300.0,
        env: Optional[dict[str, str]] = None,
        execution_id: Optional[str] = None,
        input_text: Optional[str] = None,
    ) -> CommandResult:
        if not isinstance(argv, list) or not argv or not all(
            isinstance(part, str) and part for part in argv
        ):
            return CommandResult(
                argv=list(argv) if isinstance(argv, list) else [],
                cwd=str(cwd),
                exit_code=None,
                error="Invalid argv: expected a non-empty list of strings",
                command_display="",
            )
        if timeout <= 0:
            return CommandResult(
                argv=argv,
                cwd=str(cwd),
                exit_code=None,
                error="Timeout must be greater than zero",
                command_display=_display_command(argv, self.redactor),
            )

        cwd_path = Path(cwd)
        if not cwd_path.is_dir():
            return CommandResult(
                argv=argv,
                cwd=str(cwd_path),
                exit_code=None,
                error=f"Working directory does not exist: {cwd_path}",
                command_display=_display_command(argv, self.redactor),
            )

        child_env = safe_subprocess_env(env, strip_secrets=self.strip_secrets)
        started = time.monotonic()
        popen_kwargs: dict[str, object] = {
            "cwd": str(cwd_path),
            "env": child_env,
            "stdout": subprocess.PIPE,
            "stderr": subprocess.PIPE,
            "stdin": subprocess.PIPE if input_text is not None else subprocess.DEVNULL,
            "shell": False,
        }
        if os.name == "nt":
            flags = 0
            if hasattr(subprocess, "CREATE_NO_WINDOW"):
                flags |= subprocess.CREATE_NO_WINDOW  # type: ignore[attr-defined]
            if hasattr(subprocess, "CREATE_NEW_PROCESS_GROUP"):
                flags |= subprocess.CREATE_NEW_PROCESS_GROUP  # type: ignore[attr-defined]
            popen_kwargs["creationflags"] = flags
        else:
            popen_kwargs["start_new_session"] = True

        try:
            process = subprocess.Popen(argv, **popen_kwargs)  # type: ignore[arg-type]
        except FileNotFoundError:
            return CommandResult(
                argv=argv,
                cwd=str(cwd_path),
                exit_code=None,
                error=f"Executable not found: {argv[0]}",
                duration_seconds=time.monotonic() - started,
                command_display=_display_command(argv, self.redactor),
            )
        except OSError as exc:
            return CommandResult(
                argv=argv,
                cwd=str(cwd_path),
                exit_code=None,
                error=f"Failed to start process: {exc}",
                duration_seconds=time.monotonic() - started,
                command_display=_display_command(argv, self.redactor),
            )

        if execution_id:
            with self._lock:
                self._processes[execution_id] = process

        timed_out = False
        error = ""
        try:
            stdout_raw, stderr_raw = process.communicate(
                input=(input_text.encode("utf-8") if input_text is not None else None),
                timeout=timeout,
            )
        except subprocess.TimeoutExpired:
            timed_out = True
            error = f"Process exceeded timeout of {timeout:g} seconds and was terminated"
            try:
                process.kill()
            except OSError:
                pass
            try:
                stdout_raw, stderr_raw = process.communicate(timeout=10)
            except subprocess.TimeoutExpired:
                stdout_raw, stderr_raw = b"", b""
        except Exception as exc:  # pragma: no cover - defensive process crash path
            error = f"Process communication failed: {exc}"
            try:
                process.kill()
            except OSError:
                pass
            stdout_raw, stderr_raw = b"", b""
        finally:
            if execution_id:
                with self._lock:
                    self._processes.pop(execution_id, None)

        stdout = _decode(stdout_raw or b"")
        stderr = _decode(stderr_raw or b"")
        truncated = False
        if len(stdout) > self.max_output_chars:
            stdout = stdout[: self.max_output_chars] + "\n... [stdout truncated by Meru]"
            truncated = True
        if len(stderr) > self.max_output_chars:
            stderr = stderr[: self.max_output_chars] + "\n... [stderr truncated by Meru]"
            truncated = True

        return CommandResult(
            argv=argv,
            cwd=str(cwd_path),
            exit_code=process.returncode,
            stdout=stdout,
            stderr=stderr,
            duration_seconds=round(time.monotonic() - started, 3),
            timed_out=timed_out,
            error=error,
            truncated=truncated,
            command_display=_display_command(argv, self.redactor),
        )

    def cancel(self, execution_id: str) -> bool:
        with self._lock:
            process = self._processes.get(execution_id)
        if process is None:
            return False
        try:
            process.kill()
            return True
        except OSError:
            return False
