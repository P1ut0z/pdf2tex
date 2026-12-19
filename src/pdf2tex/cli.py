"""Command-line entry point."""
import argparse
import sys
from pathlib import Path

import pypdfium2 as pdfium

from .platforms import current_platform
from .project import convert


def _llm_progress(done, total):
    if done == 0:
        print(f"LLM 理解：共 {total} 页，正在逐页分析版面、段落与公式…", file=sys.stderr)
    else:
        print(f"  LLM 已完成 {done}/{total} 页", file=sys.stderr)


def convert_one(source, output, dpi, ocr, mode="facsimile", llm_options=None):
    try:
        if mode == "semantic":
            from .semantic.pipeline import convert_semantic

            engine = "rules"
            llm_config = None
            progress = None
            if llm_options and llm_options.get("enabled"):
                from .llm import resolve_config

                llm_config = resolve_config(
                    base_url=llm_options.get("base_url"),
                    api_key=llm_options.get("api_key"),
                    model=llm_options.get("model"),
                )
                engine = "llm"
                progress = _llm_progress
            quality = convert_semantic(
                source, output, dpi, ocr,
                engine=engine, llm_config=llm_config, on_progress=progress,
            )
        else:
            convert(source, output, dpi, ocr)
            quality = None
    except (OSError, ValueError, pdfium.PdfiumError, RuntimeError) as error:
        print(f"转换失败：{error}", file=sys.stderr)
        return 1
    if mode == "semantic":
        print(f"语义 LaTeX：{output / 'semantic.tex'}")
        for warning in (quality or {}).get("warnings", []):
            print(f"提示：{warning}", file=sys.stderr)
        llm = (quality or {}).get("llm")
        if llm:
            usage = llm.get("usage", {})
            print(
                f"LLM：{llm.get('model')}，调用 {usage.get('calls', 0)} 次，"
                f"输入 {usage.get('prompt_tokens', 0)} / 输出 {usage.get('completion_tokens', 0)} tokens，"
                f"用时 {usage.get('seconds', 0):.1f}s"
            )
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


def interactive(dpi, ocr, mode="facsimile", llm_options=None):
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
            convert_one(source, output, dpi, ocr, mode, llm_options)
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
                        help="facsimile 保真复刻（默认），semantic 语义重建（面向试卷）")
    parser.add_argument("--llm", action="store_true",
                        help="语义模式下使用 LLM 理解版面、段落与公式（需要配置 Base URL、API Key 和模型）")
    parser.add_argument("--llm-base-url", help="OpenAI 兼容服务地址，默认读取环境变量 PDF2TEX_LLM_BASE_URL 或已保存设置")
    parser.add_argument("--llm-api-key", help="API Key，默认读取环境变量 PDF2TEX_LLM_API_KEY 或已保存设置")
    parser.add_argument("--llm-model", help="模型 ID，默认读取环境变量 PDF2TEX_LLM_MODEL 或已保存设置")
    args = parser.parse_args(argv)
    if not 72 <= args.dpi <= 600:
        parser.error("--dpi 需在 72–600 之间")
    if args.llm and args.mode != "semantic":
        parser.error("--llm 仅用于 --mode semantic")
    llm_options = {
        "enabled": bool(args.llm),
        "base_url": args.llm_base_url,
        "api_key": args.llm_api_key,
        "model": args.llm_model,
    }
    if args.input is None:
        if args.output is not None:
            parser.error("指定 -o 时请同时给出输入 PDF 文件")
        return interactive(args.dpi, args.ocr, args.mode, llm_options)
    output = args.output or args.input.parent / (args.input.stem + "-tex")
    return convert_one(args.input, output, args.dpi, args.ocr, args.mode, llm_options)
