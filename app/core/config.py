import os
from dotenv import load_dotenv

# Load .env lebih awal
load_dotenv()


class Settings:
    """Konfigurasi aplikasi Meru AI."""

    def __init__(self) -> None:
        # ---- Discord (untuk Sprint 3) ----
        self.DISCORD_TOKEN: str = os.getenv("DISCORD_TOKEN", "")
        self.ADMIN_GUILD_ID: str = os.getenv("ADMIN_GUILD_ID", "")
        self.ADMIN_DISCORD_ID: str = os.getenv("ADMIN_DISCORD_ID", "")

        # ---- OpenRouter (untuk Sprint 2) ----
        self.OPENROUTER_API_KEY: str = os.getenv("OPENROUTER_API_KEY", "")
        self.OPENROUTER_BASE_URL: str = os.getenv(
            "OPENROUTER_BASE_URL", "https://openrouter.ai/api/v1"
        )

        # ---- Database ----
        # Bisa di-override oleh test via env MERU_DB_PATH
        self.DB_PATH: str = os.getenv("MERU_DB_PATH", "meru.db")

        # ---- Business defaults ----
        self.INITIAL_BONUS_CREDITS: int = int(os.getenv("INITIAL_BONUS_CREDITS", "15"))

        # ---- Logging ----
        self.LOG_LEVEL: str = os.getenv("LOG_LEVEL", "INFO").upper()


# Singleton
settings = Settings()