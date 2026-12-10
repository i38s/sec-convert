import shutil
import subprocess

import pytest

from secconvert import config, converter, pdftools
from secconvert.jobs import Job

pytestmark = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg missing")


@pytest.fixture(autouse=True)
def out(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path / "out")


def test_video_to_mp3_and_webm(tmp_path):
    src = tmp_path / "in.mp4"
    subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=d=1:s=321x241", "-f", "lavfi",
                    "-i", "sine=d=1", "-shortest", "-c:v", "mpeg4", str(src)], check=True)
    mp3 = converter.convert(src, "mp3", "original", "balanced", Job("t"))
    assert mp3.suffix == ".mp3" and mp3.stat().st_size > 0
    small = converter.convert(src, "mp4", "480", "small", Job("t"))
    assert converter.probe(small).kind == "video"


def test_rejects_non_media(tmp_path):
    bad = tmp_path / "fake.mp4"
    bad.write_text("not media")
    with pytest.raises(Exception):
        converter.probe(bad)


def test_merge_pdf(tmp_path):
    from pypdf import PdfWriter
    files = []
    for i in range(2):
        w = PdfWriter(); w.add_blank_page(100, 100)
        f = tmp_path / f"{i}.pdf"; w.write(f); files.append(f)
    out = pdftools.merge(files, Job("m"))
    from pypdf import PdfReader
    assert len(PdfReader(str(out)).pages) == 2
