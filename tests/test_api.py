import asyncio
import hashlib
import json
import os
import pytest
from httpx import ASGITransport, AsyncClient
from redis.asyncio import Redis
from backend.config import settings
from backend.main import app, lifespan


@pytest.mark.asyncio
async def test_health_and_chunk_at_rest_pipeline_with_pubsub():
    async with lifespan(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            health_res = await client.get("/health")
            assert health_res.status_code == 200
            assert health_res.json()["data"] == {"postgres": "ok", "redis": "ok"}

            sub_redis = Redis.from_url(settings.REDIS_URL, decode_responses=True)
            pubsub = sub_redis.pubsub()
            channel = "media:events"
            await pubsub.subscribe(channel)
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
                chunk_size = 1024 * 1024
                payload = os.urandom(2 * chunk_size + 512 * 1024)
                total_size = len(payload)
                expected_sha256 = hashlib.sha256(payload).hexdigest()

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
                media_id = init_res.json()["data"]["media_id"]

                for idx in (0, 2):
                    res = await put_chunk(
                        media_id, idx, payload[idx * chunk_size : (idx + 1) * chunk_size]
                    )
                    assert res.status_code == 200, res.text

                retry_res = await put_chunk(media_id, 0, payload[:chunk_size])
                assert retry_res.status_code == 200
                assert retry_res.json()["data"]["uploaded_chunks"] == 2

                status_res = await client.get(f"/api/media/upload/{media_id}/status")
                assert status_res.status_code == 200
                assert status_res.json()["data"]["uploaded_chunks"] == 2
                assert status_res.json()["data"]["missing_chunk_indexes"] == [1]

                premature = await client.post(
                    "/api/media/upload/complete",
                    json={"media_id": media_id},
                )
                assert premature.status_code == 400

                res_1 = await put_chunk(media_id, 1, payload[chunk_size : 2 * chunk_size])
                assert res_1.status_code == 200
                assert res_1.json()["data"]["is_complete"] is True

                complete_res = await client.post(
                    "/api/media/upload/complete",
                    json={"media_id": media_id},
                )
                assert complete_res.status_code == 200, complete_res.text
                media_data = complete_res.json()["data"]
                assert media_data["status"] == "READY"
                assert media_data["total_size"] == total_size
                assert media_data["filepath"] is None

                chunk_dir = settings.storage_path / "chunks" / media_id
                assert sorted(p.name for p in chunk_dir.iterdir()) == [
                    "chunk_0.bin",
                    "chunk_1.bin",
                    "chunk_2.bin",
                ]

                # Cross-chunk byte-range reconstruction spanning chunk 0 -> chunk 1
                range_start = chunk_size - 512
                range_end = chunk_size + 511
                range_res = await client.get(
                    f"/api/media/{media_id}/stream",
                    headers={"Range": f"bytes={range_start}-{range_end}"},
                )
                assert range_res.status_code == 206
                assert (
                    range_res.headers["content-range"]
                    == f"bytes {range_start}-{range_end}/{total_size}"
                )
                assert range_res.content == payload[range_start : range_end + 1]

                # Full stream reconstruction must match original payload bit-for-bit
                full_res = await client.get(f"/api/media/{media_id}/stream")
                assert full_res.status_code == 200
                assert hashlib.sha256(full_res.content).hexdigest() == expected_sha256

                list_res = await client.get("/api/media")
                assert list_res.status_code == 200
                assert any(m["id"] == media_id for m in list_res.json()["data"])

                del_res = await client.delete(f"/api/media/{media_id}")
                assert del_res.status_code == 200
                assert not chunk_dir.exists()

                await asyncio.sleep(0.1)
                await drain_pubsub()
                event_names = [e["event"] for e in received_events]
                assert "upload.init" in event_names
                assert "upload.chunk" in event_names
                assert "upload.ready" in event_names
                assert "media.deleted" in event_names
            finally:
                await pubsub.unsubscribe(channel)
                await pubsub.aclose()
                await sub_redis.aclose()
