"""Turn raw agent output chunks into a short single-line activity summary.

OpenCode runs with ``--format json`` and emits one JSON object per line.  Only a
very small subset is interesting for a live status line: the latest text, the
tool being used, token/cost bookkeeping, and errors.  Copilot and verification
commands emit plain text, so the last non-empty line is used instead.

Nothing here is critical to the run result; a parse failure just falls back to a
coarse heartbeat.  Values are already redacted upstream by ``SubprocessRunner``.
"""

from __future__ import annotations

import json

_MAX_ACTIVITY = 120

_TOOL_PREFIXES = {
    "read": "reading",
    "write": "writing",
    "edit": "editing",
    "patch": "patching",
    "bash": "running",
    "shell": "running",
    "glob": "searching",
    "grep": "searching",
    "list": "listing",
    "webfetch": "fetching",
    "task": "delegating",
}


def _clean(text: str) -> str:
    return " ".join(str(text).split())[:_MAX_ACTIVITY]


def _tool_activity(part: dict) -> str:
    tool = str(part.get("tool") or "tool")
    verb = _TOOL_PREFIXES.get(tool, f"using {tool}")
    state = part.get("state") or {}
    detail = ""
    for key in ("title", "filePath", "path", "command", "pattern", "url"):
        value = state.get(key)
        if isinstance(value, str) and value.strip():
            detail = value.strip()
            break
    if not detail:
        args = state.get("input")
        if isinstance(args, dict):
            for key in ("filePath", "path", "command", "pattern", "query"):
                value = args.get(key)
                if isinstance(value, str) and value.strip():
                    detail = value.strip()
                    break
    if detail:
        return _clean(f"{verb} {detail}")
    return _clean(verb)


def _parse_opencode_line(line: str) -> str:
    try:
        event = json.loads(line)
    except json.JSONDecodeError:
        return ""
    if not isinstance(event, dict):
        return ""
    event_type = event.get("type")
    part = event.get("part") or {}
    if not isinstance(part, dict):
        part = {}
    if event_type == "tool_use":
        return _tool_activity(part)
    if event_type == "text":
        text = part.get("text")
        if isinstance(text, str) and text.strip():
            return _clean(text)
        return ""
    if event_type == "step_finish":
        tokens = part.get("tokens") or {}
        if isinstance(tokens, dict) and tokens:
            out = tokens.get("output")
            if out is not None:
                return _clean(f"received {out} tokens")
        return "step finished"
    if event_type == "step_start":
        return "thinking"
    if event_type == "error":
        message = part.get("error") or event.get("error") or "agent error"
        return _clean(f"error: {message}")
    return ""


def activity_from_output(stream_name: str, chunk: str) -> str:
    """Return the newest meaningful activity summary, or ``""`` for no update.

    ``stream_name`` is ``"stdout"`` or ``"stderr"``.  OpenCode JSON is parsed
    from stdout; everything else falls back to the last non-empty line.
    """
    if not chunk:
        return ""
    lines = [line.strip() for line in str(chunk).replace("\r", "\n").splitlines()]
    meaningful = [line for line in lines if line]
    if not meaningful:
        return ""
    if stream_name == "stdout":
        # Prefer the last line that actually parses as a known event.
        for line in reversed(meaningful):
            parsed = _parse_opencode_line(line)
            if parsed:
                return parsed
    return _clean(meaningful[-1])
