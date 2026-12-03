import { useCallback, useEffect, useState } from 'react'
import { isAxiosError } from 'axios'
import { CheckCircle, Loader2, LayoutDashboard, BriefcaseBusiness, History, Settings as SettingsIcon, Upload } from 'lucide-react'
import { RecentCandidates } from './components/WorkbenchOverview'
import { Header } from './components/Header'
import { JobDescriptionForm } from './components/JobDescriptionForm'
import { ResumeUpload } from './components/ResumeUpload'
import { useJobTasks } from './components/JobParseTasks'
import { AnalysisTasks } from './components/AnalysisTasks'
import { Settings } from './components/Settings'
import { HistoryDashboard } from './components/HistoryDashboard'
import { feishuDraftLogin, getFeishuJobDraft, getSavedJob, listSavedJobs } from './api/client'
import type {
  JDStructured,
  ScoringSchema,
  SavedJobSummary,
} from './types'

const locationParams = new URLSearchParams(window.location.search)
const uuid = /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i
const requestedBatch = locationParams.get('historyBatch') ?? ''
const requestedDraft = locationParams.get('jobDraft')
const initialHistoryBatch = uuid.test(requestedBatch) ? requestedBatch.toLowerCase() : ''

export default function App() {
  return requestedDraft === null ? <WorkbenchApp /> : <LinkedJobReview id={requestedDraft.toLowerCase()} />
}

function LinkedJobReview({ id }: { id: string }) {
  const { tasks, review, stageDraft } = useJobTasks()
  const [attempt, setAttempt] = useState(0)
  const [problem, setProblem] = useState<{ text: string; login?: boolean }>()
  const task = tasks.find(item => item.id === id)
  useEffect(() => {
    if (!uuid.test(id)) {
      setProblem({ text: '岗位草稿链接无效，请从原飞书卡片重新打开。' })
      return
    }
    const controller = new AbortController()
    setProblem(undefined)
    void getFeishuJobDraft(id, controller.signal).then(draft => {
      if (!controller.signal.aborted) stageDraft(draft, true)
    }).catch(err => {
      if (controller.signal.aborted) return
      if (isAxiosError(err) && err.response?.status === 401) {
        setProblem({ text: '请使用发起岗位解析的飞书账号登录。', login: true })
      } else {
        const detail = isAxiosError(err) ? err.response?.data?.detail : undefined
        setProblem({ text: typeof detail === 'string' ? detail : '岗位草稿暂时无法加载，请重试。' })
      }
    })
    return () => controller.abort()
  }, [id, attempt, stageDraft])

  return <div className="min-h-screen bg-gray-50">
    <Header showStatus={false} />
    <main className="work-page">
      <h1 className="work-title">岗位解析审查</h1>
      <section className="work-card mt-4 space-y-3" aria-live="polite">
        {problem ? <>
          <p role="alert">{problem.text}</p>
          {problem.login ? <a className="work-button work-primary" href={feishuDraftLogin(id)} referrerPolicy="no-referrer">登录飞书</a> :
            uuid.test(id) && <button type="button" className="work-button" onClick={() => setAttempt(n => n + 1)}>重新加载</button>}
        </> : !task ? <p>正在加载岗位草稿…</p> :
          task.state === '已保存' ? <p>岗位「{task.savedName}」已保存。请返回飞书继续。</p> :
          task.state === '解析失败' ? <p>{task.error || '岗位解析失败。'} 请返回飞书重试解析。</p> :
          task.state === '解析中' ? <>
            <p>岗位正在解析。</p>
            <button type="button" className="work-button" onClick={() => setAttempt(n => n + 1)}>刷新进度</button>
          </> : <>
            <p>岗位「{task.result?.structured.role_title}」待审查。</p>
            <button type="button" className="work-button" onClick={() => review(task.id)}>继续审查</button>
          </>}
      </section>
      <JobDescriptionForm draftOnly onParsed={() => {}} onProceed={() => {}} />
    </main>
  </div>
}

