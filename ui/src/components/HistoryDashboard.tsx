import { useEffect, useState } from 'react'
import { deleteHistoryBatch, getHistoryBatch, getHistoryReportUrl, listHistory, updateHistoryBatch } from '../api/client'
import type { BatchCounts, BatchDetail, BatchStatus, BatchSummary, Stage } from '../types'

const statusLabels: Record<BatchStatus, string> = { pending: '待处理', reviewed: '已复核', archived: '已归档' }
const resultLabels: Partial<Record<Stage, string>> = { done: '已评分', review: '待复核', filtered: '初筛未通过', error: '处理失败', skipped: '已跳过' }
const groups: { key: keyof BatchCounts; label: string; color: string }[] = [
  { key: 'passed', label: '高度匹配 · ≥80', color: '#20976a' },
  { key: 'scored', label: '已评分 · <80', color: '#5375de' },
  { key: 'review', label: '待复核', color: '#ce9237' },
  { key: 'filtered', label: '初筛未通过', color: '#c85e69' },
  { key: 'other', label: '失败或跳过', color: '#8795a8' },
]
const formatDate = (value: string) => new Date(value).toLocaleString('zh-CN', { dateStyle: 'medium', timeStyle: 'short' })
export const formatDuration = (seconds: number) => seconds < 60 ? `${Math.floor(seconds)} 秒` : `${Math.floor(seconds / 60)} 分 ${Math.floor(seconds % 60)} 秒`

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

export function HistoryDashboard() {
  const [data, setData] = useState<Awaited<ReturnType<typeof listHistory>> | null>(null)
  const [search, setSearch] = useState('')
  const [status, setStatus] = useState<BatchStatus | ''>('')
  const [detail, setDetail] = useState<BatchDetail | null>(null)
  const [draft, setDraft] = useState<BatchSummary | null>(null)
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState('')

  async function refresh() {
    setData(await listHistory())
  }
  useEffect(() => {
    let live = true
    void listHistory().then(value => { if (live) setData(value) }).catch(() => {
      if (live) setMessage('历史记录暂不可用，请检查 PostgreSQL 连接。')
    })
    return () => { live = false }
  }, [])
  async function act(action: () => Promise<void>) {
    setBusy(true)
    setMessage('')
    try { await action() }
    catch { setMessage('操作失败，请重试。') }
    finally { setBusy(false) }
  }
  const rows = (data?.batches || []).filter(b => (!status || b.status === status) &&
    [b.title, b.role, b.theme].some(value => value.toLowerCase().includes(search.trim().toLowerCase())))

  return <section className="work-page space-y-4">
    <div><h1 className="work-title">历史看板</h1><p className="work-muted">找回报告、评分和批次使用的配置。</p></div>
    {message && <p role="alert" className="rounded-lg bg-amber-50 p-3 text-sm text-amber-900">{message}
      <button className="ml-2 underline" onClick={() => void act(refresh)}>重试</button></p>}
    {!data && !message && <p role="status" className="work-muted">正在加载历史记录…</p>}
    {data && <>
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
        {([['分析批次', data.stats.batches], ['简历总数', data.stats.total], ['高度匹配人数', data.stats.passed], ['待复核人数', data.stats.review]] as const)
          .map(([label, value]) => <div className="work-card" key={label}><p className="work-muted">{label}</p><strong className="text-3xl">{value}</strong></div>)}
      </div>
      <Charts rows={data.batches} stats={data.stats} />
      <section className="work-card space-y-3">
        <h2 className="work-heading">批次记录</h2>
        <div className="flex flex-wrap gap-2">
          <input className="work-input flex-1 min-w-48" type="search" aria-label="搜索批次" placeholder="搜索批次、岗位或主题" value={search} onChange={e => setSearch(e.target.value)} />
          <select className="work-input" aria-label="筛选批次状态" value={status} onChange={e => setStatus(e.target.value as BatchStatus | '')}>
            <option value="">全部状态</option>
            {Object.entries(statusLabels).map(([key, label]) => <option value={key} key={key}>{label}</option>)}
          </select>
        </div>
        {!rows.length ? <p className="work-muted py-3">没有符合条件的历史批次。</p> : <div className="overflow-x-auto"><table className="work-table">
          <thead><tr><th>批次</th><th>主题</th><th>人数</th><th>用时</th><th>状态</th><th>管理</th></tr></thead>
          <tbody>{rows.map(row => <tr key={row.id}>
            <td><strong>{row.title}</strong><p className="work-muted">{formatDate(row.created_at)}</p></td>
            <td>{row.theme}</td><td>{row.total}</td><td>{formatDuration(row.elapsed)}</td><td>{statusLabels[row.status]}</td>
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
      <p className="work-muted">{detail.note || `${detail.role} · ${detail.theme} · ${formatDuration(detail.elapsed)}`}</p>
      <details><summary className="cursor-pointer font-medium text-blue-700">当时使用的配置</summary>
        <p className="work-muted whitespace-pre-wrap mt-2">{detail.configuration.job_description}</p>
        <p className="work-muted mt-2">{detail.configuration.theme?.focus}</p>
        <ul className="mt-2 text-sm">{detail.configuration.scoring_schema?.dimensions.map(d => <li key={d.name}>{d.label} · {d.max_points} 分</li>)}</ul>
      </details>
      <div className="overflow-x-auto"><table className="work-table"><thead><tr><th>候选人</th><th>评分</th><th>结果</th><th>报告</th></tr></thead>
        <tbody>{detail.candidates.map(c => <tr key={c.candidate_id}>
          <td>{c.name || c.file_name}</td><td>{c.score ?? '—'}</td>
          <td>{c.screening_reason || c.error || resultLabels[c.stage] || '未评分'}</td>
          <td>{c.analysis?.report && <div className="flex gap-2"><a className="text-blue-700" href={getHistoryReportUrl(detail.id, c.candidate_id, 'html')} target="_blank" rel="noreferrer">查看 HTML</a>
            <a className="text-blue-700" href={getHistoryReportUrl(detail.id, c.candidate_id, 'docx')}>下载 Word</a></div>}</td>
        </tr>)}</tbody>
      </table></div>
    </section>}
  </section>
}
