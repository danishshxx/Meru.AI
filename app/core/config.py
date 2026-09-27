import os
from dotenv import load_dotenv

# Load .env lebih awal
load_dotenv()


class Settings:
    """Konfigurasi aplikasi Meru.ai."""

    def __init__(self) -> None:
        # ==================== DATABASE ====================
        self.DB_PATH: str = os.getenv("MERU_DB_PATH", "meru.db")
        self.INITIAL_BONUS_CREDITS: int = int(os.getenv("INITIAL_BONUS_CREDITS", "15"))

        # ==================== LOGGING ====================
        self.LOG_LEVEL: str = os.getenv("LOG_LEVEL", "INFO").upper()

        # ==================== DISCORD (Sprint 3) ====================
        self.MERU_DISCORD_TOKEN: str = (
            os.getenv("MERU_DISCORD_TOKEN", "").strip()
            or os.getenv("DISCORD_TOKEN", "").strip()
        )
        self.ADMIN_GUILD_ID: str = os.getenv("ADMIN_GUILD_ID", "")
        self.ADMIN_DISCORD_ID: str = os.getenv("ADMIN_DISCORD_ID", "")

        # ==================== OPENROUTER (Sprint 2) ====================
        self.OPENROUTER_API_KEY: str = os.getenv("OPENROUTER_API_KEY", "")
        self.OPENROUTER_BASE_URL: str = os.getenv(
            "OPENROUTER_BASE_URL", "https://openrouter.ai/api/v1"
        )

        # Optional attribution headers (OpenRouter recommended)
        self.OPENROUTER_SITE_URL: str = os.getenv("OPENROUTER_SITE_URL", "")
        self.OPENROUTER_APP_NAME: str = os.getenv("OPENROUTER_APP_NAME", "Meru.ai")

        # ---- Model per workflow (configurable, §7 brief) ----
        self.MERU_AI_CODING_MODEL: str = os.getenv(
            "MERU_AI_CODING_MODEL", "qwen/qwen3-coder:free"
        )
        self.MERU_AI_RESEARCH_MODEL: str = os.getenv(
            "MERU_AI_RESEARCH_MODEL", "nvidia/nemotron-3-ultra-550b-a55b:free"
        )
        self.MERU_AI_ACADEMIC_MODEL: str = os.getenv(
            "MERU_AI_ACADEMIC_MODEL", "meta-llama/llama-3.3-70b-instruct:free"
        )

        # ---- Cost efficiency knobs (§9 brief) ----
        self.MERU_AI_MAX_INPUT_CHARS: int = int(os.getenv("MERU_AI_MAX_INPUT_CHARS", "4000"))
        self.MERU_AI_MAX_OUTPUT_TOKENS: int = int(os.getenv("MERU_AI_MAX_OUTPUT_TOKENS", "2048"))
        self.MERU_AI_TEMPERATURE: float = float(os.getenv("MERU_AI_TEMPERATURE", "0.7"))

        # ---- HTTP timeouts (seconds) ----
        self.MERU_AI_CONNECT_TIMEOUT: float = float(os.getenv("MERU_AI_CONNECT_TIMEOUT", "10.0"))
        self.MERU_AI_READ_TIMEOUT: float = float(os.getenv("MERU_AI_READ_TIMEOUT", "60.0"))
        self.MERU_AI_WRITE_TIMEOUT: float = float(os.getenv("MERU_AI_WRITE_TIMEOUT", "30.0"))
        self.MERU_AI_POOL_TIMEOUT: float = float(os.getenv("MERU_AI_POOL_TIMEOUT", "10.0"))


# Singleton
settings = Settings()