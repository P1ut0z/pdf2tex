"""Command-line entry point."""
import argparse
import sys
from pathlib import Path

import pypdfium2 as pdfium

from .project import convert


def convert_one(source, output, dpi, ocr):
    try:
        convert(source, output, dpi, ocr)
    except (OSError, ValueError, pdfium.PdfiumError, RuntimeError) as error:
        print(f"转换失败：{error}", file=sys.stderr)
        return 1
    print(f"可编辑的 TeX 正文：{output / 'main.tex'}")
    return 0


def interactive(dpi, ocr):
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
        if len(entry) >= 2 and entry[0] == entry[-1] and entry[0] in "\"'":
            entry = entry[1:-1]
        source = Path(entry)
        output = source.parent / (source.stem + "-tex")
        try:
            convert_one(source, output, dpi, ocr)
        except KeyboardInterrupt:
            print("\n已取消本次转换。")


def main(argv=None):
    parser = argparse.ArgumentParser(description="将文字 PDF 或中英文扫描 PDF 转为可编译的 XeLaTeX 工程。")
    parser.add_argument("input", nargs="?", type=Path, metavar="PDF", help="输入 PDF 文件，省略则进入交互模式")
    parser.add_argument("-o", "--output", type=Path, help="新建输出目录，默认是输入旁的 <文件名>-tex")
    parser.add_argument("--dpi", type=int, default=216, help="OCR 和已修改页面背景的分辨率，72–600，默认 216")
    parser.add_argument("--ocr", choices=("auto", "always", "never"), default="auto",
                        help="auto 按页检测，always 忽略已有文本层，never 只提取原生文字")
    args = parser.parse_args(argv)
    if not 72 <= args.dpi <= 600:
        parser.error("--dpi 需在 72–600 之间")
    if args.input is None:
        if args.output is not None:
            parser.error("指定 -o 时请同时给出输入 PDF 文件")
        return interactive(args.dpi, args.ocr)
    output = args.output or args.input.parent / (args.input.stem + "-tex")
    return convert_one(args.input, output, args.dpi, args.ocr)
