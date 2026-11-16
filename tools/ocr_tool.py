"""OCR fallback parser for low-confidence PDFs using pytesseract + pdf2image."""
from __future__ import annotations

import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from core.logging_config import get_logger
from tools.parse_result import ParseResult, SourcePart

logger = get_logger(__name__)

OCR_UNAVAILABLE = "扫描件需要 OCR，当前未能使用中文识别组件。请安装中文 OCR 或上传带文字层的 PDF。"


def _windows_ocr(image) -> str:
    with TemporaryDirectory(prefix="resume-ocr-") as folder:
        path = Path(folder) / "page.png"
        image.thumbnail((2500, 2500))
        image.save(path)
        result = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-File", str(Path(__file__).with_name("windows_ocr.ps1")), str(path)],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30, check=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return result.stdout.strip()


def parse_with_ocr(file_bytes: bytes, file_name: str = "") -> ParseResult:
    """
    Convert PDF pages to images and run Tesseract OCR.
    Used as fallback when primary PDF parsing confidence is too low.
    """
    try:
        from pdf2image import convert_from_bytes
        try:
            import pytesseract
            use_tesseract = {"chi_sim", "eng"} <= set(pytesseract.get_languages())
        except (ImportError, OSError):
            use_tesseract = False
        if not use_tesseract and os.name != "nt":
            return ParseResult(text="", confidence=0.0, method="ocr", error=OCR_UNAVAILABLE)

        images = convert_from_bytes(file_bytes, dpi=200)
        if not images:
            return ParseResult(text="", confidence=0.0, method="ocr", error="No images converted")

        parts: list[SourcePart] = []
        for page_no, img in enumerate(images, 1):
            try:
                text = pytesseract.image_to_string(img, lang="chi_sim+eng", config="--psm 1") if use_tesseract else _windows_ocr(img)
                text = text.strip()
                if text:
                    parts.append(SourcePart(f"PDF 第 {page_no} 页", text, page_no))
            except Exception as e:
                logger.warning("ocr_page_error", file=file_name, page=page_no, error_type=type(e).__name__)

        full_text = "\n\n".join(part.text for part in parts)
        confidence = len(parts) / len(images)

        logger.info(
            "ocr_completed",
            file=file_name,
            pages=len(images),
            extracted=len(parts),
            confidence=round(confidence, 2),
            chars=len(full_text),
        )
        return ParseResult(text=full_text, confidence=confidence, method="ocr", parts=parts,
                           error=OCR_UNAVAILABLE if not full_text else None)

    except ImportError as e:
        logger.error("ocr_import_error", error=str(e))
        return ParseResult(text="", confidence=0.0, method="ocr", error=OCR_UNAVAILABLE)
    except Exception as e:
        logger.error("ocr_failed", file=file_name, error=str(e))
        return ParseResult(text="", confidence=0.0, method="ocr", error=OCR_UNAVAILABLE)
