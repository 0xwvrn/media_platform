from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from backend.models.media import Media, MediaChunk, MediaStatus
from backend.queue import MediaJob, enqueue_media_job
from backend.redis_client import get_redis, publish_media_event
from backend.schemas.media import (
    InitUploadRequest,
    InitUploadResponse,
    MediaItemResponse,
    UploadChunkResponse,
    UploadStatusResponse,
)
from backend.services.storage import StorageProvider, default_storage
from backend.services.storage.local import sanitize_filename


class MediaError(Exception):
    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code


def _calc_progress(uploaded: int, total: int) -> float:
    return round((uploaded / total) * 100.0, 2) if total > 0 else 0.0


class MediaService:
    def __init__(self, storage: StorageProvider = default_storage) -> None:
        self.storage = storage

    async def init_upload(
        self, db: AsyncSession, data: InitUploadRequest
    ) -> InitUploadResponse:
        media = Media(
            original_filename=data.filename,
            sanitized_filename=sanitize_filename(data.filename),
            mime_type=data.mime_type,
            total_size=data.total_size,
            chunk_count=data.chunk_count,
            uploaded_chunks=0,
            status=MediaStatus.UPLOADING,
        )
        db.add(media)
        await db.flush()

        chunks = []
        for idx in range(data.chunk_count):
            byte_start = idx * data.chunk_size
            byte_end = min((idx + 1) * data.chunk_size - 1, data.total_size - 1)
            chunks.append(
                MediaChunk(
                    media_id=media.id,
                    chunk_index=idx,
                    byte_start=byte_start,
                    byte_end=byte_end,
                    size=byte_end - byte_start + 1,
                    is_uploaded=False,
                )
            )
        db.add_all(chunks)
        await db.commit()
        await db.refresh(media)

        await publish_media_event(
            media_id=media.id,
            event_type="upload.init",
            payload={
                "filename": media.original_filename,
                "total_size": media.total_size,
                "chunk_count": media.chunk_count,
                "status": media.status.value,
            },
        )

        return InitUploadResponse(
            media_id=media.id,
            original_filename=media.original_filename,
            chunk_count=media.chunk_count,
            total_size=media.total_size,
            status=media.status,
        )

    async def upload_chunk(
        self,
        db: AsyncSession,
        *,
        media_id: str,
        chunk_index: int,
        chunk_data: bytes,
    ) -> UploadChunkResponse:
        media = (
            await db.execute(select(Media).where(Media.id == media_id))
        ).scalar_one_or_none()
        if media is None:
            raise MediaError("Media not found", status_code=404)
        if media.status != MediaStatus.UPLOADING:
            raise MediaError(
                f"Cannot upload chunk while media is in status {media.status.value}",
                status_code=409,
            )
        if chunk_index < 0 or chunk_index >= media.chunk_count:
            raise MediaError(
                f"chunk_index {chunk_index} out of bounds [0, {media.chunk_count - 1}]",
                status_code=400,
            )

        expected_size = (
            await db.execute(
                select(MediaChunk.size).where(
                    MediaChunk.media_id == media_id,
                    MediaChunk.chunk_index == chunk_index,
                )
            )
        ).scalar_one_or_none()
        if expected_size is None:
            raise MediaError("Chunk index record missing", status_code=404)
        if len(chunk_data) != expected_size:
            raise MediaError(
                f"Chunk size mismatch: expected {expected_size} bytes, got {len(chunk_data)}",
                status_code=400,
            )

        storage_key = await self.storage.save_chunk(media_id, chunk_index, chunk_data)

        chunk = (
            await db.execute(
                select(MediaChunk)
                .where(
                    MediaChunk.media_id == media_id,
                    MediaChunk.chunk_index == chunk_index,
                )
                .with_for_update()
            )
        ).scalar_one()

        locked_media = (
            await db.execute(
                select(Media).where(Media.id == media_id).with_for_update()
            )
        ).scalar_one()

        if not chunk.is_uploaded:
            locked_media.uploaded_chunks += 1

        chunk.is_uploaded = True
        chunk.storage_key = storage_key
        await db.commit()

        uploaded = locked_media.uploaded_chunks
        total = locked_media.chunk_count
        progress = _calc_progress(uploaded, total)

        await publish_media_event(
            media_id=media_id,
            event_type="upload.chunk",
            payload={
                "chunk_index": chunk_index,
                "uploaded_chunks": uploaded,
                "chunk_count": total,
                "progress_percent": progress,
            },
        )

        return UploadChunkResponse(
            media_id=media_id,
            chunk_index=chunk_index,
            uploaded_chunks=uploaded,
            chunk_count=total,
            progress_percent=progress,
            is_complete=uploaded >= total,
        )

    async def complete_upload(
        self, db: AsyncSession, media_id: str
    ) -> MediaItemResponse:
        media = (
            await db.execute(
                select(Media)
                .options(selectinload(Media.chunks))
                .where(Media.id == media_id)
            )
        ).scalar_one_or_none()

        if media is None:
            raise MediaError("media not found", status_code=404)
        if media.status != MediaStatus.UPLOADING:
            raise MediaError(
                f"Upload cannot be completed while media is in status {media.status.value}",
                status_code=409,
            )

        missing = [
            c.chunk_index
            for c in media.chunks
            if not c.is_uploaded or not c.storage_key
        ]
        if missing:
            raise MediaError(
                f"Upload incomplete. Missing {len(missing)} chunk(s): {missing[:10]}",
                status_code=400,
            )

        media.total_size = sum(c.size for c in media.chunks)
        media.status = MediaStatus.PROCESSING
        media.error_message = None
        await db.commit()
        await db.refresh(media)

        job = MediaJob(
            media_id=media.id,
            original_filename=media.original_filename,
            mime_type=media.mime_type,
        )
        try:
            job_id = await enqueue_media_job(get_redis(), job)
        except Exception as e:
            media.status = MediaStatus.FAILED
            media.error_message = f"failed to enqueue processing job: {e}"
            await db.commit()
            await publish_media_event(
                media_id=media_id,
                event_type="upload.failed",
                payload={
                    "status": MediaStatus.FAILED.value,
                    "error": media.error_message,
                },
            )
            raise MediaError(media.error_message, status_code=503) from e

        await publish_media_event(
            media_id=media_id,
            event_type="upload.queued",
            payload={
                "job_id": job_id,
                "status": media.status.value,
                "chunk_count": media.chunk_count,
                "total_size": media.total_size,
            },
        )

        return MediaItemResponse.model_validate(media)

    async def get_upload_status(
        self, db: AsyncSession, media_id: str
    ) -> UploadStatusResponse:
        media = (
            await db.execute(
                select(Media)
                .options(selectinload(Media.chunks))
                .where(Media.id == media_id)
            )
        ).scalar_one_or_none()
        if media is None:
            raise MediaError("Media session not found", status_code=404)

        missing = sorted(c.chunk_index for c in media.chunks if not c.is_uploaded)
        return UploadStatusResponse(
            media_id=media.id,
            original_filename=media.original_filename,
            status=media.status,
            total_size=media.total_size,
            chunk_count=media.chunk_count,
            uploaded_chunks=media.uploaded_chunks,
            progress_percent=_calc_progress(media.uploaded_chunks, media.chunk_count),
            missing_chunk_indexes=missing,
        )

    async def list_media(self, db: AsyncSession) -> list[MediaItemResponse]:
        items = (
            (await db.execute(select(Media).order_by(Media.created_at.desc())))
            .scalars()
            .all()
        )
        return [MediaItemResponse.model_validate(m) for m in items]

    async def delete_media(self, db: AsyncSession, media_id: str) -> dict[str, bool]:
        media = (
            await db.execute(
                select(Media)
                .options(selectinload(Media.chunks))
                .where(Media.id == media_id)
            )
        ).scalar_one_or_none()
        if media is None:
            raise MediaError("Media not found", status_code=404)

        chunk_keys = [c.storage_key for c in media.chunks if c.storage_key]
        await self.storage.delete_media(media_id, chunk_keys)
        await db.delete(media)
        await db.commit()

        await publish_media_event(
            media_id=media_id,
            event_type="media.deleted",
            payload={"media_id": media_id},
        )
        return {"deleted": True}


media_service = MediaService()
