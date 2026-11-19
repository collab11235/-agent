"""Human corrections tied to the saved analysis, independent of interview scoring."""
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field, field_validator, model_validator


class AnalysisFeedback(BaseModel):
    request_id: UUID
    kind: Literal["missed_evidence", "overstated", "new_information"]
    section: Literal["dimensions", "required_checks", "customer_checks"]
    index: int = Field(ge=0)
    note: str = Field(min_length=1, max_length=2000)
    evidence: str = Field(default="", max_length=4000)

    expected_status: Literal["supported", "partial", "missing", "conflict"] | None = None
    expected_score: int | None = Field(default=None, ge=0, le=100, strict=True)

    @model_validator(mode="after")
    def validate_expected(self):
        if self.section == "dimensions" and self.expected_status is not None:
            raise ValueError("评分维度请填写期望分数。")
        if self.section != "dimensions" and self.expected_score is not None:
            raise ValueError("岗位条件请填写期望判断。")
        if self.kind == "new_information" and (self.expected_status is not None or self.expected_score is not None):
            raise ValueError("沟通补充通过复评处理，请保留原始判断标签。")
        return self

    @field_validator("note")
    @classmethod
    def require_note(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("请填写具体纠正或补充信息。")
        return value.strip()
