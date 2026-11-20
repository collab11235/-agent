export type Stage =
  | 'queued'
  | 'parsing'
  | 'initial_screen'
  | 'extracting'
  | 'screening'
  | 'evaluating'
  | 'done'
  | 'error'
  | 'skipped'
  | 'filtered'
  | 'review'

export type ScreeningOutcome =
  | 'ranked'
  | 'filtered'
  | 'review'
  | 'prescreen_skip'
  | 'duplicate'
  | 'error'

export interface GraduationYearInfo {
  selected_degree?: string
  graduation_year?: number
  source: 'explicit' | 'inferred' | 'unknown' | 'not_applicable'
}

export interface CandidateProgress {
  outcome?: CandidateOutcome | null
  candidateId: string
  fileName: string
  name?: string
  email?: string
  phone?: string
  score?: number
  explanation?: string[]
  stage: Stage
  error?: string
  parseMethod?: string
  screeningOutcome: ScreeningOutcome
  screeningReason?: string
  graduationYearInfo: GraduationYearInfo
  previewAvailable: boolean
  analysis?: Evaluation
  initialScreen?: { requirement: string; evidence: string }
}

export type ThemePreset = 'general' | 'delivery' | 'impact' | 'custom'

export interface AnalysisTheme {
  preset: ThemePreset
  title: string
  focus: string
  dimensions?: ScoringDimension[]
}

export interface Evaluation {
  analysis_source?: 'model' | 'cache' | null
  jd_warnings?: string[]
  fit_score: number | null
  dimensions: ({ name: string; score: number; reason: string; gap?: string } & Citation)[]
  rubric: ScoringDimension[]
  required_checks?: RequirementCheck[]
  customer_checks?: RequirementCheck[]
  common_questions?: InterviewQuestion[]
  match_summary?: { evidence_score: number; covered_points?: number; verdict: MatchVerdict; reason: string } | null
  report?: {
    summary: string
    observations: ({ label: string; finding: string; limit: string } & Citation)[]
    questions: InterviewQuestion[]
    candidate_questions?: string[]
    project_matches?: ({
      title: string; relation: 'direct' | 'transferable' | 'gap'
      relevance: string; gap: string; requirements: string[]; contribution?: string; outcome?: string
    } & Citation)[]
  }
}

export type MatchVerdict = 'gate_conflict' | 'needs_review' | 'strong' | 'moderate' | 'low'
export type OutcomeStatus = 'advance' | 'priority_review' | 'backup' | 'filtered' | 'other'
export interface ScoreLines { excellent_above: number; mismatch_below: number }
export interface CandidateOutcome {
  match_points?: { title: string; detail: string }[]
  mismatch_below?: number | null
  initial_score: number | null
  current_score: number | null
  confirmed_at: string | null
  status: OutcomeStatus
  reason: string
}

export interface Citation {
  evidence: string
  evidence_status?: 'verified' | 'unverified' | null
  evidence_refs?: Citation[]
  location?: { label: string; page?: number | null; excerpt?: string } | null
}

export interface RequirementCheck extends Citation {
  requirement: string
  status: 'supported' | 'partial' | 'missing' | 'conflict'
  reason: string
  hard_gate?: boolean
  decision_role?: 'screen' | 'interview' | null
}

export interface InterviewQuestion extends Citation {
  requirement?: string
  target: string
  question: string
  follow_up?: string
  topic?: 'jd' | 'project' | 'theme' | 'focus' | null
  gap?: string
  candidate_preparation?: string
  follow_ups?: { when: string; question: string }[]
}

export interface CandidateReview {
  revision: number
  note: string
  questions: Record<string, { status: 'pending' | 'verified'; note: string }>
}

export interface InterviewExchange {
  kind: 'interviewer' | 'candidate'
  question: string
  answer: string
  reference: string
  matched_question?: string | null
}

export interface TranscriptPreview {
  exchanges: (InterviewExchange & { source: string; source_text?: string })[]
  unresolved: string[]
  method: 'rules' | 'model'
  warning?: string | null
}

export interface QuestionAssessment {
  exchange_index: number
  status: 'supports' | 'new_evidence' | 'conflict' | 'insufficient' | 'out_of_scope' | 'unanswered'
  reason: string
  quote: string
  dimension_names: string[]
}

export interface InterviewDraft {
  exchanges: InterviewExchange[]
  original_score: number | null
  proposed_score?: number | null
  dimensions: {
    name: string
    label: string
    max_points: number
    original_score: number | null
    suggestion: { score: number; reason: string; exchange_index: number; quote: string } | null
  }[]
  follow_ups: string[]
  question_assessments?: QuestionAssessment[]
}

export type InterviewManagement = 'discard_draft' | 'revoke_confirmed'

export interface InterviewRecord {
  revision: number
  draft: InterviewDraft | null
  confirmed: (InterviewDraft & { accepted_dimensions: string[]; score: number | null; confirmed_at: string }) | null
}

