"""Desktop window for PDF conversion on Windows and macOS."""
from __future__ import annotations

import json
import time
import tkinter.font as tkfont
from pathlib import Path
from queue import Queue
from threading import Event, Thread
from tkinter import filedialog, messagebox

import customtkinter as ctk
import pypdfium2 as pdfium

from pdf2tex.platforms import current_platform
from pdf2tex.project import ConversionCancelled
from pdf2tex.settings import DPI_CHOICES, load, save

try:
    from tkinterdnd2 import DND_FILES, TkinterDnD
except Exception:  # Drag and drop is optional when tkdnd is unavailable.
    DND_FILES = None
    TkinterDnD = None

WINDOW_WIDTH = 640
WINDOW_HEIGHT = 380
STATE_HEIGHTS = {"idle": 380, "ready": 380, "ready_advanced": 448, "running": 330, "done": 360}
ASSETS_DIR = Path(__file__).with_name("assets")

COLORS = {
    "window": ("#F3F4F6", "#1C1C1E"),
    "card": ("#FFFFFF", "#2A2A2D"),
    "subtle": ("#F3F4F6", "#323236"),
    "border": ("#E2E5E9", "#3C3C40"),
    "text": ("#1C1C1E", "#F2F2F7"),
    "muted": ("#6B7280", "#9CA3AF"),
    "primary": ("#1F2937", "#F2F2F7"),
    "primary_hover": ("#374151", "#D1D5DB"),
    "primary_text": ("#FFFFFF", "#1C1C1E"),
    "accent": ("#1F4E79", "#6EA8DC"),
    "accent_soft": ("#E3EEF7", "#1E3448"),
    "success": ("#15803D", "#4ADE80"),
    "success_soft": ("#DCFCE7", "#14351F"),
    "danger": ("#B91C1C", "#F87171"),
    "danger_soft": ("#FEE2E2", "#3B1A1A"),
    "track": ("#E5E7EB", "#3A3A3E"),
}

OCR_LABELS = {"auto": "自动识别", "always": "始终识别", "never": "仅原生文字"}
OCR_VALUES = {label: key for key, label in OCR_LABELS.items()}

if TkinterDnD is not None:
    class _DnDWindow(ctk.CTk, TkinterDnD.DnDWrapper):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.TkdndVersion = TkinterDnD._require(self)
else:
    _DnDWindow = None


def create_root():
    """Create the main window, with drag and drop when tkdnd can be loaded."""
    current_platform().prepare_process()
    if _DnDWindow is not None:
        try:
            return _DnDWindow(), True
        except Exception:
            pass
    return ctk.CTk(), False


def format_size(size: int) -> str:
    if size >= 1024 * 1024:
        return f"{size / (1024 * 1024):.1f} MB"
    return f"{max(1, round(size / 1024))} KB"


def format_duration(seconds: float) -> str:
    seconds = max(0, int(seconds))
    return f"{seconds // 60:02d}:{seconds % 60:02d}"


def shorten(text: str, limit: int = 62) -> str:
    return text if len(text) <= limit else "…" + text[-(limit - 1):]


def summarize(output: Path) -> dict:
    try:
        report = json.loads((output / "report.json").read_text(encoding="utf-8"))
        return {
            "pages": len(report),
            "ocr_lines": sum(int(item.get("ocr_lines", 0)) for item in report),
            "preserved_lines": sum(int(item.get("preserved_lines", 0)) for item in report),
        }
    except (OSError, ValueError, TypeError):
        return {"pages": 0, "ocr_lines": 0, "preserved_lines": 0}


def friendly_error(error: Exception) -> str:
    message = str(error).strip()
    lowered = message.lower()
    if "password" in lowered or "encrypt" in lowered:
        return "这个 PDF 受密码保护，请先解除密码后再转换。"
    if isinstance(error, ValueError) and message:
        return message
    return f"转换失败：{message or type(error).__name__}"


