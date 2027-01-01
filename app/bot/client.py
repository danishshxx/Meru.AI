"""
Discord bot client — Foundation only.

Tanggung jawab:
- Lifecycle aman (startup/shutdown).
- Log yang tidak pernah membocorkan token.
- Instantiable tanpa koneksi Discord (untuk testing).

BUKAN tanggung jawab:
- Command / slash command / cog.
- User registration / wallet / billing.
- AI call / OpenRouter.
- Database access.
"""
from typing import Optional

import discord
from discord.ext import commands

from app.bot.config import (
    DiscordConfigError,
    get_discord_intents,
    validate_discord_config,
)
from app.core.config import settings
from app.core.logger import get_logger

logger = get_logger(__name__)


class MeruBot(commands.Bot):
    """
    Discord bot Meru.ai.

    Sprint 3 Commit 1: hanya lifecycle. Tidak ada command/cog.
    """

    def __init__(self, intents: Optional[discord.Intents] = None):
        super().__init__(
            command_prefix="!",  # placeholder; nanti kita pakai slash command
            intents=intents if intents is not None else get_discord_intents(),
            # Disable default help command — kita pakai slash command, bukan prefix.
            # Ini juga bikin bot.commands kosong saat fresh instance.
            help_command=None,
        )
        self._commands_synced = False

    # ------------------------------------------------------------
    # LIFECYCLE HOOKS
    # ------------------------------------------------------------
    async def setup_hook(self) -> None:
        """
        Dipanggil discord.py SEBELUM login.
        Register command cogs (offline-safe, no network).
        """
        from app.bot.commands.start import StartCommand
        from app.bot.commands.balance import BalanceCommand
        from app.bot.commands.mode import ModeCommand
        from app.bot.commands.clear import ClearCommand

        await self.add_cog(StartCommand(self))
        await self.add_cog(BalanceCommand(self))
        await self.add_cog(ModeCommand(self))
        await self.add_cog(ClearCommand(self))
        logger.info("MeruBot setup_hook — command cogs loaded.")

    async def on_ready(self) -> None:
        """Dipanggil saat bot fully connected & siap menerima event."""
        user = self.user
        if user is None:
            logger.info("MeruBot ready (user info belum tersedia).")
            return
        logger.info(
            f"MeruBot ready: {user} (id={user.id}) "
            f"di {len(self.guilds)} guild."
        )

        # Sync slash commands sekali per proses (hindari spam Discord API).
        if not self._commands_synced:
            try:
                synced = await self.tree.sync()
                logger.info(f"Synced {len(synced)} slash command(s).")
                self._commands_synced = True
            except Exception as e:
                logger.warning(f"Slash command sync failed: {type(e).__name__}")

    async def on_disconnect(self) -> None:
        logger.info("MeruBot terputus dari Discord.")

    async def on_resumed(self) -> None:
        logger.info("MeruBot kembali terhubung (resumed).")


# ================================================================
# FACTORY & ENTRY HELPERS
# ================================================================
def create_bot(intents: Optional[discord.Intents] = None) -> MeruBot:
    """
    Factory: instantiate bot tanpa menyentuh token.
    Aman untuk dipanggil offline & di test.
    """
    return MeruBot(intents=intents)


def run_bot() -> None:
    """
    Baca token dari settings & jalankan bot (blocking).

    Dipanggil dari main.py.

    Keamanan:
    - Token dibaca sekali dari settings.
    - Token TIDAK pernah di-log.
    - Exception dari discord.py disanitasi: kalau somehow token muncul
      di message, kita raise DiscordConfigError generik.
    """
    error = validate_discord_config()
    if error:
        raise DiscordConfigError(error)

    # Baca token sekali — tidak pernah di-log
    token = settings.MERU_DISCORD_TOKEN

    bot = create_bot()
    logger.info("Memulai MeruBot...")

    try:
        # log_handler=None → pakai logger kita, bukan default discord.py
        bot.run(token, log_handler=None)
    except KeyboardInterrupt:
        logger.info("MeruBot dihentikan oleh user (KeyboardInterrupt).")
    except Exception as e:
        # Defensive: pastikan token tidak propagate via exception
        msg = str(e)
        if token and token in msg:
            logger.error(
                f"MeruBot gagal start: {type(e).__name__} "
                f"(detail disembunyikan untuk keamanan)."
            )
            raise DiscordConfigError(
                "MeruBot gagal start. Detail disembunyikan untuk keamanan."
            ) from None
        logger.error(f"MeruBot gagal start: {type(e).__name__}")
        raise