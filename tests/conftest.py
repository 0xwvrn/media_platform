from urllib.parse import urlsplit, urlunsplit
import pytest_asyncio
from backend.config import settings
from backend.db import engine


@pytest_asyncio.fixture(autouse=True)
async def isolate_test_env(monkeypatch):
    # Use Redis DB 1 for tests so pytest never collides with a live dev worker on DB 0.
    parts = urlsplit(settings.REDIS_URL)
    test_redis_url = urlunsplit(
        (parts.scheme, parts.netloc, "/1", parts.query, parts.fragment)
    )
    monkeypatch.setattr(settings, "REDIS_URL", test_redis_url)
    try:
        yield
    finally:
        # Release pooled asyncpg connections before pytest closes the function's event loop.
        await engine.dispose()
