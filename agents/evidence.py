"""Locate continuous evidence on a single source page, allowing PDF typography differences."""
import unicodedata

from models.schemas import EvidenceLocation
from tools.parse_result import SourcePart


def _indexed_text(text: str) -> tuple[str, list[int]]:
    chars, offsets = [], []
    for index, char in enumerate(text):
        for value in unicodedata.normalize("NFKC", char):
            if not value.isspace() and value not in "\u00ad\u200b\ufeff":
                chars.append(value)
                offsets.append(index)
    return "".join(chars), offsets


def locate_quote(quote: str, parts: list[SourcePart]) -> tuple[str, EvidenceLocation] | None:
    needle, _ = _indexed_text(quote)
    if not needle:
        return None
    for part in parts:
        text, offsets = _indexed_text(part.text)
        start = text.find(needle)
        if start < 0:
            continue
        left, right = offsets[start], offsets[start + len(needle) - 1] + 1
        excerpt = part.text[max(0, left - 90):right + 90] if part.page is None else ""
        return part.text[left:right], EvidenceLocation(label=part.label, page=part.page, excerpt=excerpt)
    return None


def verified_quotes(evidence: str, additional: list[str], parts: list[SourcePart]) -> list[tuple[str, EvidenceLocation]]:
    requested = list(dict.fromkeys([quote.strip() for quote in [evidence, *additional] if quote.strip()]))
    matches = [locate_quote(quote, parts) for quote in requested]
    return [match for match in matches if match] if all(matches) else []
