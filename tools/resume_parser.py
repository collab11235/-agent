"""Shared PDF and DOCX text extraction for uploads and file previews."""
from collections.abc import Callable
from pathlib import Path

from core.logging_config import get_logger
from tools.docx_tool import parse_docx
from tools.ocr_tool import parse_with_ocr
from tools.parse_result import ParseResult
from tools.pdf_tool import parse_pdf

logger = get_logger(__name__)
MAX_RESUME_FILE_BYTES = 20 * 1024 * 1024
OCR_CONFIDENCE_THRESHOLD = 0.5
UNSUPPORTED_FORMAT = "此简历的文件格式不受支持。"


def parse_resume(
    file_bytes: bytes,
    filename: str,
    *,
    on_ocr_fallback: Callable[[float], None] | None = None,
) -> ParseResult:
    """Extract text and source locations, with OCR for low-confidence PDFs."""
    if not file_bytes:
        return ParseResult(text="", confidence=0.0, error="简历文件为空。")
    if len(file_bytes) > MAX_RESUME_FILE_BYTES:
        return ParseResult(text="", confidence=0.0, error="简历文件不能超过 20 MiB。")

    suffix = Path(filename).suffix.lower()
    if suffix == ".docx":
        result = parse_docx(file_bytes, filename)
    elif suffix == ".pdf":
        result = parse_pdf(file_bytes, filename)
        if result.confidence < OCR_CONFIDENCE_THRESHOLD and not result.error:
            logger.info("low_confidence_falling_back_to_ocr", file=filename, confidence=result.confidence)
            if on_ocr_fallback:
                on_ocr_fallback(result.confidence)
            ocr = parse_with_ocr(file_bytes, filename)
            if ocr.confidence > result.confidence or not result.text.strip():
                result = ocr
    else:
        return ParseResult(text="", confidence=0.0, error=UNSUPPORTED_FORMAT)

    if not result.text.strip() and not result.error:
        result.error = "Empty text extracted"
    return result
