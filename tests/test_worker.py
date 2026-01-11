import asyncio
import json
import os
import time
import pytest
from httpx import ASGITransport, AsyncClient
from redis.asyncio import Redis
from sqlalchemy import select
from backend.config import settings
from backend.db import AsyncSessionLocal
from backend.main import app, lifespan
from backend.models import Media, MediaStatus
from backend.redis import (
    HEARTBEAT_PREFIX,
    INFLIGHT_PREFIX,
    QUEUE_DLQ,
    QUEUE_JOBS,
    QUEUE_RETRY,
    MediaJob,
    close_redis,
    init_redis,
)
from worker.heartbeat import heartbeat_loop, reap_dead_workers
from worker.main import MediaWorker
from worker.retry import promote_due_retries, schedule_retry


@pytest.mark.asyncio
async def test_heartbeat_and_dead_worker_reaper():
    """Verify heartbeat liveness keys and that abandoned jobs from dead workers get requeued."""
    redis = Redis.from_url(settings.REDIS_URL, decode_responses=True)
    stop = asyncio.Event()
    alive_id = "worker-alive-test"
    dead_id = "worker-dead-test"
    alive_inflight = f"{INFLIGHT_PREFIX}{alive_id}"
    dead_inflight = f"{INFLIGHT_PREFIX}{dead_id}"

    try:
        # Clean up any stale test keys before starting.
        await redis.delete(
            QUEUE_JOBS,
            alive_inflight,
            dead_inflight,
            f"{HEARTBEAT_PREFIX}{alive_id}",
            f"{HEARTBEAT_PREFIX}{dead_id}",
        )

        # Start a heartbeat only for `alive_id`; `dead_id` has no heartbeat (simulates a crash).
        hb_task = asyncio.create_task(
            heartbeat_loop(redis, alive_id, stop, interval=0.2, ttl=5)
        )
        await asyncio.sleep(0.1)
        assert await redis.exists(f"{HEARTBEAT_PREFIX}{alive_id}") == 1

        # Seed one in-flight job on each worker's private inflight list.
        alive_job = MediaJob(
            media_id="m-alive", original_filename="a.mp4", mime_type="video/mp4"
        )
        dead_job = MediaJob(
            media_id="m-dead", original_filename="d.mp4", mime_type="video/mp4"
        )
        await redis.lpush(alive_inflight, alive_job.model_dump_json())
        await redis.lpush(dead_inflight, dead_job.model_dump_json())

        # Reaper must leave the alive worker's job alone and requeue ONLY the dead worker's job.
        requeued = await reap_dead_workers(redis)
        assert requeued == 1
        assert await redis.llen(dead_inflight) == 0
        assert await redis.llen(alive_inflight) == 1

        # Confirm the dead worker's job landed back in the main pending queue.
        raw = await redis.rpop(QUEUE_JOBS)
        assert raw is not None
        assert MediaJob.model_validate_json(raw).media_id == "m-dead"

        # Clean shutdown must delete the worker's heartbeat key immediately.
        stop.set()
        await hb_task
        assert await redis.exists(f"{HEARTBEAT_PREFIX}{alive_id}") == 0
    finally:
        await redis.delete(QUEUE_JOBS, alive_inflight, dead_inflight)
        await redis.aclose()


