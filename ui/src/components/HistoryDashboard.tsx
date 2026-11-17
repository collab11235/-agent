import { useEffect, useRef, useState } from 'react'
import { isAxiosError } from 'axios'
import { ChevronDown } from 'lucide-react'
import { deleteHistoryBatch, getHistoryBatch, listHistory, updateHistoryBatch } from '../api/client'
import type { BatchCounts, BatchDetail, BatchStatus, BatchSummary, HistoryCandidate, WSResultMsg } from '../types'
import { CandidateReviewDialog } from './CandidateReviewDialog'
import { HistoryCandidateIndex, type CandidateFilters } from './HistoryCandidateIndex'
import { HistoryScoringRule } from './HistoryCandidateTable'

const statusLabels: Record<BatchStatus, string> = { pending: '待处理', reviewed: '已复核', archived: '已归档' }
const batchStatusTone: Record<BatchStatus, string> = {
  pending: 'bg-amber-50 text-amber-900 ring-amber-200',
  reviewed: 'bg-emerald-50 text-emerald-800 ring-emerald-200',
  archived: 'bg-slate-100 text-slate-700 ring-slate-200',
}
const groups: { key: keyof BatchCounts; label: string; color: string }[] = [
  { key: 'high', label: '优秀分档', color: '#229672' },
  { key: 'scored', label: '备选', color: '#4e78c9' },
  { key: 'filtered', label: '岗位不匹配', color: '#c78346' },
  { key: 'other', label: '分析异常', color: '#8191a6' },
]
const formatDate = (value: string) => new Date(value).toLocaleString('zh-CN', { dateStyle: 'medium', timeStyle: 'short' })
const chartDate = new Intl.DateTimeFormat('zh-CN', { month: 'long', day: 'numeric', hour: '2-digit', minute: '2-digit' })
const chartPercent = new Intl.NumberFormat('zh-CN', { style: 'percent', maximumFractionDigits: 1 })
export const formatDuration = (seconds: number) => seconds < 60 ? `${Math.floor(seconds)} 秒` : `${Math.floor(seconds / 60)} 分 ${Math.floor(seconds % 60)} 秒`

function historyError(error: unknown) {
  if (isAxiosError(error) && error.response?.status === 404 && error.config?.url === '/api/history') {
    return '当前连接的服务器版本还没有历史记录接口。'
  }
  return '历史记录暂不可用，请检查后端连接后重试。'
}

