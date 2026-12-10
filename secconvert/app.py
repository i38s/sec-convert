"""SEC Convert - Textual TUI (Grab / Convert / PDF / Queue)."""
from __future__ import annotations

import logging
import os
import subprocess
import sys
from pathlib import Path

from rich.text import Text
from textual import work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.message import Message
from textual.screen import ModalScreen
from textual.widgets import (Button, ContentSwitcher, DataTable, DirectoryTree, Footer, Input, Label,
                             OptionList, RadioButton, RadioSet, Rule, Static)
from textual.widgets.option_list import Option

from . import __version__, config, converter, downloader, pdftools
from .errors import UserError
from .jobs import Job, JobManager

ACCENT = config.ACCENT

# ───────────────────────────── logo ─────────────────────────────
_FONT = {
    "S": ["█████", "█    ", "█████", "    █", "█████"],
    "E": ["█████", "█    ", "████ ", "█    ", "█████"],
    "C": ["█████", "█    ", "█    ", "█    ", "█████"],
    "O": ["█████", "█   █", "█   █", "█   █", "█████"],
    "N": ["█   █", "██  █", "█ █ █", "█  ██", "█   █"],
    "V": ["█   █", "█   █", "█   █", " █ █ ", "  █  "],
    "R": ["████ ", "█   █", "████ ", "█  █ ", "█   █"],
    "T": ["█████", "  █  ", "  █  ", "  █  ", "  █  "],
    " ": ["   "] * 5,
}


def _logo() -> Text:
    rows = [""] * 5
    for ch in "SEC CONVERT":
        for i, part in enumerate(_FONT[ch]):
            rows[i] += part + " "
    width = len(rows[0])
    a = tuple(int(ACCENT[i:i + 2], 16) for i in (1, 3, 5))
    b = (235, 255, 245)
    t = Text(no_wrap=True)
    for n, row in enumerate(rows):
        for x, c in enumerate(row):
            k = x / width
            rgb = tuple(int(b[j] + (a[j] - b[j]) * k) for j in range(3))
            t.append(c, style=f"rgb({rgb[0]},{rgb[1]},{rgb[2]})")
        if n < 4:
            t.append("\n")
    return t


def _bar(p: float | None, width: int = 14) -> str:
    if p is None:
        return "·" * width
    n = int(max(0.0, min(p, 1.0)) * width)
    return "█" * n + "░" * (width - n) + f" {int(p * 100):3d}%"


def _tip(label: str, text: str) -> Text:
    return Text.assemble((f"{label:<6}", f"bold {ACCENT}"), (text, "#8a8a8a"))


# ───────────────────────────── widgets ─────────────────────────────
class PickerTree(DirectoryTree):
    """File browser with multi-select (space)."""

    BINDINGS = [Binding("space", "toggle_pick", "Select")]

    class Changed(Message):
        pass

    def __init__(self, path: Path, exts: set[str] | None = None, **kw):
        super().__init__(path, **kw)
        self.exts = exts
        self.picked: list[Path] = []

    def filter_paths(self, paths):
        keep = []
        for p in paths:
            if p.name.startswith("."):
                continue
            try:
                if p.is_dir() or self.exts is None or p.suffix.lower() in self.exts:
                    keep.append(p)
            except OSError:
                continue
        return keep

    def render_label(self, node, base_style, style):
        label = super().render_label(node, base_style, style)
        data = node.data
        if data is not None and data.path in self.picked:
            return Text.assemble(("✔ ", f"bold {ACCENT}"), label)
        return label

    def action_toggle_pick(self) -> None:
        node = self.cursor_node
        if node is None or node.data is None or node.data.path.is_dir():
            return
        path = node.data.path
        if path in self.picked:
            self.picked.remove(path)
        else:
            self.picked.append(path)
        node.refresh()
        self.post_message(self.Changed())

    def reset(self, exts: set[str] | None) -> None:
        self.exts = exts
        self.picked = []
        self.reload()
        self.post_message(self.Changed())


