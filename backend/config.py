from datetime import timedelta
from pathlib import Path
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

_DURATION_UNITS = {"d": "days", "h": "hours", "m": "minutes", "s": "seconds"}


def parse_duration(value: str) -> timedelta:
    raw = value.strip().lower()
    unit = _DURATION_UNITS.get(raw[-1:])
    if unit:
        return timedelta(**{unit: int(raw[:-1])})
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
    MAX_CHUNK_BYTES: int = 50 * 1024 * 1024

    @property
    def async_database_url(self) -> str:
        for prefix in ("postgresql://", "postgres://"):
            if self.DATABASE_URL.startswith(prefix):
                return self.DATABASE_URL.replace(prefix, "postgresql+asyncpg://", 1)
        return self.DATABASE_URL

    @property
    def jwt_expiration_delta(self) -> timedelta:
        return parse_duration(self.JWT_EXPIRES_IN)

    @property
    def storage_path(self) -> Path:
        return Path(self.STORAGE_DIR).resolve()


settings = Settings()