export interface WSProgressMsg {
  type: 'progress'
  session_id: string
  candidate_id: string
  stage: Stage
  message: string
  data?: Record<string, unknown>
}

export interface WSResultMsg {
  type: 'result'
  session_id: string
  candidate_id: string
  result: {
    candidate_id: string
    outcome?: CandidateOutcome | null
    has_original_pdf?: boolean
    file_name: string
    name?: string
    email?: string
    phone?: string
    score?: number
    explanation?: string[]
    stage: Stage
    error?: string
    parse_method?: string
    screening_outcome: ScreeningOutcome
    screening_reason?: string
    graduation_year_info?: GraduationYearInfo
    preview_available?: boolean
    analysis?: Evaluation
    initial_screen?: { requirement: string; evidence: string }
  }
}

export interface WSCompleteMsg {
  type: 'complete'
  session_id: string
  total: number
  completed: number
  failed: number
}

export type WSMessage = WSProgressMsg | WSResultMsg | WSCompleteMsg

export interface JobConflict {
  question: string
  quotes: string[]
  selected?: string | null
}

export interface JDStructured {
  prescreen?: { conditions: string[]; skip_unrelated: boolean }
  citations?: { item: string; quote: string }[]
  conflicts?: JobConflict[]
  role_title: string
  seniority_level?: string
  required_skills: string[]
  preferred_skills: string[]
  min_years_experience?: number
  preferred_years_experience?: number
  education_requirements?: {
    level?: string
    field?: string
    required?: boolean
  }
  responsibilities: string[]
  keywords: string[]
}

export interface ScoringDimension {
  name: string
  label: string
  description: string
  max_points: number
  anchors?: string[]
}

export interface ScoringSchema {
  dimensions: ScoringDimension[]
  generation_source?: 'ai' | 'fallback' | null
}

export interface SavedJobSummary {
  name: string
  role_title: string
  updated_at: string
}

export interface SavedJobProfile {
  name: string
  jd_text: string
  structured: JDStructured
  scoring_schema: ScoringSchema
  created_at: string
  updated_at: string
  summary?: string
  interview_focus?: string
  hard_gates?: string[]
  initial_rules?: ScreeningRule[] | null
}

export interface ScreeningRule { requirement: string; statement: string }
export type ReportFormat = 'html' | 'docx'
export type ArchiveFormat = ReportFormat | 'pdf' | 'original_docx'

export type AppStep = 'jd' | 'upload' | 'processing' | 'results'

export type BatchStatus = 'pending' | 'in_progress' | 'reviewed' | 'completed' | 'archived'
export type FollowUpStatus = 'awaiting_interview' | 'interviewed' | 'reviewed'
export interface JobBoardSettings {
  display_name: string
  status: 'open' | 'paused' | 'closed'
  hidden: boolean
}
export type BatchCounts = { passed: number; scored: number; review: number; filtered: number; other: number; high: number; advance: number; information_needed: number }
export interface HistoryJobVersion {
  job_name: string
  jd_version: string
  jd_known: boolean
  rubric_version: string
  score_lines: ScoreLines
}
export interface HistoryCandidate extends HistoryJobVersion {
  batch_id: string
  batch_title: string
  created_at: string
  candidate_id: string
  file_name: string
  name: string | null
  has_report: boolean
  has_original_pdf: boolean
  has_original_docx?: boolean
  resume_fingerprint: string | null
  outcome: CandidateOutcome
  follow_up_status: FollowUpStatus
  stage: Stage
  screening_outcome: ScreeningOutcome
  has_retry_original: boolean
  has_retry_configuration: boolean
}
export interface BatchSummary extends HistoryJobVersion {
  id: string
  title: string
  role: string
  theme: string
  created_at: string
  elapsed: number
  total: number
  counts: BatchCounts
  status: BatchStatus
  note: string
}
export interface BatchDetail extends BatchSummary {
  analysis_feedback?: Record<string, FeedbackRecord[]>
  candidates: WSResultMsg['result'][]
  candidate_reviews?: Record<string, CandidateReview>
  interview_reviews?: Record<string, InterviewRecord>
  configuration: {
    job_name?: string
    job_description?: string
    theme?: AnalysisTheme
    interview_focus?: string
    round_focus?: string
    scoring_schema?: ScoringSchema
  }
}


export interface FeedbackRecord {
  request_id: string
  kind: 'missed_evidence' | 'overstated' | 'new_information'
  section: 'dimensions' | 'required_checks' | 'customer_checks'
  index: number
  note: string
  evidence: string
  created_at: string
  status: 'pending_review' | 'accepted' | 'dismissed'
  expected_status?: 'supported' | 'partial' | 'missing' | 'conflict' | null
  expected_score?: number | null
  review_reason?: string
  reviewed_at?: string
  item_snapshot: { name?: string; requirement?: string; status?: string; score?: number; reason?: string; evidence?: string; location?: { label: string } | null }
}
