import asyncio
import os
import re
import shutil
from abc import ABC, abstractmethod
from pathlib import Path
from backend.config import settings


def sanitize_filename(filename: str) -> str:
    basename = os.path.basename(filename).strip()
    return re.sub(r"[^a-zA-Z0-9._-]", "_", basename) or "unnamed.bin"


class StorageProvider(ABC):
    @abstractmethod
    async def save_chunk(self, media_id: str, chunk_index: int, data: bytes) -> str: ...

    @abstractmethod
    async def read_chunk(self, storage_key: str) -> bytes: ...

    @abstractmethod
    async def delete_media(self, media_id: str, chunk_keys: list[str]) -> None: ...


class LocalStorage(StorageProvider):
    def __init__(self, base_dir: Path | None = None) -> None:
        self.base_dir = (base_dir or settings.storage_path).resolve()
        self.chunks_dir = self.base_dir / "chunks"
        self.chunks_dir.mkdir(parents=True, exist_ok=True)

    def _safe_path(self, target: str | Path) -> Path:
        p = Path(target)
        resolved = p.resolve() if p.is_absolute() else (self.base_dir / p).resolve()
        if not resolved.is_relative_to(self.base_dir):
            raise ValueError("Storage path escapes base directory")
        return resolved

    def _write_atomic(self, media_id: str, chunk_index: int, data: bytes) -> str:
        chunk_dir = self._safe_path(self.chunks_dir / media_id)
        chunk_dir.mkdir(parents=True, exist_ok=True)
        final_path = chunk_dir / f"chunk_{chunk_index}.bin"
        tmp_path = chunk_dir / f"chunk_{chunk_index}.bin.tmp"
        tmp_path.write_bytes(data)
        os.replace(tmp_path, final_path)
        return str(final_path.relative_to(self.base_dir))

    async def save_chunk(self, media_id: str, chunk_index: int, data: bytes) -> str:
        return await asyncio.to_thread(self._write_atomic, media_id, chunk_index, data)

    async def read_chunk(self, storage_key: str) -> bytes:
        path = self._safe_path(storage_key)
        return await asyncio.to_thread(path.read_bytes)

    async def delete_media(self, media_id: str, chunk_keys: list[str]) -> None:
        def _cleanup() -> None:
            for key in chunk_keys:
                self._safe_path(key).unlink(missing_ok=True)
            shutil.rmtree(self._safe_path(self.chunks_dir / media_id), True)

        await asyncio.to_thread(_cleanup)


storage: StorageProvider = LocalStorage()
