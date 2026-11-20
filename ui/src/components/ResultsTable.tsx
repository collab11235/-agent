import React, { useMemo, useState } from 'react'
import { Search, ChevronDown, ChevronUp, AlertTriangle, CheckCircle, XCircle, Eye } from 'lucide-react'
import type { CandidateProgress, MatchVerdict, OutcomeStatus } from '../types'
import { getAnalysisReportUrl, getResumePreviewUrl } from '../api/client'
import { CandidateBrief, matchVerdictLabels } from './CandidateBrief'
import { CandidateReviewDialog } from './CandidateReviewDialog'
import { outcomeLabels, processingLabel } from './HistoryCandidateTable'

interface Props {
  candidates: CandidateProgress[]
  sessionId: string
  historySaved: boolean
}

type SortKey = 'score' | 'name'
type SortDir = 'asc' | 'desc'

function ScoreBadge({ score, status }: { score?: number; status?: OutcomeStatus }) {
  if (score === undefined || score === null) return <span className="text-gray-400 text-sm">—</span>
  const bg =
    status === 'advance' ? 'bg-emerald-500' :
    status === 'priority_review' || status === 'backup' ? 'bg-amber-600' :
    status === 'filtered' ? 'bg-red-600' : 'bg-slate-500'
  return (
    <span className={`score-badge ${bg}`}>{score}</span>
  )
}

function StatusBadge({ stage, screening, verdict, outcome }: { stage: string; screening?: string; verdict?: MatchVerdict; outcome?: OutcomeStatus }) {
  if (outcome && outcome !== 'other') {
    const ready = outcome === 'advance'
    return <span className={`flex items-center gap-1 text-xs font-medium ${ready ? 'text-emerald-700' : 'text-amber-800'}`}>
      {ready ? <CheckCircle className="h-3.5 w-3.5" /> : <AlertTriangle className="h-3.5 w-3.5" />}
      {outcomeLabels[outcome]}
    </span>
  }
  if (verdict && (stage === 'done' || stage === 'review')) {
    const attention = verdict === 'gate_conflict' || verdict === 'needs_review' || verdict === 'low'
    return <span className={`flex items-center gap-1 text-xs font-medium ${attention ? 'text-amber-800' : 'text-emerald-700'}`}>
      {attention ? <AlertTriangle className="h-3.5 w-3.5" /> : <CheckCircle className="h-3.5 w-3.5" />}
      {matchVerdictLabels[verdict]}
    </span>
  }
  if (stage === 'done') return (
    <span className="flex items-center gap-1 text-xs text-emerald-600 font-medium">
      <CheckCircle className="w-3.5 h-3.5" /> 已评分
    </span>
  )
  if (stage === 'filtered') return (
    <span className="flex items-center gap-1 text-xs text-amber-700 font-medium">
      <AlertTriangle className="w-3.5 h-3.5" /> 未通过筛选
    </span>
  )
  if (stage === 'review') return (
    <span className="flex items-center gap-1 text-xs text-yellow-700 font-medium">
      <AlertTriangle className="w-3.5 h-3.5" /> 待人工复核
    </span>
  )
  if (stage === 'skipped') return (
    <span className="flex items-center gap-1 text-xs text-amber-600 font-medium">
      <AlertTriangle className="w-3.5 h-3.5" /> {processingLabel(stage, screening)}
    </span>
  )
  if (stage === 'error') return (
    <span className="flex items-center gap-1 text-xs text-red-500 font-medium">
      <XCircle className="w-3.5 h-3.5" /> 分析失败
    </span>
  )
  return (
    <span className="flex items-center gap-1 text-xs text-amber-600 font-medium">
      <AlertTriangle className="w-3.5 h-3.5" /> 处理中
    </span>
  )
}

