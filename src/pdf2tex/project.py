"""Produce a relocatable, UTF-8 XeLaTeX project; preserve a single editable source."""
from __future__ import annotations

import json
import math
import shutil
import sys
import unicodedata
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import pypdfium2 as pdfium

from .extract import Scanner, has_scan_region, native_lines, style_line


class ConversionCancelled(Exception):
    """Raised between pages when the caller cancels a conversion."""


ESCAPE = dict(zip("#$%&_{}", (r"\#", r"\$", r"\%", r"\&", r"\_", r"\{", r"\}")))
ESCAPE.update({"\\": r"\textbackslash{}", "^": r"\textasciicircum{}", "~": r"\textasciitilde{}"})
MATH = {"θ": "theta", "α": "alpha", "β": "beta", "μ": "mu", "π": "pi", "ω": "omega",
        "Δ": "Delta", "Ω": "Omega", "≥": "geq", "≤": "leq", "≠": "neq", "≈": "approx",
        "∞": "infty", "±": "pm", "×": "times", "÷": "div", "⊥": "perp", "∥": "parallel",
        "∑": "sum", "∫": "int", "∈": "in", "→": "rightarrow", "−": "mathord{-}"}
ESCAPE.update({c: rf"\ensuremath{{\{macro}}}" for c, macro in MATH.items()})


def tex_text(text):
    return "".join(ESCAPE.get(c, c) for c in text if not unicodedata.category(c).startswith("C"))


def write(path, text):
    path.write_text(text, encoding="utf-8")


def num(value):
    return f"{value:.4f}".rstrip("0").rstrip(".") or "0"


def vector_background(page, index, path):
    """Remove simple text objects in an isolated page copy, keeping vector artwork."""
    raw = pdfium.raw
    if raw.FPDFPage_GetAnnotCount(page) or any(
        obj.type == raw.FPDF_PAGEOBJ_FORM for obj in page.get_objects(max_depth=1)
    ):
        return False
    with pdfium.PdfDocument.new() as copy:
        copy.import_pages(page.pdf, [index - 1])
        with closing(copy[0]) as background:
            with closing(background.get_textpage()) as tp:
                objects = list(background.get_objects(filter=[raw.FPDF_PAGEOBJ_TEXT], textpage=tp))
                for obj in objects:
                    # Some PDFs use text as a clip path or contain undecodable glyphs.
                    text = obj.extract()
                    if (not text or any(unicodedata.category(c) in {"Co", "Cs"} or c == "\ufffd" for c in text)
                            or raw.FPDFTextObj_GetTextRenderMode(obj) not in (0, 1, 2)):
                        return False
            for obj in objects:
                background.remove_obj(obj)
                obj.close()
            background.gen_content()
        copy.save(path)
    return True


