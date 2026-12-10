"""Generic adapter contract for external coding-agent CLIs."""

from __future__ import annotations

import shutil
import subprocess
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

from meru.core.models import AgentCapabilities, AgentExecutionResult, AgentInfo
from meru.orchestration.executor import SubprocessRunner, safe_subprocess_env


@dataclass
class AgentOptions:
    timeout_seconds: float = 900.0
    allow_shell: bool = False
    run_id: str = ""
    extra: dict[str, str] = field(default_factory=dict)
    on_output: Optional[Callable[[str, str], None]] = None


class AgentAdapter(ABC):
    """Contract implemented only for CLIs whose non-interactive mode was verified."""

    name: str = "base"
    executable_names: tuple[str, ...] = ()

    def __init__(self, runner: SubprocessRunner) -> None:
        self.runner = runner

    @abstractmethod
    def detect(self) -> AgentInfo:
        """Return installed/version/auth/capability information without secrets."""

    @abstractmethod
    def capabilities(self) -> AgentCapabilities:
        """Return the verified capability matrix for this adapter."""

    @abstractmethod
    def execute(self, prompt: str, workspace: Path, options: AgentOptions) -> AgentExecutionResult:
        """Execute one task in the workspace."""

    # ---- shared helpers -------------------------------------------------
    @staticmethod
    def find_executable(names: tuple[str, ...]) -> Optional[str]:
        for name in names:
            found = shutil.which(name)
            if found:
                return found
        return None

    @staticmethod
    def read_version(executable: str) -> str:
        try:
            result = subprocess.run(
                [executable, "--version"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=20,
                shell=False,
                env=safe_subprocess_env(),
            )
        except (OSError, subprocess.SubprocessError):
            return ""
        text = (result.stdout or result.stderr or "").strip().splitlines()
        return text[0][:200] if text else ""