export const ResultsTable: React.FC<Props> = ({ candidates, sessionId, historySaved }) => {
  const [search, setSearch] = useState('')
  const [sortKey, setSortKey] = useState<SortKey>('score')
  const [sortDir, setSortDir] = useState<SortDir>('desc')
  const [expandedId, setExpandedId] = useState<string | null>(null)
  const [stageFilter, setStageFilter] = useState<'all' | 'done' | 'review' | 'issues'>('all')
  const [previewingId, setPreviewingId] = useState<string | null>(null)
  const [reviewingId, setReviewingId] = useState<string | null>(null)

  const sorted = useMemo(() => {
    let list = [...candidates]
    if (stageFilter === 'issues') list = list.filter(c => c.stage !== 'done' && c.stage !== 'review')
    else if (stageFilter !== 'all') list = list.filter(c => c.stage === stageFilter)
    if (search.trim()) {
      const q = search.toLowerCase()
      list = list.filter(c =>
        (c.name || c.fileName).toLowerCase().includes(q) ||
        (c.email || '').toLowerCase().includes(q)
      )
    }
    list.sort((a, b) => {
      if (sortKey === 'score') {
        const aScore = a.analysis?.match_summary?.evidence_score ?? a.score
        const bScore = b.analysis?.match_summary?.evidence_score ?? b.score
        if (aScore == null) return bScore == null ? 0 : 1
        if (bScore == null) return -1
        return sortDir === 'desc' ? bScore - aScore : aScore - bScore
      }
      const na = (a.name || a.fileName).toLowerCase()
      const nb = (b.name || b.fileName).toLowerCase()
      return sortDir === 'desc' ? nb.localeCompare(na, 'zh-CN') : na.localeCompare(nb, 'zh-CN')
    })
    return list
  }, [candidates, search, sortKey, sortDir, stageFilter])

  const toggleSort = (key: SortKey) => {
    if (sortKey === key) setSortDir(d => d === 'desc' ? 'asc' : 'desc')
    else { setSortKey(key); setSortDir('desc') }
  }

  const SortIcon = ({ k }: { k: SortKey }) =>
    sortKey !== k ? null :
    sortDir === 'desc' ? <ChevronDown className="w-4 h-4" /> : <ChevronUp className="w-4 h-4" />

  const warnings = candidates.filter(c => c.stage !== 'done' && c.stage !== 'review')
  const reviewCount = candidates.filter(c => c.stage === 'review').length
  const previewCandidate = candidates.find(c => c.candidateId === previewingId) || null
  const reviewingCandidate = candidates.find(c => c.candidateId === reviewingId)

  return (
    <div className="max-w-7xl mx-auto px-4 py-8">
      {/* Header */}
      <div className="mb-6 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-gray-900">候选人分析</h1>
          <p className="text-gray-500 text-sm mt-1">
            {candidates.filter(c => c.stage === 'done').length} 位已评分
            {reviewCount > 0 && ` · ${reviewCount} 位待核实`}
            {warnings.length > 0 && ` · ${warnings.length} 份需关注`}
          </p>
        </div>
      </div>

      {/* Skipped/Error warnings */}
      {warnings.length > 0 && (
        <div className="mb-4 rounded-lg bg-amber-50 border border-amber-200 px-4 py-3">
          <p className="text-sm font-semibold text-amber-800 flex items-center gap-2 mb-1">
            <AlertTriangle className="w-4 h-4" />
            有 {warnings.length} 份简历需关注
          </p>
          <ul className="text-xs text-amber-700 space-y-0.5">
            {warnings.map(c => (
              <li key={c.candidateId}>
                <span className="font-medium">{c.fileName}</span>
                {(c.error || c.screeningReason) && (
                  <span className="text-amber-600"> — {c.error || c.screeningReason}</span>
                )}
              </li>
            ))}
          </ul>
        </div>
      )}

      {/* Controls */}
      <div className="flex flex-col sm:flex-row gap-3 mb-4">
        <div className="relative flex-1">
          <Search className="absolute left-3 top-1/2 -translate-y-1/2 w-4 h-4 text-gray-400" />
          <input
            value={search}
            onChange={e => setSearch(e.target.value)}
            placeholder="按姓名或邮箱搜索…"
            className="w-full pl-9 pr-4 py-2.5 rounded-xl border border-gray-200 bg-white text-sm focus:outline-none focus:ring-2 focus:ring-brand-500"
          />
        </div>
        <div className="flex flex-wrap gap-2">
          {(['all', 'done', 'review', 'issues'] as const).map(f => (
            <button
              key={f}
              onClick={() => setStageFilter(f)}
              className={`px-3 py-2 rounded-xl text-xs font-medium transition-colors ${
                stageFilter === f
                  ? 'bg-brand-600 text-white'
                  : 'bg-white border border-gray-200 text-gray-600 hover:border-brand-300'
              }`}
            >
              {f === 'all' ? `全部（${candidates.length}）` :
               f === 'done' ? `已评分（${candidates.filter(c => c.stage === 'done').length}）` :
               f === 'review' ? `待核实（${reviewCount}）` :
               `需关注（${warnings.length}）`}
            </button>
          ))}
        </div>
      </div>

      {/* Table */}
      <div className="bg-white rounded-2xl border border-gray-200 shadow-sm overflow-hidden">
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead>
              <tr className="bg-slate-50 text-left">
                <th className="px-4 py-3 text-xs font-semibold text-slate-600 uppercase tracking-wider w-12">#</th>
                <th
                  className="px-4 py-3 text-xs font-semibold text-slate-600 uppercase tracking-wider cursor-pointer select-none transition-colors hover:text-brand-700"
                  onClick={() => toggleSort('name')}
                >
                  <span className="flex items-center gap-1">姓名 <SortIcon k="name" /></span>
                </th>
                <th className="px-4 py-3 text-xs font-semibold text-slate-600 uppercase tracking-wider hidden sm:table-cell">联系方式</th>
                <th
                  className="px-4 py-3 text-xs font-semibold text-slate-600 uppercase tracking-wider cursor-pointer select-none text-center transition-colors hover:text-brand-700"
                  onClick={() => toggleSort('score')}
                >
                  <span className="flex items-center justify-center gap-1">简历证据分 <SortIcon k="score" /></span>
                </th>
                <th className="px-4 py-3 text-xs font-semibold text-slate-600 uppercase tracking-wider">状态</th>
                <th className="px-4 py-3 text-xs font-semibold text-slate-600 uppercase tracking-wider hidden lg:table-cell">评分理由</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-gray-100">
              {sorted.map((c, idx) => (
                <React.Fragment key={c.candidateId}>
                  <tr
                    className={`hover:bg-gray-50 cursor-pointer transition-colors ${expandedId === c.candidateId ? 'bg-brand-50/40' : ''}`}
                    onClick={() => setExpandedId(expandedId === c.candidateId ? null : c.candidateId)}
                  >
                    <td className="px-4 py-3 text-gray-400 font-mono text-xs">{(c.analysis?.match_summary?.evidence_score ?? c.score) == null ? '—' : idx + 1}</td>
                    <td className="px-4 py-3">
                      <button
                        type="button" aria-expanded={expandedId === c.candidateId}
                        className="font-medium text-blue-800 hover:underline"
                        onClick={event => {
                          event.stopPropagation()
                          setExpandedId(expandedId === c.candidateId ? null : c.candidateId)
                        }}
                      >{c.name || c.fileName}</button>
                      <div className="text-gray-400 text-xs truncate max-w-[200px]">{c.fileName}</div>
                      {c.parseMethod === 'ocr' && (
                        <span className="text-xs px-1.5 py-0.5 rounded bg-amber-100 text-amber-700">文字识别</span>
                      )}
                    </td>
                    <td className="px-4 py-3 hidden sm:table-cell">
                      <div className="text-gray-600 text-xs">{c.email || '—'}</div>
                      <div className="text-gray-400 text-xs">{c.phone || '—'}</div>
                    </td>
                    <td className="px-4 py-3 text-center">
                      <ScoreBadge score={c.outcome?.current_score ?? c.analysis?.match_summary?.evidence_score ?? c.score} status={c.outcome?.status} />
                      {!c.analysis?.match_summary && c.score != null && <span className="mt-1 block text-xs text-slate-500">旧版评分</span>}
                    </td>
                    <td className="px-4 py-3">
                      <StatusBadge stage={c.stage} screening={c.screeningOutcome} verdict={c.analysis?.match_summary?.verdict} outcome={c.outcome?.status} />
                      {c.analysis?.analysis_source && <p className="mt-1 text-xs text-slate-600">
                        {c.analysis.analysis_source === 'cache' ? '复用缓存结果' : '本轮调用模型'}
                      </p>}
                    </td>
                    <td className="px-4 py-3 hidden lg:table-cell max-w-xs">
                      {c.explanation?.length ? (
                        <ul className="space-y-0.5">
                          {c.explanation.map((b, i) => (
                            <li key={i} className="text-xs text-gray-500 flex gap-1">
                              <span className="text-brand-400 flex-shrink-0">•</span>
                              <span className="line-clamp-1">{b}</span>
                            </li>
                          ))}
                        </ul>
                      ) : c.error || c.screeningReason ? (
                        <span className={`text-xs ${c.error ? 'text-red-400' : 'text-amber-700'}`}>
                          {c.error || c.screeningReason}
                        </span>
                      ) : <span className="text-gray-300 text-xs">—</span>}
                    </td>
                  </tr>

                  {/* Expanded row */}
                  {expandedId === c.candidateId && (
                    <tr className="bg-brand-50/20">
                      <td colSpan={6} className="px-6 py-4">
                        <div className="grid grid-cols-1 sm:grid-cols-2 gap-4 text-sm">
                          <div>
                            <p className="font-semibold text-gray-700 mb-1">联系方式</p>
                            <p className="text-gray-600">邮箱： {c.email || '—'}</p>
                            <p className="text-gray-600">电话： {c.phone || '—'}</p>
                            <p className="text-gray-500 text-xs mt-1">文件： {c.fileName}</p>
                            {c.parseMethod && <p className="text-gray-500 text-xs">解析方式：{c.parseMethod === 'ocr' ? '文字识别' : '文本提取'}</p>}
                          </div>
                          {!c.analysis?.report && c.explanation && c.explanation.length > 0 && (
                            <div>
                              <p className="font-semibold text-gray-700 mb-1">评分理由</p>
                              <ul className="space-y-1.5">
                                {c.explanation.map((b, i) => (
                                  <li key={i} className="flex gap-2 text-gray-600 text-xs">
                                    <span className="text-brand-500 font-bold mt-0.5">{i + 1}.</span>
                                    {b}
                                  </li>
                                ))}
                              </ul>
                            </div>
                          )}
                          {c.analysis?.report && (
                            <div className="sm:col-span-2 rounded-lg bg-white border border-gray-200 p-4">
                              <CandidateBrief analysis={c.analysis} outcome={c.outcome} previewUrl={c.previewAvailable ? getResumePreviewUrl(sessionId, c.candidateId) : undefined} />
                              <div className="mt-4 flex flex-wrap gap-2">
                                {historySaved && <button type="button" className="work-button work-primary"
                                  onClick={() => setReviewingId(c.candidateId)}>复核与补充</button>}
                                <a className="work-button"
                                  href={getAnalysisReportUrl(sessionId, c.candidateId, 'html')}
                                  target="_blank" rel="noreferrer">打开 HTML 报告</a>
                                <a className="work-button"
                                  href={getAnalysisReportUrl(sessionId, c.candidateId, 'docx')}>下载 Word</a>
                              </div>
                            </div>
                          )}
                          {c.error && (
                            <div className="sm:col-span-2">
                              <p className="font-semibold text-red-600 mb-1">错误详情</p>
                              <p className="text-red-500 text-xs">{c.error}</p>
                            </div>
                          )}
                          {!c.error && c.screeningReason && (
                            <div className="sm:col-span-2">
                              <p className="font-semibold text-amber-700 mb-1">筛选详情</p>
                              <p className="text-amber-700 text-xs">{c.screeningReason}</p>
                            </div>
                          )}
                          {c.previewAvailable && (
                            <div className="sm:col-span-2 flex justify-end">
                              <button
                                type="button"
                                onClick={(e) => {
                                  e.stopPropagation()
                                  setPreviewingId(c.candidateId)
                                }}
                                className="inline-flex items-center gap-2 px-3 py-2 rounded-lg border border-gray-200 bg-white text-sm text-gray-700 hover:border-brand-300 hover:text-brand-700 transition-colors"
                              >
                                <Eye className="w-4 h-4" />
                                预览简历
                              </button>
                            </div>
                          )}
                        </div>
                      </td>
                    </tr>
                  )}
                </React.Fragment>
              ))}

              {sorted.length === 0 && (
                <tr>
                  <td colSpan={6}>
                    <div className="work-empty">
                      <Search aria-hidden="true" className="h-8 w-8 text-slate-300" />
                      未找到符合条件的候选人。
                    </div>
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </div>

      {reviewingCandidate?.analysis && <CandidateReviewDialog batchId={sessionId}
        candidateId={reviewingCandidate.candidateId} name={reviewingCandidate.name || reviewingCandidate.fileName}
        analysis={reviewingCandidate.analysis} onClose={() => setReviewingId(null)}
        previewUrl={reviewingCandidate.previewAvailable ? getResumePreviewUrl(sessionId, reviewingCandidate.candidateId) : undefined}
      />}
      {previewingId && (
        <div className="fixed inset-0 z-50 bg-black/50 px-4 py-6 sm:p-8" onClick={() => {
          setPreviewingId(null)
        }}>
          <div
            className="mx-auto flex h-full max-w-5xl flex-col overflow-hidden rounded-2xl bg-white shadow-2xl"
            onClick={e => e.stopPropagation()}
          >
            <div className="flex items-center justify-between border-b border-gray-200 px-5 py-4">
              <div className="min-w-0">
                <h2 className="truncate text-lg font-semibold text-gray-900">{previewCandidate?.fileName || '简历预览'}</h2>
                <p className="text-xs text-gray-500">原始 PDF 简历</p>
              </div>
              <button
                type="button"
                onClick={() => {
                  setPreviewingId(null)
                }}
                className="rounded-lg border border-gray-200 px-3 py-1.5 text-sm text-gray-600 hover:bg-gray-50"
              >
                关闭
              </button>
            </div>

            <div className="min-h-0 flex-1 overflow-auto bg-gray-50 px-5 py-4">
              <object
                data={`${getResumePreviewUrl(sessionId, previewingId)}#toolbar=0&navpanes=0&scrollbar=1&view=FitH`}
                type="application/pdf"
                className="h-full min-h-[70vh] w-full rounded-xl border border-gray-200 bg-white"
              >
                <div className="rounded-lg border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-800">
                  PDF preview is not available in this browser.
                </div>
              </object>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
