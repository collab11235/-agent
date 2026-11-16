"""Native DOCX parser using python-docx."""
from __future__ import annotations

import io

from docx import Document
from core.logging_config import get_logger
from tools.parse_result import ParseResult, SourcePart

logger = get_logger(__name__)


def parse_docx(file_bytes: bytes, file_name: str = "") -> ParseResult:
    """
    Extract text from a DOCX file using python-docx.
    Reads paragraphs and table cells for comprehensive text extraction.
    """
    try:
        doc = Document(io.BytesIO(file_bytes))
        parts: list[SourcePart] = []

        # Extract paragraphs
        for index, para in enumerate(doc.paragraphs, 1):
            text = para.text.strip()
            if text:
                parts.append(SourcePart(f"Word 第 {index} 段", text))

        # Extract table cells
        seen = {part.text for part in parts}
        for table_no, table in enumerate(doc.tables, 1):
            for row_no, row in enumerate(table.rows, 1):
                for col_no, cell in enumerate(row.cells, 1):
                    text = cell.text.strip()
                    if text and text not in seen:
                        seen.add(text)
                        parts.append(SourcePart(f"Word 表 {table_no} 第 {row_no} 行第 {col_no} 列", text))

        full_text = "\n".join(part.text for part in parts)
        confidence = 1.0 if parts else 0.0

        logger.info(
            "docx_parsed",
            file=file_name,
            paragraphs=len(doc.paragraphs),
            chars=len(full_text),
        )
        return ParseResult(text=full_text, confidence=confidence, parts=parts)

    except Exception as e:
        logger.error("docx_parse_failed", file=file_name, error=str(e))
        return ParseResult(text="", confidence=0.0, method="primary", error=str(e))
