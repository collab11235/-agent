from __future__ import annotations
from typing import Any, Literal, Optional
from pydantic import BaseModel, Field, field_validator, model_validator


# ─── Job Description Schema ────────────────────────────────────────────────────

class EducationRequirement(BaseModel):
    level: Optional[str] = None
    field: Optional[str] = None
    required: Optional[bool] = False


class JobCitation(BaseModel):
    item: str
    quote: str


class JobConflict(BaseModel):
    question: str = Field(min_length=1)
    quotes: list[str] = Field(min_length=2)
    selected: str | None = None


def confirmed_job_text(text: str, conflicts: list[JobConflict]) -> str:
    """Remove only the exact rejected passages. Keep the original for display and audit."""
    spans = []
    for conflict in conflicts:
        if conflict.selected not in conflict.quotes:
            raise ValueError("请先确认岗位要求中的歧义。")
        for quote in conflict.quotes:
            if not quote.strip() or text.count(quote) != 1:
                raise ValueError("歧义引文无法唯一定位到岗位原文，请重新解析。")
            start = text.index(quote)
            spans.append((start, start + len(quote), quote != conflict.selected))
    spans.sort()
    if any(left[1] > right[0] for left, right in zip(spans, spans[1:])):
        raise ValueError("歧义引文存在重叠，请核对岗位原文。")
    for start, end, rejected in reversed(spans):
        if rejected:
            text = text[:start] + text[end:]
    return text.strip()


class PrescreenPolicy(BaseModel):
    conditions: list[str] = Field(default_factory=list)
    skip_unrelated: bool = False

    @field_validator("conditions")
    @classmethod
    def validate_conditions(cls, values):
        rows = list(dict.fromkeys(v.strip() for v in values if v.strip()))
        if len(rows) > 10 or any(len(v) > 200 for v in rows):
            raise ValueError("最多 10 条初筛条件，每条最多 200 字。")
        return rows


class JobDescriptionStructured(BaseModel):
    prescreen: PrescreenPolicy = Field(default_factory=PrescreenPolicy)
    citations: list[JobCitation] = Field(default_factory=list)
    conflicts: list[JobConflict] = Field(default_factory=list)
    role_title: str
    seniority_level: Optional[str] = None
    required_skills: list[str] = Field(default_factory=list)
    preferred_skills: list[str] = Field(default_factory=list)
    min_years_experience: Optional[int] = None
    preferred_years_experience: Optional[int] = None
    education_requirements: Optional[EducationRequirement] = None
    responsibilities: list[str] = Field(default_factory=list)
    keywords: list[str] = Field(default_factory=list)
    weighting_signals: dict[str, float] = Field(default_factory=dict)


# ─── Resume Schema ─────────────────────────────────────────────────────────────

class PersonalInfo(BaseModel):
    first_name: Optional[str] = None
    last_name: Optional[str] = None
    email: Optional[str] = None
    phone: Optional[str] = None
    location: Optional[str] = None


class EducationEntry(BaseModel):
    institution: Optional[str] = None
    degree: Optional[str] = None
    field: Optional[str] = None
    score_gpa: Optional[str] = None
    start_date: Optional[str] = None
    end_date: Optional[str] = None


class WorkExperienceEntry(BaseModel):
    organization: Optional[str] = None
    role: Optional[str] = None
    start_date: Optional[str] = None
    end_date: Optional[str] = None
    responsibilities: list[str] = Field(default_factory=list)


