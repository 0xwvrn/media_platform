import json
import logging
import uuid
from datetime import datetime, timezone
from typing import Any, Literal
from pydantic import BaseModel, Field
from redis.asyncio import Redis
from backend.core.config import settings

logger = logging.getLogger("backend.core.redis")


# --- Connection boilerplate ---

_redis_client: Redis | None = None


async def init_redis() -> Redis:
    global _redis_client
    _redis_client = Redis.from_url(settings.REDIS_URL, decode_responses=True)
    await _redis_client.ping()
    logger.info("Connected to Redis at %s", settings.REDIS_URL)
    return _redis_client


async def close_redis() -> None:
    global _redis_client
    if _redis_client is not None:
        await _redis_client.aclose()
        _redis_client = None


def get_redis() -> Redis:
    if _redis_client is None:
        raise RuntimeError("Redis client is not initialized")
    return _redis_client


# --- Worker queue & pub/sub events ---

QUEUE_JOBS = "queue:media:jobs"
QUEUE_RETRY = "queue:media:retry"
QUEUE_DLQ = "queue:media:dlq"
INFLIGHT_PREFIX = "queue:media:inflight:"
HEARTBEAT_PREFIX = "worker:heartbeat:"


AudioFormat = Literal["flac", "mp3", "m4a", "opus", "ogg", "wav"]


class MediaJob(BaseModel):
    job_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    media_id: str
    original_filename: str
    mime_type: str
    transcode: bool = False
    audio_format: AudioFormat = "mp3"
    normalize: bool = True
    attempts: int = 0
    max_retries: int = 3
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    last_error: str | None = None


async def enqueue_media_job(redis: Redis, job: MediaJob) -> str:
    await redis.lpush(QUEUE_JOBS, job.model_dump_json())
    return job.job_id


async def publish_media_event(
    *,
    media_id: str,
    event_type: str,
    payload: dict[str, Any],
) -> None:
    if _redis_client is None:
        return

    envelope = json.dumps(
        {
            "event": event_type,
            "media_id": media_id,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "data": payload,
        }
    )

    try:
        pipe = _redis_client.pipeline()
        pipe.publish("media:events", envelope)
        pipe.publish(f"media:events:{media_id}", envelope)
        await pipe.execute()
    except Exception as exc:
        logger.warning("Failed to publish telemetry event %s: %s", event_type, exc)
