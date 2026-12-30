"""Agent discovery and selection."""

from __future__ import annotations

import shutil
from typing import Optional

from meru.adapters.base import AgentAdapter
from meru.adapters.cmdc import CmdcAdapter
from meru.adapters.copilot import CopilotAdapter
from meru.adapters.opencode import OpencodeAdapter
from meru.core.exceptions import AgentNotFoundError, UnsupportedAgentError
from meru.core.models import AgentCapabilities, AgentInfo
from meru.orchestration.executor import SubprocessRunner

# Installed CLIs that Meru reports but does not claim to support.  No fake
# adapter is created for these.
_KNOWN_UNSUPPORTED = {
    "claude": "Claude Code CLI",
    "codex": "OpenAI Codex CLI",
    "gemini": "Gemini CLI",
    "aider": "Aider",
    "cursor-agent": "Cursor CLI",
    "qwen": "Qwen Code",
    "goose": "Goose",
    "cline": "Cline CLI",
    "continue": "Continue CLI",
    "ollama": "Ollama",
}


class AgentRegistry:
    def __init__(self, runner: Optional[SubprocessRunner] = None) -> None:
        self.runner = runner or SubprocessRunner()
        self._adapters: dict[str, AgentAdapter] = {
            "opencode": OpencodeAdapter(self.runner),
            "copilot": CopilotAdapter(self.runner),
            "cmdc": CmdcAdapter(self.runner),
        }

    def adapter_names(self) -> list[str]:
        return sorted(self._adapters)

    def get_adapter(self, name: str) -> AgentAdapter:
        key = name.strip().lower()
        if key not in self._adapters:
            raise UnsupportedAgentError(
                f"No verified adapter for '{name}'. Verified adapters: "
                + ", ".join(self.adapter_names())
            )
        return self._adapters[key]

    def detect_all(self) -> list[AgentInfo]:
        detected = [adapter.detect() for adapter in self._adapters.values()]
        detected.sort(key=lambda info: (not info.installed, info.name))
        for name, label in _KNOWN_UNSUPPORTED.items():
            executable = shutil.which(name)
            if not executable:
                continue
            detected.append(
                AgentInfo(
                    name=name,
                    executable=executable,
                    installed=True,
                    auth_status="not_checked",
                    capabilities=AgentCapabilities(),
                    adapter_available=False,
                    notes=f"{label} detected, but this POC has no verified adapter for it.",
                )
            )
        return detected

    def select(self, preferred: str = "auto") -> tuple[AgentInfo, AgentAdapter]:
        infos = self.detect_all()
        if preferred and preferred.lower() != "auto":
            key = preferred.strip().lower()
            info = next((item for item in infos if item.name == key), None)
            if info is None:
                raise AgentNotFoundError(
                    f"Agent '{preferred}' is not installed. Installed agents: "
                    + (", ".join(i.name for i in infos if i.installed) or "none")
                )
            if not info.adapter_available:
                raise UnsupportedAgentError(
                    f"Agent '{preferred}' was detected but has no verified adapter."
                )
            if not info.installed:
                raise AgentNotFoundError(f"Agent '{preferred}' is not installed.")
            return info, self.get_adapter(key)

        usable = [item for item in infos if item.usable]
        if not usable:
            installed = [item for item in infos if item.installed]
            if installed:
                details = ", ".join(f"{i.name} ({i.auth_label()})" for i in installed)
                raise AgentNotFoundError(
                    "No compatible authenticated coding agent was found. Installed: "
                    f"{details}. Authenticate an agent or pass --agent explicitly."
                )
            raise AgentNotFoundError(
                "No compatible coding agent CLI was found on PATH. Meru supports "
                "verified opencode, GitHub Copilot CLI and Command Code (cmdc) adapters."
            )

        # Prefer a known-authenticated agent, then unknown authentication.
        def rank(info: AgentInfo) -> tuple[int, str]:
            return (0 if info.auth_status == "configured" else 1, info.name)

        chosen = sorted(usable, key=rank)[0]
        return chosen, self.get_adapter(chosen.name)
