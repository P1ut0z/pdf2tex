"""Run the semantic reconstruction pipeline and write its project files."""
from __future__ import annotations

import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from .latex import generate_latex
from .layout import build_document
from .verify import compare_pages, compile_latex


def convert_semantic(input_path: Path, output: Path, dpi: int = 216, ocr: str = "auto",
                     *, verify: bool = True, on_progress=None) -> dict:
    if not input_path.is_file():
        raise ValueError(f"找不到输入文件：{input_path}")
    if output.exists():
        raise ValueError(f"输出路径已存在，请指定新目录：{output}")
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent, prefix=".pdf2tex-sem-") as temp:
        root = Path(temp) / "project"
        root.mkdir()
        document = build_document(input_path, dpi=dpi, ocr=ocr, on_progress=on_progress)
        document.save(root / "document.json")
        tex_path = root / "semantic.tex"
        tex_path.write_text(generate_latex(document), encoding="utf-8")
        quality: dict = {"document": document.summary(), "verify": verify}
        if verify:
            compile_result = compile_latex(tex_path)
            quality["compile"] = compile_result
            pdf_path = tex_path.with_suffix(".pdf")
            if compile_result.get("ok") and pdf_path.exists():
                quality["comparison"] = compare_pages(
                    input_path, pdf_path, document, preview_dir=root / "preview"
                )
            for suffix in (".aux", ".log", ".out"):
                candidate = tex_path.with_suffix(suffix)
                if candidate.exists():
                    candidate.unlink()
        (root / "quality.json").write_text(
            json.dumps(quality, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        (root / "使用说明.txt").write_text(
            "semantic.tex 是语义重建的 XeLaTeX 正文，编辑后用 xelatex semantic.tex 编译。\n"
            "document.json 是结构化文档模型（页面、分栏、块、行坐标与置信度）。\n"
            "quality.json 记录编译与逐页版面比对指标，preview/ 存放原页、生成页和差异图。\n"
            "当前为实验性语义模式：公式、图形、表格尚未语义化；低置信内容在 semantic.tex 行尾以 low-confidence 注释标出。\n",
            encoding="utf-8",
        )
        summary = document.summary()
        print(
            f"语义重建：{summary['pages']} 页，块统计 {summary['blocks']}，低置信块 {summary['low_confidence_blocks']}",
            file=sys.stderr,
        )
        root.rename(output)
    return quality
