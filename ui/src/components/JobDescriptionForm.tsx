import React, { useEffect, useState } from 'react'
import { AxiosError } from 'axios'
import { ChevronRight, Loader2, Plus, Trash2 } from 'lucide-react'
import { deleteSavedJob, getSavedJob, listSavedJobs, parseJD, previewJD, saveJobProfile } from '../api/client'
import type {
  GraduationYearFilterConfig,
  JDStructured,
  SavedJobSummary,
  ScoringDimension,
  ScoringSchema,
} from '../types'

interface Props {
  onParsed: (jdText: string, structured: JDStructured, schema: ScoringSchema, savedName?: string) => void
  onInvalidate: () => void
  onProceed: (schema: ScoringSchema, graduationFilter: GraduationYearFilterConfig) => void
}

function toSnakeCase(label: string): string {
  return label.trim().toLowerCase().replace(/[^a-z0-9]+/g, '_').replace(/^_|_$/g, '')
}

const EMPTY_NEW_DIM = { label: '', description: '', max_points: '' }
const DEFAULT_GRADUATION_FILTER: GraduationYearFilterConfig = {
  enabled: false,
  accepted_years: [],
  unknown_year_behavior: 'manual_review',
  degree_selection: 'highest_relevant_degree',
}
const CURRENT_YEAR = new Date().getFullYear()
const seniorityLabels: Record<string, string> = {
  Junior: '初级', 'Mid-level': '中级', Senior: '高级', Lead: '负责人', Principal: '资深专家',
}

const SUGGESTED_YEARS = Array.from({ length: 6 }, (_, idx) => CURRENT_YEAR - 1 + idx)

