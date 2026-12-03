"""Request and decision contracts shared by the Feishu worker and API."""
from __future__ import annotations

import json
import re
from datetime import date
from typing import Annotated, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, JsonValue, field_serializer, model_validator


ToolName = Literal[
    "search_candidates", "candidate_details", "get_progress", "list_jobs", "get_pending",
    "start_analysis", "select_job", "parse_job", "compare_candidates", "interview_plan",
    "retry_task", "retry_candidate", "import_interview", "reopen_review", "open_review",
    "open_report", "file_original", "file_report", "notify_preference", "await_input",
    "add_attachment_as_jd", "select_case", "open_current", "retry_jd", "compare_final",
    "show_exchanges", "cancel_input", "collection_wait",
]
Scope = Literal["current", "mine"]
FollowUpStatus = Literal["awaiting_interview", "interviewed", "reviewed"]
MatchStatus = Literal["advance", "priority_review", "information_needed", "backup", "filtered", "other"]
SortOrder = Literal["score_desc", "score_asc", "newest", "oldest"]
DraftKind = Literal["jd", "interview", "supplement"]

_CONDITIONAL_READS = frozenset({
    "search_candidates", "candidate_details", "get_pending", "compare_candidates", "open_report",
    "compare_final", "show_exchanges",
})
ShortText = Annotated[str, Field(min_length=1, max_length=150)]
SourceText = Annotated[str, Field(min_length=1, max_length=20000)]
Score = Annotated[float, Field(ge=0, le=100)]


def _iso_day(value: object) -> date:
    if type(value) is date:
        return value
    if isinstance(value, str) and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        return date.fromisoformat(value)
    raise ValueError("日期需使用 YYYY-MM-DD。")


Day = Annotated[date, BeforeValidator(_iso_day)]


class LanguageRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)

    text: SourceText
    context: dict[str, JsonValue] = Field(default_factory=dict, max_length=24)

    @model_validator(mode="after")
    def bounded_context(self) -> LanguageRequest:
        if len(json.dumps(self.context, ensure_ascii=False, separators=(",", ":"), allow_nan=False)) > 12000:
            raise ValueError("对话上下文过长。")
        return self


class ToolArguments(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)

    job: ShortText | None = None
    scope: Scope | None = None
    date_from: Day | None = None
    date_to: Day | None = None
    follow_up_status: FollowUpStatus | None = None
    match_status: MatchStatus | None = None
    min_score: Score | None = None
    max_score: Score | None = None
    sort: SortOrder | None = None
    limit: int | None = Field(default=None, ge=1, le=30)
    candidate: ShortText | None = None
    ordinal: int | None = Field(default=None, ge=1, le=100)
    question: SourceText | None = None
    job_text: SourceText | None = None
    draft_kind: DraftKind | None = None
    hire_count: int | None = Field(default=None, ge=1, le=60)
    interview_count: int | None = Field(default=None, ge=1, le=60)
    focus: str | None = Field(default=None, min_length=1, max_length=100)
    candidates: list[ShortText] | None = Field(default=None, min_length=1, max_length=8)
    quiet: bool | None = None
    case_id: ShortText | None = None
    inherit_filters: bool | None = None
    file_name: str | None = Field(default=None, min_length=1, max_length=255)

    @model_validator(mode="after")
    def ordered_ranges(self) -> ToolArguments:
        if self.date_from is not None and self.date_to is not None and self.date_from > self.date_to:
            raise ValueError("开始日期不能晚于结束日期。")
        if self.min_score is not None and self.max_score is not None and self.min_score > self.max_score:
            raise ValueError("最低分不能高于最高分。")
        return self


class ToolCall(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    name: ToolName
    arguments: ToolArguments = Field(default_factory=ToolArguments)
    requires_previous_completed: bool = False

    @field_serializer("arguments", when_used="json")
    def serialize_arguments(self, arguments: ToolArguments):
        # An omitted filter is inherited, while an explicit null clears it.
        return arguments.model_dump(mode="json", exclude_unset=True)


class LanguageDecision(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)

    kind: Literal["chat", "clarify", "tools"]
    reply: str = Field(default="", max_length=600)
    calls: list[ToolCall] = Field(default_factory=list, max_length=3)

    @model_validator(mode="after")
    def coherent_decision(self) -> LanguageDecision:
        if self.kind == "tools" and (not self.calls or self.reply):
            raise ValueError("工具决策必须包含工具，结果文字由工具提供。")
        if self.kind != "tools" and (self.calls or not self.reply):
            raise ValueError("对话和澄清决策必须回复文字，并且不得调用工具。")
        for index, call in enumerate(self.calls):
            if call.requires_previous_completed and (
                not index or self.calls[index - 1].name != "get_progress" or call.name not in _CONDITIONAL_READS
            ):
                raise ValueError("等待完成的调用必须是进度查询之后的只读工具。")
        return self
