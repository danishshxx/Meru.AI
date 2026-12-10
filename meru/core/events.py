"""Structured progress events emitted by the orchestrator.

The CLI consumes these events to render a consistent PREPARE / PLAN & APPROVAL
/ EXECUTE & VERIFY / SUMMARY experience.  The orchestrator remains usable
without an event consumer, so programmatic callers keep the simple ``progress``
callback.
"""

from __future__ import annotations

from dataclasses import dataclass

STAGE_PREPARE = "prepare"
STAGE_PLAN = "plan"
STAGE_EXECUTE = "execute"
STAGE_SUMMARY = "summary"

KIND_STAGE_START = "stage_start"
KIND_STATUS = "status"
KIND_TASK_START = "task_start"
KIND_ATTEMPT = "attempt"
KIND_VERIFICATION = "verification"
KIND_RETRY = "retry"
KIND_WARNING = "warning"
KIND_DONE = "done"


@dataclass(frozen=True)
class ProgressEvent:
    """A single, secret-free progress notification."""

    stage: str
    kind: str
    message: str
    current: int = 0
    total: int = 0
    detail: str = ""