def export_page(page, index, root, scanner, dpi, ocr):
    width, height = page.get_size()
    # Limit per-page memory for posters and drawings while retaining physical page sizes.
    scale = min(dpi / 72, 5000 / max(width, height), math.sqrt(16_000_000 / (width * height)))
    name = f"p{index:04}"
    with closing(page.render(scale=scale, draw_annots=True)) as bitmap:
        image = bitmap.to_pil().convert("RGB")
        digital = native_lines(page, bitmap) if ocr != "always" else []
    scan = ocr == "always" or (ocr == "auto" and (not digital or has_scan_region(page)))
    recognized = scanner.read(image, digital) if scan else []
    lines = sorted(digital + recognized, key=lambda line: (line.box.top, line.box.left))
    pixels = np.asarray(image)
    records = []
    source = [f"% 第 {index} 页", rf"\PDFPage{{{index}}}{{{num(width)}}}{{{num(height)}}}{{{name}}}{{%"]
    protected = 0
    for line_id, line in enumerate(lines, 1):
        style = style_line(line, pixels)
        box = style.box
        x = box.left * width / image.width
        y = (image.height - box.bottom) * height / image.height
        w = box.width * width / image.width
        h = box.height * height / image.height
        text = tex_text(line.text)
        args = [line_id, num(x), num(y), num(w), num(h), style.paper, style.ink, int(style.typeset), text]
        records.append(r"\Record" + "".join("{" + str(arg) + "}" for arg in args))
        if line.face:
            records.append(rf"\expandafter\def\csname face@{line_id}\endcsname{{{line.face}}}")
        if line.angle:
            records.append(rf"\expandafter\def\csname angle@{line_id}\endcsname{{{num(line.angle)}}}")
        if line.confidence is not None:
            if not style.typeset:
                source.append(f"% OCR {line.confidence:.2f}，此行保留扫描外观，编辑后重新排印。")
        source.append(r"\Line" + f"{{{line_id}}}{{{text}}}")
        protected += not style.typeset
    # PNGs are used only on pages with visible TeX edits / replacements. Other
    # pages retain the original PDF, including vector graphics and embedded fonts.
    annotations = pdfium.raw.FPDFPage_GetAnnotCount(page) > 0
    if annotations:
        records.append(r"\RasterReferencetrue")
    if lines or annotations:
        image.save(root / "assets" / f"{name}.png")
    if digital and not recognized and not has_scan_region(page) and vector_background(page, index, root / "assets" / f"{name}-art.pdf"):
        records.append(r"\VectorArttrue")
    write(root / "layout" / f"{name}.tex", "\n".join(records) + "\n")
    source.append("}")
    info = dict(page=index, width_bp=width, height_bp=height, native_lines=len(digital),
                ocr_ran=scan, ocr_lines=len(recognized), preserved_lines=protected)
    print(f"第 {index} 页：原生 {len(digital)} 行，OCR {len(recognized)} 行，保留图像 {protected} 行", file=sys.stderr)
    return "\n".join(source), info


def convert(input_path: Path, output: Path, dpi: int, ocr: str, *, on_progress=None, should_cancel=None):
    if not input_path.is_file():
        raise ValueError(f"找不到输入文件：{input_path}")
    if output.exists():
        raise ValueError(f"输出路径已存在，请指定新目录：{output}")
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent, prefix=".pdf2tex-") as temp:
        root = Path(temp) / "project"
        for directory in ("assets", "layout"):
            (root / directory).mkdir(parents=True)
        shutil.copyfile(input_path, root / "assets/source.pdf")
        commands, report = [], []
        scanner = Scanner()
        with pdfium.PdfDocument(root / "assets/source.pdf") as document:
            document.init_forms()
            pages = len(document)
            if not pages:
                raise ValueError("PDF 没有页面")
            if on_progress is not None:
                on_progress(0, pages)
            for i in range(pages):
                if should_cancel is not None and should_cancel():
                    raise ConversionCancelled()
                with closing(document[i]) as page:
                    command, info = export_page(page, i + 1, root, scanner, dpi, ocr)
                commands.append(command)
                report.append(info)
                if on_progress is not None:
                    on_progress(i + 1, pages)
        shutil.copyfile(Path(__file__).with_name("layout.tex"), root / "layout.tex")
        write(root / "main.tex", "\n".join([
            "% !TeX program = xelatex",
            "% 正文在本文件中。修改每个 \\Line 的第二个参数，然后用 XeLaTeX 编译。",
            r"\documentclass{article}", r"\input{layout.tex}", r"\begin{document}", *commands, r"\end{document}", "",
        ]))
        write(root / "faithful.tex", "% !TeX program = xelatex\n" + r"\def\OriginalAppearance{1}\input{main.tex}" + "\n")
        write(root / "report.json", json.dumps(report, ensure_ascii=False, indent=2) + "\n")
        write(root / "使用说明.txt", "打开 main.tex 编辑正文，在本目录运行 xelatex main.tex 编译。\n"
              "保留行号，编辑对应行的第二个参数。删除文字请将参数留空。可写入 $F_{N}$ 等 LaTeX。\n"
              "修改后的内容在原行框内缩放。公式、手写字请对照原件校正。\n"
              "运行 xelatex faithful.tex 可查看保真版，也会读取 main.tex 中的修改。\n"
              "项目依赖 assets、layout 和 layout.tex，请复制整个目录。\n")
        root.rename(output)
