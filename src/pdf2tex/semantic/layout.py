"""Exam-oriented layout analysis: OCR/native lines -> columns -> semantic blocks."""
from __future__ import annotations

import difflib
import math
import re
import statistics
import unicodedata
from contextlib import closing
from pathlib import Path

import pypdfium2 as pdfium

from .. import __version__
from ..extract import Scanner, has_scan_region, native_lines
from .ir import Block, Document, Line, Page

LOW_CONFIDENCE = 0.85
CJK_RE = re.compile(r"[\u4e00-\u9fff]")
SECTION_RE = re.compile(
    r"^\s*(?:[一二三四五六七八九十]+\s*[、.．]|第\s*[一二三四五六七八九十]+\s*[卷部分节]|[IVX]+\s*(?=[\u4e00-\u9fff]))"
)
QUESTION_RE = re.compile(r"^\s*(\d{1,2})\s*[.．、,，](?!\d)\s*(.*)$")
QUESTION_LOOSE_RE = re.compile(r"^\s*(\d{1,2})\s*([\u4e00-\u9fff].*)$")
OPTION_START_RE = re.compile(
    r"^\s*(?:[\[\(\{（【［]\s*([A-DＡ-Ｄ])\s*[\]\)）\}】］]|([A-DＡ-Ｄ])\s*[.．、,，:：])\s*(.*)$"
)
OPTION_MARK_RE = re.compile(
    r"[\[\(\{（【［]\s*([A-DＡ-Ｄ])\s*[\]\)）\}】］]"
    r"|(?:^|(?<=[\s　])|(?<=[\u4e00-\u9fff]))([A-DＡ-Ｄ])\s*[.．、,，:：]"
)
FOOTER_RE = re.compile(r"^\s*(?:第\s*\d+\s*页(?:\s*共\s*\d+\s*页)?|\d{1,4})\s*$")
WATERMARK_WORDS = ("扫描全能王", "WPS", "快拍即存", "CamScanner", "快拍")
UNIT_AFTER_NUMBER = ("年", "月", "日", "米", "牛", "帕", "度", "个", "分", "页", "倍", "秒", "千克", "克", "瓦", "伏", "安", "欧", "焦", "℃", "%", "°", "kg", "m/", "N", "Pa")


def clean_text(text: str) -> str:
    text = text.replace("\u00a0", " ").replace("\u3000", " ")
    text = re.sub(r"[ \t]+", " ", text)
    return text.strip()


def join_text(parts: list[str]) -> str:
    result = ""
    for part in parts:
        part = part.strip()
        if not part:
            continue
        if not result:
            result = part
        elif re.search(r"[A-Za-z0-9]$", result) and re.match(r"[A-Za-z0-9]", part):
            result += " " + part
        else:
            result += part
    return result


def normalize_label(label: str) -> str:
    label = unicodedata.normalize("NFKC", label).upper()
    return label if label in "ABCD" else label


def _union(boxes) -> tuple[float, float, float, float]:
    boxes = list(boxes)
    return (
        min(b[0] for b in boxes),
        min(b[1] for b in boxes),
        max(b[2] for b in boxes),
        max(b[3] for b in boxes),
    )


def _to_page_box(box, width, height, image_width, image_height):
    return (
        box.left * width / image_width,
        box.top * height / image_height,
        box.right * width / image_width,
        box.bottom * height / image_height,
    )


def extract_lines(page, scanner: Scanner, dpi: int, ocr: str) -> list[Line]:
    width, height = page.get_size()
    scale = min(dpi / 72, 5000 / max(width, height), math.sqrt(16_000_000 / (width * height)))
    with closing(page.render(scale=scale, draw_annots=True)) as bitmap:
        image = bitmap.to_pil().convert("RGB")
        digital = native_lines(page, bitmap) if ocr != "always" else []
    scan = ocr == "always" or (ocr == "auto" and (not digital or has_scan_region(page)))
    recognized = scanner.read(image, digital) if scan else []
    lines: list[Line] = []
    for line in digital:
        text = clean_text(line.text)
        if text:
            lines.append(Line(text, _to_page_box(line.box, width, height, image.width, image.height), 1.0, "native"))
    for line in recognized:
        text = clean_text(line.text)
        if text:
            box = _to_page_box(line.box, width, height, image.width, image.height)
            lines.append(Line(text, box, float(line.confidence or 0.0), "ocr"))
    return lines


