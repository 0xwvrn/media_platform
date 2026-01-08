from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from dataclasses import dataclass


@dataclass(frozen=True)
class ReassembledFile:
    filepath: str
    total_bytes: int


class StorageProvider(ABC):
    @abstractmethod
    async def save_chunk(
        self, media_id: str, chunk_index: int, data: bytes
    ) -> str:
        ...

    @abstractmethod
    async def reassemble_file(
        self, media_id: str, chunk_keys: list[str], filename: str
    ) -> ReassembledFile:
        ...

    @abstractmethod
    async def get_file_size(self, filepath: str) -> int:
        ...

    @abstractmethod
    def stream_file(
        self,
        filepath: str,
        start: int,
        end: int,
        block_size: int = 64 * 1024,
    ) -> AsyncIterator[bytes]:
        ...

    @abstractmethod
    async def delete_media(
        self, media_id: str, filepath: str | None = None
    ) -> None:
        ...
