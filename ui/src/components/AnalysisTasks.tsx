import { useEffect, useRef, useState } from 'react'
import { ListTodo, Loader2, X } from 'lucide-react'
import { listAnalysisTasks, retryAnalysisTask, type AnalysisTask } from '../api/client'

import { JobTaskRows, useJobTasks } from './JobParseTasks'
import { InterviewTaskRows, taskActive, useInterviewTasks } from './InterviewTasks'

interface Props {
  open: boolean
  onOpenChange: (open: boolean) => void
  uploadProgress: number | null
  onBatchCompleted: (batchId: string) => void
  submissionId?: string
  onView: (batchId: string) => void
}

const active = (task: AnalysisTask) => task.status === 'queued' || task.status === 'running'

function label(task: AnalysisTask) {
  switch (task.status) {
    case 'queued': return `排队第 ${task.position ?? 1}`
    case 'running': return `分析中 · ${task.completed + task.failed + task.skipped}/${task.total}`
    case 'done': return task.failed ? '已完成，有异常' : '已完成'
    case 'failed': return '分析失败'
    case 'interrupted': return '分析中断'
  }
}

function summary(task: AnalysisTask) {
  const parts = [`${task.completed} 份已分析`]
  if (task.failed) parts.push(`${task.failed} 份异常`)
  if (task.skipped || task.upload_skipped.length) parts.push(`${task.skipped + task.upload_skipped.length} 份跳过`)
  return parts.join(' · ')
}

