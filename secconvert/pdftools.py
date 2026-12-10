"""PDF operations: PyMuPDF (render/compress/text), pypdf (merge), pdf2docx (Word)."""
from __future__ import annotations

import re
import shutil
import time
from pathlib import Path

from . import config
from .errors import UserError
from .jobs import Job
from .security import sanitize_filename, unique_path, validate_local_file

try:
    import pymupdf as fitz  # type: ignore
except ImportError:  # older PyMuPDF
    try:
        import fitz  # type: ignore
    except ImportError:
        fitz = None

PDF_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".bmp", ".gif", ".tif", ".tiff"}


def _need_fitz():
    if fitz is None:
        raise UserError("PyMuPDF is not installed. Run: pip install -r requirements.txt")


def _open_pdf(path):
    _need_fitz()
    p = validate_local_file(path)
    with open(p, "rb") as f:
        if b"%PDF" not in f.read(1024):
            raise UserError(f"{p.name} is not a valid PDF.")
    try:
        doc = fitz.open(p)
    except Exception:  # noqa: BLE001
        raise UserError(f"{p.name} is corrupt or not a valid PDF.") from None
    if doc.needs_pass:
        doc.close()
        raise UserError(f"{p.name} is password-protected.")
    if doc.page_count > config.MAX_PDF_PAGES:
        doc.close()
        raise UserError(f"PDF has more than {config.MAX_PDF_PAGES} pages.")
    return p, doc


def _stamp() -> str:
    return time.strftime("%Y%m%d-%H%M%S")


def images_to_pdf(paths: list[Path], job: Job) -> Path:
    _need_fitz()
    out_doc = fitz.open()
    try:
        for i, path in enumerate(paths):
            job.check_cancel()
            p = validate_local_file(path)
            if p.suffix.lower() not in PDF_IMAGE_EXTS:
                raise UserError(f"{p.name}: unsupported image type (use PNG, JPG, BMP, GIF or TIFF).")
            try:
                with fitz.open(p) as img:
                    out_doc.insert_pdf(fitz.open("pdf", img.convert_to_pdf()))
            except Exception:  # noqa: BLE001
                raise UserError(f"{p.name} is not a valid image.") from None
            job.progress = (i + 1) / len(paths)
        with config.workdir() as tmp:
            out_doc.save(tmp / "o.pdf", garbage=3, deflate=True)
            dest = unique_path(config.OUTPUT_DIR, f"images-{_stamp()}.pdf")
            shutil.move(str(tmp / "o.pdf"), str(dest))
        return dest
    finally:
        out_doc.close()


def merge(paths: list[Path], job: Job) -> Path:
    from pypdf import PdfReader, PdfWriter

    if len(paths) < 2:
        raise UserError("Select at least 2 PDFs to merge.")
    writer = PdfWriter()
    for i, path in enumerate(paths):
        job.check_cancel()
        p = validate_local_file(path)
        try:
            reader = PdfReader(str(p))
            if reader.is_encrypted:
                raise UserError(f"{p.name} is password-protected.")
            writer.append(reader)
        except UserError:
            raise
        except Exception:  # noqa: BLE001
            raise UserError(f"{p.name} is corrupt or not a valid PDF.") from None
        job.progress = (i + 1) / len(paths)
    with config.workdir() as tmp:
        with open(tmp / "o.pdf", "wb") as f:
            writer.write(f)
        dest = unique_path(config.OUTPUT_DIR, f"merged-{_stamp()}.pdf")
        shutil.move(str(tmp / "o.pdf"), str(dest))
    return dest


def _parse_ranges(spec: str, total: int) -> list[tuple[int, int]]:
    spec = spec.strip()
    if not spec:
        return [(i, i) for i in range(1, total + 1)]
    out = []
    for part in spec.split(","):
        m = re.fullmatch(r"\s*(\d*)\s*(?:(-)\s*(\d*))?\s*", part)
        if not m or not (m.group(1) or m.group(3)):
            raise UserError(f"Invalid page range: '{part.strip()}'.")
        a = int(m.group(1)) if m.group(1) else 1
        b = int(m.group(3)) if m.group(3) else (total if m.group(2) else a)
        if a < 1 or b < a or b > total:
            raise UserError(f"Range {a}-{b} is outside the document (1-{total}).")
        out.append((a, b))
    return out


