"""Bounded retry policy."""

from __future__ import annotations

from dataclasses import dataclass

AGENT_ERROR = "agent_error"
VERIFICATION_FAILED = "verification_failed"
TIMEOUT = "timeout"
POLICY_VIOLATION = "policy_violation"
BUDGET_EXCEEDED = "budget_exceeded"
AGENT_MISSING = "agent_missing"
RATE_LIMITED = "rate_limited"

_RETRYABLE = {AGENT_ERROR, VERIFICATION_FAILED, POLICY_VIOLATION}


@dataclass
class RetryPolicy:
    max_retries: int = 2

    def __post_init__(self) -> None:
        self.max_retries = max(0, min(2, int(self.max_retries)))

    def should_retry(self, attempt_number: int, failure_kind: str) -> bool:
        """attempt_number is 1-based for the attempt that just failed."""
        if failure_kind not in _RETRYABLE:
            return False
        return attempt_number <= self.max_retries

    def describe(self) -> str:
        return f"Maximum {self.max_retries} retries after the initial attempt."
