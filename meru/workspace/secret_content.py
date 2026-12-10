"""Content-based secret detection for repository context.

Regex detection is a best-effort defence in depth, not a guarantee.  It only
returns category names; matched values are never returned, logged or reported.
"""

from __future__ import annotations

import re

# Order matters: more specific token families must run before ``sk-``.
_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "private_key",
        re.compile(r"-----BEGIN (?:[A-Z0-9]+ )?PRIVATE KEY-----"),
    ),
    (
        "anthropic_api_key",
        re.compile(r"\bsk-ant-[A-Za-z0-9_-]{20,}\b"),
    ),
    (
        "openai_api_key",
        re.compile(r"\bsk-(?:proj-|svcacct-|admin-)?[A-Za-z0-9_-]{20,}\b"),
    ),
    (
        "github_token",
        re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{40,})\b"),
    ),
    (
        "aws_access_key_id",
        re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
    ),
    (
        "aws_secret_access_key",
        re.compile(
            r"(?i)\baws_?secret_?access_?key\b\s*[:=]\s*['\"]?[A-Za-z0-9/+=]{40}\b"
        ),
    ),
    (
        "google_api_key",
        re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b"),
    ),
    (
        "slack_token",
        re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b"),
    ),
    (
        "stripe_key",
        re.compile(r"\b(?:sk|rk)_live_[0-9A-Za-z]{20,}\b"),
    ),
    (
        "generic_credential_assignment",
        re.compile(
            r"(?i)\b(?:api[_-]?key|secret|password|passwd|access[_-]?token|auth[_-]?token)\b"
            r"\s*[:=]\s*['\"][^'\"\s]{20,}['\"]"
        ),
    ),
)

# Context excerpts are bounded, but cap defensively for very large files.
_MAX_SCAN_CHARS = 200_000


def scan_text(text: str, *, max_chars: int = _MAX_SCAN_CHARS) -> list[str]:
    """Return high-confidence secret categories found in ``text``.

    The matched secret value is intentionally discarded.  Callers may safely
    log the returned categories and the file path.
    """
    if not text:
        return []
    sample = text[:max_chars] if len(text) > max_chars else text
    found: list[str] = []
    for category, pattern in _PATTERNS:
        if category in found:
            continue
        if pattern.search(sample):
            found.append(category)
    return found
