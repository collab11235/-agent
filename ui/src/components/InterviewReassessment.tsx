import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { isAxiosError } from 'axios'
import { manageInterview, publishInterview } from '../api/client'
import type { InterviewDraft, InterviewExchange, InterviewManagement, InterviewRecord, QuestionAssessment } from '../types'
import { InterviewTranscriptImport } from './InterviewTranscriptImport'
import { interviewFormKey, taskActive, taskLabel, useInterviewTasks } from './InterviewTasks'

const emptyRecord: InterviewRecord = { revision: 0, draft: null, confirmed: null }
const emptyExchange: InterviewExchange = { kind: 'interviewer', question: '', answer: '', reference: '' }

const signed = (value: number) => value > 0 ? '+' + value : value < 0 ? '−' + Math.abs(value) : '0'
const scoreTone = (value: number) => value > 0 ? 'bg-emerald-50 text-emerald-800'
  : value < 0 ? 'bg-rose-50 text-rose-800' : 'bg-slate-100 text-slate-700'
const assessmentLabels: Record<QuestionAssessment['status'], string> = {
  supports: '印证初评', new_evidence: '补充证据', conflict: '与初评有出入',
  insufficient: '证据不足', out_of_scope: '未涉及评分项', unanswered: '未记录回答',
}
const disclosure = 'group rounded-lg border border-slate-200 bg-white open:border-slate-300'
const summaryStyle = 'flex cursor-pointer list-none items-start justify-between gap-3 px-3 py-2.5 text-sm [&::-webkit-details-marker]:hidden'
const indicator = <span aria-hidden="true" className="ml-1 inline-block text-slate-500 group-open:rotate-90">›</span>

function ReassessmentResult({ result, confirmed }: { result: InterviewDraft; confirmed?: NonNullable<InterviewRecord['confirmed']> }) {
  const changes = result.dimensions.flatMap(row => {
    if (!row.suggestion || row.original_score == null || row.suggestion.score === row.original_score ||
        (confirmed && !confirmed.accepted_dimensions.includes(row.name))) return []
    return [{ ...row.suggestion, name: row.name, label: row.label, delta: row.suggestion.score - row.original_score }]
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
      const assessment = result.question_assessments?.find(row => row.exchange_index === index + 1)
      const shared = changes.some(row => row.exchange_index !== index + 1 && assessment?.dimension_names.includes(row.name))
      return <details key={index} className={disclosure}>
        <summary className={summaryStyle}>
          <span className="min-w-0 break-words font-semibold text-slate-900">{index + 1}. {exchange.question}</span>
          <span className="flex shrink-0 flex-wrap items-center justify-end gap-1">
            {related.length ? related.map(row => <span key={row.name} className={`rounded px-1.5 py-0.5 text-xs ${scoreTone(row.delta)}`}>{signed(row.delta)} 分</span>)
              : <span className="rounded bg-slate-100 px-1.5 py-0.5 text-xs text-slate-700">{shared ? '合并计分' : assessment ? assessmentLabels[assessment.status] : exchange.answer ? '未调分' : '未回答'}</span>}
            {indicator}
          </span>
        </summary>
        <div className="space-y-2 border-t border-slate-100 px-3 py-3 text-sm">
        {assessment && <p className="text-slate-700"><strong>{assessmentLabels[assessment.status]}</strong>　{assessment.reason}</p>}
        {assessment?.quote && !related.some(row => row.quote === assessment.quote) &&
          <p className="break-words text-xs text-slate-600">回答依据：{assessment.quote}</p>}
        {related.map(row => <div key={row.name}>
          <span className={`mr-2 rounded px-1.5 py-0.5 font-medium ${scoreTone(row.delta)}`}>{signed(row.delta)} 分</span>
          <strong>{row.label}</strong><p className="mt-1 text-slate-700">{row.reason}</p>
          <p className="mt-1 break-words text-xs text-slate-600">回答依据：{row.quote}</p>
        </div>)}
        {!assessment && !related.length && <p className="text-slate-600">{exchange.answer ? '旧复评未保存单题结论。' : '未记录实际回答。'}</p>}
        {exchange.answer && <details className="text-slate-600"><summary className="cursor-pointer">查看回答原文</summary>
          <blockquote className="mt-1 whitespace-pre-wrap break-words border-l-2 border-slate-200 pl-2">{exchange.answer}</blockquote>
        </details>}
        </div>
      </details>
    })}
  </div>
}

