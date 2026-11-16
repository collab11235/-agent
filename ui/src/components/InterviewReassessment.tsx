import { useState } from 'react'
import { isAxiosError } from 'axios'
import { confirmInterview, generateInterview } from '../api/client'
import type { Evaluation, InterviewDraft, InterviewExchange, InterviewRecord } from '../types'
import { InterviewTranscriptImport } from './InterviewTranscriptImport'

const emptyRecord: InterviewRecord = { revision: 0, draft: null, confirmed: null }
const emptyExchange: InterviewExchange = { kind: 'interviewer', question: '', answer: '', reference: '' }

function ReassessmentDetails({ draft, selected, onToggle }: {
  draft: InterviewDraft
  selected: string[]
  onToggle?: (name: string) => void
}) {
  return <div className="space-y-3">
    {draft.dimensions.map(row => <section key={row.name} className="rounded-lg border border-slate-200 p-3">
      <h4 className="font-semibold">{row.label}</h4>
      <p className="text-sm text-slate-700">
        原评分 {row.original_score ?? '—'} / {row.max_points}
        {row.suggestion ? ` · 建议 ${row.suggestion.score} / ${row.max_points}` : ' · 无可核对的调整建议'}
      </p>
      {row.suggestion && <>
        <p className="mt-1 text-sm">{row.suggestion.reason}</p>
        <p className="mt-2 text-sm font-medium">实际问答 {row.suggestion.exchange_index}　{draft.exchanges[row.suggestion.exchange_index - 1]?.question}</p>
        <blockquote className="mt-1 whitespace-pre-wrap border-l-2 border-slate-300 pl-3 text-sm">{row.suggestion.quote}</blockquote>
        {onToggle
          ? <label className="mt-2 flex items-center gap-2 text-sm">
            <input type="checkbox" checked={selected.includes(row.name)} onChange={() => onToggle(row.name)} /> 确认此维度建议
          </label>
          : <p className="mt-2 text-sm">{selected.includes(row.name) ? '已采纳' : '保留原评分'}</p>}
      </>}
    </section>)}
    {draft.follow_ups.length > 0 && <div>
      <h4 className="font-semibold">后续待核实</h4>
      <ul className="list-disc space-y-1 pl-5 text-sm">{draft.follow_ups.map((question, index) => <li key={index}>{question}</li>)}</ul>
    </div>}
  </div>
}