@pytest.mark.asyncio
async def test_worker_consumes_queued_job_end_to_end():
    """Full loop: API uploads & queues job -> MediaWorker consumes -> DB becomes READY -> Pub/Sub fires."""
    async with lifespan(app):
        redis = Redis.from_url(settings.REDIS_URL, decode_responses=True)
        await redis.delete(QUEUE_JOBS)

        # Subscribe to telemetry channel before triggering the upload.
        pubsub = redis.pubsub()
        await pubsub.subscribe("media:events")
        await pubsub.get_message(ignore_subscribe_messages=False, timeout=1.0)

        # Run MediaWorker in the background while the test drives the HTTP API.
        transport = ASGITransport(app=app)
        worker = MediaWorker(concurrency=2, worker_id="worker-e2e-test")
        worker_task = asyncio.create_task(worker.run())

        try:
            async with AsyncClient(
                transport=transport, base_url="http://test"
            ) as client:
                # Upload a single 512 KiB chunk and call /complete to enqueue a job.
                payload = os.urandom(512 * 1024)
                init_res = await client.post(
                    "/api/media/upload/init",
                    json={
                        "filename": "worker_test.mp4",
                        "total_size": len(payload),
                        "mime_type": "video/mp4",
                        "chunk_count": 1,
                        "chunk_size": len(payload),
                    },
                )
                assert init_res.status_code == 201
                media_id = init_res.json()["media_id"]

                chunk_res = await client.put(
                    "/api/media/upload/chunk",
                    headers={
                        "Content-Type": "application/octet-stream",
                        "x-media-id": media_id,
                        "x-chunk-index": "0",
                    },
                    content=payload,
                )
                assert chunk_res.status_code == 200

                complete_res = await client.post(
                    "/api/media/upload/complete",
                    json={"media_id": media_id},
                )
                assert complete_res.status_code == 200
                assert complete_res.json()["status"] == "PROCESSING"

                # Poll Postgres up to 3 seconds for the background worker to finish the job.
                for _ in range(30):
                    async with AsyncSessionLocal() as db:
                        media = (
                            await db.execute(select(Media).where(Media.id == media_id))
                        ).scalar_one()
                        if media.status == MediaStatus.READY:
                            break
                    await asyncio.sleep(0.1)

                # Worker must have marked media READY and cleared its inflight entry via LREM.
                assert media.status == MediaStatus.READY
                assert await redis.llen(worker.inflight_key) == 0

                # Verify both API ("upload.queued") and worker ("processing.*") events arrived.
                events = []
                while True:
                    msg = await pubsub.get_message(
                        ignore_subscribe_messages=True, timeout=0.2
                    )
                    if msg is None:
                        break
                    if msg.get("type") == "message":
                        events.append(json.loads(msg["data"])["event"])

                assert "upload.queued" in events
                assert "processing.started" in events
                assert "processing.ready" in events

                # Clean up the test media row and disk chunk.
                await client.delete(f"/api/media/{media_id}")
        finally:
            # Signal graceful shutdown and wait for worker cleanup.
            worker.stop.set()
            await worker_task
            await pubsub.unsubscribe("media:events")
            await pubsub.aclose()
            await redis.aclose()


@pytest.mark.asyncio
async def test_retry_scheduling_and_atomic_lua_promotion():
    """Verify exponential backoff scheduling and that Lua only promotes due retries."""
    redis = Redis.from_url(settings.REDIS_URL, decode_responses=True)
    try:
        await redis.delete(QUEUE_JOBS, QUEUE_RETRY)

        # Schedule a job with attempt=1 (base_delay=2 -> 2s in the future).
        future_job = MediaJob(
            media_id="m-future",
            original_filename="future.mp4",
            mime_type="video/mp4",
            attempts=1,
        )
        run_at = await schedule_retry(redis, future_job, base_delay=2)
        assert run_at > time.time()

        # Insert an already-due job directly into the retry sorted set.
        due_job = MediaJob(
            media_id="m-due",
            original_filename="due.mp4",
            mime_type="video/mp4",
            attempts=1,
        )
        await redis.zadd(QUEUE_RETRY, {due_job.model_dump_json(): time.time() - 1})

        # Lua promotion must move only `due_job` into QUEUE_JOBS and leave `future_job` waiting.
        promoted = await promote_due_retries(redis)
        assert promoted == 1
        assert await redis.zcard(QUEUE_RETRY) == 1

        raw = await redis.rpop(QUEUE_JOBS)
        assert raw is not None
        assert MediaJob.model_validate_json(raw).media_id == "m-due"
    finally:
        await redis.delete(QUEUE_JOBS, QUEUE_RETRY)
        await redis.aclose()


