"""Shared agent pool status helpers (READY / DISABLED / COOLDOWN / MISSING)."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any, Iterable, Optional

from meru.config import MeruConfig
from meru.orchestration.flight_recorder import DEFAULT_COOLDOWN_SECONDS, ProviderState


def _remaining_label(remaining: float) -> str:
    try:
        total = max(1, int(round(float(remaining))))
    except (TypeError, ValueError, OverflowError):
        total = 1
    minutes, seconds = divmod(total, 60)
    return f"COOLDOWN [{minutes}m {seconds}s]"


def disabled_set(config: Optional[MeruConfig]) -> set[str]:
    raw = getattr(config, "disabled_agents", None) if config is not None else None
    result: set[str] = set()
    if not raw:
        return result
    for item in raw:
        name = str(item or "").strip().lower()
        if name:
            result.add(name)
    return result


def compute_agent_statuses(
    root: Path,
    config: Optional[MeruConfig],
    agents: Iterable[Any],
    *,
    now: Optional[float] = None,
) -> dict[str, str]:
    """Return ``{agent_name: status_label}`` for adapter-available agents."""
    root_path = Path(root).expanduser().resolve()
    cfg = config or MeruConfig.load(root_path)
    disabled = disabled_set(cfg)
    cooldown_raw = getattr(cfg, "provider_cooldown_seconds", DEFAULT_COOLDOWN_SECONDS)
    try:
        cooldown = float(cooldown_raw)
        if not math.isfinite(cooldown):
            cooldown = float(DEFAULT_COOLDOWN_SECONDS)
    except (TypeError, ValueError, OverflowError):
        cooldown = float(DEFAULT_COOLDOWN_SECONDS)
    state = ProviderState(
        cfg.state_path(root_path),
        cooldown_seconds=max(0.0, cooldown),
    )
    statuses: dict[str, str] = {}
    for info in agents or ():
        if not getattr(info, "adapter_available", False):
            continue
        name = str(getattr(info, "name", "") or "")
        if not name:
            continue
        if name.strip().lower() in disabled:
            statuses[name] = "DISABLED"
            continue
        remaining = state.remaining_seconds(name, now=now)
        if remaining > 0:
            statuses[name] = _remaining_label(remaining)
            continue
        statuses[name] = "READY" if getattr(info, "usable", False) else "MISSING"
    return statuses


def status_badge_color(status: str) -> str:
    if status == "READY":
        return "green"
    if status == "DISABLED":
        return "red"
    if status.startswith("COOLDOWN"):
        return "yellow"
    return "yellow"


def fallback_statuses(agents: Iterable[Any]) -> dict[str, str]:
    result: dict[str, str] = {}
    for info in agents or ():
        if not getattr(info, "adapter_available", False):
            continue
        name = str(getattr(info, "name", "") or "")
        if name:
            result[name] = "READY" if getattr(info, "usable", False) else "MISSING"
    return result


__all__ = [
    "compute_agent_statuses",
    "disabled_set",
    "fallback_statuses",
    "status_badge_color",
]
