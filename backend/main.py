import logging
from contextlib import asynccontextmanager
from fastapi import FastAPI, HTTPException, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy import text
from backend.config import settings
from backend.db import AsyncSessionLocal, engine
from backend.redis_client import close_redis, get_redis, init_redis
from backend.routes.auth import router as auth_router
from backend.routes.media import router as media_router
from backend.services.auth_service import AuthError
from backend.services.media_service import MediaError

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
)
logger = logging.getLogger("backend.main")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    async with engine.connect() as conn:
        await conn.execute(text("SELECT 1"))
    logger.info("Connected to PostgreSQL database successfully")

    await init_redis()
    try:
        yield
    finally:
        await close_redis()
        await engine.dispose()
        logger.info("Closed Redis and PostgreSQL connections")


app = FastAPI(
    title="Media Processing Platform API",
    version="0.1.0",
    lifespan=lifespan,
)


@app.exception_handler(HTTPException)
async def http_exception_handler(_request: Request, exc: HTTPException):
    return JSONResponse(
        status_code=exc.status_code,
        content={"status": "error", "message": str(exc.detail)},
    )


@app.exception_handler(AuthError)
@app.exception_handler(MediaError)
async def domain_exception_handler(_request: Request, exc: AuthError | MediaError):
    return JSONResponse(
        status_code=exc.status_code,
        content={"status": "error", "message": exc.message},
    )


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(
    _request: Request, exc: RequestValidationError
):
    return JSONResponse(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        content={
            "status": "error",
            "message": "validation failed",
            "errors": exc.errors(),
        },
    )


@app.get("/health", tags=["system"])
async def health_check():
    async with AsyncSessionLocal() as session:
        await session.execute(text("SELECT 1"))
    redis_ok = await get_redis().ping()
    return {
        "status": "success",
        "data": {
            "postgres": "ok",
            "redis": "ok" if redis_ok else "error",
        },
    }


app.include_router(auth_router, prefix="/api")
app.include_router(media_router, prefix="/api")


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "backend.main:app",
        host=settings.HOST,
        port=settings.PORT,
        reload=settings.ENV == "development",
    )