export function InterviewReassessment({ batchId, candidateId, initial, onBusyChange, onConfirmed, visible = true }: {
  batchId: string
  candidateId: string
  initial?: InterviewRecord
  onBusyChange: (busy: boolean) => void
  onConfirmed?: () => void
  visible?: boolean
}) {
  const board = useInterviewTasks()
  const formKey = interviewFormKey(batchId, candidateId)
  const form = board.forms[formKey]
  const tasks = board.tasks.filter(task => task.batch_id === batchId && task.candidate_id === candidateId)
  const activeTask = tasks.find(taskActive)
  const failure = tasks[0] && ['failed', 'interrupted'].includes(tasks[0].status) ? tasks[0].error : ''
  const reviewTask = tasks.find(task => task.kind === 'review')
  const [record, setRecord] = useState(initial ?? emptyRecord)
  const [exchanges, setExchanges] = useState(() => form?.dirty ? form.exchanges ?? [] :
    reviewTask && ['queued', 'running', 'failed', 'interrupted'].includes(reviewTask.status) ? reviewTask.input.exchanges :
      initial?.draft?.exchanges ?? initial?.confirmed?.exchanges ?? [])
  const [busy, setBusy] = useState<'generate' | 'publish' | InterviewManagement | ''>('')
  const [dirty, setDirty] = useState(form?.dirty ?? false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const newQuestion = useRef<HTMLDetailsElement>(null)
  const openNewQuestion = useRef(false)
  const rows = exchanges.filter(row => row.question.trim() || row.answer.trim() || row.reference.trim())
  const canSave = rows.every(row => row.question.trim()) && rows.some(row => row.kind === 'interviewer' && row.answer.trim())

  useEffect(() => {
    if (!visible || !reviewTask || tasks[0]?.id !== reviewTask.id || reviewTask.status !== 'done' || !reviewTask.result || form?.appliedReview === reviewTask.id) return
    const next = reviewTask.result as InterviewRecord
    if (next.revision < record.revision) {
      board.saveForm(formKey, { appliedReview: reviewTask.id })
      board.markSeen(reviewTask.id)
      return
    }
    setRecord(next)
    const nextRows = next.draft?.exchanges ?? next.confirmed?.exchanges ?? []
    setExchanges(nextRows)
    setDirty(false)
    board.saveForm(formKey, { appliedReview: reviewTask.id, exchanges: nextRows, dirty: false })
    board.markSeen(reviewTask.id)
    setNotice('后台复评完成，请核对草稿后确认并同步报告。')
  }, [reviewTask?.id, reviewTask?.status, visible, form?.appliedReview])

  useLayoutEffect(() => {
    if (!openNewQuestion.current || !newQuestion.current) return
    openNewQuestion.current = false
    newQuestion.current.open = true
    newQuestion.current.querySelector('textarea')?.focus()
  }, [exchanges.length])

  function changeRows(next: InterviewExchange[]) {
    setExchanges(next)
    setDirty(true)
    board.saveForm(formKey, { exchanges: next, dirty: true })
    setNotice('')
  }

  function importRows(imported: InterviewExchange[]) {
    const key = (row: InterviewExchange) => JSON.stringify([row.kind, row.question.trim(), row.answer.trim()])
    const known = new Map<string, number>()
    rows.forEach(row => known.set(key(row), (known.get(key(row)) ?? 0) + 1))
    const additions = imported.filter(row => {
      const entry = key(row)
      const remaining = known.get(entry) ?? 0
      if (remaining) {
        known.set(entry, remaining - 1)
        return false
      }
      return true
    })
    if (additions.length) changeRows([...rows, ...additions])
    return { added: additions.length, overflow: 0 }
  }

  function update(index: number, values: Partial<InterviewExchange>) {
    changeRows(exchanges.map((row, i) => i === index ? { ...row, ...values } : row))
  }

  async function submit(action: 'generate' | 'publish' | InterviewManagement) {
    if (busy || (action === 'publish' && (dirty || !record.draft))) return
    setBusy(action)
    onBusyChange(true)
    setError('')
    setNotice('')
    try {
      if (action === 'generate') {
        await board.submit(batchId, candidateId, { kind: 'review', revision: record.revision, exchanges: rows })
        setNotice('已提交后台复评，可以关闭窗口继续使用工作台。')
        return
      }
      const next = action === 'publish'
          ? await publishInterview(batchId, candidateId, record.revision)
          : await manageInterview(batchId, candidateId, record.revision, action)
      setRecord(next)
      if (action !== 'revoke_confirmed' || !dirty) {
        setExchanges(next.draft?.exchanges ?? next.confirmed?.exchanges ?? [])
        setDirty(false)
        board.saveForm(formKey, { exchanges: next.draft?.exchanges ?? next.confirmed?.exchanges ?? [], dirty: false })
      }
      if (action === 'publish' || action === 'revoke_confirmed') {
        onConfirmed?.()
        window.dispatchEvent(new Event('interview-published'))
      }
      if (action === 'discard_draft') setNotice('已删除复评草稿。')
      if (action === 'revoke_confirmed') setNotice('已撤销复评，名单和新下载的报告已恢复初评。')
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
    {activeTask && <p role="status" className="work-alert work-alert-info">{taskLabel(activeTask)}。可以关闭窗口，完成后会提醒你查看。</p>}
    {failure && !activeTask && <p role="alert" className="work-alert work-alert-error">{failure}</p>}
    <fieldset className="min-w-0 space-y-4" disabled={Boolean(activeTask)}>
    {result && <div className="space-y-2 rounded-xl border border-emerald-200 bg-emerald-50 p-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="text-sm font-semibold text-emerald-900">上次确认 · {result.original_score ?? '—'} → {result.score ?? '—'} 分</h3>
        <div className="flex flex-wrap gap-2">
          <button type="button" className="work-button" disabled={Boolean(busy)} onClick={() => {
            if (!dirty || window.confirm('用上次确认的问答替换当前编辑内容？')) changeRows(result.exchanges)
          }}>沿用上次问答</button>
          <button type="button" className="work-button" disabled={Boolean(busy)} onClick={() => {
            if (window.confirm('撤销后，名单和新下载的报告将恢复初评分。继续撤销？')) void submit('revoke_confirmed')
          }}>撤销已确认复评</button>
        </div>
      </div>
      <details><summary className="cursor-pointer text-sm text-emerald-900">查看上次复评</summary>
        <div className="mt-2"><ReassessmentResult result={result} confirmed={result} /></div>
      </details>
    </div>}
    <InterviewTranscriptImport batchId={batchId} candidateId={candidateId} onImport={importRows} onBusyChange={onBusyChange} visible={visible} />
    <div className="flex flex-wrap items-center justify-between gap-2">
      <h3 className="work-heading">实际问答 <span className="work-muted">{exchanges.length} 组</span></h3>
      <button type="button" className="work-button" disabled={Boolean(busy)}
        onClick={() => {
          openNewQuestion.current = true
          changeRows([...exchanges, { ...emptyExchange }])
        }}>新增问答</button>
    </div>
    {exchanges.map((row, index) => <details key={index} className={disclosure}
      ref={index === exchanges.length - 1 ? newQuestion : undefined}>
      <summary className={summaryStyle}>
        <span className="min-w-0 truncate font-medium">{index + 1}. {row.question || '填写问答'}</span>
        <span className="shrink-0 text-xs text-slate-600">{row.kind === 'candidate' ? '历史反问' : row.answer ? '已填写' : '待填写'} {indicator}</span>
      </summary>
      <div className="space-y-2 border-t border-slate-100 p-3">
      <label className="block text-sm">问题
        <textarea className="work-input mt-1 block w-full" value={row.question} rows={2} maxLength={30000}
          onChange={e => update(index, { question: e.target.value, matched_question: null })} />
      </label>
      <label className="block text-sm">{row.kind === 'candidate' ? '面试官答复' : '候选人回答'}
        <textarea className="work-input mt-1 block w-full" value={row.answer} rows={3} maxLength={30000}
          onChange={e => update(index, { answer: e.target.value })} />
      </label>
      <button type="button" className="work-button" onClick={() => changeRows(exchanges.filter((_, i) => i !== index))}>移除本题</button>
      </div>
    </details>)}
    {error && <p role="alert" className="work-alert work-alert-error">{error}</p>}
    {notice && <p role="status" className="work-alert work-alert-success">{notice}</p>}
    <div className="flex flex-wrap gap-2">
      <button type="button" className="work-button work-primary" disabled={Boolean(busy) || !canSave}
        onClick={() => void submit('generate')}>{busy === 'generate' ? '正在复评全部问答…' : record.draft || result ? '重新复评' : '生成复评'}</button>
      {record.draft && <button type="button" className="work-button" disabled={Boolean(busy)} onClick={() => {
        if (window.confirm('删除本次复评草稿和当前编辑内容？')) void submit('discard_draft')
      }}>删除复评草稿</button>}
    </div>
    {record.draft && dirty && <p role="status" className="work-muted">问答已修改，请重新复评后再确认。</p>}
    {record.draft && !dirty && <>
      <ReassessmentResult result={record.draft} />
      <p className="work-muted">确认后，历史名单、分档统计和新下载的报告会使用本次结果。</p>
      <button type="button" className="work-button work-primary" disabled={Boolean(busy)}
        onClick={() => void submit('publish')}>{busy === 'publish' ? '正在同步…' : '确认并同步报告'}</button>
    </>}
    </fieldset>
  </section>
}
