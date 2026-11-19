import { useEffect, useState } from 'react'
import { Loader2 } from 'lucide-react'
import { getHistoryBatch } from '../api/client'
import type { BatchDetail, CandidateOutcome, Evaluation } from '../types'
import { CandidateBrief } from './CandidateBrief'
import { WorkbenchDialog } from './WorkbenchDialog'
import { AnalysisFeedback } from './AnalysisFeedback'
import { InterviewReassessment } from './InterviewReassessment'

export function CandidateReviewDialog({ batchId, candidateId, name, analysis, previewUrl, onConfirmed, onClose }: {
  batchId: string
  candidateId: string
  name: string
  analysis: Evaluation
  previewUrl?: string
  onConfirmed?: () => void
  onClose: () => void
}) {
  const [detail, setDetail] = useState<BatchDetail>()
  const [outcome, setOutcome] = useState<CandidateOutcome | null>()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  useEffect(() => {
    let active = true
    void getHistoryBatch(batchId).then(batch => {
      if (active) {
        setDetail(batch)
        setOutcome(batch.candidates.find(row => row.candidate_id === candidateId)?.outcome)
      }
    }).catch(() => {
      if (active) setError('无法读取信息补充记录，请重新打开。')
    })
    return () => { active = false }
  }, [batchId, candidateId])

  const priorNote = detail?.candidate_reviews?.[candidateId]?.note
  return <WorkbenchDialog title={name + ' · 信息补充'} onClose={onClose} busy={busy}
    footer={<button type="button" className="work-button" disabled={busy} onClick={onClose}>关闭</button>}>
    {detail ? <fieldset className="space-y-4" disabled={busy}>
      <AnalysisFeedback key={`${batchId}:${candidateId}`} batchId={batchId} candidateId={candidateId}
        analysis={analysis} initial={detail.analysis_feedback?.[candidateId]} />
      <InterviewReassessment batchId={batchId} candidateId={candidateId}
        initial={detail.interview_reviews?.[candidateId]} onBusyChange={setBusy} onConfirmed={() => {
          onConfirmed?.()
          void getHistoryBatch(batchId).then(batch => {
            setOutcome(batch.candidates.find(row => row.candidate_id === candidateId)?.outcome)
          }).catch(() => {})
        }} />
      <details className="rounded-xl border border-slate-200 p-4">
        <summary className="cursor-pointer font-semibold text-slate-900">查看候选人分析与提问</summary>
        <div className="mt-4"><CandidateBrief analysis={analysis} outcome={outcome} previewUrl={previewUrl} /></div>
        {priorNote && <p className="mt-3 whitespace-pre-wrap text-sm text-slate-600">历史备注 · {priorNote}</p>}
      </details>
    </fieldset> : error ? <p role="alert" className="work-alert work-alert-error">{error}</p> : <p role="status" className="work-muted flex items-center gap-1.5"><Loader2 aria-hidden="true" className="size-4 animate-spin text-brand-500" />正在载入记录…</p>}
  </WorkbenchDialog>
}
