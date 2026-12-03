import axios, { type AxiosProgressEvent } from 'axios'
import type { JobBoardSettings } from '../types'
import type { ArchiveFormat, BatchCounts, BatchDetail, BatchSummary, CandidateReview, FollowUpStatus, HistoryCandidate, InterviewExchange, InterviewRecord, JDStructured, ReportFormat, SavedJobProfile, SavedJobSummary, ScoringSchema, ScreeningRule, Stage, TranscriptPreview, WSResultMsg } from '../types'

const BASE = import.meta.env.VITE_API_URL || ''

export const api = axios.create({ baseURL: BASE })

export async function parseJD(jdText: string, conflicts?: JDStructured['conflicts'], signal?: AbortSignal) {
  const res = await api.post('/api/jobs/parse', { jd_text: jdText, conflicts }, { signal, timeout: 190000 })
  return res.data as { jd_id: string; structured: JDStructured; scoring_schema: ScoringSchema; summary: string }
}

export async function previewJD(jdText: string) {
  return (await api.post('/api/jobs/preview', { jd_text: jdText })).data as JDStructured
}

export async function listSavedJobs() {
  const res = await api.get('/api/jobs/saved')
  return (res.data as { jobs: SavedJobSummary[] }).jobs
}

export async function getSavedJob(name: string) {
  const res = await api.get(`/api/jobs/saved/${encodeURIComponent(name)}`)
  return (res.data as { job: SavedJobProfile }).job
}

export async function saveJobProfile(payload: {
  name: string
  jd_text: string
  structured: JDStructured
  scoring_schema: ScoringSchema
  summary?: string
  interview_focus?: string
  hard_gates?: string[]
  initial_rules?: ScreeningRule[] | null
}, existingName?: string) {
  const res = existingName ? await api.put(`/api/jobs/saved/${encodeURIComponent(existingName)}`, payload) :
    await api.post('/api/jobs/saved', payload)
  return (res.data as { job: SavedJobProfile }).job
}

export async function deleteSavedJob(name: string) {
  await api.delete(`/api/jobs/saved/${encodeURIComponent(name)}`)
}

export type JobDraftEdits = {
  jd_text: string
  preview: JDStructured | null
  dimensions: ScoringSchema['dimensions']
  score_source: ScoringSchema['generation_source']
  anchor_drafts: Record<string, string>
  save_name: string
  summary: string
  interview_focus: string
  required_skills: string
  hard_gates: string
  prescreen_text: string
  skip_unrelated: boolean
  needs_score_update: boolean
  pending_choice: { index: number; quote: string } | null
  new_dimension: { label: string; description: string; max_points: string } | null
  parse_proof: string
}

export type FeishuJobDraft = {
  id: string
  revision: number
  original_text: string
  status: 'parsing' | 'review' | 'failed' | 'saved'
  parsed: Awaited<ReturnType<typeof parseJD>> | null
  parse_proof: string
  error: string | null
  review_edits: JobDraftEdits | null
  saved_job_name: string | null
}

// Feishu review uses cookies scoped to this draft on the workbench origin.
const draftApi = axios.create()
const draftUrl = (id: string) => `/api/job-drafts/${encodeURIComponent(id)}`
export const feishuDraftLogin = (id: string) => draftUrl(id) + '/auth'

export async function getFeishuJobDraft(id: string, signal?: AbortSignal) {
  return (await draftApi.get<FeishuJobDraft>(draftUrl(id), { signal })).data
}

export async function deferFeishuJobDraft(id: string, revision: number, edits: JobDraftEdits) {
  return (await draftApi.patch<FeishuJobDraft>(draftUrl(id), { revision, edits })).data
}

export async function parseFeishuJobDraft(id: string, jdText: string, conflicts?: JDStructured['conflicts'], parseProof = '', signal?: AbortSignal) {
  return (await draftApi.post<{ result: Awaited<ReturnType<typeof parseJD>>; parse_proof: string }>(draftUrl(id) + '/parse',
    { jd_text: jdText, conflicts, parse_proof: parseProof }, { signal, timeout: 190000 })).data
}

export async function previewFeishuJobDraft(id: string, jdText: string) {
  return (await draftApi.post<JDStructured>(draftUrl(id) + '/preview', { jd_text: jdText })).data
}

