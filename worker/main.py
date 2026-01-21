import asyncio
import logging
import signal
import tempfile
import uuid
from pathlib import Path
from sqlalchemy import delete, select
from sqlalchemy.orm import selectinload
from backend.core.config import settings
from backend.core.db import AsyncSessionLocal, engine
from backend.core.redis import (
    INFLIGHT_PREFIX,
    QUEUE_DLQ,
    QUEUE_JOBS,
    MediaJob,
    close_redis,
    get_redis,
    init_redis,
    publish_media_event,
)
from backend.models import Media, MediaChunk, MediaStatus
from backend.storage import (
    delete_media_chunks,
    discord_storage,
    is_discord_key,
    read_chunk_bytes,
    sanitize_filename,
    staging,
)
from worker.ffmpeg import AUDIO_FORMATS, probe_media, transcode_media
from worker.heartbeat import heartbeat_loop, reaper_loop
from worker.retry import move_to_dlq, retry_loop, schedule_retry

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
)
logger = logging.getLogger("worker")


class MediaWorker:
    def __init__(self, concurrency: int = 2, worker_id: str | None = None) -> None:
        self.worker_id = worker_id or f"worker-{uuid.uuid4().hex[:8]}"
        self.inflight_key = f"{INFLIGHT_PREFIX}{self.worker_id}"
        self.semaphore = asyncio.Semaphore(concurrency)
        self.stop = asyncio.Event()
        self.active_tasks: set[asyncio.Task] = set()

    async def process_job(self, job: MediaJob) -> None:
        async with AsyncSessionLocal() as db:
            query = (
                select(Media)
                .options(selectinload(Media.chunks))
                .where(Media.id == job.media_id)
            )
            media = (await db.execute(query)).scalar_one_or_none()
            if media is None:
                return

            if job.transcode:
                await self._transcode_and_rechunk(db, job, media)

            await self._upload_chunks_to_discord(db, job, media)

            media.status = MediaStatus.DONE
            media.error_message = None
            await db.commit()

        await publish_media_event(
            media_id=job.media_id,
            event_type="processing.done",
            payload={"job_id": job.job_id, "status": MediaStatus.DONE.value},
        )

    async def _transcode_and_rechunk(self, db, job: MediaJob, media: Media) -> None:
        old_keys = []
        for chunk in media.chunks:
            if chunk.storage_key:
                old_keys.append(chunk.storage_key)

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            raw_path = tmp_dir / f"in_{media.sanitized_filename}"

            sorted_chunks = sorted(media.chunks, key=lambda c: c.chunk_index)
            with raw_path.open("wb") as f:
                for chunk in sorted_chunks:
                    if chunk.storage_key:
                        chunk_bytes = await read_chunk_bytes(chunk.storage_key)
                        f.write(chunk_bytes)

            info = await probe_media(raw_path)
            if info.has_video:
                out_ext = ".mp4"
                out_path = tmp_dir / "out.mp4"
                out_mime = "video/mp4"
            else:
                fmt = AUDIO_FORMATS[job.audio_format]
                out_ext = fmt["ext"]
                out_path = tmp_dir / f"out{out_ext}"
                out_mime = fmt["mime"]

            async def report_progress(percent: float) -> None:
                await publish_media_event(
                    media_id=job.media_id,
                    event_type="processing.progress",
                    payload={"job_id": job.job_id, "percent": percent},
                )

            await transcode_media(
                raw_path,
                out_path,
                info,
                audio_format=job.audio_format,
                normalize=job.normalize,
                on_progress=report_progress,
            )

            await delete_media_chunks(media.id, old_keys)
            await db.execute(delete(MediaChunk).where(MediaChunk.media_id == media.id))

            chunk_size = settings.DEFAULT_CHUNK_SIZE
            new_chunks = []
            idx = 0
            offset = 0

            with out_path.open("rb") as f:
                while True:
                    data = f.read(chunk_size)
                    if not data:
                        break
                    key = await staging.save_chunk(media.id, idx, data)
                    new_chunks.append(
                        MediaChunk(
                            media_id=media.id,
                            chunk_index=idx,
                            byte_start=offset,
                            byte_end=offset + len(data) - 1,
                            size=len(data),
                            storage_key=key,
                            is_uploaded=True,
                        )
                    )
                    offset += len(data)
                    idx += 1

            db.add_all(new_chunks)
            new_name = Path(media.original_filename).stem + out_ext
            media.original_filename = new_name
            media.sanitized_filename = sanitize_filename(new_name)
            media.total_size = out_path.stat().st_size
            media.chunk_count = len(new_chunks)
            media.uploaded_chunks = len(new_chunks)
            media.duration = info.duration
            media.width = info.width
            media.height = info.height
            media.mime_type = out_mime
            await db.flush()
            await db.refresh(media, attribute_names=["chunks"])

    async def _upload_chunks_to_discord(self, db, job: MediaJob, media: Media) -> None:
        sorted_chunks = sorted(media.chunks, key=lambda c: c.chunk_index)
        total = len(sorted_chunks)
        staging_keys = []

        for idx, chunk in enumerate(sorted_chunks, start=1):
            if not chunk.storage_key or is_discord_key(chunk.storage_key):
                continue

            staging_key = chunk.storage_key
            chunk_bytes = await staging.read_chunk(staging_key)
            discord_key = await discord_storage.save_chunk(
                media.id, chunk.chunk_index, chunk_bytes
            )

            # Commit per chunk so retries skip chunks already uploaded to Discord.
            chunk.storage_key = discord_key
            await db.commit()
            staging_keys.append(staging_key)

            await publish_media_event(
                media_id=job.media_id,
                event_type="processing.discord_upload",
                payload={
                    "job_id": job.job_id,
                    "uploaded_chunks": idx,
                    "chunk_count": total,
                    "percent": round((idx / total) * 100.0, 1),
                },
            )

        if staging_keys:
            await staging.delete_media(media.id, staging_keys)

    async def _mark_failed(self, media_id: str, error: str) -> None:
        async with AsyncSessionLocal() as db:
            media = (
                await db.execute(select(Media).where(Media.id == media_id))
            ).scalar_one_or_none()
            if media is not None:
                media.status = MediaStatus.FAILED
                media.error_message = error
                await db.commit()

    async def _handle_failure(
        self, raw_payload: str, job: MediaJob | None, exc: Exception
    ) -> None:
        redis = get_redis()
        if job is None:
            await redis.lpush(QUEUE_DLQ, raw_payload)
            return

        job.attempts += 1
        job.last_error = str(exc)

        if job.attempts < job.max_retries:
            await schedule_retry(redis, job)
            await publish_media_event(
                media_id=job.media_id,
                event_type="processing.retrying",
                payload={
                    "job_id": job.job_id,
                    "attempts": job.attempts,
                    "error": job.last_error,
                },
            )
            return

        await move_to_dlq(redis, job)
        await self._mark_failed(job.media_id, job.last_error)
        await publish_media_event(
            media_id=job.media_id,
            event_type="processing.failed",
            payload={"job_id": job.job_id, "error": job.last_error},
        )

    async def _run_job(self, raw_payload: str) -> None:
        redis = get_redis()
        job: MediaJob | None = None
        try:
            job = MediaJob.model_validate_json(raw_payload)
            logger.info("[%s] Processing job %s", self.worker_id, job.job_id)

            await publish_media_event(
                media_id=job.media_id,
                event_type="processing.started",
                payload={"job_id": job.job_id, "worker_id": self.worker_id},
            )
            await self.process_job(job)
        except Exception as exc:
            logger.exception("[%s] Job failed: %s", self.worker_id, exc)
            await self._handle_failure(raw_payload, job, exc)
        finally:
            await redis.lrem(self.inflight_key, 1, raw_payload)
            self.semaphore.release()

    async def run(self) -> None:
        redis = await init_redis()
        bg_tasks = [
            asyncio.create_task(heartbeat_loop(redis, self.worker_id, self.stop)),
            asyncio.create_task(reaper_loop(redis, self.stop)),
            asyncio.create_task(retry_loop(redis, self.stop)),
        ]

        logger.info("Worker %s started", self.worker_id)
        try:
            while not self.stop.is_set():
                await self.semaphore.acquire()
                if self.stop.is_set():
                    self.semaphore.release()
                    break

                try:
                    raw = await redis.blmove(
                        QUEUE_JOBS,
                        self.inflight_key,
                        timeout=2,
                        src="RIGHT",
                        dest="LEFT",
                    )
                except TimeoutError:
                    self.semaphore.release()
                    continue
                if raw is None:
                    self.semaphore.release()
                    continue

                task = asyncio.create_task(self._run_job(raw))
                self.active_tasks.add(task)
                task.add_done_callback(self.active_tasks.discard)
        finally:
            self.stop.set()
            await asyncio.gather(*self.active_tasks, return_exceptions=True)
            await asyncio.gather(*bg_tasks, return_exceptions=True)
            await close_redis()
            await engine.dispose()
            logger.info("Worker %s stopped", self.worker_id)


async def _serve() -> None:
    worker = MediaWorker()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, worker.stop.set)
    await worker.run()


if __name__ == "__main__":
    asyncio.run(_serve())
