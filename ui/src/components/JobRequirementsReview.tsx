import { useRef, useState } from 'react'
import type { JDStructured } from '../types'

interface Props {
  text: string
  job: JDStructured
  busy?: boolean
  onConfirm?: (index: number, choice: string) => boolean
  onEditingChange?: (editing: boolean) => void
  choice?: { index: number; quote: string } | null
  onChoiceChange?: (choice: { index: number; quote: string } | null) => void
}

export function JobRequirementsReview({ text, job, busy, onConfirm, onEditingChange, choice, onChoiceChange }: Props) {
  const [selected, setSelected] = useState<string[]>([])
  const [localChoice, setLocalChoice] = useState<Props['choice']>(null)
  const currentChoice = onChoiceChange ? choice : localChoice
  const editing = currentChoice?.index
  const draft = currentChoice?.quote ?? ''
  const [allText, setAllText] = useState(false)
  const source = useRef<HTMLDivElement>(null)
  const conflicts = job.conflicts ?? []
  const lines = text.split('\n')
  const groups = [
    { name: '主要职责', items: job.responsibilities, tone: 'border-indigo-500' },
    { name: '必备条件', items: job.required_skills, tone: 'border-emerald-600' },
    { name: '加分项', items: job.preferred_skills, tone: 'border-amber-600' },
  ]
  function refs(item: string) {
    const quotes = (job.citations ?? []).filter(ref => ref.item === item && text.includes(ref.quote) && ref.quote.trim()).map(ref => ref.quote)
    return quotes.length ? quotes : text.includes(item) ? [item] : []
  }
  function locate(quotes: string[]) {
    setSelected(quotes)
    setAllText(!quotes.length)
    requestAnimationFrame(() => {
      const target = source.current?.querySelector('mark') || source.current
      target?.scrollIntoView({ block: 'nearest' })
    })
  }
  const spans = selected.flatMap(quote => {
    const start = text.indexOf(quote)
    return start >= 0 ? [{ start, end: start + quote.length }] : []
  })
  let offset = 0
  function changeChoice(next: Props['choice']) {
    if (onChoiceChange) onChoiceChange(next ?? null)
    else setLocalChoice(next)
    onEditingChange?.(Boolean(next))
  }
  return <div className="space-y-4">
    <div className="grid items-start gap-4 lg:grid-cols-[1.1fr_1fr]">
      <section className="work-card space-y-4">
        <h3 className="work-heading">岗位理解</h3>
        {groups.map(group => <div key={group.name} className="border-t border-slate-100 pt-3">
          <h4 className={'mb-1 border-l-4 pl-2 text-sm font-semibold ' + group.tone}>{group.name}</h4>
          {group.items.length ? group.items.map((item, index) => {
            const quotes = refs(item)
            const line = quotes.length ? text.slice(0, text.indexOf(quotes[0])).split('\n').length : 0
            return <div key={index} className="flex items-start justify-between gap-3 py-1 text-sm"><span>{item}</span>
              <button type="button" className="shrink-0 font-medium text-brand-700" onClick={() => locate(quotes)}>{line ? '原文 ' + String(line).padStart(2, '0') : '查看全文'}</button></div>
          }) : <p className="work-muted">原文未明确列出</p>}
        </div>)}
      </section>
      <section className="work-card min-w-0" ref={source}>
        <h3 className="work-heading">岗位原文</h3>
        {allText && <p className="work-muted">此项暂无精确引文，请对照全文。</p>}
        <div className="mt-3 max-h-80 overflow-auto" tabIndex={0} aria-label="岗位原文对照">
          {lines.map((line, index) => {
            const start = offset
            offset += line.length + 1
            const cuts = [...new Set([0, line.length, ...spans.flatMap(span => [span.start-start, span.end-start]).filter(n => n > 0 && n < line.length)])].sort((a,b) => a-b)
            return <p key={index} className="flex gap-2 px-1 py-1 text-sm"><span aria-hidden="true" className="font-mono text-xs leading-6 text-slate-500">{String(index+1).padStart(2,'0')}</span><span className="whitespace-pre-wrap break-words">
              {cuts.slice(0,-1).map((from,i) => spans.some(span => span.start <= start+from && start+from < span.end)
                ? <mark key={from} className="bg-indigo-100 text-indigo-950">{line.slice(from,cuts[i+1])}</mark>
                : <span key={from}>{line.slice(from,cuts[i+1])}</span>)}</span></p>
          })}
        </div>
      </section>
    </div>
    {conflicts.map((conflict, index) => <section key={index} data-review-question={index} className={'work-card space-y-2 ' + (conflict.selected ? '!border-emerald-200' : '!border-amber-300 !bg-amber-50/50')}>
      <div className="flex justify-between gap-3"><h4 className="font-semibold">{conflict.question}</h4><span className="work-muted shrink-0">{conflict.selected ? '已确认' : '待确认'}</span></div>
      {conflict.selected && editing !== index
        ? <div className="flex flex-wrap items-center gap-2 text-sm"><span>已采用：{conflict.selected}</span>
          <button className="history-action" onClick={() => locate(conflict.quotes)}>对照原文</button>
          {onConfirm && <button className="history-action" disabled={busy}
            onClick={() => changeChoice({ index, quote: conflict.selected ?? '' })}>修改选择</button>}</div>
        : <fieldset disabled={busy || !onConfirm} className="space-y-2">
          {conflict.quotes.map(quote => <label key={quote} className="flex items-baseline gap-2 text-sm"><input type="radio" name={'conflict-'+index}
            checked={editing === index && draft === quote} onChange={() => changeChoice({ index, quote })} />{quote}</label>)}
          {onConfirm && <div className="flex items-center gap-2"><button className="work-button work-primary" disabled={editing !== index || !draft}
            onClick={() => { if (onConfirm(index,draft)) changeChoice(null) }}>{busy ? '正在更新…' : '确认要求'}</button>
            {conflict.selected && <button className="work-button" onClick={() => changeChoice(null)}>取消修改</button>}</div>}
        </fieldset>}
    </section>)}
  </div>
}
