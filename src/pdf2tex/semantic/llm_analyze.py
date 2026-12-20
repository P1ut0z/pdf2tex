"""LLM-backed page understanding: page image + OCR lines -> semantic IR blocks."""
from __future__ import annotations

import math
import re
import statistics
import unicodedata
from contextlib import closing
from pathlib import Path

from ..llm import LLMClient, LLMError, encode_image
from .ir import Block, Line, Page
from .layout import clean_text, sort_reading_order

SYSTEM_PROMPT = (
    "你是试卷版面理解与 LaTeX 重建助手。只输出一个合法 JSON 对象，"
    "不要输出解释、Markdown 或代码块。"
)

USER_TEMPLATE = """请理解这一页试卷的版面与语义，输出一个 JSON 对象。

这是第 <<PAGE>> 页，页面尺寸：宽 <<W>> pt，高 <<H>> pt（坐标原点在页面左上角）。
OCR 行（编号 + [x0,y0,x1,y1] + 文本，仅供参考，可能有错字、漏字，请结合页面图像核对）：
<<OCR>>

输出 JSON 结构：
{
  "columns": 1 或 2,
  "header_meta": ["页眉、班级、姓名、学号、分值等辅助信息"],
  "footer": ["页脚、页码、水印"],
  "blocks": [
    {
      "type": "title|section|note|question|option|paragraph|formula|table|figure",
      "bbox": [x0, y0, x1, y1],
      "text": "文字内容，行内公式写成 $...$",
      "latex": "仅 formula 块需要：不带定界符的 LaTeX 公式",
      "meta": {"number": 1, "label": "A", "caption": "仅填原图印有的图注，无则留空", "rows": [["表头1","表头2"],["a","b"]]},
      "confidence": 0.0 到 1.0
    }
  ]
}

规则：
1. 页面最上方的试卷标题、专题名、大标题作为 title 块，不要放进 header_meta；header_meta 只放班级、姓名、学号、分值、页眉辅助文字。
2. blocks 按阅读顺序排列（双栏先左栏后右栏）；每个块给出页面坐标 bbox。
3. 合并被断行的句子成完整段落；修正明显 OCR 错字，但不要编造或省略内容；中文正文统一使用中文全角标点（，。；：），不要把顿号或逗号放进 $...$ 数学模式内。
4. 大题标题（如“一、选择题”）用 section；考生须知、注意事项用 note。
5. 题号、题干、选项要拆分：question 的 meta.number 为题号，text 不要重复题号；option 的 meta.label 为 A/B/C/D 等选项字母，meta.question 为所属题号，text 不要重复选项标号。
6. 行内数学公式写成 $...$（如 $F_{N1}$）；独立公式用 type=formula，latex 字段写 LaTeX（如 \\frac{1}{2}），text 可留空。
7. 表格用 type=table，meta.rows 为二维数组（第一行为表头），单元格可含 $...$。
8. 图形、示意图、坐标系、实验装置等用 type=figure，紧跟所属题干后输出，bbox 框出图形区域；meta.caption 仅在原图下方确实印有图注（如“甲”“乙”“图1”）时填写，没有印图注时必须留空字符串 ""，严禁自行编造“示意图”“题1图”“题7配图”等描述。
9. 页眉、页脚、页码、水印放入 header_meta / footer，不要放进 blocks。
10. 不确定的地方降低 confidence，不要省略内容。
"""

ALLOWED_TYPES = {
    "title", "section", "note", "question", "option",
    "paragraph", "formula", "table", "figure",
}
TYPE_ALIASES = {
    "heading": "section", "subheading": "section", "subtitle": "section",
    "instructions": "note", "notice": "note", "text": "paragraph",
    "math": "formula", "equation": "formula", "display_formula": "formula",
    "image": "figure", "diagram": "figure",
}
OPTION_PREFIX_RE = re.compile(
    r"^\s*(?:[\[\(（【［]\s*([A-FＡ-Ｆ])\s*[\]\)）】］]|([A-FＡ-Ｆ])\s*[.．、,，:：])\s*"
)
QUESTION_PREFIX_RE = re.compile(r"^\s*(\d{1,2})\s*[.．、,，:：]\s*")
HEADER_HINT_RE = re.compile(r"班级|姓名|学号|分值|座位号|考号|作业ID|\[\d\]|^[\d\s\-]+$")
CJK_RE = re.compile(r"[\u4e00-\u9fff]")
FIGURE_REF_RE = re.compile(r"如图|图[甲乙丙丁\d]|下图|上图|右图|左图")
HALLUCINATED_CAPTION_RE = re.compile(
    r"^(?:第?\s*\d+\s*题|题\s*\d+)\s*(?:配图|插图|示意图|图)(?:\s*[\(（][^\)）]*[\)）])?$"
)
GENERIC_CAPTION_SUFFIX_RE = re.compile(r"(?:示意图|受力图|装置图|模型图|配图|插图)$")


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _normalize_label(label) -> str:
    label = unicodedata.normalize("NFKC", str(label or "")).strip().upper()
    return label if label in "ABCDEF" else ""


