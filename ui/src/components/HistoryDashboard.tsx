import { useEffect, useState } from 'react'
import { isAxiosError } from 'axios'
import { deleteHistoryBatch, downloadHistoryReports, getHistoryBatch, getHistoryReportUrl, listHistory, updateHistoryBatch } from '../api/client'
import type { BatchCounts, BatchDetail, BatchStatus, BatchSummary, HistoryCandidate, Stage, WSResultMsg } from '../types'
import { CandidateReviewDialog } from './CandidateReviewDialog'
import { matchVerdictLabels } from './CandidateBrief'
import { HistoryCandidateIndex, HistoryScore, outcomeLabels, type CandidateFilters } from './HistoryCandidateIndex'

const statusLabels: Record<BatchStatus, string> = { pending: '待处理', reviewed: '已复核', archived: '已归档' }
const resultLabels: Partial<Record<Stage, string>> = { done: '已评分', review: '待复核', filtered: '初筛未通过', error: '处理失败', skipped: '已跳过' }
const groups: { key: keyof BatchCounts; label: string; color: string }[] = [
  { key: 'passed', label: '高分可推进', color: '#20976a' },
  { key: 'scored', label: '其他可推进', color: '#5375de' },
  { key: 'review', label: '优先复核', color: '#ce9237' },
  { key: 'information_needed', label: '资料待补', color: '#9c80c9' },
  { key: 'filtered', label: '初筛未通过', color: '#c85e69' },
  { key: 'other', label: '失败或跳过', color: '#8795a8' },
]
const formatDate = (value: string) => new Date(value).toLocaleString('zh-CN', { dateStyle: 'medium', timeStyle: 'short' })
export const formatDuration = (seconds: number) => seconds < 60 ? `${Math.floor(seconds)} 秒` : `${Math.floor(seconds / 60)} 分 ${Math.floor(seconds % 60)} 秒`

function historyError(error: unknown) {
  if (isAxiosError(error) && error.response?.status === 404 && error.config?.url === '/api/history') {
    return '当前连接的服务器版本还没有历史记录接口。'
  }
  return '历史记录暂不可用，请检查后端连接后重试。'
}

function Charts({ rows, stats }: { rows: BatchSummary[]; stats: BatchCounts & { total: number } }) {
  let boundary = 0
  const arcs = groups.map(({ key, color }) => {
    const start = boundary
    boundary += 100 * stats[key] / Math.max(1, stats.total)
    return `${color} ${start}% ${boundary}%`
  })
  const recent = rows.slice(0, 5)
  const maximum = Math.max(1, ...recent.map(b => b.total))
  return <div className="grid gap-4 md:grid-cols-2">
    <section className="work-card">
      <h2 className="work-heading">筛选结果分布</h2>
      <p className="work-muted">全部历史批次 · 高度匹配按 80 分统计</p>
      <div className="mt-4 flex flex-wrap items-center gap-5">
        <div className="history-ring" style={{ background: stats.total ? `conic-gradient(${arcs.join(',')})` : '#edf1f6' }}>
          <span><strong className="text-3xl block">{stats.total}</strong>份简历</span>
        </div>
        <ul className="flex-1 min-w-36 text-sm space-y-2">
          {groups.map(({ key, label, color }) => <li key={key} className="flex items-center justify-between gap-3">
            <span><i className="inline-block w-2.5 h-2.5 rounded-sm mr-2" style={{ background: color }} />{label}</span>
            <strong>{stats[key]}</strong>
          </li>)}
        </ul>
      </div>
    </section>
    <section className="work-card">
      <h2 className="work-heading">最近批次</h2>
      <p className="work-muted">最多展示 5 批</p>
      <div className="mt-4 space-y-3">
        {!recent.length && <p className="work-muted">完成分析后会显示各批次分布。</p>}
        {recent.map(row => <div className="grid items-center gap-2 grid-cols-[minmax(0,1fr)_minmax(65px,1fr)_42px] text-sm" key={row.id}>
          <span title={row.title} className="truncate">{row.title}</span>
          <div className="flex h-2 rounded-full overflow-hidden bg-slate-100" role="img"
            aria-label={groups.map(g => `${g.label}：${row.counts[g.key]} 人`).join('，')}>
            {groups.map(g => <span key={g.key} style={{ width: `${100 * row.counts[g.key] / maximum}%`, background: g.color }} />)}
          </div>
          <strong className="text-right">{row.total} 人</strong>
        </div>)}
      </div>
    </section>
  </div>
}

