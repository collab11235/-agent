import { useEffect, useState } from 'react'
import { api } from '../api/client'
import { WorkbenchDialog } from './WorkbenchDialog'
import type { AnalysisTheme, ScoringDimension } from '../types'

export interface ThemeItem {
  id: string
  theme: AnalysisTheme
  portrait: string
  summary: string
}

const blank: ThemeItem = { id: '', theme: { preset: 'custom', title: '', focus: '', dimensions: [] }, portrait: '', summary: '' }

export function ThemeLibrary({ items, refresh, onSelect }: {
  items: ThemeItem[]; refresh: () => Promise<void>; onSelect: (item: ThemeItem) => void
}) {
  const [draft, setDraft] = useState<ThemeItem | null>(null)
  const [description, setDescription] = useState('')
  const [search, setSearch] = useState('')
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState('')
  useEffect(() => { void refresh().catch(() => setMessage('主题库暂不可用。')) }, [refresh])

  async function run(action: () => Promise<void>) {
    setBusy(true)
    setMessage('')
    try { await action() }
    catch { setMessage('操作失败。请检查主题字段、分值合计和数据库连接。') }
    finally { setBusy(false) }
  }

  function edit(item: ThemeItem) {
    setDescription('')
    setMessage('')
    setDraft(item)
  }

  const rows = items.filter(item =>
    [item.theme.title, item.theme.focus, item.summary].some(value => value.toLowerCase().includes(search.trim().toLowerCase())))

  function setDimensions(dimensions: ScoringDimension[]) {
    setDraft(current => current ? { ...current, theme: { ...current.theme, dimensions } } : current)
  }

  return <section className="work-page space-y-4">
    <div className="flex flex-wrap items-end justify-between gap-3">
      <div><h1 className="work-title">分析主题</h1><p className="work-muted mt-1">保存常用的核验重点，分析时一键选用。</p></div>
      <button className="work-button work-primary" onClick={() => edit(blank)} disabled={busy}>创建主题</button>
    </div>
    {message && !draft && <p role="status" className="rounded-lg bg-blue-50 text-blue-900 p-3 text-sm">{message}</p>}
    <input className="work-input w-full" type="search" aria-label="搜索主题" placeholder="搜索主题名称或核验重点" value={search} onChange={e => setSearch(e.target.value)} />
    <div className="grid gap-4 sm:grid-cols-2">
      {rows.map(item => <article className="work-card space-y-2" key={item.id}>
        <div className="flex justify-between items-start gap-2">
          <h2 className="work-heading">{item.theme.title}</h2>
          <span className="bg-slate-100 rounded-full px-2 py-1 text-xs font-semibold shrink-0">{item.theme.preset === 'custom' ? '自定义' : '预置'}</span>
        </div>
        <p className="work-muted">{item.summary || item.theme.focus || '使用此主题时，按对应标准核对简历证据。'}</p>
        <div className="pt-2 flex gap-2 flex-wrap">
          <button className="work-button work-primary" disabled={busy} onClick={() => onSelect(item)}>使用</button>
          <button className="work-button" disabled={busy} onClick={() => edit(item)}>编辑</button>
          <button className="work-button text-red-700" disabled={busy} onClick={() => {
            if (window.confirm('删除「' + item.theme.title + '」？历史报告保留原主题。')) void run(async () => {
              await api.delete('/api/themes/' + encodeURIComponent(item.id))
              if (draft?.id === item.id) setDraft(null)
              await refresh()
              setMessage('已删除主题。')
            })
          }}>删除</button>
        </div>
      </article>)}
      {!rows.length && <p className="work-muted">没有符合条件的主题。</p>}
    </div>
    {draft && <WorkbenchDialog title={draft.id ? '编辑主题' : '创建主题'}
      description="调整主题总结和候选人画像，核对后保存。"
      busy={busy} onClose={() => setDraft(null)} footer={<>
        <button type="button" className="work-button" disabled={busy} onClick={() => setDraft(null)}>取消</button>
        <button type="submit" form="theme-editor-form" disabled={busy} className="work-button work-primary">{busy ? '处理中…' : '保存主题'}</button>
      </>}>
    <form id="theme-editor-form" className="space-y-4" onSubmit={e => {
      e.preventDefault()
      if (!draft.theme.title.trim()) return
      void run(async () => {
        const payload = { theme: draft.theme, portrait: draft.portrait, summary: draft.summary }
        if (draft.id) await api.put('/api/themes/' + encodeURIComponent(draft.id), payload)
        else await api.post('/api/themes', payload)
        await refresh()
        setDraft(null)
        setMessage('已保存主题。')
      })
    }}>
      {message && <p role="status" className="rounded-lg bg-blue-50 text-blue-900 p-3 text-sm">{message}</p>}
      <fieldset className="space-y-3" disabled={busy}>
        <label className="block text-sm font-medium">用一句话描述你想核实什么
          <textarea className="work-input block w-full mt-1" rows={2} maxLength={2000} value={description}
            placeholder="例如：核实是否独立负责上线，以及出现问题时如何回滚。"
            onChange={e => setDescription(e.target.value)} />
        </label>
        <button type="button" className="work-button" disabled={description.trim().length < 5}
          onClick={() => void run(async () => {
            const context = draft.id ? ['现有主题：' + draft.theme.title, '现有摘要：' + draft.summary, '现有画像：' + draft.portrait, '修改要求：' + description].join('\n') : description
            const generated: ThemeItem = (await api.post('/api/themes/generate?save=false', { description: context.slice(0, 2000) })).data
            setDraft({ ...generated, id: draft.id })
            setMessage('草稿已生成，核对后再保存。')
          })}>从描述生成草稿</button>
        <label className="block text-sm font-medium">主题名称<input required className="work-input block w-full mt-1" value={draft.theme.title} maxLength={60}
          onChange={e => setDraft({ ...draft, theme: { ...draft.theme, title: e.target.value } })} /></label>
        <div className="grid gap-3 sm:grid-cols-2">{(['summary','portrait'] as const).map(field => <label className="block text-sm font-medium" key={field}>
          {field === 'summary' ? '主题总结' : '候选人画像'}<textarea className="work-input block w-full mt-1" maxLength={700} value={draft[field]}
            rows={4} onChange={e => setDraft({ ...draft, [field]: e.target.value })} />
        </label>)}</div>
        <details>
          <summary className="cursor-pointer text-blue-700 font-medium">高级设置 · 核验要求和评分维度</summary>
          <label className="block text-sm font-medium mt-3">核验要求<textarea className="work-input block w-full mt-1" value={draft.theme.focus} maxLength={500}
            onChange={e => setDraft({ ...draft, theme: { ...draft.theme, focus: e.target.value } })} /></label>
          <p className="work-muted my-2">专项维度合计 35 分。</p>
          {(draft.theme.dimensions || []).map((row, i, rows) => <div className="grid gap-2 my-2 sm:grid-cols-[1fr_2fr_70px_auto]" key={row.name}>
            {(['label', 'description', 'max_points'] as const).map(key => <input key={key} className="work-input"
              aria-label={{ label: '维度名称', description: '评分标准', max_points: '分值' }[key]}
              type={key === 'max_points' ? 'number' : 'text'} value={row[key]}
              onChange={e => setDimensions(rows.map((r, n) => n === i ? { ...r, [key]: key === 'max_points' ? Number(e.target.value) : e.target.value } : r))} />)}
            <button type="button" className="work-button" onClick={() => setDimensions(rows.filter((_, n) => n !== i))}>移除</button>
          </div>)}
          <button type="button" className="work-button" disabled={(draft.theme.dimensions?.length || 0) >= 8} onClick={() =>
            setDimensions([...(draft.theme.dimensions || []), { name: 'dimension-' + Date.now(), label: '', description: '', max_points: 0 }])}>增加维度</button>
        </details>
      </fieldset>
    </form></WorkbenchDialog>}
  </section>
}