def _sanitize_caption(caption: str, lines: list[Line]) -> str:
    """Drop fabricated captions (e.g. '题7配图', '老虎车示意图') absent from the page."""
    cleaned = clean_text(caption)
    if not cleaned:
        return ""
    if HALLUCINATED_CAPTION_RE.match(cleaned) or GENERIC_CAPTION_SUFFIX_RE.search(cleaned):
        joined = "".join(re.sub(r"\s+", "", line.text) for line in lines)
        compact = re.sub(r"\s+", "", cleaned)
        if compact not in joined:
            return ""
    return cleaned


def _safe_bbox(value, width: float, height: float):
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        return None
    try:
        x0, y0, x1, y1 = (float(item) for item in value)
    except (TypeError, ValueError):
        return None
    if x1 < x0:
        x0, x1 = x1, x0
    if y1 < y0:
        y0, y1 = y1, y0
    x0 = _clamp(x0, 0.0, width)
    x1 = _clamp(x1, 0.0, width)
    y0 = _clamp(y0, 0.0, height)
    y1 = _clamp(y1, 0.0, height)
    if x1 - x0 < 1.0 or y1 - y0 < 1.0:
        return None
    return (x0, y0, x1, y1)


def _union(boxes) -> tuple[float, float, float, float]:
    boxes = list(boxes)
    return (
        min(b[0] for b in boxes),
        min(b[1] for b in boxes),
        max(b[2] for b in boxes),
        max(b[3] for b in boxes),
    )


def _lines_for_bbox(lines: list[Line], bbox) -> list[Line]:
    matched = []
    for line in lines:
        x0 = max(line.bbox[0], bbox[0])
        y0 = max(line.bbox[1], bbox[1])
        x1 = min(line.bbox[2], bbox[2])
        y1 = min(line.bbox[3], bbox[3])
        if x1 <= x0 or y1 <= y0:
            continue
        area = max(1e-6, (line.bbox[2] - line.bbox[0]) * (line.bbox[3] - line.bbox[1]))
        overlap = (x1 - x0) * (y1 - y0)
        cx = (line.bbox[0] + line.bbox[2]) / 2
        cy = (line.bbox[1] + line.bbox[3]) / 2
        inside = bbox[0] <= cx <= bbox[2] and bbox[1] <= cy <= bbox[3]
        if inside or overlap / area >= 0.35:
            matched.append(line)
    return matched


def _infer_bbox_from_text(lines: list[Line], text: str):
    if not text:
        return None
    matches = []
    for line in lines:
        snippet = line.text.strip()
        if len(snippet) >= 3 and (snippet in text or text[:6] in snippet):
            matches.append(line.bbox)
    return _union(matches) if matches else None


def _merge_regions(regions: list[tuple], gap_x: float = 10.0) -> list[tuple]:
    regions = [list(item) for item in regions]
    changed = True
    while changed:
        changed = False
        merged_list = []
        while regions:
            ax0, ay0, ax1, ay1, aink = regions.pop(0)
            merged = True
            while merged:
                merged = False
                for index, (bx0, by0, bx1, by1, bink) in enumerate(regions):
                    dx = max(bx0 - ax1, ax0 - bx1, 0.0)
                    overlap_y = min(ay1, by1) - max(ay0, by0)
                    if dx <= gap_x and overlap_y > 0.5 * min(ay1 - ay0, by1 - by0):
                        ax0, ay0 = min(ax0, bx0), min(ay0, by0)
                        ax1, ay1 = max(ax1, bx1), max(ay1, by1)
                        aink += bink
                        regions.pop(index)
                        merged = True
                        changed = True
                        break
            merged_list.append((ax0, ay0, ax1, ay1, aink))
        regions = merged_list
    return regions


