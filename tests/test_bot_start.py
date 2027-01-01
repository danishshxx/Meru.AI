import asyncio
from unittest.mock import AsyncMock

import pytest

from app.bot.commands.start import (
    StartCommand,
    handle_start,
    map_start_response,
)
from app.core.result import ServiceResult


# ============================================================
# FAKES
# ============================================================
class _FakeUser:
    def __init__(self, user_id=123456789, name="alice"):
        self.id = user_id
        self.name = name
        self.display_name = "Alice The Great"  # harus TIDAK dipakai sebagai identity


class _FakeResponse:
    def __init__(self):
        self.send_message = AsyncMock()


class _FakeInteraction:
    def __init__(self, user_id=123456789, name="alice"):
        self.user = _FakeUser(user_id=user_id, name=name)
        self.response = _FakeResponse()


class _FakeUserService:
    def __init__(self, result):
        self._result = result
        self.calls = []

    def register_user(self, discord_id, username=""):
        self.calls.append({"discord_id": discord_id, "username": username})
        if isinstance(self._result, Exception):
            raise self._result
        return self._result


# ============================================================
# RESPONSE MAPPING
# ============================================================
def test_map_success_shows_balance():
    r = ServiceResult.success(data={"balance": 15, "user_id": 1})
    msg = map_start_response(r)
    assert "15" in msg
    assert "kredit" in msg.lower() or "credit" in msg.lower()


def test_map_success_no_balance_safe():
    r = ServiceResult.success(data={})
    msg = map_start_response(r)
    assert "0" in msg or "kredit" in msg.lower()


def test_map_already_processed_welcome_back():
    r = ServiceResult.already_processed()
    msg = map_start_response(r)
    assert "sudah" in msg.lower() or "lagi" in msg.lower()


def test_map_invalid_input():
    r = ServiceResult.invalid_input()
    msg = map_start_response(r)
    assert "tidak valid" in msg.lower()


def test_map_error_generic_no_leak():
    r = ServiceResult.error("SECRET: table users locked at /var/db")
    msg = map_start_response(r)
    assert "SECRET" not in msg
    assert "table" not in msg
    assert "/var" not in msg


def test_map_unknown_code_safe():
    r = ServiceResult(ok=False, code="weird_unknown_code", message="x")
    msg = map_start_response(r)
    assert "weird_unknown_code" not in msg
    assert len(msg) > 0


# ============================================================
# HANDLER — FIRST TIME USER
# ============================================================
def test_first_time_user_success():
    interaction = _FakeInteraction(user_id=111)
    svc = _FakeUserService(ServiceResult.success(data={"balance": 15, "user_id": 1}))

    asyncio.run(handle_start(interaction, user_svc=svc))

    # Service called exactly once
    assert len(svc.calls) == 1
    # Correct discord_id passed
    assert svc.calls[0]["discord_id"] == "111"
    # Response sent exactly once
    assert interaction.response.send_message.call_count == 1
    # Message contains balance
    sent = interaction.response.send_message.call_args[0][0]
    assert "15" in sent


# ============================================================
# HANDLER — EXISTING USER (IDEMPOTENT)
# ============================================================
def test_existing_user_already_processed():
    interaction = _FakeInteraction(user_id=222)
    svc = _FakeUserService(ServiceResult.already_processed(data={"user_id": 5}))

    asyncio.run(handle_start(interaction, user_svc=svc))

    assert len(svc.calls) == 1
    assert interaction.response.send_message.call_count == 1
    sent = interaction.response.send_message.call_args[0][0]
    assert "sudah" in sent.lower() or "lagi" in sent.lower()


# ============================================================
# IDENTITY BOUNDARY
# ============================================================
def test_uses_user_id_not_username_as_identity():
    """discord_id yang dikirim ke service = str(user.id), bukan name."""
    interaction = _FakeInteraction(user_id=999, name="not_used_as_identity")
    svc = _FakeUserService(ServiceResult.success(data={"balance": 15}))

    asyncio.run(handle_start(interaction, user_svc=svc))

    assert svc.calls[0]["discord_id"] == "999"
    assert svc.calls[0]["discord_id"] != "not_used_as_identity"
    # Username tetap dikirim sebagai label (opsional)
    assert svc.calls[0]["username"] == "not_used_as_identity"


def test_discord_id_is_stringified():
    """ID integer Discord harus di-cast ke string untuk service."""
    interaction = _FakeInteraction(user_id=123456789)
    svc = _FakeUserService(ServiceResult.success(data={"balance": 15}))

    asyncio.run(handle_start(interaction, user_svc=svc))

    assert isinstance(svc.calls[0]["discord_id"], str)


# ============================================================
# BRANCH ON result.code, NOT result.message
# ============================================================
def test_branches_on_code_not_message():
    """Ubah message → output tidak berubah (branch by code)."""
    r1 = ServiceResult.success(message="msg A", data={"balance": 15})
    r2 = ServiceResult.success(message="COMPLETELY DIFFERENT MSG", data={"balance": 15})
    assert map_start_response(r1) == map_start_response(r2)


# ============================================================
# ERROR HANDLING
# ============================================================
def test_service_exception_safe_response():
    """Exception dari service → user hanya lihat pesan generik."""
    interaction = _FakeInteraction()
    svc = _FakeUserService(RuntimeError("SECRET stack trace at /internal/path.py"))

    asyncio.run(handle_start(interaction, user_svc=svc))

    assert interaction.response.send_message.call_count == 1
    sent = interaction.response.send_message.call_args[0][0]
    assert "SECRET" not in sent
    assert "stack" not in sent
    assert "RuntimeError" not in sent
    assert "/internal" not in sent


def test_error_code_no_internal_leak():
    interaction = _FakeInteraction()
    svc = _FakeUserService(ServiceResult.error("SQL: users table locked"))

    asyncio.run(handle_start(interaction, user_svc=svc))

    sent = interaction.response.send_message.call_args[0][0]
    assert "SQL" not in sent
    assert "table" not in sent
    assert "locked" not in sent


# ============================================================
# COMMAND REGISTRATION
# ============================================================
def test_start_command_registered_after_setup_hook():
    """Setelah setup_hook, tree punya /start, /balance, /mode, /clear."""
    from app.bot.client import create_bot

    bot = create_bot()
    asyncio.run(bot.setup_hook())

    names = sorted(c.name for c in bot.tree.get_commands())
    # Eksplisit assert semua command yang diharapkan
    assert "start" in names
    assert "balance" in names
    assert "mode" in names
    assert "clear" in names
    # Tidak ada yang nyasar
    assert names == ["balance", "clear", "mode", "start"], \
        f"Unexpected commands registered: {names}"


def test_cog_class_exists():
    """Sanity: StartCommand adalah Cog dengan method start."""
    assert hasattr(StartCommand, "start")