import { createContext, useCallback, useContext, useEffect, useRef, useState, type ReactNode } from 'react'
import { isAxiosError } from 'axios'
import { api } from '../api/client'
import type { InterviewExchange, InterviewRecord, TranscriptPreview } from '../types'

export type InterviewTask = {
  id: string
  batch_id: string
  candidate_id: string
  candidate_name: string
  kind: 'import' | 'review'
  status: 'queued' | 'running' | 'done' | 'published' | 'failed' | 'interrupted'
  phase: string
  completed: number
  total: number
  result: TranscriptPreview | InterviewRecord | null
  error: string
  retryable: boolean
  input: { text: string; revision: number; exchanges: InterviewExchange[] }
}
type Form = {
  exchanges?: InterviewExchange[]
  dirty?: boolean
  text?: string
  unresolved?: string[]
  appliedImport?: string
  appliedReview?: string
}
type Board = {
  tasks: InterviewTask[]
  forms: Record<string, Form>
  selected: InterviewTask | null
  seen: Set<string>
  error: string
  submit: (batchId: string, candidateId: string, body: object) => Promise<InterviewTask>
  retry: (task: InterviewTask) => Promise<void>
  open: (task: InterviewTask) => void
  close: () => void
  markSeen: (id: string) => void
  saveForm: (key: string, patch: Form) => void
}
const Context = createContext<Board | null>(null)
export const interviewFormKey = (batchId: string, candidateId: string) => `${batchId}/${candidateId}`
export const taskActive = (task: InterviewTask) => task.status === 'queued' || task.status === 'running'

export function useInterviewTasks() {
  const value = useContext(Context)
  if (!value) throw new Error('Missing interview task provider')
  return value
}

export function taskLabel(task: InterviewTask) {
  if (task.status === 'published') return '已确认并同步报告'
  if (task.status === 'queued') return '等待后台处理'
  if (task.status === 'running') return task.phase + (task.kind === 'review' && task.total ? ` · ${task.completed}/${task.total}` : '')
  if (task.status === 'done') return task.kind === 'import' ? '识别完成，待查看' : '复评完成，待确认'
  return task.status === 'interrupted' ? '任务中断' : '处理失败'
}

function initialSeen() {
  try { return new Set<string>(JSON.parse(localStorage.getItem('interview-task-seen') || '[]')) }
  catch { return new Set<string>() }
}

export function InterviewTaskProvider({ children }: { children: ReactNode }) {
  const [tasks, setTasks] = useState<InterviewTask[]>([])
  const [forms, setForms] = useState<Record<string, Form>>({})
  const [selected, setSelected] = useState<InterviewTask | null>(null)
  const [seen, setSeen] = useState(initialSeen)
  const [error, setError] = useState('')
  const eligible = useRef(new Set<string>())
  const tracked = useRef(new Set<string>())
  const refresh = useRef<() => void>(() => {})
  const markSeen = useCallback((id: string) => {
    eligible.current.delete(id)
    setSeen(prior => {
      const next = new Set(prior).add(id)
      try { localStorage.setItem('interview-task-seen', JSON.stringify([...next].slice(-300))) } catch { /* In-memory acknowledgments remain usable. */ }
      return next
    })
  }, [])
  const saveForm = useCallback((key: string, patch: Form) => {
    setForms(prior => ({ ...prior, [key]: { ...prior[key], ...patch } }))
  }, [])

  useEffect(() => {
    let stopped = false
    let loading = false
    const load = async () => {
      if (loading) return
      loading = true
      try {
        const rows = (await api.get<{ tasks: InterviewTask[] }>('/api/interview-tasks')).data.tasks
        if (stopped) return
        rows.forEach(task => {
          if (taskActive(task)) tracked.current.add(task.id)
          else if (tracked.current.has(task.id)) eligible.current.add(task.id)
        })
        setTasks(rows)
        setError('')
      } catch {
        if (!stopped) setError('暂时无法读取面试后台任务。')
      } finally { loading = false }
    }
    refresh.current = () => { void load() }
    refresh.current()
    const timer = window.setInterval(() => refresh.current(), 1500)
    return () => { stopped = true; window.clearInterval(timer) }
  }, [])

  const open = useCallback((task: InterviewTask) => { markSeen(task.id); setSelected(task) }, [markSeen])
  useEffect(() => {
    const check = () => {
      if (selected || document.hidden || document.querySelector('dialog[open], #analysis-task-panel') ||
          document.activeElement?.matches('input,textarea,select,[contenteditable="true"]') ||
          document.querySelector('nav[aria-label="工作台"] [aria-current="page"]')?.textContent === '设置') return
      const ready = tasks.find(task => task.status === 'done' && eligible.current.has(task.id) && !seen.has(task.id))
      if (ready) open(ready)
    }
    const timer = window.setInterval(check, 750)
    return () => window.clearInterval(timer)
  }, [tasks, seen, selected, open])

  async function submit(batchId: string, candidateId: string, body: object) {
    const task = (await api.post<InterviewTask>(`/api/interview-tasks/${batchId}/${candidateId}`, {
      request_id: crypto.randomUUID(), ...body,
    })).data
    tracked.current.add(task.id)
    setTasks(prior => [task, ...prior.filter(row => row.id !== task.id)])
    refresh.current()
    return task
  }
  async function retry(task: InterviewTask) {
    const next = (await api.post<InterviewTask>(`/api/interview-tasks/${task.id}/retry`)).data
    tracked.current.add(next.id)
    setTasks(prior => prior.map(row => row.id === next.id ? next : row))
    refresh.current()
  }
  return <Context.Provider value={{ tasks, forms, selected, seen, error, submit, retry, open, close: () => setSelected(null), markSeen, saveForm }}>
    {children}
  </Context.Provider>
}

