import { useState } from 'react'
import { isAxiosError } from 'axios'
import { previewInterviewTranscript } from '../api/client'
import type { InterviewExchange, TranscriptPreview } from '../types'

const maxText = 30_000
const maxFile = 256 * 1024

function decodeTranscript(bytes: ArrayBuffer) {
  const prefix = new Uint8Array(bytes, 0, Math.min(2, bytes.byteLength))
  if (prefix[0] === 0xff && prefix[1] === 0xfe) return new TextDecoder('utf-16le', { fatal: true }).decode(bytes)
  if (prefix[0] === 0xfe && prefix[1] === 0xff) return new TextDecoder('utf-16be', { fatal: true }).decode(bytes)
  try {
    return new TextDecoder('utf-8', { fatal: true }).decode(bytes)
  } catch {
    return new TextDecoder('gb18030', { fatal: true }).decode(bytes)
  }
}

export function InterviewTranscriptImport({ batchId, candidateId, capacity, questionLabels, onImport, onBusyChange }: {
  batchId: string
  candidateId: string
  capacity: number
  questionLabels: Record<string, string>
  onImport: (exchanges: InterviewExchange[]) => number
  onBusyChange: (busy: boolean) => void
}) {
  const [text, setText] = useState('')
  const [preview, setPreview] = useState<TranscriptPreview | null>(null)
  const [selected, setSelected] = useState<number[]>([])
  const [notice, setNotice] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  function changeText(value: string) {
    setText(value)
    setPreview(null)
    setSelected([])
    setError('')
    setNotice('')
  }

  async function readFile(file: File) {
    setError('')
    if (!/\.txt$/i.test(file.name) || file.size > maxFile) {
      setError('请选择不超过 256 KiB 的 TXT 文件。')
      return
    }
    try {
      const content = decodeTranscript(await file.arrayBuffer())
      if (!content.trim() || content.includes('\0')) throw new Error('invalid text')
      if (content.length > maxText) {
        setError('文本超过 30,000 字符，请分段导入。')
        return
      }
      changeText(content)
      setNotice(`已读取 ${file.name}，可以开始识别。`)
    } catch {
      setError('无法读取该文本文件。请另存为 UTF-8 格式的 TXT 后重试。')
    }
  }

  async function detect(useModel: boolean) {
    setBusy(true)
    onBusyChange(true)
    setError('')
    setNotice('')
    try {
      const result = await previewInterviewTranscript(batchId, candidateId, text.trim(), useModel)
      const rows = result.exchanges.filter(row => row.kind === 'interviewer')
      setPreview({ ...result, exchanges: rows })
      setSelected(rows.flatMap((row, index) => row.answer.trim() ? [index] : []).slice(0, capacity))
    } catch (failure) {
      const detail = isAxiosError(failure) ? failure.response?.data?.detail : null
      setError(typeof detail === 'string' ? detail : '识别失败，请检查文本后重试。')
    } finally {
      setBusy(false)
      onBusyChange(false)
    }
  }

  function updateRow(index: number, changes: Partial<InterviewExchange>) {
    setPreview(current => current && ({
      ...current, exchanges: current.exchanges.map((row, position) =>
        position === index ? { ...row, ...changes } : row),
    }))
  }

  const pending = preview?.exchanges.filter((_, index) => selected.includes(index)) || []
  const canImport = pending.length > 0 && pending.length <= capacity && pending.every(row => row.question.trim())

  return <details open className="rounded-xl border border-blue-200 bg-blue-50/50 p-4">
    <summary className="cursor-pointer font-semibold text-blue-900">从对话导入问答</summary>
    <div className="mt-3 space-y-3">
      <label className="block text-sm font-medium">粘贴面试对话
        <textarea className="work-input mt-1 block w-full" value={text} rows={5} maxLength={maxText}
          placeholder={'面试官：你负责哪一步？\n候选人：我负责在发布异常时执行回滚。'}
          onChange={event => changeText(event.target.value)} />
      </label>
      <div className="flex flex-wrap items-center gap-3">
        <label className="work-button cursor-pointer">选择 TXT
          <input className="sr-only" type="file" accept=".txt,text/plain" aria-label="上传 TXT 面试对话"
            onChange={event => {
              const file = event.target.files?.[0]
              event.target.value = ''
              if (file) void readFile(file)
            }} />
        </label>
        <button type="button" className="work-button work-primary" disabled={!text.trim() || busy}
          onClick={() => void detect(false)}>{busy ? '正在识别…' : '识别问答并预览'}</button>
        {preview && (preview.method === 'rules' && (!preview.exchanges.length || preview.unresolved.length > 0)) &&
          <button type="button" className="work-button" disabled={busy} onClick={() => void detect(true)}>用模型补充识别</button>}
      </div>
      {preview && <>
        <p className="work-muted">识别到 {preview.exchanges.length} 组面试问答。核对问题和回答后，勾选要录入的行。</p>
        {preview.warning && <p role="status" className="text-sm text-amber-900">{preview.warning}</p>}
        {preview.unresolved.length > 0 && <details className="rounded-lg bg-amber-50 p-3">
          <summary className="cursor-pointer text-sm font-medium text-amber-900">待核对的原文（{preview.unresolved.length} 段）</summary>
          {preview.unresolved.map((value, index) => <blockquote key={index} className="mt-2 whitespace-pre-wrap text-sm">{value}</blockquote>)}
        </details>}
        {preview.exchanges.map((row, index) => <div key={index} className="space-y-2 rounded-xl border border-blue-100 bg-white p-3">
          <label className="flex items-center gap-2 text-sm font-semibold text-slate-800">
            <input type="checkbox" checked={selected.includes(index)}
              onChange={() => setSelected(current => current.includes(index)
                ? current.filter(item => item !== index) : [...current, index])} />录入问答 {index + 1}
          </label>
          <p className="work-muted">{row.matched_question ? `关联报告问题　${questionLabels[row.matched_question] || row.matched_question}` : '现场新增问题'}</p>
          <label className="block text-sm">提问
            <textarea className="work-input block w-full" value={row.question} maxLength={500} rows={2}
              onChange={event => updateRow(index, { question: event.target.value, matched_question: null })} />
          </label>
          <label className="block text-sm">候选人实际回答
            <textarea className="work-input block w-full" value={row.answer} maxLength={3000} rows={3}
              placeholder="如未回答，可留空" onChange={event => updateRow(index, { answer: event.target.value })} />
          </label>
          {row.source_text
            ? <details><summary className="cursor-pointer text-sm text-blue-700">{row.source} · 对照原文</summary>
              <blockquote className="mt-1 whitespace-pre-wrap text-sm text-slate-700">{row.source_text}</blockquote>
            </details>
            : row.source && <p className="work-muted">{row.source}</p>}
        </div>)}
        {pending.length > capacity && <p role="status" className="text-sm text-amber-900">当前还能录入 {capacity} 组，请减少勾选。</p>}
        <button type="button" className="work-button work-primary" disabled={!canImport}
          onClick={() => {
            const added = onImport(pending.map(({ kind, question, answer, reference, matched_question }) =>
              ({ kind, question: question.trim(), answer: answer.trim(), reference, matched_question })))
            changeText('')
            setNotice(added ? `已录入 ${added} 组问答。核对后可生成面试复评。` : '所选问答已在录入列表。')
          }}>确认录入（{pending.length} 组）</button>
      </>}
      {notice && <p role="status" className="text-sm text-blue-900">{notice}</p>}
      {error && <p role="alert" className="text-sm text-red-700">{error}</p>}
    </div>
  </details>
}
