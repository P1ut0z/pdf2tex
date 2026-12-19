"""Run the semantic reconstruction pipeline and write its project files."""
from __future__ import annotations

import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from .latex import generate_latex
from .layout import build_document
from .verify import compare_pages, compile_latex, pdf_page_count


def convert_semantic(input_path: Path, output: Path, dpi: int = 216, ocr: str = "auto",
                     *, verify: bool = True, on_progress=None, engine: str = "rules",
                     llm_config=None, should_cancel=None) -> dict:
    if not input_path.is_file():
        raise ValueError(f"找不到输入文件：{input_path}")
    if output.exists():
        raise ValueError(f"输出路径已存在，请指定新目录：{output}")
    llm_client = None
    if engine == "llm":
        from ..llm import LLMClient, resolve_config

        config = llm_config or resolve_config()
        llm_client = LLMClient(config)
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent, prefix=".pdf2tex-sem-") as temp:
        root = Path(temp) / "project"
        root.mkdir()
        assets_dir = root / "assets"
        document = build_document(
            input_path, dpi=dpi, ocr=ocr, on_progress=on_progress,
            engine=engine, llm_client=llm_client, assets_dir=assets_dir,
            should_cancel=should_cancel,
        )
        document.save(root / "document.json")
        tex_path = root / "semantic.tex"
        figure_scale = 1.0
        compact = False
        tex_path.write_text(
            generate_latex(document, figure_scale=figure_scale, compact=compact), encoding="utf-8"
        )
        quality: dict = {"engine": engine, "document": document.summary(), "verify": verify}
        if document.meta.get("warnings"):
            quality["warnings"] = document.meta["warnings"]
        if llm_client is not None:
            quality["llm"] = {
                "model": llm_client.config.model,
                "base_url": llm_client.config.base_url,
                "usage": dict(llm_client.usage),
            }
        if verify:
            compile_result = compile_latex(tex_path)
            pdf_path = tex_path.with_suffix(".pdf")
            passes = 1
            while compile_result.get("ok") and pdf_path.exists():
                pages = pdf_page_count(pdf_path)
                if pages <= len(document.pages):
                    break
                if figure_scale > 0.37:
                    figure_scale = round(figure_scale * 0.78, 3)
                elif not compact:
                    compact = True
                elif figure_scale > 0.29:
                    figure_scale = round(figure_scale * 0.8, 3)
                else:
                    break
                passes += 1
                tex_path.write_text(
                    generate_latex(document, figure_scale=figure_scale, compact=compact), encoding="utf-8"
                )
                compile_result = compile_latex(tex_path)
            quality["layout"] = {
                "figure_scale": figure_scale,
                "compact": compact,
                "compile_passes": passes,
                "pages_target": len(document.pages),
                "pages_generated": pdf_page_count(pdf_path) if pdf_path.exists() else 0,
            }
            quality["compile"] = compile_result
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
            "quality.json 记录编译、逐页版面比对指标；使用 LLM 时还包含模型与 token 用量。\n"
            "preview/ 存放原页、生成页和差异图；assets/ 存放从原页裁剪的图形。\n"
            "公式块用 \\[ ... \\]，表格块生成 tabular，图形块用 \\includegraphics 引用 assets/ 中的图片。\n"
            "低置信内容在 semantic.tex 行尾以 low-confidence 注释标出。\n",
            encoding="utf-8",
        )
        summary = document.summary()
        print(
            f"语义重建：{summary['pages']} 页，块统计 {summary['blocks']}，低置信块 {summary['low_confidence_blocks']}",
            file=sys.stderr,
        )
        root.rename(output)
    return quality
