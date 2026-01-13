import math
from fastapi import APIRouter, Body, Depends, Header, HTTPException, Request, status
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from backend.config import settings
from backend.db import get_db
from backend.models import Media, MediaChunk, MediaStatus
from backend.redis import (
    AudioFormat,
    MediaJob,
    enqueue_media_job,
    get_redis,
    publish_media_event,
)
from backend.storage import sanitize_filename, storage

router = APIRouter(prefix="/media", tags=["media"])


class InitUploadRequest(BaseModel):
    filename: str = Field(min_length=1, max_length=255)
    total_size: int = Field(gt=0)
    mime_type: str = Field(min_length=1, max_length=128)
    chunk_count: int = Field(gt=0)
    chunk_size: int = Field(gt=0)

    @model_validator(mode="after")
    def validate_chunk_math(self) -> "InitUploadRequest":
        expected = math.ceil(self.total_size / self.chunk_size)
        if self.chunk_count != expected:
            raise ValueError(
                f"chunk_count ({self.chunk_count}) does not match "
                f"ceil(total_size / chunk_size) ({expected})"
            )
        return self


class CompleteUploadRequest(BaseModel):
    media_id: str = Field(min_length=1, max_length=36)
    transcode: bool = False
    audio_format: AudioFormat = "mp3"
    normalize: bool = True


class TranscodeRequest(BaseModel):
    audio_format: AudioFormat = "mp3"
    normalize: bool = True


def _progress(uploaded: int, total: int) -> float:
    return round((uploaded / total) * 100.0, 2) if total > 0 else 0.0


def _serialize_media(media: Media) -> dict:
    return {
        "id": media.id,
        "original_filename": media.original_filename,
        "mime_type": media.mime_type,
        "total_size": media.total_size,
        "chunk_count": media.chunk_count,
        "uploaded_chunks": media.uploaded_chunks,
        "status": media.status.value,
        "filepath": media.filepath,
        "duration": media.duration,
        "width": media.width,
        "height": media.height,
        "error_message": media.error_message,
        "created_at": media.created_at.isoformat(),
        "updated_at": media.updated_at.isoformat(),
    }


@router.get("")
async def list_media(db: AsyncSession = Depends(get_db)):
    items = (
        (await db.execute(select(Media).order_by(Media.created_at.desc())))
        .scalars()
        .all()
    )
    return [_serialize_media(m) for m in items]


