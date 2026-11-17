import { useEffect, useState } from 'react'
import { downloadCrossBatchReports, listHistoryCandidates } from '../api/client'
import type { ReactNode } from 'react'
import type { BatchSummary, HistoryCandidate, OutcomeStatus, ReportFormat } from '../types'
import { HistoryCandidateTable, outcomeLabels } from './HistoryCandidateTable'
const bands = { high: '优秀分档', medium: '备选', low: '岗位不匹配', unscored: '分析失败或跳过' }
type Band = keyof typeof bands
const outcomeBand = (status: OutcomeStatus): Band => ({
  advance: 'high', priority_review: 'high', backup: 'medium', filtered: 'low', other: 'unscored',
} as const)[status]
const keyOf = (row: HistoryCandidate) => `${row.batch_id}/${row.candidate_id}`

export interface CandidateFilters {
  job?: string
  jd?: string
  band?: Band | ''
  status?: OutcomeStatus
}

export function HistoryCandidateIndex({ initial, revision, batches, batchId, onBatchChange, configuration, onReview }: {
  initial: CandidateFilters; revision: number; batches: BatchSummary[]; batchId: string; onBatchChange: (id: string) => void;
  configuration?: ReactNode; onReview: (entry: HistoryCandidate) => void
}) {
  const [entries, setEntries] = useState<HistoryCandidate[] | null>(null)
  const [job, setJob] = useState(initial.job ?? '')
  const [jd, setJd] = useState(initial.jd ?? '')
  const [rubric, setRubric] = useState('')
  const [band, setBand] = useState<Band | ''>(initial.band ?? 'high')
  const [status, setStatus] = useState<OutcomeStatus | ''>(initial.status ?? '')
  const [search, setSearch] = useState('')
  const [includeOlder, setIncludeOlder] = useState(false)
  const [selection, setSelection] = useState<string[]>([])
  const [formats, setFormats] = useState<ReportFormat[]>(['html'])
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState('')
  const [reload, setReload] = useState(0)

  useEffect(() => {
    let active = true
    void listHistoryCandidates().then(rows => {
      if (active) { setEntries(rows); setMessage('') }
    }).catch(() => { if (active) setMessage('无法加载候选人名单。') })
    return () => { active = false }
  }, [revision, reload])

  const jobNames = [...new Set((entries || []).map(row => row.job_name))].sort()
  const batchOptions = batches.filter(batch => !job || batch.job_name === job)
  const activeBatch = batches.find(batch => batch.id === batchId)
  const jobRows = (entries || []).filter(row => !job || row.job_name === job)
  const scope = batchId ? jobRows.filter(row => row.batch_id === batchId) : jobRows
  const jdOptions = [...new Map(scope.map(row => [row.jd_version, row])).values()]
  const comparison = jd ? scope.filter(row => row.jd_version === jd) : scope
  const rubricOptions = [...new Set(comparison.map(row => row.rubric_version))]
  const versions = comparison.filter(row => !rubric || row.rubric_version === rubric)
  const seen = new Set<string>()
  const latest = [...versions].sort((a, b) => Number(b.has_report) - Number(a.has_report)
    || b.created_at.localeCompare(a.created_at)).filter(row => {
    if (batchId || !row.resume_fingerprint || includeOlder) return true
    const key = JSON.stringify([row.job_name, row.jd_version, row.resume_fingerprint])
    if (seen.has(key)) return false
    seen.add(key)
    return true
  })
  const keyword = search.trim().toLowerCase()
  const rows = latest.filter(row => (!band || outcomeBand(row.outcome.status) === band) &&
    (!status || row.outcome.status === status) &&
    `${row.name || ''} ${row.file_name} ${row.batch_title}`.toLowerCase().includes(keyword))
    .sort((a, b) => (b.outcome.current_score ?? -1) - (a.outcome.current_score ?? -1))
  const exportable = rows.filter(row => row.has_report)
  const selected = exportable.filter(row => selection.includes(keyOf(row)))
  const allSelected = exportable.length > 0 && exportable.length === selected.length

  function showBand(next: Band | '', nextStatus: OutcomeStatus | '' = '') {
    setBand(next)
    setStatus(nextStatus)
    setSelection([])
  }

  function selectBatch(id: string) {
    const selectedBatch = batches.find(batch => batch.id === id)
    if (selectedBatch) setJob(selectedBatch.job_name)
    setJd('')
    setRubric('')
    setSelection([])
    onBatchChange(id)
  }

  async function download() {
    setBusy(true)
    setMessage('')
    try { await downloadCrossBatchReports(selected.map(({ batch_id, candidate_id }) => ({ batch_id, candidate_id })), formats) }
    catch { setMessage('打包下载失败，请重试。') }
    finally { setBusy(false) }
  }

  return <section className="work-card space-y-3">
    <div><h2 className="work-heading">候选人名单</h2><p className="work-muted">默认显示优秀分档，每条结果沿用本批次的分数线。</p></div>
    {message && <p role="alert" className="text-amber-900">{message} <button className="underline" onClick={() => setReload(n => n + 1)}>刷新</button></p>}
    {!entries && !message && <p role="status" className="work-muted">正在加载候选人…</p>}
    <div className="grid grid-cols-2 gap-2 lg:grid-cols-4">
      <label className="grid min-w-0 gap-1 text-xs font-semibold text-slate-600">岗位<select aria-label="选择岗位" className="work-input" value={job} onChange={e => { setJob(e.target.value); selectBatch('') }}>
        <option value="">全部岗位</option>{jobNames.map(name => <option key={name}>{name}</option>)}
      </select></label>
      <label className="grid min-w-0 gap-1 text-xs font-semibold text-slate-600">批次<select aria-label="选择批次" className="work-input" value={batchId} onChange={e => selectBatch(e.target.value)}>
        <option value="">全部批次</option>{batchOptions.map(batch => <option key={batch.id} value={batch.id}>{batch.title} · {new Date(batch.created_at).toLocaleString('zh-CN', { dateStyle: 'short', timeStyle: 'short' })}</option>)}
      </select></label>
      <label className="grid min-w-0 gap-1 text-xs font-semibold text-slate-600">匹配分档<select aria-label="匹配分档" className="work-input" value={band} onChange={e => showBand(e.target.value as Band | '')}>
        <option value="">全部分档</option>{Object.entries(bands).map(([key,label]) => <option key={key} value={key}>{label}</option>)}
      </select></label>
      <label className="grid min-w-0 gap-1 text-xs font-semibold text-slate-600">搜索候选人<input aria-label="搜索候选人" className="work-input" type="search" value={search} onChange={e => setSearch(e.target.value)} placeholder="姓名或文件名" /></label>
    </div>
    <details className="text-sm text-slate-600"><summary className="cursor-pointer">高级筛选</summary><div className="mt-2 grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
      <select aria-label="选择 JD 版本" className="work-input" value={jd} onChange={e => { setJd(e.target.value); setRubric(''); setSelection([]) }}>
        <option value="">全部 JD 版本</option>{jdOptions.map(row => <option key={row.jd_version} value={row.jd_version}>
          {row.jd_known ? `JD ${row.jd_version.slice(0, 8)}` : `未保存 JD · ${row.batch_title}`}
        </option>)}
      </select>
      <select aria-label="评分版本" className="work-input" value={rubric} onChange={e => { setRubric(e.target.value); setSelection([]) }}>
        <option value="">全部评分版本</option>{rubricOptions.map(version => <option key={version} value={version}>{version.slice(0, 8)}</option>)}
      </select>
      <select aria-label="处理状态" className="work-input" value={status} onChange={e => {
        const next = e.target.value as OutcomeStatus | ''
        showBand(next ? outcomeBand(next) : band, next)
      }}>
        <option value="">全部处理状态</option>{Object.entries(outcomeLabels).map(([key,label]) => <option key={key} value={key}>{label}</option>)}
      </select>
      {!batchId && <div className="flex flex-wrap items-center gap-3 sm:col-span-2 lg:col-span-3">
      <label className="flex items-center gap-2"><input type="checkbox" checked={includeOlder} onChange={e => setIncludeOlder(e.target.checked)} />显示历次结果</label>
      <span className="work-muted">有文件指纹的重复分析默认保留最新结果。</span>
      </div>}
    </div></details>
    {activeBatch && <div className="flex flex-wrap items-center gap-3">
      <span className="inline-flex items-center gap-2 rounded-lg bg-blue-50 px-2.5 py-1 text-xs font-medium text-blue-800">
        {activeBatch.title}<button type="button" aria-label="清除批次筛选" className="rounded px-1 text-base leading-5 hover:bg-blue-100" onClick={() => selectBatch('')}>×</button>
      </span>{configuration}
    </div>}
    {exportable.length > 0 && <div className="flex flex-wrap items-center gap-4 text-sm">
      <label className="flex items-center gap-2"><input type="checkbox" checked={allSelected}
        onChange={e => setSelection(e.target.checked ? exportable.map(keyOf) : [])} />全选符合筛选且有报告的候选人</label>
      {([['HTML','html'],['Word','docx']] as const).map(([label,format]) => <label key={format} className="flex items-center gap-1">
        <input type="checkbox" checked={formats.includes(format)} onChange={e => setFormats(e.target.checked
          ? [...formats, format] : formats.filter(item => item !== format))} />{label}
      </label>)}
      <button className="work-button work-primary" disabled={busy || !selected.length || !formats.length} onClick={() => void download()}>
        {busy ? '正在打包…' : `下载 ZIP（${selected.length} 份）`}
      </button>
    </div>}
    {!rows.length && entries && <p className="work-muted">没有符合筛选条件的候选人。</p>}
    {!!rows.length && <><p role="status" className="work-muted">共 {rows.length} 份结果</p>
      <HistoryCandidateTable label="候选人名单" selection={selection} disabled={busy}
        onSelect={(key, checked) => setSelection(current => checked ? [...current, key] : current.filter(item => item !== key))}
        rows={rows.map(row => ({ key: keyOf(row), batchId: row.batch_id, candidateId: row.candidate_id,
          name: row.name, fileName: row.file_name, outcome: row.outcome, batch: row, hasReport: row.has_report, hasOriginalPdf: row.has_original_pdf,
          onReview: () => onReview(row) }))} />
    </>}
  </section>
}
