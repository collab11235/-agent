import { ChevronDown } from 'lucide-react'
import { useState, type ReactNode } from 'react'
import { getHistoryReportUrl } from '../api/client'
import { CandidateDocuments } from './CandidateDocuments'
import { RowMenu } from './RowMenu'
import type { CandidateOutcome, FollowUpStatus, OutcomeStatus, ScoreLines } from '../types'

export const followUpLabels: Record<FollowUpStatus, string> = {
  awaiting_interview: '待面试', interviewed: '已面试', reviewed: '已审核',
}

export const outcomeLabels: Record<OutcomeStatus, string> = {
  advance: '优秀', priority_review: '优先复核', backup: '备选',
  filtered: '岗位不匹配', other: '未评分',
}

export function processingLabel(stage?: string, screening?: string) {
  if (stage === 'error') return '分析失败'
  if (stage !== 'skipped') return undefined
  if (screening === 'prescreen_skip') return '初筛跳过'
  return screening === 'duplicate' ? '重复简历跳过' : '已跳过'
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
  fingerprint?: string | null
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

export function HistoryCandidateTable({ rows, label, selection, onSelect, onRestored, disabled = false }: {
  onRestored: () => void
  rows: CandidateRow[]; label: string; selection: string[]; onSelect: (key: string, checked: boolean) => void; disabled?: boolean
}) {
  const hasBatch = rows.some(row => row.batch)
  const [document, setDocument] = useState<CandidateRow>()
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
          <th role="columnheader" scope="col" className="history-actions xl:w-[20rem]">操作</th>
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
                {row.fallbackStatus || (status ? outcomeLabels[status] : '未评分')}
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
            <td role="cell" className="history-actions xl:w-[20rem]">
              <div className="flex flex-wrap items-center gap-1.5">
                {row.hasReport
                  ? <a className="history-action border-brand-600 bg-brand-600 text-white hover:bg-brand-700" target="_blank" rel="noopener noreferrer"
                      href={getHistoryReportUrl(row.batchId, row.candidateId, 'html')} title="在新窗口打开 HTML 报告">分析报告</a>
                  : <button className="history-action" disabled title="此记录尚未生成报告">分析报告</button>}
                <button className="history-action" onClick={() => setDocument(row)}>查看简历</button>
                {!import.meta.env.VITE_HOPEWISE_REMOTE_PREVIEW &&
                  <button className="history-action" disabled={!row.hasReport} title={row.hasReport ? undefined : '此记录尚未生成报告'} onClick={row.onReview}>复核与补充</button>}
                {row.onDelete && <RowMenu>
                  <button className="history-action text-rose-700" disabled={disabled} onClick={row.onDelete}>删除本次记录</button>
                </RowMenu>}
              </div>
              {row.retryAction && <div className="mt-2">{row.retryAction}</div>}
            </td>
          </tr>
        })}</tbody>
      </table>
    </div>
    {document && <CandidateDocuments row={document} initialView="original" onRestored={onRestored} onClose={() => setDocument(undefined)} />}
  </div>
}
