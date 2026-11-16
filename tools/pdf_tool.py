"""Layout-aware PDF parser using pdfplumber."""
from __future__ import annotations

import io

import pdfplumber
from core.logging_config import get_logger
from tools.parse_result import ParseResult, SourcePart

logger = get_logger(__name__)

MIN_CONFIDENCE_THRESHOLD = 0.5  # ratio of pages with extractable text


def parse_pdf(file_bytes: bytes, file_name: str = "") -> ParseResult:
    """
    Extract text from a PDF using pdfplumber (layout-aware).
    Returns a ParseResult with the extracted text and a confidence score.
    Confidence is the fraction of pages that yielded non-empty text.
    """
    try:
        parts: list[SourcePart] = []

        with pdfplumber.open(io.BytesIO(file_bytes)) as pdf:
            total_pages = len(pdf.pages)
            if total_pages == 0:
                return ParseResult(text="", confidence=0.0, method="primary", error="No pages found")

            for page_no, page in enumerate(pdf.pages, 1):
                try:
                    text = page.extract_text(x_tolerance=2, y_tolerance=2) or ""
                    text = text.strip()
                    if text:
                        parts.append(SourcePart(f"PDF 第 {page_no} 页", text, page_no))
                except Exception as e:
                    logger.warning("pdf_page_extract_error", file=file_name, error=str(e))

        full_text = "\n\n".join(part.text for part in parts)
        confidence = len(parts) / total_pages

        logger.info(
            "pdf_parsed",
            file=file_name,
            pages=total_pages,
            non_empty=len(parts),
            confidence=round(confidence, 2),
            chars=len(full_text),
        )
        return ParseResult(text=full_text, confidence=confidence, parts=parts)

    except Exception as e:
        logger.error("pdf_parse_failed", file=file_name, error=str(e))
        return ParseResult(text="", confidence=0.0, method="primary", error=str(e))
