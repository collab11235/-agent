import { useState } from 'react'
import { isAxiosError } from 'axios'
import { Loader2 } from 'lucide-react'
import { deleteHistoryCandidate, downloadCrossBatchReports, getHistoryBatch, getHistoryReportUrl, retryHistoryCandidate, updateCandidateFollowUp } from '../api/client'
import type { ArchiveFormat, BatchDetail, BatchSummary, FollowUpStatus, HistoryCandidate, OutcomeStatus } from '../types'
import { processingLabel, followUpLabels, HistoryCandidateTable, HistoryScoringRule } from './HistoryCandidateTable'
const bands = { high: '优秀分档', medium: '备选', low: '岗位不匹配', unscored: '未评分' }
type Band = keyof typeof bands
const outcomeBand = (status: OutcomeStatus): Band => ({
  advance: 'high', priority_review: 'high', backup: 'medium', filtered: 'low', other: 'unscored',
} as const)[status]
const keyOf = (row: HistoryCandidate) => `${row.batch_id}/${row.candidate_id}`
const canRetry = (row: HistoryCandidate) => row.stage === 'error' || row.stage === 'skipped'

export const historyJobKey = (name: string) => name.trim().toLowerCase()

export function latestCandidateResults(rows: HistoryCandidate[], includeOlder = false) {
  if (includeOlder) return rows
  const seen = new Set<string>()
  return [...rows].sort((a, b) => Number(b.has_report) - Number(a.has_report)
    || b.created_at.localeCompare(a.created_at)).filter(row => {
    if (!row.resume_fingerprint) return true
    const key = JSON.stringify([historyJobKey(row.job_name), row.resume_fingerprint])
    if (seen.has(key)) return false
    seen.add(key)
    return true
  })
}