@pytest.mark.asyncio
async def test_worker_retries_and_routes_to_dlq_on_exhaustion():
    """Verify failing jobs retry with backoff, then move to DLQ + FAILED DB status once exhausted."""

    class FailingWorker(MediaWorker):
        async def process_job(self, job: MediaJob) -> None:
            raise RuntimeError("discord 429 rate limited")

    redis = await init_redis()
    pubsub = redis.pubsub()
    await pubsub.subscribe("media:events")
    await pubsub.get_message(ignore_subscribe_messages=False, timeout=1.0)

    worker = FailingWorker(concurrency=1, worker_id="worker-retry-test")
    media_id = None

    try:
        await redis.delete(QUEUE_JOBS, QUEUE_RETRY, QUEUE_DLQ, worker.inflight_key)

        # Create a real Media row in PROCESSING state so we can verify Postgres flips to FAILED.
        async with AsyncSessionLocal() as db:
            media = Media(
                original_filename="fail.mp4",
                sanitized_filename="fail.mp4",
                mime_type="video/mp4",
                total_size=1024,
                chunk_count=1,
                uploaded_chunks=1,
                status=MediaStatus.PROCESSING,
            )
            db.add(media)
            await db.commit()
            await db.refresh(media)
            media_id = media.id

        # Attempt 1 (max_retries=2): should schedule a retry, NOT move to DLQ yet.
        job = MediaJob(
            media_id=media_id,
            original_filename="fail.mp4",
            mime_type="video/mp4",
            attempts=0,
            max_retries=2,
        )
        raw_1 = job.model_dump_json()
        await redis.lpush(worker.inflight_key, raw_1)
        await worker.semaphore.acquire()
        await worker._run_job(raw_1)

        assert await redis.llen(worker.inflight_key) == 0
        assert await redis.zcard(QUEUE_RETRY) == 1
        assert await redis.llen(QUEUE_DLQ) == 0

        # Grab the updated retry payload (now attempts=1) and run Attempt 2.
        retry_items = await redis.zrange(QUEUE_RETRY, 0, -1)
        raw_2 = retry_items[0]
        assert MediaJob.model_validate_json(raw_2).attempts == 1
        await redis.delete(QUEUE_RETRY)

        # Attempt 2 hits max_retries=2: must route to DLQ and mark Postgres row FAILED.
        await redis.lpush(worker.inflight_key, raw_2)
        await worker.semaphore.acquire()
        await worker._run_job(raw_2)

        assert await redis.llen(QUEUE_DLQ) == 1
        dlq_raw = await redis.rpop(QUEUE_DLQ)
        dlq_job = MediaJob.model_validate_json(dlq_raw)
        assert dlq_job.attempts == 2
        assert "429" in (dlq_job.last_error or "")

        async with AsyncSessionLocal() as db:
            updated = (
                await db.execute(select(Media).where(Media.id == media_id))
            ).scalar_one()
            assert updated.status == MediaStatus.FAILED
            assert "429" in (updated.error_message or "")

        # Malformed JSON must go straight to DLQ without raising UnboundLocalError.
        bad_raw = "{not-valid-json"
        await redis.lpush(worker.inflight_key, bad_raw)
        await worker.semaphore.acquire()
        await worker._run_job(bad_raw)
        assert await redis.rpop(QUEUE_DLQ) == bad_raw

        # Confirm Pub/Sub emitted both retrying and failed lifecycle events.
        events = []
        while True:
            msg = await pubsub.get_message(ignore_subscribe_messages=True, timeout=0.2)
            if msg is None:
                break
            if msg.get("type") == "message":
                events.append(json.loads(msg["data"])["event"])

        assert "processing.retrying" in events
        assert "processing.failed" in events
    finally:
        if media_id is not None:
            async with AsyncSessionLocal() as db:
                row = (
                    await db.execute(select(Media).where(Media.id == media_id))
                ).scalar_one_or_none()
                if row is not None:
                    await db.delete(row)
                    await db.commit()
        await redis.delete(QUEUE_JOBS, QUEUE_RETRY, QUEUE_DLQ, worker.inflight_key)
        await pubsub.unsubscribe("media:events")
        await pubsub.aclose()
        await close_redis()
