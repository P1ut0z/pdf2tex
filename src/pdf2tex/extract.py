"""Read digital glyphs in display coordinates and supplement image content with OCR."""
from __future__ import annotations

import ctypes
import math
import unicodedata
from contextlib import closing
from dataclasses import dataclass
from functools import lru_cache

import numpy as np
from pypdfium2 import raw


@dataclass(frozen=True)
class Box:
    left: int
    top: int
    right: int
    bottom: int

    @property
    def width(self):
        return max(0, self.right - self.left)

    @property
    def height(self):
        return max(0, self.bottom - self.top)

    def intersect(self, other):
        return Box(max(self.left, other.left), max(self.top, other.top),
                   min(self.right, other.right), min(self.bottom, other.bottom))

    def union(self, other):
        return Box(min(self.left, other.left), min(self.top, other.top),
                   max(self.right, other.right), max(self.bottom, other.bottom))


@dataclass
class Line:
    text: str
    box: Box
    confidence: float | None = None
    horizontal: bool = True
    angle: float = 0.0
    face: str = ""


@lru_cache(maxsize=256)
def font_commands(name, flags, weight):
    name = name.lower()
    if flags & 1 or "courier" in name or "mono" in name:
        face = r"\ttfamily"
    elif any(word in name for word in ("sans", "arial", "helvetica", "hei")):
        face = r"\sffamily"
    else:
        face = ""
    if weight >= 600 or "bold" in name or "black" in name:
        face += r"\bfseries"
    if flags & 64 or "italic" in name or "oblique" in name:
        face += r"\itshape"
    return face


def native_lines(page, bitmap):
    coords = bitmap.get_posconv(page)
    frame = Box(0, 0, bitmap.width, bitmap.height)
    result = []
    page_rotation = page.get_rotation()
    chars = []
    bounds = None
    last = None
    advance_bounds = None
    direction = 0.0
    face = ""
    font_name = ctypes.create_string_buffer(256)
    flags = ctypes.c_int()

    def flush():
        nonlocal bounds, last, advance_bounds
        if bounds and chars:
            result.append(Line("".join(chars).strip(), bounds, angle=direction, face=face))
        chars.clear()
        bounds = last = advance_bounds = None

    with closing(page.get_textpage()) as textpage:
        for index in range(textpage.count_chars()):
            code = raw.FPDFText_GetUnicode(textpage, index)
            if code <= 0 or code > 0x10FFFF:
                continue
            char = chr(code)
            if char in "\r\n":
                flush()
                continue
            if char.isspace():
                if chars and chars[-1] != " ":
                    chars.append(" ")
                continue
            if unicodedata.category(char).startswith("C") or char == "\ufffd":
                continue
            x0, y0, x1, y1 = textpage.get_charbox(index)
            ax, ay = coords.to_bitmap(x0, y0)
            bx, by = coords.to_bitmap(x1, y1)
            box = Box(min(ax, bx), min(ay, by), max(ax, bx), max(ay, by)).intersect(frame)
            if not (box.width and box.height):
                continue
            angle = math.degrees(raw.FPDFText_GetCharAngle(textpage, index)) - page_rotation
            angle = round((angle + 180) % 360 - 180, 2)
            # Group in the writing direction, even when the PDF viewer rotates the page.
            if angle:
                rad = math.radians(angle)
                cos, sin = math.cos(rad), math.sin(rad)
                corners = [(x * cos - y * sin, x * sin + y * cos)
                           for x in (box.left, box.right) for y in (box.top, box.bottom)]
                u, v = zip(*corners)
                along = Box(round(min(u)), round(min(v)), round(max(u)), round(max(v)))
            else:
                along = box
            length = raw.FPDFText_GetFontInfo(textpage, index, font_name, len(font_name), flags)
            name = font_name.value.decode("ascii", errors="ignore") if 0 < length <= len(font_name) else ""
            style = font_commands(name, flags.value, raw.FPDFText_GetFontWeight(textpage, index))
            if last:
                size = max(advance_bounds.height, along.height)
                separate = (style != face or angle != direction or along.left < last.left - size / 3 or
                            along.left - last.right > size * 1.8 or
                            along.top >= advance_bounds.bottom or advance_bounds.top >= along.bottom)
                if separate:
                    flush()
            chars.append(char)
            direction = angle
            face = style
            bounds = bounds.union(box) if bounds else box
            advance_bounds = advance_bounds.union(along) if advance_bounds else along
            last = along
        flush()
    return result