class ConverterWindow:
    def __init__(self, root, dnd_available: bool = False):
        self.root = root
        self.dnd_available = dnd_available
        self.platform = current_platform()
        self.settings = load()
        self.ocr = self.settings["ocr"]
        self.dpi = self.settings["dpi"]
        self.source: Path | None = None
        self.output_parent: Path | None = None
        self.output: Path | None = None
        self.page_count = 0
        self.events: Queue = Queue()
        self.cancel_event = Event()
        self.running = False
        self.closing = False
        self.state = "idle"
        self.completed = 0
        self.total = 0
        self.started_at = 0.0
        self.page_chips: list = []
        self.advanced_open = False
        self.ui_family = self._pick_font(self.platform.preferred_fonts, "TkDefaultFont")
        self.mono_family = self._pick_font(self.platform.mono_fonts, "TkFixedFont")

        root.title("PDF 转 TeX")
        root.configure(fg_color=COLORS["window"])
        root.resizable(False, False)
        self._current_height = WINDOW_HEIGHT
        self._center()
        self._icon_image = self.platform.set_window_icon(root, ASSETS_DIR)
        self.platform.bind_close(root, self.close)
        root.bind(f"<{self.platform.modifier}-o>", lambda _e: self.choose_pdf())
        root.bind("<Return>", self._on_return)
        root.bind("<Escape>", lambda _e: self.cancel() if self.running else None)
        if dnd_available:
            try:
                root.drop_target_register(DND_FILES)
                root.dnd_bind("<<Drop>>", self._on_drop)
            except Exception:
                self.dnd_available = False
        self._build_header()
        self._build_body()
        self._layout_select()
        self._show_frame(self.select_frame)
        self.root.after(60, self._apply_window_style)

    def _pick_font(self, candidates, fallback):
        families = set(tkfont.families(self.root))
        for name in candidates:
            if name in families:
                return name
        try:
            return tkfont.nametofont(fallback).actual("family")
        except Exception:
            return "TkDefaultFont"

    def font(self, size: int = 12, bold: bool = False, mono: bool = False):
        family = self.mono_family if mono else self.ui_family
        return ctk.CTkFont(family=family, size=size, weight="bold" if bold else "normal")

    def _window_scaling(self) -> float:
        try:
            return float(self.root._get_window_scaling())
        except Exception:
            return 1.0

    def _center(self):
        self.root.geometry(f"{WINDOW_WIDTH}x{WINDOW_HEIGHT}")
        scale = self._window_scaling()
        width = round(WINDOW_WIDTH * scale)
        height = round(WINDOW_HEIGHT * scale)
        x = max(0, (self.root.winfo_screenwidth() - width) // 2)
        y = max(0, (self.root.winfo_screenheight() - height) // 2 - 30)
        self.root.geometry(f"+{x}+{y}")

    def _resize(self, height: int):
        if self._current_height == height:
            return
        self._current_height = height
        self.root.geometry(f"{WINDOW_WIDTH}x{height}")

    def _apply_window_style(self):
        try:
            dark = ctk.get_appearance_mode().lower() == "dark"
        except Exception:
            dark = False
        self.platform.style_window(self.root, dark)

    def _clickable(self, widget):
        try:
            widget.configure(cursor="hand2")
        except Exception:
            pass

    def _build_header(self):
        header = ctk.CTkFrame(self.root, fg_color="transparent")
        header.pack(fill="x", padx=24, pady=(18, 14))
        ctk.CTkLabel(header, text="TeX", width=38, height=38, corner_radius=10,
                     fg_color=COLORS["accent_soft"], text_color=COLORS["accent"],
                     font=self.font(12, bold=True)).pack(side="left")
        titles = ctk.CTkFrame(header, fg_color="transparent")
        titles.pack(side="left", padx=(12, 0))
        ctk.CTkLabel(titles, text="PDF 转 TeX", font=self.font(16, bold=True),
                     text_color=COLORS["text"], anchor="w", height=22).pack(anchor="w")
        ctk.CTkLabel(titles, text="保留原版面的可编辑 XeLaTeX 工程", font=self.font(12),
                     text_color=COLORS["muted"], anchor="w", height=18).pack(anchor="w")
        ctk.CTkLabel(header, text="Windows · macOS", height=24, corner_radius=12,
                     fg_color=COLORS["accent_soft"], text_color=COLORS["accent"],
                     font=self.font(11)).pack(side="right")
        ctk.CTkFrame(self.root, height=1, fg_color=COLORS["border"]).pack(fill="x")

    def _build_body(self):
        self.body = ctk.CTkFrame(self.root, fg_color="transparent")
        self.body.pack(fill="both", expand=True, padx=24, pady=(16, 20))
        self.body.grid_rowconfigure(0, weight=1)
        self.body.grid_columnconfigure(0, weight=1)
        self._build_select_frame()
        self._build_progress_frame()
        self._build_done_frame()

    def _build_select_frame(self):
        self.select_frame = ctk.CTkFrame(self.body, fg_color="transparent")
        self.select_frame.grid_columnconfigure(0, weight=1)

        self.drop_zone = ctk.CTkFrame(self.select_frame, fg_color=COLORS["card"],
                                      border_width=1, border_color=COLORS["border"], corner_radius=12)
        drop_inner = ctk.CTkFrame(self.drop_zone, fg_color="transparent")
        drop_inner.pack(expand=True)
        badge = ctk.CTkLabel(drop_inner, text="PDF", width=46, height=46, corner_radius=10,
                             fg_color=COLORS["accent_soft"], text_color=COLORS["accent"],
                             font=self.font(12, bold=True))
        badge.pack(pady=(0, 10))
        title = ctk.CTkLabel(drop_inner,
                             text="把 PDF 拖到这里，或点击选择" if self.dnd_available else "点击选择 PDF 文件",
                             font=self.font(14, bold=True), text_color=COLORS["text"])
        title.pack()
        subtitle = ctk.CTkLabel(drop_inner, text="支持文字版、扫描版和混合 PDF", font=self.font(12),
                                text_color=COLORS["muted"])
        subtitle.pack(pady=(4, 0))
        for widget in (self.drop_zone, drop_inner, badge, title, subtitle):
            widget.bind("<Button-1>", lambda _e: self.choose_pdf())
            widget.bind("<Enter>", self._drop_enter)
            widget.bind("<Leave>", self._drop_leave)
            self._clickable(widget)

        self.file_card = ctk.CTkFrame(self.select_frame, fg_color=COLORS["card"],
                                      border_width=1, border_color=COLORS["border"], corner_radius=12)
        self.file_card.grid_columnconfigure(1, weight=1)
        ctk.CTkLabel(self.file_card, text="PDF", width=36, height=40, corner_radius=8,
                     fg_color=COLORS["danger_soft"], text_color=COLORS["danger"],
                     font=self.font(11, bold=True)).grid(row=0, column=0, padx=(12, 10), pady=12)
        info = ctk.CTkFrame(self.file_card, fg_color="transparent")
        info.grid(row=0, column=1, sticky="ew")
        self.file_name = ctk.CTkLabel(info, text="", font=self.font(13, bold=True),
                                      text_color=COLORS["text"], anchor="w", height=20)
        self.file_name.pack(anchor="w")
        self.file_meta = ctk.CTkLabel(info, text="", font=self.font(11),
                                      text_color=COLORS["muted"], anchor="w", height=16)
        self.file_meta.pack(anchor="w")
        ctk.CTkButton(self.file_card, text="更换", width=64, height=30, corner_radius=8,
                      fg_color="transparent", hover_color=COLORS["subtle"],
                      border_width=1, border_color=COLORS["border"],
                      text_color=COLORS["text"], font=self.font(12),
                      command=self.choose_pdf).grid(row=0, column=2, padx=(10, 12))

        self.path_row = ctk.CTkFrame(self.select_frame, fg_color="transparent")
        self.path_row.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(self.path_row, text="保存到", font=self.font(11),
                     text_color=COLORS["muted"], anchor="w", height=16).grid(row=0, column=0, sticky="w")
        self.path_label = ctk.CTkLabel(self.path_row, text="", font=self.font(12, mono=True),
                                       text_color=COLORS["text"], anchor="w", height=18)
        self.path_label.grid(row=1, column=0, sticky="ew")
        ctk.CTkButton(self.path_row, text="更改", width=64, height=30, corner_radius=8,
                      fg_color="transparent", hover_color=COLORS["subtle"],
                      border_width=1, border_color=COLORS["border"],
                      text_color=COLORS["text"], font=self.font(12),
                      command=self.choose_folder).grid(row=0, column=1, rowspan=2, padx=(12, 0))

        self.separator = ctk.CTkFrame(self.select_frame, height=1, fg_color=COLORS["border"])
        self.advanced_toggle = ctk.CTkFrame(self.select_frame, fg_color="transparent")
        self.advanced_toggle.grid_columnconfigure(1, weight=1)
        adv_title = ctk.CTkLabel(self.advanced_toggle, text="高级选项", font=self.font(12),
                                 text_color=COLORS["text"], anchor="w", height=26)
        adv_title.grid(row=0, column=0, sticky="w")
        self.advanced_summary = ctk.CTkLabel(self.advanced_toggle, text="", font=self.font(11),
                                             text_color=COLORS["muted"], anchor="e", height=26)
        self.advanced_summary.grid(row=0, column=1, sticky="e")
        for widget in (self.advanced_toggle, adv_title, self.advanced_summary):
            widget.bind("<Button-1>", lambda _e: self.toggle_advanced())
            self._clickable(widget)

        self.advanced_panel = ctk.CTkFrame(self.select_frame, fg_color=COLORS["card"],
                                           border_width=1, border_color=COLORS["border"], corner_radius=10)
        self.advanced_panel.grid_columnconfigure(0, weight=1)
        self.advanced_panel.grid_columnconfigure(1, weight=1)
        ctk.CTkLabel(self.advanced_panel, text="识别模式", font=self.font(11),
                     text_color=COLORS["muted"], anchor="w").grid(
            row=0, column=0, sticky="w", padx=(12, 6), pady=(10, 4))
        ctk.CTkLabel(self.advanced_panel, text="分辨率", font=self.font(11),
                     text_color=COLORS["muted"], anchor="w").grid(
            row=0, column=1, sticky="w", padx=(6, 12), pady=(10, 4))
        menu_style = dict(height=32, corner_radius=8, fg_color=COLORS["subtle"],
                          button_color=COLORS["border"], button_hover_color=COLORS["border"],
                          text_color=COLORS["text"], dropdown_fg_color=COLORS["card"],
                          dropdown_hover_color=COLORS["subtle"], dropdown_text_color=COLORS["text"],
                          font=self.font(12), dropdown_font=self.font(12))
        self.ocr_menu = ctk.CTkOptionMenu(self.advanced_panel, values=list(OCR_VALUES),
                                          command=self._on_ocr_change, **menu_style)
        self.ocr_menu.grid(row=1, column=0, sticky="ew", padx=(12, 6), pady=(0, 12))
        self.dpi_menu = ctk.CTkOptionMenu(self.advanced_panel,
                                          values=[f"{value} DPI" for value in DPI_CHOICES],
                                          command=self._on_dpi_change, **menu_style)
        self.dpi_menu.grid(row=1, column=1, sticky="ew", padx=(6, 12), pady=(0, 12))
        self.ocr_menu.set(OCR_LABELS[self.ocr])
        self.dpi_menu.set(f"{self.dpi} DPI")

        self.start_button = ctk.CTkButton(self.select_frame, text="开始转换", height=42, corner_radius=10,
                                          fg_color=COLORS["primary"], hover_color=COLORS["primary_hover"],
                                          text_color=COLORS["primary_text"], font=self.font(13, bold=True),
                                          command=self.start)
        self.hint_label = ctk.CTkLabel(self.select_frame, text="", font=self.font(11),
                                       text_color=COLORS["muted"], height=16)

    def _build_progress_frame(self):
        self.progress_frame = ctk.CTkFrame(self.body, fg_color="transparent")
        self.progress_frame.grid_columnconfigure(0, weight=1)
        top = ctk.CTkFrame(self.progress_frame, fg_color="transparent")
        top.grid(row=0, column=0, sticky="ew")
        top.grid_columnconfigure(0, weight=1)
        self.progress_title = ctk.CTkLabel(top, text="正在转换", font=self.font(14, bold=True),
                                           text_color=COLORS["text"], anchor="w", height=22)
        self.progress_title.grid(row=0, column=0, sticky="w")
        self.progress_subtitle = ctk.CTkLabel(top, text="正在准备…", font=self.font(12),
                                              text_color=COLORS["muted"], anchor="w", height=18)
        self.progress_subtitle.grid(row=1, column=0, sticky="w", pady=(2, 0))
        self.percent_pill = ctk.CTkLabel(top, text="0%", height=24, width=54, corner_radius=12,
                                         fg_color=COLORS["accent_soft"], text_color=COLORS["accent"],
                                         font=self.font(11, bold=True))
        self.percent_pill.grid(row=0, column=1, rowspan=2, sticky="e")
        self.progress_bar = ctk.CTkProgressBar(self.progress_frame, height=8, corner_radius=4,
                                               fg_color=COLORS["track"], progress_color=COLORS["accent"])
        self.progress_bar.grid(row=1, column=0, sticky="ew", pady=(16, 0))
        self.progress_bar.set(0)
        meta = ctk.CTkFrame(self.progress_frame, fg_color="transparent")
        meta.grid(row=2, column=0, sticky="ew", pady=(12, 0))
        meta.grid_columnconfigure(0, weight=1)
        self.elapsed_label = ctk.CTkLabel(meta, text="", font=self.font(11),
                                          text_color=COLORS["muted"], anchor="w", height=28)
        self.elapsed_label.grid(row=0, column=0, sticky="w")
        self.cancel_button = ctk.CTkButton(meta, text="取消", width=72, height=30, corner_radius=8,
                                           fg_color="transparent", hover_color=COLORS["subtle"],
                                           border_width=1, border_color=COLORS["border"],
                                           text_color=COLORS["text"], font=self.font(12),
                                           command=self.cancel)
        self.cancel_button.grid(row=0, column=1, sticky="e")
        self.page_strip = ctk.CTkFrame(self.progress_frame, fg_color=COLORS["subtle"], corner_radius=10)
        self.page_strip.grid(row=3, column=0, sticky="ew", pady=(18, 0))
        ctk.CTkLabel(self.progress_frame, text="识别与排版在本机完成，可随时取消。",
                     font=self.font(11), text_color=COLORS["muted"], height=16).grid(
            row=4, column=0, sticky="w", pady=(16, 0))

    def _build_done_frame(self):
        self.done_frame = ctk.CTkFrame(self.body, fg_color="transparent")
        self.done_frame.grid_columnconfigure(0, weight=1)
        card = ctk.CTkFrame(self.done_frame, fg_color=COLORS["success_soft"], corner_radius=10)
        card.grid(row=0, column=0, sticky="ew")
        card.grid_columnconfigure(1, weight=1)
        ctk.CTkLabel(card, text="✓", font=self.font(18, bold=True), text_color=COLORS["success"],
                     width=30).grid(row=0, column=0, padx=(12, 4), pady=12)
        text = ctk.CTkFrame(card, fg_color="transparent")
        text.grid(row=0, column=1, sticky="ew", padx=(0, 12), pady=10)
        ctk.CTkLabel(text, text="转换完成", font=self.font(13, bold=True), text_color=COLORS["success"],
                     anchor="w", height=20).pack(anchor="w")
        self.done_summary = ctk.CTkLabel(text, text="", font=self.font(11), text_color=COLORS["success"],
                                         anchor="w", height=16)
        self.done_summary.pack(anchor="w")
        ctk.CTkLabel(self.done_frame, text="输出目录", font=self.font(11), text_color=COLORS["muted"],
                     anchor="w", height=16).grid(row=1, column=0, sticky="w", pady=(14, 0))
        self.done_path = ctk.CTkLabel(self.done_frame, text="", font=self.font(12, mono=True),
                                      text_color=COLORS["text"], anchor="w", height=18)
        self.done_path.grid(row=2, column=0, sticky="ew", pady=(2, 0))
        actions = ctk.CTkFrame(self.done_frame, fg_color="transparent")
        actions.grid(row=3, column=0, sticky="ew", pady=(16, 0))
        actions.grid_columnconfigure(0, weight=1)
        ctk.CTkButton(actions, text="打开 main.tex", height=40, corner_radius=10,
                      fg_color=COLORS["primary"], hover_color=COLORS["primary_hover"],
                      text_color=COLORS["primary_text"], font=self.font(13, bold=True),
                      command=self.open_main).grid(row=0, column=0, sticky="ew")
        ctk.CTkButton(actions, text="打开文件夹", width=112, height=40, corner_radius=10,
                      fg_color="transparent", hover_color=COLORS["subtle"],
                      border_width=1, border_color=COLORS["border"],
                      text_color=COLORS["text"], font=self.font(12),
                      command=self.open_result).grid(row=0, column=1, padx=(8, 0))
        ctk.CTkButton(self.done_frame, text="继续转换下一份 PDF", height=28, corner_radius=8,
                      fg_color="transparent", hover_color=COLORS["subtle"], text_color=COLORS["muted"],
                      font=self.font(12), command=self.reset).grid(row=4, column=0, pady=(12, 0))
        ctk.CTkLabel(self.done_frame, text="编辑 main.tex 后运行 xelatex main.tex 即可编译。",
                     font=self.font(11), text_color=COLORS["muted"], height=16).grid(row=5, column=0, pady=(10, 0))

    def _show_frame(self, frame):
        for candidate in (self.select_frame, self.progress_frame, self.done_frame):
            if candidate is frame:
                candidate.grid(row=0, column=0, sticky="nsew")
            else:
                candidate.grid_remove()

    def _layout_select(self):
        for widget in (self.drop_zone, self.file_card, self.path_row, self.separator,
                       self.advanced_toggle, self.advanced_panel, self.start_button, self.hint_label):
            widget.grid_forget()
        if self.state == "idle":
            self.select_frame.grid_rowconfigure(0, weight=1)
            self.drop_zone.grid(row=0, column=0, sticky="nsew")
            self._resize(STATE_HEIGHTS["idle"])
            return
        self.select_frame.grid_rowconfigure(0, weight=0)
        self._resize(STATE_HEIGHTS["ready_advanced"] if self.advanced_open else STATE_HEIGHTS["ready"])
        self.file_card.grid(row=0, column=0, sticky="ew")
        self.path_row.grid(row=1, column=0, sticky="ew", pady=(12, 0))
        self.separator.grid(row=2, column=0, sticky="ew", pady=(14, 0))
        self.advanced_toggle.grid(row=3, column=0, sticky="ew", pady=(8, 0))
        row = 4
        if self.advanced_open:
            self.advanced_panel.grid(row=row, column=0, sticky="ew", pady=(8, 0))
            row += 1
        self.start_button.grid(row=row, column=0, sticky="ew", pady=(16, 0))
        self.hint_label.grid(row=row + 1, column=0, pady=(8, 0))

    def _drop_enter(self, _event=None):
        if self.state == "idle":
            self.drop_zone.configure(border_color=COLORS["accent"])

    def _drop_leave(self, _event=None):
        if self.state == "idle":
            self.root.after(30, self._reset_drop_border)

    def _reset_drop_border(self):
        if self.state != "idle":
            return
        widget = self.root.winfo_containing(*self.root.winfo_pointerxy())
        while widget is not None:
            if widget is self.drop_zone:
                return
            widget = getattr(widget, "master", None)
        self.drop_zone.configure(border_color=COLORS["border"])

    def _on_drop(self, event):
        if self.running:
            return
        try:
            items = self.root.tk.splitlist(event.data)
        except Exception:
            items = [event.data]
        for item in items:
            path = Path(item)
            if path.suffix.lower() == ".pdf":
                self.load_pdf(path)
                return
        messagebox.showwarning("不支持的文件", "请拖入 PDF 文件。", parent=self.root)

    def choose_pdf(self):
        if self.running:
            return
        filename = filedialog.askopenfilename(parent=self.root, title="选择 PDF 文件",
                                              filetypes=[("PDF 文件", "*.pdf"), ("所有文件", "*.*")])
        if filename:
            self.load_pdf(Path(filename))

    def load_pdf(self, path: Path):
        if self.running:
            return
        path = path.expanduser().resolve()
        if path.suffix.lower() != ".pdf":
            messagebox.showwarning("不支持的文件", "请选择 PDF 文件。", parent=self.root)
            return
        try:
            if not path.is_file():
                raise FileNotFoundError(path)
            with pdfium.PdfDocument(path) as document:
                pages = len(document)
            size = path.stat().st_size
        except Exception:
            messagebox.showerror("无法打开 PDF", "无法读取这个文件，它可能已损坏或受密码保护。",
                                 parent=self.root)
            return
        if not pages:
            messagebox.showerror("无法打开 PDF", "这个 PDF 没有页面。", parent=self.root)
            return
        self.source = path
        self.page_count = pages
        name = path.name if len(path.name) <= 34 else path.name[:18] + "…" + path.name[-13:]
        self.file_name.configure(text=name)
        self.file_meta.configure(text=f"{pages} 页 · {format_size(size)}")
        remembered = self.settings.get("output_parent", "")
        if remembered and Path(remembered).is_dir():
            self.output_parent = Path(remembered)
        else:
            self.output_parent = path.parent
        self.state = "ready"
        self.hint_label.configure(text="转换完成后编辑 main.tex，再用 XeLaTeX 编译。")
        self.update_destination()
        self._update_advanced_summary()
        self._layout_select()
        self._show_frame(self.select_frame)

    def update_destination(self):
        if self.source is None or self.output_parent is None:
            return None
        name = self.source.stem + "-tex"
        output = self.output_parent / name
        suffix = 2
        while output.exists():
            output = self.output_parent / f"{name}-{suffix}"
            suffix += 1
        self.output = output
        self.path_label.configure(text=shorten(str(output)))
        return output

    def choose_folder(self):
        if self.running or self.source is None:
            return
        folder = filedialog.askdirectory(parent=self.root, title="选择保存位置",
                                         initialdir=str(self.output_parent or self.source.parent))
        if folder:
            self.output_parent = Path(folder)
            self.settings["output_parent"] = folder
            save(self.settings)
            self.update_destination()

    def toggle_advanced(self):
        if self.state != "ready" or self.running:
            return
        self.advanced_open = not self.advanced_open
        self._update_advanced_summary()
        self._layout_select()

    def _update_advanced_summary(self):
        action = "收起 ▴" if self.advanced_open else "展开 ▾"
        self.advanced_summary.configure(text=f"{OCR_LABELS[self.ocr]} · {self.dpi} DPI · {action}")

    def _on_ocr_change(self, label):
        self.ocr = OCR_VALUES.get(label, "auto")
        self._update_advanced_summary()
        self._save_settings()

    def _on_dpi_change(self, label):
        try:
            self.dpi = int(label.split()[0])
        except ValueError:
            self.dpi = 216
        self._update_advanced_summary()
        self._save_settings()

    def _save_settings(self):
        self.settings.update({"ocr": self.ocr, "dpi": self.dpi})
        save(self.settings)

    def _on_return(self, _event=None):
        if self.running:
            return
        if self.state == "done":
            self.open_main()
        elif self.state == "ready":
            self.start()

    def start(self):
        if self.running or self.source is None:
            return
        self.output = self.update_destination()
        self._save_settings()
        self.cancel_event.clear()
        self.running = True
        self.state = "running"
        self.completed = 0
        self.total = self.page_count
        self.started_at = time.monotonic()
        self.progress_title.configure(text=f"正在转换 {self.source.name}")
        self.progress_subtitle.configure(text=f"正在准备，共 {self.page_count} 页…")
        self.percent_pill.configure(text="0%")
        self.progress_bar.set(0)
        self.cancel_button.configure(text="取消", state="normal")
        self.elapsed_label.configure(text="已用时 00:00 · 正在准备")
        self._build_page_strip(self.page_count)
        self._resize(STATE_HEIGHTS["running"])
        self._show_frame(self.progress_frame)
        Thread(target=self._convert_file, args=(self.source, self.output), daemon=True).start()
        self.root.after(100, self.poll)
        self._tick()

    def _convert_file(self, source: Path, output: Path):
        def report(completed, total):
            self.events.put(("progress", (completed, total)))

        try:
            from pdf2tex.project import convert
            convert(source, output, self.dpi, self.ocr, on_progress=report,
                    should_cancel=self.cancel_event.is_set)
        except ConversionCancelled:
            self.events.put(("cancelled", None))
        except Exception as error:
            self.events.put(("error", friendly_error(error)))
        else:
            self.events.put(("success", summarize(output)))

    def _build_page_strip(self, total: int):
        for child in self.page_strip.winfo_children():
            child.destroy()
        for column in range(4):
            self.page_strip.grid_columnconfigure(column, weight=0)
        self.page_chips = []
        if total <= 8:
            columns = 4 if total > 4 else max(1, total)
            for column in range(columns):
                self.page_strip.grid_columnconfigure(column, weight=1)
            for index in range(1, total + 1):
                chip = ctk.CTkLabel(self.page_strip, text=f"第 {index} 页 · 等待", height=28,
                                    corner_radius=6, fg_color=COLORS["card"],
                                    text_color=COLORS["muted"], font=self.font(11))
                column = (index - 1) % columns
                chip.grid(row=(index - 1) // columns, column=column, sticky="ew",
                          padx=(8 if column == 0 else 4, 8 if column == columns - 1 else 4),
                          pady=(8, 8))
                self.page_chips.append(chip)
        else:
            self.page_strip.grid_columnconfigure(0, weight=1)
            summary = ctk.CTkLabel(self.page_strip, text=f"共 {total} 页，已处理 0 页", height=28,
                                   font=self.font(11), text_color=COLORS["muted"])
            summary.grid(row=0, column=0, sticky="w", padx=12, pady=8)
            self.page_chips.append(summary)

    def _update_page_strip(self, completed: int):
        if not self.page_chips:
            return
        if self.total <= 8:
            for index, chip in enumerate(self.page_chips, 1):
                if index <= completed:
                    chip.configure(text=f"第 {index} 页 · 完成", fg_color=COLORS["success_soft"],
                                   text_color=COLORS["success"])
                elif index == completed + 1 and self.running:
                    chip.configure(text=f"第 {index} 页 · 识别中", fg_color=COLORS["accent_soft"],
                                   text_color=COLORS["accent"])
                else:
                    chip.configure(text=f"第 {index} 页 · 等待", fg_color=COLORS["card"],
                                   text_color=COLORS["muted"])
        else:
            self.page_chips[0].configure(text=f"共 {self.total} 页，已处理 {completed} 页")

    def poll(self):
        while not self.events.empty():
            event, data = self.events.get_nowait()
            if event == "progress":
                self._handle_progress(*data)
                continue
            self.running = False
            self.state = "done" if event == "success" else "ready"
            if self.closing:
                self.root.destroy()
                return
            if event == "success":
                self._show_done(data)
            elif event == "cancelled":
                self.hint_label.configure(text="已取消转换，可重新开始。")
                self._layout_select()
                self._show_frame(self.select_frame)
            else:
                self.hint_label.configure(text="转换失败，请检查文件后重试。")
                self._layout_select()
                self._show_frame(self.select_frame)
                messagebox.showerror("转换失败", data, parent=self.root)
        if self.running:
            self.root.after(100, self.poll)

    def _handle_progress(self, completed: int, total: int):
        self.completed = completed
        if total:
            self.total = total
        ratio = completed / self.total if self.total else 0
        self.progress_bar.set(min(1.0, ratio))
        self.percent_pill.configure(text=f"{round(ratio * 100)}%")
        if completed >= self.total:
            self.progress_subtitle.configure(text="正在写入 TeX 工程…")
        else:
            self.progress_subtitle.configure(text=f"第 {completed + 1} / {self.total} 页 · 正在识别与排版")
        self._update_page_strip(completed)
        self._update_elapsed()

    def _tick(self):
        if not self.running:
            return
        self._update_elapsed()
        self.root.after(500, self._tick)

    def _update_elapsed(self):
        elapsed = time.monotonic() - self.started_at
        if self.cancel_event.is_set():
            self.elapsed_label.configure(text=f"已用时 {format_duration(elapsed)} · 正在取消…")
            return
        if self.total and self.completed:
            remaining = elapsed / self.completed * (self.total - self.completed)
            suffix = "即将完成" if remaining < 1 else f"预计剩余 {format_duration(remaining)}"
            self.elapsed_label.configure(text=f"已用时 {format_duration(elapsed)} · {suffix}")
        elif self.total:
            self.elapsed_label.configure(text=f"已用时 {format_duration(elapsed)} · 正在处理第 1 页")
        else:
            self.elapsed_label.configure(text=f"已用时 {format_duration(elapsed)} · 正在准备")

    def cancel(self):
        if not self.running or self.cancel_event.is_set():
            return
        self.cancel_event.set()
        self.cancel_button.configure(text="正在取消…", state="disabled")
        self.progress_subtitle.configure(text="正在取消，当前页完成后停止…")
        self._update_elapsed()

    def _show_done(self, summary: dict):
        if summary.get("pages"):
            text = (f"{summary['pages']} 页 · 识别 {summary['ocr_lines']} 行 · "
                    f"保留原图 {summary['preserved_lines']} 行")
        else:
            text = "工程已写入所选目录"
        self.done_summary.configure(text=text)
        self.done_path.configure(text=shorten(str(self.output)))
        self._resize(STATE_HEIGHTS["done"])
        self._show_frame(self.done_frame)

    def open_main(self):
        if self.output is None:
            return
        try:
            self.platform.open_file(self.output / "main.tex")
        except (OSError, RuntimeError) as error:
            messagebox.showerror("无法打开文件", str(error), parent=self.root)

    def open_result(self):
        if self.output is None:
            return
        try:
            self.platform.open_folder(self.output)
        except (OSError, RuntimeError) as error:
            messagebox.showerror("无法打开输出目录", str(error), parent=self.root)

    def reset(self):
        if self.running:
            return
        self.source = None
        self.output = None
        self.page_count = 0
        self.completed = 0
        self.total = 0
        self.state = "idle"
        self.hint_label.configure(text="")
        self.progress_bar.set(0)
        self._layout_select()
        self._show_frame(self.select_frame)

    def close(self):
        if self.running:
            if self.closing:
                return
            if messagebox.askyesno("正在转换", "正在转换中，确定取消并退出吗？", parent=self.root):
                self.closing = True
                self.cancel()
            return
        self.root.destroy()


def main():
    ctk.set_appearance_mode("system")
    root, dnd = create_root()
    ConverterWindow(root, dnd_available=dnd)
    root.mainloop()


if __name__ == "__main__":
    main()
