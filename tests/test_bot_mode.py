import asyncio
from unittest.mock import AsyncMock

import pytest

from app.bot.commands.mode import (
    ModeCommand,
    _MODE_LABELS,
    handle_mode,
    map_mode_response,
)
from app.core.result import ServiceResult


# ============================================================
# FAKES
# ============================================================
class _FakeUser:
    def __init__(self, user_id=123456789, name="alice"):
        self.id = user_id
        self.name = name
        self.display_name = "Alice The Great"


class _FakeResponse:
    def __init__(self):
        self.send_message = AsyncMock()


class _FakeInteraction:
    def __init__(self, user_id=123456789, name="alice"):
        self.user = _FakeUser(user_id=user_id, name=name)
        self.response = _FakeResponse()


class _FakeSessionService:
    """Fake session_service. Track calls."""

    def __init__(self, result):
        self._result = result
        self.calls = []

    def create_new_session(self, discord_id, mode):
        self.calls.append({"discord_id": discord_id, "mode": mode})
        if isinstance(self._result, Exception):
            raise self._result
        return self._result


# ============================================================
# RESPONSE MAPPING
# ============================================================
def test_map_success_coding():
    r = ServiceResult.success(data={"session_id": 1, "mode": "coding"})
    msg = map_mode_response(r, "coding")
    assert "coding" in msg.lower()
    assert "sesi baru" in msg.lower() or "mode" in msg.lower()


def test_map_success_research():
    r = ServiceResult.success(data={"session_id": 2, "mode": "research"})
    msg = map_mode_response(r, "research")
    assert "research" in msg.lower()


def test_map_success_academic():
    r = ServiceResult.success(data={"session_id": 3, "mode": "academic"})
    msg = map_mode_response(r, "academic")
    assert "academic" in msg.lower()


def test_map_invalid_input():
    r = ServiceResult.invalid_input("bad mode")
    msg = map_mode_response(r, "unknown")
    assert "tidak valid" in msg.lower()


def test_map_not_found():
    r = ServiceResult.not_found()
    msg = map_mode_response(r, "coding")
    assert "belum" in msg.lower() or "start" in msg.lower()


def test_map_error_no_leak():
    r = ServiceResult.error("SQL: sessions table locked at /var/db")
    msg = map_mode_response(r, "coding")
    assert "SQL" not in msg
    assert "table" not in msg
    assert "/var" not in msg


def test_map_unknown_code_safe():
    r = ServiceResult(ok=False, code="weird_code", message="x")
    msg = map_mode_response(r, "coding")
    assert "weird_code" not in msg
    assert len(msg) > 0


# ============================================================
# HANDLER — SUCCESS
# ============================================================
def test_mode_success_coding():
    interaction = _FakeInteraction(user_id=111)
    svc = _FakeSessionService(ServiceResult.success(data={"session_id": 1, "mode": "coding"}))

    asyncio.run(handle_mode(interaction, "coding", session_svc=svc))

    assert len(svc.calls) == 1
    assert svc.calls[0]["discord_id"] == "111"
    assert svc.calls[0]["mode"] == "coding"
    assert interaction.response.send_message.call_count == 1
    sent = interaction.response.send_message.call_args[0][0]
    assert "coding" in sent.lower()


def test_mode_success_research():
    interaction = _FakeInteraction()
    svc = _FakeSessionService(ServiceResult.success(data={"session_id": 2, "mode": "research"}))

    asyncio.run(handle_mode(interaction, "research", session_svc=svc))

    assert svc.calls[0]["mode"] == "research"


def test_mode_success_academic():
    interaction = _FakeInteraction()
    svc = _FakeSessionService(ServiceResult.success(data={"session_id": 3, "mode": "academic"}))

    asyncio.run(handle_mode(interaction, "academic", session_svc=svc))

    assert svc.calls[0]["mode"] == "academic"


# ============================================================
# HANDLER — INVALID MODE (defensive)
# ============================================================
def test_mode_invalid_defensive_no_service_call():
    """Mode tidak valid → reject sebelum panggil service."""
    interaction = _FakeInteraction()
    svc = _FakeSessionService(ServiceResult.success(data={}))

    asyncio.run(handle_mode(interaction, "invalid_mode", session_svc=svc))

    assert len(svc.calls) == 0  # service TIDAK dipanggil
    assert interaction.response.send_message.call_count == 1
    sent = interaction.response.send_message.call_args[0][0]
    assert "tidak valid" in sent.lower()


# ============================================================
# IDENTITY BOUNDARY
# ============================================================
def test_uses_user_id_not_username_as_identity():
    interaction = _FakeInteraction(user_id=999, name="not_used_as_identity")
    svc = _FakeSessionService(ServiceResult.success(data={"session_id": 1, "mode": "coding"}))

    asyncio.run(handle_mode(interaction, "coding", session_svc=svc))

    assert svc.calls[0]["discord_id"] == "999"
    assert svc.calls[0]["discord_id"] != "not_used_as_identity"


def test_discord_id_is_stringified():
    interaction = _FakeInteraction(user_id=123456789)
    svc = _FakeSessionService(ServiceResult.success(data={}))

    asyncio.run(handle_mode(interaction, "coding", session_svc=svc))

    assert isinstance(svc.calls[0]["discord_id"], str)


def test_no_user_id_parameter_accepted():
    """handle_mode signature TIDAK menerima user_id."""
    import inspect
    sig = inspect.signature(handle_mode)
    params = list(sig.parameters.keys())
    assert "user_id" not in params


# ============================================================
# BRANCH ON result.code, NOT result.message
# ============================================================
def test_branches_on_code_not_message():
    r1 = ServiceResult.success(message="msg A", data={"session_id": 1, "mode": "coding"})
    r2 = ServiceResult.success(message="TOTALLY DIFFERENT", data={"session_id": 1, "mode": "coding"})
    assert map_mode_response(r1, "coding") == map_mode_response(r2, "coding")


# ============================================================
# ERROR SAFETY
# ============================================================
def test_service_exception_safe_response():
    interaction = _FakeInteraction()
    svc = _FakeSessionService(RuntimeError("SECRET /internal/path.py"))

    asyncio.run(handle_mode(interaction, "coding", session_svc=svc))

    sent = interaction.response.send_message.call_args[0][0]
    assert "SECRET" not in sent
    assert "/internal" not in sent
    assert "RuntimeError" not in sent


def test_error_code_no_leak():
    interaction = _FakeInteraction()
    svc = _FakeSessionService(ServiceResult.error("SQL: sessions locked"))

    asyncio.run(handle_mode(interaction, "coding", session_svc=svc))

    sent = interaction.response.send_message.call_args[0][0]
    assert "SQL" not in sent
    assert "table" not in sent
    assert "locked" not in sent


# ============================================================
# MODE LABELS EXIST
# ============================================================
def test_mode_labels_complete():
    """Semua workflow yang didukung harus punya label."""
    assert "coding" in _MODE_LABELS
    assert "research" in _MODE_LABELS
    assert "academic" in _MODE_LABELS


# ============================================================
# COMMAND REGISTRATION
# ============================================================
def test_mode_command_registered_after_setup_hook():
    from app.bot.client import create_bot

    bot = create_bot()
    asyncio.run(bot.setup_hook())

    names = sorted(c.name for c in bot.tree.get_commands())
    assert "mode" in names


def test_cog_class_exists():
    assert hasattr(ModeCommand, "mode")