export async function prescreenFeishuJobDraft(id: string, jdText: string, conflicts: JDStructured['conflicts'], signal: AbortSignal) {
  return (await draftApi.post<{ conditions: string[] }>(draftUrl(id) + '/prescreen/defaults',
    { jd_text: jdText, conflicts }, { signal, timeout: 180000 })).data.conditions
}

export async function saveFeishuJobDraft(id: string, revision: number, profile: Parameters<typeof saveJobProfile>[0], parseProof: string) {
  return (await draftApi.post<{ job: SavedJobProfile }>(draftUrl(id) + '/save', { revision, profile, parse_proof: parseProof })).data.job
}

export async function processResumes(
  jdText: string,
  files: File[],
  scoringSchema?: unknown,
  savedJobName?: string,
  interviewFocus?: string,
  roundFocus?: string,
  hardGates?: string[],
  forceReanalysis = false,
  onUploadProgress?: (event: AxiosProgressEvent) => void,
) {
  const form = new FormData()
  form.append('jd_text', jdText)
  if (scoringSchema) form.append('scoring_schema_json', JSON.stringify(scoringSchema))
  if (interviewFocus !== undefined) form.append('interview_focus', interviewFocus)
  if (roundFocus) form.append('round_focus', roundFocus)
  if (hardGates !== undefined) form.append('hard_gates_json', JSON.stringify(hardGates))
  if (forceReanalysis) form.append('force_reanalysis', 'true')
  if (savedJobName) form.append('saved_job_name', savedJobName)
  if (onUploadProgress) form.append('queue', 'true')
  files.forEach(f => form.append('files', f))
  const res = await api.post('/api/resumes/process', form, {
    headers: { 'Content-Type': 'multipart/form-data' },
    onUploadProgress,
  })
  return res.data as { session_id: string; total_files: number; message: string; skipped: string[] }
}

export type AnalysisTask = {
  archived_at?: string
  id: string
  job_name: string
  status: 'queued' | 'running' | 'done' | 'failed' | 'interrupted'
  position: number | null
  total: number
  completed: number
  failed: number
  skipped: number
  upload_skipped: string[]
  detail: string
  created_at: string
}

export async function listAnalysisTasks() {
  return (await api.get<{ tasks: AnalysisTask[] }>('/api/resumes/queue', { timeout: 5000 })).data.tasks
}

export async function retryAnalysisTask(id: string) {
  await api.post(`/api/resumes/queue/${id}/retry`)
}

export async function getResumeResults(sessionId: string) {
  const res = await api.get(`/api/resumes/results/${sessionId}`)
  return res.data as { status: string; history_saved?: boolean; results: WSResultMsg['result'][]; progress?: {
    candidate_id: string; file_name: string; stage: Stage
  }[] }
}

export function getAnalysisReportUrl(sessionId: string, candidateId: string, format: ReportFormat) {
  return `${BASE}/api/resumes/report/${sessionId}/${candidateId}.${format}`
}

export function getExportUrl(sessionId: string) {
  return `${BASE}/api/export/${sessionId}`
}

export function createWebSocket(sessionId: string): WebSocket {
  const wsBase = import.meta.env.VITE_WS_URL
    || (window.location.protocol === 'https:' ? 'wss://' : 'ws://') + window.location.host
  return new WebSocket(`${wsBase}/ws/${sessionId}`)
}

export function getResumePreviewUrl(sessionId: string, candidateId: string) {
  return `${BASE}/api/resumes/preview-file/${sessionId}/${candidateId}`
}

export function getHistoryOriginalPdfUrl(batchId: string, candidateId: string) {
  return `${BASE}/api/history/${batchId}/candidates/${candidateId}/original.pdf`
}

export function getHistoryOriginalDocxUrl(batchId: string, candidateId: string, download = false) {
  return `${BASE}/api/history/${batchId}/candidates/${candidateId}/original.docx${download ? '?download=true' : ''}`
}

export async function closeResumeSession(sessionId: string) {
  await api.delete(`/api/resumes/session/${sessionId}`)
}

export async function listHistory() {
  return (await api.get('/api/history')).data as { batches: BatchSummary[]; stats: BatchCounts & { batches: number; total: number } }
}

export async function getHistoryBatch(id: string) {
  return (await api.get(`/api/history/${id}`)).data as BatchDetail
}

export async function listHistoryCandidates() {
  return (await api.get<{ candidates: HistoryCandidate[] }>('/api/history/candidate-index')).data.candidates
}

