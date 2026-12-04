import os
from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parent.parent.parent
DATA_DIR = BASE_DIR / "data"
DATASETS_DIR = DATA_DIR / "datasets"
DATA_DIR.mkdir(parents=True, exist_ok=True)
DATASETS_DIR.mkdir(parents=True, exist_ok=True)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(BASE_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    APP_NAME: str = "DataMind AI 数据分析平台"
    SECRET_KEY: str = "datamind-ai-analytics-secret-key-2026-dev"
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 1440

    PLATFORM_DB_URL: str = f"sqlite:///{(DATA_DIR / 'platform.db').as_posix()}"

    LLM_API_KEY: str = ""
    LLM_BASE_URL: str = "https://api.openai.com/v1"
    LLM_MODEL: str = "gpt-4o-mini"
    LLM_TIMEOUT: int = 60

    SQL_DEFAULT_LIMIT: int = 200
    SQL_MAX_LIMIT: int = 1000
    SQL_MAX_RETRIES: int = 3
    SQL_QUERY_TIMEOUT_SECONDS: float = 15.0


settings = Settings()