def has_scan_region(page):
    # Account for a native page number or caption on an otherwise scanned page.
    # For images inside forms their local bounds may use a different coordinate space.
    width, height = page.get_size()
    for obj in page.get_objects(filter=[raw.FPDF_PAGEOBJ_IMAGE]):
        if obj.level:
            return True
        x0, y0, x1, y1 = obj.get_bounds()
        if (x1 - x0) * (y1 - y0) >= width * height * 0.035:
            return True
    return False


class Scanner:
    def __init__(self):
        self.engine = None

    def read(self, image, digital):
        from rapidocr_onnxruntime import RapidOCR

        if self.engine is None:
            self.engine = RapidOCR(intra_op_num_threads=4, inter_op_num_threads=1,
                                   det_limit_side_len=1700, det_limit_type="max",
                                   max_side_len=2600)
        rows, _ = self.engine(image)
        frame = Box(0, 0, *image.size)
        lines = []
        for quad, text, score in rows or ():
            x, y = zip(*quad)
            box = Box(math.floor(min(x)), math.floor(min(y)),
                      math.ceil(max(x)), math.ceil(max(y))).intersect(frame)
            if not text.strip() or not box.width or not box.height:
                continue
            # Native and OCR line breaks need not agree. Measure coverage of the
            # smaller box so a native run isn't duplicated by a longer OCR line.
            duplicate = False
            for line in digital:
                overlap = box.intersect(line.box)
                smaller = min(box.width * box.height, line.box.width * line.box.height)
                if overlap.width * overlap.height > smaller * 0.55:
                    duplicate = True
                    break
            if not duplicate:
                tilt = abs(y[1] - y[0]) / max(abs(x[1] - x[0]), 1)
                lines.append(Line(text.strip(), box, float(score), tilt < 0.15 and box.width > box.height * 0.65))
        return lines


@dataclass
class Style:
    box: Box
    paper: str
    ink: str
    typeset: bool


def style_line(line, pixels):
    """Sample paper and ink locally. Keep difficult OCR artwork in the default output."""
    box = line.box
    pad = 2
    height, width, _ = pixels.shape
    x0, y0 = max(0, box.left - pad), max(0, box.top - pad)
    x1, y1 = min(width, box.right + pad), min(height, box.bottom + pad)
    crop = pixels[y0:y1, x0:x1].astype(np.int16)
    edges = np.concatenate((crop[0], crop[-1], crop[:, 0], crop[:, -1]))
    paper = np.median(edges, axis=0)
    distance = np.abs(crop - paper).max(axis=2)
    contrast = max(28, float(np.percentile(distance, 97)) * 0.26)
    ink_y, ink_x = np.where(distance > contrast)
    ink = np.array([0, 0, 0])
    if len(ink_x):
        if line.confidence is not None:
            box = Box(x0 + int(ink_x.min()), y0 + int(ink_y.min()),
                      x0 + int(ink_x.max()) + 1, y0 + int(ink_y.max()) + 1)
        marks = crop[ink_y, ink_x]
        strongest = distance[ink_y, ink_x] >= np.percentile(distance[ink_y, ink_x], 65)
        ink = np.median(marks[strongest], axis=0)
    plain = np.mean(np.abs(edges - paper).max(axis=1) < 34) > 0.72
    typeset = line.confidence is None or (line.confidence >= 0.88 and line.horizontal and plain and len(ink_x) > 0)

    def rgb(color):
        return "".join(f"{round(v):02X}" for v in color)

    return Style(box, rgb(paper), rgb(ink), typeset)
