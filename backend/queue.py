import uuid
from datetime import datetime, timezone

from pydantic import BaseModel, Field
from redis.asyncio import Redis

QUEUE_JOBS = "queue:media:jobs"
QUEUE_RETRY = "queue:media:retry"
QUEUE_DLQ = "queue:media:dlq"
INFLIGHT_PREFIX = "queue:media:inflight:"
HEARTBEAT_PREFIX = "worker:heartbeat:"


class MediaJob(BaseModel):
    job_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    media_id: str
    original_filename: str
    mime_type: str
    attempts: int = 0
    max_retries: int = 3
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    last_error: str | None = None


async def enqueue_media_job(redis: Redis, job: MediaJob) -> str:
    await redis.lpush(QUEUE_JOBS, job.model_dump_json())
    return job.job_id
