import { useState } from 'react'
import { isAxiosError } from 'axios'
import { generateInterview, publishInterview } from '../api/client'
import type { InterviewDraft, InterviewExchange, InterviewRecord } from '../types'
import { InterviewTranscriptImport } from './InterviewTranscriptImport'

const emptyRecord: InterviewRecord = { revision: 0, draft: null, confirmed: null }
const emptyExchange: InterviewExchange = { kind: 'interviewer', question: '', answer: '', reference: '' }
const limit = 20

const signed = (value: number) => value > 0 ? '+' + value : value < 0 ? '−' + Math.abs(value) : '0'
const scoreTone = (value: number) => value > 0 ? 'bg-emerald-50 text-emerald-800'
  : value < 0 ? 'bg-rose-50 text-rose-800' : 'bg-slate-100 text-slate-700'

function ReassessmentResult({ result, confirmed }: { result: InterviewDraft; confirmed?: NonNullable<InterviewRecord['confirmed']> }) {
  const changes = result.dimensions.flatMap(row => {
    if (!row.suggestion || row.original_score == null || row.suggestion.score === row.original_score ||
        (confirmed && !confirmed.accepted_dimensions.includes(row.name))) return []
    return [{ label: row.label, delta: row.suggestion.score - row.original_score, ...row.suggestion }]
  })
  const gain = changes.reduce((sum, row) => sum + Math.max(0, row.delta), 0)
  const loss = changes.reduce((sum, row) => sum + Math.max(0, -row.delta), 0)
  const initial = result.original_score
  const score = confirmed ? confirmed.score : result.proposed_score ?? (initial == null ? null : initial + gain - loss)
  const net = score != null && initial != null ? score - initial : null
  return <div className="space-y-3 rounded-xl border border-slate-200 bg-slate-50 p-4">
    <div className="flex flex-wrap items-center justify-between gap-2">
      <div><span className="text-xs font-medium text-slate-600">{confirmed ? '已同步报告' : '待确认'}</span>
        <h3 className="work-heading">面试复评结果</h3></div>
      <div className="flex items-center gap-2 text-lg font-semibold tabular-nums text-slate-900">
        {initial ?? '—'} → {score ?? '—'} 分
        {net != null && <span className={`rounded-md px-2 py-1 text-xs ${scoreTone(net)}`}>{signed(net)} 分</span>}
      </div>
    </div>
    <p className="text-sm text-slate-700">{changes.length ? `合计加分 ${gain}，扣分 ${loss}。` : '没有采纳可调分的新证据，保留初评分。'}</p>
    {result.exchanges.map((exchange, index) => {
      if (exchange.kind !== 'interviewer') return null
      const related = changes.filter(row => row.exchange_index === index + 1)
      return <article key={index} className="space-y-2 rounded-lg border border-slate-200 bg-white p-3 text-sm">
        <h4 className="font-semibold">{index + 1}. {exchange.question}</h4>
        {related.length ? related.map(row => <div key={row.label}>
          <span className={`mr-2 rounded px-1.5 py-0.5 font-medium ${scoreTone(row.delta)}`}>{signed(row.delta)} 分</span>
          <strong>{row.label}</strong><p className="mt-1 text-slate-700">{row.reason}</p>
          <p className="mt-1 break-words text-xs text-slate-600">回答依据：{row.quote}</p>
        </div>) : <p className="text-slate-600">{exchange.answer ? '未调分，没有采纳该题的分数调整。' : '未记录实际回答，保留原分。'}</p>}
        {exchange.answer && <details className="text-slate-600"><summary className="cursor-pointer">查看回答原文</summary>
          <blockquote className="mt-1 whitespace-pre-wrap break-words border-l-2 border-slate-200 pl-2">{exchange.answer}</blockquote>
        </details>}
      </article>
    })}
  </div>
}

