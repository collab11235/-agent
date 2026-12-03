import { RowMenu } from './RowMenu'
import { useEffect, useRef, useState } from 'react'
import { isAxiosError } from 'axios'
import { ChevronDown, Loader2 } from 'lucide-react'
import { deleteHistoryJob, getHistoryBatch, getJobBoardSettings, listHistory, listHistoryCandidates, saveJobBoardSettings } from '../api/client'
import type { BatchSummary, FollowUpStatus, HistoryCandidate, JobBoardSettings, WSResultMsg } from '../types'
import { CandidateReviewDialog } from './CandidateReviewDialog'
import { HistoryCandidateIndex, historyJobKey, latestCandidateResults } from './HistoryCandidateIndex'
import { WorkbenchDialog } from './WorkbenchDialog'

const recruiting: Record<JobBoardSettings['status'], string> = { open: '招聘中', paused: '已暂停', closed: '已结束' }
const recruitingTone: Record<JobBoardSettings['status'], string> = {
  open: 'bg-emerald-50 text-emerald-800 ring-emerald-200',
  paused: 'bg-amber-50 text-amber-900 ring-amber-200',
  closed: 'bg-slate-100 text-slate-700 ring-slate-200',
}
const matching = [
  { label: '优秀分档', color: '#229672', value: (c: HistoryCandidate) => ['advance', 'priority_review'].includes(c.outcome.status) },
  { label: '备选', color: '#4e78c9', value: (c: HistoryCandidate) => c.outcome.status === 'backup' },
  { label: '岗位不匹配', color: '#c78346', value: (c: HistoryCandidate) => c.outcome.status === 'filtered' },
  { label: '分析异常', color: '#8191a6', value: (c: HistoryCandidate) => c.outcome.status === 'other' },
]
const followPhases: { key: FollowUpStatus; label: string; color: string }[] = [
  { key: 'awaiting_interview', label: '待面试', color: '#8191a6' },
  { key: 'interviewed', label: '已面试 · 待审核', color: '#4e78c9' },
  { key: 'reviewed', label: '已审核', color: '#229672' },
]
export const formatDuration = (seconds: number) => seconds < 60 ? Math.floor(seconds) + ' 秒'
  : Math.floor(seconds / 60) + ' 分 ' + Math.floor(seconds % 60) + ' 秒'

type ChartRow = { label: string; color: string; count: number; onClick?: () => void }
type JobRow = { key: string; sourceName: string; settings: JobBoardSettings; count: number }

function DistributionChart({ title, scope, rows, total }: { title: string; scope: string; rows: ChartRow[]; total: number }) {
  let offset = 0
  const slices = rows.map(row => {
    const current = offset
    const ratio = total ? row.count / total : 0
    offset += ratio * 100
    return { ...row, ratio, offset: current }
  })
  const chartLabel = [scope, total + ' 位候选人', ...slices.map(row => row.label + ' ' + row.count + ' 人')].join('，')
  return <section className="work-card !rounded-[18px] sm:!p-6">
    <h2 className="work-heading">{title}</h2>
    <p className="mt-1 work-muted">{scope}</p>
    <div className="mt-5 grid items-center gap-x-5 gap-y-4 min-[480px]:grid-cols-[minmax(116px,155px)_minmax(0,1fr)] xl:grid-cols-[168px_minmax(0,1fr)]">
      <figure className="relative mx-auto grid aspect-square w-36 place-items-center min-[480px]:w-full">
        <svg className="size-full -rotate-90" viewBox="0 0 160 160" role="img" aria-label={chartLabel}>
          <circle cx="80" cy="80" r="68" fill="none" stroke="#edf2f7" strokeWidth="16" />
          {slices.filter(item => item.count > 0).map(item => <circle key={item.label} cx="80" cy="80" r="68" fill="none"
            stroke={item.color} strokeWidth="16" pathLength="100" strokeDasharray={(item.ratio * 100) + ' 100'} strokeDashoffset={-item.offset} />)}
        </svg>
        <div className="pointer-events-none absolute text-center tabular-nums" aria-hidden="true">
          <strong className="block text-4xl leading-none tracking-tight text-slate-900">{total}</strong>
          <span className="mt-1.5 block text-xs text-slate-600">位候选人</span>
        </div>
      </figure>
      <table aria-label={title + '人数'} className="w-full text-right text-[13px] tabular-nums text-slate-800">
        <thead className="border-b border-slate-100 text-[11px] text-slate-600"><tr>
          <th scope="col" className="pb-2 text-left font-medium">状态</th>
          <th scope="col" className="pb-2 pl-2 font-medium">人数</th>
        </tr></thead>
        <tbody className="divide-y divide-slate-100">{slices.map(item => <tr key={item.label}>
          <th scope="row" className="py-2 text-left font-medium"><span aria-hidden="true" className="mr-2 inline-block size-2 rounded-full"
            style={{ background: item.color }} />{item.label}</th>
          <td className="py-2 pl-2 font-semibold">{item.onClick
            ? <button type="button" className="rounded px-1 text-blue-800 underline decoration-blue-300 underline-offset-2 hover:bg-blue-50"
                aria-label={'查看' + item.label + '候选人，共 ' + item.count + ' 人'} onClick={item.onClick}>{item.count}</button>
            : item.count}</td>
        </tr>)}</tbody>
      </table>
    </div>
  </section>
}