export function InterviewTaskRows({ onSelect }: { onSelect: () => void }) {
  const board = useInterviewTasks()
  const [error, setError] = useState('')
  if (!board.tasks.length && !board.error) return null
  return <section className="mt-4">
    <h3 className="mb-2 text-xs font-semibold text-slate-500">面试识别与复评任务</h3>
    {(error || board.error) && <p role="alert" className="work-alert work-alert-error">{error || board.error}</p>}
    <ul className="space-y-2">{board.tasks.map(task => <li key={task.id} className="rounded-lg border border-slate-200 p-3 text-sm">
      <div className="flex justify-between gap-2"><strong>{task.candidate_name}</strong><span>{task.kind === 'import' ? '识别问答' : '生成复评'}</span></div>
      <p className="mt-1 text-blue-800">{taskLabel(task)}</p>
      {task.error && <p className="mt-1 text-rose-700">{task.error}</p>}
      <div className="mt-2 flex gap-2">
        <button className="work-button" onClick={() => { board.open(task); onSelect() }}>{task.kind === 'import' ? '查看问答' : '查看复评'}</button>
        {['failed', 'interrupted'].includes(task.status) && task.retryable && <button className="work-button" onClick={() => {
          void board.retry(task).catch(failure => setError(isAxiosError(failure) && typeof failure.response?.data?.detail === 'string' ? failure.response.data.detail : '重试未提交，请稍后再试。'))
        }}>重试任务</button>}
      </div>
    </li>)}</ul>
  </section>
}

export function InterviewTaskNotice() {
  const board = useInterviewTasks()
  const tasks = board.tasks.filter(row => row.status !== 'published' && !taskActive(row) && !board.seen.has(row.id))
  if (!tasks.length || board.selected) return null
  return <section aria-label="面试任务完成提醒" className="interview-task-notices">
    {tasks.map(task => <div key={task.id} role="status" className="rounded-lg border border-blue-200 bg-blue-50 p-3 shadow-sm">
      <p className="break-words text-sm">{task.candidate_name} · {taskLabel(task)}</p>
      <div className="mt-2 flex flex-wrap gap-3">
        <button type="button" className="work-button" onClick={() => board.open(task)}>{task.kind === 'import' ? '查看问答' : '查看复评'}</button>
        <button type="button" className="work-button" onClick={() => board.markSeen(task.id)}>稍后查看</button>
      </div>
    </div>)}
  </section>
}
