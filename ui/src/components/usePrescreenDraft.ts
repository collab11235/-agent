import { useEffect, useRef, useState } from 'react'
import { api } from '../api/client'
import type { JobConflict } from '../types'

const lines = (text: string) => text.split(/\r?\n/).map(line => line.trim()).filter(Boolean)

// While there are open questions, withhold conflicting source sentences from the generator.
function unambiguousText(text: string, conflicts: JobConflict[]) {
  const spans = conflicts.flatMap(conflict => conflict.quotes.map(quote => {
    const start = text.indexOf(quote)
    return { start, end: start + quote.length }
  }))
  if (spans.some(span => span.start < 0)) return ''
  return Array.from(text.matchAll(/[^。！？；;\n]+/g))
    .filter(match => !spans.some(span => match.index! < span.end && match.index! + match[0].length > span.start))
    .map(match => match[0]).join('\n').trim()
}

export function usePrescreenDraft(load?: (jd: string, conflicts: JobConflict[], signal: AbortSignal) => Promise<string[]>) {
  const [text, setText] = useState('')
  const current = useRef('')
  const edited = useRef(false)
  const generated = useRef<string[]>([])
  const request = useRef<AbortController>()
  const [busy, setBusy] = useState(false)
  const [note, setNote] = useState('')
  const [suggestions, setSuggestions] = useState<string[]>([])
  useEffect(() => () => request.current?.abort(), [])

  function write(value: string) {
    current.current = value
    setText(value)
  }
  function edit(value: string) {
    edited.current = true
    generated.current = generated.current.filter(rule => lines(value).includes(rule))
    write(value)
  }
  function reset(conditions: string[], saved: boolean) {
    request.current?.abort()
    edited.current = saved
    generated.current = saved ? [] : conditions
    write(conditions.join('\n'))
    setBusy(false)
    setSuggestions([])
    setNote('')
  }
  async function generate(jd: string, conflicts: JobConflict[], changed = false) {
    request.current?.abort()
    const controller = new AbortController()
    request.current = controller
    const pending = conflicts.some(c => !c.selected)
    const input = pending ? unambiguousText(jd, conflicts) : jd
    // Discard superseded automatic rules before the user can save the new choice.
    if (changed && generated.current.length) {
      write(current.current.split(/\r?\n/).filter(line => !generated.current.includes(line.trim())).join('\n'))
      generated.current = []
    }
    setBusy(true)
    setSuggestions([])
    setNote('正在生成默认初筛条件，可继续填写。')
    const replaceObsolete = (next: string[]) => {
      if (!changed) return
      const obsolete = generated.current.filter(rule => !next.includes(rule))
      if (obsolete.length) write(current.current.split(/\r?\n/).filter(line => !obsolete.includes(line.trim())).join('\n'))
      generated.current = generated.current.filter(rule => next.includes(rule))
    }
    try {
      const confirmed = pending ? [] : conflicts
      const next = !input ? [] : load ? await load(input, confirmed, controller.signal) :
        (await api.post<{ conditions: string[] }>('/api/jobs/prescreen/defaults',
          { jd_text: input, conflicts: confirmed }, { signal: controller.signal, timeout: 180000 })).data.conditions
      if (controller.signal.aborted) return
      if (edited.current) {
        replaceObsolete(next)
        const additions = next.filter(rule => !lines(current.current).includes(rule))
        setSuggestions(additions)
        setNote(additions.length ? '手填内容已保留，请选择要补充的建议。' : '当前条件已保留。')
      } else {
        write(next.join('\n'))
        generated.current = next
        setNote(pending ? '已跳过有歧义的原文，确认后再补充。' : next.length ? '条件已生成，可直接修改。' : '未找到明确的必备初筛条件。')
      }
    } catch {
      if (controller.signal.aborted) return
      replaceObsolete([])
      setNote('生成失败，手填内容已保留。可重新生成建议或手动填写。')
    } finally {
      if (!controller.signal.aborted) setBusy(false)
    }
  }
  function adopt(rule: string) {
    if (!lines(current.current).includes(rule)) write([current.current.trimEnd(), rule].filter(Boolean).join('\n'))
    edited.current = true
    generated.current.push(rule)
    setSuggestions(previous => previous.filter(item => item !== rule))
    setNote('已添加所选条件。')
  }
  return { text, edit, reset, generate, busy, note, suggestions, adopt }
}
