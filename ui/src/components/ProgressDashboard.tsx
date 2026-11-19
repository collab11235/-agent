import React, { useEffect, useRef, useState } from 'react'
import { Loader2, CheckCircle, XCircle, AlertTriangle, FileText } from 'lucide-react'
import { createWebSocket, getAnalysisReportUrl, getResumeResults } from '../api/client'
import { formatDuration } from './HistoryDashboard'
import type { CandidateProgress, Stage, WSMessage, WSResultMsg } from '../types'

interface Props {
  sessionId: string
  totalFiles: number
  startedAt: number
  onComplete: (candidates: CandidateProgress[], saved: boolean) => void
}

const STAGE_LABEL: Record<Stage, string> = {
  queued:     '排队中',
  parsing:    '解析文件',
  initial_screen: '核对岗位硬条件',
  extracting: '提取简历信息',
  screening:  '检查毕业年份',
  evaluating: '核对岗位证据与生成问题',
  done:       '已完成',
  error:      '处理失败',
  skipped:    '已跳过',
  filtered:   '未通过筛选',
  review:     '待人工复核',
}

const STAGE_ORDER: Stage[] = ['queued', 'parsing', 'initial_screen', 'extracting', 'screening', 'evaluating', 'done']
const FINAL_STAGES: Stage[] = ['done', 'error', 'skipped', 'filtered', 'review']

function mapResult(r: WSResultMsg['result']): CandidateProgress {
  return {
    candidateId: r.candidate_id, fileName: r.file_name, name: r.name, email: r.email, phone: r.phone,
    outcome: r.outcome,
    score: r.score, explanation: r.explanation, stage: r.stage, error: r.error, parseMethod: r.parse_method,
    screeningOutcome: r.screening_outcome, screeningReason: r.screening_reason,
    graduationYearInfo: r.graduation_year_info || { source: 'not_applicable' },
    previewAvailable: Boolean(r.preview_available), analysis: r.analysis, initialScreen: r.initial_screen,
  }
}

function StageBar({ stage }: { stage: Stage }) {
  const idx = STAGE_ORDER.indexOf(stage)
  const isError = stage === 'error' || stage === 'skipped'
  return (
    <div className="flex items-center gap-1 mt-1">
      {STAGE_ORDER.slice(0, 4).map((s, i) => {
        const filled = !isError && idx >= i + 1
        const active = !isError && STAGE_ORDER[idx] === s
        return (
          <div key={s} className="flex items-center gap-1">
            <div className={`h-1.5 w-8 rounded-full transition-all duration-500 ${
              filled ? 'bg-brand-500' :
              active ? 'bg-brand-300 animate-pulse' :
              isError ? 'bg-red-200' : 'bg-gray-200'
            }`} />
          </div>
        )
      })}
    </div>
  )
}

function ScoreBadge({ score }: { score?: number }) {
  if (score === undefined || score === null) return null
  const color =
    score >= 80 ? 'bg-emerald-500' :
    score >= 60 ? 'bg-amber-500' :
    score >= 40 ? 'bg-orange-500' : 'bg-red-500'
  return (
    <span className={`score-badge ${color} text-xs`}>{score}</span>
  )
}

