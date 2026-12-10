"""Runtime configuration, read from environment variables or a .env file."""
from __future__ import annotations

import os
import re
import shutil
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

HOME_DIR = Path.home() / ".sec-convert"
TEMP_PREFIX = "secconvert-"


def _load_dotenv() -> None:
    for candidate in (Path.cwd() / ".env", HOME_DIR / ".env"):
        if not candidate.is_file():
            continue
        for line in candidate.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip("\"'"))


_load_dotenv()


def _int(name: str, default: int) -> int:
    try:
        return max(1, int(os.getenv(name, default)))
    except ValueError:
        return default


OUTPUT_DIR = Path(os.getenv("SEC_OUTPUT_DIR") or Path.home() / "Downloads" / "sec-convert").expanduser()
MAX_FILE_MB = _int("SEC_MAX_FILE_MB", 2048)
MAX_DURATION_S = _int("SEC_MAX_DURATION_MIN", 180) * 60
MAX_PDF_PAGES = _int("SEC_MAX_PDF_PAGES", 1000)
WORKERS = _int("SEC_WORKERS", 2)

_accent = os.getenv("SEC_ACCENT", "#00ff9c")
ACCENT = _accent if re.fullmatch(r"#[0-9a-fA-F]{6}", _accent) else "#00ff9c"


@contextmanager
def workdir():
    """Private (0700) temp directory, always removed afterwards."""
    path = Path(tempfile.mkdtemp(prefix=TEMP_PREFIX))
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


def cleanup_stale(max_age_s: int = 86400) -> None:
    """Remove temp dirs left behind by a crashed session."""
    now = time.time()
    for p in Path(tempfile.gettempdir()).glob(TEMP_PREFIX + "*"):
        try:
            if p.is_dir() and now - p.stat().st_mtime > max_age_s:
                shutil.rmtree(p, ignore_errors=True)
        except OSError:
            pass
