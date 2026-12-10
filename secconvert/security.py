"""Input validation: SSRF guard, filename sanitizing, local file checks."""
from __future__ import annotations

import ipaddress
import re
import socket
import unicodedata
from pathlib import Path
from urllib.parse import urlsplit

from . import config
from .errors import UserError

ALLOWED_PORTS = {None, 80, 443, 8080, 8443}
_WIN_RESERVED = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10))}


def ensure_public_host(host: str, port: int | None) -> None:
    try:
        infos = socket.getaddrinfo(host, port or 443, proto=socket.IPPROTO_TCP)
    except (socket.gaierror, UnicodeError):
        raise UserError("Could not resolve that address.") from None
    for info in infos:
        ip = ipaddress.ip_address(info[4][0].split("%")[0])
        if ip.version == 6 and ip.ipv4_mapped:
            ip = ip.ipv4_mapped
        if not ip.is_global:
            raise UserError("That address points to a private or local network and was blocked.")


def validate_url(raw: str) -> str:
    """Return the URL if it is a safe public http(s) link, else raise UserError."""
    raw = (raw or "").strip()
    if not raw or len(raw) > 2048:
        raise UserError("Paste a valid link (http:// or https://).")
    try:
        parts = urlsplit(raw)
        port = parts.port
    except ValueError:
        raise UserError("That link is not valid.") from None
    if parts.scheme not in ("http", "https"):
        raise UserError("Only http:// and https:// links are supported.")
    if not parts.hostname:
        raise UserError("That link is not valid.")
    if parts.username or parts.password:
        raise UserError("Links with embedded credentials are not allowed.")
    if port not in ALLOWED_PORTS:
        raise UserError("That port is not allowed.")
    ensure_public_host(parts.hostname, port)
    return raw


def sanitize_filename(name: str, default: str = "file") -> str:
    name = unicodedata.normalize("NFKC", name)
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name)
    name = re.sub(r"\s+", " ", name).strip(" .")
    stem, dot, ext = name.rpartition(".")
    if not dot:
        stem, ext = name, ""
    if stem.lower() in _WIN_RESERVED:
        stem = "_" + stem
    stem = stem[:120].strip(" .") or default
    return f"{stem}.{ext[:10]}" if ext else stem


def unique_path(directory: Path, name: str) -> Path:
    """Safe, non-existing path inside `directory` (never escapes it)."""
    directory.mkdir(parents=True, exist_ok=True)
    name = sanitize_filename(name)
    base = Path(name)
    candidate = directory / name
    n = 1
    while candidate.exists():
        candidate = directory / f"{base.stem} ({n}){base.suffix}"
        n += 1
    if candidate.resolve().parent != directory.resolve():
        raise UserError("Invalid output name.")
    return candidate


def validate_local_file(path) -> Path:
    p = Path(str(path).strip().strip("\"'")).expanduser()
    try:
        p = p.resolve(strict=True)
    except (OSError, RuntimeError):
        raise UserError("File not found.") from None
    if not p.is_file():
        raise UserError("That is not a file.")
    if p.stat().st_size > config.MAX_FILE_MB * 1024 * 1024:
        raise UserError(f"File is larger than the {config.MAX_FILE_MB} MB limit.")
    if p.stat().st_size == 0:
        raise UserError("File is empty.")
    return p
