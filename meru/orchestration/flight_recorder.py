"""Per-run Flight Recorder and provider cooldown state.

All persisted text is passed through :class:`SecretRedactor` before it is
written to disk.  The module uses only the Python standard library.
"""

from __future__ import annotations

import json
import math
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Optional, Sequence

from meru.core.redaction import SecretRedactor, redact_text

DEFAULT_COOLDOWN_SECONDS = 900

CATEGORY_SUCCESS = "success"
CATEGORY_RATE_LIMIT = "rate_limit"
CATEGORY_POLICY_VIOLATION = "policy_violation"
CATEGORY_VERIFICATION_FAILED = "verification_failed"
CATEGORY_AGENT_ERROR = "agent_error"
CATEGORY_TIMEOUT = "timeout"

CATEGORIES = (
    CATEGORY_SUCCESS,
    CATEGORY_RATE_LIMIT,
    CATEGORY_POLICY_VIOLATION,
    CATEGORY_VERIFICATION_FAILED,
    CATEGORY_AGENT_ERROR,
    CATEGORY_TIMEOUT,
)

MAX_NEGATIVE_MEMORY = 8
_MAX_NEGATIVE_ITEM_CHARS = 300
_MAX_NEGATIVE_TOTAL_CHARS = 2400

_CATEGORY_ALIASES = {
    "": CATEGORY_SUCCESS,
    "success": CATEGORY_SUCCESS,
    "ok": CATEGORY_SUCCESS,
    "rate_limit": CATEGORY_RATE_LIMIT,
    "rate_limited": CATEGORY_RATE_LIMIT,
    "policy_violation": CATEGORY_POLICY_VIOLATION,
    "verification_failed": CATEGORY_VERIFICATION_FAILED,
    "agent_error": CATEGORY_AGENT_ERROR,
    "timeout": CATEGORY_TIMEOUT,
}


def normalise_category(value: str | None) -> str:
    key = str(value or "").strip().lower()
    return _CATEGORY_ALIASES.get(key, CATEGORY_AGENT_ERROR)


