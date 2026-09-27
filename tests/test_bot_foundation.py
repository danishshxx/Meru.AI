import asyncio

import pytest

from app.bot.client import MeruBot, create_bot, run_bot
from app.bot.config import (
    DiscordConfigError,
    get_discord_intents,
    validate_discord_config,
)
from app.core.config import settings


# Token dummy (fake, jelas bukan real) — untuk verifikasi leakage
FAKE_TOKEN = (
    "MTAxMDEwMTAxMDEwMTAxMDEwMTAxMA.GHIJKL.MNOPQRSTUVWXYZ0123456789abcde"
)


# ============================================================
# 1. CONFIG VALIDATION
# ============================================================
def test_missing_token_validation(monkeypatch):
    monkeypatch.setattr(settings, "MERU_DISCORD_TOKEN", "", raising=False)
    err = validate_discord_config()
    assert err  # non-empty
    assert "MERU_DISCORD_TOKEN" in err


def test_whitespace_token_validation(monkeypatch):
    monkeypatch.setattr(settings, "MERU_DISCORD_TOKEN", "   \t\n  ", raising=False)
    err = validate_discord_config()
    assert err  # whitespace-only dianggap kosong


def test_valid_token_validation(monkeypatch):
    monkeypatch.setattr(settings, "MERU_DISCORD_TOKEN", FAKE_TOKEN, raising=False)
    err = validate_discord_config()
    assert err == ""


# ============================================================
# 2. TOKEN LOADED FROM SETTINGS
# ============================================================
def test_token_loaded_from_settings(monkeypatch):
    monkeypatch.setattr(settings, "MERU_DISCORD_TOKEN", FAKE_TOKEN, raising=False)
    assert settings.MERU_DISCORD_TOKEN == FAKE_TOKEN


# ============================================================
# 3. INTENTS — TIDAK PRIVILEGED
# ============================================================
def test_intents_not_privileged():
    """Foundation tidak boleh enable privileged intents."""
    intents = get_discord_intents()
    assert intents.message_content is False
    assert intents.members is False
    assert intents.presences is False
    # Non-privileged yang kita butuh:
    assert intents.guilds is True


# ============================================================
# 4. CLIENT INSTANTIATION OFFLINE
# ============================================================
def test_client_instantiation_offline():
    """Bot bisa di-instantiate tanpa koneksi Discord."""
    bot = create_bot()
    assert isinstance(bot, MeruBot)
    # Belum login → user harus None
    assert bot.user is None
    # Tidak ada command yang diregister
    assert len(bot.commands) == 0


# ============================================================
# 5. LIFECYCLE HOOKS OFFLINE
# ============================================================
def test_setup_hook_runs_offline(caplog):
    """setup_hook() bisa dipanggil offline & log dengan aman."""
    bot = create_bot()
    with caplog.at_level("DEBUG"):
        asyncio.run(bot.setup_hook())
    # Ada log, tapi tidak ada token
    full_log = "\n".join(rec.getMessage() for rec in caplog.records)
    assert "setup_hook" in full_log


def test_on_disconnect_runs_offline(caplog):
    """on_disconnect() aman dipanggil offline."""
    bot = create_bot()
    with caplog.at_level("DEBUG"):
        asyncio.run(bot.on_disconnect())
    full_log = "\n".join(rec.getMessage() for rec in caplog.records)
    assert "terputus" in full_log or "disconnect" in full_log.lower()


# ============================================================
# 6. TOKEN TIDAK BOCOR DI LOG
# ============================================================
def test_token_not_in_logs_on_setup_hook(monkeypatch, caplog):
    """Token tidak boleh muncul di log saat lifecycle berjalan."""
    monkeypatch.setattr(settings, "MERU_DISCORD_TOKEN", FAKE_TOKEN, raising=False)
    bot = create_bot()

    with caplog.at_level("DEBUG"):
        asyncio.run(bot.setup_hook())
        asyncio.run(bot.on_ready())
        asyncio.run(bot.on_disconnect())

    full_log = "\n".join(rec.getMessage() for rec in caplog.records)
    assert FAKE_TOKEN not in full_log
    # Bonus: cek tidak ada dump header auth
    assert "Authorization" not in full_log
    assert "Bearer" not in full_log


def test_token_not_in_logs_on_instantiation(monkeypatch, caplog):
    """Instantiate bot tidak boleh print token."""
    monkeypatch.setattr(settings, "MERU_DISCORD_TOKEN", FAKE_TOKEN, raising=False)
    with caplog.at_level("DEBUG"):
        _ = create_bot()
    full_log = "\n".join(rec.getMessage() for rec in caplog.records)
    assert FAKE_TOKEN not in full_log


# ============================================================
# 7. TOKEN TIDAK BOCOR DI EXCEPTION
# ============================================================
def test_token_not_in_validation_error_message():
    """Pesan error validasi tidak boleh menyertakan token."""
    err = validate_discord_config()  # tanpa token
    assert FAKE_TOKEN not in err


def test_run_bot_missing_token_raises_safe(monkeypatch):
    """run_bot() tanpa token → DiscordConfigError aman (no token leak)."""
    monkeypatch.setattr(settings, "MERU_DISCORD_TOKEN", "", raising=False)

    with pytest.raises(DiscordConfigError) as exc_info:
        run_bot()

    msg = str(exc_info.value)
    assert FAKE_TOKEN not in msg
    assert "MERU_DISCORD_TOKEN" in msg  # edukatif, tapi tidak bocorkan value


# ============================================================
# 8. ENTRYPOINT SAFETY — main() tidak boleh dijalankan di test
# ============================================================
def test_main_module_importable():
    """main.py harus importable tanpa side effect (tidak menjalankan bot)."""
    import importlib
    import main as main_module

    importlib.reload(main_module)
    assert hasattr(main_module, "main")