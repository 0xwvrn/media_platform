from datetime import timedelta
from pathlib import Path
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


def parse_duration(value: str) -> timedelta:
    """Parse short duration strings like '7d', '24h', '30m', '60s' into a timedelta."""
    raw = value.strip().lower()
    if raw.endswith("d"):
        return timedelta(days=int(raw[:-1]))
    if raw.endswith("h"):
        return timedelta(hours=int(raw[:-1]))
    if raw.endswith("m"):
        return timedelta(minutes=int(raw[:-1]))
    if raw.endswith("s"):
        return timedelta(seconds=int(raw[:-1]))
    return timedelta(seconds=int(raw))


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    PORT: int = 4000
    HOST: str = "127.0.0.1"
    ENV: str = Field(default="development", alias="NODE_ENV")
    DATABASE_URL: str
    REDIS_URL: str = "redis://localhost:6379"
    JWT_SECRET: str = Field(min_length=16)
    JWT_EXPIRES_IN: str = "7d"
    STORAGE_DIR: str = "./uploads"
    MAX_CHUNK_BYTES: int = 50 * 1024 * 1024  # 50 MiB per chunk

    @property
    def async_database_url(self) -> str:
        url = self.DATABASE_URL
        if url.startswith("postgresql://"):
            return url.replace("postgresql://", "postgresql+asyncpg://", 1)
        if url.startswith("postgres://"):
            return url.replace("postgres://", "postgresql+asyncpg://", 1)
        return url

    @property
    def jwt_expiration_delta(self) -> timedelta:
        return parse_duration(self.JWT_EXPIRES_IN)

    @property
    def storage_path(self) -> Path:
        return Path(self.STORAGE_DIR).resolve()


settings = Settings()
