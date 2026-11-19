import { useState } from 'react'
import { isAxiosError } from 'axios'
import { previewInterviewTranscript } from '../api/client'
import type { InterviewExchange } from '../types'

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


export function InterviewTranscriptImport({ batchId, candidateId, onImport, onBusyChange }: {
  batchId: string
  candidateId: string
  onImport: (exchanges: InterviewExchange[]) => { added: number; overflow: number }
  onBusyChange: (busy: boolean) => void
}) {
  const [text, setText] = useState('')
  const [notice, setNotice] = useState('')
  const [error, setError] = useState('')
  const [unresolved, setUnresolved] = useState<string[]>([])
  const [busy, setBusy] = useState(false)

  async function identify(source: string) {
    if (!source.trim()) return
    if (source.length > maxText) {
      setError('文本超过 30,000 字符，请分段导入。')
      return
    }
    setBusy(true)
    onBusyChange(true)
    setError('')
    setNotice('')
    setUnresolved([])
    try {
      const result = await previewInterviewTranscript(batchId, candidateId, source.trim(), true)
      const rows = result.exchanges.filter(row => row.kind === 'interviewer').map(
        ({ kind, question, answer, reference, matched_question }) =>
          ({ kind, question, answer, reference, matched_question }),
      )
      const { added, overflow } = onImport(rows)
      setUnresolved(result.unresolved)
      if (rows.length && !overflow) setText('')
      const summary = added ? '已加入 ' + added + ' 组问答，可直接修改。'
        : rows.length ? '没有新增问答。' : '未识别到问答，可手动新增。'
      setNotice([summary, overflow ? '已达 20 组上限，' + overflow + ' 组未加入。' : '', result.warning].filter(Boolean).join(' '))
    } catch (failure) {
      const detail = isAxiosError(failure) ? failure.response?.data?.detail : null
      setError(typeof detail === 'string' ? detail : '识别失败，请检查文本后重试。')
    } finally {
      setBusy(false)
      onBusyChange(false)
    }
  }

  async function readFile(file: File) {
    if (!/\.txt$/i.test(file.name) || file.size > maxFile) {
      setError('请选择不超过 256 KiB 的 TXT 文件。')
      return
    }
    setBusy(true)
    onBusyChange(true)
    let content: string
    try {
      content = decodeTranscript(await file.arrayBuffer())
      if (!content.trim() || content.includes('\0')) throw new Error('invalid text')
    } catch {
      setError('无法读取该文件，请另存为 UTF-8 TXT 后重试。')
      setBusy(false)
      onBusyChange(false)
      return
    }
    if (content.length > maxText) {
      setError('文本超过 30,000 字符，请分段导入。')
      setBusy(false)
      onBusyChange(false)
      return
    }
    setText(content)
    await identify(content)
  }

  return <section className="space-y-3 rounded-xl border border-blue-100 bg-blue-50/50 p-4">
    <label className="block text-sm font-semibold text-slate-900">面试对话
      <textarea className="work-input mt-1 block w-full" value={text} rows={4} maxLength={maxText}
        placeholder={'面试官：你负责哪一步？\n候选人：我负责在发布异常时执行回滚。'}
        onChange={event => setText(event.target.value)}
        onPaste={event => {
          const value = event.clipboardData.getData('text')
          if (!value.trim()) return
          event.preventDefault()
          const input = event.currentTarget
          const merged = text.slice(0, input.selectionStart) + value + text.slice(input.selectionEnd)
          if (merged.length > maxText) { setError('文本超过 30,000 字符，请分段导入。'); return }
          setText(merged)
          void identify(merged)
        }} />
    </label>
    <div className="flex flex-wrap gap-2">
      <label className="work-button cursor-pointer">导入 TXT
        <input className="sr-only" type="file" accept=".txt,text/plain" aria-label="上传 TXT 面试对话"
          onChange={event => {
            const file = event.target.files?.[0]
            event.target.value = ''
            if (file) void readFile(file)
          }} />
      </label>
      <button type="button" className="work-button" disabled={!text.trim() || busy}
        onClick={() => void identify(text)}>{busy ? '正在识别…' : '识别问答'}</button>
    </div>
    {notice && <p role="status" className="work-alert work-alert-info">{notice}</p>}
    {unresolved.length > 0 && <details className="text-sm text-slate-600">
      <summary className="cursor-pointer">未识别的对话（{unresolved.length} 段）</summary>
      {unresolved.map((line, index) => <p key={index} className="mt-2 whitespace-pre-wrap break-words">{line}</p>)}
    </details>}
    {error && <p role="alert" className="work-alert work-alert-error">{error}</p>}
  </section>
}
