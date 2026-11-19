import { useState } from 'react'
import { api } from '../api/client'
import type { Evaluation, FeedbackRecord } from '../types'

const labels = { missed_evidence: '漏看了原文', overstated: '结论说过头了', new_information: '沟通后有了新信息' }

export function AnalysisFeedback({ batchId, candidateId, analysis, initial = [] }: {
  batchId: string; candidateId: string; analysis: Evaluation; initial?: FeedbackRecord[]
}) {
  const [records, setRecords] = useState(initial)
  const [kind, setKind] = useState<FeedbackRecord['kind']>('missed_evidence')
  const [target, setTarget] = useState('')
  const [note, setNote] = useState('')
  const [evidence, setEvidence] = useState('')
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState('')
  const [pending, setPending] = useState<{ signature: string; id: string }>()
  const targets = [
    ...(analysis.required_checks || []).map((item, index) => ({ value: `required_checks:${index}`, label: `必备条件 · ${item.requirement}` })),
    ...(analysis.customer_checks || []).map((item, index) => ({ value: `customer_checks:${index}`, label: `客户要求 · ${item.requirement}` })),
    ...analysis.dimensions.map((item, index) => ({ value: `dimensions:${index}`, label: `评分维度 · ${item.name}` })),
  ]

  async function save() {
    setBusy(true)
    setMessage('')
    const signature = JSON.stringify([kind, target, note.trim(), evidence.trim()])
    const requestId = pending?.signature === signature ? pending.id : crypto.randomUUID()
    setPending({ signature, id: requestId })
    const [section, index] = target.split(':')
    try {
      const result = await api.post<FeedbackRecord>(`/api/history/${batchId}/candidates/${candidateId}/analysis-feedback`, {
        request_id: requestId, kind, section, index: Number(index), note: note.trim(), evidence: evidence.trim(),
      })
      setRecords(previous => previous.some(item => item.request_id === result.data.request_id) ? previous : [...previous, result.data])
      setNote('')
      setEvidence('')
      setPending(undefined)
      setMessage('反馈已保存，等待复核。需要调整评分时，请在信息补充中生成并确认复评。')
    } catch {
      setMessage('保存未确认，请重试。相同内容重试会沿用请求编号。')
    } finally {
      setBusy(false)
    }
  }

  async function review(record: FeedbackRecord, status: 'accepted' | 'dismissed') {
    setBusy(true)
    setMessage('')
    try {
      const result = await api.put<FeedbackRecord>(`/api/history/${batchId}/candidates/${candidateId}/analysis-feedback/${record.request_id}`, { status })
      setRecords(previous => previous.map(item => item.request_id === record.request_id ? result.data : item))
      setMessage('审核结果已保存。')
    } catch {
      setMessage('审核保存失败，请重试。')
    } finally {
      setBusy(false)
    }
  }

  return <section className="rounded-xl border border-slate-200 p-4 space-y-3" aria-label="分析反馈">
    <h3 className="font-semibold text-slate-900">纠正分析或补充事实</h3>
    <fieldset disabled={busy} className="space-y-3">
      <label className="block text-sm">反馈类型
        <select className="work-input mt-1 w-full" value={kind} onChange={event => setKind(event.target.value as FeedbackRecord['kind'])}>
          {Object.entries(labels).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
        </select>
      </label>
      <label className="block text-sm">对应报告项目
        <select className="work-input mt-1 w-full" value={target} onChange={event => setTarget(event.target.value)}>
          <option value="">请选择需要纠正或补充的项目</option>
          {targets.map(item => <option key={item.value} value={item.value}>{item.label}</option>)}
        </select>
      </label>
      <label className="block text-sm">具体说明
        <textarea className="work-input mt-1 w-full" rows={3} maxLength={2000} value={note} onChange={event => setNote(event.target.value)} />
      </label>
      <label className="block text-sm">原文依据或沟通原话（选填）
        <textarea className="work-input mt-1 w-full" rows={2} maxLength={4000} value={evidence} onChange={event => setEvidence(event.target.value)} />
      </label>
      <button type="button" className="work-button" disabled={!target || !note.trim() || busy} onClick={() => void save()}>
        {busy ? '正在保存…' : '保存反馈'}
      </button>
    </fieldset>
    {message && <p role="status" className="text-sm text-slate-700">{message}</p>}
    {records.length > 0 && <details>
      <summary className="cursor-pointer text-sm font-medium">已保存反馈（{records.length}）</summary>
      <ul className="mt-2 space-y-3">{records.map(item => <li key={item.request_id} className="rounded-lg bg-slate-50 p-3 text-sm">
        <p className="font-medium">{labels[item.kind]} · {item.item_snapshot.requirement || item.item_snapshot.name}</p>
        <p className="whitespace-pre-wrap">{item.note}</p>
        {item.evidence && <blockquote className="mt-1 whitespace-pre-wrap border-l-2 pl-2">{item.evidence}</blockquote>}
        <p className="mt-2">{{ pending_review: '待审核', accepted: '已确认', dismissed: '不采用' }[item.status]}</p>
        <div className="flex gap-2 mt-1">
          <button type="button" className="work-button" disabled={busy || item.status === 'accepted'} onClick={() => void review(item, 'accepted')}>确认反馈</button>
          <button type="button" className="work-button" disabled={busy || item.status === 'dismissed'} onClick={() => void review(item, 'dismissed')}>不采用</button>
        </div>
        <time className="text-slate-500">{new Date(item.created_at).toLocaleString()}</time>
      </li>)}</ul>
    </details>}
    {records.some(item => item.status === 'accepted' && item.kind !== 'new_information') && <a
      className="inline-block text-sm text-blue-700 underline"
      href={`/api/history/${batchId}/analysis-feedback/dataset`}>导出本批次已确认纠错样本</a>}
  </section>
}
