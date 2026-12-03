import { createContext, useCallback, useContext, useRef, useState, type ReactNode } from 'react'
import { isAxiosError } from 'axios'
import { api, parseJD, type FeishuJobDraft } from '../api/client'

export type ParsedJob = Awaited<ReturnType<typeof parseJD>>
type Input = { text: string; filename?: string }
export type JobTask = Input & {
  id: string
  state: '解析中' | '待审查' | '解析失败' | '已保存'
  result?: ParsedJob
  error?: string
  visited?: boolean
  savedName?: string
  draft?: FeishuJobDraft
}
type BatchItem = { index: number; result: ParsedJob | null; error: string | null }
type Board = { tasks: JobTask[]; current: string; message: string }
type Actions = {
  submit: (inputs: Input[], batch?: boolean) => void
  review: (id: string) => void
  later: () => void
  stageDraft: (draft: FeishuJobDraft, open: boolean) => void
  saved: (id: string, name: string) => void
  retry: (task: JobTask) => void
  dismiss: () => void
}
const Context = createContext<(Board & Actions) | null>(null)
export function useJobTasks() {
  const board = useContext(Context)
  if (!board) throw new Error('Missing job task provider')
  return board
}
function title(t: JobTask) {
  return t.savedName || t.result?.structured.role_title || t.filename || t.text.trim().split('\n')[0].slice(0, 40)
}
function safeToOpen() {
  return !document.hidden && !document.querySelector('dialog[open], #analysis-task-panel') &&
    !document.activeElement?.matches('input, textarea, select, [contenteditable="true"]') &&
    document.querySelector('nav[aria-label="工作台"] [aria-current="page"]')?.textContent !== '设置'
}

export function JobParseProvider({ children }: { children: ReactNode }) {
  const [board, set] = useState<Board>({ tasks: [], current: '', message: '' })
  const inFlight = useRef(new Set<string>())
  const stageDraft = useCallback((draft: FeishuJobDraft, open: boolean) => {
    const task: JobTask = {
      id: draft.id, text: draft.original_text, result: draft.parsed ?? undefined,
      state: { parsing: '解析中', review: '待审查', failed: '解析失败', saved: '已保存' }[draft.status] as JobTask['state'],
      error: draft.error ?? undefined, savedName: draft.saved_job_name ?? undefined, draft,
    }
    set(prev => ({
      ...prev,
      tasks: [...prev.tasks.filter(item => item.id !== task.id), task],
      current: open && draft.status === 'review' ? task.id : prev.current === task.id ? '' : prev.current,
    }))
  }, [])
  async function run(group: JobTask[], batch: boolean) {
    if (group.some(task => inFlight.current.has(task.id))) return
    group.forEach(task => inFlight.current.add(task.id))
    let results: BatchItem[]
    try {
      results = batch ? (await api.post<{ results: BatchItem[] }>('/api/jobs/parse/batch', {
        jobs: group.map(task => ({ jd_text: task.text })),
      })).data.results : [{ index: 0, result: await parseJD(group[0].text), error: null }]
    } catch (error) {
      const detail = isAxiosError(error) ? error.response?.data?.detail : undefined
      results = group.map((_, index) => ({ index, result: null, error: typeof detail === 'string' ? detail : '岗位解析失败，原文已保留，请重试。' }))
    } finally {
      group.forEach(task => inFlight.current.delete(task.id))
    }
    const auto = group.length === 1 && safeToOpen()
    const updates = new Map(results.map(item => [group[item.index]?.id, item]))
    set(prev => {
      const tasks = prev.tasks.map((task): JobTask => {
        if (!group.some(item => item.id === task.id)) return task
        const answer = updates.get(task.id)
        return answer?.result ? { ...task, result: answer.result, state: '待审查' } :
          { ...task, state: '解析失败', error: answer?.error || '没有收到岗位解析结果。' }
      })
      const ready = tasks.filter(t => t.state === '待审查')
      const open = auto && !prev.current && ready.length === 1 && ready[0].id === group[0].id
      return { tasks: open ? tasks.map(t => t.id === group[0].id ? { ...t, visited: true } : t) : tasks,
        current: open ? group[0].id : prev.current, message: '' }
    })
  }
  const actions: Actions = {
    submit(inputs, batch = false) {
      const group = inputs.map(input => ({ ...input, text: input.text.trim(), id: crypto.randomUUID(), state: '解析中' as const }))
      set(prev => ({ ...prev, tasks: [...prev.tasks, ...group], message: '已提交 ' + group.length + ' 个岗位，可继续使用工作台。' }))
      void run(group, batch)
    },
    review(id) { set(prev => ({ ...prev, current: id, tasks: prev.tasks.map(t => t.id === id ? { ...t, visited: true } : t) })) },
    later() { set(prev => ({ ...prev, current: '' })) },
    stageDraft,
    saved(id, name) { set(prev => ({ tasks: prev.tasks.map(t => t.id === id ? { ...t, savedName: name, state: '已保存' } : t),
      current: '', message: prev.tasks.find(t => t.id === id)?.draft ? '' : '岗位「' + name + '」已保存。' })) },
    retry(task) {
      if (task.state !== '解析失败' || inFlight.current.has(task.id)) return
      set(prev => ({ ...prev, tasks: prev.tasks.map(t => t.id === task.id ? { ...t, state: '解析中', error: undefined } : t) }))
      void run([task], false)
    },
    dismiss() { set(prev => ({ ...prev, message: '' })) },
  }
  return <Context.Provider value={{ ...board, ...actions }}>{children}
    <div className="fixed bottom-4 right-4 z-30 max-w-md"><JobTaskNotice /></div>
  </Context.Provider>
}

export function JobTaskNotice({ inDialog = false }: { inDialog?: boolean }) {
  const board = useJobTasks()
  const ready = board.tasks.filter(t => !t.draft && t.state === '待审查')
  const failed = board.tasks.find(t => !t.draft && t.state === '解析失败')
  if (board.current || (!ready.length && !failed && (inDialog || !board.message))) return null
  return <div className="work-alert work-alert-info flex-wrap items-center bg-blue-50 shadow-sm" role="status">
    {ready.length > 0 ? <><span>{ready.length === 1 ? title(ready[0]) : ready.length + ' 个岗位'}解析完成，等待审查。</span>
      <button className="work-button" onClick={() => board.review(ready[0].id)}>去审查</button></> :
      failed ? <><span>{title(failed)} · {failed.error}</span><button className="work-button" onClick={() => board.retry(failed)}>重试解析</button></> :
      <><span>{board.message}</span><button type="button" aria-label="收起岗位提示" onClick={board.dismiss}>×</button></>}
  </div>
}

export function JobTaskRows({ onSelect }: { onSelect: () => void }) {
  const board = useJobTasks()
  if (!board.tasks.length) return null
  return <section className="mt-3"><h3 className="text-sm font-semibold">岗位解析任务</h3>
    <ul className="mt-2 space-y-2">{[...board.tasks].reverse().map(t => <li key={t.id} className="rounded-lg border p-3 text-sm">
      <div className="flex items-center justify-between gap-2"><strong>{title(t)}</strong><span>{t.state}</span></div>
      {t.error && <p className="work-muted">{t.error}</p>}
      {t.state === '待审查' && <button className="work-button mt-2" onClick={() => { onSelect(); board.review(t.id) }}>去审查</button>}
      {t.state === '解析失败' && <button className="work-button mt-2" onClick={() => board.retry(t)}>重新解析</button>}
    </li>)}</ul>
  </section>
}
