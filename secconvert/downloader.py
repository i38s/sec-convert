"""URL grabber built on yt-dlp (1000+ sites). Never bypasses login or DRM."""
from __future__ import annotations

import shutil

from . import config
from .errors import Cancelled, UserError
from .jobs import Job
from .security import sanitize_filename, unique_path, validate_url

KINDS = {"mp4": "Video · MP4", "mp3": "Audio · MP3", "wav": "Audio · WAV"}
QUALITIES = ["best", "1080", "720", "480"]


class _Quiet:
    def debug(self, *a): ...
    def info(self, *a): ...
    def warning(self, *a): ...
    def error(self, *a): ...


def _friendly(msg: str) -> str:
    m = msg.lower()
    if "drm" in m:
        return "This content is DRM-protected and cannot be downloaded."
    if any(k in m for k in ("sign in", "log in", "login", "private", "members-only", "members only", "confirm your age", "age-restricted")):
        return "This content is private or requires login. SEC Convert does not bypass authentication."
    if "unsupported url" in m:
        return "This link or site is not supported."
    if "429" in m or "too many requests" in m:
        return "The site is rate-limiting requests. Try again later."
    if any(k in m for k in ("not available in your country", "geo", "blocked it in your country")):
        return "This content is not available in your region."
    if any(k in m for k in ("unavailable", "removed", "does not exist", "404")):
        return "This content is unavailable or was removed."
    if "ffmpeg" in m or "ffprobe" in m:
        return "FFmpeg is required. Install it and make sure it is on your PATH."
    return "Could not download this link. Try updating the engine: pip install -U yt-dlp"


def grab(url: str, kind: str, quality: str, job: Job):
    try:
        import yt_dlp
        from yt_dlp.utils import DownloadError, match_filter_func
    except ImportError:
        raise UserError("yt-dlp is not installed. Run: pip install -r requirements.txt") from None
    if kind not in KINDS or quality not in QUALITIES:
        raise UserError("Invalid options.")
    if not shutil.which("ffmpeg"):
        raise UserError("FFmpeg is required. Install it and make sure it is on your PATH.")

    job.message = "Checking link…"
    url = validate_url(url)

    with config.workdir() as tmp:
        named = {"done": False}

        def hook(d):
            job.check_cancel()
            if not named["done"]:
                title = (d.get("info_dict") or {}).get("title")
                if title:
                    job.title = f"{title[:60]}"
                    named["done"] = True
            if d["status"] == "downloading":
                total = d.get("total_bytes") or d.get("total_bytes_estimate")
                if total:
                    job.progress = min(d.get("downloaded_bytes", 0) / total, 1.0) * 0.9
                speed = d.get("_speed_str", "").strip()
                job.message = f"Downloading {speed}".strip()
            elif d["status"] == "finished":
                job.progress, job.message = 0.9, "Processing…"

        opts = {
            "outtmpl": str(tmp / "%(title).120B.%(ext)s"),
            "restrictfilenames": True,
            "noplaylist": True,
            "quiet": True,
            "no_warnings": True,
            "noprogress": True,
            "logger": _Quiet(),
            "progress_hooks": [hook],
            "match_filter": match_filter_func(f"duration <=? {config.MAX_DURATION_S}"),
            "max_filesize": config.MAX_FILE_MB * 1024 * 1024,
            "socket_timeout": 20,
            "retries": 3,
            "cachedir": False,
            "overwrites": True,
        }
        if kind == "mp4":
            h = None if quality == "best" else int(quality)
            opts["format"] = "bv*+ba/b" if h is None else f"bv*[height<={h}]+ba/b[height<={h}]"
            opts["format_sort"] = ["res", "vcodec:h264", "ext:mp4:m4a"]
            opts["merge_output_format"] = "mp4"
        else:
            opts["format"] = "bestaudio/best"
            opts["postprocessors"] = [{"key": "FFmpegExtractAudio", "preferredcodec": kind, "preferredquality": "192"}]

        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                ydl.extract_info(url, download=True)
        except Cancelled:
            raise
        except DownloadError as e:
            job.check_cancel()
            raise UserError(_friendly(str(e))) from None

        job.check_cancel()
        files = [p for p in tmp.iterdir() if p.is_file() and p.suffix not in (".part", ".ytdl", ".temp")]
        if not files:
            raise UserError(f"Nothing was downloaded (video longer than {config.MAX_DURATION_S // 60} min or over the size limit).")
        files.sort(key=lambda p: (p.suffix.lstrip(".") != kind, -p.stat().st_size))
        dest = unique_path(config.OUTPUT_DIR, sanitize_filename(files[0].name))
        shutil.move(str(files[0]), str(dest))
        return dest
