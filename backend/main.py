import logging
from contextlib import asynccontextmanager
from fastapi import FastAPI
from sqlalchemy import text
from backend.config import settings
from backend.db import AsyncSessionLocal, engine
from backend.media import router as media_router
from backend.redis import close_redis, get_redis, init_redis

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
)
logger = logging.getLogger("backend.main")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    async with engine.connect() as conn:
        await conn.execute(text("SELECT 1"))
    await init_redis()
    try:
        yield
    finally:
        await close_redis()
        await engine.dispose()


app = FastAPI(title="Media Processing Platform", version="0.1.0", lifespan=lifespan)


@app.get("/health", tags=["system"])
async def health_check():
    async with AsyncSessionLocal() as session:
        await session.execute(text("SELECT 1"))
    redis_ok = await get_redis().ping()
    return {"postgres": "ok", "redis": "ok" if redis_ok else "error"}


app.include_router(media_router, prefix="/api")


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "backend.main:app",
        host=settings.HOST,
        port=settings.PORT,
        reload=settings.ENV == "development",
    )
