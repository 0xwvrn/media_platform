from abc import ABC, abstractmethod


class StorageProvider(ABC):
    @abstractmethod
    async def save_chunk(
        self, media_id: str, chunk_index: int, data: bytes
    ) -> str:
        ...

    @abstractmethod
    async def read_chunk(self, storage_key: str) -> bytes:
        ...

    @abstractmethod
    async def delete_media(
        self, media_id: str, chunk_keys: list[str]
    ) -> None:
        ...
