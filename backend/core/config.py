"""Application settings, loaded from environment variables / .env.

Secrets (API keys, bot token, vault key) are only ever read from the environment,
never hard-coded. `Settings.safe_dict()` gives a redacted view for logs/diagnostics.
"""
from __future__ import annotations

from datetime import date, datetime, timezone
from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT_DIR = Path(__file__).resolve().parents[2]

SECRET_FIELDS = {
    "llm_api_key", "embedding_api_key", "telegram_bot_token", "telegram_webhook_secret",
    "smtp_password", "session_secret", "token_vault_key", "pseudonym_secret", "database_url",
}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=str(ROOT_DIR / ".env"), extra="ignore")

    app_name: str = "Freight Hold Assistant"
    app_env: str = "development"
    debug: bool = False
    api_host: str = "127.0.0.1"
    api_port: int = 8000
    api_base_url: str = "http://127.0.0.1:8000/api/v1"
    public_app_url: str = "http://127.0.0.1:8501"

    database_url: str = "postgresql+psycopg://app_user:devpass@127.0.0.1:5432/freight_assistant"

    source_data_dir: Path = ROOT_DIR.parent / "Capstone2_student"
    var_dir: Path = ROOT_DIR / "var"
    scenario_today: date | None = date(2026, 11, 20)

    # LLM
    llm_provider: str = "offline"
    llm_base_url: str = "https://api.openai.com/v1"
    llm_model: str = "offline-template-v1"
    llm_api_key: str = ""
    llm_timeout_seconds: float = 30.0
    llm_max_retries: int = 2
    llm_price_input_per_m: float = 0.0
    llm_price_output_per_m: float = 0.0

    # Embeddings
    embedding_provider: str = "local_lsa"
    embedding_model: str = "local-lsa-256"
    embedding_base_url: str = "https://api.openai.com/v1"
    embedding_api_key: str = ""
    embedding_dim: int = 256
    embedding_price_per_m: float = 0.0

    # Telegram
    telegram_mode: str = "simulator"
    telegram_api_base: str = "http://127.0.0.1:8082"
    telegram_bot_token: str = "test-token"
    telegram_webhook_secret: str = ""
    telegram_poll_interval_seconds: float = 2.0

    # SMTP
    smtp_host: str = "127.0.0.1"
    smtp_port: int = 1026
    smtp_username: str = ""
    smtp_password: str = ""
    smtp_from: str = "freight-hold-assistant@selatbestari.example"
    smtp_use_tls: bool = False

    review_reminder_minutes: int = 120

    # Security
    session_secret: str = "dev-only-change-me"
    session_ttl_minutes: int = 480
    login_rate_limit_per_minute: int = 10
    api_rate_limit_per_minute: int = 240

    # Privacy
    privacy_masking_enabled: bool = True
    external_ai_allow_unmasked_data: bool = False
    token_vault_key: str = ""
    pseudonym_secret: str = "dev-only-pseudonym-secret"

    log_level: str = "INFO"
    max_message_chars: int = 2000
    max_upload_mb: int = 20

    rag_top_k: int = Field(default=5)
    prompt_dir: Path = ROOT_DIR / "prompts"

    # ---- derived paths ----
    @property
    def exports_dir(self) -> Path:
        return Path(self.source_data_dir) / "exports"

    @property
    def company_dir(self) -> Path:
        return Path(self.source_data_dir) / "company_files"

    @property
    def ocr_cache_dir(self) -> Path:
        return Path(self.var_dir) / "ocr_cache"

    @property
    def protected_dir(self) -> Path:
        return Path(self.var_dir) / "protected"

    @property
    def index_dir(self) -> Path:
        return Path(self.var_dir) / "index"

    def today(self) -> date:
        return self.scenario_today or datetime.now(timezone.utc).date()

    def safe_dict(self) -> dict:
        out = {}
        for k, v in self.model_dump().items():
            if k in SECRET_FIELDS:
                out[k] = "***" if v else ""
            else:
                out[k] = str(v)
        return out


@lru_cache
def get_settings() -> Settings:
    s = Settings()
    Path(s.var_dir).mkdir(parents=True, exist_ok=True)
    return s