def find_footer(lines: list[Line], width: float, height: float) -> set[int]:
    anchors: dict[int, float] = {}
    for index, line in enumerate(lines):
        text = line.text.strip()
        center = (line.bbox[0] + line.bbox[2]) / 2
        if "页" in text and FOOTER_RE.match(text):
            anchors[index] = line.bbox[1]
        elif any(word in text for word in WATERMARK_WORDS):
            anchors[index] = line.bbox[1]
        elif (
            re.fullmatch(r"\d{1,4}", text)
            and line.bbox[1] >= 0.65 * height
            and abs(center - width / 2) <= 0.12 * width
        ):
            anchors[index] = line.bbox[1]
    footer = set(anchors)
    for index, line in enumerate(lines):
        if index in footer or line.bbox[1] < 0.65 * height:
            continue
        center = (line.bbox[1] + line.bbox[3]) / 2
        for anchor_index, anchor_y0 in anchors.items():
            anchor = lines[anchor_index]
            anchor_center = (anchor.bbox[1] + anchor.bbox[3]) / 2
            if abs(center - anchor_center) <= 8 and line.bbox[1] >= anchor_y0 - 4:
                footer.add(index)
                break
    return footer


HEADER_HINT_RE = re.compile(r"\[\d\]|班级|姓名|分值|作业ID|物理必修")


def split_header(lines: list[Line], width: float, height: float, median_h: float):
    top = [line for line in lines if line.bbox[1] < 0.22 * height]
    if not top or not any(HEADER_HINT_RE.search(line.text) for line in top):
        return [], lines
    ordered = sorted(top, key=lambda item: item.bbox[1])
    split_y = None
    for previous, current in zip(ordered, ordered[1:]):
        if current.bbox[1] - previous.bbox[3] > 1.6 * median_h and current.bbox[1] < 0.30 * height:
            split_y = (previous.bbox[3] + current.bbox[1]) / 2
            break
    if split_y is None:
        split_y = 0.10 * height
    header = [line for line in lines if line.bbox[3] <= split_y]
    body = [line for line in lines if line.bbox[3] > split_y]
    return header, body


def median_line_height(lines: list[Line]) -> float:
    heights = [l.bbox[3] - l.bbox[1] for l in lines if l.bbox[3] > l.bbox[1]]
    return statistics.median(heights) if heights else 12.0


def join_row_text(row: list[Line]) -> str:
    result = ""
    for item in row:
        part = item.text.strip()
        if not part:
            continue
        if result and re.search(r"[A-Za-z0-9]$", result) and CJK_RE.match(part[0]):
            result += " " + part
        else:
            result = join_text([result, part]) if result else part
    return result


def merge_rows(lines: list[Line]) -> list[Line]:
    rows: list[list[Line]] = []
    for line in sorted(lines, key=lambda item: (item.bbox[1], item.bbox[0])):
        target = None
        for row in rows:
            top = max(row[0].bbox[1], line.bbox[1])
            bottom = min(row[0].bbox[3], line.bbox[3])
            overlap = bottom - top
            min_height = min(row[0].bbox[3] - row[0].bbox[1], line.bbox[3] - line.bbox[1])
            if overlap > 0.5 * min_height:
                gap = line.bbox[0] - max(item.bbox[2] for item in row)
                if -6 <= gap <= max(24.0, 1.8 * min_height):
                    target = row
                    break
        if target is None:
            rows.append([line])
        else:
            target.append(line)
    merged = []
    for row in rows:
        row.sort(key=lambda item: item.bbox[0])
        text = join_row_text(row)
        merged.append(
            Line(
                text,
                _union(item.bbox for item in row),
                min(item.confidence for item in row),
                row[0].source,
            )
        )
    merged.sort(key=lambda item: (item.bbox[1], item.bbox[0]))
    return merged


