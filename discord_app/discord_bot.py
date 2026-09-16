import os
import uuid
import logging

import discord
from discord import app_commands
from discord.ext import commands
from dotenv import load_dotenv

from database.db_queries import (
    get_user,
    add_user,
    update_saldo,
    update_mode,
    reset_session,
    add_saldo,  # <-- fungsi baru untuk admin
)
from services.ai_gemini import generate_answer

logger = logging.getLogger(__name__)

# ============================================================
# LOAD KONFIGURASI ADMIN DARI ENV
# ============================================================
load_dotenv()

ADMIN_GUILD_ID_RAW = os.getenv("ADMIN_GUILD_ID")
ADMIN_DISCORD_ID_RAW = os.getenv("ADMIN_DISCORD_ID")

# Validasi & konversi ke int
try:
    ADMIN_GUILD_ID = int(ADMIN_GUILD_ID_RAW) if ADMIN_GUILD_ID_RAW else None
except ValueError:
    logger.error("❌ ADMIN_GUILD_ID harus berupa angka (ID server Discord).")
    ADMIN_GUILD_ID = None

try:
    ADMIN_DISCORD_ID = int(ADMIN_DISCORD_ID_RAW) if ADMIN_DISCORD_ID_RAW else None
except ValueError:
    logger.error("❌ ADMIN_DISCORD_ID harus berupa angka (ID user Discord).")
    ADMIN_DISCORD_ID = None

if ADMIN_GUILD_ID is None or ADMIN_DISCORD_ID is None:
    logger.warning(
        "⚠️ ADMIN_GUILD_ID / ADMIN_DISCORD_ID belum diset di .env. "
        "Command admin tidak akan muncul."
    )


# ============================================================
# System prompt per mode (sinkron dengan Telegram)
# ============================================================
SYSTEM_PROMPTS = {
    "general": (
        "Kamu adalah asisten AI yang ramah, santai, dan jelas. "
        "Jawab dengan singkat tapi informatif."
    ),
    "coding": (
        "Kamu adalah senior software engineer. "
        "Jawab dengan penjelasan teknis + contoh kode yang rapi. "
        "Selalu bungkus kode dalam blok kode."
    ),
    "research": (
        "Kamu adalah seorang peneliti. "
        "Jawab dengan penjelasan mendalam, terstruktur, dan sebutkan konteks/rujukan bila perlu."
    ),
}