export function InterviewReassessment({ batchId, candidateId, initial, onBusyChange, onConfirmed }: {
  batchId: string
  candidateId: string
  initial?: InterviewRecord
  onBusyChange: (busy: boolean) => void
  onConfirmed?: () => void
}) {
  const [record, setRecord] = useState(initial ?? emptyRecord)
  const [exchanges, setExchanges] = useState(() => initial?.draft?.exchanges ?? initial?.confirmed?.exchanges ?? [])
  const [busy, setBusy] = useState<'generate' | 'publish' | ''>('')
  const [dirty, setDirty] = useState(false)
  const [error, setError] = useState('')
  const rows = exchanges.filter(row => row.question.trim() || row.answer.trim() || row.reference.trim())
  const canSave = rows.every(row => row.question.trim()) && rows.some(row => row.kind === 'interviewer' && row.answer.trim())

  function changeRows(next: InterviewExchange[]) {
    setExchanges(next)
    setDirty(true)
  }

  function importRows(imported: InterviewExchange[]) {
    const key = (row: InterviewExchange) => JSON.stringify([row.kind, row.question.trim(), row.answer.trim()])
    const known = new Set(rows.map(key))
    const additions = imported.filter(row => {
      const entry = key(row)
      if (known.has(entry)) return false
      known.add(entry)
      return true
    })
    const allowed = additions.slice(0, Math.max(0, limit - rows.length))
    if (allowed.length) changeRows([...rows, ...allowed])
    return { added: allowed.length, overflow: additions.length - allowed.length }
  }

  function update(index: number, values: Partial<InterviewExchange>) {
    changeRows(exchanges.map((row, i) => i === index ? { ...row, ...values } : row))
  }

  async function submit(action: 'generate' | 'publish') {
    if (busy || (action === 'publish' && (dirty || !record.draft))) return
    setBusy(action)
    onBusyChange(true)
    setError('')
    try {
      const next = action === 'generate'
        ? await generateInterview(batchId, candidateId, record.revision, rows)
        : await publishInterview(batchId, candidateId, record.revision)
      setRecord(next)
      setExchanges(next.draft?.exchanges ?? next.confirmed?.exchanges ?? rows)
      setDirty(false)
      if (action === 'publish') onConfirmed?.()
    } catch (failure) {
      const detail = isAxiosError(failure) ? failure.response?.data?.detail : null
      setError(typeof detail === 'string' ? detail : '复评未保存，请稍后重试。')
    } finally {
      setBusy('')
      onBusyChange(false)
    }
  }

  const result = record.confirmed
  return <section className="space-y-4">
    {result && <details className="rounded-xl border border-emerald-200 bg-emerald-50 p-3" open={!record.draft && !dirty}>
      <summary className="cursor-pointer font-semibold text-emerald-900">上次确认 · {result.original_score ?? '—'} → {result.score ?? '—'} 分</summary>
      <div className="mt-3"><ReassessmentResult result={result} confirmed={result} /></div>
    </details>}
    <InterviewTranscriptImport batchId={batchId} candidateId={candidateId} onImport={importRows} onBusyChange={onBusyChange} />
    <div className="flex flex-wrap items-center justify-between gap-2">
      <h3 className="work-heading">实际问答 <span className="work-muted">{exchanges.length} / {limit}</span></h3>
      <button type="button" className="work-button" disabled={exchanges.length >= limit}
        onClick={() => changeRows([...exchanges, { ...emptyExchange }])}>新增问答</button>
    </div>
    {exchanges.map((row, index) => <div key={index} className="space-y-2 rounded-xl border border-slate-200 bg-white p-3">
      <div className="flex items-center justify-between gap-2">
        <h4 className="font-semibold">{row.kind === 'candidate' ? '历史反问记录' : '问答 ' + (index + 1)}</h4>
        <button type="button" className="work-button" onClick={() => changeRows(exchanges.filter((_, i) => i !== index))}>移除</button>
      </div>
      <label className="block text-sm">问题
        <textarea className="work-input mt-1 block w-full" value={row.question} rows={2} maxLength={500}
          onChange={e => update(index, { question: e.target.value, matched_question: null })} />
      </label>
      <label className="block text-sm">{row.kind === 'candidate' ? '面试官答复' : '候选人回答'}
        <textarea className="work-input mt-1 block w-full" value={row.answer} rows={3} maxLength={3000}
          onChange={e => update(index, { answer: e.target.value })} />
      </label>
    </div>)}
    {error && <p role="alert" className="text-sm text-red-700">{error}</p>}
    <button type="button" className="work-button work-primary" disabled={Boolean(busy) || !canSave}
      onClick={() => void submit('generate')}>{busy === 'generate' ? '正在生成复评…' : record.draft || result ? '重新复评' : '生成复评'}</button>
    {record.draft && dirty && <p role="status" className="work-muted">问答已修改，请重新复评后再确认。</p>}
    {record.draft && !dirty && <>
      <ReassessmentResult result={record.draft} />
      <p className="work-muted">确认后，历史名单、分档统计和新下载的报告会使用本次结果。</p>
      <button type="button" className="work-button work-primary" disabled={Boolean(busy)}
        onClick={() => void submit('publish')}>{busy === 'publish' ? '正在同步…' : '确认并同步报告'}</button>
    </>}
  </section>
}
