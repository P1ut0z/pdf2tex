"""Generate semantic XeLaTeX from the structured document model."""
from __future__ import annotations

import re
import statistics

from ..project import tex_text
from .ir import Block, Document

FOOTER_PATTERN = re.compile(r"第\s*\d+\s*页\s*共\s*(\d+)\s*页")
INLINE_MATH_RE = re.compile(r"(?<!\\)(\$[^$\n]+?\$)")
CJK_CHAR_RE = re.compile(r"[\u4e00-\u9fff]")
MATH_CJK_PUNCT_RE = re.compile(r"\s*([、，；：。])\s*")


def _clean_math_span(math_span: str) -> str:
    """Clean inline $...$ math: lift stray CJK punctuation out and tidy units."""
    inner = math_span[1:-1]
    # Tidy common unit spacing artifacts like '\\mathrm{~N}' or '\\mathrm{m} / \\mathrm{s}^{2}'.
    inner = re.sub(r"(\\(?:mathrm|text))\{\s*~\s*", r"\\,\1{", inner)
    inner = re.sub(r"\s*/\s*", "/", inner)
    if not MATH_CJK_PUNCT_RE.search(inner):
        return f"${inner.strip()}$"
    # Split '$A 、 B$' into '$A$、$B$' so CJK punctuation stays in text mode.
    pieces = MATH_CJK_PUNCT_RE.split(inner)
    out: list[str] = []
    for idx, piece in enumerate(pieces):
        if idx % 2 == 1:
            out.append(piece)
        else:
            trimmed = piece.strip()
            if trimmed:
                out.append(f"${trimmed}$")
    return "".join(out)


def _normalize_cjk_punctuation(prose: str, is_cjk_context: bool) -> str:
    """Normalize half-width commas/semicolons/colons in Chinese prose without altering numbers."""
    if not is_cjk_context or not prose:
        return prose
    # Convert commas/semicolons adjacent to CJK or at segment boundaries next to inline math,
    # while keeping numeric thousands separators (1,000) or pure ASCII tuples untouched.
    text = re.sub(r"(?<=[\u4e00-\u9fff）)】」”’])\s*,\s*", "，", prose)
    text = re.sub(r"\s*,\s*(?=[\u4e00-\u9fff（(【「“‘])", "，", text)
    text = re.sub(r"^\s*,\s*$", "，", text)
    text = re.sub(r"(?<=[\u4e00-\u9fff）)】」”’])\s*;\s*", "；", text)
    text = re.sub(r"\s*;\s*(?=[\u4e00-\u9fff（(【「“‘])", "；", text)
    text = re.sub(r"^\s*;\s*$", "；", text)
    text = re.sub(r"(?<=[\u4e00-\u9fff）)])\s*:\s*(?![/\\])", "：", text)
    return text


def tex_rich(text: str) -> str:
    """Escape plain text while keeping inline $...$ math intact and cleaning punctuation."""
    raw = text or ""
    is_cjk_context = bool(CJK_CHAR_RE.search(raw))
    parts = INLINE_MATH_RE.split(raw)
    rendered = []
    for index, part in enumerate(parts):
        if index % 2 == 1:
            rendered.append(_clean_math_span(part))
        else:
            cleaned = _normalize_cjk_punctuation(part, is_cjk_context)
            rendered.append(tex_text(cleaned))
    return "".join(rendered)