export async function retryHistoryCandidate(batchId: string, candidateId: string, force: boolean, file?: File) {
  const form = new FormData()
  if (file) form.append('file', file)
  form.append('force_reanalysis', String(force))
  await api.post(`/api/resumes/history/${batchId}/candidates/${candidateId}/retry`, form)
}

export async function getJobBoardSettings() {
  return (await api.get<{ settings: Record<string, JobBoardSettings> }>('/api/history/job-board')).data.settings
}

export async function saveJobBoardSettings(job: string, settings: JobBoardSettings) {
  await api.put('/api/history/job-board', settings, { params: { job } })
}

export async function deleteHistoryJob(job: string) {
  await api.delete('/api/history/job-board', { params: { job, keep_profile: true } })
}

export async function deleteHistoryCandidate(batchId: string, candidateId: string) {
  await api.delete(`/api/history/${batchId}/candidates/${candidateId}`)
}

export async function saveCandidateReview(batchId: string, candidateId: string, review: CandidateReview) {
  return (await api.put(`/api/history/${batchId}/candidates/${candidateId}/review`, review)).data as CandidateReview
}

export async function previewInterviewTranscript(batchId: string, candidateId: string, text: string, useModel: boolean) {
  return (await api.post<TranscriptPreview>(`/api/history/${batchId}/candidates/${candidateId}/interview/import`,
    { text, use_model: useModel })).data
}

export async function generateInterview(batchId: string, candidateId: string, revision: number, exchanges: InterviewExchange[]) {
  return (await api.post<InterviewRecord>(`/api/history/${batchId}/candidates/${candidateId}/interview`, { revision, exchanges })).data
}

export async function reassessInterview(batchId: string, candidateId: string, revision: number, exchanges: InterviewExchange[]) {
  return (await api.post<InterviewRecord>(`/api/history/${batchId}/candidates/${candidateId}/interview/reassess`, { revision, exchanges })).data
}

export async function updateCandidateFollowUp(batchId: string, candidateId: string, status: FollowUpStatus) {
  await api.put(`/api/history/${batchId}/candidates/${candidateId}/follow-up`, { status })
}

export async function updateHistoryBatchStatus(id: string, status: BatchSummary['status']) {
  await api.patch(`/api/history/${id}/status`, { status })
}

export async function confirmInterview(batchId: string, candidateId: string, revision: number, dimensions: string[]) {
  return (await api.post<InterviewRecord>(`/api/history/${batchId}/candidates/${candidateId}/interview/confirm`, { revision, dimensions })).data
}

export async function publishInterview(batchId: string, candidateId: string, revision: number) {
  return (await api.post<InterviewRecord>(`/api/history/${batchId}/candidates/${candidateId}/interview/publish`, { revision })).data
}

export async function manageInterview(batchId: string, candidateId: string, revision: number, action: import('../types').InterviewManagement) {
  return (await api.post<InterviewRecord>(`/api/history/${batchId}/candidates/${candidateId}/interview/manage`, { revision, action })).data
}

export async function updateHistoryBatch(id: string, values: Pick<BatchSummary, 'title' | 'status' | 'note'>) {
  await api.patch(`/api/history/${id}`, values)
}

export async function deleteHistoryBatch(id: string) {
  await api.delete(`/api/history/${id}`)
}

export function getHistoryReportUrl(id: string, candidateId: string, format: 'html' | 'docx') {
  return `${BASE}/api/history/${id}/report/${candidateId}.${format}`
}

export async function downloadHistoryReports(id: string, candidateIds: string[], formats: ArchiveFormat[]) {
  const { data } = await api.post<Blob>(`/api/history/${id}/reports`, {
    candidate_ids: candidateIds, formats,
  }, { responseType: 'blob' })
  saveReportArchive(data, `resume-reports-${id}.zip`)
}

export async function downloadCrossBatchReports(candidates: Pick<HistoryCandidate, 'batch_id' | 'candidate_id'>[], formats: ArchiveFormat[]) {
  const { data } = await api.post<Blob>('/api/history/candidate-reports', { candidates, formats }, { responseType: 'blob' })
  saveReportArchive(data, 'resume-reports-cross-batch.zip')
}

function saveReportArchive(data: Blob, name: string) {
  const url = URL.createObjectURL(data)
  const link = document.createElement('a')
  link.href = url
  link.download = name
  link.click()
  window.setTimeout(() => URL.revokeObjectURL(url), 1000)
}
