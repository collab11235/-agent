import { useState } from 'react'
import type { AnalysisTheme, ThemePreset } from '../types'

export const THEME_NAMES: Record<ThemePreset, string> = {
  general: '通用简历分析', delivery: '独立交付', impact: '业务成果', custom: '自定义主题',
}
const STORAGE_KEY = 'hopewise-custom-theme'

function loadCustom(): AnalysisTheme {
  try {
    const saved = JSON.parse(localStorage.getItem(STORAGE_KEY) || 'null')
    if (typeof saved?.title === 'string' && typeof saved?.focus === 'string') return saved
  } catch { /* Storage can be unavailable in private browsing. */ }
  return { preset: 'custom', title: '', focus: '' }
}

export function ThemeSettings({ theme, onChange }: {
  theme: AnalysisTheme
  onChange: (value: AnalysisTheme) => void
}) {
  const [saved, setSaved] = useState(loadCustom)
  const [feedback, setFeedback] = useState('')
  const valid = Boolean(theme.title.trim() && theme.focus.trim())

  function saveCustom() {
    try {
      localStorage.setItem(STORAGE_KEY, JSON.stringify(theme))
      setSaved(theme)
      setFeedback('已保存到当前浏览器。')
    } catch {
      setFeedback('浏览器无法保存偏好，本次设置仍可使用。')
    }
  }

  return (
    <section className="max-w-4xl mx-auto px-4 pt-8">
      <div className="rounded-2xl bg-white border border-gray-200 p-5">
        <label htmlFor="theme" className="block text-sm font-semibold text-gray-900">分析主题</label>
        <select id="theme" value={theme.preset} className="mt-2 rounded-lg border border-gray-300 px-3 py-2 text-sm"
          onChange={e => {
            const preset = e.target.value as ThemePreset
            onChange(preset === 'custom' ? { ...saved, preset } : { preset, title: '', focus: '' })
            setFeedback('')
          }}>
          {Object.entries(THEME_NAMES).map(([id, label]) => <option key={id} value={id}>{label}</option>)}
        </select>
        <p className="mt-2 text-sm text-gray-600">同一批简历使用同一套标准。选用专项主题时，岗位维度占 65 分，主题重点占 35 分。</p>
        {theme.preset === 'custom' && (
          <div className="mt-4 space-y-3">
            <label className="block text-sm font-medium">主题名称
              <input value={theme.title} maxLength={60} onChange={e => onChange({ ...theme, title: e.target.value })}
                className="block w-full rounded-lg border border-gray-300 p-2 mt-1" />
            </label>
            <label className="block text-sm font-medium">本轮要核实的岗位能力
              <textarea value={theme.focus} maxLength={500} rows={3}
                onChange={e => onChange({ ...theme, focus: e.target.value })}
                className="block w-full rounded-lg border border-gray-300 p-2 mt-1"
                placeholder="例如：独立完成自动化工具交付，能解释一次异常排查过程。" />
            </label>
            <button type="button" disabled={!valid} onClick={saveCustom}
              className="rounded-lg border border-gray-300 px-3 py-2 text-sm disabled:opacity-40">保存为常用主题</button>
            {feedback && <p role="status" className="text-sm text-gray-600">{feedback}</p>}
          </div>
        )}
      </div>
    </section>
  )
}
