import { useEffect, useState } from 'react'
import { api } from '../api/client'
import type { AnalysisTheme } from '../types'

export interface ThemeItem {
  id: string
  theme: AnalysisTheme
  portrait: string
  summary: string
}

const blank: ThemeItem = { id: '', theme: { preset: 'custom', title: '', focus: '', dimensions: [] }, portrait: '', summary: '' }
const input = 'w-full rounded-lg border border-gray-300 px-3 py-2 text-sm'
const button = 'rounded-lg border bg-white px-3 py-2 text-sm disabled:opacity-50'

export function ThemeLibrary({ items, refresh, onSelect }: {
  items: ThemeItem[]; refresh: () => Promise<void>; onSelect: (item: ThemeItem) => void
}) {
  const [draft, setDraft] = useState<ThemeItem>(blank)
  const [description, setDescription] = useState('')
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState('')
  useEffect(() => { void refresh().catch(() => setMessage('主题库暂不可用。')) }, [refresh])

  async function run(action: () => Promise<void>) {
    setBusy(true)
    setMessage('')
    try { await action(); await refresh() }
    catch { setMessage('操作失败。请检查主题字段、分值合计和数据库连接。') }
    finally { setBusy(false) }
  }

  return <section className="max-w-5xl mx-auto p-6 space-y-5">
    <h1 className="text-2xl font-bold">分析主题</h1>
    <div className="rounded-xl border bg-white p-5 space-y-3">
      <label className="block font-semibold" htmlFor="theme-request">描述你想重点核实的能力</label>
      <textarea id="theme-request" className={input} rows={3} maxLength={2000} value={description}
        onChange={e => setDescription(e.target.value)} placeholder="例如：优先核实候选人独立上线和处理故障的经验。" />
      <button className={button} disabled={busy || description.trim().length < 5}
        onClick={() => void run(async () => {
          setDraft((await api.post('/api/themes/generate', { description })).data)
          setMessage('主题已生成并保存。')
        })}>{busy ? '正在处理…' : '生成并保存主题'}</button>
      <p role="status" className="text-sm text-gray-700">{message}</p>
    </div>
    <div className="grid gap-4 md:grid-cols-[1fr_2fr]">
      <aside className="space-y-2">
        <button className={button} onClick={() => setDraft(blank)}>新建主题</button>
        {items.map(item => <button key={item.id} className={button + ' block w-full text-left'}
          onClick={() => setDraft(item)}>{item.theme.title}</button>)}
      </aside>
      <fieldset disabled={busy} className="rounded-xl border bg-white p-5 space-y-3">
        <label className="block">主题名称<input className={input} value={draft.theme.title} maxLength={60}
          onChange={e => setDraft({ ...draft, theme: { ...draft.theme, title: e.target.value } })} /></label>
        <label className="block">核验要求<textarea className={input} value={draft.theme.focus} maxLength={500}
          onChange={e => setDraft({ ...draft, theme: { ...draft.theme, focus: e.target.value } })} /></label>
        {(['portrait', 'summary'] as const).map(field => <label className="block" key={field}>
          {field === 'portrait' ? '主题画像' : '主题总结'}
          <textarea className={input} value={draft[field]} maxLength={700}
            onChange={e => setDraft({ ...draft, [field]: e.target.value })} />
        </label>)}
        <p className="text-sm">主题维度（启用时合计 35 分）</p>
        {(draft.theme.dimensions || []).map((row, i) => <div key={row.name} className="grid gap-2 sm:grid-cols-[1fr_2fr_65px_auto]">
          {(['label', 'description', 'max_points'] as const).map(key => <input className={input} key={key}
            aria-label={{ label: '维度名称', description: '评分标准', max_points: '分值' }[key]}
            type={key === 'max_points' ? 'number' : 'text'} value={row[key]}
            onChange={e => setDraft({ ...draft, theme: { ...draft.theme, dimensions: draft.theme.dimensions?.map((d, n) =>
              n === i ? { ...d, [key]: key === 'max_points' ? Number(e.target.value) : e.target.value } : d) } })} />)}
          <button className={button} onClick={() => setDraft({ ...draft, theme: { ...draft.theme,
            dimensions: draft.theme.dimensions?.filter((_, n) => n !== i) } })}>移除</button>
        </div>)}
        <div className="flex gap-2 flex-wrap">
          <button className={button} disabled={(draft.theme.dimensions?.length || 0) >= 8}
            onClick={() => setDraft({ ...draft, theme: { ...draft.theme, dimensions: [
              ...(draft.theme.dimensions || []), { name: crypto.randomUUID(), label: '', description: '', max_points: 0 },
            ] } })}>增加维度</button>
          <button className={button} disabled={!draft.theme.title.trim()} onClick={() => void run(async () => {
            const payload = { theme: draft.theme, portrait: draft.portrait, summary: draft.summary }
            const response = draft.id ? await api.put(`/api/themes/${draft.id}`, payload) : await api.post('/api/themes', payload)
            setDraft(response.data)
            setMessage('已保存主题。')
          })}>保存</button>
          <button className={button} disabled={!draft.id} onClick={() => {
            const saved = items.find(item => item.id === draft.id)
            if (saved) onSelect(saved)
          }}>使用已保存主题</button>
          <button className={button} disabled={!draft.id} onClick={() => {
            if (window.confirm(`删除「${draft.theme.title}」？`)) void run(async () => {
              await api.delete(`/api/themes/${draft.id}`)
              setDraft(blank)
              setMessage('已删除主题。')
            })
          }}>删除</button>
        </div>
      </fieldset>
    </div>
  </section>
}