export function HistoryCandidateIndex({ entries, jobNames, job, onJobChange, batches, initialBatch, initialFollow, initialBand,
  onFollowSaved, onRetry, onReview }: {
  entries: HistoryCandidate[] | null
  jobNames: { key: string; name: string }[]
  job: string
  onJobChange: (key: string) => void
  batches: BatchSummary[]
  initialBatch: string
  initialFollow: FollowUpStatus | ''
  initialBand: Band | ''
  onFollowSaved: (row: HistoryCandidate, status: FollowUpStatus) => void
  onRetry: () => void
  onReview: (entry: HistoryCandidate) => void
}) {
  const [batchId, setBatchId] = useState(initialBatch)
  const [configuration, setConfiguration] = useState<BatchDetail | null>(null)
  const [rubric, setRubric] = useState('')
  const [band, setBand] = useState<Band | ''>(initialBand)
  const [followUp, setFollowUp] = useState<FollowUpStatus | ''>(initialFollow)
  const [supplemented, setSupplemented] = useState(false)
  const [savingFollowUp, setSavingFollowUp] = useState('')
  const [search, setSearch] = useState('')
  const [includeOlder, setIncludeOlder] = useState(false)
  const [selection, setSelection] = useState<string[]>([])
  const [formats, setFormats] = useState<ArchiveFormat[]>(['html'])
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState('')
  const [retrying, setRetrying] = useState('')
  const [retryNotice, setRetryNotice] = useState('')
  const batchOptions = batches.filter(batch => !job || historyJobKey(batch.job_name) === job)
  const jobRows = (entries || []).filter(row => !job || historyJobKey(row.job_name) === job)
  const scope = batchId ? jobRows.filter(row => row.batch_id === batchId) : jobRows
  const rubricOptions = [...new Set(scope.map(row => row.rubric_version))]
  const versions = scope.filter(row => !rubric || row.rubric_version === rubric)
  const latest = latestCandidateResults(versions, Boolean(batchId) || includeOlder || band === 'unscored')
  const keyword = search.trim().toLowerCase()
  const rows = latest.filter(row => (!band || outcomeBand(row.outcome.status) === band) &&
    (!followUp || row.follow_up_status === followUp) && (!supplemented || Boolean(row.outcome.confirmed_at)) &&
    `${row.name || ''} ${row.file_name} ${row.batch_title}`.toLowerCase().includes(keyword))
    .sort((a, b) => (b.outcome.current_score ?? -1) - (a.outcome.current_score ?? -1))
  const fileCount = (row: HistoryCandidate) =>
    formats.filter(format => {
      if (format === 'original_docx') return row.has_original_docx
      if (format === 'pdf') return row.has_original_pdf
      return row.has_report
    }).length
  const exportable = rows.filter(row => fileCount(row) > 0)
  const selected = exportable.filter(row => selection.includes(keyOf(row)))
  const allSelected = exportable.length > 0 && exportable.length === selected.length
  const selectedFiles = selected.reduce((count, row) => count + fileCount(row), 0)

  function showBand(next: Band | '') {
    setBand(next)
    setSelection([])
  }

  function selectBatch(id: string) {
    const source = batches.find(batch => batch.id === id)
    if (source) onJobChange(historyJobKey(source.job_name))
    setBatchId(id)
    setConfiguration(null)
    setRubric('')
    setSelection([])
  }

  async function showConfiguration() {
    if (configuration) { setConfiguration(null); return }
    setBusy(true)
    setMessage('')
    try { setConfiguration(await getHistoryBatch(batchId)) }
    catch { setMessage('评分配置暂不可用，请重试。') }
    finally { setBusy(false) }
  }

  async function download() {
    setBusy(true)
    setMessage('')
    try { await downloadCrossBatchReports(selected.map(({ batch_id, candidate_id }) => ({ batch_id, candidate_id })), formats) }
    catch { setMessage('打包下载失败，请重试。') }
    finally { setBusy(false) }
  }

  async function saveFollowUp(row: HistoryCandidate, next: FollowUpStatus) {
    setSavingFollowUp(keyOf(row))
    setMessage('')
    try {
      await updateCandidateFollowUp(row.batch_id, row.candidate_id, next)
      onFollowSaved(row, next)
    } catch {
      setMessage('跟进状态保存失败，请重试。')
    } finally {
      setSavingFollowUp('')
    }
  }

  async function removeCandidate(row: HistoryCandidate) {
    if (!window.confirm(`彻底删除「${row.name || row.file_name}」的分析记录及原件？此操作无法恢复。`)) return
    setBusy(true)
    try {
      await deleteHistoryCandidate(row.batch_id, row.candidate_id)
      onRetry()
    } catch {
      setMessage('删除候选人失败，请重试。')
    } finally {
      setBusy(false)
    }
  }

  async function retry(row: HistoryCandidate, file?: File) {
    if (retrying) return
    setRetrying(keyOf(row))
    setMessage('')
    setRetryNotice('')
    try {
      await retryHistoryCandidate(row.batch_id, row.candidate_id, row.screening_outcome === 'duplicate', file)
      setRetryNotice('简历已加入分析队列，可在页头「分析任务」查看进度。')
    } catch (error) {
      const detail = isAxiosError(error) ? error.response?.data?.detail : null
      setMessage(typeof detail === 'string' ? detail : '重新分析提交失败，请重试。')
    } finally {
      setRetrying('')
    }
  }

  function retryActions(row: HistoryCandidate) {
    if (!canRetry(row)) return
    const duplicate = row.screening_outcome === 'duplicate'
    const legacyOriginal = duplicate && !row.resume_fingerprint
      ? /^与「(.+)」重复，已跳过$/.exec(row.outcome.reason)?.[1] : undefined
    const reports = (entries ?? []).filter(item => item.has_report && item.candidate_id !== row.candidate_id
      && historyJobKey(item.job_name) === historyJobKey(row.job_name)
      && item.jd_version === row.jd_version && item.rubric_version === row.rubric_version
      && (row.resume_fingerprint ? row.resume_fingerprint === item.resume_fingerprint
        : legacyOriginal && item.batch_id === row.batch_id && item.file_name === legacyOriginal))
    const existing = row.resume_fingerprint ? reports[0] : reports.length === 1 ? reports[0] : undefined
    const readOnly = Boolean(import.meta.env.VITE_HOPEWISE_REMOTE_PREVIEW)
    const label = row.screening_outcome === 'prescreen_skip' ? '继续分析' : duplicate ? '强制重新分析' : '重新分析'
    return <div className="flex flex-wrap items-center gap-1.5">
      {existing && <a className="history-action" href={getHistoryReportUrl(existing.batch_id, existing.candidate_id, 'html')}
        target="_blank" rel="noreferrer">查看已有结果</a>}
      {!readOnly && row.has_retry_configuration && (row.has_retry_original
        ? <button type="button" className="history-action" disabled={Boolean(retrying)}
            onClick={() => void retry(row)}>{retrying === keyOf(row) ? '正在提交…' : label}</button>
        : <label className={'history-action cursor-pointer' + (retrying ? ' opacity-60' : '')}>
            {retrying === keyOf(row) ? '正在提交…' : '补传并' + label}
            <input type="file" className="sr-only" accept=".pdf,.docx" aria-label={'补传 ' + row.file_name}
              disabled={Boolean(retrying)} onChange={event => {
                const file = event.target.files?.[0]
                event.target.value = ''
                if (file) void retry(row, file)
              }} />
          </label>)}
      {!readOnly && !row.has_retry_configuration && <span className="text-xs text-slate-500">原评分配置缺失，请从分析工作台重新提交</span>}
    </div>
  }

  return <section className="work-card space-y-3">
    <div><h2 className="work-heading">候选人名单</h2><p className="work-muted">评分沿用每份报告生成时的分数线。</p></div>
    {message && <p role="alert" className="work-alert work-alert-warning">{message} <button className="font-semibold underline underline-offset-2" onClick={() => onRetry()}>刷新</button></p>}
    {retryNotice && <p role="status" className="work-alert work-alert-success">{retryNotice}</p>}
    {!entries && !message && <p role="status" className="work-muted flex items-center gap-1.5"><Loader2 aria-hidden="true" className="size-4 animate-spin text-brand-500" />正在加载候选人…</p>}
    <div className="grid grid-cols-2 gap-2 lg:grid-cols-4">
      <label className="grid min-w-0 gap-1 text-xs font-semibold text-slate-600">岗位<select aria-label="选择岗位" className="work-input" value={job} onChange={e => { onJobChange(e.target.value); selectBatch(''); showBand(''); setFollowUp(''); setSupplemented(false) }}>
        <option value="">全部岗位</option>{jobNames.map(option => <option key={option.key} value={option.key}>{option.name}</option>)}
      </select></label>
      <label className="grid min-w-0 gap-1 text-xs font-semibold text-slate-600">批次<select aria-label="选择批次" className="work-input" value={batchId} disabled={busy} onChange={e => selectBatch(e.target.value)}>
        <option value="">全部批次</option>{batchOptions.map(batch => <option key={batch.id} value={batch.id}>{batch.title} · {new Date(batch.created_at).toLocaleString('zh-CN', { dateStyle: 'short', timeStyle: 'short' })}</option>)}
      </select></label>
      <label className="grid min-w-0 gap-1 text-xs font-semibold text-slate-600">匹配分档<select aria-label="匹配分档" className="work-input" value={band} onChange={e => showBand(e.target.value as Band | '')}>
        <option value="">全部分档</option>{Object.entries(bands).map(([key,label]) => <option key={key} value={key}>{label}</option>)}
      </select></label>
      <label className="grid min-w-0 gap-1 text-xs font-semibold text-slate-600">搜索候选人<input aria-label="搜索候选人" className="work-input" type="search" value={search} onChange={e => setSearch(e.target.value)} placeholder="姓名或文件名" /></label>
    </div>
    <details className="text-sm text-slate-600"><summary className="cursor-pointer">高级筛选</summary><div className="mt-2 grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
      <select aria-label="跟进状态" className="work-input" value={followUp} onChange={e => {
        setFollowUp(e.target.value as typeof followUp)
        setSelection([])
      }}>
        <option value="">全部跟进状态</option>
        {Object.entries(followUpLabels).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
      </select>
      <select aria-label="评分版本" className="work-input" value={rubric} onChange={e => { setRubric(e.target.value); setSelection([]) }}>
        <option value="">全部评分版本</option>{rubricOptions.map(version => <option key={version} value={version}>{version.slice(0, 8)}</option>)}
      </select>
      <label className="flex items-center gap-2"><input type="checkbox" checked={supplemented}
        onChange={e => { setSupplemented(e.target.checked); setSelection([]) }} />已补充</label>
      {!batchId && <div className="flex flex-wrap items-center gap-3 sm:col-span-2 lg:col-span-3">
      <label className="flex items-center gap-2"><input type="checkbox" checked={includeOlder} onChange={e => setIncludeOlder(e.target.checked)} />显示历次结果</label>
      <span className="work-muted">有文件指纹的重复分析默认保留最新结果。</span>
      </div>}
    </div></details>
    {batchId && <div className="space-y-2">
      <button type="button" className="history-action" disabled={busy} aria-expanded={configuration?.id === batchId}
        onClick={() => void showConfiguration()}>当时使用的配置</button>
      {configuration?.id === batchId && <div className="space-y-2 rounded-xl border border-slate-200 bg-slate-50 p-3">
        <HistoryScoringRule version={configuration} />
        {configuration.note && <p className="work-muted">备注　{configuration.note}</p>}
        <p className="work-muted whitespace-pre-wrap">{configuration.configuration.job_description}</p>
        {configuration.configuration.interview_focus && <p className="work-muted">岗位面试重点　{configuration.configuration.interview_focus}</p>}
        {configuration.configuration.round_focus && <p className="work-muted">本轮重点　{configuration.configuration.round_focus}</p>}
        <ul className="text-sm">{configuration.configuration.scoring_schema?.dimensions.map(row => <li key={row.name}>{row.label} · {row.max_points} 分</li>)}</ul>
      </div>}
    </div>}
    {rows.some(row => row.has_report || row.has_original_pdf || row.has_original_docx) && <div className="flex flex-wrap items-center gap-4 text-sm">
      <label className="flex items-center gap-2"><input type="checkbox" checked={allSelected} disabled={busy || !exportable.length}
        onChange={e => setSelection(e.target.checked ? exportable.map(keyOf) : [])} />全选可下载的候选人</label>
      {([['HTML','html'],['Word 分析报告','docx'],['原始简历 PDF','pdf'],['原始 Word 简历','original_docx']] as const).map(([label,format]) => <label key={format} className="flex items-center gap-1">
        <input type="checkbox" checked={formats.includes(format)} onChange={e => setFormats(e.target.checked
          ? [...formats, format] : formats.filter(item => item !== format))} />{label}
      </label>)}
      <button className="work-button work-primary" disabled={busy || !selected.length || !formats.length} onClick={() => void download()}>
        {busy ? '正在打包…' : `下载 ZIP（${selectedFiles} 份）`}
      </button>
    </div>}
    {!rows.length && entries && <p className="work-muted">没有符合筛选条件的候选人。</p>}
    {!!rows.length && <><p role="status" className="work-muted">共 {rows.length} 份结果</p>
      <HistoryCandidateTable onRestored={onRetry} label="候选人名单" selection={selection} disabled={busy}
        onSelect={(key, checked) => setSelection(current => checked ? [...current, key] : current.filter(item => item !== key))}
        rows={rows.map(row => ({ key: keyOf(row), batchId: row.batch_id, candidateId: row.candidate_id,
          name: row.name, fileName: row.file_name, outcome: row.outcome, batch: { ...row, job_label: jobNames.find(option => option.key === historyJobKey(row.job_name))?.name ?? row.job_name }, hasReport: row.has_report, fingerprint: row.resume_fingerprint, hasOriginalPdf: row.has_original_pdf, hasOriginalDocx: row.has_original_docx,
          fallbackStatus: processingLabel(row.stage, row.screening_outcome),
          canSelect: fileCount(row) > 0,
          followUp: row.follow_up_status, followUpBusy: Boolean(savingFollowUp),
          retryAction: retryActions(row),
          onFollowUp: next => void saveFollowUp(row, next),
          onReview: () => onReview(row), onDelete: import.meta.env.VITE_HOPEWISE_REMOTE_PREVIEW ? undefined : () => void removeCandidate(row) }))} />
    </>}
  </section>
}
