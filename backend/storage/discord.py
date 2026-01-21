import asyncio
import logging
import httpx
from backend.core.config import settings

logger = logging.getLogger("backend.storage.discord")

DISCORD_API_BASE = "https://discord.com/api/v10"
DISCORD_KEY_PREFIX = "discord:"


def is_discord_key(storage_key: str) -> bool:
    return storage_key.startswith(DISCORD_KEY_PREFIX)


def parse_discord_key(storage_key: str) -> tuple[str, str]:
    parts = storage_key.split(":")
    if len(parts) != 3 or parts[0] != "discord":
        raise ValueError(f"Invalid Discord storage key: {storage_key}")
    return parts[1], parts[2]


class DiscordStorage:
    def __init__(
        self,
        bot_token: str | None = None,
        channel_id: str | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.bot_token = bot_token
        self.channel_id = channel_id
        self.transport = transport

    def _credentials(self) -> tuple[str, str]:
        token = self.bot_token or settings.DISCORD_BOT_TOKEN
        channel = self.channel_id or settings.DISCORD_CHANNEL_ID
        if not token or not channel:
            raise RuntimeError("DISCORD_BOT_TOKEN and DISCORD_CHANNEL_ID must be set")
        return token, channel

    def _client(self, token: str) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            headers={"Authorization": f"Bot {token}"},
            timeout=60.0,
            transport=self.transport,
        )

    async def _request_with_rate_limit(
        self, client: httpx.AsyncClient, method: str, url: str, **kwargs
    ) -> httpx.Response:
        resp = await client.request(method, url, **kwargs)
        for _ in range(3):
            if resp.status_code != 429:
                break
            retry_after = float(resp.json().get("retry_after", 1.0))
            if retry_after > 10.0:
                break
            logger.warning("Discord 429 rate limit; waiting %.2fs", retry_after)
            await asyncio.sleep(retry_after)
            resp = await client.request(method, url, **kwargs)
        return resp

    async def save_chunk(self, media_id: str, chunk_index: int, data: bytes) -> str:
        token, channel_id = self._credentials()
        filename = f"{media_id}_chunk_{chunk_index}.bin"
        url = f"{DISCORD_API_BASE}/channels/{channel_id}/messages"

        async with self._client(token) as client:
            resp = await self._request_with_rate_limit(
                client,
                "POST",
                url,
                data={"content": f"{media_id} chunk {chunk_index}"},
                files={"files[0]": (filename, data, "application/octet-stream")},
            )
            if resp.status_code not in (200, 201):
                raise RuntimeError(
                    f"Discord upload failed ({resp.status_code}): {resp.text[:300]}"
                )
            message_id = resp.json()["id"]
            return f"{DISCORD_KEY_PREFIX}{channel_id}:{message_id}"

    async def read_chunk(self, storage_key: str) -> bytes:
        token, _ = self._credentials()
        channel_id, message_id = parse_discord_key(storage_key)
        msg_url = f"{DISCORD_API_BASE}/channels/{channel_id}/messages/{message_id}"

        async with self._client(token) as client:
            # Fetch message metadata first to get a fresh (non-expired) signed CDN URL.
            msg_resp = await self._request_with_rate_limit(client, "GET", msg_url)
            if msg_resp.status_code != 200:
                raise RuntimeError(
                    f"Discord fetch message failed ({msg_resp.status_code}): {msg_resp.text[:300]}"
                )
            attachments = msg_resp.json().get("attachments", [])
            if not attachments:
                raise RuntimeError(f"Discord message {message_id} has no attachments")

            cdn_url = attachments[0]["url"]
            dl_resp = await client.get(cdn_url)
            if dl_resp.status_code != 200:
                raise RuntimeError(
                    f"Discord CDN download failed ({dl_resp.status_code})"
                )
            return dl_resp.content

    async def delete_media(self, media_id: str, chunk_keys: list[str]) -> None:
        token, _ = self._credentials()
        async with self._client(token) as client:
            for key in chunk_keys:
                channel_id, message_id = parse_discord_key(key)
                url = f"{DISCORD_API_BASE}/channels/{channel_id}/messages/{message_id}"
                resp = await self._request_with_rate_limit(client, "DELETE", url)
                if resp.status_code not in (200, 204, 404):
                    logger.warning(
                        "Failed to delete Discord message %s (%d)",
                        message_id,
                        resp.status_code,
                    )


discord_storage = DiscordStorage()