def detect_columns(lines: list[Line], width: float, height: float):
    candidates = [
        line for line in lines
        if line.bbox[1] >= 0.10 * height and line.bbox[3] <= 0.86 * height
    ]
    if len(candidates) < 4:
        return [(0.0, width)]
    bins = int(math.ceil(width)) + 1
    cover = [0] * bins
    for line in candidates:
        x0 = max(0, int(math.floor(line.bbox[0])))
        x1 = min(bins, int(math.ceil(line.bbox[2])))
        for x in range(x0, x1):
            cover[x] += 1
    low = int(0.25 * width)
    high = int(0.75 * width)
    best = None
    x = low
    while x < high:
        if cover[x] == 0:
            start = x
            while x < high and cover[x] == 0:
                x += 1
            gap_width = x - start
            if gap_width >= max(12.0, 0.03 * width):
                mid = (start + x) / 2
                left = [l for l in candidates if (l.bbox[0] + l.bbox[2]) / 2 < mid]
                right = [l for l in candidates if (l.bbox[0] + l.bbox[2]) / 2 >= mid]
                if len(left) >= 3 and len(right) >= 3 and (best is None or gap_width > best[0]):
                    best = (gap_width, mid)
        else:
            x += 1
    if best is not None:
        mid = best[1]
        return [(0.0, mid), (mid, width)]
    return [(0.0, width)]


def detect_title_line(lines: list[Line], width: float, height: float, median_h: float) -> Line | None:
    best = None
    for line in lines:
        if line.bbox[1] > 0.08 * height:
            continue
        line_height = line.bbox[3] - line.bbox[1]
        center = (line.bbox[0] + line.bbox[2]) / 2
        cjk = len(CJK_RE.findall(line.text))
        if abs(center - width / 2) <= 0.08 * width and line_height >= median_h * 1.02 and cjk >= 3:
            score = line_height + cjk * 0.2
            if best is None or score > best[0]:
                best = (score, line)
    return best[1] if best is not None else None


def pick_header_title(rows: list[Line]):
    candidates = []
    for row in rows:
        cjk = len(CJK_RE.findall(row.text))
        if cjk < 4 or re.search(r"\[\d\]|分值|作业ID", row.text):
            continue
        score = cjk + (row.bbox[3] - row.bbox[1]) * 0.5
        candidates.append((score, row))
    if not candidates:
        return None
    candidates.sort(key=lambda item: item[0], reverse=True)
    best = candidates[0][1]
    chosen = [best]
    for _, row in candidates[1:]:
        if abs(row.bbox[0] - best.bbox[0]) > 45:
            continue
        gap = max(row.bbox[1] - best.bbox[3], best.bbox[1] - row.bbox[3])
        if gap > 1.8 * max(row.bbox[3] - row.bbox[1], best.bbox[3] - best.bbox[1]):
            continue
        chosen.append(row)
    chosen.sort(key=lambda item: item.bbox[1])
    text = join_text([row.text for row in chosen])
    title = Line(text, _union(row.bbox for row in chosen), min(row.confidence for row in chosen), chosen[0].source)
    return title, chosen


def match_question(text: str, line: Line, column_left: float, state: dict):
    match = QUESTION_RE.match(text)
    if match:
        number = int(match.group(1))
        if 1 <= number <= 200:
            return number, match.group(2).strip()
    match = QUESTION_LOOSE_RE.match(text)
    if match:
        number = int(match.group(1))
        rest = match.group(2)
        expected = (state.get("last_question") or 0) + 1
        if (
            number == expected
            and line.bbox[0] <= column_left + 14
            and not rest.startswith(UNIT_AFTER_NUMBER)
        ):
            return number, rest.strip()
    return None


def split_option_line(line: Line):
    text = line.text.strip()
    if not OPTION_START_RE.match(text):
        return None
    marks = list(OPTION_MARK_RE.finditer(text))
    if not marks or marks[0].start() > 2:
        return None
    selected = [marks[0]]
    for mark in marks[1:]:
        label = normalize_label(mark.group(1) or mark.group(2))
        prev_label = normalize_label(selected[-1].group(1) or selected[-1].group(2))
        if label > prev_label and ord(label) - ord(prev_label) <= 3:
            selected.append(mark)
    total = max(1, len(text))
    width = line.bbox[2] - line.bbox[0]
    options = []
    for index, mark in enumerate(selected):
        label = normalize_label(mark.group(1) or mark.group(2))
        end = selected[index + 1].start() if index + 1 < len(selected) else len(text)
        content = text[mark.end():end].strip()
        content = re.sub(r"^[，,、;；:：\s]+", "", content).strip()
        x0 = line.bbox[0] + (mark.start() / total) * width
        x1 = line.bbox[0] + (end / total) * width
        sub_line = Line(content, (x0, line.bbox[1], x1, line.bbox[3]), line.confidence, line.source)
        options.append((label, sub_line))
    return options