class NavItem(Static):
    def __init__(self, pane_id: str, icon: str, label: str):
        super().__init__(f"{icon} {label}", classes="nav")
        self.pane_id = pane_id

    def on_click(self) -> None:
        self.app.show_pane(self.pane_id)  # type: ignore[attr-defined]


class AskScreen(ModalScreen):
    BINDINGS = [Binding("escape", "cancel", "Cancel")]

    def __init__(self, prompt: str, default: str = ""):
        super().__init__()
        self.prompt, self.default = prompt, default

    def compose(self) -> ComposeResult:
        with Vertical(id="dialog"):
            yield Label(self.prompt)
            yield Input(value=self.default, id="answer")
            yield Static("⏎ confirm · esc cancel", classes="dim")

    def on_input_submitted(self, ev: Input.Submitted) -> None:
        self.dismiss(ev.value)

    def action_cancel(self) -> None:
        self.dismiss(None)


class ConvertModal(ModalScreen):
    BINDINGS = [Binding("escape", "cancel", "Cancel")]

    def __init__(self, names: list[str], info: converter.MediaInfo):
        super().__init__()
        self.names, self.info = names, info

    def compose(self) -> ComposeResult:
        what = self.names[0] if len(self.names) == 1 else f"{len(self.names)} files"
        with Vertical(id="dialog"):
            yield Label(Text.assemble(("Convert  ", f"bold {ACCENT}"), what))
            yield Static("Format", classes="dim")
            yield RadioSet(*[RadioButton(f.upper(), value=(i == 0)) for i, f in enumerate(self.info.formats)], id="fmt")
            if self.info.kind != "audio":
                yield Static("Resolution", classes="dim")
                yield RadioSet(*[RadioButton(n, value=(i == 0)) for i, n in enumerate(["Original", "1080p", "720p", "480p"])], id="res")
            yield Static("Quality", classes="dim")
            yield RadioSet(*[RadioButton(n, value=(i == 0)) for i, n in enumerate(["Balanced", "High", "Small file"])], id="qual")
            with Horizontal(classes="buttons"):
                yield Button("Convert", id="go", variant="success")
                yield Button("Cancel", id="no")

    def on_button_pressed(self, ev: Button.Pressed) -> None:
        if ev.button.id != "go":
            self.dismiss(None)
            return
        idx = lambda i: max(self.query_one(i, RadioSet).pressed_index, 0)  # noqa: E731
        res = converter.RESOLUTIONS[idx("#res")] if self.info.kind != "audio" else "original"
        self.dismiss({"fmt": self.info.formats[idx("#fmt")], "res": res, "quality": ["balanced", "high", "small"][idx("#qual")]})

    def action_cancel(self) -> None:
        self.dismiss(None)


# ───────────────────────────── panes ─────────────────────────────
class GrabPane(Vertical):
    def compose(self) -> ComposeResult:
        yield Static("Paste a video link — YouTube, TikTok, Facebook, Instagram, X… (or drop a file to convert it)", classes="dim")
        with Horizontal(classes="row"):
            yield Static("❯ ", classes="prompt")
            yield Input(placeholder="https://…", id="url")
        with Horizontal(classes="row"):
            yield Static("Save as  ", classes="lbl")
            yield RadioSet(*[RadioButton(v, value=(i == 0)) for i, v in enumerate(downloader.KINDS.values())], id="kind")
        with Horizontal(classes="row"):
            yield Static("Quality  ", classes="lbl")
            yield RadioSet(*[RadioButton(q, value=(i == 0)) for i, q in enumerate(["Best", "1080p", "720p", "480p"])], id="quality")
        yield Rule()
        yield Static("Nothing grabbed yet this session.", id="recent")
        yield Static(_tip("Tip", "Paste a link and press Enter. Several links download side by side."))
        yield Static(_tip("Tip", "Drag a video file into this window to convert it instead."))
        yield Static(_tip("Tip", "Only grab content you own or have permission to download."))
        yield Static(_tip("Saved", str(config.OUTPUT_DIR)))

    def on_mount(self) -> None:
        self.border_title = "Grab"

    def focus_default(self) -> None:
        self.query_one("#url", Input).focus()

    def on_input_submitted(self, ev: Input.Submitted) -> None:
        value = ev.value.strip().strip("\"'")
        if not value:
            return
        if not value.lower().startswith(("http://", "https://")):
            try:
                if Path(value).expanduser().is_file():
                    ev.input.value = ""
                    self.app.open_convert([Path(value).expanduser()])  # type: ignore[attr-defined]
                    return
            except OSError:
                pass
        kind = list(downloader.KINDS)[max(self.query_one("#kind", RadioSet).pressed_index, 0)]
        quality = downloader.QUALITIES[max(self.query_one("#quality", RadioSet).pressed_index, 0)]
        self.app.submit_url(value, kind, quality)  # type: ignore[attr-defined]
        ev.input.value = ""

    def set_recent(self, text: str) -> None:
        self.query_one("#recent", Static).update(text)


