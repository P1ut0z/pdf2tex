"""Structured document model shared by layout analysis, LaTeX generation and verification."""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path


@dataclass
class Line:
    text: str
    bbox: tuple[float, float, float, float]
    confidence: float = 1.0
    source: str = "ocr"

    def to_dict(self) -> dict:
        return {
            "text": self.text,
            "bbox": [round(v, 2) for v in self.bbox],
            "confidence": round(self.confidence, 3),
            "source": self.source,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "Line":
        return cls(
            text=data["text"],
            bbox=tuple(data["bbox"]),
            confidence=data.get("confidence", 1.0),
            source=data.get("source", "ocr"),
        )


@dataclass
class Block:
    type: str
    bbox: tuple[float, float, float, float]
    text: str = ""
    lines: list[Line] = field(default_factory=list)
    confidence: float = 1.0
    meta: dict = field(default_factory=dict)
    style: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "type": self.type,
            "bbox": [round(v, 2) for v in self.bbox],
            "text": self.text,
            "confidence": round(self.confidence, 3),
            "meta": self.meta,
            "style": self.style,
            "lines": [line.to_dict() for line in self.lines],
        }

    @classmethod
    def from_dict(cls, data: dict) -> "Block":
        return cls(
            type=data["type"],
            bbox=tuple(data["bbox"]),
            text=data.get("text", ""),
            lines=[Line.from_dict(item) for item in data.get("lines", [])],
            confidence=data.get("confidence", 1.0),
            meta=data.get("meta", {}),
            style=data.get("style", {}),
        )


@dataclass
class Page:
    number: int
    width: float
    height: float
    columns: int = 1
    blocks: list[Block] = field(default_factory=list)
    footer: list[str] = field(default_factory=list)
    header_meta: list[str] = field(default_factory=list)

    def text(self) -> str:
        return "".join(block.text for block in self.blocks)

    def to_dict(self) -> dict:
        return {
            "number": self.number,
            "width": round(self.width, 2),
            "height": round(self.height, 2),
            "columns": self.columns,
            "footer": self.footer,
            "header_meta": self.header_meta,
            "blocks": [block.to_dict() for block in self.blocks],
        }

    @classmethod
    def from_dict(cls, data: dict) -> "Page":
        return cls(
            number=data["number"],
            width=data["width"],
            height=data["height"],
            columns=data.get("columns", 1),
            blocks=[Block.from_dict(item) for item in data.get("blocks", [])],
            footer=data.get("footer", []),
            header_meta=data.get("header_meta", []),
        )


@dataclass
class Document:
    source: str
    pages: list[Page] = field(default_factory=list)
    meta: dict = field(default_factory=dict)

    def text(self) -> str:
        return "".join(page.text() for page in self.pages)

    def to_dict(self) -> dict:
        return {
            "source": self.source,
            "meta": self.meta,
            "pages": [page.to_dict() for page in self.pages],
        }

    @classmethod
    def from_dict(cls, data: dict) -> "Document":
        return cls(
            source=data.get("source", ""),
            pages=[Page.from_dict(item) for item in data.get("pages", [])],
            meta=data.get("meta", {}),
        )

    def save(self, path: Path) -> None:
        path.write_text(json.dumps(self.to_dict(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    @classmethod
    def load(cls, path: Path) -> "Document":
        return cls.from_dict(json.loads(path.read_text(encoding="utf-8")))

    def summary(self) -> dict:
        counts: dict[str, int] = {}
        low_confidence = 0
        for page in self.pages:
            for block in page.blocks:
                counts[block.type] = counts.get(block.type, 0) + 1
                if block.meta.get("low_confidence"):
                    low_confidence += 1
        return {"pages": len(self.pages), "blocks": counts, "low_confidence_blocks": low_confidence}
