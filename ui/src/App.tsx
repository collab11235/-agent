import { useCallback, useEffect, useState } from 'react'
import { Header, WorkSteps } from './components/Header'
import { JobDescriptionForm } from './components/JobDescriptionForm'
import { ResumeUpload } from './components/ResumeUpload'
import { ProgressDashboard } from './components/ProgressDashboard'
import { ResultsTable } from './components/ResultsTable'
import { ExportButton } from './components/ExportButton'
import { THEME_NAMES } from './components/ThemeSettings'
import { ThemeLibrary, type ThemeItem } from './components/ThemeLibrary'
import { HistoryDashboard } from './components/HistoryDashboard'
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
  const [tab, setTab] = useState<'resume' | 'job' | 'theme' | 'history'>('resume')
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
  const [startedAt, setStartedAt] = useState(0)
  const [historySaved, setHistorySaved] = useState(false)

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
    setStartedAt(Date.now())
    setHistorySaved(false)
    setSessionId(sid)
    setTotalFiles(total)
    setSkipped(skippedFiles)
    setStep('processing')
  }

  const handleComplete = (finishedCandidates: CandidateProgress[], savedToHistory: boolean) => {
    setCandidates(finishedCandidates)
    setHistorySaved(savedToHistory)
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
    if (activeSessionId && !historySaved && !window.confirm('本次结果未保存到历史看板。结束筛选后将无法打开当前报告，仍要开始新一轮？')) return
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

  const activeStep = step === 'processing' ? 1 : step === 'results' ? 2 : 0

  return (
    <div className="min-h-screen flex flex-col bg-gray-50">
      <Header />
      <nav aria-label="工作台" className="border-b bg-white">
        <div className="max-w-6xl mx-auto flex flex-wrap gap-4 sm:gap-7 px-4 sm:px-6">
          {([['resume', '分析工作台'], ['theme', '分析主题'], ['job', '岗位解析'], ['history', '历史看板']] as const).map(([key, label]) =>
            <button key={key} type="button" aria-current={tab === key ? 'page' : undefined}
              disabled={step === 'processing'} onClick={() => setTab(key)}
              className={`border-b-[3px] py-3 text-sm font-semibold whitespace-nowrap disabled:opacity-50 ${tab === key ? 'border-blue-700 text-blue-800' : 'border-transparent text-slate-600 hover:text-blue-800'}`}>{label}</button>)}
        </div>
      </nav>

      <main className="flex-1">
        {tab === 'resume' && <section className="work-page pb-4">
          <h1 className="work-title">分析工作台</h1>
          <p className="work-muted mt-1">选择岗位和主题，上传简历并查看分析结果。</p>
          <WorkSteps current={activeStep} />
        </section>}
        {tab === 'history' && <HistoryDashboard />}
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
          <section className="work-page py-0">
            <div className="work-card space-y-3">
              <div className="flex justify-between items-center gap-3"><h2 className="work-heading">本次分析</h2>
                <button type="button" onClick={() => setTab('job')} className="work-button">管理岗位</button>
              </div>
              <div className="grid sm:grid-cols-2 gap-3">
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
              {loadError && <p role="alert" className="text-sm text-red-700">{loadError}</p>}
              {jdStructured && <p className="work-muted">{savedJobName ? '复用已保存解析 · ' : ''}{jdStructured.role_title} · {scoringSchema?.dimensions.length} 个评分维度</p>}
              {!jdStructured && <p className="work-muted">选择已保存的岗位，或在「岗位解析」新建后继续。</p>}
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
            startedAt={startedAt}
            onComplete={handleComplete}
          />
        )}

        {tab === 'resume' && step === 'results' && (
          <div>
            {/* Action bar */}
            <div className="border-b border-gray-200 bg-white shadow-sm">
              <div className="max-w-7xl mx-auto px-4 py-3 flex flex-wrap items-center justify-between gap-4">
                <div className="text-sm text-gray-600">
                  <span className="font-semibold text-gray-900">
                    {candidates.filter(c => c.stage === 'done').length}
                  </span>{' '}
                  位候选人已完成评分 ·{' '}
                  <span className="font-medium text-brand-600">{jdStructured?.role_title}</span>
                  {' · '}{theme.title || THEME_NAMES[theme.preset]}
                </div>
                <div className="flex flex-wrap gap-3">
                  {historySaved && <button className="work-button" onClick={() => setTab('history')}>在看板查看</button>}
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
            {!historySaved && <p role="status" className="work-page py-2 text-amber-900 text-sm">这批报告暂未写入历史。开始新一轮前，可先下载需要的报告。</p>}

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
