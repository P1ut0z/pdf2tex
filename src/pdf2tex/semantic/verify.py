"""Compile semantic LaTeX and compare rendered pages against the original PDF."""
from __future__ import annotations

import difflib
import re
import shutil
import subprocess
from contextlib import closing
from pathlib import Path

import numpy as np
import pypdfium2 as pdfium
from PIL import Image

from .ir import Document


def find_xelatex() -> str | None:
    exe = shutil.which("xelatex")
    if exe:
        return exe
    for candidate in (
        Path("/Library/TeX/texbin/xelatex"),
        Path("/opt/homebrew/bin/xelatex"),
        Path("/usr/local/bin/xelatex"),
    ):
        if candidate.is_file():
            return str(candidate)
    return None


def compile_latex(tex_path: Path, runs: int = 2, timeout: int = 180) -> dict:
    exe = find_xelatex()
    result = {"ok": False, "runs": 0, "returncode": None, "log_tail": ""}
    if exe is None:
        result["error"] = "未找到 xelatex，跳过编译校验。"
        return result
    for index in range(runs):
        try:
            proc = subprocess.run(
                [exe, "-interaction=nonstopmode", "-halt-on-error", tex_path.name],
                cwd=str(tex_path.parent),
                capture_output=True,
                text=True,
                errors="replace",
                timeout=timeout,
            )
        except subprocess.TimeoutExpired:
            result["error"] = f"xelatex 超时（>{timeout}s）"
            return result
        result["runs"] = index + 1
        result["returncode"] = proc.returncode
        log_path = tex_path.with_suffix(".log")
        log_text = log_path.read_text(encoding="utf-8", errors="replace") if log_path.exists() else (proc.stdout + proc.stderr)
        result["log_tail"] = "\n".join(log_text.splitlines()[-25:])
        if proc.returncode != 0:
            result["error"] = "xelatex 编译失败"
            return result
    result["ok"] = result["returncode"] == 0
    return result


def pdf_page_count(pdf_path: Path) -> int:
    try:
        with pdfium.PdfDocument(str(pdf_path)) as document:
            return len(document)
    except Exception:
        return 0


def render_pdf(pdf_path: Path, dpi: int = 96) -> list[Image.Image]:
    images = []
    with pdfium.PdfDocument(str(pdf_path)) as document:
        for index in range(len(document)):
            with closing(document[index]) as page:
                with closing(page.render(scale=dpi / 72)) as bitmap:
                    images.append(bitmap.to_pil().convert("RGB"))
    return images


def _box_mean(array: np.ndarray, window: int) -> np.ndarray:
    pad = window // 2
    padded = np.pad(array, pad, mode="reflect")
    cumulative = np.cumsum(np.cumsum(padded, axis=0), axis=1)
    cumulative = np.pad(cumulative, ((1, 0), (1, 0)), mode="constant")
    height, width = array.shape
    total = (
        cumulative[window:window + height, window:window + width]
        - cumulative[0:height, window:window + width]
        - cumulative[window:window + height, 0:width]
        + cumulative[0:height, 0:width]
    )
    return total / (window * window)


def ssim(a: np.ndarray, b: np.ndarray, window: int = 11) -> float:
    a = a.astype(np.float64)
    b = b.astype(np.float64)
    mu_a = _box_mean(a, window)
    mu_b = _box_mean(b, window)
    var_a = _box_mean(a * a, window) - mu_a * mu_a
    var_b = _box_mean(b * b, window) - mu_b * mu_b
    cov = _box_mean(a * b, window) - mu_a * mu_b
    c1 = 0.01 ** 2
    c2 = 0.03 ** 2
    numerator = (2 * mu_a * mu_b + c1) * (2 * cov + c2)
    denominator = (mu_a ** 2 + mu_b ** 2 + c1) * (var_a + var_b + c2)
    return float(np.mean(numerator / denominator))


LATEX_CMD_RE = re.compile(r"\\[a-zA-Z]+\*?")
LATEX_TEXT_CMD_RE = re.compile(r"\\(?:text|mathrm|mathbf|mathit|operatorname|textrm)\{([^{}]*)\}")


def _plain_text(text: str) -> str:
    text = LATEX_TEXT_CMD_RE.sub(r"\1", text or "")
    text = LATEX_CMD_RE.sub("", text)
    text = text.replace("{", "").replace("}", "").replace("$", "").replace("\\", "")
    return re.sub(r"\s+", "", text)


def text_similarity(original: str, generated: str) -> float:
    a = _plain_text(original)
    b = _plain_text(generated)
    if not a and not b:
        return 1.0
    if not a or not b:
        return 0.0
    return difflib.SequenceMatcher(None, a, b).ratio()


def compare_pages(original_pdf: Path, generated_pdf: Path, document: Document,
                  preview_dir: Path | None = None, dpi: int = 96) -> dict:
    original_pages = render_pdf(original_pdf, dpi)
    generated_pages = render_pdf(generated_pdf, dpi)
    generated_texts: list[str] = []
    with pdfium.PdfDocument(str(generated_pdf)) as generated_doc:
        for index in range(len(generated_doc)):
            with closing(generated_doc[index]) as page:
                with closing(page.get_textpage()) as textpage:
                    generated_texts.append(textpage.get_text_range() or "")
    reports = []
    total_pages = max(len(original_pages), len(generated_pages))
    for index in range(total_pages):
        report: dict = {"page": index + 1, "rendered": index < len(generated_pages)}
        if index < len(original_pages) and index < len(generated_pages):
            original_image = original_pages[index]
            generated_image = generated_pages[index]
            if generated_image.size != original_image.size:
                generated_image = generated_image.resize(original_image.size, Image.LANCZOS)
            a = np.asarray(original_image.convert("L"), dtype=np.float32) / 255.0
            b = np.asarray(generated_image.convert("L"), dtype=np.float32) / 255.0
            report["ssim"] = round(ssim(a, b), 4)
            report["mae"] = round(float(np.mean(np.abs(a - b))), 4)
            original_text = document.pages[index].text() if index < len(document.pages) else ""
            generated_text = generated_texts[index] if index < len(generated_texts) else ""
            report["text_similarity"] = round(text_similarity(original_text, generated_text), 4)
            if preview_dir is not None:
                preview_dir.mkdir(parents=True, exist_ok=True)
                original_image.save(preview_dir / f"orig-p{index + 1}.png")
                generated_image.save(preview_dir / f"gen-p{index + 1}.png")
                difference = np.abs(a - b)
                Image.fromarray(np.uint8(np.clip(difference * 255 * 2, 0, 255))).save(
                    preview_dir / f"diff-p{index + 1}.png"
                )
        elif index < len(original_pages):
            report["ssim"] = 0.0
            report["text_similarity"] = 0.0
            report["note"] = "generated page missing"
        else:
            report["ssim"] = 0.0
            report["text_similarity"] = 0.0
            report["note"] = "extra generated page"
        reports.append(report)
    scored = [item for item in reports if "note" not in item]
    return {
        "pages_original": len(original_pages),
        "pages_generated": len(generated_pages),
        "overall_ssim": round(float(np.mean([item["ssim"] for item in scored])), 4) if scored else 0.0,
        "overall_text_similarity": round(float(np.mean([item["text_similarity"] for item in scored])), 4) if scored else 0.0,
        "pages": reports,
    }