@router.post("/upload/init", status_code=status.HTTP_201_CREATED)
async def init_upload(payload: InitUploadRequest, db: AsyncSession = Depends(get_db)):
    media = Media(
        original_filename=payload.filename,
        sanitized_filename=sanitize_filename(payload.filename),
        mime_type=payload.mime_type,
        total_size=payload.total_size,
        chunk_count=payload.chunk_count,
        uploaded_chunks=0,
        status=MediaStatus.UPLOADING,
    )
    db.add(media)
    await db.flush()

    chunks = []
    for idx in range(payload.chunk_count):
        start = idx * payload.chunk_size
        end = min((idx + 1) * payload.chunk_size - 1, payload.total_size - 1)
        chunks.append(
            MediaChunk(
                media_id=media.id,
                chunk_index=idx,
                byte_start=start,
                byte_end=end,
                size=end - start + 1,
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

    return {
        "media_id": media.id,
        "original_filename": media.original_filename,
        "chunk_count": media.chunk_count,
        "total_size": media.total_size,
        "status": media.status.value,
    }


@router.put("/upload/chunk")
async def upload_chunk(
    request: Request,
    media_id: str = Header(..., alias="x-media-id"),
    chunk_index: int = Header(..., alias="x-chunk-index"),
    db: AsyncSession = Depends(get_db),
):
    body = await request.body()
    if not body:
        raise HTTPException(status_code=400, detail="Chunk binary payload required")
    if len(body) > settings.MAX_CHUNK_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"Chunk exceeds max size ({settings.MAX_CHUNK_BYTES} bytes)",
        )

    media = (
        await db.execute(select(Media).where(Media.id == media_id))
    ).scalar_one_or_none()
    if media is None:
        raise HTTPException(status_code=404, detail="Media not found")
    if media.status != MediaStatus.UPLOADING:
        raise HTTPException(
            status_code=409,
            detail=f"Cannot upload chunk while status is {media.status.value}",
        )

    chunk = (
        await db.execute(
            select(MediaChunk).where(
                MediaChunk.media_id == media_id,
                MediaChunk.chunk_index == chunk_index,
            )
        )
    ).scalar_one_or_none()
    if chunk is None:
        raise HTTPException(
            status_code=400, detail=f"Invalid chunk_index {chunk_index}"
        )
    if len(body) != chunk.size:
        raise HTTPException(
            status_code=400,
            detail=f"Chunk size mismatch: expected {chunk.size} bytes, got {len(body)}",
        )

    storage_key = await storage.save_chunk(media_id, chunk_index, body)

    locked_chunk = (
        await db.execute(
            select(MediaChunk).where(MediaChunk.id == chunk.id).with_for_update()
        )
    ).scalar_one()
    locked_media = (
        await db.execute(select(Media).where(Media.id == media_id).with_for_update())
    ).scalar_one()

    if not locked_chunk.is_uploaded:
        locked_media.uploaded_chunks += 1
    locked_chunk.is_uploaded = True
    locked_chunk.storage_key = storage_key
    await db.commit()

    uploaded = locked_media.uploaded_chunks
    total = locked_media.chunk_count
    progress_data = {
        "chunk_index": chunk_index,
        "uploaded_chunks": uploaded,
        "chunk_count": total,
        "progress_percent": _progress(uploaded, total),
    }

    await publish_media_event(
        media_id=media_id, event_type="upload.chunk", payload=progress_data
    )

    return {"media_id": media_id, **progress_data, "is_complete": uploaded >= total}


@router.get("/upload/{media_id}/status")
async def get_upload_status(media_id: str, db: AsyncSession = Depends(get_db)):
    media = (
        await db.execute(
            select(Media)
            .options(selectinload(Media.chunks))
            .where(Media.id == media_id)
        )
    ).scalar_one_or_none()
    if media is None:
        raise HTTPException(status_code=404, detail="Media session not found")

    missing = sorted(c.chunk_index for c in media.chunks if not c.is_uploaded)
    return {
        "media_id": media.id,
        "original_filename": media.original_filename,
        "status": media.status.value,
        "total_size": media.total_size,
        "chunk_count": media.chunk_count,
        "uploaded_chunks": media.uploaded_chunks,
        "progress_percent": _progress(media.uploaded_chunks, media.chunk_count),
        "missing_chunk_indexes": missing,
    }


@router.post("/upload/complete")
async def complete_upload(
    payload: CompleteUploadRequest, db: AsyncSession = Depends(get_db)
):
    media = (
        await db.execute(
            select(Media)
            .options(selectinload(Media.chunks))
            .where(Media.id == payload.media_id)
        )
    ).scalar_one_or_none()
    if media is None:
        raise HTTPException(status_code=404, detail="Media not found")
    if media.status != MediaStatus.UPLOADING:
        raise HTTPException(
            status_code=409,
            detail=f"Cannot complete upload while status is {media.status.value}",
        )

    missing = [
        c.chunk_index for c in media.chunks if not c.is_uploaded or not c.storage_key
    ]
    if missing:
        raise HTTPException(
            status_code=400,
            detail=f"Upload incomplete. Missing {len(missing)} chunk(s): {missing[:10]}",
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
        transcode=payload.transcode,
        audio_format=payload.audio_format,
        normalize=payload.normalize,
    )
    try:
        job_id = await enqueue_media_job(get_redis(), job)
    except Exception as exc:
        media.status = MediaStatus.FAILED
        media.error_message = f"Failed to enqueue processing job: {exc}"
        await db.commit()
        await publish_media_event(
            media_id=media.id,
            event_type="upload.failed",
            payload={"status": MediaStatus.FAILED.value, "error": media.error_message},
        )
        raise HTTPException(status_code=503, detail=media.error_message) from exc

    await publish_media_event(
        media_id=media.id,
        event_type="upload.queued",
        payload={
            "job_id": job_id,
            "status": media.status.value,
            "chunk_count": media.chunk_count,
            "total_size": media.total_size,
        },
    )

    return _serialize_media(media)


@router.post("/{media_id}/transcode")
async def transcode_media_endpoint(
    media_id: str,
    payload: TranscodeRequest = Body(default_factory=TranscodeRequest),
    db: AsyncSession = Depends(get_db),
):
    media = (
        await db.execute(select(Media).where(Media.id == media_id))
    ).scalar_one_or_none()
    if media is None:
        raise HTTPException(status_code=404, detail="Media not found")
    if media.status != MediaStatus.READY:
        raise HTTPException(
            status_code=409,
            detail=f"Can only transcode READY media (current status: {media.status.value})",
        )

    media.status = MediaStatus.PROCESSING
    media.error_message = None
    await db.commit()
    await db.refresh(media)

    job = MediaJob(
        media_id=media.id,
        original_filename=media.original_filename,
        mime_type=media.mime_type,
        transcode=True,
        audio_format=payload.audio_format,
        normalize=payload.normalize,
    )
    job_id = await enqueue_media_job(get_redis(), job)

    await publish_media_event(
        media_id=media.id,
        event_type="transcode.queued",
        payload={"job_id": job_id, "status": media.status.value},
    )
    return _serialize_media(media)


@router.delete("/{media_id}")
async def delete_media(media_id: str, db: AsyncSession = Depends(get_db)):
    media = (
        await db.execute(
            select(Media)
            .options(selectinload(Media.chunks))
            .where(Media.id == media_id)
        )
    ).scalar_one_or_none()
    if media is None:
        raise HTTPException(status_code=404, detail="Media not found")

    chunk_keys = [c.storage_key for c in media.chunks if c.storage_key]
    await storage.delete_media(media_id, chunk_keys)
    await db.delete(media)
    await db.commit()

    await publish_media_event(
        media_id=media_id,
        event_type="media.deleted",
        payload={"media_id": media_id},
    )
    return {"deleted": True}