class ConvertPane(Vertical):
    BINDINGS = [Binding("c", "convert_selected", "Convert selected")]

    def compose(self) -> ComposeResult:
        yield Static("↑↓ move · ⏎ convert file · space select several · c convert selection", classes="dim")
        yield PickerTree(Path.home(), exts=converter.MEDIA_EXTS | {""}, id="ctree")
        yield Static("", id="csel", classes="dim")

    def on_mount(self) -> None:
        self.border_title = "Convert"

    def focus_default(self) -> None:
        self.query_one("#ctree").focus()

    def on_directory_tree_file_selected(self, ev: DirectoryTree.FileSelected) -> None:
        ev.stop()
        self.app.open_convert([ev.path])  # type: ignore[attr-defined]

    def on_picker_tree_changed(self, ev: PickerTree.Changed) -> None:
        n = len(self.query_one("#ctree", PickerTree).picked)
        self.query_one("#csel", Static).update(f"{n} selected" if n else "")

    def action_convert_selected(self) -> None:
        picked = list(self.query_one("#ctree", PickerTree).picked)
        if picked:
            self.app.open_convert(picked)  # type: ignore[attr-defined]


PDF_OPS = {
    "img2pdf": ("Images → PDF", pdftools.PDF_IMAGE_EXTS, True),
    "merge": ("Merge PDFs", {".pdf"}, True),
    "split": ("Split PDF pages", {".pdf"}, False),
    "compress": ("Compress PDF", {".pdf"}, False),
    "pdf2txt": ("PDF → TXT", {".pdf"}, False),
    "pdf2img": ("PDF → Images (PNG/JPG)", {".pdf"}, False),
    "pdf2docx": ("PDF → Word (DOCX)", {".pdf"}, False),
}


