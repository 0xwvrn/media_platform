import asyncio
import json
import os
import pytest
from httpx import ASGITransport, AsyncClient
from redis.asyncio import Redis
from backend.config import settings
from backend.main import app, lifespan
from backend.redis import QUEUE_JOBS, MediaJob


@pytest.mark.asyncio
async def test_health_and_chunked_upload_queue_pipeline():
    """End-to-end API test: health, chunked upload, pause/resume, Redis queue, Pub/Sub, delete."""
    # `lifespan(app)` initializes Postgres + Redis just like uvicorn does at startup.
    async with lifespan(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            # Verify both Postgres and Redis/Valkey are reachable.
            health_res = await client.get("/health")
            assert health_res.status_code == 200
            assert health_res.json() == {"postgres": "ok", "redis": "ok"}

            # Reset the job queue and subscribe to the global Pub/Sub telemetry channel
            # BEFORE uploading so we capture every lifecycle event in order.
            redis_client = Redis.from_url(settings.REDIS_URL, decode_responses=True)
            await redis_client.delete(QUEUE_JOBS)
            pubsub = redis_client.pubsub()
            await pubsub.subscribe("media:events")
            # Consume Redis's initial "subscribe" ack so later reads only see real events.
            sub_ack = await pubsub.get_message(
                ignore_subscribe_messages=False, timeout=1.0
            )
            assert sub_ack is not None and sub_ack["type"] == "subscribe"

            received_events: list[dict] = []

            async def drain_pubsub():
                while True:
                    msg = await pubsub.get_message(
                        ignore_subscribe_messages=True, timeout=0.2
                    )
                    if msg is None:
                        break
                    if msg.get("type") == "message":
                        received_events.append(json.loads(msg["data"]))

            async def put_chunk(media_id: str, idx: int, data: bytes):
                return await client.put(
                    "/api/media/upload/chunk",
                    headers={
                        "Content-Type": "application/octet-stream",
                        "x-media-id": media_id,
                        "x-chunk-index": str(idx),
                    },
                    content=data,
                )

            try:
                # Create a 2.5 MiB fake file split into 3 chunks (1 MiB, 1 MiB, 0.5 MiB).
                chunk_size = 1024 * 1024
                payload = os.urandom(2 * chunk_size + 512 * 1024)
                total_size = len(payload)

                # Step 1: Reserve the upload session and pre-create chunk rows in Postgres.
                init_res = await client.post(
                    "/api/media/upload/init",
                    json={
                        "filename": "clip_test.mp4",
                        "total_size": total_size,
                        "mime_type": "video/mp4",
                        "chunk_count": 3,
                        "chunk_size": chunk_size,
                    },
                )
                assert init_res.status_code == 201, init_res.text
                media_id = init_res.json()["media_id"]

                # Step 2: Upload chunks 0 and 2 out of order, skipping chunk 1 to simulate a dropout.
                for idx in (0, 2):
                    res = await put_chunk(
                        media_id,
                        idx,
                        payload[idx * chunk_size : (idx + 1) * chunk_size],
                    )
                    assert res.status_code == 200, res.text

                # Idempotency check: re-uploading chunk 0 must NOT double-count uploaded_chunks.
                retry_res = await put_chunk(media_id, 0, payload[:chunk_size])
                assert retry_res.status_code == 200
                assert retry_res.json()["uploaded_chunks"] == 2

                # Resume check: status endpoint should report only chunk 1 as missing.
                status_res = await client.get(f"/api/media/upload/{media_id}/status")
                assert status_res.status_code == 200
                assert status_res.json()["uploaded_chunks"] == 2
                assert status_res.json()["missing_chunk_indexes"] == [1]

                # Completing before all chunks arrive must be rejected with 400.
                premature = await client.post(
                    "/api/media/upload/complete",
                    json={"media_id": media_id},
                )
                assert premature.status_code == 400

                # Step 3: Upload the missing chunk 1 -> upload is now complete.
                res_1 = await put_chunk(
                    media_id, 1, payload[chunk_size : 2 * chunk_size]
                )
                assert res_1.status_code == 200
                assert res_1.json()["is_complete"] is True

                # Step 4: Finalize upload -> DB moves to PROCESSING and a MediaJob is queued in Redis.
                complete_res = await client.post(
                    "/api/media/upload/complete",
                    json={"media_id": media_id},
                )
                assert complete_res.status_code == 200, complete_res.text
                media_data = complete_res.json()
                assert media_data["status"] == "PROCESSING"
                assert media_data["total_size"] == total_size

                # Duplicate complete requests must be rejected (409) so we don't queue duplicate jobs.
                dup_complete = await client.post(
                    "/api/media/upload/complete",
                    json={"media_id": media_id},
                )
                assert dup_complete.status_code == 409

                # Chunks stay stored as discrete files (never merged on upload, ready for Discord).
                chunk_dir = settings.storage_path / "chunks" / media_id
                assert sorted(p.name for p in chunk_dir.iterdir()) == [
                    "chunk_0.bin",
                    "chunk_1.bin",
                    "chunk_2.bin",
                ]

                # Pop from Redis queue (FIFO tail) and verify the queued MediaJob payload.
                raw_job = await redis_client.rpop(QUEUE_JOBS)
                assert raw_job is not None
                job = MediaJob.model_validate_json(raw_job)
                assert job.media_id == media_id
                assert job.original_filename == "clip_test.mp4"
                assert job.mime_type == "video/mp4"
                assert job.attempts == 0

                # Confirm the media appears in GET /api/media.
                list_res = await client.get("/api/media")
                assert list_res.status_code == 200
                assert any(m["id"] == media_id for m in list_res.json())

                # Step 5: Delete the media and confirm chunk files are removed from disk.
                del_res = await client.delete(f"/api/media/{media_id}")
                assert del_res.status_code == 200
                assert not chunk_dir.exists()

                # Verify Redis Pub/Sub delivered every expected telemetry event.
                await asyncio.sleep(0.1)
                await drain_pubsub()
                event_names = [e["event"] for e in received_events]
                assert "upload.init" in event_names
                assert "upload.chunk" in event_names
                assert "upload.queued" in event_names
                assert "media.deleted" in event_names
            finally:
                await pubsub.unsubscribe("media:events")
                await pubsub.aclose()
                await redis_client.aclose()
