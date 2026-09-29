import discord
from discord import app_commands
from discord.ext import commands

from app.core.logger import get_logger
from app.core.result import ServiceResult
from app.services import user_service

logger = get_logger(__name__)


# ============================================================
# RESPONSE MAPPING — branch on result.code, NEVER parse message
# ============================================================
def map_start_response(result: ServiceResult) -> str:
    """
    Map ServiceResult → user-facing message.
    Tidak pernah bocorkan detail internal (SQL, path, traceback).
    """
    code = result.code

    if code == "success":
        balance = 0
        if result.data and "balance" in result.data:
            try:
                balance = int(result.data["balance"])
            except (TypeError, ValueError):
                balance = 0
        return (
            f"Halo! 👋 Selamat datang di **Meru.ai**.\n"
            f"Kamu dapat **{balance} kredit gratis** untuk mulai. 🎁\n\n"
            f"Kirim pertanyaan atau tunggu command lain menyusul."
        )

    if code == "already_processed":
        return (
            "Halo lagi! 👋 Kamu sudah terdaftar sebelumnya.\n"
            "Command lain akan segera hadir."
        )

    if code == "invalid_input":
        return "⚠️ Input tidak valid. Coba lagi."

    if code == "not_found":
        # Tidak normal untuk /start, tapi tetap safe.
        return "⚠️ Terjadi kesalahan. Coba lagi nanti."

    if code == "error":
        return "⚠️ Terjadi kesalahan internal. Coba beberapa saat lagi."

    # Unknown code → generic safe
    return "⚠️ Terjadi kesalahan. Coba lagi nanti."


# ============================================================
# HANDLER — pure async function (DI user_service untuk testability)
# ============================================================
async def handle_start(
    interaction: discord.Interaction,
    user_svc=user_service,
) -> None:
    """
    Handle /start. Testable offline.

    Flow:
    1. Extract Discord identity (numeric user id, stringified).
    2. Call user_service.register_user (idempotent).
    3. Map ServiceResult → safe message.
    4. Respond EXACTLY ONCE.
    """
    # Identity: canonical numeric id (immutable)
    discord_id = str(interaction.user.id)
    # Username hanya sebagai label — BUKAN identity.
    username = getattr(interaction.user, "name", "") or ""

    try:
        result: ServiceResult = user_svc.register_user(
            discord_id=discord_id,
            username=username,
        )
    except Exception as e:
        # Service exception → log minimal (no raw exc), respond safe.
        logger.error(f"/start service exception: {type(e).__name__}")
        try:
            await interaction.response.send_message(
                "⚠️ Terjadi kesalahan internal. Coba beberapa saat lagi.",
                ephemeral=True,
            )
        except Exception as send_err:
            logger.warning(
                f"/start gagal kirim error response: {type(send_err).__name__}"
            )
        return

    message = map_start_response(result)
    try:
        await interaction.response.send_message(message, ephemeral=True)
    except Exception as e:
        logger.warning(f"/start gagal kirim response: {type(e).__name__}")


# ============================================================
# COG — thin wrapper untuk registrasi slash command
# ============================================================
class StartCommand(commands.Cog):
    """Cog untuk /start."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(
        name="start",
        description="Daftar di Meru.ai & dapatkan kredit gratis",
    )
    async def start(self, interaction: discord.Interaction) -> None:
        await handle_start(interaction)