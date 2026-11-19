import { isAxiosError } from 'axios'
import { Loader2 } from 'lucide-react'
import { useId, useRef, useState, type ChangeEvent } from 'react'
import { api, type parseJD } from '../api/client'
import { WorkbenchDialog } from './WorkbenchDialog'

export type ParsedJob = Awaited<ReturnType<typeof parseJD>>

type Entry = {
  id: number
  text: string
  filename?: string
  result?: ParsedJob
  error?: string
}

type BatchResult = {
  index: number
  result: ParsedJob | null
  error: string | null
}

const MAX_JOBS = 10
const MAX_LENGTH = 20_000

async function readTextFile(file: File) {
  const bytes = await file.arrayBuffer()
  try {
    return new TextDecoder('utf-8', { fatal: true }).decode(bytes)
  } catch {
    return new TextDecoder('gb18030', { fatal: true }).decode(bytes)
  }
}

export function JobBatchParser({ open, onClose, onSelect }: {
  open: boolean
  onClose: () => void
  onSelect: (text: string, result: ParsedJob) => void
}) {
  const [entries, setEntries] = useState<Entry[]>([{ id: 0, text: '' }])
  const [uploadErrors, setUploadErrors] = useState<string[]>([])
  const [requestError, setRequestError] = useState('')
  const [reading, setReading] = useState(false)
  const [parsing, setParsing] = useState(false)
  const nextId = useRef(1)
  const inputId = useId()
  if (!open) return null

  const busy = reading || parsing
  const pending = entries.filter(entry => entry.text.trim() && !entry.result)
  const ready = pending.filter(entry => [...entry.text.trim()].length <= MAX_LENGTH)

  async function upload(event: ChangeEvent<HTMLInputElement>) {
    const files = Array.from(event.target.files ?? [])
    event.target.value = ''
    if (!files.length) return

    setReading(true)
    setUploadErrors([])
    const kept = entries.filter(entry => entry.filename || entry.text.trim())
    const added: Entry[] = []
    const errors: string[] = []
    for (const file of files) {
      if (kept.length + added.length === MAX_JOBS) {
        errors.push(`本批最多添加 ${MAX_JOBS} 份岗位描述，剩余文件未导入。`)
        break
      }
      if (!/\.txt$/i.test(file.name)) {
        errors.push(`${file.name}：请选择 TXT 文件。`)
        continue
      }

      try {
        const text = await readTextFile(file)
        if (text.trim()) {
          added.push({ id: nextId.current++, filename: file.name, text })
        } else {
          errors.push(`${file.name}：文件内容为空。`)
        }
      } catch {
        errors.push(`${file.name}：无法读取，请将文件保存为 UTF-8 编码后重试。`)
      }
    }
    if (added.length) setEntries([...kept, ...added])
    setUploadErrors(errors)
    setReading(false)
  }

  async function parseBatch() {
    setParsing(true)
    setRequestError('')
    const submitted = ready
    try {
      const { data } = await api.post<{ results: BatchResult[] }>('/api/jobs/parse/batch', {
        jobs: submitted.map(entry => ({ jd_text: entry.text.trim() })),
      })
      const responses = new Map(data.results.map(item => [item.index, item]))
      const byId = new Map(submitted.map((entry, index) => [entry.id, responses.get(index)]))
      setEntries(current => current.map(entry => {
        if (!byId.has(entry.id)) return entry
        const item = byId.get(entry.id)
        return {
          ...entry,
          result: item?.result ?? undefined,
          error: item?.result ? undefined : item?.error || '未收到解析结果，请重试。',
        }
      }))
    } catch (error) {
      const detail = isAxiosError<{ detail?: unknown }>(error) ? error.response?.data?.detail : undefined
      setRequestError(typeof detail === 'string' ? detail : '批量解析失败，已保留岗位原文，请重试。')
    } finally {
      setParsing(false)
    }
  }

  return <WorkbenchDialog
    title="批量解析岗位"
    description="每份岗位描述单独填写，或一次选择多个 TXT 文件。解析后可逐份打开编辑。"
    onClose={onClose}
    busy={busy}
    wide
    footer={<>
      <button type="button" className="work-button" onClick={onClose} disabled={busy}>关闭</button>
      <button type="button" className="work-button work-primary" onClick={() => void parseBatch()} disabled={busy || !ready.length}>
        {parsing ? '正在解析…' : `解析待处理岗位${ready.length ? `（${ready.length} 份）` : ''}`}
      </button>
    </>}
  >
    <div className="space-y-4">
      <div className="flex flex-wrap items-end gap-3">
        <label className="block text-sm font-medium">
          导入 TXT 文件
          <input type="file" accept=".txt" multiple className="work-input mt-1 block max-w-full"
            disabled={busy} onChange={event => void upload(event)} />
        </label>
        <button type="button" className="work-button" disabled={busy || entries.length >= MAX_JOBS}
          onClick={() => setEntries([...entries, { id: nextId.current++, text: '' }])}>添加岗位描述</button>
      </div>
      <p className="work-muted">每批最多 {MAX_JOBS} 份，每份最多 20,000 字符。</p>
      {reading && <p role="status" className="work-muted flex items-center gap-1.5"><Loader2 aria-hidden="true" className="size-4 animate-spin text-brand-500" />正在读取文件…</p>}
      {parsing && <p role="status" className="work-muted flex items-center gap-1.5"><Loader2 aria-hidden="true" className="size-4 animate-spin text-brand-500" />正在解析 {ready.length} 份岗位描述…</p>}
      {uploadErrors.length > 0 && <ul role="alert" className="work-alert work-alert-error list-disc flex-col space-y-1 pl-8">
        {uploadErrors.map((error, index) => <li key={index}>{error}</li>)}
      </ul>}
      {requestError && <p role="alert" className="work-alert work-alert-error">{requestError}</p>}
      {entries.map((entry, index) => {
        const id = `${inputId}-${entry.id}`
        const length = [...entry.text.trim()].length
        const error = length > MAX_LENGTH ? '单个岗位描述最多 20,000 字符。' : entry.error
        return <section className="work-card space-y-2" key={entry.id}>
          <div className="flex items-center justify-between gap-3">
            <label htmlFor={id} className="min-w-0 break-all text-sm font-medium">
              岗位描述 {index + 1}{entry.filename && ` · ${entry.filename}`}
            </label>
            <button type="button" className="work-button shrink-0" disabled={busy || (entries.length === 1 && !entry.text && !entry.filename)}
              aria-label={`${entries.length === 1 ? '清空' : '移除'}岗位描述 ${index + 1}`}
              onClick={() => setEntries(entries.length === 1 ? [{ id: entry.id, text: '' }] : entries.filter(item => item.id !== entry.id))}>
              {entries.length === 1 ? '清空' : '移除'}
            </button>
          </div>
          <textarea id={id} className="work-input block w-full resize-y" rows={4} value={entry.text}
            aria-invalid={Boolean(error)} aria-describedby={`${id}-length${error ? ` ${id}-error` : ''}`} disabled={busy}
            onChange={event => {
              const value = event.target.value
              setEntries(current => current.map(item => item.id === entry.id
                ? { ...item, text: value, result: undefined, error: undefined }
                : item))
            }} />
          <p id={`${id}-length`} className="work-muted">{length.toLocaleString('zh-CN')} / 20,000 字符</p>
          {error && <p id={`${id}-error`} role="alert" className="text-sm text-red-700">{error}</p>}
          {entry.result && <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg bg-emerald-50 p-3">
            <p className="break-all text-sm text-emerald-800" role="status">解析成功 · {entry.result.structured.role_title}</p>
            <button type="button" className="work-button" disabled={busy} onClick={() => {
              if (entry.result) onSelect(entry.text, entry.result)
            }}>打开编辑</button>
          </div>}
        </section>
      })}
    </div>
  </WorkbenchDialog>
}