def _clean_display(latex: str) -> str:
    text = (latex or "").strip()
    text = re.sub(r"^```(?:latex|tex)?\s*|\s*```$", "", text, flags=re.IGNORECASE).strip()
    if text.startswith("$$") and text.endswith("$$") and len(text) > 4:
        text = text[2:-2].strip()
    elif text.startswith("$") and text.endswith("$") and len(text) > 2:
        text = text[1:-1].strip()
    elif text.startswith(r"\[") and text.endswith(r"\]"):
        text = text[2:-2].strip()
    elif text.startswith(r"\(") and text.endswith(r"\)"):
        text = text[2:-2].strip()
    return text


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _layout_metrics(document: Document) -> dict:
    if not document.pages:
        return {
            "page_width": 595.0, "page_height": 842.0,
            "left": 60.0, "right": 60.0, "top": 50.0, "bottom": 50.0,
            "linespread": 1.25, "columnsep": 18.0,
        }
    page_width = document.pages[0].width
    page_height = document.pages[0].height
    line_boxes = [
        line.bbox
        for page in document.pages
        for block in page.blocks
        for line in block.lines
    ]
    if line_boxes:
        left = min(box[0] for box in line_boxes)
        right = page_width - max(box[2] for box in line_boxes)
        top = min(box[1] for box in line_boxes)
        bottom = page_height - max(box[3] for box in line_boxes)
    else:
        content = [block for page in document.pages for block in page.blocks]
        if content:
            left = min(block.bbox[0] for block in content)
            right = page_width - max(block.bbox[2] for block in content)
            top = min(block.bbox[1] for block in content)
            bottom = page_height - max(block.bbox[3] for block in content)
        else:
            left = right = top = bottom = 50.0
    left = max(18.0, left - 2)
    right = max(18.0, right - 2)
    top = max(18.0, top - 2)
    bottom = max(18.0, bottom - 2)
    bottom = min(bottom, page_height * 0.11)
    if left + right > page_width - 120:
        left = right = max(18.0, (page_width - 120) / 2)
    if top + bottom > page_height - 120:
        top = bottom = max(18.0, (page_height - 120) / 2)

    gaps = []
    for page in document.pages:
        for block in page.blocks:
            for previous, line in zip(block.lines, block.lines[1:]):
                gap = line.bbox[1] - previous.bbox[1]
                if 4 <= gap <= 60:
                    gaps.append(gap)
    median_gap = statistics.median(gaps) if gaps else 15.0
    linespread = _clamp(median_gap / 12.0 * 0.86, 1.0, 1.7)

    gutter_candidates = []
    for page in document.pages:
        if page.columns != 2:
            continue
        left_blocks = [b for b in page.blocks if b.meta.get("column") == 0]
        right_blocks = [b for b in page.blocks if b.meta.get("column") == 1]
        if left_blocks and right_blocks:
            gutter_candidates.append(
                min(b.bbox[0] for b in right_blocks) - max(b.bbox[2] for b in left_blocks)
            )
    columnsep = statistics.median(gutter_candidates) if gutter_candidates else 18.0
    columnsep = _clamp(columnsep, 8.0, 40.0)
    return {
        "page_width": page_width, "page_height": page_height,
        "left": left, "right": right, "top": top, "bottom": bottom,
        "linespread": linespread, "columnsep": columnsep,
    }


def _footer_setup(document: Document) -> tuple[str, int | None]:
    footer_texts = [text for page in document.pages for text in page.footer]
    for text in footer_texts:
        match = FOOTER_PATTERN.search(text.replace(" ", ""))
        if match:
            return r"\fancyfoot[C]{第 \thepage\ 页 共 \pageref{LastPage} 页}", None
    if document.pages:
        for text in document.pages[0].footer:
            if re.fullmatch(r"\d{1,4}", text.strip()):
                return r"\fancyfoot[C]{\thepage}", int(text.strip())
    return "", None


def _render_block(block: Block, context: dict | None = None) -> str:
    suffix = f" % low-confidence {block.confidence:.2f}" if block.meta.get("low_confidence") else ""
    if block.type == "formula":
        latex = _clean_display(block.meta.get("latex") or block.text)
        return f"\\[ {latex} \\]{suffix}"
    if block.type == "table":
        rows = block.meta.get("rows") or []
        if not rows:
            return f"\\plainblock{{{tex_rich(block.text)}}}{suffix}"
        columns = max(len(row) for row in rows)
        colspec = "|" + "l|" * columns
        lines = [
            r"\begin{center}",
            r"\small\setlength{\tabcolsep}{3pt}",
            r"\renewcommand{\arraystretch}{1.15}",
            f"\\begin{{tabular}}{{{colspec}}}",
            r"\hline",
        ]
        for row in rows:
            cells = [tex_rich(cell) for cell in row] + [""] * (columns - len(row))
            lines.append(" & ".join(cells) + r" \\ \hline")
        lines.extend([r"\end{tabular}", r"\end{center}"])
        return "\n".join(lines) + suffix
    if block.type == "figure":
        image = (block.meta.get("image") or "").replace("\\", "/")
        if not image:
            return f"\\plainblock{{{tex_rich(block.text)}}}{suffix}"
        fraction = block.meta.get("width_fraction")
        if fraction is None:
            column_width = (context or {}).get("column_width") or 400.0
            width = block.bbox[2] - block.bbox[0]
            fraction = _clamp(width / max(column_width, 1.0) * 0.8, 0.08, 0.65)
            fraction *= float((context or {}).get("figure_scale", 1.0))
            fraction = _clamp(fraction, 0.04, 0.65)
        lines = [
            r"\par\vspace{0.1em}\noindent\begin{minipage}{\linewidth}\centering",
            f"\\includegraphics[width={float(fraction):.2f}\\linewidth,height=0.18\\textheight,keepaspectratio]{{{image}}}\\par",
        ]
        caption = block.meta.get("caption") or ""
        if caption:
            lines.append(f"\\vspace{{0.1em}}{{\\small {tex_rich(caption)}}}\\par")
        lines.append(r"\end{minipage}\par\vspace{-0.1em}")
        return "\n".join(lines) + suffix
    text = tex_rich(block.text)
    if block.type == "title":
        return f"\\doctitle{{{text}}}{suffix}"
    if block.type == "section":
        return f"\\exsection{{{text}}}{suffix}"
    if block.type == "question":
        number = block.meta.get("number", "?")
        return f"\\question{{{number}}}{{{text}}}{suffix}"
    if block.type == "option":
        label = block.meta.get("label", "?")
        return f"\\option{{{label}}}{{{text}}}{suffix}"
    return f"\\plainblock{{{text}}}{suffix}"


