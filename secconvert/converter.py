"""Local media conversion (video / audio / images) powered by FFmpeg."""
from __future__ import annotations

import json
import shutil
import subprocess
from collections import deque
from dataclasses import dataclass
from pathlib import Path

from . import config
from .errors import Cancelled, UserError
from .jobs import Job, log
from .security import sanitize_filename, unique_path, validate_local_file

VIDEO_FORMATS = ["mp4", "mkv", "webm", "avi", "mov", "mp3", "wav"]
AUDIO_FORMATS = ["mp3", "wav"]
IMAGE_FORMATS = ["png", "jpg", "webp"]
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".tif", ".tiff"}
VIDEO_EXTS = {".mp4", ".mkv", ".avi", ".mov", ".webm", ".flv", ".wmv", ".m4v", ".mpg", ".mpeg", ".3gp", ".ts"}
AUDIO_EXTS = {".mp3", ".wav", ".flac", ".ogg", ".m4a", ".aac", ".opus"}
MEDIA_EXTS = VIDEO_EXTS | AUDIO_EXTS | IMAGE_EXTS
RESOLUTIONS = ["original", "1080", "720", "480"]
QUALITY_IDX = {"high": 0, "balanced": 1, "small": 2}


@dataclass
class MediaInfo:
    kind: str  # video | audio | image
    duration: float
    formats: list[str]


def _bin(name: str) -> str:
    path = shutil.which(name)
    if not path:
        raise UserError("FFmpeg not found. Install it and make sure it is on your PATH.")
    return path


def probe(path) -> MediaInfo:
    p = validate_local_file(path)
    try:
        r = subprocess.run(
            [_bin("ffprobe"), "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(p)],
            capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL,
        )
    except subprocess.TimeoutExpired:
        raise UserError("Timed out while reading the file.") from None
    if r.returncode != 0:
        raise UserError("Unrecognized or corrupt media file.")
    data = json.loads(r.stdout or "{}")
    streams = data.get("streams") or []
    has_video = any(s.get("codec_type") == "video" and not s.get("disposition", {}).get("attached_pic") for s in streams)
    has_audio = any(s.get("codec_type") == "audio" for s in streams)
    try:
        duration = float((data.get("format") or {}).get("duration") or 0)
    except ValueError:
        duration = 0.0
    if p.suffix.lower() in IMAGE_EXTS and has_video:
        return MediaInfo("image", 0.0, IMAGE_FORMATS)
    if has_video:
        return MediaInfo("video", duration, VIDEO_FORMATS)
    if has_audio:
        return MediaInfo("audio", duration, AUDIO_FORMATS)
    raise UserError("No audio, video or image stream found in this file.")


def _build_args(info: MediaInfo, fmt: str, res: str, quality: str) -> list[str]:
    q = QUALITY_IDX.get(quality, 1)
    if info.kind == "image":
        scale = [] if res == "original" else ["-vf", f"scale=-2:'min({int(res)},ih)'"]
        extra = {"png": [], "jpg": ["-q:v", ["2", "4", "8"][q]], "webp": ["-quality", ["95", "80", "60"][q]]}[fmt]
        return ["-map", "0:v:0", "-frames:v", "1", *scale, *extra]
    if fmt == "mp3":
        return ["-map", "0:a:0", "-vn", "-c:a", "libmp3lame", "-q:a", ["0", "2", "5"][q]]
    if fmt == "wav":
        return ["-map", "0:a:0", "-vn", "-c:a", "pcm_s16le"]
    vf = "scale=trunc(iw/2)*2:trunc(ih/2)*2" if res == "original" else f"scale=-2:'trunc(min({int(res)},ih)/2)*2'"
    args = ["-map", "0:v:0", "-map", "0:a:0?", "-vf", vf]
    if fmt in ("mp4", "mov", "mkv"):
        args += ["-c:v", "libx264", "-preset", "medium", "-crf", str([18, 23, 28][q]), "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "160k"]
        if fmt != "mkv":
            args += ["-movflags", "+faststart"]
    elif fmt == "webm":
        args += ["-c:v", "libvpx-vp9", "-b:v", "0", "-crf", str([25, 32, 38][q]), "-row-mt", "1", "-c:a", "libopus", "-b:a", "128k"]
    elif fmt == "avi":
        args += ["-c:v", "mpeg4", "-q:v", ["2", "5", "9"][q], "-c:a", "libmp3lame", "-b:a", "192k"]
    return args


def _run_ffmpeg(src: Path, args: list[str], out: Path, duration: float, job: Job) -> None:
    cmd = [_bin("ffmpeg"), "-hide_banner", "-nostdin", "-y", "-i", str(src), *args, "-progress", "pipe:1", "-nostats", str(out)]
    tail: deque[str] = deque(maxlen=15)
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, text=True, encoding="utf-8", errors="replace")
    try:
        for line in proc.stdout:  # type: ignore[union-attr]
            if job.cancel.is_set():
                proc.terminate()
                raise Cancelled()
            line = line.strip()
            if line.startswith(("out_time_us=", "out_time_ms=")) and duration > 0:
                try:
                    secs = int(line.split("=", 1)[1]) / 1_000_000
                    job.progress = max(0.0, min(secs / duration, 0.99))
                except ValueError:
                    pass
            elif "=" not in line:
                tail.append(line)
        if proc.wait() != 0:
            log.error("ffmpeg failed: %s", " | ".join(tail))
            raise UserError("FFmpeg could not convert this file (unsupported codec or corrupt data).")
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()


def convert(path, fmt: str, res: str, quality: str, job: Job) -> Path:
    src = validate_local_file(path)
    if res not in RESOLUTIONS:
        raise UserError("Invalid resolution.")
    job.message = "Reading file…"
    info = probe(src)
    if fmt not in info.formats:
        raise UserError(f"{src.name} cannot be converted to {fmt.upper()}.")
    job.message = "Converting…"
    with config.workdir() as tmp:
        out = tmp / f"out.{fmt}"
        _run_ffmpeg(src, _build_args(info, fmt, res, quality), out, info.duration, job)
        if not out.is_file() or out.stat().st_size == 0:
            raise UserError("Conversion produced an empty file.")
        dest = unique_path(config.OUTPUT_DIR, f"{sanitize_filename(src.stem)}.{fmt}")
        shutil.move(str(out), str(dest))
    return dest
