import { ChevronDown, FileText } from 'lucide-react'
import type { ReactNode } from 'react'
import { getHistoryOriginalDocxUrl, getHistoryOriginalPdfUrl, getHistoryReportUrl } from '../api/client'
import type { CandidateOutcome, FollowUpStatus, OutcomeStatus, ScoreLines } from '../types'

export const followUpLabels: Record<FollowUpStatus, string> = {
  awaiting_interview: '待面试', interviewed: '已面试', reviewed: '已审核',
}

export const outcomeLabels: Record<OutcomeStatus, string> = {
  advance: '优秀', priority_review: '优先复核', backup: '备选',
  filtered: '岗位不匹配', other: '分析失败或跳过',
}

const badgeColors: Record<OutcomeStatus, string> = {
  advance: 'bg-emerald-50 text-emerald-800 ring-emerald-200',
  priority_review: 'bg-amber-50 text-amber-900 ring-amber-200',
  backup: 'bg-blue-50 text-blue-800 ring-blue-200',
  filtered: 'bg-rose-50 text-rose-800 ring-rose-200',
  other: 'bg-slate-100 text-slate-700 ring-slate-200',
}

export const historyDate = (value: string) => new Date(value).toLocaleString('zh-CN', { dateStyle: 'medium', timeStyle: 'short' })

type ScoringVersion = { rubric_version: string; score_lines: ScoreLines }
type BatchDisplay = ScoringVersion & { job_label: string; created_at: string }

interface CandidateRow {
  key: string
  batchId: string
  candidateId: string
  name: string | null | undefined
  fileName: string
  outcome?: CandidateOutcome | null
  score?: number | null
  fallbackStatus?: string
  batch?: BatchDisplay
  hasReport: boolean
  hasOriginalPdf?: boolean
  hasOriginalDocx?: boolean
  canSelect: boolean
  followUp: FollowUpStatus
  followUpBusy: boolean
  onFollowUp: (status: FollowUpStatus) => void
  onReview: () => void
  onDelete?: () => void
  retryAction?: ReactNode
}

export function HistoryScoringRule({ version }: { version: ScoringVersion }) {
  return <span className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs leading-relaxed text-slate-600">
    <span>优秀 <strong className="font-semibold text-emerald-800">&gt; {version.score_lines.excellent_above}</strong></span>
    <span>岗位不匹配 <strong className="font-semibold text-rose-800">&lt; {version.score_lines.mismatch_below}</strong></span>
    <span>评分版本 <span className="font-mono text-slate-800">{version.rubric_version.slice(0, 8)}</span></span>
  </span>
}