function Charts({ rows, stats }: { rows: BatchSummary[]; stats: BatchCounts & { total: number } }) {
  let boundary = 0
  const distribution = groups.map(group => {
    const offset = boundary
    const count = stats[group.key]
    const ratio = count / Math.max(1, stats.total)
    boundary += ratio * 100
    return { ...group, count, ratio, offset }
  })
  const recent = rows.slice(0, 5)
  const maximum = Math.max(1, ...recent.map(b => b.total))
  return <div className="grid gap-5 min-[920px]:grid-cols-[1.08fr_1fr]">
    <section className="work-card !rounded-[18px] sm:!p-6">
      <h2 className="work-heading">筛选结果分布</h2>
      <p className="mt-1 work-muted">按各批次保存的分数线统计</p>
      <div className="mt-5 grid items-center gap-x-5 gap-y-4 min-[480px]:grid-cols-[minmax(116px,155px)_minmax(0,1fr)] xl:grid-cols-[168px_minmax(0,1fr)]">
        <figure className="relative mx-auto grid aspect-square w-36 place-items-center min-[480px]:w-full">
          <svg className="size-full -rotate-90" viewBox="0 0 160 160" role="img"
            aria-label={`${stats.total} 份简历。${distribution.map(row => `${row.label} ${row.count} 人`).join('，')}`}>
            <circle cx="80" cy="80" r="68" fill="none" stroke="#edf2f7" strokeWidth="16" />
            {distribution.filter(item => item.count > 0).map(item => <circle key={item.key} cx="80" cy="80" r="68" fill="none"
              stroke={item.color} strokeWidth="16" pathLength="100" strokeDasharray={`${item.ratio * 100} 100`} strokeDashoffset={-item.offset} />)}
          </svg>
          <div className="pointer-events-none absolute text-center tabular-nums" aria-hidden="true">
            <strong className="block text-4xl leading-none tracking-tight text-slate-900">{stats.total}</strong>
            <span className="mt-1.5 block text-xs text-slate-600">份简历</span>
          </div>
        </figure>
        <table aria-label="筛选结果人数和占比" className="w-full text-right text-[13px] tabular-nums text-slate-800">
          <thead className="border-b border-slate-100 text-[11px] text-slate-600"><tr>
            <th scope="col" className="pb-2 text-left font-medium">筛选结果</th>
            <th scope="col" className="pb-2 pl-2 font-medium">人数</th>
            <th scope="col" className="w-[3.7rem] pb-2 pl-2 font-medium">占比</th>
          </tr></thead>
          <tbody className="divide-y divide-slate-100">{distribution.map(item => <tr key={item.key}>
            <th scope="row" className="py-2 text-left font-medium"><span aria-hidden="true" className="mr-2 inline-block size-2 rounded-full"
              style={{ background: item.color }} />{item.label}</th>
            <td className="py-2 pl-2 font-semibold">{item.count}</td>
            <td className="py-2 pl-2 text-slate-600">{chartPercent.format(item.ratio)}</td>
          </tr>)}</tbody>
        </table>
      </div>
    </section>
    <section className="work-card !rounded-[18px] sm:!p-6">
      <h2 className="work-heading">最近批次</h2>
      <p className="mt-1 work-muted">最近完成的批次 · 最多显示 5 批</p>
      {!recent.length && <p className="mt-5 work-muted">完成分析后会显示各批次分布。</p>}
      <ul className="mt-4 divide-y divide-slate-100">
        {recent.map(row => <li className="grid items-center gap-x-3 gap-y-2 py-3 text-sm first:pt-1 last:pb-0 grid-cols-[minmax(0,1fr)_auto] min-[480px]:grid-cols-[minmax(0,1fr)_minmax(65px,0.8fr)_auto]" key={row.id}>
          <div className="min-w-0">
            <strong className="block break-words text-[13px] font-semibold text-slate-900">{row.title}</strong>
            <time className="mt-0.5 block text-xs text-slate-600" dateTime={row.created_at}>{chartDate.format(new Date(row.created_at))}</time>
          </div>
          <div className="col-span-2 row-start-2 flex h-2.5 overflow-hidden rounded-full bg-slate-100 min-[480px]:col-span-1 min-[480px]:row-start-auto" role="img"
            aria-label={groups.map(g => `${g.label}：${row.counts[g.key]} 人`).join('，')}>
            {groups.filter(g => row.counts[g.key] > 0).map(g => <span key={g.key} style={{ width: `${100 * row.counts[g.key] / maximum}%`, background: g.color }} />)}
          </div>
          <strong className="col-start-2 row-start-1 whitespace-nowrap text-right tabular-nums min-[480px]:col-start-auto min-[480px]:row-start-auto">{row.total} 人</strong>
        </li>)}
      </ul>
    </section>
  </div>
}

