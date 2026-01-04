import json
import logging
from datetime import datetime, timezone
from typing import Any
from redis.asyncio import Redis
from backend.config import settings

logger = logging.getLogger("backend.redis")

_redis_client: Redis | None = None


async def init_redis() -> Redis:
    global _redis_client
    _redis_client = Redis.from_url(settings.REDIS_URL, decode_responses=True)
    await _redis_client.ping()
    logger.info("Connected to Redis/Valkey at %s", settings.REDIS_URL)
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


async def publish_media_event(
    *,
    user_id: str,
    media_id: str,
    event_type: str,
    payload: dict[str, Any],
) -> None:
    """Publish real-time telemetry events to Redis Pub/Sub channels.

    Events are broadcast on both a media-scoped channel (`media:events:{media_id}`)
    and a user-scoped channel (`media:events:user:{user_id}`) so TUI clients can
    subscribe to either a single transfer or all active user transfers.
    """
    if _redis_client is None:
        return

    envelope = json.dumps(
        {
            "event": event_type,
            "media_id": media_id,
            "user_id": user_id,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "data": payload,
        }
    )

    try:
        pipe = _redis_client.pipeline()
        pipe.publish(f"media:events:{media_id}", envelope)
        pipe.publish(f"media:events:user:{user_id}", envelope)
        await pipe.execute()
    except Exception as exc:
        logger.warning("Failed to publish telemetry event %s: %s", event_type, exc)
