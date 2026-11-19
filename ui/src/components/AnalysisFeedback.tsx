import { useState } from 'react'
import { api } from '../api/client'
import type { Evaluation, FeedbackRecord } from '../types'
import { FeedbackReview, judgmentLabels } from './FeedbackReview'

const labels = { missed_evidence: '漏看了原文', overstated: '结论说过头了', new_information: '沟通后有了新信息' }

export function AnalysisFeedback({ batchId, candidateId, analysis, initial = [] }: {
  batchId: string; candidateId: string; analysis: Evaluation; initial?: FeedbackRecord[]
}) {
  const [records, setRecords] = useState(initial)
  const [kind, setKind] = useState<FeedbackRecord['kind']>('missed_evidence')
  const [target, setTarget] = useState('')
  const [note, setNote] = useState('')
  const [evidence, setEvidence] = useState('')
  const [expected, setExpected] = useState('')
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
    const signature = JSON.stringify([kind, target, note.trim(), evidence.trim(), expected])
    const requestId = pending?.signature === signature ? pending.id : crypto.randomUUID()
    setPending({ signature, id: requestId })
    const [section, index] = target.split(':')
    try {
      const result = await api.post<FeedbackRecord>(`/api/history/${batchId}/candidates/${candidateId}/analysis-feedback`, {
        request_id: requestId, kind, section, index: Number(index), note: note.trim(), evidence: evidence.trim(),
        expected_status: kind !== 'new_information' && !target.startsWith('dimensions:') && expected ? expected : null,
        expected_score: kind !== 'new_information' && target.startsWith('dimensions:') && expected !== '' ? Number(expected) : null,
      })
      setRecords(previous => previous.some(item => item.request_id === result.data.request_id) ? previous : [...previous, result.data])
      setNote('')
      setEvidence('')
      setExpected('')
      setPending(undefined)
      setMessage('反馈已保存，等待复核。需要调整评分时，请在「补充面试信息」中生成并确认复评。')
    } catch {
      setMessage('保存未确认，请重试。相同内容重试会沿用请求编号。')
    } finally {
      setBusy(false)
    }
  }

  return <section className="rounded-xl border border-slate-200 p-4 space-y-3" aria-label="分析反馈">
    <h3 className="font-semibold text-slate-900">证据复核</h3>
    <p className="work-muted">对照岗位要求、AI 判断和原文。纠正已有分析请提交反馈；面试新事实请切换到「补充面试信息」生成复评。</p>
    <div className="space-y-3">{targets.map(t => {
      const [section, rawIndex] = t.value.split(':')
      const item = section === 'dimensions' ? analysis.dimensions[Number(rawIndex)] : section === 'required_checks' ? analysis.required_checks![Number(rawIndex)] : analysis.customer_checks![Number(rawIndex)]
      return <article key={t.value} className="rounded-xl border border-slate-200 overflow-hidden">
        <div className="grid md:grid-cols-2 gap-4 p-4">
          <div><h4 className="font-semibold">{t.label}</h4><p className="work-muted mt-2">AI 原始判断</p>
            <p>{'status' in item ? judgmentLabels[item.status] : `${item.score} 分`}</p><p className="text-sm mt-1 whitespace-pre-wrap">{item.reason}</p></div>
          <div><p className="work-muted">简历原文</p><blockquote className="border-l-2 border-brand-300 bg-slate-50 p-3 text-sm whitespace-pre-wrap mt-2">{item.evidence || '该项没有已保存引文，请查看原始简历后再判断。'}</blockquote>
            <p className="work-muted mt-1">{item.location?.label}</p></div>
        </div>
        <div className="border-t border-slate-100 px-4 py-2 flex justify-between items-center gap-2"><span className="work-muted">{records.filter(r => `${r.section}:${r.index}` === t.value).length} 条反馈</span>
          <button type="button" className="work-button" onClick={() => { setTarget(t.value); setExpected(''); document.getElementById(`feedback-editor-${candidateId}`)?.scrollIntoView({ block: 'center', behavior: 'smooth' }) }}>纠正这项判断</button></div>
      </article>
    })}</div>
    <fieldset id={`feedback-editor-${candidateId}`} disabled={busy} className="space-y-3 rounded-xl bg-slate-50 p-4">
      <label className="block text-sm">反馈类型
        <select className="work-input mt-1 w-full" value={kind} onChange={event => { setKind(event.target.value as FeedbackRecord['kind']); setExpected('') }}>
          {Object.entries(labels).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
        </select>
      </label>
      <label className="block text-sm">对应报告项目
        <select className="work-input mt-1 w-full" value={target} onChange={event => { setTarget(event.target.value); setExpected('') }}>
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
      {kind !== 'new_information' && target && <label className="block text-sm">人工期望结果（选填，用于版本对比）
        {target.startsWith('dimensions:') ? <input type="number" min={0} max={100} step={1} className="work-input mt-1 w-full"
          value={expected} onChange={event => setExpected(event.target.value)} /> : <select className="work-input mt-1 w-full"
          value={expected} onChange={event => setExpected(event.target.value)}>
          <option value="">暂不标注</option><option value="supported">支持</option><option value="partial">部分支持</option>
          <option value="missing">未披露</option><option value="conflict">明确冲突</option>
        </select>}
      </label>}
      <button type="button" className="work-button work-primary" disabled={!target || !note.trim() || busy} onClick={() => void save()}>
        {busy ? '正在保存…' : '保存反馈'}
      </button>
    </fieldset>
    {message && <p role="status" className="text-sm text-slate-700">{message}</p>}
    {records.length > 0 && <details>
      <summary className="cursor-pointer text-sm font-medium">已保存反馈（{records.length}）</summary>
      <ul className="mt-2 space-y-3">{records.map(item => <li key={item.request_id} className="rounded-lg bg-slate-50 p-3 text-sm">
        <FeedbackReview record={item} batchId={batchId} candidateId={candidateId}
          onSaved={saved => setRecords(previous => previous.map(r => r.request_id === saved.request_id ? saved : r))} />
        <time className="text-slate-500">{new Date(item.created_at).toLocaleString()}</time>
      </li>)}</ul>
    </details>}
    {records.some(item => item.status === 'accepted' && item.kind !== 'new_information') && <a
      className="inline-block text-sm text-blue-700 underline"
      href={`/api/history/${batchId}/analysis-feedback/dataset`}>导出本批次已确认纠错样本</a>}
    <a className="block text-sm text-blue-700 underline" href={`/api/history/${batchId}/analysis-feedback/results`}>导出本批次分析结果供版本对比</a>
  </section>
}