function HistoryReports({ batch, onReview }: { batch: BatchDetail; onReview: (candidate: WSResultMsg['result']) => void }) {
  const [selection, setSelection] = useState<string[]>([])
  const [formats, setFormats] = useState<('html' | 'docx')[]>(['html'])
  const [downloading, setDownloading] = useState(false)
  const [downloadError, setDownloadError] = useState(false)
  const exportable = batch.candidates.filter(candidate => candidate.analysis?.report).map(candidate => candidate.candidate_id)
  const selected = exportable.filter(id => selection.includes(id))
  const allSelected = exportable.length > 0 && selected.length === exportable.length
  const scoreOf = (candidate: WSResultMsg['result']) => candidate.outcome?.current_score ?? candidate.analysis?.match_summary?.evidence_score ?? candidate.score
  const scored = batch.candidates.filter(candidate => scoreOf(candidate) != null)
  const unscored = batch.candidates.filter(candidate => scoreOf(candidate) == null)

  async function download() {
    setDownloading(true)
    setDownloadError(false)
    try {
      await downloadHistoryReports(batch.id, selected, formats)
    } catch {
      setDownloadError(true)
    } finally {
      setDownloading(false)
    }
  }

  return <>
    {exportable.length > 0 && <div className="flex flex-wrap items-center gap-3 text-sm">
      <label className="flex items-center gap-2">
        <input type="checkbox" checked={allSelected} disabled={downloading}
          onChange={event => setSelection(event.target.checked ? exportable : [])} />
        全选有报告的候选人
      </label>
      <fieldset className="flex items-center gap-3" aria-label="报告格式" disabled={downloading}>
        {([['HTML', 'html'], ['Word', 'docx']] as const).map(([label, format]) => <label key={format} className="flex items-center gap-1">
          <input type="checkbox" checked={formats.includes(format)} onChange={event => {
            const checked = event.target.checked
            setFormats(current => checked ? [...current, format] : current.filter(value => value !== format))
          }} />{label}
        </label>)}
      </fieldset>
      <button type="button" className="work-button work-primary" disabled={downloading || !selected.length || !formats.length}
        onClick={() => void download()}>{downloading ? '正在打包…' : `下载 ZIP（${selected.length} 份）`}</button>
    </div>}
    {downloadError && <p role="alert" className="work-muted">报告下载失败，请重新下载或打开单人报告确认该报告可读取。</p>}
    {([['按当前分降序', scored], ['未生成评分', unscored]] as const).map(([label, candidates]) => candidates.length > 0 &&
      <div className="space-y-2" key={label}>
        <h3 className="font-medium">{label}（{candidates.length} 人）</h3>
        <div className="overflow-x-auto"><table className="work-table" aria-label={label}>
          <thead><tr>{exportable.length > 0 && <th>选择</th>}<th>候选人</th><th>评分</th><th>结果</th><th>报告</th></tr></thead>
          <tbody>{candidates.map(candidate => {
            const id = candidate.candidate_id
            const name = candidate.name || candidate.file_name
            const report = candidate.analysis?.report
            return <tr key={id}>
              {exportable.length > 0 && <td>{report && <input type="checkbox" aria-label={`选择 ${name} 的报告`}
                checked={selected.includes(id)} disabled={downloading} onChange={event => {
                  const checked = event.target.checked
                  setSelection(current => checked ? [...current, id] : current.filter(value => value !== id))
                }} />}</td>}
              <td>{name}</td><td>{candidate.outcome ? <HistoryScore outcome={candidate.outcome} /> : scoreOf(candidate) ?? '—'}</td>
              <td>{candidate.outcome
                ? <><strong>{outcomeLabels[candidate.outcome.status]}</strong><p className="work-muted">{candidate.outcome.reason}</p></>
                : candidate.analysis?.match_summary
                ? <><strong>{matchVerdictLabels[candidate.analysis.match_summary.verdict]}</strong>
                  <p className="work-muted">{candidate.analysis.match_summary.reason}</p></>
                : candidate.screening_reason || candidate.error || resultLabels[candidate.stage] || '未评分'}</td>
              <td>{report && <div className="flex flex-wrap gap-2">
                {!import.meta.env.VITE_HOPEWISE_REMOTE_PREVIEW && <button type="button" className="work-button" onClick={() => onReview(candidate)}>
                  信息补充
                </button>}
                <a className="work-button" href={getHistoryReportUrl(batch.id, id, 'html')} target="_blank" rel="noreferrer">查看 HTML</a>
                <a className="work-button" href={getHistoryReportUrl(batch.id, id, 'docx')}>下载 Word</a>
              </div>}</td>
            </tr>
          })}</tbody>
        </table></div>
      </div>)}
  </>
}

