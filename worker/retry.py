import asyncio
import logging
import time
from redis.asyncio import Redis
from backend.core.redis import QUEUE_DLQ, QUEUE_JOBS, QUEUE_RETRY, MediaJob
from worker.heartbeat import _sleep_or_stop

logger = logging.getLogger("worker.retry")

_PROMOTE_RETRIES_LUA = """
local due = redis.call('ZRANGEBYSCORE', KEYS[1], '-inf', ARGV[1], 'LIMIT', 0, tonumber(ARGV[2]))
for _, job in ipairs(due) do
    redis.call('ZREM', KEYS[1], job)
    redis.call('LPUSH', KEYS[2], job)
end
return #due
"""


async def schedule_retry(redis: Redis, job: MediaJob, base_delay: int = 2) -> float:
    delay = base_delay**job.attempts
    run_at = time.time() + delay
    await redis.zadd(QUEUE_RETRY, {job.model_dump_json(): run_at})
    logger.warning(
        "Scheduled retry %d/%d for job %s in %ds",
        job.attempts,
        job.max_retries,
        job.job_id,
        delay,
    )
    return run_at


async def move_to_dlq(redis: Redis, job: MediaJob) -> None:
    await redis.lpush(QUEUE_DLQ, job.model_dump_json())
    logger.error("Moved job %s to DLQ after %d attempts", job.job_id, job.attempts)


async def promote_due_retries(redis: Redis, batch_size: int = 100) -> int:
    promoted = await redis.eval(
        _PROMOTE_RETRIES_LUA,
        2,
        QUEUE_RETRY,
        QUEUE_JOBS,
        time.time(),
        batch_size,
    )
    return int(promoted)


async def retry_loop(
    redis: Redis,
    stop: asyncio.Event,
    interval: float = 1.0,
) -> None:
    while not stop.is_set():
        try:
            await promote_due_retries(redis)
        except Exception as exc:
            logger.warning("Retry promoter failed: %s", exc)
        await _sleep_or_stop(stop, interval)