def _split_vertical(mask, box, sx: float, sy: float, min_gap_pt: float = 7.0,
                    min_height_pt: float = 18.0) -> list[tuple]:
    import numpy as np

    x0, y0, x1, y1 = box
    px0, py0 = max(0, int(x0 * sx)), max(0, int(y0 * sy))
    px1, py1 = min(mask.shape[1], int(x1 * sx)), min(mask.shape[0], int(y1 * sy))
    sub = mask[py0:py1, px0:px1]
    if sub.size == 0:
        return []
    rows = sub.sum(axis=1)
    peak = rows.max()
    if peak <= 0:
        return []
    threshold = max(2, 0.01 * peak)
    min_gap = int(min_gap_pt * sy)
    segments = []
    start = 0
    blank_start = None
    for index, value in enumerate(rows):
        if value <= threshold:
            if blank_start is None:
                blank_start = index
        else:
            if blank_start is not None and index - blank_start >= min_gap:
                segments.append((start, blank_start))
                start = index
            blank_start = None
    segments.append((start, len(rows)))
    pieces = []
    for top, bottom in segments:
        if (bottom - top) / sy < min_height_pt:
            continue
        segment = sub[top:bottom]
        cols = np.nonzero(segment.sum(axis=0))[0]
        if len(cols) == 0:
            continue
        cx0 = px0 + int(cols[0])
        cx1 = px0 + int(cols[-1]) + 1
        pieces.append((cx0 / sx, (py0 + top) / sy, cx1 / sx, (py0 + bottom) / sy, int(segment.sum())))
    return pieces


def detect_figure_regions(image, lines: list[Line], width: float, height: float) -> list[tuple]:
    """Find non-text ink regions (diagrams, photos, charts) on a rendered page."""
    try:
        import cv2
        import numpy as np
    except Exception:
        return []
    array = np.asarray(image)
    gray = 0.299 * array[:, :, 0] + 0.587 * array[:, :, 1] + 0.114 * array[:, :, 2]
    saturation = array.max(axis=2).astype(np.int16) - array.min(axis=2).astype(np.int16)
    # Capture both monochrome ink and colored diagrams/arrows while ignoring light paper noise.
    mask = ((gray < 180) | ((gray < 230) & (saturation > 35))).astype(np.uint8) * 255
    sx, sy = image.width / width, image.height / height
    for line in lines:
        line_height = (line.bbox[3] - line.bbox[1]) * sy
        pad_x = max(2, int(0.15 * line_height))
        pad_y = max(2, int(0.20 * line_height))
        x0 = max(0, int(line.bbox[0] * sx) - pad_x)
        x1 = min(image.width, int(line.bbox[2] * sx) + pad_x)
        y0 = max(0, int(line.bbox[1] * sy) - pad_y)
        y1 = min(image.height, int(line.bbox[3] * sy) + pad_y)
        mask[y0:y1, x0:x1] = 0
    closed = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (1, 17)))
    vertical = cv2.morphologyEx(
        closed, cv2.MORPH_OPEN,
        cv2.getStructuringElement(cv2.MORPH_RECT, (1, max(30, int(0.22 * image.height)))),
    )
    horizontal = cv2.morphologyEx(
        mask, cv2.MORPH_OPEN,
        cv2.getStructuringElement(cv2.MORPH_RECT, (max(30, int(0.25 * image.width)), 1)),
    )
    mask = cv2.subtract(mask, cv2.bitwise_or(vertical, horizontal))
    dilated = cv2.dilate(mask, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (11, 11)), iterations=1)
    count, _, stats, _ = cv2.connectedComponentsWithStats(dilated, 8)
    components = []
    for index in range(1, count):
        x, y, box_w, box_h, _ = stats[index]
        ink = int((mask[y:y + box_h, x:x + box_w] > 0).sum())
        if ink < 60:
            continue
        width_pt, height_pt = box_w / sx, box_h / sy
        if height_pt > 0.35 * height or width_pt > 0.8 * width:
            continue
        if (height_pt > 8 * width_pt and height_pt > 0.1 * height) or (
            width_pt > 8 * height_pt and width_pt > 0.1 * width
        ):
            continue
        components.append((x / sx, y / sy, (x + box_w) / sx, (y + box_h) / sy, ink))
    pieces = []
    for box in components:
        pieces.extend(_split_vertical(mask, box[:4], sx, sy))
    regions = []
    for x0, y0, x1, y1, ink in _merge_regions(pieces):
        box_w, box_h = x1 - x0, y1 - y0
        if box_w < 18 or box_h < 18:
            continue
        if box_h > 0.5 * height or box_w > 0.95 * width:
            continue
        if y1 > 0.93 * height:
            continue
        ratio = box_w / box_h
        if ratio < 0.12 or ratio > 8:
            continue
        if ink < 250 * 255:
            continue
        regions.append((round(x0, 1), round(y0, 1), round(x1, 1), round(y1, 1)))
    regions.sort(key=lambda item: (item[1], item[0]))
    return regions