export const JobDescriptionForm: React.FC<Props> = ({ onParsed, onProceed, onInvalidate }) => {
  const [jdText, setJdText] = useState('')
  const [search, setSearch] = useState('')
  const [editorOpen, setEditorOpen] = useState(false)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [preview, setPreview] = useState<JDStructured | null>(null)
  const [savedJobs, setSavedJobs] = useState<SavedJobSummary[]>([])
  const [loadingSavedJobs, setLoadingSavedJobs] = useState(true)
  const [savedJobsError, setSavedJobsError] = useState<string | null>(null)
  const [editingSavedJob, setEditingSavedJob] = useState('')
  const [savedText, setSavedText] = useState('')
  const [loadingSavedJob, setLoadingSavedJob] = useState(false)
  const [dims, setDims] = useState<ScoringDimension[]>([])
  const [showAddForm, setShowAddForm] = useState(false)
  const [newDim, setNewDim] = useState(EMPTY_NEW_DIM)
  const [addError, setAddError] = useState<string | null>(null)
  const [graduationFilter, setGraduationFilter] = useState<GraduationYearFilterConfig>(DEFAULT_GRADUATION_FILTER)
  const [yearInput, setYearInput] = useState('')
  const [yearError, setYearError] = useState<string | null>(null)
  const [saveName, setSaveName] = useState('')
  const [saveLoading, setSaveLoading] = useState(false)
  const [saveError, setSaveError] = useState<string | null>(null)
  const [saveSuccess, setSaveSuccess] = useState<string | null>(null)
  const [summary, setSummary] = useState('')
  const [quick, setQuick] = useState<JDStructured | null>(null)
  const [quickLoading, setQuickLoading] = useState(false)

  const total = dims.reduce((s, d) => s + d.max_points, 0)
  const totalOk = total === 100 && dims.every(d => d.max_points > 0 && d.label.trim() && d.description.trim())
  const graduationFilterValid = !graduationFilter.enabled || graduationFilter.accepted_years.length > 0

  useEffect(() => {
    void refreshSavedJobs()
  }, [])

  const refreshSavedJobs = async () => {
    setLoadingSavedJobs(true)
    setSavedJobsError(null)
    try {
      setSavedJobs(await listSavedJobs())
    } catch (err: unknown) {
      const msg = '加载已保存的岗位失败，请重试。'
      setSavedJobsError(msg)
    } finally {
      setLoadingSavedJobs(false)
    }
  }

  const applyParsedJD = (text: string, structured: JDStructured, schema: ScoringSchema, brief = '', savedName?: string) => {
    setJdText(text)
    setPreview(structured)
    setDims(schema.dimensions)
    setShowAddForm(false)
    setNewDim(EMPTY_NEW_DIM)
    setAddError(null)
    setGraduationFilter(DEFAULT_GRADUATION_FILTER)
    setYearInput('')
    setYearError(null)
    setSaveError(null)
    setSaveSuccess(null)
    setSaveName(structured.role_title)
    setSummary(brief)
    onParsed(text, structured, schema, savedName)
  }

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!jdText.trim()) return
    if (preview) { setSaveSuccess('岗位原文未变化，继续使用当前解析。'); return }
    setLoading(true)
    onInvalidate()
    setError(null)
    setPreview(null)
    setDims([])
    setShowAddForm(false)
    setGraduationFilter(DEFAULT_GRADUATION_FILTER)
    setYearInput('')
    setYearError(null)
    setSaveError(null)
    setSaveSuccess(null)
    try {
      const res = await parseJD(jdText)
      applyParsedJD(jdText, res.structured, res.scoring_schema, res.summary)
      if (editingSavedJob) setSaveName(editingSavedJob)
    } catch (err: unknown) {
      const msg = '岗位解析失败，请重试。'
      setError(msg)
    } finally {
      setLoading(false)
    }
  }

  const handleLoadSavedJob = async (name: string, useImmediately = false) => {
    setEditingSavedJob('')
    setSavedText('')
    if (!name) return
    setLoadingSavedJob(true)
    setError(null)
    setSavedJobsError(null)
    try {
      const job = await getSavedJob(name)
      applyParsedJD(job.jd_text, job.structured, job.scoring_schema, job.summary, job.name)
      setQuick(null)
      setEditingSavedJob(job.name)
      setSavedText(job.jd_text)
      setSaveName(job.name)
      setEditorOpen(!useImmediately)
      if (useImmediately) onProceed(job.scoring_schema, DEFAULT_GRADUATION_FILTER)
    } catch (err: unknown) {
      const msg = '加载岗位失败，请重试。'
      setSavedJobsError(msg)
    } finally {
      setLoadingSavedJob(false)
    }
  }

  const removeSavedJob = async (name: string) => {
    if (!window.confirm(`删除「${name}」？历史批次仍保留原岗位配置。`)) return
    try {
      await deleteSavedJob(name)
      if (editingSavedJob === name) {
        setEditingSavedJob('')
        setSavedText('')
        if (preview) onParsed(jdText, preview, { dimensions: dims })
      }
      await refreshSavedJobs()
    } catch {
      setSavedJobsError('删除岗位失败，请重试。')
    }
  }

  function startNewJob() {
    setEditorOpen(true)
    setEditingSavedJob('')
    setSavedText('')
    setJdText('')
    setDims([])
    setPreview(null)
    setQuick(null)
    setSaveName('')
    setSummary('')
    setError(null)
    setSaveError(null)
    setSaveSuccess(null)
  }

  async function handleQuickPreview() {
    setQuickLoading(true)
    setError(null)
    try { setQuick(await previewJD(jdText)) }
    catch { setError('快速提取失败。') }
    finally { setQuickLoading(false) }
  }

  const updatePts = (idx: number, raw: string) => {
    const val = parseInt(raw, 10)
    setDims(prev => prev.map((d, i) => i === idx ? { ...d, max_points: isNaN(val) ? 0 : Math.max(0, Math.min(100, val)) } : d))
  }

  const updateLabel = (idx: number, label: string) => {
    setDims(prev => prev.map((d, i) => i === idx ? { ...d, label } : d))
  }

  const updateDescription = (idx: number, description: string) => {
    setDims(prev => prev.map((d, i) => i === idx ? { ...d, description } : d))
  }

  const removeDim = (idx: number) => {
    setDims(prev => prev.filter((_, i) => i !== idx))
  }

  const handleAddDim = () => {
    setAddError(null)
    if (!newDim.label.trim()) { setAddError('请输入维度名称。'); return }
    if (!newDim.description.trim()) { setAddError('请输入维度说明。'); return }
    const pts = parseInt(newDim.max_points as string, 10)
    if (isNaN(pts) || pts <= 0) { setAddError('分值必须大于 0。'); return }
    const name = toSnakeCase(newDim.label) || `custom_${crypto.randomUUID().replace(/-/g, '_')}`
    if (dims.some(d => d.name === name || d.label.trim() === newDim.label.trim())) { setAddError('已有同名评分维度。'); return }
    setDims(prev => [...prev, { name, label: newDim.label.trim(), description: newDim.description.trim(), max_points: pts }])
    setNewDim(EMPTY_NEW_DIM)
    setShowAddForm(false)
  }

  const handleProceed = () => {
    if (!preview) return
    onParsed(jdText, preview, { dimensions: dims }, jdText.trim() === savedText.trim() ? editingSavedJob : undefined)
    onProceed({ dimensions: dims }, graduationFilter)
  }

  const handleSaveJob = async () => {
    if (!preview || !jdText.trim() || !saveName.trim() || !totalOk) return
    setSaveLoading(true)
    setSaveError(null)
    setSaveSuccess(null)
    try {
      const job = await saveJobProfile({
        name: saveName,
        jd_text: jdText,
        structured: preview,
        scoring_schema: { dimensions: dims },
        summary,
      }, editingSavedJob && editingSavedJob === saveName.trim() ? editingSavedJob : undefined)
      setSaveSuccess(`已保存「${job.name}」，下次可直接加载。`)
      setEditingSavedJob(job.name)
      setSavedText(job.jd_text)
      onParsed(job.jd_text, job.structured, job.scoring_schema, job.name)
      await refreshSavedJobs()
    } catch (err: unknown) {
      if (err instanceof AxiosError) {
        setSaveError(err.response?.data?.detail || '保存岗位失败，请重试。')
      } else {
        const msg = '保存岗位失败，请重试。'
        setSaveError(msg)
      }
    } finally {
      setSaveLoading(false)
    }
  }

  const addYear = (rawValue: string) => {
    const year = parseInt(rawValue.trim(), 10)
    if (isNaN(year) || year < 2000 || year > 2100) {
      setYearError('请输入有效的毕业年份。')
      return
    }
    setGraduationFilter(prev => ({
      ...prev,
      accepted_years: Array.from(new Set([...prev.accepted_years, year])).sort((a, b) => a - b),
    }))
    setYearInput('')
    setYearError(null)
  }

  const removeYear = (year: number) => {
    setGraduationFilter(prev => ({
      ...prev,
      accepted_years: prev.accepted_years.filter(item => item !== year),
    }))
  }

  const toggleGraduationFilter = (enabled: boolean) => {
    setGraduationFilter(prev => ({
      ...prev,
      enabled,
      accepted_years: enabled ? prev.accepted_years : [],
    }))
    setYearInput('')
    setYearError(null)
  }

  return (
    <div className="work-page space-y-4">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div><h1 className="work-title">岗位解析</h1><p className="work-muted mt-1">解析并保存岗位配置。选已保存的岗位可直接复用。</p></div>
        <button type="button" className="work-button work-primary" onClick={startNewJob} disabled={loading || loadingSavedJob}>新建岗位</button>
      </div>
      <div className="flex gap-2">
        <input type="search" className="work-input flex-1" aria-label="搜索岗位" placeholder="搜索岗位名称" value={search} onChange={e => setSearch(e.target.value)} />
        <button type="button" className="work-button" onClick={() => { void refreshSavedJobs() }}>刷新</button>
      </div>
      {savedJobsError && <p role="alert" className="text-sm text-red-700">{savedJobsError}</p>}
      {loadingSavedJobs && <p className="work-muted">正在读取已保存岗位…</p>}
      <div className="grid gap-4 sm:grid-cols-2">
        {savedJobs.filter(item => (item.name + item.role_title).toLowerCase().includes(search.trim().toLowerCase())).map(item =>
          <article className="work-card space-y-2" key={item.name}>
            <div className="flex items-start justify-between gap-2"><h2 className="work-heading">{item.name}</h2><span className="text-xs font-medium rounded-full bg-emerald-50 text-emerald-800 px-2 py-1 shrink-0">已保存解析</span></div>
            <p className="work-muted">{item.role_title}</p>
            <div className="flex gap-2 flex-wrap">
              <button className="work-button work-primary" disabled={loading || loadingSavedJob} onClick={() => void handleLoadSavedJob(item.name, true)}>使用岗位</button>
              <button className="work-button" disabled={loading || loadingSavedJob} onClick={() => void handleLoadSavedJob(item.name)}>查看与编辑</button>
              <button className="work-button text-red-700" disabled={loading || loadingSavedJob} onClick={() => void removeSavedJob(item.name)}>删除</button>
            </div>
          </article>)}
      </div>
      {!loadingSavedJobs && !savedJobs.some(item => (item.name + item.role_title).toLowerCase().includes(search.trim().toLowerCase())) &&
        <p className="work-muted">没有符合条件的岗位。</p>}
      {editorOpen && <div>
      <form onSubmit={handleSubmit} className="work-card space-y-4">
        <div className="flex items-center justify-between gap-3"><h2 className="work-heading">{editingSavedJob ? '编辑岗位' : '新建岗位'}</h2>
          <button type="button" className="work-button" onClick={() => setEditorOpen(false)} disabled={loading}>收起编辑</button>
        </div>
        <textarea
          value={jdText}
          disabled={loading || loadingSavedJob || quickLoading}
          onChange={e => {
            setJdText(e.target.value)
            setPreview(null)
            setQuick(null)
            onInvalidate()
          }}
          placeholder="在此粘贴完整的岗位描述…"
          aria-label="岗位描述"
          rows={6}
          className="w-full rounded-xl border border-gray-200 bg-white px-4 py-3 text-sm text-gray-800 placeholder-gray-400 shadow-sm focus:outline-none focus:ring-2 focus:ring-brand-500 resize-y font-mono"
        />

        {error && (
          <div className="rounded-lg bg-red-50 border border-red-200 px-4 py-3 text-sm text-red-700">
            {error}
          </div>
        )}

        {quick && <div className="rounded-xl bg-white border p-4 text-sm">
          <strong>快速预览 · {quick.role_title}</strong>
          <p>必备技能：{quick.required_skills.join('、') || '待核实'} · 最低年限：{quick.min_years_experience ?? '待核实'}</p>
          <p>职责：{quick.responsibilities.join('；') || '待核实'}</p>
        </div>}
        <div className="flex justify-end gap-3">
          <button type="button" disabled={loading || quickLoading || loadingSavedJob || !jdText.trim()}
            className="rounded-xl border bg-white px-4 py-2 text-sm disabled:opacity-50"
            onClick={() => void handleQuickPreview()}>{quickLoading ? '正在提取…' : '快速提取字段'}</button>
          <button
            type="submit"
            disabled={loading || quickLoading || loadingSavedJob || !jdText.trim()}
            className="flex items-center gap-2 px-6 py-3 rounded-xl bg-brand-600 text-white font-semibold text-sm hover:bg-brand-700 disabled:opacity-50 disabled:cursor-not-allowed transition-colors shadow-md"
          >
            {loading ? (
              <><Loader2 className="w-4 h-4 animate-spin" /> 正在解析岗位描述…</>
            ) : (
              <>解析岗位描述 <ChevronRight className="w-4 h-4" /></>
            )}
          </button>
        </div>
      </form>

      {preview && dims.length > 0 && (
        <div className="mt-8 space-y-4">
          <div className="rounded-xl border border-green-200 bg-green-50 p-5">
            <h3 className="font-semibold text-green-800 mb-3 flex items-center gap-2">
              <span className="w-5 h-5 rounded-full bg-green-500 text-white text-xs flex items-center justify-center">✓</span>
              岗位解析完成
            </h3>
            <label className="block text-sm mb-3">岗位总结
              <textarea value={summary} maxLength={2500} onChange={e => setSummary(e.target.value)}
                className="block mt-1 w-full rounded-lg border p-2 bg-white" rows={3} />
            </label>
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 text-sm">
              <div>
                <span className="font-medium text-gray-700">岗位：</span>{' '}
                <span className="text-gray-900">{preview.role_title}</span>
              </div>
              {preview.seniority_level && (
                <div>
                  <span className="font-medium text-gray-700">级别：</span>{' '}
                  <span className="text-gray-900">{seniorityLabels[preview.seniority_level] ?? preview.seniority_level}</span>
                </div>
              )}
              {preview.min_years_experience !== undefined && preview.min_years_experience !== null && (
                <div>
                  <span className="font-medium text-gray-700">最低工作年限：</span>{' '}
                  <span className="text-gray-900">{preview.min_years_experience} 年</span>
                </div>
              )}
            </div>
            {preview.required_skills?.length > 0 && (
              <div className="mt-3">
                <p className="text-xs font-semibold text-gray-500 uppercase tracking-wider mb-2">必备技能</p>
                <div className="flex flex-wrap gap-1.5">
                  {preview.required_skills.map(s => (
                    <span key={s} className="px-2 py-0.5 rounded-full bg-brand-100 text-brand-700 text-xs font-medium">{s}</span>
                  ))}
                </div>
              </div>
            )}
          </div>

          <div className="rounded-xl border border-emerald-200 bg-emerald-50 p-5">
            <div className="flex items-start justify-between gap-4">
              <div>
                <h3 className="font-semibold text-emerald-900">保存岗位配置</h3>
                <p className="text-xs text-emerald-700 mt-1">
                  保存岗位描述和评分标准，方便下次直接使用。
                </p>
              </div>
              {saveSuccess && <span className="text-xs font-medium text-emerald-700">{saveSuccess}</span>}
            </div>
            <div className="mt-4 flex flex-col gap-3 sm:flex-row sm:items-center">
              <input
                type="text"
                value={saveName}
                onChange={e => setSaveName(e.target.value)}
                placeholder="输入岗位配置名称"
                className="w-full rounded-xl border border-emerald-200 bg-white px-4 py-3 text-sm text-gray-800 shadow-sm focus:outline-none focus:ring-2 focus:ring-brand-500"
              />
              <button
                type="button"
                onClick={() => { void handleSaveJob() }}
                disabled={saveLoading || !saveName.trim() || !totalOk}
                className="flex items-center justify-center gap-2 px-5 py-3 rounded-xl bg-emerald-600 text-white text-sm font-semibold hover:bg-emerald-700 disabled:opacity-50 disabled:cursor-not-allowed transition-colors"
              >
                {saveLoading ? (
                  <><Loader2 className="w-4 h-4 animate-spin" /> 正在保存…</>
                ) : (
                  <>保存岗位</>
                )}
              </button>
            </div>
            {saveError && (
              <p className="mt-2 text-xs text-red-600">{saveError}</p>
            )}
          </div>

          <div className="rounded-xl border border-amber-200 bg-amber-50 p-5">
            <div className="flex items-start justify-between gap-4">
              <div>
                <h3 className="font-semibold text-amber-900">毕业年份筛选</h3>
                <p className="text-xs text-amber-700 mt-1">
                  可选。实习或校招岗位限定毕业届别时使用。
                </p>
              </div>
              <label className="inline-flex items-center gap-2 text-sm font-medium text-amber-900">
                <input
                  type="checkbox"
                  checked={graduationFilter.enabled}
                  onChange={e => toggleGraduationFilter(e.target.checked)}
                  className="rounded border-amber-300 text-brand-600 focus:ring-brand-500"
                />
                启用毕业年份筛选
              </label>
            </div>

            {graduationFilter.enabled && (
              <div className="mt-4 space-y-4">
                <div>
                  <p className="text-xs font-semibold text-amber-800 uppercase tracking-wider mb-2">
                    符合要求的毕业年份
                  </p>
                  <div className="flex flex-wrap gap-2">
                    {SUGGESTED_YEARS.map(year => {
                      const active = graduationFilter.accepted_years.includes(year)
                      return (
                        <button
                          key={year}
                          type="button"
                          onClick={() => active ? removeYear(year) : addYear(String(year))}
                          className={`px-3 py-1 rounded-full text-xs font-medium transition-colors ${
                            active
                              ? 'bg-brand-600 text-white'
                              : 'bg-white border border-amber-200 text-amber-800 hover:border-brand-300'
                          }`}
                        >
                          {year}
                        </button>
                      )
                    })}
                  </div>
                </div>

                <div className="flex flex-col sm:flex-row gap-2 sm:items-center">
                  <input
                    type="number"
                    min={2000}
                    max={2100}
                    value={yearInput}
                    onChange={e => setYearInput(e.target.value)}
                    placeholder="输入其他年份"
                    className="w-full sm:w-44 text-sm border border-amber-200 rounded-lg px-3 py-2 focus:outline-none focus:ring-1 focus:ring-brand-500"
                  />
                  <button
                    type="button"
                    onClick={() => addYear(yearInput)}
                    className="px-3 py-2 rounded-lg bg-white border border-amber-200 text-sm text-amber-900 hover:border-brand-300 transition-colors"
                  >
                    添加年份
                  </button>
                  <p className="text-xs text-amber-700">
                    毕业年份不明确或推断依据不足的简历会转人工复核。
                  </p>
                </div>

                {graduationFilter.accepted_years.length > 0 && (
                  <div className="flex flex-wrap gap-2">
                    {graduationFilter.accepted_years.map(year => (
                      <button
                        key={year}
                        type="button"
                        onClick={() => removeYear(year)}
                        className="inline-flex items-center gap-1 px-3 py-1 rounded-full bg-white border border-amber-200 text-xs text-amber-900 hover:border-red-300"
                      >
                        {year}
                        <Trash2 className="w-3 h-3" />
                      </button>
                    ))}
                  </div>
                )}

                {yearError && <p className="text-xs text-red-600">{yearError}</p>}
                {!graduationFilterValid && (
                  <p className="text-xs text-red-600 font-medium">
                    请至少添加一个符合要求的毕业年份。
                  </p>
                )}
              </div>
            )}
          </div>

          <div className="rounded-xl border border-blue-200 bg-blue-50 p-5">
            <div className="flex items-start justify-between mb-1">
              <h3 className="font-semibold text-blue-800">评分标准</h3>
              <span className={`text-xs font-semibold px-2 py-0.5 rounded-full ${
                totalOk ? 'bg-green-100 text-green-700' : 'bg-red-100 text-red-700'
              }`}>
                {total} / 100 分
              </span>
            </div>
            <p className="text-xs text-blue-600 mb-4">
              可调整维度名称、说明和分值，总分必须为 100 分。
            </p>

            <div className="space-y-2">
              {dims.map((dim, idx) => (
                <div key={dim.name} className="rounded-lg bg-white border border-blue-100 px-4 py-3 space-y-2">
                  <div className="flex items-center gap-2">
                    <input
                      type="text"
                      value={dim.label}
                      onChange={e => updateLabel(idx, e.target.value)}
                      className="flex-1 min-w-0 text-sm font-medium text-gray-900 bg-transparent border-b border-transparent hover:border-gray-300 focus:border-brand-500 focus:outline-none py-0.5"
                      placeholder="维度名称"
                    />
                    <div className="flex items-center gap-1 shrink-0">
                      <input
                        type="number"
                        min={1}
                        max={100}
                        value={dim.max_points}
                        onChange={e => updatePts(idx, e.target.value)}
                        className="w-14 text-center text-sm font-semibold rounded-lg border border-blue-200 bg-brand-50 text-brand-700 focus:outline-none focus:ring-1 focus:ring-brand-500 py-1"
                      />
                      <span className="text-xs text-gray-400">分</span>
                    </div>
                    <button
                      type="button"
                      onClick={() => removeDim(idx)}
                      className="shrink-0 p-1 rounded-lg text-gray-300 hover:text-red-500 hover:bg-red-50 transition-colors"
                      title="删除维度"
                    >
                      <Trash2 className="w-4 h-4" />
                    </button>
                  </div>
                  <input
                    type="text"
                    value={dim.description}
                    onChange={e => updateDescription(idx, e.target.value)}
                    className="w-full text-xs text-gray-500 bg-transparent border-b border-transparent hover:border-gray-200 focus:border-brand-400 focus:outline-none py-0.5"
                    placeholder="填写这个维度的评分依据"
                  />
                </div>
              ))}
            </div>

            {!showAddForm ? (
              <button
                type="button"
                onClick={() => { setShowAddForm(true); setAddError(null) }}
                className="mt-3 flex items-center gap-1.5 text-xs text-blue-600 hover:text-blue-800 font-medium"
              >
                <Plus className="w-3.5 h-3.5" /> 添加维度
              </button>
            ) : (
              <div className="mt-3 rounded-lg bg-white border border-blue-200 px-4 py-3 space-y-2">
                <p className="text-xs font-semibold text-gray-600">新增评分维度</p>
                <input
                  type="text"
                  value={newDim.label}
                  onChange={e => setNewDim(d => ({ ...d, label: e.target.value }))}
                  placeholder="维度名称（例如沟通能力）"
                  className="w-full text-sm border border-gray-200 rounded-lg px-3 py-1.5 focus:outline-none focus:ring-1 focus:ring-brand-500"
                />
                <input
                  type="text"
                  value={newDim.description}
                  onChange={e => setNewDim(d => ({ ...d, description: e.target.value }))}
                  placeholder="用一句话描述评分标准"
                  className="w-full text-sm border border-gray-200 rounded-lg px-3 py-1.5 focus:outline-none focus:ring-1 focus:ring-brand-500"
                />
                <div className="flex items-center gap-2">
                  <input
                    type="number"
                    min={1}
                    max={100}
                    value={newDim.max_points}
                    onChange={e => setNewDim(d => ({ ...d, max_points: e.target.value }))}
                    placeholder="分值"
                    className="w-24 text-sm border border-gray-200 rounded-lg px-3 py-1.5 focus:outline-none focus:ring-1 focus:ring-brand-500"
                  />
                  <span className="text-xs text-gray-400">分</span>
                </div>
                {addError && <p className="text-xs text-red-600">{addError}</p>}
                <div className="flex gap-2 pt-1">
                  <button
                    type="button"
                    onClick={handleAddDim}
                    className="px-3 py-1.5 rounded-lg bg-brand-600 text-white text-xs font-semibold hover:bg-brand-700 transition-colors"
                  >
                    添加
                  </button>
                  <button
                    type="button"
                    onClick={() => { setShowAddForm(false); setNewDim(EMPTY_NEW_DIM); setAddError(null) }}
                    className="px-3 py-1.5 rounded-lg border border-gray-200 text-xs text-gray-600 hover:bg-gray-50 transition-colors"
                  >
                    取消
                  </button>
                </div>
              </div>
            )}

            {!totalOk && (
              <p className="mt-3 text-xs text-red-600 font-medium">
                各维度分值之和必须为 100 分，当前为 {total} 分。
              </p>
            )}
          </div>

          <div className="flex justify-end">
            <button
              type="button"
              onClick={handleProceed}
              disabled={!totalOk || !graduationFilterValid || dims.length === 0}
              className="flex items-center gap-2 px-6 py-3 rounded-xl bg-brand-600 text-white font-semibold text-sm hover:bg-brand-700 disabled:opacity-50 disabled:cursor-not-allowed transition-colors shadow-md"
            >
              确认评分标准，上传简历 <ChevronRight className="w-4 h-4" />
            </button>
          </div>
        </div>
      )}
      </div>}
    </div>
  )
}