export function HistoryCandidateTable({ rows, label, selection, onSelect, disabled = false }: {
  rows: CandidateRow[]; label: string; selection: string[]; onSelect: (key: string, checked: boolean) => void; disabled?: boolean
}) {
  const hasBatch = rows.some(row => row.batch)
  const hasActions = rows.some(row => row.hasReport || row.hasOriginalPdf || row.retryAction || /\.pdf$/i.test(row.fileName))
  const first = rows[0]?.batch
  const sharedVersion = first && rows.every(row => row.batch?.rubric_version === first.rubric_version &&
    row.batch.score_lines.excellent_above === first.score_lines.excellent_above &&
    row.batch.score_lines.mismatch_below === first.score_lines.mismatch_below)

  return <div className="min-w-0 space-y-3">
    {sharedVersion && <div className="flex flex-wrap items-center gap-x-4 gap-y-1 rounded-xl bg-slate-50 px-4 py-3">
      <strong className="text-xs text-slate-700">当前名单评分规则</strong><HistoryScoringRule version={first} />
    </div>}
    <div className="history-results">
      <table role="table" aria-label={label} className="history-table">
        <thead role="rowgroup"><tr role="row">
          <th role="columnheader" scope="col" className="history-pick"><span className="sr-only">选择候选人</span></th>
          <th role="columnheader" scope="col" className="history-person">候选人</th>
          <th role="columnheader" scope="col" className="history-score">当前分</th>
          <th role="columnheader" scope="col" className="history-status">处理状态</th>
          {hasBatch && <th role="columnheader" scope="col" className="history-batch">岗位</th>}
          {hasActions && <th role="columnheader" scope="col" className="history-actions">操作</th>}
        </tr></thead>
        <tbody role="rowgroup">{rows.map(row => {
          const name = row.name || row.fileName
          const score = row.outcome?.current_score ?? row.score
          const status = row.outcome?.status
          const reason = row.outcome?.reason.trim() || ''
          const excerpt = reason.replace(/^需补充关键要求的证据[：:]\s*/, '待核：')
          const short = excerpt.length > 54 ? `${excerpt.slice(0, 53)}…` : excerpt
          return <tr role="row" key={row.key}>
            <td role="cell" className="history-pick">{row.canSelect && <input type="checkbox" aria-label={`选择 ${name} 的文件`}
              className="size-4 accent-emerald-700" disabled={disabled} checked={selection.includes(row.key)}
              onChange={event => onSelect(row.key, event.target.checked)} />}</td>
            <td role="cell" className="history-person"><strong className="block break-words font-semibold text-slate-950">{name}</strong>
              {row.name && row.fileName !== name && <p className="mt-1 break-all text-xs text-slate-500">{row.fileName}</p>}
              <div className="mt-2 flex flex-wrap items-center gap-1">
                {row.outcome?.confirmed_at && <span className="rounded-md bg-emerald-50 px-1.5 py-0.5 text-xs font-medium text-emerald-800">已补充</span>}
                <select aria-label={name + '跟进状态'}
                  className="max-w-full rounded-md border border-slate-200 bg-slate-50 px-1.5 py-0.5 text-xs text-slate-700 disabled:opacity-60"
                  value={row.followUp || 'awaiting_interview'} disabled={row.followUpBusy || Boolean(import.meta.env.VITE_HOPEWISE_REMOTE_PREVIEW)}
                  onChange={event => row.onFollowUp(event.target.value as FollowUpStatus)}>
                  {Object.entries(followUpLabels).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
                </select>
              </div></td>
            <td role="cell" className="history-score">
              <span className="block whitespace-nowrap text-[1.65rem] font-semibold leading-none tabular-nums text-slate-950">{score ?? '—'}
                <span className="ml-1 text-[0.7rem] font-normal text-slate-500">{score != null ? '/ 100' : ''}</span></span>
              {row.outcome?.confirmed_at && <p title={historyDate(row.outcome.confirmed_at)} className="mt-1.5 whitespace-nowrap text-[0.7rem] leading-snug text-slate-600">
                初评 {row.outcome.initial_score ?? '—'} → {score ?? '—'}{score != null && score === row.outcome.initial_score ? ' · 持平' : ''}</p>}
            </td>
            <td role="cell" className="history-status">
              <span className={`inline-flex rounded-full px-2.5 py-0.5 text-xs font-semibold ring-1 ring-inset ${badgeColors[status ?? 'other']}`}>
                {status ? outcomeLabels[status] : row.fallbackStatus || '未评分'}
              </span>
              {reason && (reason !== short ? <details className="group mt-2 text-xs leading-relaxed text-slate-600">
                <summary className="flex cursor-pointer list-none items-start gap-1.5"><span className="break-words group-open:hidden">{short}</span>
                  <span className="hidden group-open:inline">收起依据</span><ChevronDown aria-hidden="true" className="mt-0.5 size-3.5 shrink-0 group-open:rotate-180" /></summary>
                <p className="mt-1 break-words">{reason}</p>
              </details> : <p className="mt-2 break-words text-xs leading-relaxed text-slate-600">{reason}</p>)}
            </td>
            {hasBatch && <td role="cell" className="history-batch">{row.batch && <>
              <strong className="block break-words text-xs font-semibold text-slate-800">{row.batch.job_label}</strong>
              <time dateTime={row.batch.created_at} className="mt-1 block text-xs text-slate-500">{historyDate(row.batch.created_at)}</time>
              {!sharedVersion && <details className="mt-1.5 text-xs text-slate-600"><summary className="cursor-pointer">评分规则 · {row.batch.rubric_version.slice(0, 8)}</summary>
                <div className="mt-1"><HistoryScoringRule version={row.batch} /></div></details>}
            </>}</td>}
            {hasActions && <td role="cell" className="history-actions">{row.hasReport && <div className="flex flex-wrap gap-1.5">
              {!import.meta.env.VITE_HOPEWISE_REMOTE_PREVIEW && <button type="button" className={`history-action ${status === 'priority_review' ? 'history-action-primary' : ''}`}
                onClick={row.onReview}>信息补充</button>}
              <a className="history-action" aria-label="查看 HTML 报告" href={getHistoryReportUrl(row.batchId, row.candidateId, 'html')} target="_blank" rel="noreferrer">HTML</a>
              <a className="history-action" aria-label="下载 Word 报告" href={getHistoryReportUrl(row.batchId, row.candidateId, 'docx')}>Word</a>
            </div>}{row.hasOriginalPdf ? <div className={`flex flex-wrap items-center gap-1.5 ${row.hasReport ? 'mt-2' : ''}`}>
              <a className="history-action gap-1.5 border-emerald-200 bg-emerald-50 text-emerald-900 hover:bg-emerald-100"
                href={getHistoryOriginalPdfUrl(row.batchId, row.candidateId)} target="_blank" rel="noreferrer"><FileText size={13} aria-hidden="true" />原始简历 PDF</a>
            </div> : row.hasOriginalDocx ? <div className={`flex flex-wrap items-center gap-1.5 ${row.hasReport ? 'mt-2' : ''}`}>
              <a className="history-action gap-1.5 border-emerald-200 bg-emerald-50 text-emerald-900 hover:bg-emerald-100"
                href={getHistoryOriginalDocxUrl(row.batchId, row.candidateId)} target="_blank" rel="noreferrer"><FileText size={13} aria-hidden="true" />查看原始 DOCX</a>
              <a className="history-action" href={getHistoryOriginalDocxUrl(row.batchId, row.candidateId, true)}>下载 DOCX</a>
            </div> : !row.retryAction && <p className={`${row.hasReport ? 'mt-2 ' : ''}text-xs text-slate-500`}>原件未保存</p>}
              {row.retryAction && <div className={row.hasReport || row.hasOriginalPdf || row.hasOriginalDocx ? 'mt-2' : ''}>{row.retryAction}</div>}
              {row.onDelete && <button type="button" className="mt-2 text-xs text-rose-700 hover:underline"
                disabled={disabled} onClick={row.onDelete}>删除此简历记录</button>}
            </td>}
          </tr>
        })}</tbody>
      </table>
    </div>
  </div>
}