export const ProgressDashboard: React.FC<Props> = ({ sessionId, totalFiles, startedAt, onComplete }) => {
  const [candidates, setCandidates] = useState<Map<string, CandidateProgress>>(new Map())
  const [isDone, setIsDone] = useState(false)
  const [historySaved, setHistorySaved] = useState(false)
  const [elapsed, setElapsed] = useState(() => (Date.now() - startedAt) / 1000)
  useEffect(() => {
    const timer = window.setInterval(() => setElapsed((Date.now() - startedAt) / 1000), 1000)
    return () => window.clearInterval(timer)
  }, [startedAt])
  const [filter, setFilter] = useState<'all' | 'done' | 'processing' | 'error'>('all')
  const wsRef = useRef<WebSocket | null>(null)
  const onCompleteRef = useRef(onComplete)
  onCompleteRef.current = onComplete

  useEffect(() => {
    const ws = createWebSocket(sessionId)
    wsRef.current = ws
    let active = true
    let reading = false
    async function checkResults() {
      if (!active || reading) return
      reading = true
      try {
        const batch = await getResumeResults(sessionId)
        if (active && batch.status === 'done') {
          active = false
          setCandidates(new Map(batch.results.map(r => [r.candidate_id, mapResult(r)])))
          setHistorySaved(Boolean(batch.history_saved))
          setIsDone(true)
          ws.close()
        } else if (active && batch.progress) {
          const progress = batch.progress
          setCandidates(prev => {
            const next = new Map(prev)
            for (const result of batch.results) next.set(result.candidate_id, mapResult(result))
            for (const row of progress) {
              const existing = next.get(row.candidate_id)
              if (existing && (FINAL_STAGES.includes(existing.stage) ||
                (!FINAL_STAGES.includes(row.stage) && STAGE_ORDER.indexOf(existing.stage) > STAGE_ORDER.indexOf(row.stage)))) continue
              next.set(row.candidate_id, {
                ...existing, candidateId: row.candidate_id, fileName: row.file_name, stage: row.stage,
                screeningOutcome: existing?.screeningOutcome ?? 'ranked',
                graduationYearInfo: existing?.graduationYearInfo ?? { source: 'not_applicable' },
                previewAvailable: existing?.previewAvailable ?? false,
              })
            }
            return next
          })
        }
      } catch {
        // The next poll can recover after a temporary connection loss.
      } finally {
        reading = false
      }
    }
    const timer = window.setInterval(() => void checkResults(), 3000)
    void checkResults()

    ws.onmessage = (event) => {
      const msg: WSMessage = JSON.parse(event.data)

      if (msg.type === 'progress') {
        setCandidates(prev => {
          const next = new Map(prev)
          const existing = next.get(msg.candidate_id) || {
            candidateId: msg.candidate_id,
            fileName: typeof msg.data?.file_name === 'string' ? msg.data.file_name : msg.candidate_id,
            stage: 'queued' as Stage,
            screeningOutcome: 'ranked' as const,
            graduationYearInfo: { source: 'not_applicable' as const },
            previewAvailable: false,
          }
          next.set(msg.candidate_id, { ...existing, stage: msg.stage })
          return next
        })
      } else if (msg.type === 'result') {
        const r = msg.result
        setCandidates(prev => {
          const next = new Map(prev)
          next.set(msg.candidate_id, mapResult(r))
          return next
        })
      } else if (msg.type === 'complete') {
        void checkResults()
      }
    }

    ws.onerror = () => console.error('实时进度连接出错')

    return () => {
      active = false
      window.clearInterval(timer)
      ws.close()
    }
  }, [sessionId])

  useEffect(() => {
    if (isDone) {
      onCompleteRef.current(Array.from(candidates.values()), historySaved)
    }
  }, [isDone, candidates, historySaved])

  const all = Array.from(candidates.values())
  const rankedCount = all.filter(c => c.stage === 'done').length
  const issueCount = all.filter(c => FINAL_STAGES.includes(c.stage) && c.stage !== 'done').length
  const resolvedCount = all.filter(c => FINAL_STAGES.includes(c.stage)).length
  const filtered = filter === 'all' ? all :
    filter === 'done' ? all.filter(c => c.stage === 'done') :
    filter === 'processing' ? all.filter(c => !FINAL_STAGES.includes(c.stage)) :
    all.filter(c => FINAL_STAGES.includes(c.stage) && c.stage !== 'done')

  const progress = totalFiles > 0 ? Math.round((resolvedCount / totalFiles) * 100) : 0

  return (
    <div className="work-page pt-0"><div className="work-card">
      {/* Header */}
      <div className="mb-6 flex items-center justify-between">
        <div>
          <h1 className="text-2xl font-bold text-gray-900 flex items-center gap-2">
            {isDone ? (
              <CheckCircle className="w-6 h-6 text-emerald-500" />
            ) : (
              <Loader2 className="w-6 h-6 text-brand-500 animate-spin" />
            )}
            {isDone ? '处理完成' : '正在处理简历…'}
          </h1>
          <p className="text-gray-500 text-sm mt-1">
            已评分 {rankedCount} 份 · 需关注 {issueCount} 份 · 剩余 {Math.max(totalFiles - resolvedCount, 0)} 份
          </p>
        </div>
        <div className="text-right"><strong className="text-lg tabular-nums">{formatDuration(elapsed)}</strong><p className="work-muted">累计用时</p></div>
      </div>

      {/* Progress bar */}
      <div className="mb-6">
        <div className="flex justify-between text-xs text-gray-500 mb-1">
          <span>已完成 {progress}%</span>
          <span>{resolvedCount} / {totalFiles}</span>
        </div>
        <div className="h-2.5 bg-gray-200 rounded-full overflow-hidden" role="progressbar"
          aria-label="批次进度" aria-valuemin={0} aria-valuemax={100} aria-valuenow={progress}>
          <div
            className="h-full bg-gradient-to-r from-brand-500 to-brand-600 rounded-full transition-all duration-500"
            style={{ width: `${progress}%` }}
          />
        </div>
      </div>

      {/* Filter tabs */}
      <div className="mb-4 flex flex-wrap gap-2">
        {(['all', 'processing', 'done', 'error'] as const).map(f => (
          <button
            key={f}
            onClick={() => setFilter(f)}
            className={`px-3 py-1.5 rounded-lg text-xs font-medium transition-colors ${
              filter === f
                ? 'bg-brand-600 text-white'
                : 'bg-white border border-gray-200 text-gray-600 hover:border-brand-300'
            }`}
          >
            {({ all: '全部', processing: '处理中', done: '已完成', error: '需关注' })[f]}
            {f === 'all' && ` (${all.length})`}
            {f === 'done' && ` (${rankedCount})`}
            {f === 'processing' && ` (${all.filter(c => !FINAL_STAGES.includes(c.stage)).length})`}
            {f === 'error' && ` (${issueCount})`}
          </button>
        ))}
      </div>

      {/* Candidate cards */}
      <div className="space-y-2 max-h-[calc(100vh-380px)] overflow-y-auto scrollbar-thin pr-1">
        {filtered.map(c => (
          <div
            key={c.candidateId}
            className={`bg-white border rounded-xl px-4 py-3 flex items-start gap-3 transition-all ${
              c.stage === 'done' ? 'border-emerald-100' :
              c.stage === 'error' ? 'border-red-100 bg-red-50/30' :
              c.stage === 'filtered' ? 'border-amber-100 bg-amber-50/40' :
              c.stage === 'review' ? 'border-yellow-100 bg-yellow-50/50' :
              'border-gray-100'
            }`}
          >
            {/* Status icon */}
            <div className="mt-0.5 flex-shrink-0">
              {c.stage === 'done' ? <CheckCircle className="w-5 h-5 text-emerald-500" /> :
               c.stage === 'error' ? <XCircle className="w-5 h-5 text-red-400" /> :
               FINAL_STAGES.includes(c.stage) ? <AlertTriangle className="w-5 h-5 text-amber-400" /> :
               <Loader2 className="w-5 h-5 text-brand-400 animate-spin" />}
            </div>

            {/* Info */}
            <div className="flex-1 min-w-0">
              <div className="flex items-start justify-between gap-2">
                <div className="min-w-0">
                  <p className="font-medium text-gray-800 text-sm truncate">
                    {c.name || c.fileName}
                  </p>
                  {c.name && (
                    <p className="text-gray-400 text-xs truncate flex items-center gap-1">
                      <FileText className="w-3 h-3" />
                      {c.fileName}
                    </p>
                  )}
                  <p className="text-xs text-gray-400 mt-0.5">
                    {STAGE_LABEL[c.stage]}
                    {c.parseMethod === 'ocr' && (
                      <span className="ml-1.5 px-1.5 py-0.5 rounded bg-amber-100 text-amber-700 text-xs">文字识别</span>
                    )}
                  </p>
                  <StageBar stage={c.stage} />
                </div>
                <ScoreBadge score={c.analysis?.match_summary?.evidence_score ?? c.score} />
              </div>

              {/* Error message */}
              {(c.error || c.screeningReason) && (
                <p className={`text-xs mt-1 truncate ${c.error ? 'text-red-500' : 'text-amber-700'}`}>
                  {c.error || c.screeningReason}
                </p>
              )}

              {c.analysis?.report && <a className="work-button mt-2"
                href={getAnalysisReportUrl(sessionId, c.candidateId, 'html')}
                target="_blank" rel="noreferrer">打开候选人报告</a>}

              {/* Explanation preview */}
              {c.stage === 'done' && c.explanation && c.explanation.length > 0 && (
                <ul className="mt-2 space-y-0.5">
                  {c.explanation.map((b, i) => (
                    <li key={i} className="text-xs text-gray-500 flex gap-1">
                      <span className="text-brand-400">•</span>
                      <span className="truncate">{b}</span>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </div>
        ))}

        {filtered.length === 0 && (
          <div className="work-empty">
            <FileText aria-hidden="true" className="h-8 w-8 text-slate-300" />
            该分类下暂无简历。
          </div>
        )}
      </div>
    </div></div>
  )
}
