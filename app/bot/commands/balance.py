import discord
from discord import app_commands
from discord.ext import commands

from app.core.logger import get_logger
from app.core.result import ServiceResult
from app.services import wallet_service

logger = get_logger(__name__)


# ============================================================
# RESPONSE MAPPING — branch on result.code, NEVER parse message
# ============================================================
def map_balance_response(result: ServiceResult) -> str:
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
        return f"💰 Saldo kamu: **{balance}** kredit"

    if code == "not_found":
        return (
            "⚠️ Kamu belum terdaftar di Meru.ai.\n"
            "Ketik `/start` dulu ya untuk daftar & dapat kredit gratis."
        )

    if code == "invalid_input":
        return "⚠️ Input tidak valid."

    if code == "error":
        return "⚠️ Terjadi kesalahan internal. Coba beberapa saat lagi."

    # Unknown code → generic safe
    return "⚠️ Terjadi kesalahan. Coba lagi nanti."


# ============================================================
# HANDLER — pure async function (DI wallet_service untuk testability)
# ============================================================
async def handle_balance(
    interaction: discord.Interaction,
    wallet_svc=wallet_service,
) -> None:
    """
    Handle /balance. Testable offline.

    Flow:
    1. Extract Discord identity (numeric user id, stringified).
    2. Call wallet_service.get_balance (read-only).
    3. Map ServiceResult → safe message.
    4. Respond EXACTLY ONCE.
    """
    # Identity: canonical numeric id (immutable).
    # TIDAK menerima parameter user_id dari caller.
    discord_id = str(interaction.user.id)

    try:
        result: ServiceResult = wallet_svc.get_balance(discord_id)
    except Exception as e:
        # Service exception → log minimal (no raw exc), respond safe.
        logger.error(f"/balance service exception: {type(e).__name__}")
        try:
            await interaction.response.send_message(
                "⚠️ Terjadi kesalahan internal. Coba beberapa saat lagi.",
                ephemeral=True,
            )
        except Exception as send_err:
            logger.warning(
                f"/balance gagal kirim error response: {type(send_err).__name__}"
            )
        return

    message = map_balance_response(result)
    try:
        await interaction.response.send_message(message, ephemeral=True)
    except Exception as e:
        logger.warning(f"/balance gagal kirim response: {type(e).__name__}")


# ============================================================
# COG — thin wrapper untuk registrasi slash command
# ============================================================
class BalanceCommand(commands.Cog):
    """Cog untuk /balance."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(
        name="balance",
        description="Lihat saldo kredit kamu saat ini",
    )
    async def balance(self, interaction: discord.Interaction) -> None:
        await handle_balance(interaction)