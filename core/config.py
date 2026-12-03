from functools import lru_cache
from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # xAI / Grok
    XAI_API_KEY: str = "changeme"
    XAI_BASE_URL: str = "https://api.x.ai/v1"
    MODEL_NAME: str = "grok-4-1"
    MODEL_SETTINGS_ENCRYPTION_KEY: SecretStr = SecretStr("")

    # Pipeline concurrency
    MAX_CONCURRENCY: int = 5
    MAX_LLM_RETRIES: int = 3
    MAX_LLM_TRANSPORT_RETRIES: int = 5
    LLM_RETRY_MIN_WAIT: float = 1.0
    LLM_RETRY_MAX_WAIT: float = 10.0

    # Storage
    CACHE_DIR: str = "./cache"
    UPLOAD_DIR: str = "./uploads"
    SAVED_JOBS_FILE: str = "./cache/saved_jobs.json"
    DATABASE_URL: str = ""

    # Feishu is opt-in and uses the workbench's PostgreSQL configuration.
    FEISHU_BOT_ENABLED: bool = False
    FEISHU_APP_ID: str = ""
    FEISHU_APP_SECRET: SecretStr = SecretStr("")
    FEISHU_INTERNAL_TOKEN: SecretStr = SecretStr("")
    FEISHU_ALLOWED_OPEN_IDS: str = ""
    FEISHU_ALLOWED_TENANT: str = ""
    FEISHU_WORKBENCH_URL: str = "http://127.0.0.1:8193"
    FEISHU_BACKEND_URL: str = "http://127.0.0.1:8193"

    # App
    LOG_LEVEL: str = "INFO"
    CORS_ORIGINS: str = "http://localhost:3000,http://localhost:5173"

    @property
    def cors_origins_list(self) -> list[str]:
        return [o.strip() for o in self.CORS_ORIGINS.split(",") if o.strip()]


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
