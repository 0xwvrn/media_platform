from abc import ABC, abstractmethod
from collections.abc import AsyncIterator


class StorageProvider(ABC):
    @abstractmethod
    async def save_chunk(
        self, media_id: str, chunk_index: int, data: bytes
    ) -> str:
        ...

    @abstractmethod
    def read_chunk(
        self,
        storage_key: str,
        start: int = 0,
        end: int | None = None,
        block_size: int = 64 * 1024,
    ) -> AsyncIterator[bytes]:
        ...

    @abstractmethod
    async def delete_media(
        self, media_id: str, chunk_keys: list[str]
    ) -> None:
        ...
