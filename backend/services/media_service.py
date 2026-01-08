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


class MediaService:
    def __init__(self, storage: StorageProvider = default_storage) -> None:
        self.storage = storage

    async def init_upload(
        self, db: AsyncSession, user_id: str, data: InitUploadRequest
    ) -> InitUploadResponse:
        sanitized = sanitize_filename(data.filename)

        media = Media(
            owner_id=user_id,
            original_filename=data.filename,
            sanitized_filename=sanitized,
            mime_type=data.mime_type,
            total_size=data.total_size,
            chunk_count=data.chunk_count,
            uploaded_chunks=0,
            status=MediaStatus.UPLOADING,
        )
        db.add(media)
        await db.flush()  # Populate media.id within the same transaction

        chunks: list[MediaChunk] = []
        for idx in range(data.chunk_count):
            byte_start = idx * data.chunk_size
            byte_end = min((idx + 1) * data.chunk_size - 1, data.total_size - 1)
            chunk_len = byte_end - byte_start + 1
            chunks.append(
                MediaChunk(
                    media_id=media.id,
                    chunk_index=idx,
                    byte_start=byte_start,
                    byte_end=byte_end,
                    size=chunk_len,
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
        media_stmt = select(Media).where(Media.id == media_id, Media.owner_id == user_id)
        media = (await db.execute(media_stmt)).scalar_one_or_none()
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

        # Persist binary segment first (atomic temp-file write on disk)
        storage_key = await self.storage.save_chunk(media_id, chunk_index, chunk_data)

        # Lock chunk and media rows to keep uploaded_chunks idempotent under concurrency
        chunk_stmt = (
            select(MediaChunk)
            .where(
                MediaChunk.media_id == media_id,
                MediaChunk.chunk_index == chunk_index,
            )
            .with_for_update()
        )
        chunk = (await db.execute(chunk_stmt)).scalar_one_or_none()
        if chunk is None:
            raise MediaError("Chunk index record missing", status_code=404)

        locked_media_stmt = (
            select(Media).where(Media.id == media_id).with_for_update()
        )
        locked_media = (await db.execute(locked_media_stmt)).scalar_one()

        was_uploaded = chunk.is_uploaded
        chunk.is_uploaded = True
        chunk.storage_key = storage_key
        chunk.size = len(chunk_data)

        if not was_uploaded:
            locked_media.uploaded_chunks += 1

        await db.commit()

        uploaded = locked_media.uploaded_chunks
        total = locked_media.chunk_count
        progress = round((uploaded / total) * 100.0, 2) if total > 0 else 0.0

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
        stmt = (
            select(Media)
            .options(selectinload(Media.chunks))
            .where(Media.id == media_id, Media.owner_id == user_id)
        )
        media = (await db.execute(stmt)).scalar_one_or_none()
        if media is None:
            raise MediaError("Media not found or unauthorized", status_code=404)

        missing = [c.chunk_index for c in media.chunks if not c.is_uploaded or not c.storage_key]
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
        stmt = (
            select(Media)
            .options(selectinload(Media.chunks))
            .where(Media.id == media_id, Media.owner_id == user_id)
        )
        media = (await db.execute(stmt)).scalar_one_or_none()
        if media is None:
            raise MediaError("Media session not found", status_code=404)

        missing = sorted(c.chunk_index for c in media.chunks if not c.is_uploaded)
        progress = (
            round((media.uploaded_chunks / media.chunk_count) * 100.0, 2)
            if media.chunk_count > 0
            else 0.0
        )

        return UploadStatusResponse(
            media_id=media.id,
            original_filename=media.original_filename,
            status=media.status,
            total_size=media.total_size,
            chunk_count=media.chunk_count,
            uploaded_chunks=media.uploaded_chunks,
            progress_percent=progress,
            missing_chunk_indexes=missing,
        )

    async def list_user_media(
        self, db: AsyncSession, user_id: str
    ) -> list[MediaItemResponse]:
        stmt = (
            select(Media)
            .where(Media.owner_id == user_id)
            .order_by(Media.created_at.desc())
        )
        items = (await db.execute(stmt)).scalars().all()
        return [MediaItemResponse.model_validate(m) for m in items]

    async def get_media_stream(
        self,
        db: AsyncSession,
        *,
        user_id: str,
        media_id: str,
        range_header: str | None = None,
    ) -> StreamDescriptor:
        stmt = select(Media).where(Media.id == media_id, Media.owner_id == user_id)
        media = (await db.execute(stmt)).scalar_one_or_none()
        if media is None or not media.filepath:
            raise MediaError(
                "Media file not found or not yet ready", status_code=404
            )

        total_size = await self.storage.get_file_size(media.filepath)
        if total_size == 0:
            raise MediaError("Stored media file is empty", status_code=404)

        if range_header:
            match = RANGE_RE.match(range_header.strip())
            if not match:
                raise MediaError("Malformed Range header", status_code=416)
            start = int(match.group(1))
            end = int(match.group(2)) if match.group(2) else total_size - 1
            if start >= total_size or end < start or end >= total_size:
                raise MediaError("Requested range not satisfiable", status_code=416)
            stream = self.storage.stream_file(media.filepath, start=start, end=end)
            return StreamDescriptor(
                stream=stream,
                mime_type=media.mime_type,
                total_size=total_size,
                start=start,
                end=end,
                is_partial=True,
            )

        stream = self.storage.stream_file(
            media.filepath, start=0, end=total_size - 1
        )
        return StreamDescriptor(
            stream=stream,
            mime_type=media.mime_type,
            total_size=total_size,
            start=0,
            end=total_size - 1,
            is_partial=False,
        )

    async def delete_media(
        self, db: AsyncSession, user_id: str, media_id: str
    ) -> dict[str, bool]:
        stmt = select(Media).where(Media.id == media_id, Media.owner_id == user_id)
        media = (await db.execute(stmt)).scalar_one_or_none()
        if media is None:
            raise MediaError("Media not found", status_code=404)

        filepath = media.filepath
        await self.storage.delete_media(media_id, filepath)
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
