"""Safe subprocess execution primitives.

Every child process is launched with an argument array (``shell=False``), an
explicit working directory, a timeout, captured output and a filtered
environment.  Output is consumed by reader threads so long-running agents
stream progress without pipe deadlocks.
"""

from __future__ import annotations

import codecs
import os
import queue
import re
import signal
import subprocess
import threading
import time
from pathlib import Path
from typing import Callable, Iterable, Optional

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

_READ_CHUNK = 4096
_IO_JOIN_TIMEOUT = 5.0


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


def _terminate(process: subprocess.Popen[bytes]) -> None:
    """Terminate a child and, on POSIX, its process group."""
    if os.name != "nt":
        try:
            os.killpg(os.getpgid(process.pid), signal.SIGKILL)
            return
        except (OSError, ProcessLookupError):
            pass
    try:
        process.kill()
    except OSError:
        pass


class SubprocessRunner:
    """Run commands with timeouts, streaming capture and cancellation support."""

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
        on_output: Optional[Callable[[str, str], None]] = None,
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

        state_lock = threading.Lock()
        buffers: dict[str, str] = {"stdout": "", "stderr": ""}
        overflow: dict[str, bool] = {"stdout": False, "stderr": False}
        truncated = False
        events: "queue.Queue[tuple[str, Optional[str]]]" = queue.Queue()

        def append(name: str, text: str) -> None:
            nonlocal truncated
            with state_lock:
                remaining = self.max_output_chars - len(buffers[name])
                if remaining <= 0:
                    overflow[name] = True
                    truncated = True
                    return
                buffers[name] += text[:remaining]
                if len(text) > remaining:
                    overflow[name] = True
                    truncated = True

        def read_stream(name: str, stream) -> None:
            decoder = codecs.getincrementaldecoder("utf-8")("replace")
            read = getattr(stream, "read1", None) or stream.read
            try:
                while True:
                    raw = read(_READ_CHUNK)
                    if not raw:
                        break
                    text = decoder.decode(raw)
                    if text:
                        append(name, text)
                        events.put((name, text))
            except (OSError, ValueError):
                pass
            finally:
                try:
                    tail = decoder.decode(b"", final=True)
                except Exception:  # pragma: no cover - defensive decoder path
                    tail = ""
                if tail:
                    append(name, tail)
                    events.put((name, tail))
                events.put((name, None))

        def write_stdin() -> None:
            try:
                assert process.stdin is not None
                process.stdin.write(input_text.encode("utf-8"))  # type: ignore[union-attr]
                process.stdin.flush()
            except (BrokenPipeError, OSError, ValueError):
                pass
            finally:
                try:
                    process.stdin.close()  # type: ignore[union-attr]
                except (AttributeError, OSError, ValueError):
                    pass

        threads: list[threading.Thread] = [
            threading.Thread(target=read_stream, args=("stdout", process.stdout), daemon=True),
            threading.Thread(target=read_stream, args=("stderr", process.stderr), daemon=True),
        ]
        if input_text is not None:
            threads.append(threading.Thread(target=write_stdin, daemon=True))
        for thread in threads:
            thread.start()

        timed_out = False
        error = ""
        active = 2
        deadline = started + timeout

        def deliver(name: str, text: str) -> None:
            if on_output is None:
                return
            try:
                on_output(name, self.redactor.redact(text))
            except Exception:  # pragma: no cover - user callback must not kill the run
                pass

        while active > 0:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                timed_out = True
                error = f"Process exceeded timeout of {timeout:g} seconds and was terminated"
                _terminate(process)
                break
            try:
                name, text = events.get(timeout=min(0.1, remaining))
            except queue.Empty:
                continue
            if text is None:
                active -= 1
            else:
                deliver(name, text)

        if timed_out:
            # Drain whatever the readers can still deliver after termination.
            drain_deadline = time.monotonic() + _IO_JOIN_TIMEOUT
            while active > 0 and time.monotonic() < drain_deadline:
                try:
                    name, text = events.get(timeout=0.1)
                except queue.Empty:
                    continue
                if text is None:
                    active -= 1
                else:
                    deliver(name, text)

        for thread in threads:
            thread.join(timeout=_IO_JOIN_TIMEOUT)
        try:
            process.wait(timeout=_IO_JOIN_TIMEOUT)
        except subprocess.TimeoutExpired:
            _terminate(process)
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                pass
        finally:
            if execution_id:
                with self._lock:
                    self._processes.pop(execution_id, None)

        stdout = buffers["stdout"]
        stderr = buffers["stderr"]
        if overflow["stdout"]:
            stdout = stdout[: self.max_output_chars] + "\n... [stdout truncated by Meru]"
        if overflow["stderr"]:
            stderr = stderr[: self.max_output_chars] + "\n... [stderr truncated by Meru]"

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
        _terminate(process)
        return True