def sort_reading_order(lines: list[Line]) -> list[Line]:
    rows: list[list[Line]] = []
    for line in sorted(lines, key=lambda item: ((item.bbox[1] + item.bbox[3]) / 2, item.bbox[0])):
        center = (line.bbox[1] + line.bbox[3]) / 2
        height = line.bbox[3] - line.bbox[1]
        target = None
        for row in rows:
            row_center = sum((item.bbox[1] + item.bbox[3]) / 2 for item in row) / len(row)
            row_height = min(item.bbox[3] - item.bbox[1] for item in row)
            if abs(center - row_center) <= 0.45 * min(height, row_height):
                target = row
                break
        if target is None:
            rows.append([line])
        else:
            target.append(line)
    ordered: list[Line] = []
    for row in rows:
        row.sort(key=lambda item: item.bbox[0])
        ordered.extend(row)
    return ordered


def segment_column(lines: list[Line], page_number: int, width: float, height: float,
                   col_index: int, column_bounds, state: dict) -> list[Block]:
    if not lines:
        return []
    lines = sort_reading_order(lines)
    median_h = median_line_height(lines)
    gap_limit = max(4.0, 0.8 * median_h)
    column_left = min(line.bbox[0] for line in lines)
    blocks: list[Block] = []

    def make(kind: str, line_list: list[Line], meta: dict | None = None) -> Block:
        bbox = _union(item.bbox for item in line_list)
        text = join_text([item.text for item in line_list])
        confidence = round(sum(item.confidence for item in line_list) / len(line_list), 3)
        block_meta = dict(meta or {})
        block_meta["column"] = col_index
        if confidence < LOW_CONFIDENCE or (kind == "option" and not text.strip()):
            block_meta["low_confidence"] = True
        if any(item.confidence < 0.6 for item in line_list):
            block_meta["has_low_confidence_line"] = True
        style = {"line_height": round(statistics.median([item.bbox[3] - item.bbox[1] for item in line_list]), 1)}
        return Block(kind, bbox, text, list(line_list), confidence, block_meta, style)

    def append_line(line: Line) -> None:
        if blocks and blocks[-1].type in ("question", "option", "note", "paragraph"):
            gap = line.bbox[1] - blocks[-1].lines[-1].bbox[3]
            if blocks[-1].type in ("question", "option") or gap <= gap_limit:
                block = blocks[-1]
                block.lines.append(line)
                block.text = join_text([item.text for item in block.lines])
                block.bbox = _union([block.bbox, line.bbox])
                block.confidence = round(sum(item.confidence for item in block.lines) / len(block.lines), 3)
                if block.confidence < LOW_CONFIDENCE:
                    block.meta["low_confidence"] = True
                return
        blocks.append(make("paragraph", [line]))

    for line in lines:
        text = line.text.strip()
        if not text:
            continue
        if SECTION_RE.match(text):
            blocks.append(make("section", [line]))
            state["in_questions"] = True
            continue
        if state.get("in_questions"):
            question = match_question(text, line, column_left, state)
            if question is not None:
                number, rest = question
                state["last_question"] = number
                stem_line = Line(rest, line.bbox, line.confidence, line.source)
                blocks.append(make("question", [stem_line], {"number": number}))
                continue
            options = split_option_line(line)
            if options:
                last_question = state.get("last_question")
                for label, sub_line in options:
                    blocks.append(make("option", [sub_line], {"label": label, "question": last_question}))
                continue
        if not state.get("in_questions") and re.match(r"^\d{1,2}\s*[.．、]", text):
            blocks.append(make("note", [line]))
            continue
        append_line(line)
    return blocks


