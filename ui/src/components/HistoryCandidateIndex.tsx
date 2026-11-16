import { useEffect, useState } from 'react'
import { downloadCrossBatchReports, getHistoryReportUrl, listHistoryCandidates } from '../api/client'
import type { CandidateOutcome, HistoryCandidate, OutcomeStatus, ReportFormat } from '../types'

export const outcomeLabels: Record<OutcomeStatus, string> = {
  advance: '可推进', priority_review: '优先复核', information_needed: '资料待补',
  filtered: '初筛未过', other: '失败或跳过',
}
const bands = { high: '高度匹配（80–100）', medium: '中度匹配（60–79）', low: '低度匹配（0–59）' }
type Band = keyof typeof bands
const bandOf = (score: number | null) => score === null ? '' : score >= 80 ? 'high' : score >= 60 ? 'medium' : 'low'
const keyOf = (row: HistoryCandidate) => `${row.batch_id}/${row.candidate_id}`
export const historyDate = (value: string) => new Date(value).toLocaleString('zh-CN', { dateStyle: 'medium', timeStyle: 'short' })

export function HistoryScore({ outcome }: { outcome: CandidateOutcome }) {
  const band = bandOf(outcome.current_score)
  return <div className="space-y-0.5">
    <strong className="tabular-nums">{outcome.current_score ?? '—'}</strong>
    {band && outcome.status === 'advance' && <p className="work-muted">{bands[band].split('（')[0]}</p>}
    {outcome.confirmed_at && <p className="work-muted" title={historyDate(outcome.confirmed_at)}>
      {outcome.initial_score ?? '—'} → {outcome.current_score ?? '—'} · 已确认
    </p>}
  </div>
}

export interface CandidateFilters {
  job?: string
  jd?: string
  band?: Band
  status?: OutcomeStatus
}