class PdfPane(Vertical):
    BINDINGS = [Binding("escape", "back", "Back"), Binding("c", "create", "Create")]

    def __init__(self, **kw):
        super().__init__(**kw)
        self.op: str | None = None

    def compose(self) -> ComposeResult:
        yield OptionList(*[Option(v[0], id=k) for k, v in PDF_OPS.items()], id="ops")
        with Vertical(id="picker"):
            yield Static("", id="ptitle", classes="dim")
            yield PickerTree(Path.home(), exts={".pdf"}, id="ptree")
            yield Static("", id="psel", classes="dim")

    def on_mount(self) -> None:
        self.border_title = "PDF"
        self.query_one("#picker").display = False

    def focus_default(self) -> None:
        (self.query_one("#ptree") if self.op else self.query_one("#ops")).focus()

    def on_option_list_option_selected(self, ev: OptionList.OptionSelected) -> None:
        ev.stop()
        self.op = ev.option.id
        label, exts, grouped = PDF_OPS[self.op]
        self.border_title = f"PDF · {label}"
        hint = "space select · c create" if grouped else "⏎ run on file · space select several · c run on selection"
        self.query_one("#ptitle", Static).update(f"↑↓ move · {hint} · esc back")
        self.query_one("#ops").display = False
        self.query_one("#picker").display = True
        tree = self.query_one("#ptree", PickerTree)
        tree.reset(exts)
        tree.focus()

    def action_back(self) -> None:
        if self.op is None:
            return
        self.op = None
        self.border_title = "PDF"
        self.query_one("#picker").display = False
        self.query_one("#ops").display = True
        self.query_one("#ops").focus()

    def on_picker_tree_changed(self, ev: PickerTree.Changed) -> None:
        n = len(self.query_one("#ptree", PickerTree).picked)
        self.query_one("#psel", Static).update(f"{n} selected")

    def on_directory_tree_file_selected(self, ev: DirectoryTree.FileSelected) -> None:
        ev.stop()
        if self.op is None:
            return
        if PDF_OPS[self.op][2]:  # grouped ops: Enter toggles
            self.query_one("#ptree", PickerTree).action_toggle_pick()
        else:
            self._run([ev.path])

    def action_create(self) -> None:
        if self.op is None:
            return
        picked = list(self.query_one("#ptree", PickerTree).picked)
        if not picked:
            self.app.notify("Select at least one file first (space).", severity="warning")
            return
        self._run(picked)

    def _run(self, paths: list[Path]) -> None:
        op = self.op
        app = self.app
        if op == "split":
            app.push_screen(AskScreen("Pages (e.g. 1-3,5,8-). Leave empty for one file per page:"),
                            lambda v: v is not None and app.submit_pdf(op, paths, {"ranges": v}))  # type: ignore[attr-defined]
        elif op == "pdf2img":
            app.push_screen(AskScreen("Image format (png or jpg):", "png"),
                            lambda v: v is not None and app.submit_pdf(op, paths, {"fmt": v}))  # type: ignore[attr-defined]
        else:
            app.submit_pdf(op, paths, {})  # type: ignore[attr-defined]


class QueuePane(Vertical):
    BINDINGS = [Binding("x", "cancel_job", "Cancel job"), Binding("d", "clear", "Clear finished")]
    COLS = [("st", "Status", 12), ("nm", "Name", 40), ("pr", "Progress", 20), ("in", "Info", 40)]

    def __init__(self, **kw):
        super().__init__(**kw)
        self._seen: dict[str, tuple] = {}

    def compose(self) -> ComposeResult:
        yield DataTable(cursor_type="row", zebra_stripes=False, id="qtable")
        yield Static("x cancel · d clear finished · ctrl+o open output folder", classes="dim")

    def on_mount(self) -> None:
        self.border_title = "Queue"
        t = self.query_one(DataTable)
        for key, label, width in self.COLS:
            t.add_column(label, key=key, width=width)

    def focus_default(self) -> None:
        self.query_one(DataTable).focus()

    @staticmethod
    def _status(j: Job) -> Text:
        return {
            "queued": Text("… Queued", style="#777777"),
            "running": Text("● Running", style="yellow"),
            "done": Text("✔ Done", style=f"bold {ACCENT}"),
            "failed": Text("✖ Failed", style="bold red"),
            "cancelled": Text("■ Cancelled", style="#777777"),
        }[j.status]

    def refresh_rows(self, jobs: list[Job]) -> None:
        t = self.query_one(DataTable)
        for j in jobs:
            vals = (self._status(j), j.title, _bar(j.progress if j.status != "queued" else None), j.message)
            sig = (j.status, j.title, int((j.progress or 0) * 100), j.message)
            if j.id not in self._seen:
                t.add_row(*vals, key=j.id)
            elif self._seen[j.id] != sig:
                for (key, _, _), v in zip(self.COLS, vals):
                    t.update_cell(j.id, key, v)
            self._seen[j.id] = sig

    def _current_id(self) -> str | None:
        t = self.query_one(DataTable)
        if t.row_count == 0:
            return None
        return t.coordinate_to_cell_key(t.cursor_coordinate).row_key.value

    def action_cancel_job(self) -> None:
        jid = self._current_id()
        if jid:
            self.app.jobs.cancel(jid)  # type: ignore[attr-defined]

    def action_clear(self) -> None:
        t = self.query_one(DataTable)
        for jid in self.app.jobs.clear_finished():  # type: ignore[attr-defined]
            if jid in self._seen:
                t.remove_row(jid)
                del self._seen[jid]


