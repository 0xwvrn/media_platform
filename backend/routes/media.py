from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession
from backend.config import settings
from backend.db import get_db
from backend.dependencies.auth import get_current_user_id
from backend.schemas.media import CompleteUploadRequest, InitUploadRequest
from backend.services.media_service import MediaError, media_service

router = APIRouter(prefix="/media", tags=["media"])


@router.get("", status_code=status.HTTP_200_OK)
async def list_media(
    user_id: str = Depends(get_current_user_id),
    db: AsyncSession = Depends(get_db),
):
    items = await media_service.list_user_media(db, user_id)
    return {
        "status": "success",
        "data": [item.model_dump(mode="json") for item in items],
    }


@router.post("/upload/init", status_code=status.HTTP_201_CREATED)
async def init_upload(
    payload: InitUploadRequest,
    user_id: str = Depends(get_current_user_id),
    db: AsyncSession = Depends(get_db),
):
    try:
        result = await media_service.init_upload(db, user_id, payload)
        return {"status": "success", "data": result.model_dump(mode="json")}
    except MediaError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc


@router.put("/upload/chunk", status_code=status.HTTP_200_OK)
async def upload_chunk(
    request: Request,
    x_media_id: str = Header(..., alias="x-media-id"),
    x_chunk_index: int = Header(..., alias="x-chunk-index"),
    user_id: str = Depends(get_current_user_id),
    db: AsyncSession = Depends(get_db),
):
    content_length = request.headers.get("content-length")
    if content_length and content_length.isdigit():
        if int(content_length) > settings.MAX_CHUNK_BYTES:
            raise HTTPException(
                status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                detail=f"Chunk exceeds maximum allowed size ({settings.MAX_CHUNK_BYTES} bytes)",
            )

    body = await request.body()
    if not body:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Chunk binary payload required in request body",
        )
    if len(body) > settings.MAX_CHUNK_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"Chunk exceeds maximum allowed size ({settings.MAX_CHUNK_BYTES} bytes)",
        )

    try:
        result = await media_service.upload_chunk(
            db,
            user_id=user_id,
            media_id=x_media_id,
            chunk_index=x_chunk_index,
            chunk_data=body,
        )
        return {"status": "success", "data": result.model_dump(mode="json")}
    except MediaError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc


@router.get("/upload/{media_id}/status", status_code=status.HTTP_200_OK)
async def get_upload_status(
    media_id: str,
    user_id: str = Depends(get_current_user_id),
    db: AsyncSession = Depends(get_db),
):
    try:
        result = await media_service.get_upload_status(db, user_id, media_id)
        return {"status": "success", "data": result.model_dump(mode="json")}
    except MediaError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc


@router.post("/upload/complete", status_code=status.HTTP_200_OK)
async def complete_upload(
    payload: CompleteUploadRequest,
    user_id: str = Depends(get_current_user_id),
    db: AsyncSession = Depends(get_db),
):
    try:
        result = await media_service.complete_upload(db, user_id, payload.media_id)
        return {"status": "success", "data": result.model_dump(mode="json")}
    except MediaError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc


@router.get("/{media_id}/stream")
async def stream_media(
    media_id: str,
    range_header: str | None = Header(default=None, alias="Range"),
    user_id: str = Depends(get_current_user_id),
    db: AsyncSession = Depends(get_db),
):
    try:
        descriptor = await media_service.get_media_stream(
            db,
            user_id=user_id,
            media_id=media_id,
            range_header=range_header,
        )
    except MediaError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc

    headers = {
        "Accept-Ranges": "bytes",
        "Content-Length": str(descriptor.end - descriptor.start + 1),
    }
    status_code = status.HTTP_200_OK
    if descriptor.is_partial:
        status_code = status.HTTP_206_PARTIAL_CONTENT
        headers["Content-Range"] = (
            f"bytes {descriptor.start}-{descriptor.end}/{descriptor.total_size}"
        )

    return StreamingResponse(
        descriptor.stream,
        status_code=status_code,
        media_type=descriptor.mime_type,
        headers=headers,
    )


@router.delete("/{media_id}", status_code=status.HTTP_200_OK)
async def delete_media(
    media_id: str,
    user_id: str = Depends(get_current_user_id),
    db: AsyncSession = Depends(get_db),
):
    try:
        result = await media_service.delete_media(db, user_id, media_id)
        return {"status": "success", "data": result}
    except MediaError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