class Project(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    technologies: list[str] = Field(default_factory=list)


class Publication(BaseModel):
    title: Optional[str] = None
    journal: Optional[str] = None
    year: Optional[str] = None


class Certification(BaseModel):
    name: Optional[str] = None
    issuer: Optional[str] = None
    date: Optional[str] = None


class ResumeStructured(BaseModel):
    personal_info: PersonalInfo = Field(default_factory=PersonalInfo)
    skills: list[str] = Field(default_factory=list)
    education: list[EducationEntry] = Field(default_factory=list)
    work_experience: list[WorkExperienceEntry] = Field(default_factory=list)
    projects: list[Project] = Field(default_factory=list)
    publications: list[Publication] = Field(default_factory=list)
    certifications: list[Certification] = Field(default_factory=list)
    additional_info: dict[str, Any] = Field(default_factory=dict)


class CandidateGraduationYearInfo(BaseModel):
    selected_degree: Optional[str] = None
    graduation_year: Optional[int] = None
    source: Literal["explicit", "inferred", "unknown", "not_applicable"] = "not_applicable"


# ─── Scoring Schema ────────────────────────────────────────────────────────────

class ScoringDimension(BaseModel):
    name: str
    label: str
    description: str
    max_points: int
    anchors: list[str] = Field(default_factory=list, max_length=5)


class ScoringSchema(BaseModel):
    dimensions: list[ScoringDimension]
    generation_source: Literal["ai", "fallback"] | None = None


class AnalysisTheme(BaseModel):
    preset: Literal["general", "delivery", "impact", "custom"] = "general"
    title: str = Field(default="", max_length=60)
    focus: str = Field(default="", max_length=500)
    dimensions: list[ScoringDimension] = Field(default_factory=list, max_length=8)


class EvidenceLocation(BaseModel):
    label: str
    page: int | None = None
    excerpt: str = ""

class EvidenceReference(BaseModel):
    evidence: str
    location: EvidenceLocation


class DimensionScore(BaseModel):
    name: str
    score: int
    reason: str
    evidence: str = ""
    location: EvidenceLocation | None = None
    gap: str = ""
    evidence_parts: list[str] = Field(default_factory=list, max_length=4)
    evidence_refs: list[EvidenceReference] = Field(default_factory=list)
    evidence_status: Literal["unverified", "verified"] | None = None


class ReportObservation(BaseModel):
    label: str
    finding: str
    evidence: str = ""
    limit: str = ""
    location: EvidenceLocation | None = None


class InterviewFollowUp(BaseModel):
    when: str
    question: str


class InterviewQuestion(BaseModel):
    target: str
    question: str
    follow_up: str = ""
    signals: str = ""  # legacy reports
    evidence: str = ""
    location: EvidenceLocation | None = None
    requirement: str = ""
    topic: Literal["jd", "project", "theme", "focus"] | None = None
    gap: str = ""
    candidate_preparation: str = ""
    follow_ups: list[InterviewFollowUp] = Field(default_factory=list, max_length=3)


class RequirementCheck(BaseModel):
    requirement: str
    status: Literal["supported", "partial", "missing", "conflict"]
    evidence: str = ""
    reason: str = ""
    location: EvidenceLocation | None = None
    hard_gate: bool = False
    evidence_status: Literal["unverified"] | None = None
    decision_role: Literal["screen", "interview"] | None = None


class ProjectMatch(BaseModel):
    title: str = Field(min_length=1, max_length=150)
    relation: Literal["direct", "transferable", "gap"]
    relevance: str = Field(min_length=1, max_length=500)
    contribution: str = Field(default="", max_length=500)
    outcome: str = Field(default="", max_length=500)
    gap: str = Field(default="", max_length=500)
    requirements: list[str] = Field(default_factory=list, max_length=6)
    evidence: str = Field(default="", max_length=600)
    location: EvidenceLocation | None = None
    evidence_parts: list[str] = Field(default_factory=list, max_length=4)
    evidence_refs: list[EvidenceReference] = Field(default_factory=list)
    evidence_status: Literal["unverified", "verified"] | None = None


class AnalysisReport(BaseModel):
    summary: str
    observations: list[ReportObservation] = Field(default_factory=list, max_length=15)
    questions: list[InterviewQuestion] = Field(default_factory=list, max_length=6)
    candidate_questions: list[str] = Field(default_factory=list, max_length=4)
    project_matches: list[ProjectMatch] = Field(default_factory=list, max_length=5)


class DimensionEvaluation(BaseModel):
    scores: list[DimensionScore]
    report: Optional[AnalysisReport] = None


class ResumeAssessment(DimensionEvaluation):
    resume: ResumeStructured
    required_checks: list[RequirementCheck] = Field(default_factory=list)
    customer_checks: list[RequirementCheck] = Field(default_factory=list)


# ─── Evaluation Schema ─────────────────────────────────────────────────────────

class MatchSummary(BaseModel):
    evidence_score: int = Field(ge=0, le=100)
    covered_points: int = Field(ge=0, le=100)
    verdict: Literal["gate_conflict", "needs_review", "strong", "moderate", "low"]
    reason: str


class EvaluationResult(BaseModel):
    fit_score: int | None = Field(..., ge=0, le=100)
    explanation: list[str] = Field(..., max_length=3)
    dimensions: list[DimensionScore] = Field(default_factory=list)
    rubric: list[ScoringDimension] = Field(default_factory=list)
    report: Optional[AnalysisReport] = None
    required_checks: list[RequirementCheck] = Field(default_factory=list)
    customer_checks: list[RequirementCheck] = Field(default_factory=list)
    common_questions: list[InterviewQuestion] = Field(default_factory=list)
    match_summary: MatchSummary | None = None
    analysis_source: Literal["model", "cache"] | None = None
    jd_warnings: list[str] = Field(default_factory=list)

    @property
    def needs_review(self) -> bool:
        if self.match_summary:
            return self.match_summary.verdict in {"gate_conflict", "needs_review"}
        return any(check.status != "supported" for check in self.required_checks)


class ScoreLines(BaseModel):
    excellent_above: int = Field(default=80, ge=1, le=99, strict=True)
    mismatch_below: int = Field(default=60, ge=1, le=99, strict=True)

    @model_validator(mode="after")
    def check_order(self):
        if self.mismatch_below >= self.excellent_above:
            raise ValueError("岗位不匹配线必须低于优秀线。")
        return self


class MatchPoint(BaseModel):
    title: str
    detail: str


class CandidateOutcome(BaseModel):
    match_points: list[MatchPoint] = Field(default_factory=list)
    mismatch_below: int | None = None
    initial_score: int | None = None
    current_score: int | None = None
    confirmed_at: str | None = None
    status: Literal["advance", "priority_review", "backup", "filtered", "other", "information_needed"]
    reason: str = ""


# ─── Session / Pipeline State ──────────────────────────────────────────────────

class CandidateResult(BaseModel):
    candidate_id: str
    resume_fingerprint: str | None = None
    outcome: CandidateOutcome | None = None
    file_name: str
    name: Optional[str] = None
    email: Optional[str] = None
    phone: Optional[str] = None
    score: Optional[int] = None
    explanation: list[str] = Field(default_factory=list)
    stage: str = "queued"  # queued | parsing | extracting | screening | evaluating | done | error | skipped | filtered | review
    error: Optional[str] = None
    parse_method: Optional[str] = None  # primary | ocr
    screening_outcome: Literal["ranked", "filtered", "review", "duplicate", "prescreen_skip", "error"] = "ranked"
    screening_reason: Optional[str] = None
    graduation_year_info: CandidateGraduationYearInfo = Field(default_factory=CandidateGraduationYearInfo)
    preview_available: bool = False
    analysis: Optional[EvaluationResult] = None
    initial_screen: Optional[dict[str, str]] = None

    @property
    def evidence_score(self) -> int | None:
        match = self.analysis.match_summary if self.analysis else None
        return match.evidence_score if match else self.score


class ProcessedCandidateRecord(BaseModel):
    candidate: CandidateResult
    resume_structured: ResumeStructured = Field(default_factory=ResumeStructured)


class SessionInfo(BaseModel):
    session_id: str
    jd_hash: str
    total_files: int
    completed: int = 0
    failed: int = 0
    status: str = "processing"  # processing | done
    theme_title: str = "通用简历分析"
    role_title: str = ""
    filtered: int = 0
    history_saved: bool = False


# ─── API Request/Response Models ──────────────────────────────────────────────

class ParseJDRequest(BaseModel):
    conflicts: list[JobConflict] = Field(default_factory=list)
    jd_text: str


class ParseJDResponse(BaseModel):
    jd_id: str
    structured: JobDescriptionStructured
    scoring_schema: ScoringSchema
    summary: str = ""


class LegacyJobRequirement(BaseModel):
    requirement: str
    statement: str


def normalize_hard_gates(gates: list[str]) -> list[str]:
    if not isinstance(gates, list) or any(not isinstance(gate, str) for gate in gates):
        raise ValueError("岗位硬门槛必须是文字列表。")
    normalized = list(dict.fromkeys(gate.strip() for gate in gates if gate.strip()))
    if len(normalized) > 10 or any(len(gate) > 200 for gate in normalized):
        raise ValueError("岗位硬门槛最多 10 项，每项最多 200 字。")
    return normalized


class SavedJobProfile(BaseModel):
    name: str
    jd_text: str
    structured: JobDescriptionStructured
    scoring_schema: ScoringSchema
    created_at: str
    updated_at: str
    summary: str = ""
    interview_focus: str = ""
    hard_gates: list[str] = Field(default_factory=list)
    initial_rules: list[LegacyJobRequirement] | None = None

    _normalize_hard_gates = field_validator("hard_gates", mode="before")(normalize_hard_gates)


class SavedJobProfileSummary(BaseModel):
    name: str
    role_title: str
    updated_at: str


class SaveJobProfileRequest(BaseModel):
    name: str
    jd_text: str
    structured: JobDescriptionStructured
    scoring_schema: ScoringSchema
    summary: str = Field(default="", max_length=2500)
    interview_focus: str = Field(default="", max_length=500)
    hard_gates: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def confirmed_requirements(self):
        confirmed_job_text(self.jd_text, self.structured.conflicts)
        return self

    _normalize_hard_gates = field_validator("hard_gates", mode="before")(normalize_hard_gates)


class SaveJobProfileResponse(BaseModel):
    job: SavedJobProfile


class ListSavedJobsResponse(BaseModel):
    jobs: list[SavedJobProfileSummary]


class GetSavedJobResponse(BaseModel):
    job: SavedJobProfile


class StartProcessingResponse(BaseModel):
    session_id: str
    total_files: int
    message: str
    skipped: list[str] = Field(default_factory=list)


# ─── WebSocket Message Types ───────────────────────────────────────────────────

class WSProgressMessage(BaseModel):
    type: str = "progress"
    session_id: str
    candidate_id: str
    stage: str
    message: str
    data: Optional[dict[str, Any]] = None


class WSResultMessage(BaseModel):
    type: str = "result"
    session_id: str
    candidate_id: str
    result: dict[str, Any]


class WSCompleteMessage(BaseModel):
    type: str = "complete"
    session_id: str
    total: int
    completed: int
    failed: int