# ───────────────────────────── app ─────────────────────────────
CSS = f"""
$sec: {ACCENT};
Screen {{ background: #0a0a0a; color: #d0d0d0; }}
#logo {{ height: 7; padding-top: 1; content-align: center middle; text-align: center; }}
Rule {{ color: #3a3a3a; margin: 0 1; }}
#body {{ height: 1fr; }}
#nav {{ width: 18; padding: 1 2; }}
.nav {{ height: 1; color: #777777; }}
.nav:hover {{ color: #d0d0d0; }}
.nav.active {{ color: $sec; text-style: bold; }}
#panes {{ height: 1fr; margin-right: 1; }}
GrabPane, ConvertPane, PdfPane, QueuePane {{ border: round $sec; border-title-color: $sec; padding: 0 1; height: 1fr; }}
.dim {{ color: #777777; }}
.row {{ height: auto; margin-top: 1; }}
.prompt {{ width: 2; color: $sec; text-style: bold; }}
.lbl {{ width: 10; color: #aaaaaa; }}
Input {{ height: 1; border: none; padding: 0; background: #0a0a0a; }}
Input:focus {{ border: none; }}
RadioSet {{ layout: horizontal; border: none; background: transparent; height: auto; width: auto; padding: 0; }}
RadioButton {{ background: transparent; border: none; padding: 0 2 0 0; width: auto; }}
DirectoryTree {{ background: #0a0a0a; height: 1fr; scrollbar-size: 1 1; }}
DirectoryTree > .tree--cursor {{ background: $sec 25%; color: #ffffff; }}
OptionList {{ background: #0a0a0a; border: none; height: 1fr; }}
DataTable {{ background: #0a0a0a; height: 1fr; }}
DataTable > .datatable--cursor {{ background: $sec 25%; }}
#picker {{ height: 1fr; }}
ModalScreen {{ align: center middle; background: #000000 70%; }}
#dialog {{ width: 64; height: auto; border: round $sec; background: #0f0f0f; padding: 1 2; }}
#dialog RadioSet {{ margin-bottom: 1; }}
#dialog Input {{ margin: 1 0; }}
.buttons {{ height: auto; }}
.buttons Button {{ margin-right: 2; }}
Footer {{ background: #0a0a0a; }}
"""


