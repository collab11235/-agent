import { useEffect, useRef, useState } from 'react'
import { ListTodo, Loader2, X } from 'lucide-react'
import { listAnalysisTasks, retryAnalysisTask, type AnalysisTask } from '../api/client'

interface Props {
  open: boolean
  onOpenChange: (open: boolean) => void
  uploadProgress: number | null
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

export function AnalysisTasks({ open, onOpenChange, uploadProgress, submissionId, onView }: Props) {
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
        if (ready.length) setNotifications(current => [...current, ...ready])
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
  }, [])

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

  const pending = tasks.filter(active)
  const recent = tasks.filter(task => !active(task))
  const notification = notifications[0]
  const uploadLabel = uploadProgress === null ? '' : uploadProgress < 100 ? `上传 ${uploadProgress}%` : '正在入队'

  return <div className="ml-auto flex items-center">
    <button type="button" className="work-button gap-2" aria-expanded={open} aria-controls="analysis-task-panel"
      onClick={() => onOpenChange(!open)}>
      <ListTodo size={17} aria-hidden="true" />
      分析任务
      {(uploadLabel || pending.length > 0) &&
        <span className="rounded-full bg-blue-100 px-2 text-xs text-blue-900">{uploadLabel || `${pending.length} 批进行中`}</span>}
    </button>

    {open && <section id="analysis-task-panel" aria-label="分析任务" className="fixed right-3 top-24 z-40 max-h-[75vh] w-[min(28rem,calc(100vw-1.5rem))] overflow-y-auto rounded-xl border border-slate-200 bg-white p-4 shadow-xl"
      onKeyDown={event => { if (event.key === 'Escape') onOpenChange(false) }}>
      <div className="flex items-center justify-between gap-2">
        <h2 className="work-heading">分析任务</h2>
        <button type="button" className="work-button" aria-label="关闭分析任务" onClick={() => onOpenChange(false)}><X size={16} /></button>
      </div>
      {uploadLabel && <p className="work-alert work-alert-info mt-3">{uploadLabel} · 上传完成前请保留本页面。</p>}
      {error && <p role="alert" className="work-alert work-alert-error mt-3">{error}</p>}
      {!loaded && !error && <p role="status" className="mt-4 work-muted flex items-center gap-1.5"><Loader2 aria-hidden="true" className="size-4 animate-spin text-brand-500" />正在加载任务…</p>}
      {loaded && !tasks.length && !error && !uploadLabel && <p className="mt-4 work-muted">暂无分析任务</p>}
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
            <div className="mt-2 flex flex-wrap items-center justify-between gap-2">
              <span className="text-slate-600">{task.detail || (task.status === 'done' ? summary(task) : `${task.total} 份简历`)}</span>
              {task.status === 'done' && <button type="button" className="work-button" onClick={() => onView(task.id)}>查看结果</button>}
              {(task.status === 'failed' || task.status === 'interrupted') && <button type="button" className="work-button"
                disabled={Boolean(retrying)} onClick={() => void retry(task.id)}>重新排队</button>}
            </div>
          </li>)}</ul>
        </div>)}
    </section>}

    {notification && <aside role="status" className={`animate-fade-in fixed bottom-4 right-3 z-50 w-[min(24rem,calc(100vw-1.5rem))] rounded-xl border border-slate-200 border-l-4 bg-white p-4 text-sm shadow-xl ${notification.status === 'done' && !notification.failed ? 'border-l-emerald-500' : 'border-l-amber-500'}`}>
      <div className="flex items-start justify-between gap-2">
        <strong>{notification.job_name} · {label(notification)}</strong>
        <button type="button" aria-label="关闭任务提醒" className="text-slate-600" onClick={() => dismiss(notification.id)}><X size={17} /></button>
      </div>
      <p className="mt-1 text-slate-600">{notification.detail || summary(notification)}</p>
      <button type="button" className="work-button mt-3" onClick={() => {
        dismiss(notification.id)
        if (notification.status === 'done') onView(notification.id)
        else onOpenChange(true)
      }}>{notification.status === 'done' ? '查看结果' : '查看任务'}</button>
    </aside>}
  </div>
}
