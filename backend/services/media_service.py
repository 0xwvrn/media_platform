import re
from collections.abc import AsyncIterator
from dataclasses import dataclass
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from backend.models.media import Media, MediaChunk, MediaStatus
from backend.redis_client import publish_media_event
from backend.schemas.media import (
    InitUploadRequest,
    InitUploadResponse,
    MediaItemResponse,
    UploadChunkResponse,
    UploadStatusResponse,
)
from backend.services.storage import StorageProvider, default_storage
from backend.services.storage.local import sanitize_filename

RANGE_RE = re.compile(r"^bytes=(\d+)-(\d*)$")


class MediaError(Exception):
    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code


@dataclass(frozen=True)
class StreamDescriptor:
    stream: AsyncIterator[bytes]
    mime_type: str
    total_size: int
    start: int
    end: int
    is_partial: bool


def _calc_progress(uploaded: int, total: int) -> float:
    return round((uploaded / total) * 100.0, 2) if total > 0 else 0.0


class MediaService:
    def __init__(self, storage: StorageProvider = default_storage) -> None:
        self.storage = storage

    async def init_upload(
        self, db: AsyncSession, user_id: str, data: InitUploadRequest
    ) -> InitUploadResponse:
        media = Media(
            owner_id=user_id,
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
            user_id=user_id,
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
        user_id: str,
        media_id: str,
        chunk_index: int,
        chunk_data: bytes,
    ) -> UploadChunkResponse:
        media = (
            await db.execute(
                select(Media).where(Media.id == media_id, Media.owner_id == user_id)
            )
        ).scalar_one_or_none()
        if media is None:
            raise MediaError("Media not found or unauthorized", status_code=404)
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
        ).scalar_one_or_none()
        if chunk is None:
            raise MediaError("Chunk index record missing", status_code=404)

        locked_media = (
            await db.execute(select(Media).where(Media.id == media_id).with_for_update())
        ).scalar_one()

        if not chunk.is_uploaded:
            locked_media.uploaded_chunks += 1

        chunk.is_uploaded = True
        chunk.storage_key = storage_key
        chunk.size = len(chunk_data)
        await db.commit()

        uploaded = locked_media.uploaded_chunks
        total = locked_media.chunk_count
        progress = _calc_progress(uploaded, total)

        await publish_media_event(
            user_id=user_id,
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
        self, db: AsyncSession, user_id: str, media_id: str
    ) -> MediaItemResponse:
        media = (
            await db.execute(
                select(Media)
                .options(selectinload(Media.chunks))
                .where(Media.id == media_id, Media.owner_id == user_id)
            )
        ).scalar_one_or_none()
        if media is None:
            raise MediaError("Media not found or unauthorized", status_code=404)

        missing = [
            c.chunk_index for c in media.chunks if not c.is_uploaded or not c.storage_key
        ]
        if missing:
            raise MediaError(
                f"Upload incomplete. Missing {len(missing)} chunk(s): {missing[:10]}",
                status_code=400,
            )

        media.status = MediaStatus.REASSEMBLING
        await db.commit()

        await publish_media_event(
            user_id=user_id,
            media_id=media_id,
            event_type="upload.reassembling",
            payload={"status": MediaStatus.REASSEMBLING.value},
        )

        try:
            ordered_chunks = sorted(media.chunks, key=lambda c: c.chunk_index)
            chunk_keys = [c.storage_key for c in ordered_chunks if c.storage_key]
            assembled = await self.storage.reassemble_file(
                media_id=media_id,
                chunk_keys=chunk_keys,
                filename=media.original_filename,
            )

            media.filepath = assembled.filepath
            media.total_size = assembled.total_bytes
            media.status = MediaStatus.READY
            media.error_message = None
            await db.commit()
            await db.refresh(media)

            await publish_media_event(
                user_id=user_id,
                media_id=media_id,
                event_type="upload.ready",
                payload={
                    "status": media.status.value,
                    "filepath": media.filepath,
                    "total_size": media.total_size,
                },
            )

            return MediaItemResponse.model_validate(media)
        except Exception as exc:
            media.status = MediaStatus.FAILED
            media.error_message = str(exc) or "Stream reassembly failed"
            await db.commit()

            await publish_media_event(
                user_id=user_id,
                media_id=media_id,
                event_type="upload.failed",
                payload={
                    "status": MediaStatus.FAILED.value,
                    "error": media.error_message,
                },
            )
            raise MediaError(media.error_message, status_code=500) from exc

    async def get_upload_status(
        self, db: AsyncSession, user_id: str, media_id: str
    ) -> UploadStatusResponse:
        media = (
            await db.execute(
                select(Media)
                .options(selectinload(Media.chunks))
                .where(Media.id == media_id, Media.owner_id == user_id)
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

    async def list_user_media(
        self, db: AsyncSession, user_id: str
    ) -> list[MediaItemResponse]:
        items = (
            await db.execute(
                select(Media)
                .where(Media.owner_id == user_id)
                .order_by(Media.created_at.desc())
            )
        ).scalars().all()
        return [MediaItemResponse.model_validate(m) for m in items]

    async def get_media_stream(
        self,
        db: AsyncSession,
        *,
        user_id: str,
        media_id: str,
        range_header: str | None = None,
    ) -> StreamDescriptor:
        media = (
            await db.execute(
                select(Media).where(Media.id == media_id, Media.owner_id == user_id)
            )
        ).scalar_one_or_none()
        if media is None or not media.filepath:
            raise MediaError("Media file not found or not yet ready", status_code=404)

        total_size = await self.storage.get_file_size(media.filepath)
        if total_size == 0:
            raise MediaError("Stored media file is empty", status_code=404)

        start, end, is_partial = 0, total_size - 1, False
        if range_header:
            match = RANGE_RE.match(range_header.strip())
            if not match:
                raise MediaError("Malformed Range header", status_code=416)
            start = int(match.group(1))
            end = int(match.group(2)) if match.group(2) else total_size - 1
            if start >= total_size or end < start or end >= total_size:
                raise MediaError("Requested range not satisfiable", status_code=416)
            is_partial = True

        return StreamDescriptor(
            stream=self.storage.stream_file(media.filepath, start=start, end=end),
            mime_type=media.mime_type,
            total_size=total_size,
            start=start,
            end=end,
            is_partial=is_partial,
        )

    async def delete_media(
        self, db: AsyncSession, user_id: str, media_id: str
    ) -> dict[str, bool]:
        media = (
            await db.execute(
                select(Media).where(Media.id == media_id, Media.owner_id == user_id)
            )
        ).scalar_one_or_none()
        if media is None:
            raise MediaError("Media not found", status_code=404)

        await self.storage.delete_media(media_id, media.filepath)
        await db.delete(media)
        await db.commit()

        await publish_media_event(
            user_id=user_id,
            media_id=media_id,
            event_type="media.deleted",
            payload={"media_id": media_id},
        )
        return {"deleted": True}


media_service = MediaService()
