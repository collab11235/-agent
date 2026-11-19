import { useState } from 'react'
import { api } from '../api/client'
import type { FeedbackRecord } from '../types'

export const feedbackLabels = { missed_evidence: '漏看了原文', overstated: '结论说过头了', new_information: '面试新增事实' }
export const feedbackStatuses = { pending_review: '待审核', accepted: '已确认', dismissed: '未采用' }
export const judgmentLabels: Record<string, string> = { supported: '支持', partial: '部分支持', missing: '未披露', conflict: '明确冲突' }
export function FeedbackReview({ record, batchId, candidateId, onSaved }: {
  record: FeedbackRecord; batchId: string; candidateId: string; onSaved: (record: FeedbackRecord) => void
}) {
  const [reason, setReason] = useState(record.review_reason || '')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  async function decide(status: 'accepted' | 'dismissed') {
    setBusy(true); setError('')
    try {
      const result = await api.put<FeedbackRecord>(`/api/history/${batchId}/candidates/${candidateId}/analysis-feedback/${record.request_id}`, { status, reason })
      onSaved(result.data)
    } catch { setError('审核保存失败，请检查连接后重试。') }
    finally { setBusy(false) }
  }
  return <div className="space-y-3 text-sm">
    <p className="font-semibold">{feedbackLabels[record.kind]} · {record.item_snapshot.requirement || record.item_snapshot.name}</p>
    <div className="rounded-lg bg-slate-50 p-3"><p className="work-muted">AI 原始判断</p>
      <p>{record.item_snapshot.status ? judgmentLabels[record.item_snapshot.status] : record.item_snapshot.score != null ? `${record.item_snapshot.score} 分` : '旧记录未保存判断'}</p>
      <p className="whitespace-pre-wrap">{record.item_snapshot.reason}</p></div>
    <blockquote className="border-l-2 border-brand-300 bg-blue-50/50 p-3 whitespace-pre-wrap">{record.evidence || record.item_snapshot.evidence || '未提供引文，请对照原始简历后审核。'}</blockquote>
    <p className="whitespace-pre-wrap">反馈理由：{record.note}</p>
    <p>人工期望：{record.expected_status ? judgmentLabels[record.expected_status] : record.expected_score != null ? `${record.expected_score} 分` : '未标注'}</p>
    <p className="work-muted">{record.kind === 'new_information' ? '新增事实请通过信息补充生成并确认复评，不计入原文纠错样本。' : '确认后用于积累评估样本；此操作不改变原报告评分。'}</p>
    <p>当前状态：{feedbackStatuses[record.status]}{record.reviewed_at && ` · ${new Date(record.reviewed_at).toLocaleString()}`}</p>
    <label className="block">审核理由<textarea className="work-input mt-1 w-full" rows={3} maxLength={2000} value={reason} onChange={e => setReason(e.target.value)} disabled={busy} /></label>
    {error && <p role="alert" className="text-red-700">{error}</p>}
    <div className="flex flex-wrap gap-2">
      <button className="work-button work-primary" disabled={busy || !reason.trim() || record.status === 'accepted'} onClick={() => void decide('accepted')}>确认反馈</button>
      <button className="work-button" disabled={busy || !reason.trim() || record.status === 'dismissed'} onClick={() => void decide('dismissed')}>不采用</button>
    </div>
  </div>
}
