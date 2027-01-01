"""Best-effort provider rate-limit detection.

Rate limits are surfaced as a warning and are deliberately not retried
automatically.  Meru does not implement provider pools or round-robin.
"""

from __future__ import annotations

import re

RATE_LIMIT_MESSAGE = (
    "Provider rate limit detected. Meru will not retry automatically; "
    "wait for the quota to reset and run again."
)

_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?i)\bhttp[/ ]?(?:status\s*)?429\b"),
    re.compile(r"(?i)\b429\s+too\s+many\s+requests\b"),
    re.compile(r"(?i)\brate[\s_-]?limit(?:ed|ing)?\b"),
    re.compile(r"(?i)\bquota\s+(?:exceeded|exhausted)\b"),
    re.compile(r"(?i)\btoo\s+many\s+requests\b"),
)


def detect_rate_limit(*texts: str | None) -> str:
    """Return a human-readable warning when rate-limit indicators are present."""
    for text in texts:
        if not text:
            continue
        for pattern in _PATTERNS:
            if pattern.search(text):
                return RATE_LIMIT_MESSAGE
    return ""
