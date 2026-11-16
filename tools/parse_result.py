from dataclasses import dataclass, field


@dataclass
class SourcePart:
    label: str
    text: str
    page: int | None = None


@dataclass
class ParseResult:
    text: str
    confidence: float
    method: str = "primary"
    error: str | None = None
    parts: list[SourcePart] = field(default_factory=list)
