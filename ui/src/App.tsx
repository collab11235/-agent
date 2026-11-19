import { useEffect, useState } from 'react'
import { CheckCircle, Loader2 } from 'lucide-react'
import { Header } from './components/Header'
import { JobDescriptionForm } from './components/JobDescriptionForm'
import { ResumeUpload } from './components/ResumeUpload'
import { AnalysisTasks } from './components/AnalysisTasks'
import { Settings } from './components/Settings'
import { HistoryDashboard } from './components/HistoryDashboard'
import { getSavedJob, listSavedJobs } from './api/client'
import type {
  JDStructured,
  ScoringSchema,
  SavedJobSummary,
} from './types'

export default function App() {
  const [step, setStep] = useState<'jd' | 'upload'>('jd')
  const [tab, setTab] = useState<'resume' | 'job' | 'history' | 'settings'>('resume')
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
  const [historyTarget, setHistoryTarget] = useState({ batch: '', revision: 0 })
  const [taskPanelOpen, setTaskPanelOpen] = useState(false)

  useEffect(() => {
    if (tab === 'resume') void listSavedJobs().then(setSaved).catch(() => setLoadError('岗位列表暂不可用。'))
  }, [tab])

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
    setHistoryTarget(current => ({ batch, revision: current.revision + 1 }))
    setTaskPanelOpen(false)
    setTab('history')
  }

  return (
    <div className="min-h-screen flex flex-col bg-gray-50">
      <Header />
      <nav aria-label="工作台" className="border-b bg-white">
        <div className="max-w-6xl mx-auto flex flex-wrap gap-4 sm:gap-7 px-4 sm:px-6">
          {([['resume', '分析工作台'], ['job', '岗位解析'], ['history', '历史看板'], ['settings', '设置']] as const).map(([key, label]) =>
            <button key={key} type="button" aria-current={tab === key ? 'page' : undefined}
              onClick={() => key === 'history' ? openHistory() : setTab(key)}
              className={`border-b-[3px] py-3 text-sm font-semibold whitespace-nowrap transition-colors disabled:opacity-50 ${tab === key ? 'border-brand-600 text-brand-700' : 'border-transparent text-slate-600 hover:text-brand-700'}`}>{label}</button>)}
          <AnalysisTasks open={taskPanelOpen} onOpenChange={setTaskPanelOpen} uploadProgress={uploadProgress}
            submissionId={submission?.id} onView={openHistory} />

        </div>
      </nav>

      <main className="flex-1">
        {import.meta.env.VITE_HOPEWISE_REMOTE_PREVIEW && <div className="mx-auto max-w-6xl px-4 sm:px-6 pt-4">
          <p role="status" className="rounded-lg bg-blue-50 px-3 py-2 text-sm text-blue-900">本地预览 · 岗位、主题等配置从服务器只读加载。正式数据写入已停用。</p>
        </div>}
        {import.meta.env.VITE_HOPEWISE_SANDBOX && <div className="mx-auto max-w-6xl px-4 sm:px-6 pt-4">
          <p role="status" className="rounded-lg bg-emerald-50 px-3 py-2 text-sm text-emerald-900">可写测试版 · 岗位、主题和分析历史保存在服务器测试库。</p>
        </div>}
        {tab === 'resume' && <section className="work-page pb-4">
          <h1 className="work-title">分析工作台</h1>
          <p className="work-muted mt-1">选择岗位，上传简历并查看分析结果。</p>
          {submission && <div role="status" className="work-alert work-alert-success mt-4 flex-wrap items-center">
            <CheckCircle aria-hidden="true" className="size-5 shrink-0 text-emerald-600" />
            <strong>已提交 {submission.total} 份简历，正在分析中</strong>
            {submission.skipped.length > 0 && <span>上传时跳过 {submission.skipped.length} 份（{submission.skipped.join('、')}）</span>}
            <span className="text-emerald-800">分析完成后点击「查看结果」跳转历史看板。</span>
            <span className="flex flex-wrap gap-2">
              <button type="button" className="work-button" onClick={() => setTaskPanelOpen(true)}>查看任务</button>
              <button type="button" className="work-button" onClick={() => openHistory(submission.id)}>前往历史看板等待</button>
              <button type="button" className="work-button" disabled={uploadProgress !== null} onClick={() => {
                setSubmission(null)
                resetSearchState()
              }}>继续提交</button>
            </span>
          </div>}
        </section>}
        {uploadError && tab !== 'resume' && <div className="work-page py-2"><p role="alert" className="work-alert work-alert-error">{uploadError}</p></div>}
        {tab === 'history' && <HistoryDashboard key={historyTarget.revision} initialBatch={historyTarget.batch} />}
        {tab === 'settings' && <Settings />}
        <div hidden={tab !== 'job'}>
          <JobDescriptionForm
            onParsed={handleJDParsed}
            onProceed={handleProceedToUpload}
          />
        </div>
        {tab === 'resume' && (
          <section className="work-page py-0">
            <div className="work-card space-y-3">
              <div className="flex justify-between items-center gap-3"><h2 className="work-heading">本次分析</h2>
                <button type="button" onClick={() => setTab('job')} className="work-button">管理岗位</button>
              </div>
              <div className="grid sm:grid-cols-2 gap-3">
              <label className="block text-sm font-semibold">输入或选择岗位描述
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
              {!jdStructured && !loadingJob && <p className="work-muted">选择已保存的岗位，或在「岗位解析」新建后继续。</p>}
            </div>
          </section>
        )}

        {step === 'upload' && jdStructured && scoringSchema && (
          <div hidden={tab !== 'resume'}>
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
              setTaskPanelOpen(true)
            }}
            onUploadFailed={setUploadError}
          />
          </div>
        )}
      </main>

      {/* Footer */}
      <footer className="border-t border-gray-200 bg-white py-3">
        <div className="max-w-6xl mx-auto px-4 sm:px-6 flex items-center justify-between text-xs text-gray-400">
          <span>简历分析 Agent</span>
        </div>
      </footer>
    </div>
  )
}