def _column_of(bbox, width: float, columns: int) -> int:
    if columns != 2:
        return 0
    center = (bbox[0] + bbox[2]) / 2
    return 0 if center < width / 2 else 1


def _box_distance(a, b) -> float:
    dx = max(b[0] - a[2], a[0] - b[2], 0.0)
    dy = max(b[1] - a[3], a[1] - b[3], 0.0)
    return math.hypot(dx, dy)


def _match_figure_regions(anchor, llm_bbox, regions: list[tuple], used: set[int],
                          width: float, columns: int) -> list[int]:
    if not regions:
        return []
    ref_box = llm_bbox or anchor
    ref_col = _column_of(ref_box, width, columns)
    scored = []
    for index, region in enumerate(regions):
        if index in used:
            continue
        if _column_of(region, width, columns) != ref_col:
            continue
        if llm_bbox is not None:
            dist = _box_distance(region, llm_bbox)
            inter_w = max(0.0, min(region[2], llm_bbox[2]) - max(region[0], llm_bbox[0]))
            inter_h = max(0.0, min(region[3], llm_bbox[3]) - max(region[1], llm_bbox[1]))
            overlap = inter_w * inter_h
            scored.append((dist, -overlap, region[1], index))
        else:
            anchor_y0, anchor_y1 = anchor[1], anchor[3]
            overlap = max(0.0, min(region[3], anchor_y1) - max(region[1], anchor_y0))
            if overlap > 0:
                distance = 0.0
            elif region[3] < anchor_y0:
                distance = anchor_y0 - region[3]
            else:
                distance = region[1] - anchor_y1
            scored.append((distance, -overlap, region[1], index))
    if not scored:
        return []
    scored.sort()
    best_distance, _, _, best_index = scored[0]
    max_dist = 90.0 if llm_bbox is not None else 120.0
    if best_distance > max_dist:
        if llm_bbox is not None and anchor is not None and anchor != llm_bbox:
            return _match_figure_regions(anchor, None, regions, used, width, columns)
        return []
    selected = [best_index]
    best = regions[best_index]
    for distance, _, _, index in scored[1:]:
        if distance > 75:
            break
        region = regions[index]
        vertical_overlap = min(region[3], best[3]) - max(region[1], best[1])
        horizontal_overlap = min(region[2], best[2]) - max(region[0], best[0])
        same_row = vertical_overlap > 0.4 * min(region[3] - region[1], best[3] - best[1])
        stacked = horizontal_overlap > 0.6 * min(region[2] - region[0], best[2] - best[0]) and vertical_overlap > 0
        if same_row or stacked:
            selected.append(index)
    return selected


def _crop_figure(image, bbox, width: float, height: float, path: Path) -> bool:
    scale_x = image.width / width
    scale_y = image.height / height
    pad = 4
    x0 = max(0, int(math.floor(bbox[0] * scale_x)) - pad)
    y0 = max(0, int(math.floor(bbox[1] * scale_y)) - pad)
    x1 = min(image.width, int(math.ceil(bbox[2] * scale_x)) + pad)
    y1 = min(image.height, int(math.ceil(bbox[3] * scale_y)) + pad)
    if x1 - x0 < 12 or y1 - y0 < 12:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    image.crop((x0, y0, x1, y1)).save(path, format="PNG")
    return True


def _clean_formula(value: str) -> str:
    text = (value or "").strip()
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


def _normalize_rows(value) -> list[list[str]]:
    if not isinstance(value, list):
        return []
    rows: list[list[str]] = []
    for row in value:
        if isinstance(row, dict):
            row = list(row.values())
        if not isinstance(row, (list, tuple)):
            continue
        rows.append([clean_text(str(cell)) for cell in row])
    width = max((len(row) for row in rows), default=0)
    if width == 0:
        return []
    return [row + [""] * (width - len(row)) for row in rows]


