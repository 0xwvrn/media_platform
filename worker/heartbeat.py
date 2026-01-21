import asyncio
import logging
from redis.asyncio import Redis
from backend.core.redis import HEARTBEAT_PREFIX, INFLIGHT_PREFIX, QUEUE_JOBS

logger = logging.getLogger("worker.heartbeat")


async def _sleep_or_stop(stop: asyncio.Event, seconds: float) -> None:
    try:
        await asyncio.wait_for(stop.wait(), timeout=seconds)
    except TimeoutError:
        pass


async def heartbeat_loop(
    redis: Redis,
    worker_id: str,
    stop: asyncio.Event,
    interval: float = 5.0,
    ttl: int = 15,
) -> None:
    key = f"{HEARTBEAT_PREFIX}{worker_id}"
    try:
        while not stop.is_set():
            try:
                await redis.set(key, "alive", ex=ttl)
            except Exception as exc:
                logger.warning("Heartbeat failed for %s: %s", worker_id, exc)
            await _sleep_or_stop(stop, interval)
    finally:
        await redis.delete(key)


async def reap_dead_workers(redis: Redis) -> int:
    requeued = 0
    async for inflight_key in redis.scan_iter(f"{INFLIGHT_PREFIX}*"):
        worker_id = inflight_key.removeprefix(INFLIGHT_PREFIX)
        if await redis.exists(f"{HEARTBEAT_PREFIX}{worker_id}"):
            continue

        while (
            await redis.lmove(inflight_key, QUEUE_JOBS, src="RIGHT", dest="LEFT")
            is not None
        ):
            requeued += 1
            logger.warning("Requeued abandoned job from dead worker %s", worker_id)
    return requeued


async def reaper_loop(
    redis: Redis,
    stop: asyncio.Event,
    interval: float = 10.0,
) -> None:
    while not stop.is_set():
        try:
            await reap_dead_workers(redis)
        except Exception as exc:
            logger.warning("Reaper pass failed: %s", exc)
        await _sleep_or_stop(stop, interval)
