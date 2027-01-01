import discord
from discord import app_commands
from discord.ext import commands

from app.core.logger import get_logger
from app.core.result import ServiceResult
from app.services import session_service

logger = get_logger(__name__)


# Mode label untuk user-facing message
_MODE_LABELS = {
    "coding":   "💻 Coding",
    "research": "📚 Research",
    "academic": "🎓 Academic",
}


# ============================================================
# RESPONSE MAPPING — branch on result.code, NEVER parse message
# ============================================================
def map_mode_response(result: ServiceResult, mode: str) -> str:
    """
    Map ServiceResult → user-facing message.
    Tidak pernah bocorkan detail internal (SQL, path, traceback).
    """
    code = result.code
    label = _MODE_LABELS.get(mode, mode)

    if code == "success":
        return (
            f"🎛 Mode diubah ke **{label}**.\n"
            f"Sesi baru dimulai — AI akan menyesuaikan gaya jawabannya."
        )

    if code == "invalid_input":
        return "⚠️ Mode tidak valid. Pilihan: coding, research, academic."

    if code == "not_found":
        return (
            "⚠️ Kamu belum terdaftar di Meru.ai.\n"
            "Ketik `/start` dulu ya untuk daftar."
        )

    if code == "error":
        return "⚠️ Terjadi kesalahan internal. Coba beberapa saat lagi."

    # Unknown code → generic safe
    return "⚠️ Terjadi kesalahan. Coba lagi nanti."


# ============================================================
# HANDLER — pure async function (DI session_service untuk testability)
# ============================================================
async def handle_mode(
    interaction: discord.Interaction,
    mode_value: str,
    session_svc=session_service,
) -> None:
    """
    Handle /mode. Testable offline.

    Flow:
    1. Extract Discord identity (numeric user id, stringified).
    2. Call session_service.create_new_session(discord_id, mode).
    3. Map ServiceResult → safe message.
    4. Respond EXACTLY ONCE.
    """
    discord_id = str(interaction.user.id)

    # Defensive: reject invalid mode sebelum panggil service
    if mode_value not in _MODE_LABELS:
        try:
            await interaction.response.send_message(
                "⚠️ Mode tidak valid. Pilihan: coding, research, academic.",
                ephemeral=True,
            )
        except Exception as e:
            logger.warning(f"/mode gagal kirim invalid response: {type(e).__name__}")
        return

    try:
        result: ServiceResult = session_svc.create_new_session(
            discord_id=discord_id,
            mode=mode_value,
        )
    except Exception as e:
        logger.error(f"/mode service exception: {type(e).__name__}")
        try:
            await interaction.response.send_message(
                "⚠️ Terjadi kesalahan internal. Coba beberapa saat lagi.",
                ephemeral=True,
            )
        except Exception as send_err:
            logger.warning(
                f"/mode gagal kirim error response: {type(send_err).__name__}"
            )
        return

    message = map_mode_response(result, mode_value)
    try:
        await interaction.response.send_message(message, ephemeral=True)
    except Exception as e:
        logger.warning(f"/mode gagal kirim response: {type(e).__name__}")


# ============================================================
# COG — thin wrapper untuk registrasi slash command
# ============================================================
class ModeCommand(commands.Cog):
    """Cog untuk /mode."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(
        name="mode",
        description="Pilih mode AI: coding, research, atau academic",
    )
    @app_commands.choices(mode=[
        app_commands.Choice(name="💻 Coding", value="coding"),
        app_commands.Choice(name="📚 Research", value="research"),
        app_commands.Choice(name="🎓 Academic", value="academic"),
    ])
    async def mode(
        self,
        interaction: discord.Interaction,
        mode: app_commands.Choice[str],
    ) -> None:
        # Choice → value (str), lalu delegate ke handler
        await handle_mode(interaction, mode_value=mode.value)