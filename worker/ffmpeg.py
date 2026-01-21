import asyncio
import json
from dataclasses import dataclass
from pathlib import Path

AUDIO_FORMATS = {
    "flac": {"ext": ".flac", "mime": "audio/flac", "codec_args": ["-c:a", "flac"]},
    "mp3": {
        "ext": ".mp3",
        "mime": "audio/mpeg",
        "codec_args": ["-c:a", "libmp3lame", "-q:a", "2"],
    },
    "m4a": {
        "ext": ".m4a",
        "mime": "audio/mp4",
        "codec_args": ["-c:a", "aac", "-b:a", "128k"],
    },
    "opus": {
        "ext": ".opus",
        "mime": "audio/opus",
        "codec_args": ["-c:a", "libopus", "-b:a", "128k"],
    },
    "ogg": {
        "ext": ".ogg",
        "mime": "audio/ogg",
        "codec_args": ["-c:a", "libvorbis", "-q:a", "5"],
    },
    "wav": {"ext": ".wav", "mime": "audio/wav", "codec_args": ["-c:a", "pcm_s16le"]},
}


@dataclass
class MediaInfo:
    duration: float | None = None
    width: int | None = None
    height: int | None = None
    has_video: bool = False
    has_audio: bool = False


async def probe_media(input_path: Path) -> MediaInfo:
    proc = await asyncio.create_subprocess_exec(
        "ffprobe",
        "-v",
        "quiet",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        str(input_path),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stdout, stderr = await proc.communicate()
    if proc.returncode != 0:
        raise RuntimeError(f"ffprobe failed: {stderr.decode().strip()}")

    data = json.loads(stdout.decode())
    info = MediaInfo()

    raw_duration = data.get("format", {}).get("duration")
    if raw_duration is not None:
        info.duration = float(raw_duration)

    for stream in data.get("streams", []):
        codec_type = stream.get("codec_type")
        disposition = stream.get("disposition", {})
        is_cover_art = (
            disposition.get("attached_pic") == 1 or disposition.get("still_image") == 1
        )
        if codec_type == "video" and not is_cover_art and not info.has_video:
            info.has_video = True
            if "width" in stream:
                info.width = int(stream["width"])
            if "height" in stream:
                info.height = int(stream["height"])
        elif codec_type == "audio":
            info.has_audio = True

    return info


async def transcode_media(
    input_path: Path,
    output_path: Path,
    info: MediaInfo,
    audio_format: str = "mp3",
    normalize: bool = True,
    on_progress=None,
) -> None:
    cmd = [
        "ffmpeg",
        "-y",
        "-nostdin",
        "-loglevel",
        "error",
        "-i",
        str(input_path),
    ]

    if info.has_video:
        cmd.extend(
            [
                "-vf",
                "scale=trunc(iw/2)*2:trunc(ih/2)*2",
                "-c:v",
                "libx264",
                "-preset",
                "fast",
                "-crf",
                "23",
                "-pix_fmt",
                "yuv420p",
            ]
        )
    else:
        cmd.append("-vn")

    if info.has_audio:
        if normalize:
            cmd.extend(["-af", "loudnorm"])
        if info.has_video:
            cmd.extend(["-c:a", "aac", "-b:a", "128k"])
        else:
            fmt = AUDIO_FORMATS.get(audio_format)
            if fmt is None:
                raise ValueError(f"Unsupported audio format: {audio_format}")
            cmd.extend(fmt["codec_args"])
    else:
        cmd.append("-an")

    if info.has_video:
        cmd.extend(["-movflags", "+faststart"])

    cmd.extend(["-progress", "pipe:1", "-nostats", str(output_path)])

    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )

    last_reported = -5.0
    if proc.stdout is not None:
        async for raw_line in proc.stdout:
            line = raw_line.decode(errors="ignore").strip()
            if not line.startswith("out_time_us="):
                continue
            if not info.duration or info.duration <= 0:
                continue

            microseconds = line.split("=", 1)[1]
            if not microseconds.isdigit():
                continue

            seconds_done = int(microseconds) / 1_000_000
            percent = min(99.0, round((seconds_done / info.duration) * 100.0, 1))

            if on_progress is not None and percent - last_reported >= 5.0:
                last_reported = percent
                await on_progress(percent)

    stderr_text = ""
    if proc.stderr is not None:
        stderr_bytes = await proc.stderr.read()
        stderr_text = stderr_bytes.decode().strip()

    await proc.wait()
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg failed: {stderr_text or proc.returncode}")