export function HistoryDashboard() {
  const [data, setData] = useState<Awaited<ReturnType<typeof listHistory>> | null>(null)
  const [search, setSearch] = useState('')
  const [startDate, setStartDate] = useState('')
  const [endDate, setEndDate] = useState('')
  const [status, setStatus] = useState<BatchStatus | ''>('')
  const [index, setIndex] = useState<{ key: number; filters: CandidateFilters }>({ key: 0, filters: {} })
  const [activeBatch, setActiveBatch] = useState('')
  const [revision, setRevision] = useState(0)
  const [detail, setDetail] = useState<BatchDetail | null>(null)
  const batchPanel = useRef<HTMLDetailsElement>(null)
  const candidatePanel = useRef<HTMLDivElement>(null)
  const [draft, setDraft] = useState<BatchSummary | null>(null)
  const [review, setReview] = useState<{ batchId: string; candidate: WSResultMsg['result'] } | null>(null)
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState('')

  async function refresh() {
    setData(await listHistory())
    setRevision(n => n + 1)
  }
  useEffect(() => {
    let live = true
    void listHistory().then(value => { if (live) setData(value) }).catch(error => {
      if (live) setMessage(historyError(error))
    })
    return () => { live = false }
  }, [])
  async function act(action: () => Promise<void>) {
    setBusy(true)
    setMessage('')
    try { await action() }
    catch (error) { setMessage(historyError(error)) }
    finally { setBusy(false) }
  }

  useEffect(() => {
    if (!index.key) return
    candidatePanel.current?.querySelector<HTMLSelectElement>('[aria-label="选择批次"]')?.focus({ preventScroll: true })
    candidatePanel.current?.scrollIntoView({ block: 'start' })
  }, [index.key])

  function chooseBatch(id: string) {
    setActiveBatch(id)
    setDetail(null)
  }

  function openBatch(row: BatchSummary, band: NonNullable<CandidateFilters['band']> = '') {
    chooseBatch(row.id)
    setDraft(null)
    setIndex(current => ({ key: current.key + 1, filters: { job: row.job_name, band } }))
    if (batchPanel.current) batchPanel.current.open = false
  }
  function openCandidate(entry: HistoryCandidate) {
    void act(async () => {
      const batch = await getHistoryBatch(entry.batch_id)
      const candidate = batch.candidates.find(c => c.candidate_id === entry.candidate_id)
      if (candidate) setReview({ batchId: batch.id, candidate })
    })
  }

  const searchTokens = search.trim().toLowerCase().split(/\s+/).filter(Boolean)
  const rows = (data?.batches || []).filter(b => {
    const day = new Date(b.created_at).toLocaleDateString('sv-SE')
    return (!status || b.status === status) && (!startDate || day >= startDate) && (!endDate || day <= endDate)
      && searchTokens.every(token => [b.title, b.job_name, b.role, b.theme, b.note, b.jd_version, day].join(' ').toLowerCase().includes(token))
  })

  return <section className="work-page space-y-4">
    <div><h1 className="work-title">历史看板</h1><p className="work-muted">按岗位、批次和分档查找候选人报告。</p></div>
    {message && <p role="alert" className="rounded-lg bg-amber-50 p-3 text-sm text-amber-900">{message}
      <button className="ml-2 underline" onClick={() => void act(refresh)}>重试</button></p>}
    {!data && !message && <p role="status" className="work-muted">正在加载历史记录…</p>}
    {data && <details ref={batchPanel} className="group rounded-2xl border border-slate-200 bg-white shadow-sm">
      <summary className="flex cursor-pointer list-none items-center justify-between gap-3 rounded-2xl px-4 py-3.5 sm:px-5">
        <span className="flex flex-wrap items-center gap-x-3 gap-y-1"><strong className="work-heading">批次与统计</strong>
          <span className="text-xs text-slate-600">{data.stats.batches} 个批次 · {data.stats.total} 份简历</span></span>
        <ChevronDown size={16} aria-hidden="true" className="shrink-0 text-slate-500 group-open:rotate-180" />
      </summary>
      <div className="space-y-4 border-t border-slate-100 bg-slate-50/50 p-3 sm:p-4">
      <Charts rows={data.batches} stats={data.stats} />
      <section className="work-card space-y-3">
        <h2 className="work-heading">批次记录</h2>
        <div className="flex flex-wrap gap-2">
          <input className="work-input flex-1 min-w-48" type="search" aria-label="搜索批次" placeholder="批次、岗位、日期或备注" value={search} onChange={e => setSearch(e.target.value)} />
          <select className="work-input" aria-label="筛选批次状态" value={status} onChange={e => setStatus(e.target.value as BatchStatus | '')}>
            <option value="">全部状态</option>
            {Object.entries(statusLabels).map(([key, label]) => <option value={key} key={key}>{label}</option>)}
          </select>
          <input className="work-input" type="date" aria-label="批次开始日期" value={startDate} onChange={e => setStartDate(e.target.value)} />
          <input className="work-input" type="date" aria-label="批次结束日期" value={endDate} onChange={e => setEndDate(e.target.value)} />
        </div>
        {!rows.length ? <p className="work-muted py-3">没有符合条件的历史批次。</p> : <div className="history-results">
        <table role="table" aria-label="历史批次记录" className="history-table batch-record-table">
          <thead role="rowgroup"><tr role="row">
            <th role="columnheader" scope="col">批次信息</th><th role="columnheader" scope="col" className="w-[27%]">分析结果</th>
            <th role="columnheader" scope="col" className="w-[12%]">用时</th><th role="columnheader" scope="col" className="w-[12%]">状态</th>
            <th role="columnheader" scope="col" className="w-44">管理</th>
          </tr></thead>
          <tbody role="rowgroup">{rows.map(row => <tr role="row" key={row.id}>
            <td role="cell" className="batch-record-name">
              <strong className="block break-words font-semibold text-slate-950">{row.title}</strong>
              {row.job_name.trim() !== row.title.trim() && <p className="mt-1 break-words text-xs text-slate-600">{row.job_name}</p>}
              <div className="mt-1.5 flex flex-wrap items-center gap-x-2.5 gap-y-1 text-xs text-slate-500">
                <time dateTime={row.created_at}>{formatDate(row.created_at)}</time>
                <span className="rounded bg-slate-100 px-1.5 py-0.5 text-[11px] text-slate-600">{row.jd_known ? `JD ${row.jd_version.slice(0, 8)}` : '未保存 JD'}</span>
              </div>
            </td>
            <td role="cell" className="batch-record-count">
              <div className="flex items-baseline gap-1.5"><strong className="text-2xl font-semibold leading-none tabular-nums text-slate-900">{row.total}</strong><span className="text-xs text-slate-500">人</span></div>
              <div className="mt-2 flex flex-wrap gap-1.5">
                <button type="button" className="batch-result-link bg-emerald-50 text-emerald-800 ring-emerald-200 hover:bg-emerald-100" disabled={busy} onClick={() => openBatch(row, 'high')}>优秀分档 <strong>{row.counts.high}</strong></button>
                <button type="button" className="batch-result-link bg-blue-50 text-blue-800 ring-blue-200 hover:bg-blue-100" disabled={busy} onClick={() => openBatch(row, 'medium')}>备选 <strong>{row.counts.scored}</strong></button>
              </div>
            </td>
            <td role="cell" className="batch-record-elapsed whitespace-nowrap text-xs tabular-nums text-slate-600"><span className="mr-1.5 min-[1024px]:hidden">用时</span>{formatDuration(row.elapsed)}</td>
            <td role="cell" className="batch-record-state"><span className={`inline-flex whitespace-nowrap rounded-full px-2.5 py-1 text-xs font-medium ring-1 ring-inset ${batchStatusTone[row.status]}`}>{statusLabels[row.status]}</span></td>
            <td role="cell" className="batch-record-actions"><div className="flex flex-wrap items-center gap-1.5">
              <button type="button" className="history-action border-slate-900 bg-slate-900 text-white hover:bg-slate-700" disabled={busy} onClick={() => openBatch(row)}>查看</button>
              <button type="button" className="history-action" disabled={busy} onClick={() => setDraft(row)}>编辑</button>
              <button type="button" className="min-h-9 rounded-lg px-2 text-xs font-medium text-rose-700 hover:bg-rose-50 disabled:opacity-50" disabled={busy} onClick={() => {
                if (window.confirm(`删除批次「${row.title}」及其历史报告？`)) void act(async () => {
                  await deleteHistoryBatch(row.id)
                  if (activeBatch === row.id) chooseBatch('')
                  if (draft?.id === row.id) setDraft(null)
                  await refresh()
                })
              }}>删除</button>
            </div></td>
          </tr>)}</tbody>
        </table></div>}
      </section>
    {draft && <form className="work-card space-y-3" onSubmit={e => {
      e.preventDefault()
      if (draft.title.trim()) void act(async () => {
        await updateHistoryBatch(draft.id, { title: draft.title, status: draft.status, note: draft.note })
        if (detail?.id === draft.id) setDetail(null)
        await refresh()
        setDraft(null)
      })
    }}>
      <h2 className="work-heading">编辑批次</h2>
      <label className="block">批次名称<input className="work-input block w-full" required maxLength={150} value={draft.title} onChange={e => setDraft({ ...draft, title: e.target.value })} /></label>
      <label className="block">复核状态<select className="work-input block" value={draft.status} onChange={e => setDraft({ ...draft, status: e.target.value as BatchStatus })}>
        {Object.entries(statusLabels).map(([key, label]) => <option value={key} key={key}>{label}</option>)}
      </select></label>
      <label className="block">人工备注<textarea className="work-input block w-full" maxLength={1500} value={draft.note} onChange={e => setDraft({ ...draft, note: e.target.value })} /></label>
      <div className="flex gap-2"><button className="work-button work-primary" disabled={busy}>保存记录</button><button type="button" className="work-button" onClick={() => setDraft(null)}>取消</button></div>
    </form>}
      </div>
    </details>}
    <div ref={candidatePanel} className="scroll-mt-4">
      <HistoryCandidateIndex key={index.key} initial={index.filters} revision={revision} batches={data?.batches ?? []}
        batchId={activeBatch} onBatchChange={chooseBatch} onReview={openCandidate} configuration={<>
          <button type="button" className="history-action" disabled={busy} aria-expanded={detail?.id === activeBatch} onClick={() => {
            if (detail?.id === activeBatch) setDetail(null)
            else void act(async () => setDetail(await getHistoryBatch(activeBatch)))
          }}>当时使用的配置</button>
          {detail?.id === activeBatch && <div className="basis-full space-y-2 rounded-xl border border-slate-200 bg-slate-50 p-3">
            <HistoryScoringRule version={detail} />
            {detail.note && <p className="work-muted">批次备注　{detail.note}</p>}
            <p className="work-muted whitespace-pre-wrap">{detail.configuration.job_description}</p>
            {detail.configuration.theme?.focus && <p className="work-muted">{detail.configuration.theme.focus}</p>}
            {detail.configuration.interview_focus && <p className="work-muted">岗位面试重点　{detail.configuration.interview_focus}</p>}
            {detail.configuration.round_focus && <p className="work-muted">本轮重点　{detail.configuration.round_focus}</p>}
            <ul className="text-sm">{detail.configuration.scoring_schema?.dimensions.map(d => <li key={d.name}>{d.label} · {d.max_points} 分</li>)}</ul>
          </div>}
        </>} />
    </div>
    {review?.candidate.analysis && <CandidateReviewDialog batchId={review.batchId}
      candidateId={review.candidate.candidate_id} name={review.candidate.name || review.candidate.file_name} analysis={review.candidate.analysis}
      onConfirmed={() => void act(refresh)} onClose={() => setReview(null)}
    />}
  </section>
}