def _promote_header_title(page: Page, lines: list[Line], width: float, height: float) -> None:
    """If the model put the worksheet title in header_meta, promote it to a title block."""
    if page.number != 1 or any(block.type == "title" for block in page.blocks):
        return
    for index, item in enumerate(list(page.header_meta)):
        text = clean_text(item)
        if len(CJK_RE.findall(text)) < 4 or HEADER_HINT_RE.search(text):
            continue
        bbox = _infer_bbox_from_text(lines, text)
        if bbox is None:
            bbox = (0.0, 10.0, width, min(height, 60.0))
        matched = _lines_for_bbox(lines, bbox)
        page.blocks.insert(0, Block(
            "title", bbox, text, matched, 0.9,
            {"column": None, "source": "llm", "promoted": True},
            {"line_height": round(bbox[3] - bbox[1], 1)},
        ))
        page.header_meta.pop(index)
        return


def analyze_page_with_llm(page, page_number: int, lines: list[Line], width: float, height: float,
                          client: LLMClient, assets_dir: Path | None = None) -> Page:
    scale = min(216 / 72, 4200 / max(width, height))
    with closing(page.render(scale=scale, draw_annots=True)) as bitmap:
        full_image = bitmap.to_pil().convert("RGB")

    figure_regions = detect_figure_regions(full_image, lines, width, height) if assets_dir is not None else []
    ordered = sort_reading_order(lines)
    ocr_text = "\n".join(
        f"{index + 1}. [{line.bbox[0]:.0f},{line.bbox[1]:.0f},{line.bbox[2]:.0f},{line.bbox[3]:.0f}] {line.text}"
        for index, line in enumerate(ordered)
    ) or "（本页没有 OCR 文字）"
    prompt = (
        USER_TEMPLATE
        .replace("<<PAGE>>", str(page_number))
        .replace("<<W>>", f"{width:.1f}")
        .replace("<<H>>", f"{height:.1f}")
        .replace("<<OCR>>", ocr_text)
    )
    if client.vision_supported:
        user_content: str | list[dict] = [
            {"type": "text", "text": prompt},
            {"type": "image_url", "image_url": {
                "url": encode_image(full_image, client.config.max_image_side, client.config.image_quality)
            }},
        ]
    else:
        if figure_regions:
            region_lines = "\n".join(
                f"F{index + 1}. [{box[0]:.0f},{box[1]:.0f},{box[2]:.0f},{box[3]:.0f}]"
                for index, box in enumerate(figure_regions)
            )
            prompt = (
                f"{prompt}\n当前模型为纯文本模式（未附页面图像），请根据 OCR 行坐标与以下检测到的图形区域还原结构：\n"
                f"{region_lines}\n"
                "如需在对应题目附近插入插图，请输出 type=\"figure\" 并填写对应的 bbox。\n"
            )
        user_content = prompt
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": user_content},
    ]
    data = client.chat_json(messages)
    if not isinstance(data, dict):
        raise LLMError("LLM 返回的顶层结构不是 JSON 对象")
    raw_blocks = data.get("blocks")
    if not isinstance(raw_blocks, list) or not raw_blocks:
        raise LLMError("LLM 没有返回任何 blocks")

    try:
        columns = int(data.get("columns") or 1)
    except (TypeError, ValueError):
        columns = 1
    columns = 2 if columns >= 2 else 1
    result = Page(page_number, width, height, columns=columns)
    result.header_meta = [clean_text(str(item)) for item in (data.get("header_meta") or []) if str(item).strip()]
    result.footer = [clean_text(str(item)) for item in (data.get("footer") or []) if str(item).strip()]

    figure_count = 0
    used_regions: set[int] = set()
    last_anchor = None
    for raw in raw_blocks:
        if not isinstance(raw, dict):
            continue
        kind = str(raw.get("type") or "paragraph").strip().lower()
        kind = TYPE_ALIASES.get(kind, kind)
        if kind not in ALLOWED_TYPES:
            kind = "paragraph"
        text = clean_text(str(raw.get("text") or ""))
        meta = raw.get("meta") if isinstance(raw.get("meta"), dict) else {}
        meta = dict(meta)
        meta["source"] = "llm"
        bbox = _safe_bbox(raw.get("bbox"), width, height)
        if bbox is None:
            bbox = _infer_bbox_from_text(lines, text)
        if bbox is None:
            if kind in ("table", "formula") or (kind != "figure" and not text):
                continue

        try:
            confidence = _clamp(float(raw.get("confidence", 0.9)), 0.0, 1.0)
        except (TypeError, ValueError):
            confidence = 0.9

        if kind == "question":
            number = meta.get("number")
            match = QUESTION_PREFIX_RE.match(text)
            if number is None and match:
                number = int(match.group(1))
            try:
                number = int(number) if number is not None else None
            except (TypeError, ValueError):
                number = None
            if match and (number is None or int(match.group(1)) == number):
                text = text[match.end():].strip()
            if number is not None:
                meta["number"] = number
        elif kind == "option":
            label = _normalize_label(meta.get("label"))
            match = OPTION_PREFIX_RE.match(text)
            if not label and match:
                label = _normalize_label(match.group(1) or match.group(2))
            if match:
                text = text[match.end():].strip()
            if not label:
                label = "?"
            meta["label"] = label
            try:
                if meta.get("question") is not None:
                    meta["question"] = int(meta["question"])
            except (TypeError, ValueError):
                meta.pop("question", None)
        elif kind == "formula":
            latex = _clean_formula(str(raw.get("latex") or text))
            if not latex:
                continue
            meta["latex"] = latex
            text = latex
        elif kind == "table":
            rows = _normalize_rows(meta.get("rows"))
            if not rows:
                if text:
                    kind = "paragraph"
                else:
                    continue
            else:
                meta["rows"] = rows
                text = " ".join(cell for row in rows for cell in row if cell)
        elif kind == "figure":
            caption = clean_text(str(meta.get("caption") or ""))
            if not caption and text and len(text) <= 40:
                caption = text
            caption = _sanitize_caption(caption, lines)
            meta["caption"] = caption
            text = caption
            anchor = last_anchor or bbox or (0.0, 0.0, width, height)
            selected = _match_figure_regions(anchor, bbox, figure_regions, used_regions, width, columns)
            if selected:
                bbox = _union(figure_regions[index] for index in selected)
                used_regions.update(selected)
            elif bbox is not None:
                pass
            else:
                continue
            if assets_dir is not None:
                figure_count += 1
                filename = f"fig-p{page_number}-{figure_count}.png"
                if _crop_figure(full_image, bbox, width, height, Path(assets_dir) / filename):
                    meta["image"] = f"assets/{filename}"
                else:
                    meta["image"] = ""
            else:
                meta["image"] = ""
            if not meta.get("image"):
                continue

        if not text and kind not in ("figure",):
            continue
        if confidence < 0.85:
            meta["low_confidence"] = True
        matched = _lines_for_bbox(lines, bbox)
        heights = [line.bbox[3] - line.bbox[1] for line in matched if line.bbox[3] > line.bbox[1]]
        style = {"line_height": round(statistics.median(heights), 1) if heights else 12.0}
        result.blocks.append(Block(kind, bbox, text, matched, round(confidence, 3), meta, style))
        if kind in ("question", "paragraph", "note", "section"):
            last_anchor = bbox

    # Recover figures for questions that explicitly reference a diagram ('如图') when LLM omitted them.
    if assets_dir is not None and figure_regions and len(used_regions) < len(figure_regions):
        recovered_blocks: list[Block] = []
        for idx, block in enumerate(result.blocks):
            recovered_blocks.append(block)
            if block.type != "question" or not FIGURE_REF_RE.search(block.text):
                continue
            has_figure = False
            for nxt in result.blocks[idx + 1:]:
                if nxt.type in ("question", "section", "title"):
                    break
                if nxt.type == "figure":
                    has_figure = True
                    break
            if has_figure:
                continue
            selected = _match_figure_regions(block.bbox, None, figure_regions, used_regions, width, columns)
            if not selected:
                continue
            fig_bbox = _union(figure_regions[i] for i in selected)
            figure_count += 1
            filename = f"fig-p{page_number}-{figure_count}.png"
            if _crop_figure(full_image, fig_bbox, width, height, Path(assets_dir) / filename):
                used_regions.update(selected)
                recovered_blocks.append(Block(
                    "figure", fig_bbox, "", _lines_for_bbox(lines, fig_bbox), 0.75,
                    {
                        "source": "llm", "image": f"assets/{filename}", "caption": "",
                        "recovered": True, "low_confidence": True,
                    },
                    {"line_height": 12.0},
                ))
        result.blocks = recovered_blocks

    _promote_header_title(result, lines, width, height)
    if not result.blocks:
        raise LLMError("LLM 解析后没有可用 block")
    return result