def split(path, job: Job, ranges: str = "") -> Path:
    p, doc = _open_pdf(path)
    try:
        parts = _parse_ranges(ranges, doc.page_count)
        dest_dir = unique_path(config.OUTPUT_DIR, f"{sanitize_filename(p.stem)}-split")
        with config.workdir() as tmp:
            for i, (a, b) in enumerate(parts):
                job.check_cancel()
                piece = fitz.open()
                piece.insert_pdf(doc, from_page=a - 1, to_page=b - 1)
                piece.save(tmp / f"p{i}.pdf", garbage=3, deflate=True)
                piece.close()
                job.progress = (i + 1) / len(parts)
            dest_dir.mkdir(parents=True, exist_ok=True)
            for i, (a, b) in enumerate(parts):
                label = f"p{a}" if a == b else f"p{a}-{b}"
                shutil.move(str(tmp / f"p{i}.pdf"), str(dest_dir / f"{sanitize_filename(p.stem)}_{label}.pdf"))
        job.message = f"{len(parts)} file(s) in {dest_dir.name}"
        return dest_dir
    finally:
        doc.close()


def compress(path, job: Job) -> Path:
    p, doc = _open_pdf(path)
    try:
        job.message = "Compressing…"
        try:
            doc.rewrite_images(dpi_threshold=150, dpi_target=110, quality=60)
        except Exception:  # noqa: BLE001 - older PyMuPDF: structural optimisation only
            pass
        job.progress = 0.5
        with config.workdir() as tmp:
            out = tmp / "o.pdf"
            doc.save(out, garbage=4, deflate=True, clean=True)
            before, after = p.stat().st_size, out.stat().st_size
            if after >= before:
                shutil.copy(p, out)
                after = before
            dest = unique_path(config.OUTPUT_DIR, f"{sanitize_filename(p.stem)}-compressed.pdf")
            shutil.move(str(out), str(dest))
        saved = 100 - after * 100 // max(before, 1)
        job.message = f"{before // 1024} KB → {after // 1024} KB (-{saved}%)" if saved else "Already optimized"
        return dest
    finally:
        doc.close()


def to_txt(path, job: Job) -> Path:
    p, doc = _open_pdf(path)
    try:
        pages = []
        for i, page in enumerate(doc):
            job.check_cancel()
            pages.append(page.get_text())
            job.progress = (i + 1) / doc.page_count
        text = "\f".join(pages)
        if not text.strip():
            raise UserError("No text found (scanned PDF?). OCR is not included.")
        dest = unique_path(config.OUTPUT_DIR, f"{sanitize_filename(p.stem)}.txt")
        dest.write_text(text, encoding="utf-8")
        return dest
    finally:
        doc.close()


def to_images(path, job: Job, fmt: str = "png") -> Path:
    fmt = fmt.lower().strip(". ") or "png"
    if fmt == "jpeg":
        fmt = "jpg"
    if fmt not in ("png", "jpg"):
        raise UserError("Image format must be png or jpg.")
    p, doc = _open_pdf(path)
    try:
        dest_dir = unique_path(config.OUTPUT_DIR, f"{sanitize_filename(p.stem)}-images")
        with config.workdir() as tmp:
            for i, page in enumerate(doc):
                job.check_cancel()
                page.get_pixmap(dpi=150).save(tmp / f"{i + 1:03d}.{fmt}")
                job.progress = (i + 1) / doc.page_count
            dest_dir.mkdir(parents=True, exist_ok=True)
            for f in sorted(tmp.iterdir()):
                shutil.move(str(f), str(dest_dir / f"{sanitize_filename(p.stem)}_{f.name}"))
        job.message = f"{doc.page_count} image(s) in {dest_dir.name}"
        return dest_dir
    finally:
        doc.close()


def to_docx(path, job: Job) -> Path:
    try:
        from pdf2docx import Converter
    except ImportError:
        raise UserError("pdf2docx is not installed. Run: pip install -r requirements.txt") from None
    p, doc = _open_pdf(path)
    doc.close()
    job.message = "Converting to Word…"
    with config.workdir() as tmp:
        cv = Converter(str(p))
        try:
            cv.convert(str(tmp / "o.docx"))
        except Exception:  # noqa: BLE001
            raise UserError("Could not convert this PDF to Word (complex or scanned layout).") from None
        finally:
            cv.close()
        dest = unique_path(config.OUTPUT_DIR, f"{sanitize_filename(p.stem)}.docx")
        shutil.move(str(tmp / "o.docx"), str(dest))
    return dest