export function InterviewReassessment({ batchId, candidateId, analysis, initial, onBusyChange, onConfirmed }: {
  batchId: string; candidateId: string; analysis: Evaluation; initial?: InterviewRecord
  onBusyChange: (busy: boolean) => void
  onConfirmed?: () => void
}) {
  const [record, setRecord] = useState(initial ?? emptyRecord)
  const [exchanges, setExchanges] = useState(() => initial?.draft?.exchanges ?? initial?.confirmed?.exchanges ?? [emptyExchange])
  const [selected, setSelected] = useState<string[]>([])
  const [dirty, setDirty] = useState(false)
  const [busy, setBusy] = useState<'generate' | 'confirm' | ''>('')
  const [message, setMessage] = useState('')
  const questionLabels: Record<string, string> = Object.fromEntries([
    ...(analysis.report?.questions || []).map((item, index) => [`personal-${index}`, item.question]),
    ...(analysis.common_questions || []).map((item, index) => [`common-${index}`, item.question]),
  ])
  const rows = exchanges.filter(row => row.question.trim() || row.answer.trim() || row.reference.trim())
  const canGenerate = rows.every(row => row.question.trim()) && rows.some(row => row.kind === 'interviewer' && row.answer.trim())

  function changeRows(next: InterviewExchange[]) {
    setExchanges(next)
    setDirty(true)
    setSelected([])
  }

  function updateRow(index: number, change: Partial<InterviewExchange>) {
    changeRows(exchanges.map((row, position) => position === index ? { ...row, ...change } : row))
  }

  function importRows(imported: InterviewExchange[]) {
    const key = (row: InterviewExchange) => JSON.stringify([row.kind, row.question.trim(), row.answer.trim()])
    const known = new Set(rows.map(key))
    const additions = []
    for (const row of imported) {
      if (!known.has(key(row))) {
        additions.push(row)
        known.add(key(row))
      }
    }
    if (additions.length) changeRows([...rows, ...additions])
    return additions.length
  }

  async function submit(action: 'generate' | 'confirm') {
    setBusy(action)
    onBusyChange(true)
    setMessage('')
    try {
      const next = action === 'generate'
        ? await generateInterview(batchId, candidateId, record.revision, rows)
        : await confirmInterview(batchId, candidateId, record.revision, selected)
      setRecord(next)
      setExchanges(next.draft?.exchanges ?? next.confirmed?.exchanges ?? exchanges)
      setDirty(false)
      setSelected([])
      if (action === 'confirm') {
        setMessage('面试复评已确认，历史看板会使用当前分。')
        onConfirmed?.()
      }
    } catch (error) {
      const detail = isAxiosError(error) ? error.response?.data?.detail : null
      setMessage(typeof detail === 'string' ? detail : '面试复评操作失败，请稍后重试。')
    } finally {
      setBusy('')
      onBusyChange(false)
    }
  }

  return <section className="space-y-3 border-t border-slate-200 pt-4">
    <h3 className="work-heading">实际问答与面试后复评</h3>
    <p className="work-muted">录入实际问答，生成复评时保存问答草稿。面试官可勾选要采纳的建议。</p>
    <InterviewTranscriptImport batchId={batchId} candidateId={candidateId}
      capacity={Math.max(0, 20 - rows.length)} questionLabels={questionLabels}
      onImport={importRows} onBusyChange={onBusyChange} />
    {record.confirmed && <details className="rounded-lg border border-emerald-200 bg-emerald-50 p-3">
      <summary className="cursor-pointer font-semibold text-emerald-900">
        已确认的面试复评　{record.confirmed.score === null ? '维度已复核，整体评分暂缓' : `${record.confirmed.score} / 100`}
      </summary>
      <div className="mt-3">
        <ReassessmentDetails draft={record.confirmed} selected={record.confirmed.accepted_dimensions} />
      </div>
    </details>}
    <div className="flex flex-wrap gap-2">
      <button type="button" className="work-button" disabled={exchanges.length >= 20}
        onClick={() => changeRows([...exchanges, emptyExchange])}>添加实际问答</button>
      {Object.keys(questionLabels).length > 0 && <select className="work-input" aria-label="从报告添加问题" value=""
        disabled={exchanges.length >= 20} onChange={e => {
          if (e.target.value !== '') {
            const question = questionLabels[e.target.value]
            const existing = exchanges.filter(row => row.question || row.answer || row.reference)
            changeRows([...existing, { ...emptyExchange, question, matched_question: e.target.value }])
          }
        }}>
        <option value="">从报告添加问题</option>
        {Object.entries(questionLabels).map(([key, question]) => <option key={key} value={key}>{question}</option>)}
      </select>}
    </div>
    {exchanges.map((row, index) => <div key={index} className="space-y-2 rounded-lg border border-slate-200 p-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h4 className="font-semibold">{row.kind === 'candidate' ? '历史反问记录' : `实际问答 ${index + 1}`}</h4>
        <button type="button" className="work-button" onClick={() => changeRows(exchanges.filter((_, position) => position !== index))}>移除</button>
      </div>
      {row.matched_question && <p className="work-muted">关联报告问题　{questionLabels[row.matched_question] || row.matched_question}</p>}
      <label className="block text-sm">实际提问
        <textarea className="work-input block w-full" value={row.question} rows={2} maxLength={500}
          onChange={e => updateRow(index, { question: e.target.value, matched_question: null })} />
      </label>
      <label className="block text-sm">{row.kind === 'candidate' ? '面试官答复' : '候选人实际回答'}
        <textarea className="work-input block w-full" rows={3} maxLength={3000} value={row.answer}
          onChange={e => updateRow(index, { answer: e.target.value })} />
      </label>
      {row.kind === 'interviewer' && <details>
        <summary className="cursor-pointer text-sm text-blue-700">补充参考答案或验证结果</summary>
        <textarea className="work-input mt-1 block w-full" aria-label="参考答案或验证结果" rows={2} maxLength={1500}
          value={row.reference} onChange={e => updateRow(index, { reference: e.target.value })} />
      </details>}
    </div>)}
    <button type="button" className="work-button work-primary" disabled={!canGenerate || Boolean(busy)} onClick={() => void submit('generate')}>
      {busy === 'generate' ? '正在生成…' : '生成面试复评'}
    </button>
    {record.draft && !dirty && <div className="space-y-3">
      <h4 className="font-semibold">面试复评建议</h4>
      <ReassessmentDetails draft={record.draft} selected={selected} onToggle={key => {
        setSelected(current => current.includes(key) ? current.filter(item => item !== key) : [...current, key])
      }} />
      <button type="button" className="work-button work-primary" disabled={Boolean(busy)} onClick={() => void submit('confirm')}>
        {busy === 'confirm' ? '正在确认…' : `确认复评（${selected.length} 个评分维度）`}
      </button>
    </div>}
    {record.draft && dirty && <p className="work-muted">问答有修改，请重新生成复评建议后确认。</p>}
    {message && <p role="status" className="text-sm">{message}</p>}
  </section>
}
