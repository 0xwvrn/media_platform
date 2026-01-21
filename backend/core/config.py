import tempfile
from pathlib import Path
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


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
    STAGING_DIR: str = str(Path(tempfile.gettempdir()) / "media-platform-staging")
    DEFAULT_CHUNK_SIZE: int = 8 * 1024 * 1024
    MAX_CHUNK_BYTES: int = 10 * 1024 * 1024
    DISCORD_BOT_TOKEN: str
    DISCORD_CHANNEL_ID: str

    @property
    def async_database_url(self) -> str:
        for prefix in ("postgresql://", "postgres://"):
            if self.DATABASE_URL.startswith(prefix):
                return self.DATABASE_URL.replace(prefix, "postgresql+asyncpg://", 1)
        return self.DATABASE_URL

    @property
    def staging_path(self) -> Path:
        return Path(self.STAGING_DIR).resolve()


settings = Settings()
