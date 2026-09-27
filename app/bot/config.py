"""
Discord-specific config helper.

TIDAK menyimpan token. Semua token diakses via app.core.config.settings.
TIDAK pernah log/raise/return content token.
"""
import discord

from app.core.config import settings


class DiscordConfigError(Exception):
    """
    Config error untuk Discord layer.

    PENTING: pesan error TIDAK boleh mengandung token atau nilai secret apapun.
    """


def get_discord_intents() -> discord.Intents:
    """
    Intents minimal untuk Foundation.

    Commit 1 hanya butuh `guilds` (non-privileged).
    Privileged intents (message_content, members, presences) DITAMBAH nanti
    saat handler pesan/member benar-benar diimplementasi.
    """
    intents = discord.Intents.none()
    intents.guilds = True
    return intents


def validate_discord_config() -> str:
    """
    Return non-empty string kalau config invalid, "" kalau valid.

    TIDAK pernah menyertakan token di pesan error.
    """
    token = (settings.MERU_DISCORD_TOKEN or "").strip()
    if not token:
        return (
            "MERU_DISCORD_TOKEN belum diset di environment. "
            "Isi di file .env untuk menjalankan Discord bot."
        )
    return ""