# ============================================================
# UI View: Tombol pilih mode
# ============================================================
class ModeView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=60)

    async def _handle_mode(
        self,
        interaction: discord.Interaction,
        mode_db: str,
        mode_label: str,
    ):
        """
        Helper yang dipanggil tiap tombol.
        Operasi DB lokal cepat -> TIDAK perlu defer.
        Gunakan interaction.response.edit_message() -> jawab + edit sekaligus.
        """
        try:
            user = get_user(interaction.user.id)
            if user is None:
                await interaction.response.send_message(
                    "Kamu belum terdaftar. Ketik `/start` dulu ya 🙏",
                    ephemeral=True,
                )
                return

            success = update_mode(interaction.user.id, mode_db)
            if not success:
                await interaction.response.send_message(
                    "⚠️ Gagal mengubah mode. Coba lagi.",
                    ephemeral=True,
                )
                return

            await interaction.response.edit_message(
                content=(
                    f"🎛 **Mode aktif:** {mode_label}\n\n"
                    f"Kirim pertanyaanmu sekarang, AI akan menyesuaikan gaya jawabannya."
                ),
                view=None,
            )

        except Exception as e:
            logger.error(f"❌ Error di _handle_mode: {e}", exc_info=True)
            try:
                if interaction.response.is_done():
                    await interaction.followup.send(
                        "⚠️ Terjadi kesalahan saat mengubah mode.", ephemeral=True
                    )
                else:
                    await interaction.response.send_message(
                        "⚠️ Terjadi kesalahan saat mengubah mode.", ephemeral=True
                    )
            except Exception as final_err:
                logger.error(f"❌ Gagal kirim pesan error: {final_err}")

    @discord.ui.button(label="💬 Chat Biasa", style=discord.ButtonStyle.primary)
    async def btn_general(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._handle_mode(interaction, "general", "💬 Chat Biasa")

    @discord.ui.button(label="💻 Mode Coding", style=discord.ButtonStyle.success)
    async def btn_coding(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._handle_mode(interaction, "coding", "💻 Mode Coding")

    @discord.ui.button(label="🔬 Mode Riset", style=discord.ButtonStyle.danger)
    async def btn_research(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._handle_mode(interaction, "research", "🔬 Mode Riset")


# ============================================================
# BOT CLIENT
# ============================================================
class OmnichannelBot(commands.Bot):
    def __init__(self):
        intents = discord.Intents.default()
        intents.message_content = True
        intents.guilds = True
        intents.messages = True

        super().__init__(command_prefix="!", intents=intents)

    async def setup_hook(self):
        """
        Sinkronisasi slash commands:
        - Global: /start, /clear, /mode (muncul di semua server & DM)
        - Guild-scoped: /addsaldo, /cekuser (hanya di ADMIN_GUILD_ID)
        """
        # 1. Sync command GLOBAL (public)
        try:
            synced_global = await self.tree.sync()
            logger.info(f"✅ Sinkronisasi GLOBAL: {len(synced_global)} command.")
        except Exception as e:
            logger.error(f"❌ Gagal sync global commands: {e}", exc_info=True)

        # 2. Sync command GUILD-SCOPED (admin) ke server private
        if ADMIN_GUILD_ID is not None:
            try:
                guild_obj = discord.Object(id=ADMIN_GUILD_ID)
                # Salin command yang didekorasi @app_commands.guilds ke tree lokal guild ini
                self.tree.copy_global_to(guild=guild_obj)
                synced_guild = await self.tree.sync(guild=guild_obj)
                logger.info(
                    f"✅ Sinkronisasi GUILD {ADMIN_GUILD_ID}: "
                    f"{len(synced_guild)} command."
                )
            except Exception as e:
                logger.error(f"❌ Gagal sync guild commands: {e}", exc_info=True)
        else:
            logger.warning("⚠️ Lewati sync guild: ADMIN_GUILD_ID tidak diset.")


bot = OmnichannelBot()


# ============================================================
# SLASH COMMAND PUBLIC: /start
# ============================================================
@bot.tree.command(name="start", description="Daftar & dapatkan 15 koin gratis")
async def slash_start(interaction: discord.Interaction):
    user_id = interaction.user.id
    username = interaction.user.name

    try:
        user = get_user(user_id)

        if user is None:
            session_id = str(uuid.uuid4())
            add_user(telegram_id=user_id, username=username, session_id=session_id)
            logger.info(f"👤 Registrasi user Discord baru: {user_id}")

            await interaction.response.send_message(
                f"Halo **{interaction.user.display_name}**! 👋\n\n"
                "Selamat datang di **AI Bot**.\n"
                "Kamu mendapatkan **15 koin gratis** untuk mencoba. 🎁\n\n"
                "**Perintah yang tersedia:**\n"
                "• `/mode`  — ganti mode AI (General/Coding/Riset)\n"
                "• `/clear` — reset sesi obrolan\n\n"
                "Langsung kirim pertanyaanmu ya! 🚀"
            )
        else:
            await interaction.response.send_message(
                f"Halo lagi, **{interaction.user.display_name}**! 👋\n"
                f"Sisa koin kamu: **{user['saldo_koin']}** 🪙\n"
                f"Mode aktif: **{user['active_mode']}**\n\n"
                "Kirim pertanyaanmu atau ketik `/mode` untuk ganti mode."
            )

    except Exception as e:
        logger.error(f"❌ Error di /start Discord untuk {user_id}: {e}", exc_info=True)
        try:
            await interaction.response.send_message(
                "⚠️ Terjadi kesalahan saat memproses /start.", ephemeral=True
            )
        except Exception:
            pass


# ============================================================
# SLASH COMMAND PUBLIC: /clear
# ============================================================
@bot.tree.command(name="clear", description="Reset sesi obrolan dengan AI")
async def slash_clear(interaction: discord.Interaction):
    user_id = interaction.user.id

    try:
        user = get_user(user_id)
        if user is None:
            await interaction.response.send_message(
                "Kamu belum terdaftar. Ketik `/start` dulu ya 🙏",
                ephemeral=True,
            )
            return

        new_session_id = str(uuid.uuid4())
        success = reset_session(user_id, new_session_id)

        if success:
            await interaction.response.send_message(
                "🧹 **Memori AI telah di-reset.**\n"
                "AI sudah melupakan obrolan sebelumnya dan siap memulai topik baru."
            )
        else:
            await interaction.response.send_message(
                "⚠️ Gagal reset sesi. Coba beberapa saat lagi.", ephemeral=True
            )

    except Exception as e:
        logger.error(f"❌ Error di /clear Discord untuk {user_id}: {e}", exc_info=True)
        try:
            await interaction.response.send_message(
                "⚠️ Terjadi kesalahan saat reset sesi.", ephemeral=True
            )
        except Exception:
            pass


# ============================================================
# SLASH COMMAND PUBLIC: /mode
# ============================================================
@bot.tree.command(name="mode", description="Pilih mode AI (General/Coding/Riset)")
async def slash_mode(interaction: discord.Interaction):
    user_id = interaction.user.id

    try:
        user = get_user(user_id)
        if user is None:
            await interaction.response.send_message(
                "Kamu belum terdaftar. Ketik `/start` dulu ya 🙏",
                ephemeral=True,
            )
            return

        await interaction.response.send_message(
            f"🎛 **Pilih mode AI yang ingin kamu gunakan:**\n\n"
            f"Mode saat ini: **{user['active_mode']}**",
            view=ModeView(),
        )

    except Exception as e:
        logger.error(f"❌ Error di /mode Discord untuk {user_id}: {e}", exc_info=True)
        try:
            await interaction.response.send_message(
                "⚠️ Terjadi kesalahan saat menampilkan mode.", ephemeral=True
            )
        except Exception:
            pass


# ============================================================
# SLASH COMMAND ADMIN: /addsaldo
# Hanya muncul & bisa dipakai di ADMIN_GUILD_ID
# ============================================================
@bot.tree.command(name="addsaldo", description="[ADMIN] Tambah saldo koin user")
@app_commands.guilds(discord.Object(id=ADMIN_GUILD_ID) if ADMIN_GUILD_ID else None)
@app_commands.describe(
    user_id="ID Telegram/Discord user yang mau ditambah saldonya",
    amount="Jumlah koin yang mau ditambahkan (harus positif)",
)
async def slash_addsaldo(
    interaction: discord.Interaction,
    user_id: int,
    amount: int,
):
    # ---- LAPIS 2: Validasi admin (pertahanan tambahan) ----
    if ADMIN_DISCORD_ID is None or interaction.user.id != ADMIN_DISCORD_ID:
        await interaction.response.send_message(
            "🚫 Command ini hanya untuk admin.",
            ephemeral=True,
        )
        return

    # Validasi input
    if amount <= 0:
        await interaction.response.send_message(
            "⚠️ Amount harus lebih besar dari 0.",
            ephemeral=True,
        )
        return

    try:
        # Cek user target dulu biar bisa kasih feedback jelas
        target_user = get_user(user_id)
        if target_user is None:
            await interaction.response.send_message(
                f"❌ User dengan ID `{user_id}` tidak ditemukan di database.",
                ephemeral=True,
            )
            return

        # Panggil fungsi add_saldo dari db_queries
        success = add_saldo(user_id, amount)
        if not success:
            await interaction.response.send_message(
                "⚠️ Gagal menambah saldo. Cek log untuk detailnya.",
                ephemeral=True,
            )
            return

        # Ambil data terbaru untuk menampilkan saldo akhir
        updated_user = get_user(user_id)
        sisa = updated_user["saldo_koin"] if updated_user else "?"

        await interaction.response.send_message(
            f"💰 **Topup berhasil!**\n\n"
            f"User: `{user_id}`\n"
            f"Ditambahkan: **+{amount}** koin\n"
            f"Saldo sekarang: **{sisa}** 🪙",
            ephemeral=True,  # hanya admin yang lihat
        )
        logger.info(f"👑 ADMIN {interaction.user.id} topup {amount} koin ke user {user_id}")

    except Exception as e:
        logger.error(f"❌ Error di /addsaldo: {e}", exc_info=True)
        try:
            await interaction.response.send_message(
                "⚠️ Terjadi kesalahan saat topup.", ephemeral=True
            )
        except Exception:
            pass


# ============================================================
# SLASH COMMAND ADMIN: /cekuser
# Hanya muncul & bisa dipakai di ADMIN_GUILD_ID
# ============================================================
@bot.tree.command(name="cekuser", description="[ADMIN] Cek detail user berdasarkan ID")
@app_commands.guilds(discord.Object(id=ADMIN_GUILD_ID) if ADMIN_GUILD_ID else None)
@app_commands.describe(
    user_id="ID Telegram/Discord user yang mau dicek (kosongkan untuk cek diri sendiri)",
)
async def slash_cekuser(
    interaction: discord.Interaction,
    user_id: int | None = None,
):
    # ---- LAPIS 2: Validasi admin ----
    if ADMIN_DISCORD_ID is None or interaction.user.id != ADMIN_DISCORD_ID:
        await interaction.response.send_message(
            "🚫 Command ini hanya untuk admin.",
            ephemeral=True,
        )
        return

    target_id = user_id if user_id is not None else interaction.user.id

    try:
        user = get_user(target_id)
        if user is None:
            await interaction.response.send_message(
                f"❌ User dengan ID `{target_id}` tidak ditemukan di database.",
                ephemeral=True,
            )
            return

        # Bangun tampilan info user (ephemeral, hanya admin yang lihat)
        info = (
            f"📋 **Detail User**\n\n"
            f"🆔 ID: `{user['telegram_id']}`\n"
            f"👤 Username: `{user['username'] or '-'}`\n"
            f"🪙 Saldo: **{user['saldo_koin']}** koin\n"
            f"🎛 Mode aktif: **{user['active_mode']}**\n"
            f"🔑 Session ID: `{user['session_id']}`\n"
            f"📅 Terdaftar: `{user['created_at']}`"
        )

        await interaction.response.send_message(info, ephemeral=True)
        logger.info(f"👑 ADMIN {interaction.user.id} cek user {target_id}")

    except Exception as e:
        logger.error(f"❌ Error di /cekuser: {e}", exc_info=True)
        try:
            await interaction.response.send_message(
                "⚠️ Terjadi kesalahan saat cek user.", ephemeral=True
            )
        except Exception:
            pass


# ============================================================
# EVENT: on_message (chat teks biasa)
# ============================================================
@bot.event
async def on_message(message: discord.Message):
    if message.author.bot:
        return
    if message.content.startswith("!"):
        return

    user_id = message.author.id
    user_text = (message.content or "").strip()

    if not user_text:
        return

    processing_msg: discord.Message | None = None

    try:
        user = get_user(user_id)
        if user is None:
            await message.reply("Kamu belum terdaftar. Ketik `/start` dulu ya 🙏")
            return

        if user["saldo_koin"] <= 0:
            await message.reply(
                "🪙 **Saldo koin habis.**\n\n"
                "Silakan topup dulu yak biar bisa lanjut ngobrol. 😄"
            )
            return

        processing_msg = await message.reply("⏳ *Memproses...*")

        active_mode = user["active_mode"] or "general"
        system_instruction = SYSTEM_PROMPTS.get(active_mode, SYSTEM_PROMPTS["general"])

        # Blocking call -> jalankan di executor
        loop = bot.loop
        answer = await loop.run_in_executor(
            None,
            lambda: generate_answer(
                prompt=user_text,
                history=[],
                system_instruction=system_instruction,
            ),
        )

        update_saldo(user_id, -1)

        MAX_LEN = 1900
        if len(answer) > MAX_LEN:
            first_part = answer[:MAX_LEN]
            rest = answer[MAX_LEN:]

            try:
                await processing_msg.edit(content=first_part)
            except Exception as e:
                logger.warning(f"⚠️ Gagal edit pesan panjang: {e}")
                await processing_msg.edit(content=answer[:MAX_LEN])

            for i in range(0, len(rest), MAX_LEN):
                await message.channel.send(rest[i : i + MAX_LEN])
        else:
            try:
                await processing_msg.edit(content=answer)
            except Exception as e:
                logger.warning(f"⚠️ Gagal edit pesan: {e}")
                await message.channel.send(answer)

        sisa = user["saldo_koin"] - 1
        if 0 < sisa <= 3:
            await message.channel.send(
                f"⚠️ Sisa koin kamu tinggal **{sisa}**. Topup dulu ya!"
            )

    except Exception as e:
        logger.error(f"❌ Error di on_message Discord untuk {user_id}: {e}", exc_info=True)
        if processing_msg is not None:
            try:
                await processing_msg.edit(content="⚠️ Terjadi kesalahan. Coba lagi ya.")
            except Exception:
                await message.reply("⚠️ Terjadi kesalahan. Coba lagi ya.")
        else:
            await message.reply("⚠️ Terjadi kesalahan. Coba lagi ya.")