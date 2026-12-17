from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlparse
import json
import os
import re
import subprocess

import yt_dlp
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel
from starlette.background import BackgroundTask

app = FastAPI()
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        os.environ.get("FRONTEND_ORIGIN", "http://localhost:5173"),
        "http://127.0.0.1:5173",
    ],
    allow_methods=["POST"],
    allow_headers=["*"],
)


class VideoRequest(BaseModel):
    url: str
    quality: str | None = None


def checked_url(value: str) -> str:
    parsed = None
    try:
        parsed = urlparse(value.strip())
        host = (parsed.hostname or "").lower()
    except ValueError:
        host = ""
    if not parsed or parsed.scheme not in ("http", "https") or host not in {
        "youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be", "www.youtu.be"
    }:
        raise HTTPException(400, "Enter a valid youtube.com or youtu.be video URL.")
    return value.strip()


def ydl_options(**overrides):
    return {
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        **overrides,
    }


@app.post("/formats")
def formats(request: VideoRequest):
    url = checked_url(request.url)
    try:
        with yt_dlp.YoutubeDL(ydl_options(skip_download=True)) as ydl:
            info = ydl.extract_info(url, download=False)
    except Exception as exc:
        raise HTTPException(400, f"Could not retrieve video: {exc}") from exc

    sizes = {}
    for item in info.get("formats", []):
        width, height = item.get("width"), item.get("height")
        if not width or not height or item.get("vcodec") == "none":
            continue
        key = f"{width}x{height}"
        vertical = height > width
        label = f"{width}×{height} (vertical)" if vertical else f"{height}p ({width}×{height})"
        sizes[key] = {"value": key, "label": label}
    qualities = sorted(sizes.values(), key=lambda q: tuple(map(int, q["value"].split("x"))))
    if not qualities:
        raise HTTPException(400, "No downloadable video formats were found.")
    return {
        "title": info.get("title", "YouTube video"),
        "thumbnail": info.get("thumbnail"),
        "duration": info.get("duration"),
        "qualities": qualities,
    }


@app.post("/download")
def download(request: VideoRequest):
    url = checked_url(request.url)
    if not request.quality or not re.fullmatch(r"\d+x\d+", request.quality):
        raise HTTPException(400, "Choose a video quality first.")
    width, height = request.quality.split("x")
    temp_dir = TemporaryDirectory(prefix="yt-download-")
    try:
        options = ydl_options(
            # Prefer H.264 video and AAC audio for broad editor compatibility.
            format=(
                f"bestvideo[width={width}][height={height}][vcodec^=avc1]+"
                f"bestaudio[acodec^=mp4a]/"
                f"best[width={width}][height={height}][vcodec^=avc1][acodec^=mp4a]/"
                f"bestvideo[width={width}][height={height}]+bestaudio/"
                f"best[width={width}][height={height}]"
            ),
            merge_output_format="mp4",
            outtmpl=str(Path(temp_dir.name) / "%(title).150B.%(ext)s"),
        )
        with yt_dlp.YoutubeDL(options) as ydl:
            ydl.download([url])
        files = list(Path(temp_dir.name).glob("*.mp4"))
        if not files:
            raise RuntimeError("yt-dlp did not produce an MP4 file. Check that FFmpeg is installed.")
        source = files[0]
        probe = subprocess.run(
            ["ffprobe", "-v", "error", "-show_streams", "-of", "json", str(source)],
            check=True, capture_output=True, text=True,
        )
        streams = json.loads(probe.stdout).get("streams", [])
        video = next((stream for stream in streams if stream.get("codec_type") == "video"), None)
        audio = next((stream for stream in streams if stream.get("codec_type") == "audio"), None)
        if not video:
            raise RuntimeError("The downloaded file has no video stream.")

        # MP4 alone does not ensure editor compatibility: high resolutions often
        # arrive as AV1/VP9 plus Opus. Re-encode only when needed.
        compatible_video = video.get("codec_name") == "h264" and video.get("pix_fmt") == "yuv420p"
        compatible_audio = not audio or audio.get("codec_name") == "aac"
        if not compatible_video or not compatible_audio:
            converted = Path(temp_dir.name) / f"{source.stem}-compatible.mp4"
            command = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", str(source), "-map", "0:v:0", "-map", "0:a:0?"]
            if compatible_video:
                command += ["-c:v", "copy"]
            else:
                command += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p"]
            if audio:
                command += ["-c:a", "copy"] if compatible_audio else ["-c:a", "aac", "-b:a", "192k"]
            command += ["-movflags", "+faststart", str(converted)]
            try:
                subprocess.run(command, check=True, capture_output=True, text=True)
            except subprocess.CalledProcessError as exc:
                raise RuntimeError(f"FFmpeg could not make an editor-compatible MP4: {exc.stderr[-1500:]}") from exc
            source = converted

        filename = source.name
        return FileResponse(
            source, media_type="video/mp4", filename=filename,
            background=BackgroundTask(temp_dir.cleanup),
        )
    except Exception as exc:
        temp_dir.cleanup()
        raise HTTPException(400, f"Download failed: {exc}") from exc
