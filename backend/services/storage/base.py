from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from dataclasses import dataclass


@dataclass(frozen=True)
class ReassembledFile:
    filepath: str
    total_bytes: int


class StorageProvider(ABC):
    """Abstract blob store contract.

    Phase 1 uses LocalStorageProvider (local disk directories).
    A future DiscordStorageProvider can implement this same interface using
    Discord CDN attachment IDs/URLs as opaque `storage_key` values.
    """

    @abstractmethod
    async def save_chunk(
        self, media_id: str, chunk_index: int, data: bytes
    ) -> str:
        """Persist a single binary chunk and return an opaque storage key."""

    @abstractmethod
    async def reassemble_file(
        self, media_id: str, chunk_keys: list[str], filename: str
    ) -> ReassembledFile:
        """Reassemble ordered chunks into a single zero-loss media artifact."""

    @abstractmethod
    async def get_file_size(self, filepath: str) -> int:
        """Return the total byte size of a stored media artifact."""

    @abstractmethod
    def stream_file(
        self,
        filepath: str,
        start: int,
        end: int,
        block_size: int = 64 * 1024,
    ) -> AsyncIterator[bytes]:
        """Yield raw bytes in the inclusive byte range [start, end]."""

    @abstractmethod
    async def delete_media(
        self, media_id: str, filepath: str | None = None
    ) -> None:
        """Remove all chunk files and assembled media artifacts for a media ID."""
