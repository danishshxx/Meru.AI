"""Best-effort secret redaction for logs, reports and retry prompts.

Meru never deliberately logs credentials.  This module is a defence in depth
measure for accidental leakage from agent output or repository content.
"""

from __future__ import annotations

import os
import re
from typing import Iterable

_REDACTED = "[REDACTED]"

_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(
            r"(?i)\b(api[_-]?key|access[_-]?token|auth[_-]?token|secret|password|passwd)"
            r"(\s*[:=]\s*[\"']?)([A-Za-z0-9_\-./+=]{8,})"
        ),
        r"\1\2" + _REDACTED,
    ),
    (re.compile(r"\bsk-[A-Za-z0-9_\-]{16,}\b"), _REDACTED),
    (re.compile(r"\bghp_[A-Za-z0-9]{20,}\b"), _REDACTED),
    (re.compile(r"\bgh[ousr]_[A-Za-z0-9]{30,}\b"), _REDACTED),
    (re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"), _REDACTED),
    (re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"), _REDACTED),
    (
        re.compile(
            r"(?i)\baws_?secret_?access_?key\b(\s*[:=]\s*[\"']?)([A-Za-z0-9/+=]{40})"
        ),
        r"\1\2" + _REDACTED,
    ),
    (re.compile(r"\b(?:sk|rk)_live_[0-9A-Za-z]{20,}\b"), _REDACTED),
    (re.compile(r"\bAIza[0-9A-Za-z_\-]{20,}\b"), _REDACTED),
    (re.compile(r"\bxox[baprs]-[A-Za-z0-9\-]{10,}\b"), _REDACTED),
    (re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=\-]{12,}"), "Bearer " + _REDACTED),
    (
        re.compile(
            r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----",
            re.DOTALL,
        ),
        "[REDACTED PRIVATE KEY BLOCK]",
    ),
)

_SECRET_ENV_HINT = re.compile(
    r"(?i)(API[_-]?KEY|ACCESS[_-]?TOKEN|AUTH[_-]?TOKEN|SECRET|PASSWORD|PASSWD|"
    r"PRIVATE[_-]?KEY|GITHUB_TOKEN|GH_TOKEN|COPILOT_GITHUB_TOKEN|OPENROUTER_API_KEY)"
)


class SecretRedactor:
    """Redact known patterns and values of secret-looking environment vars."""

    def __init__(self, extra_values: Iterable[str] | None = None) -> None:
        values: set[str] = set()
        for name, value in os.environ.items():
            if value and len(value) >= 8 and _SECRET_ENV_HINT.search(name):
                values.add(value)
        if extra_values:
            values.update(v for v in extra_values if v and len(v) >= 8)
        # Longest first so overlapping values are fully removed.
        self._values = sorted(values, key=len, reverse=True)

    def redact(self, text: str | None) -> str:
        if not text:
            return ""
        result = text
        for value in self._values:
            result = result.replace(value, _REDACTED)
        for pattern, replacement in _PATTERNS:
            result = pattern.sub(replacement, result)
        return result


def redact_text(text: str | None, redactor: SecretRedactor | None = None) -> str:
    return (redactor or SecretRedactor()).redact(text)


def redact_value(value, redactor: SecretRedactor | None = None):
    """Recursively redact strings and dictionary keys in a JSON-like value."""
    active = redactor or SecretRedactor()
    if isinstance(value, str):
        return active.redact(value)
    if isinstance(value, dict):
        return {
            active.redact(str(key)): redact_value(item, active)
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [redact_value(item, active) for item in value]
    return value
