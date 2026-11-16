"""OCR fallback parser for low-confidence PDFs using pytesseract + pdf2image."""
from __future__ import annotations

from core.logging_config import get_logger
from tools.parse_result import ParseResult, SourcePart

logger = get_logger(__name__)


def parse_with_ocr(file_bytes: bytes, file_name: str = "") -> ParseResult:
    """
    Convert PDF pages to images and run Tesseract OCR.
    Used as fallback when primary PDF parsing confidence is too low.
    """
    try:
        import pytesseract
        from pdf2image import convert_from_bytes

        images = convert_from_bytes(file_bytes, dpi=200)
        if not images:
            return ParseResult(text="", confidence=0.0, method="ocr", error="No images converted")

        parts: list[SourcePart] = []
        for page_no, img in enumerate(images, 1):
            try:
                text = pytesseract.image_to_string(img, lang="chi_sim+eng", config="--psm 1")
                text = text.strip()
                if text:
                    parts.append(SourcePart(f"PDF 第 {page_no} 页", text, page_no))
            except Exception as e:
                logger.warning("ocr_page_error", file=file_name, page=page_no, error=str(e))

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
        return ParseResult(text=full_text, confidence=confidence, method="ocr", parts=parts)

    except ImportError as e:
        logger.error("ocr_import_error", error=str(e))
        return ParseResult(text="", confidence=0.0, method="ocr", error=f"OCR unavailable: {e}")
    except Exception as e:
        logger.error("ocr_failed", file=file_name, error=str(e))
        return ParseResult(text="", confidence=0.0, method="ocr", error=str(e))
