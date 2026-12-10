"""Deterministic project verification.

Verification is based only on actual command exit codes and output.  Meru does
not infer correctness from an agent's self-reported success.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Callable, Optional

from meru.config import MeruConfig
from meru.core.models import ScanResult, VerificationCommand, VerificationResult
from meru.core.redaction import SecretRedactor, redact_text
from meru.orchestration.executor import SubprocessRunner, safe_subprocess_env
from meru.workspace.protection import Workspace


def _python_executable(root: Path) -> str:
    candidates = [
        root / ".venv" / "Scripts" / "python.exe",
        root / ".venv" / "bin" / "python",
        root / "venv" / "Scripts" / "python.exe",
        root / "venv" / "bin" / "python",
    ]
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    # Fall back to the interpreter running Meru so verification works on both
    # Windows and macOS even when the scanned project has no local virtualenv.
    return sys.executable


def _module_available(python: str, module: str, cwd: Path) -> bool:
    try:
        result = subprocess.run(
            [python, "-c", f"import {module}"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
            shell=False,
            cwd=str(cwd),
            env=safe_subprocess_env(),
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return result.returncode == 0


def _python_test_command(root: Path, scan: ScanResult) -> VerificationCommand | None:
    python = _python_executable(root)
    if not scan.tests and not any(
        name in scan.manifests for name in ("pytest.ini", "pyproject.toml", "tox.ini")
    ):
        return None
    if not _module_available(python, "pytest", root):
        return None
    return VerificationCommand(
        argv=[python, "-m", "pytest", "-q"],
        description="Python test suite (pytest)",
        source="detected: pytest",
    )


def _node_test_command(root: Path, scan: ScanResult) -> VerificationCommand | None:
    if "package.json" not in scan.manifests:
        return None
    package_file = root / "package.json"
    try:
        package = json.loads(package_file.read_text(encoding="utf-8-sig", errors="replace"))
    except (OSError, json.JSONDecodeError):
        return None
    script = (package.get("scripts") or {}).get("test")
    if not isinstance(script, str) or not script.strip():
        return None
    if "no test specified" in script.lower():
        return None
    npm = shutil.which("npm")
    if not npm:
        return None
    return VerificationCommand(
        argv=[npm, "test"],
        description="Node test script from package.json",
        source="detected: package.json scripts.test",
    )


def detect_verification_commands(
    workspace: Workspace,
    scan: ScanResult,
    config: MeruConfig,
) -> list[VerificationCommand]:
    if config.verification_commands:
        return [
            VerificationCommand(
                argv=list(argv),
                description="Configured verification command",
                source=".meru/config.json",
            )
            for argv in config.verification_commands
        ]

    commands: list[VerificationCommand] = []
    python_command = _python_test_command(workspace.root, scan)
    if python_command:
        commands.append(python_command)
    node_command = _node_test_command(workspace.root, scan)
    if node_command:
        commands.append(node_command)
    return commands


def run_verification(
    commands: list[VerificationCommand],
    workspace: Workspace,
    runner: SubprocessRunner,
    *,
    timeout_seconds: float = 300.0,
    redactor: SecretRedactor | None = None,
    on_output: Optional[Callable[[str, str], None]] = None,
) -> VerificationResult:
    if not commands:
        return VerificationResult(
            ok=True,
            available=False,
            commands=[],
            notes=[
                "No verification command was detected. Configure verification_commands "
                "in .meru/config.json for deterministic verification."
            ],
        )
    results = []
    notes: list[str] = []
    for command in commands:
        result = runner.run(
            command.argv,
            workspace.root,
            timeout=timeout_seconds,
            execution_id=f"verify-{command.description}",
            on_output=on_output,
        )
        results.append(result)
        if result.error:
            notes.append(f"{command.description}: {redact_text(result.error, redactor)}")
    ok = all(
        item.exit_code == 0 and not item.timed_out and not item.error for item in results
    )
    return VerificationResult(ok=ok, available=True, commands=results, notes=notes)


def verification_failure_context(
    result: VerificationResult,
    *,
    max_chars: int = 4000,
    redactor: SecretRedactor | None = None,
) -> str:
    lines = ["Verification failed. Actual command results:"]
    for command in result.commands:
        lines.append(
            f"\n$ {command.command_display or ' '.join(command.argv)}\n"
            f"exit={command.exit_code} duration={command.duration_seconds:.2f}s "
            f"timed_out={command.timed_out}\n"
            f"stdout:\n{command.stdout[-max_chars:]}\n"
            f"stderr:\n{command.stderr[-max_chars:]}"
        )
    lines.extend(f"- {note}" for note in result.notes)
    return redact_text("\n".join(lines), redactor)
