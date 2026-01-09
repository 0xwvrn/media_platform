import asyncio
import os
import re
import shutil
from collections.abc import AsyncIterator
from pathlib import Path
import aiofiles
from backend.config import settings
from backend.services.storage.base import StorageProvider


def sanitize_filename(filename: str) -> str:
    basename = os.path.basename(filename).strip()
    return re.sub(r"[^a-zA-Z0-9._-]", "_", basename) or "unnamed.bin"


class LocalStorageProvider(StorageProvider):
    def __init__(self, base_dir: Path | None = None) -> None:
        self.base_dir = (base_dir or settings.storage_path).resolve()
        self.chunks_dir = self.base_dir / "chunks"
        self.chunks_dir.mkdir(parents=True, exist_ok=True)

    def _resolve_safe_path(self, relative_or_abs: str) -> Path:
        candidate = Path(relative_or_abs)
        resolved = (
            candidate.resolve()
            if candidate.is_absolute()
            else (self.base_dir / candidate).resolve()
        )
        if not resolved.is_relative_to(self.base_dir):
            raise ValueError("Resolved storage path escapes base directory")
        return resolved

    async def save_chunk(
        self, media_id: str, chunk_index: int, data: bytes
    ) -> str:
        media_chunk_dir = self._resolve_safe_path(str(self.chunks_dir / media_id))
        media_chunk_dir.mkdir(parents=True, exist_ok=True)

        final_path = media_chunk_dir / f"chunk_{chunk_index}.bin"
        tmp_path = media_chunk_dir / f"chunk_{chunk_index}.bin.tmp"

        async with aiofiles.open(tmp_path, "wb") as f:
            await f.write(data)
        await asyncio.to_thread(os.replace, tmp_path, final_path)

        return str(final_path.relative_to(self.base_dir))

    async def read_chunk(
        self,
        storage_key: str,
        start: int = 0,
        end: int | None = None,
        block_size: int = 64 * 1024,
    ) -> AsyncIterator[bytes]:
        full_path = self._resolve_safe_path(storage_key)
        file_size = (await asyncio.to_thread(full_path.stat)).st_size
        clamped_end = file_size - 1 if end is None else min(end, file_size - 1)
        remaining = max(0, clamped_end - start + 1)

        async with aiofiles.open(full_path, "rb") as f:
            await f.seek(start)
            while remaining > 0:
                chunk = await f.read(min(block_size, remaining))
                if not chunk:
                    break
                remaining -= len(chunk)
                yield chunk

    async def delete_media(
        self, media_id: str, chunk_keys: list[str]
    ) -> None:
        for key in chunk_keys:
            chunk_path = self._resolve_safe_path(key)
            await asyncio.to_thread(chunk_path.unlink, missing_ok=True)

        chunk_dir = self._resolve_safe_path(str(self.chunks_dir / media_id))
        await asyncio.to_thread(shutil.rmtree, chunk_dir, True)


default_storage = LocalStorageProvider()