export function HistoryDashboard({ initialBatch = '', revision = 0 }: { initialBatch?: string; revision?: number }) {
  const [entries, setEntries] = useState<HistoryCandidate[] | null>(null)
  const [batches, setBatches] = useState<BatchSummary[]>([])
  const [settings, setSettings] = useState<Record<string, JobBoardSettings>>({})
  const [job, setJob] = useState('')
  const [jobSearch, setJobSearch] = useState('')
  const [status, setStatus] = useState<JobBoardSettings['status'] | ''>('')
  const [includeHidden, setIncludeHidden] = useState(false)
  const [index, setIndex] = useState<{ key: number; batch: string; follow: FollowUpStatus | ''; band: 'high' | ''; scroll: boolean }>(
    { key: 0, batch: '', follow: '', band: '', scroll: false },
  )
  const [draft, setDraft] = useState<JobRow | null>(null)
  const [draftError, setDraftError] = useState('')
  const [review, setReview] = useState<{ batchId: string; candidate: WSResultMsg['result'] } | null>(null)
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState('')
  const [pendingBatch, setPendingBatch] = useState('')
  const statisticsPanel = useRef<HTMLDetailsElement>(null)
  const [synced, setSynced] = useState('')
  const appliedBatch = useRef('')
  const candidatePanel = useRef<HTMLDivElement>(null)
  const remotePreview = Boolean(import.meta.env.VITE_HOPEWISE_REMOTE_PREVIEW)

  async function refresh() {
    const [rows, history, board] = await Promise.all([listHistoryCandidates(), listHistory(), getJobBoardSettings()])
    setSynced(new Date().toLocaleTimeString('zh-CN'))
    setEntries(rows)
    setBatches(history.batches)
    setSettings(board)
  }

  useEffect(() => {
    const update = () => { void refresh().catch(() => setMessage('复评已发布，历史列表暂时未能刷新。')) }
    window.addEventListener('interview-published', update)
    return () => window.removeEventListener('interview-published', update)
  }, [])

  useEffect(() => {
    let active = true
    let timer: number | undefined
    const deadline = Date.now() + 180_000
    const load = async () => {
      try {
        const [rows, history, board] = await Promise.all([listHistoryCandidates(), listHistory(), getJobBoardSettings()])
        if (!active) return
        setSynced(new Date().toLocaleTimeString('zh-CN'))
        setEntries(rows)
        setBatches(history.batches)
        setSettings(board)
        const source = history.batches.find(batch => batch.id === initialBatch)
        if (appliedBatch.current === initialBatch) return
        if (source && !board[historyJobKey(source.job_name)]?.hidden) {
          appliedBatch.current = initialBatch
          setPendingBatch('')
          setJob(historyJobKey(source.job_name))
          setIndex({ key: 1, batch: source.id, follow: '', band: '', scroll: true })
          return
        }
        if (initialBatch && Date.now() < deadline) {
          setPendingBatch(initialBatch)
          timer = window.setTimeout(load, 3000)
        } else {
          setPendingBatch('')
        }
      } catch {
        if (active) setMessage('历史记录暂不可用，请稍后重试。')
      }
    }
    void load()
    return () => { active = false; if (timer) window.clearTimeout(timer) }
  }, [initialBatch, revision])

  useEffect(() => {
    if (!index.scroll) return
    candidatePanel.current?.scrollIntoView({ block: 'start' })
    candidatePanel.current?.querySelector<HTMLSelectElement>('[aria-label="选择岗位"]')?.focus({ preventScroll: true })
  }, [index.key, index.scroll])

  async function act(action: () => Promise<void>) {
    setBusy(true)
    setMessage('')
    try { await action(); return true }
    catch (error) {
      const detail = isAxiosError(error) ? error.response?.data?.detail : null
      setMessage(typeof detail === 'string' ? detail : '历史看板更新失败，请稍后重试。')
      return false
    } finally { setBusy(false) }
  }

  const sourceNames = new Map<string, string>()
  for (const row of batches) {
    const key = historyJobKey(row.job_name)
    if (!sourceNames.has(key)) sourceNames.set(key, row.job_name)
  }
  for (const candidate of entries ?? []) {
    const key = historyJobKey(candidate.job_name)
    if (!sourceNames.has(key)) sourceNames.set(key, candidate.job_name)
  }
  const visibleEntries = entries?.filter(row => !settings[historyJobKey(row.job_name)]?.hidden) ?? null
  const latest = latestCandidateResults(visibleEntries ?? [])
  const byJob = new Map<string, number>()
  for (const row of latest) {
    const key = historyJobKey(row.job_name)
    byJob.set(key, (byJob.get(key) ?? 0) + 1)
  }
  const jobs: JobRow[] = [...sourceNames].map(([key, sourceName]) => ({
    key, sourceName, count: byJob.get(key) ?? 0,
    settings: settings[key] ?? { display_name: sourceName, status: 'open', hidden: false },
  }))
  const visibleJobs = jobs.filter(row => !row.settings.hidden)
  const hiddenJobsWithResults = jobs.filter(row => row.settings.hidden && (entries ?? []).some(
    candidate => historyJobKey(candidate.job_name) === row.key))
  const jobNames = visibleJobs.map(row => ({ key: row.key, name: row.settings.display_name }))
    .sort((a, b) => a.name.localeCompare(b.name, 'zh-CN'))
  const keyword = jobSearch.trim().toLowerCase()
  const jobRows = jobs.filter(row => (includeHidden || !row.settings.hidden) && (!status || row.settings.status === status) &&
    (row.settings.display_name + ' ' + row.sourceName).toLowerCase().includes(keyword))
  const chartScope = jobNames.find(row => row.key === job)?.name ?? '全部岗位'
  const chartRows = job ? latest.filter(row => historyJobKey(row.job_name) === job) : latest

  function openList(key: string, follow: FollowUpStatus | '' = '', scroll = true) {
    setJob(key)
    setIndex(current => ({ key: current.key + 1, batch: '', follow, band: '', scroll }))
  }

  async function store(row: JobRow, next: JobBoardSettings) {
    await saveJobBoardSettings(row.sourceName, next)
    setSettings(current => ({ ...current, [row.key]: next }))
  }

  function hideJob(row: JobRow) {
    if (!window.confirm('从历史看板隐藏「' + row.settings.display_name + '」？可在「显示已隐藏」中恢复。')) return
    void act(async () => {
      await store(row, { ...row.settings, hidden: true })
      if (job === row.key) openList('', '', false)
    })
  }

  function deleteJob(row: JobRow) {
    if (!window.confirm(`彻底删除「${row.settings.display_name}」的 ${(entries ?? []).filter(entry => historyJobKey(entry.job_name) === row.key).length} 条候选人历史记录及其分析报告、关联简历原件？已保存的岗位要求和评分表会保留。删除后无法恢复。`)) return
    void act(async () => {
      await deleteHistoryJob(row.sourceName)
      if (job === row.key) openList('', '', false)
      await refresh()
    })
  }

  function openCandidate(entry: HistoryCandidate) {
    void act(async () => {
      const batch = await getHistoryBatch(entry.batch_id)
      const candidate = batch.candidates.find(row => row.candidate_id === entry.candidate_id)
      if (!candidate) throw new Error('Missing candidate')
      setReview({ batchId: batch.id, candidate })
    })
  }

  return <section className="work-page space-y-4">
    <div className="flex flex-wrap items-end justify-between gap-2">
      <div><h1 className="work-title">历史看板</h1><p className="work-muted">按岗位查看候选人的匹配结果与面试进度。</p></div>
      <span className="work-muted">最近同步 · {synced || '读取中'}</span>
    </div>
    {hiddenJobsWithResults.length > 0 && <p role="status" className="work-alert work-alert-warning">
      {hiddenJobsWithResults.length} 个已隐藏岗位仍有历史分析结果。
      <button type="button" className="ml-2 font-semibold underline underline-offset-2" onClick={() => { setIncludeHidden(true); if (statisticsPanel.current) statisticsPanel.current.open = true }}>
        显示已隐藏岗位并恢复
      </button>
    </p>}
    {pendingBatch && <p role="status" className="work-alert work-alert-info">
      <Loader2 aria-hidden="true" className="mt-0.5 size-4 shrink-0 animate-spin text-blue-600" />
      分析任务进行中，完成后将自动展示结果，请勿关闭本页面…
    </p>}
    {message && <p role="alert" className="work-alert work-alert-warning">{message}
      <button className="ml-2 font-semibold underline underline-offset-2" onClick={() => void act(refresh)}>重试</button></p>}
    {entries && <details ref={statisticsPanel} open className="group rounded-2xl border border-slate-200 bg-white shadow-sm">
      <summary className="flex cursor-pointer list-none items-center justify-between gap-3 rounded-2xl px-4 py-3.5 sm:px-5">
        <span className="flex flex-wrap items-center gap-x-3 gap-y-1"><strong className="work-heading">岗位面试统计</strong>
          <span className="text-xs text-slate-600">{visibleJobs.length} 个岗位 · {latest.length} 位候选人</span></span>
        <ChevronDown size={16} aria-hidden="true" className="shrink-0 text-slate-500 group-open:rotate-180" />
      </summary>
      <div className="space-y-4 border-t border-slate-100 bg-slate-50/50 p-3 sm:p-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <label className="flex items-center gap-2 text-sm font-medium">统计范围<select className="work-input" aria-label="统计岗位" value={job} onChange={event => openList(event.target.value, '', false)}>
            <option value="">全部岗位</option>{jobNames.map(option => <option key={option.key} value={option.key}>{option.name}</option>)}
          </select></label>
        </div>
        <div className="grid gap-5 min-[920px]:grid-cols-2">
          <DistributionChart title="匹配结果分布" scope={chartScope} total={chartRows.length}
            rows={matching.map(group => ({ ...group, count: chartRows.filter(group.value).length }))} />
          <DistributionChart title="面试跟进分布" scope={chartScope} total={chartRows.length}
            rows={followPhases.map(phase => ({ ...phase, count: chartRows.filter(row => row.follow_up_status === phase.key).length,
              onClick: () => openList(job, phase.key) }))} />
        </div>
        <section className="work-card space-y-3">
          <h2 className="work-heading">岗位记录</h2>
          <div className="flex flex-wrap items-center gap-2">
            <input className="work-input min-w-44 flex-1" type="search" aria-label="搜索岗位" placeholder="岗位名称" value={jobSearch} onChange={e => setJobSearch(e.target.value)} />
            <select className="work-input" aria-label="筛选招聘状态" value={status} onChange={e => setStatus(e.target.value as typeof status)}>
              <option value="">全部招聘状态</option>{Object.entries(recruiting).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
            </select>
            <label className="flex items-center gap-2 px-1 text-sm text-slate-600"><input type="checkbox" checked={includeHidden}
              onChange={e => setIncludeHidden(e.target.checked)} />显示已隐藏</label>
          </div>
          {!jobRows.length ? <p className="work-muted py-3">没有符合条件的岗位。</p> : <div className="history-results">
            <table role="table" aria-label="岗位记录" className="history-table batch-record-table">
              <thead role="rowgroup"><tr role="row"><th scope="col">岗位</th><th scope="col" className="w-[18%]">候选人数</th>
                <th scope="col" className="w-[20%]">招聘状态</th><th scope="col" className="w-56">管理</th></tr></thead>
              <tbody role="rowgroup">{jobRows.map(row => <tr role="row" key={row.key}>
                <td className="batch-record-name"><strong className="block break-words font-semibold text-slate-950">{row.settings.display_name}</strong>
                  {row.settings.hidden && <span className="text-xs text-slate-500">已隐藏</span>}</td>
                <td className="batch-record-count"><strong className="text-xl font-semibold tabular-nums">{row.settings.hidden ? '—' : row.count}</strong>
                  {!row.settings.hidden && <span className="ml-1 text-xs text-slate-500">人</span>}</td>
                <td className="batch-record-state"><select aria-label={row.settings.display_name + '招聘状态'}
                  className={'rounded-lg border-0 px-2 py-1.5 text-xs font-medium ring-1 ring-inset ' + recruitingTone[row.settings.status]}
                  value={row.settings.status} disabled={busy || remotePreview || row.settings.hidden}
                  onChange={event => {
                    const next = event.target.value as JobBoardSettings['status']
                    void act(() => store(row, { ...row.settings, status: next }))
                  }}>
                  {Object.entries(recruiting).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
                </select></td>
                <td className="batch-record-actions"><div className="flex flex-wrap items-center gap-1.5">
                  {row.settings.hidden
                    ? <button className="history-action" disabled={busy || remotePreview}
                        onClick={() => void act(() => store(row, { ...row.settings, hidden: false }))}>恢复到看板</button>
                    : <button className="history-action" onClick={() => openList(row.key)}>查看名单</button>}
                  <RowMenu>
                    {!row.settings.hidden && <><button className="history-action" disabled={busy || remotePreview} onClick={() => { setDraftError(''); setDraft(row) }}>编辑岗位</button>
                      <button className="history-action" disabled={busy || remotePreview} onClick={() => hideJob(row)}>从看板隐藏</button></>}
                    <button className="history-action text-rose-700" disabled={busy || remotePreview} onClick={() => deleteJob(row)}>删除岗位及简历</button>
                  </RowMenu>
                </div></td>
              </tr>)}</tbody>
            </table>
          </div>}
        </section>
      </div>
    </details>}
    <div ref={candidatePanel} className="scroll-mt-20">
      <HistoryCandidateIndex key={index.key} entries={visibleEntries} jobNames={jobNames} job={job} onJobChange={setJob}
        batches={batches.filter(batch => !settings[historyJobKey(batch.job_name)]?.hidden)} initialBatch={index.batch}
        initialFollow={index.follow} initialBand={index.band} onReview={openCandidate} onRetry={() => void act(refresh)}
        onFollowSaved={(entry, next) => setEntries(current => current?.map(row =>
          row.batch_id === entry.batch_id && row.candidate_id === entry.candidate_id ? { ...row, follow_up_status: next } : row) ?? null)} />
    </div>
    {draft && <WorkbenchDialog title={'编辑岗位 · ' + draft.sourceName} busy={busy} onClose={() => setDraft(null)}
      footer={<><button type="button" className="work-button" disabled={busy} onClick={() => setDraft(null)}>取消</button>
        <button type="submit" form="history-job-settings" className="work-button work-primary" disabled={busy}>保存</button></>}>
      <form id="history-job-settings" className="space-y-3" onSubmit={event => {
        event.preventDefault()
        const name = draft.settings.display_name.trim()
        if (!name || visibleJobs.some(row => row.key !== draft.key && historyJobKey(row.settings.display_name) === historyJobKey(name))) {
          setDraftError('请填写未被使用的岗位名称。')
          return
        }
        setDraftError('')
        void act(async () => {
          try { await store(draft, { ...draft.settings, display_name: name }); setDraft(null) }
          catch (error) { setDraftError('岗位设置保存失败，请重试。'); throw error }
        })
      }}>
        <label className="block text-sm">看板显示名称<input className="work-input mt-1 block w-full" value={draft.settings.display_name} required maxLength={150}
          onChange={e => setDraft({ ...draft, settings: { ...draft.settings, display_name: e.target.value } })} /></label>
        <label className="block text-sm">招聘状态<select className="work-input mt-1 block w-full" value={draft.settings.status}
          onChange={e => setDraft({ ...draft, settings: { ...draft.settings, status: e.target.value as JobBoardSettings['status'] } })}>
          {Object.entries(recruiting).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
        </select></label>
        {draftError && <p role="alert" className="text-sm text-red-700">{draftError}</p>}
      </form>
    </WorkbenchDialog>}
    {review?.candidate.analysis && <CandidateReviewDialog batchId={review.batchId}
      candidateId={review.candidate.candidate_id} name={review.candidate.name || review.candidate.file_name} analysis={review.candidate.analysis}
      onConfirmed={() => void act(refresh)} onClose={() => setReview(null)} />}
  </section>
}