class SecConvertApp(App):
    CSS = CSS
    TITLE = "SEC Convert"
    BINDINGS = [
        Binding("f1", "pane('grab')", "Grab"),
        Binding("f2", "pane('convert')", "Convert"),
        Binding("f3", "pane('pdf')", "PDF"),
        Binding("f4", "pane('queue')", "Queue"),
        Binding("ctrl+o", "open_output", "Open folder"),
        Binding("ctrl+q", "quit", "Quit"),
    ]

    def __init__(self):
        super().__init__()
        self.jobs = JobManager(config.WORKERS)
        self._notified: set[str] = set()

    def compose(self) -> ComposeResult:
        yield Static(_logo(), id="logo")
        yield Rule()
        with Horizontal(id="body"):
            with Vertical(id="nav"):
                yield NavItem("grab", "↓", "Grab")
                yield NavItem("convert", "⇄", "Convert")
                yield NavItem("pdf", "▤", "PDF")
                yield Static("")
                yield NavItem("queue", "≡", "Queue")
            with ContentSwitcher(initial="grab", id="panes"):
                yield GrabPane(id="grab")
                yield ConvertPane(id="convert")
                yield PdfPane(id="pdf")
                yield QueuePane(id="queue")
        yield Footer()

    def on_mount(self) -> None:
        self.sub_title = f"v{__version__}"
        self.show_pane("grab")
        self.set_interval(0.4, self._tick)

    # navigation
    def action_pane(self, pane_id: str) -> None:
        self.show_pane(pane_id)

    def show_pane(self, pane_id: str) -> None:
        self.query_one("#panes", ContentSwitcher).current = pane_id
        for item in self.query(NavItem):
            item.set_class(item.pane_id == pane_id, "active")
        self.query_one(f"#{pane_id}").focus_default()  # type: ignore[attr-defined]

    def action_open_output(self) -> None:
        try:
            config.OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
            if sys.platform.startswith("win"):
                os.startfile(config.OUTPUT_DIR)  # type: ignore[attr-defined]
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(config.OUTPUT_DIR)])
            else:
                subprocess.Popen(["xdg-open", str(config.OUTPUT_DIR)])
        except OSError:
            self.notify("Could not open the folder.", severity="error")

    # job submission
    def submit_url(self, url: str, kind: str, quality: str) -> None:
        self.jobs.submit(url[:60], lambda j: downloader.grab(url, kind, quality, j))
        self.notify("Added to queue (F4).")

    @work(thread=True)
    def open_convert(self, paths: list[Path]) -> None:
        try:
            info = converter.probe(paths[0])
        except UserError as e:
            self.call_from_thread(self.notify, str(e), severity="error")
            return
        self.call_from_thread(self._show_convert, paths, info)

    def _show_convert(self, paths: list[Path], info: converter.MediaInfo) -> None:
        def done(r):
            if r:
                for p in paths:
                    self.jobs.submit(f"{p.name} → {r['fmt'].upper()}",
                                     lambda j, p=p, r=r: converter.convert(p, r["fmt"], r["res"], r["quality"], j))
                self.notify(f"{len(paths)} conversion(s) queued (F4).")

        self.push_screen(ConvertModal([p.name for p in paths], info), done)

    def submit_pdf(self, op: str, paths: list[Path], opts: dict) -> None:
        label = PDF_OPS[op][0]
        if op == "img2pdf":
            self.jobs.submit(f"{label} ({len(paths)} images)", lambda j: pdftools.images_to_pdf(paths, j))
        elif op == "merge":
            if len(paths) < 2:
                self.notify("Select at least 2 PDFs (space).", severity="warning")
                return
            self.jobs.submit(f"{label} ({len(paths)} files)", lambda j: pdftools.merge(paths, j))
        else:
            fn = {"split": pdftools.split, "compress": pdftools.compress, "pdf2txt": pdftools.to_txt,
                  "pdf2img": pdftools.to_images, "pdf2docx": pdftools.to_docx}[op]
            for p in paths:
                self.jobs.submit(f"{label}: {p.name}", lambda j, p=p: fn(p, j, **opts))
        self.notify("Added to queue (F4).")

    # periodic UI refresh
    def _tick(self) -> None:
        self.query_one(QueuePane).refresh_rows(self.jobs.jobs)
        for j in self.jobs.jobs:
            if j.finished and j.id not in self._notified:
                self._notified.add(j.id)
                if j.status == "done":
                    self.notify(f"Saved: {j.output.name if j.output else j.title}")
                    self.query_one(GrabPane).set_recent(Text.assemble(("Last   ", f"bold {ACCENT}"), j.title))
                elif j.status == "failed":
                    self.notify(j.message, title="Failed", severity="error", timeout=8)

    def on_unmount(self) -> None:
        self.jobs.shutdown()


def main() -> None:
    config.HOME_DIR.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(filename=config.HOME_DIR / "sec-convert.log", level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    config.OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    config.cleanup_stale()
    SecConvertApp().run()


if __name__ == "__main__":
    main()
