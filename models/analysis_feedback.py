"""Human corrections tied to the saved analysis, independent of interview scoring."""
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field, field_validator


class AnalysisFeedback(BaseModel):
    request_id: UUID
    kind: Literal["missed_evidence", "overstated", "new_information"]
    section: Literal["dimensions", "required_checks", "customer_checks"]
    index: int = Field(ge=0)
    note: str = Field(min_length=1, max_length=2000)
    evidence: str = Field(default="", max_length=4000)

    @field_validator("note")
    @classmethod
    def require_note(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("请填写具体纠正或补充信息。")
        return value.strip()
