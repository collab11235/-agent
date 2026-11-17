import { useEffect, useState } from 'react'
import { isAxiosError } from 'axios'
import { getHistoryBatch, saveCandidateReview } from '../api/client'
import type { CandidateOutcome, CandidateReview, Evaluation, InterviewRecord } from '../types'
import { CandidateBrief } from './CandidateBrief'
import { WorkbenchDialog } from './WorkbenchDialog'
import { InterviewReassessment } from './InterviewReassessment'

const emptyReview: CandidateReview = { revision: 0, note: '', questions: {} }

export function CandidateReviewDialog({ batchId, candidateId, name, analysis, previewUrl, onSaved, onConfirmed, onClose }: {
  batchId: string; candidateId: string; name: string; analysis: Evaluation;
  previewUrl?: string; onSaved?: (review: CandidateReview) => void; onClose: () => void
  onConfirmed?: () => void
}) {
  const [review, setReview] = useState<CandidateReview | null>(null)
  const [busy, setBusy] = useState(false)
  const [interviewBusy, setInterviewBusy] = useState(false)
  const [interview, setInterview] = useState<InterviewRecord>()
  const [outcome, setOutcome] = useState<CandidateOutcome | null>()
  const [error, setError] = useState('')

  useEffect(() => {
    let active = true
    void getHistoryBatch(batchId).then(batch => {
      if (active) {
        setInterview(batch.interview_reviews?.[candidateId])
        setOutcome(batch.candidates.find(candidate => candidate.candidate_id === candidateId)?.outcome)
        setReview(batch.candidate_reviews?.[candidateId] || emptyReview)
      }
    }).catch(() => {
      if (active) setError('无法读取复核记录，请重新打开该候选人。')
    })
    return () => { active = false }
  }, [batchId, candidateId])

  async function save() {
    if (!review) return
    setBusy(true)
    setError('')
    try {
      const saved = await saveCandidateReview(batchId, candidateId, review)
      onSaved?.(saved)
      onClose()
    } catch (failure) {
      setError(isAxiosError(failure) && failure.response?.status === 409
        ? '其他人已更新这份记录。请记下本次内容，重新打开候选人后再保存。'
        : '复核记录保存失败，请稍后重试。')
    } finally {
      setBusy(false)
    }
  }

  const locked = busy || interviewBusy
  return <WorkbenchDialog title={`${name} · 信息补充`} onClose={onClose} busy={locked}
    footer={<>
      <button type="button" className="work-button" disabled={locked} onClick={onClose}>关闭</button>
      <button type="button" className="work-button work-primary" disabled={!review || locked}
        onClick={() => void save()}>{busy ? '正在保存…' : '保存备注与核验记录'}</button>
    </>}
  >
    {review ? <fieldset className="space-y-4" disabled={locked}>
      <InterviewReassessment batchId={batchId} candidateId={candidateId} analysis={analysis}
        initial={interview} onBusyChange={setInterviewBusy} onConfirmed={() => {
          onConfirmed?.()
          void getHistoryBatch(batchId).then(batch => setOutcome(batch.candidates.find(candidate => candidate.candidate_id === candidateId)?.outcome)).catch(() => {})
        }} />
      <details className="rounded-xl border border-slate-200 p-4">
        <summary className="cursor-pointer font-semibold text-slate-900">查看候选人分析与提问</summary>
        <div className="mt-4">
          <CandidateBrief analysis={analysis} outcome={outcome} previewUrl={previewUrl} editor={{ value: review, onChange: setReview }} />
        </div>
      </details>
      <label className="block">候选人总备注
        <textarea className="work-input block w-full" value={review.note} maxLength={1500} rows={3}
          onChange={e => setReview({ ...review, note: e.target.value })} />
      </label>
    </fieldset> : !error && <p role="status">正在载入复核记录…</p>}
    {error && <p role="alert" className="mt-3 text-red-700">{error}</p>}
  </WorkbenchDialog>
}
