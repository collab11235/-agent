from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints


class InterviewExchange(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    kind: Literal["interviewer", "candidate"] = "interviewer"
    question: str = Field(min_length=1, max_length=500)
    answer: str = Field(default="", max_length=3000)
    reference: str = Field(default="", max_length=1500)
    matched_question: str | None = Field(default=None, pattern=r"^(?:personal|common)-[0-9]+$", max_length=40)


MAX_INTERVIEW_EXCHANGES = 20
MAX_TRANSCRIPT_TURNS_FOR_MODEL = 160


class InterviewImport(BaseModel):
    text: str = Field(min_length=1, max_length=30000)
    use_model: bool = False


class ImportedInterviewExchange(InterviewExchange):
    source: str
    source_text: Annotated[str, StringConstraints(strip_whitespace=False)]
    start_line: int
    end_line: int


class InterviewImportPreview(BaseModel):
    exchanges: list[ImportedInterviewExchange]
    unresolved: list[str]
    method: Literal["rules", "model"] = "rules"
    warning: str | None = None


TranscriptTurnType = Literal["interviewer_question", "candidate_question", "interviewer", "candidate", "unknown"]


class TranscriptClassification(BaseModel):
    model_config = ConfigDict(extra="forbid")

    index: int = Field(strict=True, ge=0, lt=MAX_TRANSCRIPT_TURNS_FOR_MODEL)
    type: TranscriptTurnType


class InterviewImportModelOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    turns: list[TranscriptClassification] = Field(max_length=MAX_TRANSCRIPT_TURNS_FOR_MODEL)


class InterviewGeneration(BaseModel):
    revision: int = Field(default=0, ge=0)
    exchanges: list[InterviewExchange] = Field(min_length=1, max_length=MAX_INTERVIEW_EXCHANGES)


class InterviewConfirmation(BaseModel):
    revision: int = Field(ge=1)
    dimensions: set[str] = Field(default_factory=set, max_length=30)


class InterviewPublication(BaseModel):
    revision: int = Field(ge=1)


class InterviewManagement(InterviewPublication):
    action: Literal["discard_draft", "revoke_confirmed"]


class QuestionAssessment(BaseModel):
    exchange_index: int = Field(ge=1, le=MAX_INTERVIEW_EXCHANGES)
    status: Literal["supports", "new_evidence", "conflict", "insufficient", "out_of_scope", "unanswered"]
    reason: str = Field(min_length=1, max_length=400)
    quote: str = Field(default="", max_length=500)
    dimension_names: list[str] = Field(default_factory=list, max_length=12)


class InterviewSuggestion(BaseModel):
    name: str = Field(max_length=200)
    score: int
    reason: str = Field(min_length=1, max_length=450)
    exchange_index: int = Field(ge=1)
    quote: str = Field(min_length=1, max_length=500)


class InterviewModelOutput(BaseModel):
    dimensions: list[InterviewSuggestion] = Field(default_factory=list, max_length=30)
    follow_ups: list[Annotated[str, Field(min_length=1, max_length=250)]] = Field(default_factory=list, max_length=6)
    question_assessments: list[QuestionAssessment] = Field(default_factory=list, max_length=MAX_INTERVIEW_EXCHANGES)


class InterviewDimension(BaseModel):
    name: str
    label: str
    max_points: int
    original_score: int | None
    suggestion: InterviewSuggestion | None = None


class InterviewDraft(BaseModel):
    exchanges: list[InterviewExchange]
    original_score: int | None
    dimensions: list[InterviewDimension]
    follow_ups: list[str]
    proposed_score: int | None = None
    input_key: str | None = None
    question_assessments: list[QuestionAssessment] = Field(default_factory=list)


class ConfirmedInterview(InterviewDraft):
    accepted_dimensions: list[str]
    score: int | None
    confirmed_at: str


class InterviewRecord(BaseModel):
    revision: int = 0
    draft: InterviewDraft | None = None
    confirmed: ConfirmedInterview | None = None
    recent_drafts: list[InterviewDraft] = Field(default_factory=list, exclude=True)
