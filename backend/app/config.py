"""
Central configuration, loaded from environment variables (.env in local dev,
platform env vars in production/Render).
"""
import os
from dotenv import load_dotenv

load_dotenv()


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


class Settings:
    # monday.com
    MONDAY_API_TOKEN: str = _env("MONDAY_API_TOKEN")
    MONDAY_DEALS_BOARD_ID: str = _env("MONDAY_DEALS_BOARD_ID")
    MONDAY_WORK_ORDERS_BOARD_ID: str = _env("MONDAY_WORK_ORDERS_BOARD_ID")
    MONDAY_API_URL: str = "https://api.monday.com/v2"
    MONDAY_API_VERSION: str = "2024-10"

    # LLM (Groq by default -- OpenAI-compatible chat completions API)
    GROQ_API_KEY: str = _env("GROQ_API_KEY")
    GROQ_MODEL: str = _env("GROQ_MODEL", "llama-3.3-70b-versatile")
    GROQ_BASE_URL: str = _env("GROQ_BASE_URL", "https://api.groq.com/openai/v1")

    # App
    ALLOWED_ORIGINS: str = _env("ALLOWED_ORIGINS", "*")
    BOARD_CACHE_TTL_SECONDS: int = int(_env("BOARD_CACHE_TTL_SECONDS", "120") or "120")
    PORT: int = int(_env("PORT", "8000") or "8000")

    def is_monday_configured(self) -> bool:
        return bool(self.MONDAY_API_TOKEN and self.MONDAY_DEALS_BOARD_ID and self.MONDAY_WORK_ORDERS_BOARD_ID)

    def is_llm_configured(self) -> bool:
        return bool(self.GROQ_API_KEY)


settings = Settings()
