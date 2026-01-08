import asyncio
import hashlib
import json
import os
import uuid
import pytest
from httpx import ASGITransport, AsyncClient
from redis.asyncio import Redis
from backend.config import settings
from backend.main import app, lifespan


@pytest.mark.asyncio
async def test_health_and_full_chunked_pipeline_with_pubsub():
    async with lifespan(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            # 1. Health check
            health_res = await client.get("/health")
            assert health_res.status_code == 200
            assert health_res.json()["data"] == {"postgres": "ok", "redis": "ok"}

            # 2. Auth: signup, duplicate check, signin, /me
            unique = uuid.uuid4().hex[:8]
            email = f"user_{unique}@example.com"
            username = f"user_{unique}"
            password = "strongpassword123"

            signup_res = await client.post(
                "/api/auth/signup",
                json={"email": email, "username": username, "password": password},
            )
            assert signup_res.status_code == 201, signup_res.text
            signup_data = signup_res.json()["data"]
            user_id = signup_data["user"]["id"]
            token = signup_data["token"]
            auth_headers = {"Authorization": f"Bearer {token}"}

            dup_res = await client.post(
                "/api/auth/signup",
                json={"email": email, "username": f"other_{unique}", "password": password},
            )
            assert dup_res.status_code == 409

            bad_signin = await client.post(
                "/api/auth/signin",
                json={"email": email, "password": "wrongpassword"},
            )
            assert bad_signin.status_code == 401

            signin_res = await client.post(
                "/api/auth/signin",
                json={"email": email, "password": password},
            )
            assert signin_res.status_code == 200
            assert signin_res.json()["data"]["user"]["id"] == user_id

            me_res = await client.get("/api/auth/me", headers=auth_headers)
            assert me_res.status_code == 200
            assert me_res.json()["data"]["username"] == username

            unauth_res = await client.get("/api/auth/me")
            assert unauth_res.status_code == 401

            # 3. Subscribe to Redis Pub/Sub user telemetry channel
            sub_redis = Redis.from_url(settings.REDIS_URL, decode_responses=True)
            pubsub = sub_redis.pubsub()
            channel = f"media:events:user:{user_id}"
            await pubsub.subscribe(channel)
            # Consume initial subscribe confirmation before publishing events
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

            try:
                # 4. Prepare 2.5 MiB random payload split into 3 chunks (1 MiB each)
                chunk_size = 1024 * 1024
                payload = os.urandom(2 * chunk_size + 512 * 1024)
                total_size = len(payload)
                chunk_count = 3
                expected_sha256 = hashlib.sha256(payload).hexdigest()

                init_res = await client.post(
                    "/api/media/upload/init",
                    headers=auth_headers,
                    json={
                        "filename": "clip_test.mp4",
                        "total_size": total_size,
                        "mime_type": "video/mp4",
                        "chunk_count": chunk_count,
                        "chunk_size": chunk_size,
                    },
                )
                assert init_res.status_code == 201, init_res.text
                media_id = init_res.json()["data"]["media_id"]

                # Upload chunks 0 and 2 (simulate pause/dropout before chunk 1)
                for idx in (0, 2):
                    chunk_bytes = payload[idx * chunk_size : (idx + 1) * chunk_size]
                    res = await client.put(
                        "/api/media/upload/chunk",
                        headers={
                            **auth_headers,
                            "Content-Type": "application/octet-stream",
                            "x-media-id": media_id,
                            "x-chunk-index": str(idx),
                        },
                        content=chunk_bytes,
                    )
                    assert res.status_code == 200, res.text

                # Verify idempotency: re-uploading chunk 0 must not increment uploaded_chunks
                retry_res = await client.put(
                    "/api/media/upload/chunk",
                    headers={
                        **auth_headers,
                        "Content-Type": "application/octet-stream",
                        "x-media-id": media_id,
                        "x-chunk-index": "0",
                    },
                    content=payload[0:chunk_size],
                )
                assert retry_res.status_code == 200
                assert retry_res.json()["data"]["uploaded_chunks"] == 2

                # Check resume status endpoint
                status_res = await client.get(
                    f"/api/media/upload/{media_id}/status",
                    headers=auth_headers,
                )
                assert status_res.status_code == 200
                status_data = status_res.json()["data"]
                assert status_data["uploaded_chunks"] == 2
                assert status_data["missing_chunk_indexes"] == [1]

                # Completing prematurely must fail
                premature = await client.post(
                    "/api/media/upload/complete",
                    headers=auth_headers,
                    json={"media_id": media_id},
                )
                assert premature.status_code == 400

                # Upload remaining chunk 1
                res_1 = await client.put(
                    "/api/media/upload/chunk",
                    headers={
                        **auth_headers,
                        "Content-Type": "application/octet-stream",
                        "x-media-id": media_id,
                        "x-chunk-index": "1",
                    },
                    content=payload[chunk_size : 2 * chunk_size],
                )
                assert res_1.status_code == 200
                assert res_1.json()["data"]["is_complete"] is True

                # Complete and reassemble
                complete_res = await client.post(
                    "/api/media/upload/complete",
                    headers=auth_headers,
                    json={"media_id": media_id},
                )
                assert complete_res.status_code == 200, complete_res.text
                media_data = complete_res.json()["data"]
                assert media_data["status"] == "READY"
                assert media_data["total_size"] == total_size

                # Verify zero-loss SHA-256 on disk
                assembled_path = settings.storage_path / media_data["filepath"]
                assert assembled_path.exists()
                actual_sha256 = hashlib.sha256(assembled_path.read_bytes()).hexdigest()
                assert actual_sha256 == expected_sha256

                # Verify HTTP 206 byte-range streaming
                stream_res = await client.get(
                    f"/api/media/{media_id}/stream",
                    headers={**auth_headers, "Range": "bytes=0-1023"},
                )
                assert stream_res.status_code == 206
                assert stream_res.headers["content-range"] == f"bytes 0-1023/{total_size}"
                assert stream_res.content == payload[:1024]

                # List media
                list_res = await client.get("/api/media", headers=auth_headers)
                assert list_res.status_code == 200
                assert any(m["id"] == media_id for m in list_res.json()["data"])

                # Delete media and verify disk cleanup
                del_res = await client.delete(
                    f"/api/media/{media_id}", headers=auth_headers
                )
                assert del_res.status_code == 200
                assert not assembled_path.exists()

                # Allow Pub/Sub messages to flush and verify telemetry sequence
                await asyncio.sleep(0.1)
                await drain_pubsub()
                event_names = [e["event"] for e in received_events]
                assert "upload.init" in event_names
                assert "upload.chunk" in event_names
                assert "upload.reassembling" in event_names
                assert "upload.ready" in event_names
                assert "media.deleted" in event_names
            finally:
                await pubsub.unsubscribe(channel)
                await pubsub.aclose()
                await sub_redis.aclose()
