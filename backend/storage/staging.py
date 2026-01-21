import asyncio
import os
import re
import shutil
from pathlib import Path
from backend.core.config import settings


def sanitize_filename(filename: str) -> str:
    basename = os.path.basename(filename).strip()
    return re.sub(r"[^a-zA-Z0-9._-]", "_", basename) or "unnamed.bin"


class StagingStore:
    def __init__(self, base_dir: Path | None = None) -> None:
        self._base_dir = base_dir

    @property
    def base_dir(self) -> Path:
        return (self._base_dir or settings.staging_path).resolve()

    def _safe_path(self, target: str | Path) -> Path:
        base = self.base_dir
        p = Path(target)
        resolved = p.resolve() if p.is_absolute() else (base / p).resolve()
        if not resolved.is_relative_to(base):
            raise ValueError("Staging path escapes base directory")
        return resolved

    def _write_atomic(self, media_id: str, chunk_index: int, data: bytes) -> str:
        chunk_dir = self._safe_path(self.base_dir / "chunks" / media_id)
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
            shutil.rmtree(self._safe_path(self.base_dir / "chunks" / media_id), True)

        await asyncio.to_thread(_cleanup)


staging = StagingStore()
