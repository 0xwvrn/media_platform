from backend.storage.discord import (
    DiscordStorage,
    discord_storage,
    is_discord_key,
    parse_discord_key,
)
from backend.storage.staging import StagingStore, sanitize_filename, staging


async def read_chunk_bytes(storage_key: str) -> bytes:
    if is_discord_key(storage_key):
        return await discord_storage.read_chunk(storage_key)
    return await staging.read_chunk(storage_key)


async def delete_media_chunks(media_id: str, chunk_keys: list[str]) -> None:
    discord_keys = []
    staging_keys = []
    for key in chunk_keys:
        if is_discord_key(key):
            discord_keys.append(key)
        else:
            staging_keys.append(key)

    if discord_keys:
        await discord_storage.delete_media(media_id, discord_keys)
    await staging.delete_media(media_id, staging_keys)


__all__ = [
    "DiscordStorage",
    "StagingStore",
    "delete_media_chunks",
    "discord_storage",
    "is_discord_key",
    "parse_discord_key",
    "read_chunk_bytes",
    "sanitize_filename",
    "staging",
]