export function HistoryCandidateIndex({ initial, revision, onReview }: {
  initial: CandidateFilters; revision: number; onReview: (entry: HistoryCandidate) => void
}) {
  const [entries, setEntries] = useState<HistoryCandidate[] | null>(null)
  const [job, setJob] = useState(initial.job ?? '')
  const [jd, setJd] = useState(initial.jd ?? '')
  const [rubric, setRubric] = useState('')
  const [band, setBand] = useState<Band | ''>(initial.band ?? '')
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
  const jobRows = (entries || []).filter(row => row.job_name === job)
  const jdOptions = [...new Map(jobRows.map(row => [row.jd_version, row])).values()]
  const comparison = jd ? jobRows.filter(row => row.jd_version === jd) : jdOptions.length === 1 ? jobRows : []
  const rubricOptions = [...new Set(comparison.map(row => row.rubric_version))]
  const versions = comparison.filter(row => !rubric || row.rubric_version === rubric)
  const seen = new Set<string>()
  const latest = [...versions].sort((a, b) => Number(b.has_report) - Number(a.has_report)
    || b.created_at.localeCompare(a.created_at)).filter(row => {
    if (!row.resume_fingerprint || includeOlder) return true
    if (seen.has(row.resume_fingerprint)) return false
    seen.add(row.resume_fingerprint)
    return true
  })
  const rows = latest.filter(row => (!band || bandOf(row.outcome.current_score) === band) &&
    (!status || row.outcome.status === status) &&
    `${row.name || ''} ${row.file_name} ${row.batch_title}`.toLowerCase().includes(search.trim().toLowerCase()))
    .sort((a, b) => (b.outcome.current_score ?? -1) - (a.outcome.current_score ?? -1))
  const exportable = rows.filter(row => row.has_report)
  const selected = exportable.filter(row => selection.includes(keyOf(row)))
  const allSelected = exportable.length > 0 && exportable.length === selected.length

  async function download() {
    setBusy(true)
    setMessage('')
    try { await downloadCrossBatchReports(selected.map(({ batch_id, candidate_id }) => ({ batch_id, candidate_id })), formats) }
    catch { setMessage('打包下载失败，请重试。') }
    finally { setBusy(false) }
  }

  return <section className="work-card space-y-3">
    <div><h2 className="work-heading">按岗位看候选人</h2><p className="work-muted">同一份 JD 跨批次汇总，按当前分从高到低。</p></div>
    {message && <p role="alert" className="text-amber-900">{message} <button className="underline" onClick={() => setReload(n => n + 1)}>刷新</button></p>}
    {!entries && !message && <p role="status" className="work-muted">正在加载候选人…</p>}
    <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
      <select aria-label="选择岗位" className="work-input" value={job} onChange={e => { setJob(e.target.value); setJd(''); setRubric(''); setSelection([]) }}>
        <option value="">选择岗位</option>{jobNames.map(name => <option key={name}>{name}</option>)}
      </select>
      <select aria-label="选择 JD 版本" className="work-input" value={jd || (jdOptions.length === 1 ? jdOptions[0].jd_version : '')}
        onChange={e => { setJd(e.target.value); setRubric(''); setSelection([]) }} disabled={!job}>
        <option value="">选择 JD 版本</option>{jdOptions.map(row => <option key={row.jd_version} value={row.jd_version}>
          {row.jd_known ? `JD ${row.jd_version.slice(0, 8)}` : `未保存 JD · ${row.batch_title}`}
        </option>)}
      </select>
      <select aria-label="评分版本" className="work-input" value={rubric} onChange={e => setRubric(e.target.value)}>
        <option value="">全部评分版本</option>{rubricOptions.map(version => <option key={version} value={version}>{version.slice(0, 8)}</option>)}
      </select>
      <select aria-label="匹配分档" className="work-input" value={band} onChange={e => setBand(e.target.value as Band | '')}>
        <option value="">全部分档</option>{Object.entries(bands).map(([key,label]) => <option key={key} value={key}>{label}</option>)}
      </select>
      <select aria-label="处理状态" className="work-input" value={status} onChange={e => setStatus(e.target.value as OutcomeStatus | '')}>
        <option value="">全部处理状态</option>{Object.entries(outcomeLabels).map(([key,label]) => <option key={key} value={key}>{label}</option>)}
      </select>
      <input aria-label="搜索候选人" className="work-input" type="search" value={search} onChange={e => setSearch(e.target.value)} placeholder="搜索姓名、文件或批次" />
    </div>
    {rubricOptions.length > 1 && !rubric && <p className="work-muted">当前包含多个评分版本，可以锁定一个版本再比较分数。</p>}
    <div className="flex flex-wrap items-center gap-4 text-sm">
      <label className="flex items-center gap-2"><input type="checkbox" checked={includeOlder} onChange={e => setIncludeOlder(e.target.checked)} />显示历次结果</label>
      <span className="work-muted">有文件指纹的重复分析默认保留最新结果。</span>
    </div>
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
    {!rows.length && entries && <p className="work-muted">{comparison.length ? '没有符合筛选条件的候选人。' : '请选择要比较的岗位和 JD 版本。'}</p>}
    {!!rows.length && <><p role="status" className="work-muted">共 {rows.length} 份结果</p>
      <div className="overflow-x-auto"><table className="work-table">
        <thead><tr><th>选择</th><th>候选人</th><th>当前分</th><th>处理状态</th><th>批次 / 评分版本</th><th>报告</th></tr></thead>
        <tbody>{rows.map(row => {
          const key = keyOf(row)
          return <tr key={key}>
            <td>{row.has_report && <input aria-label={`选择 ${row.name || row.file_name}`} type="checkbox" checked={selection.includes(key)}
              onChange={e => setSelection(e.target.checked ? [...selection, key] : selection.filter(item => item !== key))} />}</td>
            <td><strong>{row.name || row.file_name}</strong>{row.name && <p className="work-muted">{row.file_name}</p>}</td>
            <td><HistoryScore outcome={row.outcome} /></td>
            <td><strong>{outcomeLabels[row.outcome.status]}</strong><p className="work-muted">{row.outcome.reason}</p></td>
            <td>{row.batch_title}<p className="work-muted">{historyDate(row.created_at)} · {row.rubric_version.slice(0, 8)}</p></td>
            <td>{row.has_report && <div className="flex flex-wrap gap-2">
              <a className="work-button" href={getHistoryReportUrl(row.batch_id,row.candidate_id,'html')} target="_blank" rel="noreferrer">HTML</a>
              <a className="work-button" href={getHistoryReportUrl(row.batch_id,row.candidate_id,'docx')}>Word</a>
              {!import.meta.env.VITE_HOPEWISE_REMOTE_PREVIEW && <button className="work-button" onClick={() => onReview(row)}>信息补充</button>}
            </div>}</td>
          </tr>
        })}</tbody>
      </table></div>
    </>}
  </section>
}