export function AnalysisTasks({ open, onOpenChange, uploadProgress, submissionId, onView, onBatchCompleted }: Props) {
  const interviews = useInterviewTasks()
  const activeInterviews = interviews.tasks.filter(taskActive).length
  const { tasks: jobs } = useJobTasks()
  const activeJobs = jobs.filter(job => job.state === '解析中').length
  const readyJobs = jobs.filter(job => job.state === '待审查').length
  const [tasks, setTasks] = useState<AnalysisTask[]>([])
  const [notifications, setNotifications] = useState<AnalysisTask[]>([])
  const [error, setError] = useState('')
  const [retrying, setRetrying] = useState('')
  const [loaded, setLoaded] = useState(false)
  const observed = useRef(new Map<string, AnalysisTask['status']>())
  const watched = useRef(new Set<string>())
  const initialized = useRef(false)
  const refresh = useRef<() => void>(() => {})

  useEffect(() => {
    let stopped = false
    let busy = false
    const load = async () => {
      if (busy) return
      busy = true
      try {
        const items = await listAnalysisTasks()
        if (stopped) return
        const ready: AnalysisTask[] = []
        for (const task of items) {
          const last = observed.current.get(task.id)
          if (!active(task) && task.status !== last &&
              (last !== undefined || initialized.current || watched.current.has(task.id))) {
            ready.push(task)
            watched.current.delete(task.id)
          }
        }
        initialized.current = true
        observed.current = new Map(items.map(task => [task.id, task.status]))
        setTasks(items)
        setError('')
        setLoaded(true)
        const finished = ready.find(task => task.status === 'done')
        if (finished) onBatchCompleted(finished.id)
        if (ready.length) setNotifications(current => [...ready, ...current].slice(0, 30))
      } catch {
        if (!stopped) setError('暂时无法获取任务，请稍后重试。')
      } finally {
        busy = false
      }
    }
    refresh.current = () => { void load() }
    refresh.current()
    const timer = window.setInterval(() => refresh.current(), 2500)
    return () => { stopped = true; window.clearInterval(timer) }
  }, [onBatchCompleted])

  useEffect(() => {
    if (submissionId) {
      watched.current.add(submissionId)
      refresh.current()
    }
  }, [submissionId])

  function dismiss(id: string) {
    setNotifications(current => current.filter(task => task.id !== id))
  }

  async function retry(id: string) {
    setRetrying(id)
    try {
      await retryAnalysisTask(id)
      observed.current.set(id, 'queued')
      dismiss(id)
      refresh.current()
    } catch {
      setError('任务未能重新排队，请刷新后重试。')
    } finally {
      setRetrying('')
    }
  }

  const panelRoot = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (!open) return
    function outside(event: PointerEvent) {
      if (!panelRoot.current?.contains(event.target as Node)) onOpenChange(false)
    }
    function escape(event: KeyboardEvent) {
      if (event.key === 'Escape') { onOpenChange(false); panelRoot.current?.querySelector('button')?.focus() }
    }
    document.addEventListener('pointerdown', outside)
    document.addEventListener('keydown', escape)
    return () => {
      document.removeEventListener('pointerdown', outside)
      document.removeEventListener('keydown', escape)
    }
  }, [open, onOpenChange])

  const pending = tasks.filter(active)
  const recent = tasks.filter(task => !active(task))
  const notification = notifications[0]
  const uploadLabel = uploadProgress === null ? '' : uploadProgress < 100 ? `上传 ${uploadProgress}%` : '正在入队'

  return <div ref={panelRoot} className="relative flex items-center text-slate-800">
    <button type="button" className="flex items-center gap-2 rounded-lg border border-slate-500 bg-slate-700 px-3 py-2 text-sm font-semibold text-white hover:bg-slate-600" aria-expanded={open} aria-controls="analysis-task-panel"
      onClick={() => onOpenChange(!open)}>
      <ListTodo size={17} aria-hidden="true" />
      分析任务
      {activeInterviews > 0 && <span className="text-xs">{activeInterviews} 个面试任务处理中</span>}
      {activeJobs > 0 && <span className="text-xs">{activeJobs} 个岗位解析中</span>}
      {readyJobs > 0 && <span className="text-xs">{readyJobs} 个岗位待审查</span>}
      {(uploadLabel || pending.length > 0) &&
        <span className="rounded-full bg-blue-100 px-2 text-xs text-blue-900">{uploadLabel || `${pending.length} 批进行中`}</span>}
      {!uploadLabel && !pending.length && notification && <span className="rounded-full bg-blue-100 px-2 text-xs text-blue-900">有新结果</span>}
    </button>

    {open && <section id="analysis-task-panel" aria-label="分析任务" className="absolute right-0 top-full mt-3 z-40 max-h-[75vh] w-[min(28rem,calc(100vw-1.5rem))] overflow-y-auto rounded-xl border border-slate-200 bg-white p-4 shadow-xl"
      onKeyDown={event => { if (event.key === 'Escape') onOpenChange(false) }}>
      <div className="flex items-center justify-between gap-2">
        <h2 className="work-heading">分析任务</h2>
        <button type="button" className="work-button" aria-label="关闭分析任务" onClick={() => onOpenChange(false)}><X size={16} /></button>
      </div>
      {uploadLabel && <p className="work-alert work-alert-info mt-3">{uploadLabel} · 上传完成前请保留本页面。</p>}
      {error && <p role="alert" className="work-alert work-alert-error mt-3">{error}</p>}
      {!loaded && !error && <p role="status" className="mt-4 work-muted flex items-center gap-1.5"><Loader2 aria-hidden="true" className="size-4 animate-spin text-brand-500" />正在加载任务…</p>}
      <JobTaskRows onSelect={() => onOpenChange(false)} />
      <InterviewTaskRows onSelect={() => onOpenChange(false)} />
      {loaded && !jobs.length && !tasks.length && !interviews.tasks.length && !error && !uploadLabel && <p className="mt-4 work-muted">暂无分析任务</p>}
      {[{ title: '进行中', items: [...pending].reverse() }, { title: '最近任务', items: recent }].map(group =>
        group.items.length > 0 && <div className="mt-4" key={group.title}>
          <h3 className="mb-2 text-xs font-semibold text-slate-500">{group.title}</h3>
          <ul className="space-y-2">{group.items.map(task => <li key={task.id} className="rounded-lg border border-slate-200 p-3 text-sm transition-colors hover:border-slate-300">
            <div className="flex flex-wrap items-baseline justify-between gap-2">
              <strong className="break-words text-slate-900">{task.job_name}</strong>
              <span className={`inline-flex items-center gap-1.5 ${task.status === 'done' && !task.failed ? 'text-emerald-700' : active(task) ? 'text-blue-800' : 'text-amber-800'}`}>
                <span aria-hidden="true" className={`size-1.5 rounded-full ${task.status === 'done' && !task.failed ? 'bg-emerald-500' : active(task) ? 'bg-blue-500 animate-pulse' : 'bg-amber-500'}`} />
                {label(task)}
              </span>
            </div>
            <p className="mt-1 text-xs text-slate-500">{task.archived_at ? '归档于' : '提交于'} {new Date(task.archived_at || task.created_at).toLocaleString('zh-CN')} · 批次 {task.id.slice(0, 8)}</p>
            <div className="mt-2 flex flex-wrap items-center justify-between gap-2">
              <span className="text-slate-600">{task.detail || (task.status === 'done' ? summary(task) : `${task.total} 份简历`)}</span>
              {task.status === 'done' && <button type="button" className="work-button" onClick={() => { dismiss(task.id); onView(task.id) }}>查看结果</button>}
              {(task.status === 'failed' || task.status === 'interrupted') && <button type="button" className="work-button"
                disabled={Boolean(retrying)} onClick={() => void retry(task.id)}>重新排队</button>}
            </div>
          </li>)}</ul>
        </div>)}
    </section>}


  </div>
}