def generate_latex(document: Document, *, figure_scale: float = 1.0,
                   compact: bool = False) -> str:
    metrics = _layout_metrics(document)
    footer_command, start_page = _footer_setup(document)
    footer_line = footer_command or ""
    header = [
        "% !TeX program = xelatex",
        "% Generated by pdf2tex semantic mode. Edit text or macro arguments directly.",
        r"\documentclass[10pt]{article}",
        r"\usepackage{geometry}",
        (
            f"\\geometry{{paperwidth={metrics['page_width']:.1f}bp,paperheight={metrics['page_height']:.1f}bp,"
            f"left={metrics['left']:.1f}bp,right={metrics['right']:.1f}bp,"
            f"top={metrics['top']:.1f}bp,bottom={metrics['bottom']:.1f}bp}}"
        ),
        r"\usepackage{fontspec}",
        r"\usepackage{xeCJK}",
        r"\defaultfontfeatures{Extension=.otf,UprightFont=*-regular,BoldFont=*-bold,ItalicFont=*-italic,BoldItalicFont=*-bolditalic}",
        r"\setmainfont{texgyretermes}",
        r"\setsansfont{texgyreheros}",
        r"\setmonofont{texgyrecursor}",
        r"\defaultfontfeatures{}",
        r"\setCJKmainfont{FandolSong-Regular.otf}[BoldFont=FandolSong-Bold.otf,ItalicFont=FandolKai-Regular.otf]",
        r"\setCJKsansfont{FandolHei-Regular.otf}[BoldFont=FandolHei-Bold.otf]",
        r"\usepackage{amsmath,amssymb}",
        r"\usepackage{graphicx}",
        r"\usepackage{enumitem}",
        r"\usepackage{multicol}",
        r"\usepackage{fancyhdr}",
        r"\usepackage{lastpage}",
        r"\setlength{\parindent}{0pt}",
        r"\setlength{\parskip}{0.25em}",
        f"\\linespread{{{metrics['linespread']:.2f}}}",
        f"\\setlength{{\\columnsep}}{{{metrics['columnsep']:.1f}bp}}",
        r"\setlength{\emergencystretch}{3em}",
        r"\pagestyle{fancy}",
        r"\fancyhf{}",
        r"\renewcommand{\headrulewidth}{0pt}",
        footer_line,
        r"\newcommand{\doctitle}[1]{\begin{center}{\LARGE\bfseries #1}\end{center}}",
        r"\newcommand{\exsection}[1]{\par\addvspace{0.35em}\noindent{\large\bfseries #1}\par\addvspace{0.1em}}",
        r"\newcommand{\question}[2]{\par\noindent\hangindent=2em\hangafter=1\textbf{#1.}\enspace #2\par}",
        r"\newcommand{\option}[2]{\par\noindent\hspace*{2em}\hangindent=3.4em\hangafter=1\textbf{#1.}\enspace #2\par}",
        r"\newcommand{\plainblock}[1]{\par\noindent #1\par}",
        r"\makeatletter",
        r"\newcount\choice@cnt\newcount\choice@i\newcount\choice@cols\newcount\choice@col",
        r"\newdimen\choice@maxw\newdimen\choice@avail\newdimen\choice@colw",
        r"\let\choice@single\option",
        r"\newenvironment{choices}{\choice@cnt=0\choice@maxw=0pt\def\option##1##2{\advance\choice@cnt by 1\expandafter\def\csname choice@lbl@\the\choice@cnt\endcsname{##1}\expandafter\def\csname choice@txt@\the\choice@cnt\endcsname{##2}}}{%",
        r"  \ifnum\choice@cnt>0",
        r"    \choice@i=0\loop\ifnum\choice@i<\choice@cnt\advance\choice@i by 1",
        r"      \setbox\z@=\hbox{\textbf{\csname choice@lbl@\the\choice@i\endcsname.}\enspace\csname choice@txt@\the\choice@i\endcsname}%",
        r"      \ifdim\wd\z@>\choice@maxw\choice@maxw=\wd\z@\fi",
        r"    \repeat",
        r"    \choice@avail=\linewidth\advance\choice@avail by -2em",
        r"    \choice@cols=1",
        r"    \ifnum\choice@cnt>3\ifdim\dimexpr\choice@maxw+0.8em\relax<\dimexpr\choice@avail/4\relax\choice@cols=4\fi\fi",
        r"    \ifnum\choice@cols=1\ifnum\choice@cnt>1\ifdim\dimexpr\choice@maxw+1em\relax<\dimexpr\choice@avail/2\relax\choice@cols=2\fi\fi\fi",
        r"    \ifnum\choice@cols=1",
        r"      \choice@i=0\loop\ifnum\choice@i<\choice@cnt\advance\choice@i by 1",
        r"        \choice@single{\csname choice@lbl@\the\choice@i\endcsname}{\csname choice@txt@\the\choice@i\endcsname}%",
        r"      \repeat",
        r"    \else",
        r"      \choice@colw=\choice@avail\divide\choice@colw by \choice@cols",
        r"      \choice@i=0\choice@col=0\loop\ifnum\choice@i<\choice@cnt\advance\choice@i by 1",
        r"        \ifnum\choice@col=0\par\noindent\hspace*{2em}\fi",
        r"        \makebox[\choice@colw][l]{\textbf{\csname choice@lbl@\the\choice@i\endcsname.}\enspace\csname choice@txt@\the\choice@i\endcsname}%",
        r"        \advance\choice@col by 1\ifnum\choice@col=\choice@cols\choice@col=0\fi",
        r"      \repeat\par",
        r"    \fi",
        r"  \fi",
        r"}",
        r"\makeatother",
        r"\begin{document}",
    ]
    header = [line for line in header if line]
    if start_page is not None:
        header.append(f"\\setcounter{{page}}{{{start_page}}}")
    if compact:
        header.append(r"\small")

    def _render_sequence(blocks: list[Block], context: dict) -> list[str]:
        rendered: list[str] = []
        index = 0
        while index < len(blocks):
            if blocks[index].type == "option":
                end = index + 1
                while end < len(blocks) and blocks[end].type == "option":
                    end += 1
                if end - index >= 2:
                    rendered.append(r"\begin{choices}")
                    for opt in blocks[index:end]:
                        rendered.append(_render_block(opt, context))
                    rendered.append(r"\end{choices}")
                else:
                    rendered.append(_render_block(blocks[index], context))
                index = end
            else:
                rendered.append(_render_block(blocks[index], context))
                index += 1
        return rendered

    body: list[str] = []
    content_width = metrics["page_width"] - metrics["left"] - metrics["right"]
    for page_index, page in enumerate(document.pages):
        if page_index:
            body.append("")
            body.append("\\newpage")
        column_width = content_width
        if page.columns == 2:
            column_width = (content_width - metrics["columnsep"]) / 2
        context = {
            "column_width": column_width,
            "page_width": metrics["page_width"],
            "figure_scale": figure_scale,
        }
        titles = [block for block in page.blocks if block.type == "title"]
        others = [block for block in page.blocks if block.type != "title"]
        for block in titles:
            body.append(_render_block(block, context))
        if page.columns == 2:
            body.append("\\begin{multicols}{2}")
            body.extend(_render_sequence(others, context))
            body.append("\\end{multicols}")
        else:
            body.extend(_render_sequence(others, context))
    return "\n".join(header + body + [r"\end{document}", ""])
