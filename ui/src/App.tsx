import React, { useCallback, useEffect, useState } from 'react'
import { Header } from './components/Header'
import { JobDescriptionForm } from './components/JobDescriptionForm'
import { ResumeUpload } from './components/ResumeUpload'
import { ProgressDashboard } from './components/ProgressDashboard'
import { ResultsTable } from './components/ResultsTable'
import { ExportButton } from './components/ExportButton'
import { THEME_NAMES } from './components/ThemeSettings'
import { ThemeLibrary, type ThemeItem } from './components/ThemeLibrary'
import { api, closeResumeSession, getSavedJob, listSavedJobs } from './api/client'
import type {
  AppStep,
  AnalysisTheme,
  CandidateProgress,
  GraduationYearFilterConfig,
  JDStructured,
  ScoringSchema,
  SavedJobSummary,
} from './types'

const DEFAULT_GRADUATION_FILTER: GraduationYearFilterConfig = {
  enabled: false,
  accepted_years: [],
  unknown_year_behavior: 'manual_review',
  degree_selection: 'highest_relevant_degree',
}

export default function App() {
  const [step, setStep] = useState<AppStep>('jd')
  const [tab, setTab] = useState<'resume' | 'job' | 'theme'>('resume')
  const [themes, setThemes] = useState<ThemeItem[]>([])
  const [themeId, setThemeId] = useState('general')
  const [saved, setSaved] = useState<SavedJobSummary[]>([])
  const [savedJobName, setSavedJobName] = useState('')
  const [loadError, setLoadError] = useState('')
  const [loadingJob, setLoadingJob] = useState(false)
  const [theme, setTheme] = useState<AnalysisTheme>({ preset: 'general', title: '', focus: '' })
  const [skipped, setSkipped] = useState<string[]>([])
  const [jdText, setJdText] = useState('')
  const [jdStructured, setJdStructured] = useState<JDStructured | null>(null)
  const [scoringSchema, setScoringSchema] = useState<ScoringSchema | null>(null)
  const [graduationFilter, setGraduationFilter] = useState<GraduationYearFilterConfig>(DEFAULT_GRADUATION_FILTER)
  const [sessionId, setSessionId] = useState<string | null>(null)
  const [totalFiles, setTotalFiles] = useState(0)
  const [candidates, setCandidates] = useState<CandidateProgress[]>([])
  const [closingSession, setClosingSession] = useState(false)

  const refreshThemes = useCallback(async () => {
    const items: ThemeItem[] = (await api.get('/api/themes')).data
    setThemes(items)
  }, [])
  useEffect(() => { void refreshThemes().catch(() => undefined) }, [refreshThemes])
  useEffect(() => {
    const item = themes.find(row => row.id === themeId) || themes.find(row => row.id === 'general') || themes[0]
    if (item) {
      setThemeId(item.id)
      setTheme(item.theme)
    }
  }, [themes, themeId])
  useEffect(() => {
    if (tab === 'resume') void listSavedJobs().then(setSaved).catch(() => setLoadError('岗位列表暂不可用。'))
  }, [tab])

  const handleJDParsed = (text: string, structured: JDStructured, schema: ScoringSchema, name = '') => {
    setJdText(text)
    setJdStructured(structured)
    setScoringSchema(schema)
    setSavedJobName(name)
    // Do NOT auto-advance — user reviews schema and clicks "Proceed"
  }

  const handleProceedToUpload = (
    editedSchema: ScoringSchema,
    nextGraduationFilter: GraduationYearFilterConfig,
  ) => {
    setScoringSchema(editedSchema)
    setGraduationFilter(nextGraduationFilter)
    setTab('resume')
    setStep('upload')
  }

  const handleProcessingStarted = (sid: string, total: number, skippedFiles: string[]) => {
    setSessionId(sid)
    setTotalFiles(total)
    setSkipped(skippedFiles)
    setStep('processing')
  }

  const handleComplete = (finishedCandidates: CandidateProgress[]) => {
    setCandidates(finishedCandidates)
    setStep('results')
  }

  const resetSearchState = () => {
    setStep('jd')
    setCandidates([])
    setJdText('')
    setJdStructured(null)
    setScoringSchema(null)
    setGraduationFilter(DEFAULT_GRADUATION_FILTER)
    setSessionId(null)
    setTotalFiles(0)
    setSavedJobName('')
  }

  const handleNewSearch = async () => {
    const activeSessionId = sessionId
    setClosingSession(true)
    try {
      if (activeSessionId) {
        await closeResumeSession(activeSessionId)
      }
    } catch (error) {
      console.error('结束筛选会话失败', error)
    } finally {
      resetSearchState()
      setClosingSession(false)
    }
  }

  const stepNum =
    step === 'jd'         ? 1 :
    step === 'upload'     ? 2 :
    step === 'processing' ? 3 : 4

  return (
    <div className="min-h-screen flex flex-col bg-gray-50">
      <Header step={stepNum} />
      <nav aria-label="工作台" className="border-b bg-white">
        <div className="max-w-5xl mx-auto flex gap-2 px-4 py-2">
          {([['resume', '简历'], ['job', '岗位解析'], ['theme', '分析主题']] as const).map(([key, label]) =>
            <button key={key} type="button" aria-current={tab === key ? 'page' : undefined}
              disabled={step === 'processing'} onClick={() => setTab(key)}
              className={`px-4 py-2 rounded-lg text-sm font-medium disabled:opacity-50 ${tab === key ? 'bg-brand-600 text-white' : 'text-gray-700 hover:bg-gray-100'}`}>{label}</button>)}
        </div>
      </nav>

      <main className="flex-1">
        <div hidden={tab !== 'job'}>
          <JobDescriptionForm
            onParsed={handleJDParsed}
            onInvalidate={() => {
              setJdStructured(null)
              setScoringSchema(null)
              setSavedJobName('')
            }}
            onProceed={handleProceedToUpload}
          />
        </div>
        {tab === 'theme' && <ThemeLibrary items={themes} refresh={refreshThemes} onSelect={item => {
          setThemeId(item.id)
          setTheme(item.theme)
          setTab('resume')
        }} />}
        {tab === 'resume' && (step === 'jd' || step === 'upload') && (
          <section className="max-w-4xl mx-auto px-4 pt-6">
            <div className="space-y-3 rounded-xl border bg-white p-5">
              <label className="block font-semibold">输入或选择岗位描述
                <select className="mt-1 block w-full rounded-lg border p-2 text-sm"
                  value={savedJobName} disabled={loadingJob}
                  onChange={async e => {
                    const name = e.target.value
                    setLoadError('')
                    if (!name) {
                      resetSearchState()
                      return
                    }
                    setLoadingJob(true)
                    try {
                      const job = await getSavedJob(name)
                      handleJDParsed(job.jd_text, job.structured, job.scoring_schema, job.name)
                      setGraduationFilter(DEFAULT_GRADUATION_FILTER)
                      setStep('upload')
                    } catch { setLoadError('加载岗位失败，请重试。') }
                    finally { setLoadingJob(false) }
                  }}>
                  <option value="">选择已保存岗位</option>
                  {saved.map(job => <option key={job.name} value={job.name}>{job.name}</option>)}
                </select>
              </label>
              {loadError && <p role="alert" className="text-sm text-red-700">{loadError}</p>}
              {jdStructured && <p className="text-sm text-gray-700">{jdStructured.role_title} · {scoringSchema?.dimensions.length} 个评分维度</p>}
              <button type="button" onClick={() => setTab('job')} className="text-sm font-medium text-brand-700">输入岗位描述或编辑评分标准</button>
              <label className="block font-semibold">本次分析主题
                <select className="mt-1 block w-full rounded-lg border p-2 text-sm"
                  value={themeId} onChange={e => {
                    const item = themes.find(row => row.id === e.target.value)
                    if (item) {
                      setThemeId(item.id)
                      setTheme(item.theme)
                    }
                  }}>
                  {!themes.length && <option value="general">通用简历分析</option>}
                  {themes.map(item => <option key={item.id} value={item.id}>{item.theme.title}</option>)}
                </select>
              </label>
            </div>
          </section>
        )}

        {tab === 'resume' && step === 'upload' && jdStructured && scoringSchema && (
          <ResumeUpload
            jdText={jdText}
            jdStructured={jdStructured}
            scoringSchema={scoringSchema}
            graduationFilter={graduationFilter}
            theme={theme}
            savedJobName={savedJobName}
            onBack={() => setTab('job')}
            onProcessingStarted={handleProcessingStarted}
          />
        )}

        {step === 'processing' && sessionId && (
          <ProgressDashboard
            sessionId={sessionId}
            totalFiles={totalFiles}
            onComplete={handleComplete}
          />
        )}

        {tab === 'resume' && step === 'results' && (
          <div>
            {/* Action bar */}
            <div className="border-b border-gray-200 bg-white shadow-sm">
              <div className="max-w-7xl mx-auto px-4 py-3 flex items-center justify-between gap-4">
                <div className="text-sm text-gray-600">
                  <span className="font-semibold text-gray-900">
                    {candidates.filter(c => c.stage === 'done').length}
                  </span>{' '}
                  位候选人已完成评分 ·{' '}
                  <span className="font-medium text-brand-600">{jdStructured?.role_title}</span>
                  {' · '}{theme.title || THEME_NAMES[theme.preset]}
                </div>
                <div className="flex gap-3">
                  <button
                    onClick={() => { void handleNewSearch() }}
                    disabled={closingSession}
                    className="px-4 py-2 rounded-xl border border-gray-200 text-sm text-gray-600 hover:border-brand-300 hover:text-brand-600 transition-colors disabled:opacity-50 disabled:cursor-not-allowed"
                  >
                    {closingSession ? '正在结束本次筛选…' : '开始新一轮筛选'}
                  </button>
                  {sessionId && (
                    <ExportButton
                      sessionId={sessionId}
                      count={candidates.filter(c => c.stage === 'done').length}
                    />
                  )}
                </div>
              </div>
            </div>

            {skipped.length > 0 && <p className="max-w-7xl mx-auto p-4 text-sm text-amber-800">上传时跳过 {skipped.length} 份：{skipped.join('、')}</p>}
            <ResultsTable candidates={candidates} sessionId={sessionId || ''} theme={theme.title || THEME_NAMES[theme.preset]} />
          </div>
        )}
      </main>

      {/* Footer */}
      <footer className="border-t border-gray-200 bg-white py-3">
        <div className="max-w-7xl mx-auto px-4 flex items-center justify-between text-xs text-gray-400">
          <span>简历分析 Agent</span>
        </div>
      </footer>
    </div>
  )
}