export function HistoryDashboard() {
  const [data, setData] = useState<Awaited<ReturnType<typeof listHistory>> | null>(null)
  const [search, setSearch] = useState('')
  const [startDate, setStartDate] = useState('')
  const [endDate, setEndDate] = useState('')
  const [status, setStatus] = useState<BatchStatus | ''>('')
  const [index, setIndex] = useState<CandidateFilters | null>(null)
  const [revision, setRevision] = useState(0)
  const [detail, setDetail] = useState<BatchDetail | null>(null)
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

  function openIndex(row: BatchSummary, filters: CandidateFilters) {
    setIndex({ job: row.job_name, jd: row.jd_version, ...filters })
    setDraft(null)
    setDetail(null)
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
    <div><h1 className="work-title">历史看板</h1><p className="work-muted">找回报告、评分和批次使用的配置。</p></div>
    <nav aria-label="历史查看方式" className="flex flex-wrap gap-2">
      <button className={`work-button ${index === null ? 'work-primary' : ''}`} onClick={() => setIndex(null)}>批次记录</button>
      <button className={`work-button ${index !== null ? 'work-primary' : ''}`} onClick={() => { setIndex({}); setDraft(null); setDetail(null) }}>按岗位看候选人</button>
    </nav>
    {message && <p role="alert" className="rounded-lg bg-amber-50 p-3 text-sm text-amber-900">{message}
      <button className="ml-2 underline" onClick={() => void act(refresh)}>重试</button></p>}
    {!data && !message && <p role="status" className="work-muted">正在加载历史记录…</p>}
    {index && <HistoryCandidateIndex initial={index} revision={revision} onReview={openCandidate} />}
    {data && index === null && <>
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
        {([['分析批次', data.stats.batches], ['简历总数', data.stats.total], ['可推进', data.stats.advance], ['优先复核', data.stats.review]] as const)
          .map(([label, value]) => <div className="work-card" key={label}><p className="work-muted">{label}</p><strong className="text-3xl">{value}</strong></div>)}
      </div>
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
        {!rows.length ? <p className="work-muted py-3">没有符合条件的历史批次。</p> : <div className="overflow-x-auto"><table className="work-table">
          <thead><tr><th>批次</th><th>主题</th><th>人数</th><th>用时</th><th>状态</th><th>管理</th></tr></thead>
          <tbody>{rows.map(row => <tr key={row.id}>
            <td><strong>{row.title}</strong><p className="work-muted">{formatDate(row.created_at)}</p></td>
            <td>{row.job_name}<p className="work-muted">{row.jd_known ? `JD ${row.jd_version.slice(0, 8)}` : '未保存 JD'}</p></td><td>{row.total}
              <div className="flex flex-wrap gap-2 text-xs">
                <button className="text-blue-800 underline" onClick={() => openIndex(row, { band: 'high' })}>高分 {row.counts.high}</button>
                <button className="text-blue-800 underline" onClick={() => openIndex(row, { status: 'advance' })}>可推进 {row.counts.advance}</button>
                <button className="text-blue-800 underline" onClick={() => openIndex(row, { status: 'priority_review' })}>优先复核 {row.counts.review}</button>
              </div>
            </td><td>{formatDuration(row.elapsed)}</td><td>{statusLabels[row.status]}</td>
            <td><div className="flex gap-2">
              <button className="work-button" disabled={busy} onClick={() => void act(async () => { setDetail(await getHistoryBatch(row.id)); setDraft(null) })}>查看</button>
              <button className="work-button" disabled={busy} onClick={() => { setDraft(row); setDetail(null) }}>编辑</button>
              <button className="work-button text-red-700" disabled={busy} onClick={() => {
                if (window.confirm(`删除批次「${row.title}」及其历史报告？`)) void act(async () => {
                  await deleteHistoryBatch(row.id)
                  if (detail?.id === row.id) setDetail(null)
                  if (draft?.id === row.id) setDraft(null)
                  await refresh()
                })
              }}>删除</button>
            </div></td>
          </tr>)}</tbody>
        </table></div>}
      </section>
    </>}
    {draft && <form className="work-card space-y-3" onSubmit={e => {
      e.preventDefault()
      if (draft.title.trim()) void act(async () => {
        await updateHistoryBatch(draft.id, { title: draft.title, status: draft.status, note: draft.note })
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
    {detail && <section className="work-card space-y-3" aria-label="批次详情">
      <div className="flex items-center justify-between gap-3"><h2 className="work-heading">{detail.title}</h2><button className="work-button" onClick={() => setDetail(null)}>关闭详情</button></div>
      <p className="work-muted">{detail.note || [detail.role, detail.theme, formatDuration(detail.elapsed)].filter(Boolean).join(' · ')}</p>
      <details><summary className="cursor-pointer font-medium text-blue-700">当时使用的配置</summary>
        <p className="work-muted whitespace-pre-wrap mt-2">{detail.configuration.job_description}</p>
        {detail.configuration.theme?.focus && <p className="work-muted mt-2">{detail.configuration.theme.focus}</p>}
        {detail.configuration.interview_focus && <p className="work-muted mt-2">岗位面试重点　{detail.configuration.interview_focus}</p>}
        {detail.configuration.round_focus && <p className="work-muted mt-2">本轮重点　{detail.configuration.round_focus}</p>}
        <ul className="mt-2 text-sm">{detail.configuration.scoring_schema?.dimensions.map(d => <li key={d.name}>{d.label} · {d.max_points} 分</li>)}</ul>
      </details>
      <HistoryReports key={detail.id} batch={detail} onReview={candidate => setReview({ batchId: detail.id, candidate })} />
    </section>}
    {review?.candidate.analysis && <CandidateReviewDialog batchId={review.batchId}
      candidateId={review.candidate.candidate_id} name={review.candidate.name || review.candidate.file_name} analysis={review.candidate.analysis}
      onConfirmed={() => void act(async () => {
        await refresh()
        if (detail?.id === review.batchId) setDetail(await getHistoryBatch(review.batchId))
      })}
      onClose={() => setReview(null)} onSaved={saved => {
        setDetail(current => current?.id === review.batchId ? {
          ...current, candidate_reviews: { ...current.candidate_reviews, [review.candidate.candidate_id]: saved },
        } : current)
      }}
    />}
  </section>
}
