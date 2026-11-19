import { CandidateDocuments } from './CandidateDocuments'
import { useEffect, useState } from 'react'
import { api, listHistoryCandidates } from '../api/client'
import type { FeedbackRecord, HistoryCandidate } from '../types'
import { latestCandidateResults } from './HistoryCandidateIndex'
import { CandidateReviewDialog } from './CandidateReviewDialog'

interface PendingOverview {
  stats: { pending: number }
  records: (FeedbackRecord & { job: string; candidate_name: string; batch_id: string; candidate_id: string })[]
}

export function PendingReviews({ onOpen }: { onOpen: () => void }) {
  const [data, setData] = useState<PendingOverview>()
  const [error, setError] = useState(false)
  useEffect(() => {
    const request = new AbortController()
    api.get<PendingOverview>('/api/flywheel', { signal: request.signal })
      .then(response => setData(response.data)).catch(() => { if (!request.signal.aborted) setError(true) })
    return () => request.abort()
  }, [])
  const recent = data?.records.filter(item => item.status === 'pending_review')
    .sort((a, b) => b.created_at.localeCompare(a.created_at)).slice(0, 2)
  return <aside className="work-card">
    <h2 className="work-heading desk-card-heading">待办复核</h2>
    <div className="flex items-center justify-between gap-3 rounded-xl bg-slate-800 p-4 text-white">
      <div><strong className="text-3xl tabular-nums">{data?.stats.pending ?? '—'}</strong>
        <p className="text-sm text-slate-200">{error ? '待办暂不可用' : !data ? '正在读取…' : '条反馈等待人工审核'}</p></div>
      <button type="button" className="rounded-lg border border-slate-500 px-3 py-2 text-sm font-semibold hover:bg-slate-700" onClick={onOpen}>去审核 ›</button>
    </div>
    {recent?.map(item => <div key={item.batch_id + item.candidate_id + item.request_id} className="flex items-center justify-between gap-3 border-b border-slate-100 py-3 last:border-0">
      <div className="min-w-0"><p className="truncate text-sm font-semibold">{item.candidate_name} · {item.job}</p>
        <p className="work-muted truncate">{item.item_snapshot.requirement || item.item_snapshot.name || item.note}</p></div>
      <span className="shrink-0 rounded-md bg-amber-50 px-2 py-1 text-xs text-amber-800">待审核</span>
    </div>)}
    {data?.stats.pending === 0 && <p className="work-muted mt-3">当前反馈已处理完毕。</p>}
  </aside>
}

export function RecentCandidates({ revision, onHistory, onReviewClosed }: { revision: number; onHistory: () => void; onReviewClosed: () => void }) {
  const [rows, setRows] = useState<HistoryCandidate[]>()
  const [error, setError] = useState(false)
  const [document, setDocument] = useState<HistoryCandidate>()
  const [review, setReview] = useState<HistoryCandidate>()
  useEffect(() => {
    let active = true
    listHistoryCandidates().then(items => {
      if (active) setRows(latestCandidateResults(items).sort((a, b) => b.created_at.localeCompare(a.created_at)).slice(0, 5))
    }).catch(() => { if (active) setError(true) })
    return () => { active = false }
  }, [revision])
  return <section className="work-card">
    <div className="desk-card-heading flex items-center justify-between"><h2 className="work-heading">近期候选人</h2>
      <button className="desk-link" onClick={onHistory}>全部记录 ›</button></div>
    {rows?.length ? <table className="work-table"><thead><tr>
      {['候选人', '应聘岗位', '初评得分', '操作'].map(label => <th key={label}>{label}</th>)}
    </tr></thead><tbody>{rows.map(row => <tr key={row.batch_id + row.candidate_id}>
      <td><span className="mr-2 inline-grid size-8 place-items-center rounded-lg bg-slate-100 font-semibold text-slate-600" aria-hidden="true">{(row.name || row.file_name).slice(0, 1)}</span><b>{row.name || row.file_name}</b></td>
      <td>{row.job_name}</td><td>{row.outcome.initial_score ?? '—'}</td>
      <td><div className="flex gap-2"><button className="work-button" onClick={() => setDocument(row)}>查看简历</button>{row.has_report ? <button className="work-button" onClick={() => setReview(row)}>复核与补充</button> : <span className="work-muted">暂无报告</span>}</div></td>
    </tr>)}</tbody></table> : <p className="work-muted">{error ? '近期记录暂不可用。' : rows ? '暂无候选人记录。' : '正在读取候选人…'}</p>}
    {document && <CandidateDocuments row={{ batchId: document.batch_id, candidateId: document.candidate_id,
      name: document.name, fileName: document.file_name, hasReport: document.has_report, hasOriginalPdf: document.has_original_pdf,
      hasOriginalDocx: document.has_original_docx, fingerprint: document.resume_fingerprint }} initialView="original" onRestored={onReviewClosed} onClose={() => setDocument(undefined)} />}
    {review && <CandidateReviewDialog batchId={review.batch_id} candidateId={review.candidate_id} name={review.name || review.file_name}
      onClose={() => { setReview(undefined); onReviewClosed() }} />}
  </section>
}
