import math
from pydantic import BaseModel, Field, model_validator
from backend.core.redis import AudioFormat
from backend.models import Media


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


def serialize_media(media: Media) -> dict:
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
