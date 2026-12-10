# SEC Convert

Terminal-based converter inspired by Snaffle. One keyboard-driven TUI to **grab media from URLs**, **convert video/audio/images** and **work with PDFs** — all processing runs locally on your machine.

```
 ███ ███ ███   ███ ███ █  █ █  █ ███ ███ ███ ███
 Grab · Convert · PDF · Queue
```

## Features

| Tab | What it does |
|---|---|
| **Grab** (F1) | Paste a link (YouTube, TikTok, Instagram, Facebook, X, Vimeo, Reddit, SoundCloud and ~1000 more via yt-dlp, plus direct file links). Save as MP4 / MP3 / WAV, quality Best/1080p/720p/480p. Several links download in parallel. |
| **Convert** (F2) | Browse your disk, pick a file (or several with `space`) and convert. Video → MP4, MKV, WEBM, AVI, MOV; video/audio → MP3, WAV; images → PNG, JPG, WEBP. Choose resolution and quality (incl. "Small file" = compression). |
| **PDF** (F3) | Images → PDF, merge, split (page ranges), compress, PDF → TXT, PDF → images (PNG/JPG), PDF → Word (DOCX). |
| **Queue** (F4) | Live progress for every job, cancel (`x`), clear finished (`d`). |

Dragging a file into the terminal window while on **Grab** pastes its path and opens the converter.

## Install

Requirements: **Python 3.10+** and **FFmpeg** (with `ffprobe`) on your `PATH`.

```bash
# Windows:  winget install Gyan.FFmpeg      macOS: brew install ffmpeg      Debian/Ubuntu: sudo apt install ffmpeg
git clone https://github.com/i38s/sec-convert.git
cd sec-convert
python -m venv .venv && . .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python -m secconvert                              # or: pip install . && sec-convert
```

Use a modern terminal (Windows Terminal recommended) for colors and mouse support.

## Keys

`F1–F4` switch tab · `↑↓` move · `⏎` open / convert · `space` select · `c` convert/create selection · `esc` back · `x` cancel job · `d` clear finished · `Ctrl+O` open output folder · `Ctrl+Q` quit

## Configuration

Copy `.env.example` to `.env`. Output goes to `~/Downloads/sec-convert` by default. Limits: file size, video duration, PDF pages, parallel workers, accent color (`SEC_ACCENT`, e.g. `#ff8c1a` for Snaffle-style orange).

## Architecture

```
secconvert/
├── app.py         Textual UI: panes, modals, queue table
├── jobs.py        Thread-pool job manager (progress, cancel, error mapping)
├── downloader.py  yt-dlp wrapper (URL → MP4/MP3/WAV)
├── converter.py   FFmpeg/ffprobe wrapper (video, audio, images)
├── pdftools.py    PyMuPDF / pypdf / pdf2docx operations
├── security.py    SSRF guard, filename sanitizing, local file validation
├── config.py      Env config, private temp dirs, stale cleanup
└── errors.py
```

Every job works inside a private temp directory (mode 0700) and only moves the finished file into the output folder; the temp directory is always deleted, and leftovers from crashed sessions are purged at startup.

## Security

- URLs: only `http(s)`, no embedded credentials, restricted ports, DNS resolved and **private/loopback/link-local/metadata addresses blocked** (SSRF guard).
- Files are verified by content (`ffprobe` / PDF header), not just extension; size limits enforced.
- Output names are sanitized (no path traversal, Windows-reserved names handled) and never overwrite existing files.
- External tools run with argument lists (no shell). Nothing you convert is ever executed.
- Errors shown in the UI never contain internal paths; details go to `~/.sec-convert/sec-convert.log`.
- Known limitation: redirects followed *inside* yt-dlp are not re-validated, and DNS-rebinding is not fully prevented. This is a local, single-user tool; run it in a container if you expose it to untrusted input.

## Legal

SEC Convert does **not** bypass login, paywalls, DRM or private content, and returns a clear error for them. Respect each site's terms of service and copyright: only download content you own, that is freely licensed, or that you have permission to save. You are responsible for how you use this tool.

## Tests

```bash
pip install pytest && pytest
```

## Screenshots

Add your own captures to `docs/` and reference them here:

`![Grab](docs/grab.png)`  `![Convert](docs/convert.png)`

## Limitations

- PDF → DOCX quality depends on layout complexity; scanned PDFs need OCR (not included).
- Images → PDF accepts PNG, JPG, BMP, GIF and TIFF.
- YouTube changes often: if downloads fail, run `pip install -U yt-dlp`.

## License

MIT
