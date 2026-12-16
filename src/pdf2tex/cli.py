"""Command-line entry point."""
import argparse
import sys
from pathlib import Path

import pypdfium2 as pdfium

from .platforms import current_platform
from .project import convert


def convert_one(source, output, dpi, ocr, mode="facsimile"):
    try:
        if mode == "semantic":
            from .semantic.pipeline import convert_semantic

            quality = convert_semantic(source, output, dpi, ocr)
        else:
            convert(source, output, dpi, ocr)
            quality = None
    except (OSError, ValueError, pdfium.PdfiumError, RuntimeError) as error:
        print(f"转换失败：{error}", file=sys.stderr)
        return 1
    if mode == "semantic":
        print(f"语义 LaTeX：{output / 'semantic.tex'}")
        compile_result = (quality or {}).get("compile", {})
        if compile_result and not compile_result.get("ok"):
            print(f"编译校验未通过：{compile_result.get('error', '未知错误')}", file=sys.stderr)
        comparison = (quality or {}).get("comparison")
        if comparison:
            print(
                f"校验结果：原始 {comparison['pages_original']} 页，生成 {comparison['pages_generated']} 页，"
                f"SSIM {comparison['overall_ssim']:.3f}，文本相似度 {comparison['overall_text_similarity']:.3f}"
            )
    else:
        print(f"可编辑的 TeX 正文：{output / 'main.tex'}")
    return 0


def interactive(dpi, ocr, mode="facsimile"):
    print("PDF 转 TeX\n粘贴 PDF 路径并按回车，输入 /exit 退出。")
    while True:
        try:
            entry = input("pdf2tex> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return 0
        if entry.casefold() in ("/exit", "exit"):
            return 0
        if not entry:
            continue
        source = current_platform().parse_path(entry)
        output = source.parent / (source.stem + "-tex")
        try:
            convert_one(source, output, dpi, ocr, mode)
        except KeyboardInterrupt:
            print("\n已取消本次转换。")


def main(argv=None):
    parser = argparse.ArgumentParser(description="将文字 PDF 或中英文扫描 PDF 转为可编译的 XeLaTeX 工程。")
    parser.add_argument("input", nargs="?", type=Path, metavar="PDF", help="输入 PDF 文件，省略则进入交互模式")
    parser.add_argument("-o", "--output", type=Path, help="新建输出目录，默认是输入旁的 <文件名>-tex")
    parser.add_argument("--dpi", type=int, default=216, help="OCR 和已修改页面背景的分辨率，72–600，默认 216")
    parser.add_argument("--ocr", choices=("auto", "always", "never"), default="auto",
                        help="auto 按页检测，always 忽略已有文本层，never 只提取原生文字")
    parser.add_argument("--mode", choices=("facsimile", "semantic"), default="facsimile",
                        help="facsimile 保真复刻（默认），semantic 语义重建（实验性，面向试卷）")
    args = parser.parse_args(argv)
    if not 72 <= args.dpi <= 600:
        parser.error("--dpi 需在 72–600 之间")
    if args.input is None:
        if args.output is not None:
            parser.error("指定 -o 时请同时给出输入 PDF 文件")
        return interactive(args.dpi, args.ocr, args.mode)
    output = args.output or args.input.parent / (args.input.stem + "-tex")
    return convert_one(args.input, output, args.dpi, args.ocr, args.mode)
