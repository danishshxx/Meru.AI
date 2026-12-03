import discord
from discord import app_commands
from discord.ext import commands

from app.core.logger import get_logger
from app.core.result import ServiceResult
from app.services import session_service

logger = get_logger(__name__)


# ============================================================
# RESPONSE MAPPING — branch on result.code, NEVER parse message
# ============================================================
def map_clear_response(result: ServiceResult) -> str:
    """
    Map ServiceResult → user-facing message.
    Tidak pernah bocorkan detail internal.
    """
    code = result.code

    if code == "success":
        return (
            "🧹 Sesi aktif direset.\n"
            "Percakapan berikutnya akan dimulai sebagai topik baru."
        )

    if code == "already_processed":
        return (
            "ℹ️ Tidak ada sesi aktif untuk direset.\n"
            "Percakapan berikutnya sudah mulai fresh."
        )

    if code == "not_found":
        return (
            "⚠️ Kamu belum terdaftar di Meru.ai.\n"
            "Ketik `/start` dulu ya."
        )

    if code == "invalid_input":
        return "⚠️ Input tidak valid."

    if code == "error":
        return "⚠️ Terjadi kesalahan internal. Coba beberapa saat lagi."

    # Unknown code → generic safe
    return "⚠️ Terjadi kesalahan. Coba lagi nanti."


# ============================================================
# HANDLER — pure async function (DI session_service untuk testability)
# ============================================================
async def handle_clear(
    interaction: discord.Interaction,
    session_svc=session_service,
) -> None:
    """
    Handle /clear. Testable offline.

    Flow:
    1. Extract Discord identity (numeric user id, stringified).
    2. Call session_service.clear_session(discord_id).
    3. Map ServiceResult → safe message.
    4. Respond EXACTLY ONCE.
    """
    discord_id = str(interaction.user.id)

    try:
        result: ServiceResult = session_svc.clear_session(discord_id)
    except Exception as e:
        logger.error(f"/clear service exception: {type(e).__name__}")
        try:
            await interaction.response.send_message(
                "⚠️ Terjadi kesalahan internal. Coba beberapa saat lagi.",
                ephemeral=True,
            )
        except Exception as send_err:
            logger.warning(
                f"/clear gagal kirim error response: {type(send_err).__name__}"
            )
        return

    message = map_clear_response(result)
    try:
        await interaction.response.send_message(message, ephemeral=True)
    except Exception as e:
        logger.warning(f"/clear gagal kirim response: {type(e).__name__}")


# ============================================================
# COG — thin wrapper untuk registrasi slash command
# ============================================================
class ClearCommand(commands.Cog):
    """Cog untuk /clear."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(
        name="clear",
        description="Reset sesi percakapan aktif kamu",
    )
    async def clear(self, interaction: discord.Interaction) -> None:
        await handle_clear(interaction)