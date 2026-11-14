"""Conservative early screening based on an explicitly configured self-statement."""
import re
import unicodedata

from pydantic import BaseModel, Field, field_validator


def normalize(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).casefold().strip().rstrip("。.!！").split())


class HardRequirement(BaseModel):
    requirement: str = Field(min_length=2, max_length=150)
    statement: str = Field(min_length=6, max_length=160)

    @field_validator("requirement", "statement")
    @classmethod
    def clean(cls, value: str) -> str:
        if not value.strip() or "\n" in value or "\r" in value:
            raise ValueError("每项请填写一行完整的内容。")
        return value.strip()

    @field_validator("statement")
    @classmethod
    def explicit_negative(cls, value: str) -> str:
        if not re.match(r"^(本人|我)\s*(从未|没有|未曾|未做过|未参与|未使用|不具备|无法)", value):
            raise ValueError("请填写以「本人没有」「我从未」等开头的明确自述。")
        if re.search(r"[,，;；?？]|但|然而|除外", value):
            raise ValueError("请填写单一、明确且无转折的自述。")
        return value


def find_conflict(text: str, rules: list[HardRequirement]) -> tuple[HardRequirement, str] | None:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if any(re.search(r"更正|前述.*有误|上述.*有误|实际(?:上|情况)", line) for line in lines):
        return None
    for rule in rules:
        for index, quote in enumerate(lines):
            previous = lines[index - 1] if index else ""
            following = lines[index + 1] if index + 1 < len(lines) else ""
            if normalize(quote) != normalize(rule.statement):
                continue
            if re.search(r"示例|面试题|引用|模板|客户反馈|[“「:]$", previous):
                continue
            if re.match(r"^(但|不过|然而|后来|目前|现在|实际上)", following):
                continue
            return rule, quote
    return None
