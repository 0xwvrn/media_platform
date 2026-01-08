import math
from datetime import datetime
from pydantic import BaseModel, ConfigDict, Field, model_validator
from backend.models.media import MediaStatus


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


class InitUploadResponse(BaseModel):
    media_id: str
    original_filename: str
    chunk_count: int
    total_size: int
    status: MediaStatus


class UploadChunkResponse(BaseModel):
    media_id: str
    chunk_index: int
    uploaded_chunks: int
    chunk_count: int
    progress_percent: float
    is_complete: bool


class CompleteUploadRequest(BaseModel):
    media_id: str = Field(min_length=1, max_length=36)


class UploadStatusResponse(BaseModel):
    media_id: str
    original_filename: str
    status: MediaStatus
    total_size: int
    chunk_count: int
    uploaded_chunks: int
    progress_percent: float
    missing_chunk_indexes: list[int]


class MediaItemResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    original_filename: str
    mime_type: str
    total_size: int
    chunk_count: int
    uploaded_chunks: int
    status: MediaStatus
    filepath: str | None = None
    error_message: str | None = None
    created_at: datetime
    updated_at: datetime