def error_category_for(failure_kind: str | None) -> str:
    """Map a retry/failure kind to a Flight Recorder error category."""
    return normalise_category(failure_kind)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _redact_value(value: Any, redactor: SecretRedactor) -> Any:
    if isinstance(value, str):
        return redact_text(value, redactor)
    if isinstance(value, dict):
        return {
            redact_text(str(key), redactor): _redact_value(item, redactor)
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [_redact_value(item, redactor) for item in value]
    return value


class FlightRecorder:
    """Persist a redacted record of every attempt and handoff in a run."""

    def __init__(
        self,
        state_dir: Path,
        run_id: str,
        *,
        redactor: Optional[SecretRedactor] = None,
        max_negative_memory: int = MAX_NEGATIVE_MEMORY,
    ) -> None:
        self.state_dir = Path(state_dir)
        self.run_id = str(run_id)
        self.redactor = redactor or SecretRedactor()
        self.run_dir = self.state_dir / "runs" / self.run_id
        self.path = self.run_dir / "flight_recorder.json"
        self.max_negative_memory = max(0, int(max_negative_memory))
        self.created_at = _now_iso()
        self.updated_at = self.created_at
        self.status = "running"
        self.attempts: list[dict[str, Any]] = []
        self.negative_memory: list[str] = []
        self.failovers: list[dict[str, Any]] = []

    # -- recording ------------------------------------------------------
    def record_attempt(
        self,
        attempt: int,
        task_id: str = "",
        agent: str = "",
        outcome: str = "",
        error_category: str = "",
        summary: str = "",
        changed_files: Optional[Sequence[str]] = None,
        timestamp: Optional[str] = None,
    ) -> dict[str, Any]:
        category = normalise_category(error_category or outcome or CATEGORY_SUCCESS)
        entry = {
            "attempt": int(attempt),
            "task_id": redact_text(str(task_id or ""), self.redactor),
            "agent": redact_text(str(agent or ""), self.redactor),
            "outcome": category,
            "error_category": category,
            "summary": redact_text(str(summary or ""), self.redactor),
            "changed_files": [
                redact_text(str(path), self.redactor) for path in (changed_files or [])
            ],
            "timestamp": str(timestamp or _now_iso()),
        }
        self.attempts.append(entry)
        self.save()
        return entry

    def add_negative_memory(self, summary: str) -> None:
        clean = redact_text(str(summary or ""), self.redactor)
        clean = " ".join(clean.split())
        if not clean:
            return
        if len(clean) > _MAX_NEGATIVE_ITEM_CHARS:
            clean = clean[: _MAX_NEGATIVE_ITEM_CHARS - 3].rstrip() + "..."
        if clean in self.negative_memory:
            self.negative_memory.remove(clean)
        self.negative_memory.append(clean)
        if self.max_negative_memory <= 0:
            self.negative_memory = []
        else:
            self.negative_memory = self.negative_memory[-self.max_negative_memory :]
        # Bound total characters so prompts stay compact.
        while (
            len(self.negative_memory) > 1
            and sum(len(item) for item in self.negative_memory) > _MAX_NEGATIVE_TOTAL_CHARS
        ):
            self.negative_memory.pop(0)
        if self.negative_memory:
            last = self.negative_memory[-1]
            if len(last) > _MAX_NEGATIVE_TOTAL_CHARS:
                self.negative_memory[-1] = last[: _MAX_NEGATIVE_TOTAL_CHARS - 3].rstrip() + "..."
        self.save()

    def record_failover(
        self,
        from_agent: str,
        to_agent: str,
        reason: str,
        *,
        task_id: str = "",
    ) -> dict[str, Any]:
        entry = {
            "task_id": redact_text(str(task_id or ""), self.redactor),
            "from_agent": redact_text(str(from_agent or ""), self.redactor),
            "to_agent": redact_text(str(to_agent or ""), self.redactor),
            "reason": redact_text(str(reason or ""), self.redactor),
            "timestamp": _now_iso(),
        }
        self.failovers.append(entry)
        self.save()
        return entry

    def handoff_block(
        self,
        current_diff: str = "",
        *,
        max_diff_chars: int = 2000,
    ) -> str:
        """Compact NEGATIVE MEMORY / HANDOFF block for a replacement agent."""
        lines = ["NEGATIVE MEMORY / HANDOFF"]
        lines.append("Previous attempts failed. Do not repeat these approaches:")
        if self.negative_memory:
            for item in self.negative_memory:
                lines.append(f"- {item}")
        else:
            lines.append("- (no prior failure summaries recorded)")
        diff = redact_text(current_diff or "", self.redactor).strip()
        if diff:
            if len(diff) > max_diff_chars:
                diff = diff[:max_diff_chars].rstrip() + "\n... [diff truncated in handoff]"
            lines.append("CURRENT DIFF (uncommitted workspace changes, redacted):")
            lines.append(diff)
        return "\n".join(lines)

    def finish(self, status: str) -> None:
        self.status = redact_text(str(status or "unknown"), self.redactor)
        self.save()

    # -- persistence ----------------------------------------------------
    def to_dict(self) -> dict[str, Any]:
        self.updated_at = _now_iso()
        payload = {
            "run_id": self.run_id,
            "status": self.status,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "attempts": list(self.attempts),
            "negative_memory": list(self.negative_memory),
            "failovers": list(self.failovers),
        }
        return _redact_value(payload, self.redactor)

    def save(self) -> None:
        self.run_dir.mkdir(parents=True, exist_ok=True)
        self.path.write_text(
            json.dumps(self.to_dict(), indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )


# ---------------------------------------------------------------------------
# Provider cooldown state
# ---------------------------------------------------------------------------


class ProviderState:
    """Persist temporary rate-limit cooldowns in ``.meru/provider_state.json``."""

    def __init__(
        self,
        state_dir: Path,
        *,
        cooldown_seconds: float = DEFAULT_COOLDOWN_SECONDS,
        redactor: Optional[SecretRedactor] = None,
    ) -> None:
        self.state_dir = Path(state_dir)
        self.path = self.state_dir / "provider_state.json"
        try:
            coerced = float(cooldown_seconds)
        except (TypeError, ValueError, OverflowError):
            coerced = float(DEFAULT_COOLDOWN_SECONDS)
        if not math.isfinite(coerced):
            coerced = float(DEFAULT_COOLDOWN_SECONDS)
        self.cooldown_seconds = max(0.0, coerced)
        self.redactor = redactor or SecretRedactor()

    def _agent_key(self, agent_name: str) -> str:
        return redact_text(str(agent_name), self.redactor)

    def _load(self) -> dict[str, Any]:
        try:
            if not self.path.is_file():
                return {"cooldowns": {}}
        except OSError:
            return {"cooldowns": {}}
        try:
            loaded = json.loads(self.path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError, UnicodeDecodeError):
            return {"cooldowns": {}}
        if not isinstance(loaded, dict):
            return {"cooldowns": {}}
        cooldowns = loaded.get("cooldowns")
        if not isinstance(cooldowns, dict):
            loaded["cooldowns"] = {}
        return loaded

    def _save(self, data: dict[str, Any]) -> None:
        self.state_dir.mkdir(parents=True, exist_ok=True)
        payload = _redact_value(data, self.redactor)
        self.path.write_text(
            json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )

    def record_rate_limit(
        self,
        agent_name: str,
        *,
        now: Optional[float] = None,
        reason: str = "rate_limit",
    ) -> float:
        try:
            now_ts = time.time() if now is None else float(now)
        except (TypeError, ValueError, OverflowError):
            now_ts = time.time()
        until = now_ts + self.cooldown_seconds
        data = self._load()
        cooldowns = data.setdefault("cooldowns", {})
        cooldowns[self._agent_key(agent_name)] = {
            "until": until,
            "recorded_at": now_ts,
            "reason": redact_text(str(reason), self.redactor),
        }
        self._save(data)
        return until

    def cooldown_until(
        self, agent_name: str, *, now: Optional[float] = None
    ) -> Optional[float]:
        data = self._load()
        cooldowns = data.get("cooldowns")
        if not isinstance(cooldowns, dict):
            return None
        entry = cooldowns.get(self._agent_key(agent_name))
        if not isinstance(entry, dict):
            return None
        raw = entry.get("until")
        if isinstance(raw, bool) or raw is None:
            return None
        try:
            if isinstance(raw, (int, float)):
                until = float(raw)
            elif isinstance(raw, str):
                until = float(raw.strip())
            else:
                return None
        except (TypeError, ValueError, OverflowError):
            return None
        if not math.isfinite(until):
            return None
        try:
            now_ts = time.time() if now is None else float(now)
        except (TypeError, ValueError, OverflowError):
            return None
        if not math.isfinite(now_ts):
            return None
        if until <= now_ts:
            return None
        max_until = now_ts + max(self.cooldown_seconds * 4.0, 86400.0)
        if until > max_until:
            return None
        return until

    def is_in_cooldown(self, agent_name: str, *, now: Optional[float] = None) -> bool:
        return self.cooldown_until(str(agent_name), now=now) is not None

    def remaining_seconds(
        self, agent_name: str, *, now: Optional[float] = None
    ) -> float:
        now_ts = time.time() if now is None else float(now)
        until = self.cooldown_until(str(agent_name), now=now_ts)
        return 0.0 if until is None else max(0.0, until - now_ts)

    def clear(self, agent_name: str) -> None:
        data = self._load()
        cooldowns = data.get("cooldowns")
        key = self._agent_key(agent_name)
        if isinstance(cooldowns, dict) and key in cooldowns:
            del cooldowns[key]
            self._save(data)

    def select_fallback_agent(
        self,
        available_agents: Iterable[Any],
        *,
        exclude: Iterable[str] = (),
        now: Optional[float] = None,
    ) -> Optional[str]:
        excluded = {str(name) for name in (exclude or ())}
        for item in available_agents or ():
            name = getattr(item, "name", item)
            if not name:
                continue
            candidate = str(name)
            if candidate in excluded:
                continue
            if not self.is_in_cooldown(candidate, now=now):
                return candidate
        return None


# Convenience module-level helpers (state_dir is explicit so callers never
# depend on a hidden global working directory).
def is_in_cooldown(
    agent_name: str,
    state_dir: Optional[Path | str | float] = None,
    *,
    now: Optional[float] = None,
    cooldown_seconds: float = DEFAULT_COOLDOWN_SECONDS,
) -> bool:
    if isinstance(state_dir, (int, float)) and not isinstance(state_dir, bool):
        # Support is_in_cooldown(name, now) positional form.
        now = float(state_dir)
        state_dir = None
    if state_dir is None:
        return False
    return ProviderState(
        Path(state_dir), cooldown_seconds=cooldown_seconds
    ).is_in_cooldown(agent_name, now=now)


def select_fallback_agent(
    available_agents: Iterable[Any],
    state_dir: Optional[Path | str] = None,
    *,
    exclude: Iterable[str] = (),
    now: Optional[float] = None,
    cooldown_seconds: float = DEFAULT_COOLDOWN_SECONDS,
) -> Optional[str]:
    if state_dir is None:
        excluded = {str(name) for name in (exclude or ())}
        for item in available_agents or ():
            name = getattr(item, "name", item)
            if name and str(name) not in excluded:
                return str(name)
        return None
    return ProviderState(
        Path(state_dir), cooldown_seconds=cooldown_seconds
    ).select_fallback_agent(available_agents, exclude=exclude, now=now)


def record_rate_limit(
    state_dir: Path | str,
    agent_name: str,
    *,
    cooldown_seconds: float = DEFAULT_COOLDOWN_SECONDS,
    now: Optional[float] = None,
) -> float:
    return ProviderState(
        Path(state_dir), cooldown_seconds=cooldown_seconds
    ).record_rate_limit(agent_name, now=now)
