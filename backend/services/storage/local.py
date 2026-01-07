import asyncio
import os
import re
import shutil
from collections.abc import AsyncIterator
from pathlib import Path
import aiofiles
from backend.config import settings
from backend.services.storage.base import ReassembledFile, StorageProvider

STREAM_COPY_BLOCK_SIZE = 1024 * 1024  # 1 MiB sequential copy buffer


def sanitize_filename(filename: str) -> str:
    basename = os.path.basename(filename).strip()
    cleaned = re.sub(r"[^a-zA-Z0-9._-]", "_", basename)
    return cleaned or "unnamed.bin"


class LocalStorageProvider(StorageProvider):
    def __init__(self, base_dir: Path | None = None) -> None:
        self.base_dir = (base_dir or settings.storage_path).resolve()
        self.chunks_dir = self.base_dir / "chunks"
        self.media_dir = self.base_dir / "media"
        self.chunks_dir.mkdir(parents=True, exist_ok=True)
        self.media_dir.mkdir(parents=True, exist_ok=True)

    def _resolve_safe_path(self, relative_or_abs: str) -> Path:
        candidate = Path(relative_or_abs)
        resolved = (
            candidate.resolve()
            if candidate.is_absolute()
            else (self.base_dir / candidate).resolve()
        )
        try:
            resolved.relative_to(self.base_dir)
        except ValueError as exc:
            raise ValueError("Resolved storage path escapes base directory") from exc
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

    async def reassemble_file(
        self, media_id: str, chunk_keys: list[str], filename: str
    ) -> ReassembledFile:
        target_dir = self._resolve_safe_path(str(self.media_dir / media_id))
        target_dir.mkdir(parents=True, exist_ok=True)

        safe_name = sanitize_filename(filename)
        final_path = target_dir / safe_name
        tmp_path = target_dir / f"{safe_name}.tmp"

        total_bytes = 0
        try:
            async with aiofiles.open(tmp_path, "wb") as out_file:
                for key in chunk_keys:
                    chunk_path = self._resolve_safe_path(key)
                    async with aiofiles.open(chunk_path, "rb") as in_file:
                        while True:
                            block = await in_file.read(STREAM_COPY_BLOCK_SIZE)
                            if not block:
                                break
                            await out_file.write(block)
                            total_bytes += len(block)

            await asyncio.to_thread(os.replace, tmp_path, final_path)
        except Exception:
            if tmp_path.exists():
                await asyncio.to_thread(tmp_path.unlink, True)
            raise

        # Clean up discrete chunk directory once assembled artifact is committed
        chunk_dir = self.chunks_dir / media_id
        if chunk_dir.exists():
            await asyncio.to_thread(shutil.rmtree, chunk_dir, True)

        return ReassembledFile(
            filepath=str(final_path.relative_to(self.base_dir)),
            total_bytes=total_bytes,
        )

    async def get_file_size(self, filepath: str) -> int:
        full_path = self._resolve_safe_path(filepath)
        stat = await asyncio.to_thread(full_path.stat)
        return stat.st_size

    async def stream_file(
        self,
        filepath: str,
        start: int,
        end: int,
        block_size: int = 64 * 1024,
    ) -> AsyncIterator[bytes]:
        full_path = self._resolve_safe_path(filepath)
        remaining = max(0, end - start + 1)

        async with aiofiles.open(full_path, "rb") as f:
            await f.seek(start)
            while remaining > 0:
                to_read = min(block_size, remaining)
                chunk = await f.read(to_read)
                if not chunk:
                    break
                remaining -= len(chunk)
                yield chunk

    async def delete_media(
        self, media_id: str, filepath: str | None = None
    ) -> None:
        chunk_dir = self._resolve_safe_path(str(self.chunks_dir / media_id))
        if chunk_dir.exists():
            await asyncio.to_thread(shutil.rmtree, chunk_dir, True)

        if filepath:
            file_path = self._resolve_safe_path(filepath)
            if file_path.exists():
                await asyncio.to_thread(file_path.unlink, True)

        media_dir = self._resolve_safe_path(str(self.media_dir / media_id))
        if media_dir.exists():
            await asyncio.to_thread(shutil.rmtree, media_dir, True)


default_storage = LocalStorageProvider()