function WorkbenchApp() {
  const savedJobRevision = useJobTasks().tasks.filter(task => task.state === '已保存').length
  const [newJobRequest, setNewJobRequest] = useState(0)
  const [summaryRevision, setSummaryRevision] = useState(0)
  const [completedBatch, setCompletedBatch] = useState('')
  const batchCompleted = useCallback((id: string) => {
    setCompletedBatch(id)
    setSummaryRevision(n => n + 1)
  }, [])
  const refreshOverview = useCallback(() => setSummaryRevision(n => n + 1), [])
  const [step, setStep] = useState<'jd' | 'upload'>('jd')
  const [tab, setTab] = useState<'resume' | 'job' | 'history' | 'settings'>(initialHistoryBatch ? 'history' : 'resume')
  const [saved, setSaved] = useState<SavedJobSummary[]>([])
  const [jobFocus, setJobFocus] = useState('')
  const [jobHardGates, setJobHardGates] = useState<string[]>([])
  const [overrideHardGates, setOverrideHardGates] = useState(false)
  const [savedJobName, setSavedJobName] = useState('')
  const [loadError, setLoadError] = useState('')
  const [loadingJob, setLoadingJob] = useState(false)
  const [jdText, setJdText] = useState('')
  const [jdStructured, setJdStructured] = useState<JDStructured | null>(null)
  const [scoringSchema, setScoringSchema] = useState<ScoringSchema | null>(null)
  const [uploadProgress, setUploadProgress] = useState<number | null>(null)
  const [submission, setSubmission] = useState<{ id: string; total: number; skipped: string[] } | null>(null)
  const [uploadError, setUploadError] = useState('')
  const [historyTarget, setHistoryTarget] = useState({ batch: initialHistoryBatch, revision: 0 })
  const [taskPanelOpen, setTaskPanelOpen] = useState(false)

  useEffect(() => {
    if (tab === 'resume') void listSavedJobs().then(setSaved).catch(() => setLoadError('岗位列表暂不可用。'))
  }, [tab, savedJobRevision])

  const handleJDParsed = (text: string, structured: JDStructured, schema: ScoringSchema, name = '', focus = '', gates: string[] = [], override = false) => {
    setJdText(text)
    setJdStructured(structured)
    setScoringSchema(schema)
    setSavedJobName(name)
    setJobFocus(focus)
    setJobHardGates(gates)
    setOverrideHardGates(override)
    // Do NOT auto-advance — user reviews schema and clicks "Proceed"
  }

  const handleProceedToUpload = (
    editedSchema: ScoringSchema,
  ) => {
    setScoringSchema(editedSchema)
    setTab('resume')
    setStep('upload')
  }

  const resetSearchState = () => {
    setStep('jd')
    setJdText('')
    setJdStructured(null)
    setScoringSchema(null)
    setSavedJobName('')
    setJobFocus('')
    setJobHardGates([])
    setOverrideHardGates(false)
  }

  function openHistory(batch = '') {
    if (batch === completedBatch) setCompletedBatch('')
    setHistoryTarget(current => ({ batch, revision: current.revision + 1 }))
    setTaskPanelOpen(false)
    setTab('history')
  }

  return (
    <div className="min-h-screen flex flex-col bg-gray-50">
      <Header>
        <AnalysisTasks open={taskPanelOpen} onOpenChange={setTaskPanelOpen} uploadProgress={uploadProgress}
            submissionId={submission?.id} onView={openHistory} onBatchCompleted={batchCompleted} />
      </Header>
      <div className="desk-layout flex-1">
      <nav aria-label="工作台" className="desk-rail border-b bg-white">
        <div className="desk-menu">
          {([['resume', '分析工作台', LayoutDashboard], ['job', '岗位解析', BriefcaseBusiness], ['history', '历史看板', History], ['settings', '设置', SettingsIcon]] as const).map(([key, label, Icon]) =>
            <button key={key} type="button" aria-current={tab === key ? 'page' : undefined}
              onClick={() => { if (key === 'history') openHistory(); else setTab(key) }}
              className="desk-nav-item"><Icon size={18} aria-hidden="true" />{label}</button>)}


        </div>
      </nav>

      <main className="min-w-0">
        {import.meta.env.VITE_HOPEWISE_REMOTE_PREVIEW && <div className="mx-auto max-w-6xl px-4 sm:px-6 pt-4">
          <p role="status" className="rounded-lg bg-blue-50 px-3 py-2 text-sm text-blue-900">本地预览 · 岗位、主题等配置从服务器只读加载。正式数据写入已停用。</p>
        </div>}
        {import.meta.env.VITE_HOPEWISE_SANDBOX && <div className="mx-auto max-w-6xl px-4 sm:px-6 pt-4">
          <p role="status" className="rounded-lg bg-emerald-50 px-3 py-2 text-sm text-emerald-900">可写测试版 · 岗位、主题和分析历史保存在服务器测试库。</p>
        </div>}
        {tab === 'resume' && <section className="work-page pb-4">
          <h1 className="work-title">分析工作台</h1>
          <p className="work-muted mt-1">选择岗位并提交简历，或继续处理上一轮分析留下的反馈。</p>
          {submission && <div role="status" className="work-alert work-alert-success mt-4 flex-wrap items-center">
            <CheckCircle aria-hidden="true" className="size-5 shrink-0 text-emerald-600" />
            <strong>已提交 {submission.total} 份简历</strong>
            {submission.skipped.length > 0 && <span>上传时跳过 {submission.skipped.length} 份（{submission.skipped.join('、')}）</span>}
          </div>}
        </section>}
        {uploadError && tab !== 'resume' && <div className="work-page py-2"><p role="alert" className="work-alert work-alert-error">{uploadError}</p></div>}
        {tab === 'history' && completedBatch && <div className="work-page pb-0"><div role="status" className="work-alert work-alert-info justify-between items-center">
          <span>批次 {completedBatch.slice(0, 8)} 已完成。候选人名单已请求同步，当前筛选继续生效。</span>
          <button className="work-button" onClick={() => openHistory(completedBatch)}>查看本批结果</button>
        </div></div>}
        {tab === 'history' && <HistoryDashboard key={historyTarget.revision} initialBatch={historyTarget.batch} revision={summaryRevision} />}
        {tab === 'settings' && <Settings />}
        <div hidden={tab !== 'job'}>
          <JobDescriptionForm newJobRequest={newJobRequest}
            onParsed={handleJDParsed}
            onProceed={handleProceedToUpload}
          />
        </div>
        <div hidden={tab !== 'resume'}>
          <div className="work-page space-y-4 pt-0">
            <div>
              <section className="work-card space-y-3">
                <div className="desk-card-heading flex justify-between items-center gap-3"><h2 className="work-heading">发起简历分析</h2>
                  <button type="button" onClick={() => { setTab('job'); setNewJobRequest(n => n + 1) }} className="desk-link">＋ 新建岗位</button>
                </div>
                <div>
                <label className="block text-sm font-semibold">选择已保存岗位
                  <select className="work-input mt-1 block w-full"
                    value={savedJobName} disabled={loadingJob || uploadProgress !== null}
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
                        handleJDParsed(job.jd_text, job.structured, job.scoring_schema, job.name, job.interview_focus, job.hard_gates)
                        setStep('upload')
                      } catch { setLoadError('加载岗位失败，请重试。') }
                      finally { setLoadingJob(false) }
                    }}>
                    <option value="">选择已保存岗位</option>
                    {saved.map(job => <option key={job.name} value={job.name}>{job.name}</option>)}
                  </select>
                </label>
                </div>
                {loadingJob && <p role="status" className="work-muted flex items-center gap-1.5"><Loader2 aria-hidden="true" className="size-4 animate-spin text-brand-500" />正在加载岗位…</p>}
                {loadError && <p role="alert" className="work-alert work-alert-error">{loadError}</p>}
                {jdStructured && <p className="work-muted">{savedJobName ? '复用已保存解析 · ' : ''}{jdStructured.role_title} · {scoringSchema?.dimensions.length} 个评分维度</p>}
                {step === 'upload' && jdStructured && scoringSchema ? (
                    <ResumeUpload
                      key={savedJobName || jdText}
                      jdText={jdText}
                      scoringSchema={scoringSchema}
                      interviewFocus={jobFocus}
                      hardGates={jobHardGates}
                      overrideHardGates={overrideHardGates}
                      savedJobName={savedJobName}
                      onBack={() => setTab('job')}
                      uploading={uploadProgress !== null}
                      onUploadProgress={progress => {
                        if (progress === 0) setUploadError('')
                        setUploadProgress(progress)
                      }}
                      onProcessingStarted={(id, total, skipped) => {
                        setSubmission({ id, total, skipped })
                      }}
                      onUploadFailed={setUploadError}
                    />
                ) : <><div className="rounded-xl border border-dashed border-slate-300 bg-slate-50 p-5 text-center">
                  <Upload aria-hidden="true" size={26} className="mx-auto mb-1 text-slate-400" />
                  <strong className="text-sm">简历文件</strong><p className="work-muted">选好岗位后，即可添加 PDF 或 DOCX 简历。</p>
                </div>
                <div className="flex items-center justify-between"><span className="work-muted">尚未选择简历</span>
                  <button type="button" className="work-button work-primary" disabled>提交分析</button></div>
                </>}
              </section>
            </div>
            {tab === 'resume' && <RecentCandidates revision={summaryRevision} onHistory={() => openHistory()} onReviewClosed={refreshOverview} />}
          </div>
        </div>
      </main>
      </div>

      {/* Footer */}
      <footer className="border-t border-gray-200 bg-white py-3">
        <div className="max-w-6xl mx-auto px-4 sm:px-6 flex items-center justify-between text-xs text-gray-400">
          <span>简历分析 Agent</span>
        </div>
      </footer>
    </div>
  )
}
