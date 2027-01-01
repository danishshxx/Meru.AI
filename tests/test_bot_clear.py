import asyncio
from unittest.mock import AsyncMock

import pytest

from app.bot.commands.clear import (
    ClearCommand,
    handle_clear,
    map_clear_response,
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
    def __init__(self, result):
        self._result = result
        self.calls = []

    def clear_session(self, discord_id):
        self.calls.append({"discord_id": discord_id})
        if isinstance(self._result, Exception):
            raise self._result
        return self._result


# ============================================================
# RESPONSE MAPPING
# ============================================================
def test_map_success():
    r = ServiceResult.success("1 session dinonaktifkan.")
    msg = map_clear_response(r)
    assert "reset" in msg.lower() or "sesi" in msg.lower()


def test_map_already_processed():
    r = ServiceResult.already_processed()
    msg = map_clear_response(r)
    assert "tidak ada" in msg.lower() or "fresh" in msg.lower() or "sudah" in msg.lower()


def test_map_not_found():
    r = ServiceResult.not_found()
    msg = map_clear_response(r)
    assert "belum" in msg.lower() or "start" in msg.lower()


def test_map_invalid_input():
    r = ServiceResult.invalid_input()
    msg = map_clear_response(r)
    assert "tidak valid" in msg.lower()


def test_map_error_no_leak():
    r = ServiceResult.error("SQL: sessions table locked at /var/db")
    msg = map_clear_response(r)
    assert "SQL" not in msg
    assert "table" not in msg
    assert "/var" not in msg


def test_map_unknown_code_safe():
    r = ServiceResult(ok=False, code="weird_code", message="x")
    msg = map_clear_response(r)
    assert "weird_code" not in msg
    assert len(msg) > 0


# ============================================================
# HANDLER — SUCCESS
# ============================================================
def test_clear_success():
    interaction = _FakeInteraction(user_id=111)
    svc = _FakeSessionService(ServiceResult.success("1 session dinonaktifkan."))

    asyncio.run(handle_clear(interaction, session_svc=svc))

    assert len(svc.calls) == 1
    assert svc.calls[0]["discord_id"] == "111"
    assert interaction.response.send_message.call_count == 1


def test_clear_already_processed():
    """Tidak ada session aktif → tetap safe."""
    interaction = _FakeInteraction()
    svc = _FakeSessionService(ServiceResult.already_processed())

    asyncio.run(handle_clear(interaction, session_svc=svc))

    assert interaction.response.send_message.call_count == 1
    sent = interaction.response.send_message.call_args[0][0]
    assert len(sent) > 0


# ============================================================
# IDENTITY BOUNDARY
# ============================================================
def test_uses_user_id_not_username_as_identity():
    interaction = _FakeInteraction(user_id=999, name="not_used")
    svc = _FakeSessionService(ServiceResult.success())

    asyncio.run(handle_clear(interaction, session_svc=svc))

    assert svc.calls[0]["discord_id"] == "999"
    assert svc.calls[0]["discord_id"] != "not_used"


def test_discord_id_is_stringified():
    interaction = _FakeInteraction(user_id=123456789)
    svc = _FakeSessionService(ServiceResult.success())

    asyncio.run(handle_clear(interaction, session_svc=svc))

    assert isinstance(svc.calls[0]["discord_id"], str)


def test_no_user_id_parameter_accepted():
    import inspect
    sig = inspect.signature(handle_clear)
    params = list(sig.parameters.keys())
    assert "user_id" not in params


# ============================================================
# BRANCH ON result.code
# ============================================================
def test_branches_on_code_not_message():
    r1 = ServiceResult.success(message="msg A")
    r2 = ServiceResult.success(message="COMPLETELY DIFFERENT")
    assert map_clear_response(r1) == map_clear_response(r2)


# ============================================================
# ERROR SAFETY
# ============================================================
def test_service_exception_safe_response():
    interaction = _FakeInteraction()
    svc = _FakeSessionService(RuntimeError("SECRET /internal/path.py"))

    asyncio.run(handle_clear(interaction, session_svc=svc))

    sent = interaction.response.send_message.call_args[0][0]
    assert "SECRET" not in sent
    assert "/internal" not in sent
    assert "RuntimeError" not in sent


def test_error_code_no_leak():
    interaction = _FakeInteraction()
    svc = _FakeSessionService(ServiceResult.error("SQL: sessions locked"))

    asyncio.run(handle_clear(interaction, session_svc=svc))

    sent = interaction.response.send_message.call_args[0][0]
    assert "SQL" not in sent
    assert "table" not in sent
    assert "locked" not in sent


# ============================================================
# NO WALLET / BILLING MUTATION
# ============================================================
def test_clear_does_not_touch_wallet():
    """Fake service TIDAK expose topup/reserve/settle/refund → pasti tidak ada mutasi."""
    interaction = _FakeInteraction()
    svc = _FakeSessionService(ServiceResult.success())

    asyncio.run(handle_clear(interaction, session_svc=svc))

    # Hanya 1 method call di service: clear_session
    assert len(svc.calls) == 1


# ============================================================
# COMMAND REGISTRATION
# ============================================================
def test_clear_command_registered_after_setup_hook():
    from app.bot.client import create_bot

    bot = create_bot()
    asyncio.run(bot.setup_hook())

    names = sorted(c.name for c in bot.tree.get_commands())
    assert "clear" in names


def test_cog_class_exists():
    assert hasattr(ClearCommand, "clear")