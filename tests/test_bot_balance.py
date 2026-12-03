import asyncio
from unittest.mock import AsyncMock

import pytest

from app.bot.commands.balance import (
    BalanceCommand,
    handle_balance,
    map_balance_response,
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


class _FakeWalletService:
    """Fake read-only wallet service. Track calls untuk verifikasi."""

    def __init__(self, result):
        self._result = result
        self.calls = []

    def get_balance(self, discord_id):
        self.calls.append({"discord_id": discord_id})
        if isinstance(self._result, Exception):
            raise self._result
        return self._result


# ============================================================
# RESPONSE MAPPING
# ============================================================
def test_map_success_shows_balance():
    r = ServiceResult.success(data={"balance": 60, "user_id": 1})
    msg = map_balance_response(r)
    assert "60" in msg
    assert "kredit" in msg.lower() or "credit" in msg.lower()


def test_map_success_zero_balance():
    """Zero balance tetap ditampilkan dengan benar."""
    r = ServiceResult.success(data={"balance": 0, "user_id": 1})
    msg = map_balance_response(r)
    assert "0" in msg


def test_map_success_missing_balance_safe():
    """Data tanpa key balance → fallback 0, tidak crash."""
    r = ServiceResult.success(data={})
    msg = map_balance_response(r)
    assert "0" in msg or "kredit" in msg.lower()


def test_map_success_invalid_balance_safe():
    """Balance non-numeric → fallback 0, tidak crash."""
    r = ServiceResult.success(data={"balance": "abc"})
    msg = map_balance_response(r)
    assert "0" in msg


def test_map_not_found():
    r = ServiceResult.not_found()
    msg = map_balance_response(r)
    assert "belum" in msg.lower() or "daftar" in msg.lower() or "start" in msg.lower()


def test_map_invalid_input():
    r = ServiceResult.invalid_input()
    msg = map_balance_response(r)
    assert "tidak valid" in msg.lower()


def test_map_error_generic_no_leak():
    r = ServiceResult.error("SQL: table wallets locked at /var/db")
    msg = map_balance_response(r)
    assert "SQL" not in msg
    assert "table" not in msg
    assert "/var" not in msg
    assert "locked" not in msg


def test_map_unknown_code_safe():
    r = ServiceResult(ok=False, code="weird_unknown_code", message="x")
    msg = map_balance_response(r)
    assert "weird_unknown_code" not in msg
    assert len(msg) > 0


# ============================================================
# HANDLER — SUCCESS
# ============================================================
def test_balance_success():
    interaction = _FakeInteraction(user_id=111)
    svc = _FakeWalletService(ServiceResult.success(data={"balance": 60, "user_id": 1}))

    asyncio.run(handle_balance(interaction, wallet_svc=svc))

    assert len(svc.calls) == 1
    assert svc.calls[0]["discord_id"] == "111"
    assert interaction.response.send_message.call_count == 1
    sent = interaction.response.send_message.call_args[0][0]
    assert "60" in sent


# ============================================================
# IDENTITY BOUNDARY
# ============================================================
def test_uses_user_id_not_username_as_identity():
    """discord_id yang dikirim = str(user.id), bukan name."""
    interaction = _FakeInteraction(user_id=999, name="not_used_as_identity")
    svc = _FakeWalletService(ServiceResult.success(data={"balance": 15}))

    asyncio.run(handle_balance(interaction, wallet_svc=svc))

    assert svc.calls[0]["discord_id"] == "999"
    assert svc.calls[0]["discord_id"] != "not_used_as_identity"


def test_discord_id_is_stringified():
    interaction = _FakeInteraction(user_id=123456789)
    svc = _FakeWalletService(ServiceResult.success(data={"balance": 15}))

    asyncio.run(handle_balance(interaction, wallet_svc=svc))

    assert isinstance(svc.calls[0]["discord_id"], str)


def test_no_user_id_parameter_accepted():
    """
    handle_balance signature TIDAK menerima user_id.
    Identity hanya dari interaction.user.id.
    """
    import inspect
    sig = inspect.signature(handle_balance)
    params = list(sig.parameters.keys())
    # Hanya boleh: interaction, wallet_svc
    assert "user_id" not in params
    assert "discord_id" not in params


# ============================================================
# BRANCH ON result.code, NOT result.message
# ============================================================
def test_branches_on_code_not_message():
    """Ubah message → output tidak berubah (branch by code)."""
    r1 = ServiceResult.success(message="msg A", data={"balance": 60})
    r2 = ServiceResult.success(message="COMPLETELY DIFFERENT MSG", data={"balance": 60})
    assert map_balance_response(r1) == map_balance_response(r2)


# ============================================================
# ERROR SAFETY
# ============================================================
def test_service_exception_safe_response():
    """Exception dari service → user hanya lihat pesan generik."""
    interaction = _FakeInteraction()
    svc = _FakeWalletService(RuntimeError("SECRET stack trace at /internal/path.py"))

    asyncio.run(handle_balance(interaction, wallet_svc=svc))

    assert interaction.response.send_message.call_count == 1
    sent = interaction.response.send_message.call_args[0][0]
    assert "SECRET" not in sent
    assert "stack" not in sent
    assert "RuntimeError" not in sent
    assert "/internal" not in sent


def test_error_code_no_internal_leak():
    interaction = _FakeInteraction()
    svc = _FakeWalletService(ServiceResult.error("SQL: wallets table locked"))

    asyncio.run(handle_balance(interaction, wallet_svc=svc))

    sent = interaction.response.send_message.call_args[0][0]
    assert "SQL" not in sent
    assert "table" not in sent
    assert "locked" not in sent


# ============================================================
# READ-ONLY GUARANTEE
# ============================================================
def test_balance_is_read_only():
    """
    /balance tidak boleh memutasi state.
    Verify: hanya method get_balance yang dipanggil di service.
    """
    interaction = _FakeInteraction()
    svc = _FakeWalletService(ServiceResult.success(data={"balance": 60}))

    asyncio.run(handle_balance(interaction, wallet_svc=svc))

    # Hanya 1 call, ke get_balance
    assert len(svc.calls) == 1
    # Tidak ada method lain di service yang dipanggil
    # (fake service tidak expose topup/reserve/settle/refund sama sekali)


def test_balance_does_not_accept_user_id_kwarg():
    """Command tidak punya parameter user_id → tidak bisa lihat saldo user lain."""
    import inspect
    from app.bot.commands.balance import BalanceCommand

    # Ambil signature method `balance` dari cog
    sig = inspect.signature(BalanceCommand.balance.callback)
    params = list(sig.parameters.keys())
    # Hanya boleh: self, interaction
    assert "user_id" not in params
    assert "discord_id" not in params


# ============================================================
# COMMAND REGISTRATION
# ============================================================
def test_balance_command_registered_after_setup_hook():
    """Setelah setup_hook, tree punya /start, /balance, /mode, /clear."""
    from app.bot.client import create_bot

    bot = create_bot()
    asyncio.run(bot.setup_hook())

    names = sorted(c.name for c in bot.tree.get_commands())
    assert "start" in names
    assert "balance" in names
    assert "mode" in names
    assert "clear" in names
    # Eksplisit assert semua command yang diharapkan
    assert names == ["balance", "clear", "mode", "start"], \
        f"Unexpected commands registered: {names}"


def test_cog_class_exists():
    """Sanity: BalanceCommand adalah Cog dengan method balance."""
    assert hasattr(BalanceCommand, "balance")