def analyze_lines(lines: list[Line], page_number: int, width: float, height: float,
                  state: dict) -> Page:
    result = Page(page_number, width, height)
    if not lines:
        return result
    footer_indices = find_footer(lines, width, height)
    result.footer = [lines[i].text for i in sorted(footer_indices)]
    remaining = [line for i, line in enumerate(lines) if i not in footer_indices]
    if not remaining:
        return result
    median_h = median_line_height(remaining)
    columns = detect_columns(remaining, width, height)
    result.columns = len(columns)
    blocks: list[Block] = []
    if len(columns) == 2:
        header_lines, body_lines = split_header(remaining, width, height, median_h)
        if header_lines:
            rows = merge_rows(header_lines)
            picked = pick_header_title(rows)
            if picked is not None:
                title, title_rows = picked
                blocks.append(Block(
                    "title", title.bbox, title.text, [title], title.confidence,
                    {"column": None},
                    {"line_height": round(title.bbox[3] - title.bbox[1], 1)},
                ))
                result.header_meta = [row.text for row in rows if row not in title_rows]
            else:
                result.header_meta = [row.text for row in rows]
        split = columns[1][0]
        for col_index in range(2):
            if col_index == 0:
                col_lines = [line for line in body_lines if (line.bbox[0] + line.bbox[2]) / 2 < split]
            else:
                col_lines = [line for line in body_lines if (line.bbox[0] + line.bbox[2]) / 2 >= split]
            blocks.extend(segment_column(col_lines, page_number, width, height, col_index, columns[col_index], state))
    else:
        title = detect_title_line(remaining, width, height, median_h) if page_number == 1 else None
        if title is not None:
            blocks.append(Block(
                "title", title.bbox, title.text, [title], title.confidence,
                {"column": None},
                {"line_height": round(title.bbox[3] - title.bbox[1], 1)},
            ))
            remaining = [line for line in remaining if line is not title]
        blocks.extend(segment_column(remaining, page_number, width, height, 0, columns[0], state))
    result.blocks = blocks
    return result


def analyze_page(page, page_number: int, scanner: Scanner, dpi: int, ocr: str, state: dict,
                 lines: list[Line] | None = None) -> Page:
    width, height = page.get_size()
    if lines is None:
        lines = extract_lines(page, scanner, dpi, ocr)
    return analyze_lines(lines, page_number, width, height, state)


def build_document(input_path, dpi: int = 216, ocr: str = "auto", on_progress=None,
                   *, engine: str = "rules", llm_client=None, assets_dir=None,
                   should_cancel=None) -> Document:
    from ..project import ConversionCancelled

    scanner = Scanner()
    state = {"in_questions": False, "last_question": None}
    pages: list[Page] = []
    warnings: list[str] = []
    if engine == "llm":
        from .llm_analyze import analyze_page_with_llm

        if llm_client is None:
            raise ValueError("LLM 引擎需要提供 llm_client")
        if assets_dir is not None:
            assets_dir = Path(assets_dir)
    with pdfium.PdfDocument(str(input_path)) as document:
        document.init_forms()
        total = len(document)
        if total == 0:
            raise ValueError("PDF 没有页面")
        if on_progress is not None:
            on_progress(0, total)
        for index in range(total):
            if should_cancel is not None and should_cancel():
                raise ConversionCancelled("已取消转换")
            with closing(document[index]) as page:
                width, height = page.get_size()
                lines = extract_lines(page, scanner, dpi, ocr)
                if should_cancel is not None and should_cancel():
                    raise ConversionCancelled("已取消转换")
                if engine == "llm":
                    try:
                        pages.append(analyze_page_with_llm(
                            page, index + 1, lines, width, height, llm_client, assets_dir
                        ))
                    except Exception as error:  # noqa: BLE001 - fall back to deterministic layout
                        warnings.append(f"第 {index + 1} 页 LLM 分析失败，已回退规则引擎：{error}")
                        pages.append(analyze_lines(lines, index + 1, width, height, state))
                else:
                    pages.append(analyze_lines(lines, index + 1, width, height, state))
            if on_progress is not None:
                on_progress(index + 1, total)
    if pages:
        first_title = next((block for block in pages[0].blocks if block.type == "title"), None)
        if first_title is not None:
            for page in pages[1:]:
                kept = []
                for block in page.blocks:
                    if block.type == "title" and difflib.SequenceMatcher(
                        None, block.text, first_title.text
                    ).ratio() >= 0.7:
                        page.header_meta.append(block.text)
                    else:
                        kept.append(block)
                page.blocks = kept
    meta = {
        "engine": "pdf2tex semantic/llm" if engine == "llm" else "pdf2tex semantic",
        "version": __version__, "dpi": dpi, "ocr": ocr,
    }
    if warnings:
        meta["warnings"] = warnings
    if engine == "llm" and llm_client is not None:
        meta["llm"] = {"model": llm_client.config.model, "base_url": llm_client.config.base_url}
    return Document(source=str(input_path), pages=pages, meta=meta)
