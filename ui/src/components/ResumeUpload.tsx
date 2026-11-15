import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Upload, FileText, X, ChevronRight, Loader2, AlertCircle } from 'lucide-react'
import type { AnalysisTheme, GraduationYearFilterConfig, JDStructured, ScoringSchema } from '../types'
import { processResumes } from '../api/client'
import { THEME_NAMES } from './ThemeSettings'
import { isAxiosError } from 'axios'

interface Props {
  jdText: string
  jdStructured: JDStructured
  scoringSchema: ScoringSchema
  graduationFilter: GraduationYearFilterConfig
  theme: AnalysisTheme
  savedJobName?: string
  onBack: () => void
  onProcessingStarted: (sessionId: string, totalFiles: number, skipped: string[]) => void
}

export const ResumeUpload: React.FC<Props> = ({
  jdText,
  jdStructured,
  scoringSchema,
  graduationFilter,
  theme,
  savedJobName,
  onBack,
  onProcessingStarted,
}) => {
  const [files, setFiles] = useState<File[]>([])
  const [dragging, setDragging] = useState(false)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const defaults = useMemo(() => [...new Set(jdStructured.required_skills.map(s => s.trim()))]
    .filter(skill => skill.length >= 2 && skill.length <= 145 && !/[,，;；?？\r\n]|但|然而|除外/.test(skill))
    .slice(0, 5).map(skill => ({ requirement: skill, statement: `本人没有${skill}经验` })), [jdStructured])
  const [overrides, setRules] = useState<typeof defaults | null>(null)
  const rules = overrides ?? defaults
  useEffect(() => setRules(null), [defaults, theme])
  const [editingRules, setEditingRules] = useState(false)
  const inputRef = useRef<HTMLInputElement>(null)

  const addFiles = (incoming: FileList | null) => {
    if (!incoming || loading) return
    setFiles(prev => [...prev, ...Array.from(incoming)])
  }
  const invalidFiles = files.filter(f => !/\.(pdf|docx)$/i.test(f.name) || f.size === 0 || f.size > 20 * 1024 ** 2)
  const limitError = rules.some(r => r.requirement.trim().length < 2 || r.statement.trim().length < 6)
    ? '请填写岗位硬条件和对应的明确否定自述。' :
    files.length > 60 ? '每批最多上传 60 份简历。' :
    files.reduce((sum, f) => sum + f.size, 0) > 200 * 1024 ** 2 ? '每批总大小不能超过 200 MiB。' :
    invalidFiles.length ? '请移除空文件、超过 20 MiB 的文件和非 PDF/DOCX 文件。' :
    theme.preset === 'custom' && (!theme.title.trim() || !theme.focus.trim()) ? '请返回上一页填写主题名称和核验要求。' : null

  const removeFile = (idx: number) => setFiles(prev => prev.filter((_, i) => i !== idx))

  const onDrop = useCallback((e: React.DragEvent) => {
    e.preventDefault()
    setDragging(false)
    addFiles(e.dataTransfer.files)
  }, [loading])

  const handleSubmit = async () => {
    if (!files.length || limitError || loading) return
    setLoading(true)
    setError(null)
    try {
      const res = await processResumes(jdText, files, scoringSchema, graduationFilter, theme, savedJobName, rules)
      onProcessingStarted(res.session_id, res.total_files, res.skipped || [])
    } catch (e) {
      const detail = isAxiosError(e) ? e.response?.data?.detail : null
      const msg = typeof detail === 'string' ? detail : '启动简历筛选失败，请重试。'
      setError(msg)
    } finally {
      setLoading(false)
    }
  }

  return (
    <div className="work-page pt-4 grid gap-4 md:grid-cols-[1.5fr_1fr] items-start">
      <section className="work-card space-y-3">
        <div className="flex items-center justify-between gap-2"><h2 className="work-heading">上传简历</h2>
          <span className="rounded-full bg-slate-100 px-2.5 py-1 text-xs font-semibold text-slate-600">PDF / DOCX</span>
        </div>
        {graduationFilter.enabled && <p className="work-muted">毕业年份：{graduationFilter.accepted_years.join('、')}</p>}
      {/* Drop zone */}
      <div
        onDragOver={e => { e.preventDefault(); setDragging(true) }}
        onDragLeave={() => setDragging(false)}
        onDrop={onDrop}
        className={`relative border-2 border-dashed rounded-xl p-5 sm:p-8 text-center transition-colors ${
          dragging ? 'border-brand-500 bg-brand-50' : 'border-gray-300 bg-white hover:border-brand-400 hover:bg-gray-50'
        }`}
      >
        <input
          ref={inputRef}
          type="file"
          multiple
          accept=".pdf,.docx"
          className="hidden" disabled={loading} aria-label="简历文件"
          onChange={e => { addFiles(e.target.files); e.target.value = '' }}
        />
        <Upload className={`w-10 h-10 mx-auto mb-3 ${dragging ? 'text-brand-500' : 'text-gray-400'}`} />
        <p className="text-gray-600 font-medium">将简历拖到这里</p>
        <button type="button" className="work-button mt-2" disabled={loading} onClick={() => inputRef.current?.click()}>选择文件</button>
        <p className="text-gray-500 text-sm mt-1">PDF · DOCX · 最多 60 份 · 单份 20 MiB · 每批 200 MiB</p>
      </div>

      {/* File list */}
      {files.length > 0 && (
        <div className="mt-4">
          <div className="flex items-center justify-between mb-2">
            <p className="text-sm font-semibold text-gray-700">已选 {files.length} 份简历</p>
            <button disabled={loading} onClick={() => setFiles([])} className="text-xs text-red-500 hover:text-red-700">清空</button>
          </div>
          <div className="max-h-64 overflow-y-auto space-y-1 scrollbar-thin pr-1">
            {files.map((f, i) => (
              <div key={i} className="flex items-center justify-between bg-white border border-gray-100 rounded-lg px-3 py-2 text-sm">
                <div className="flex items-center gap-2 min-w-0">
                  <FileText className="w-4 h-4 text-brand-500 flex-shrink-0" />
                  <span className={invalidFiles.includes(f) ? 'truncate text-red-700' : 'truncate text-gray-700'}>{f.name}</span>
                  <span className="text-gray-400 text-xs flex-shrink-0">{(f.size / 1024).toFixed(0)} KB</span>
                </div>
                <button disabled={loading} aria-label={`移除 ${f.name}`} onClick={() => removeFile(i)} className="ml-2 flex-shrink-0 text-gray-400 hover:text-red-500">
                  <X className="w-4 h-4" />
                </button>
              </div>
            ))}
          </div>
        </div>
      )}

      {(limitError || error) && (
        <div className="mt-4 flex items-start gap-2 rounded-lg bg-red-50 border border-red-200 px-4 py-3 text-sm text-red-700">
          <AlertCircle className="w-4 h-4 mt-0.5 flex-shrink-0" />
          {limitError || error}
        </div>
      )}

      </section>
      <div className="space-y-4">
        <fieldset disabled={loading} className="work-card space-y-3">
          <div className="flex items-start justify-between gap-2"><div>
            <h2 className="work-heading">初筛条件</h2>
            <p className="work-muted">按岗位必备技能准备，主题提供核验重点。</p>
          </div><span className="rounded-full bg-emerald-50 text-emerald-800 px-2 py-1 text-xs font-semibold whitespace-nowrap">{overrides ? '本轮调整' : '自动提取'}</span></div>
          {rules.length ? <ul className="divide-y divide-slate-100">
            {rules.map((r, i) => <li key={i} className="py-2 flex items-start justify-between gap-2 text-sm"><strong>{r.requirement || '待填写条件'}</strong>
              <span className="shrink-0 rounded-full bg-rose-50 px-2 py-1 text-xs text-rose-800">硬条件</span></li>)}
          </ul> : <p className="work-muted">当前没有会提前结束的硬条件。</p>}
          <div className="rounded-lg bg-blue-50 p-2.5 text-sm text-blue-900">
            <strong>核验重点：</strong>{theme.focus || (theme.title || THEME_NAMES[theme.preset])}
          </div>
          <div className="flex flex-wrap gap-2">
            <button type="button" className="work-button" aria-expanded={editingRules} onClick={() => setEditingRules(v => !v)}>{editingRules ? '收起条件' : '调整条件'}</button>
            {overrides && <button type="button" className="work-button" onClick={() => setRules(null)}>恢复自动</button>}
          </div>
          {editingRules && <div className="space-y-3">
            {rules.map((rule, index) => <div className="space-y-1" key={index}>
              <label className="block text-sm">岗位硬条件<input className="work-input block w-full" value={rule.requirement} maxLength={150}
                onChange={e => setRules(rules.map((r,i)=>i === index ? { ...r, requirement:e.target.value } : r))} /></label>
              <label className="block text-sm">明确否定自述<input className="work-input block w-full" value={rule.statement} maxLength={160}
                onChange={e => setRules(rules.map((r,i)=>i === index ? { ...r, statement:e.target.value } : r))} /></label>
              <button type="button" className="text-sm text-red-700" onClick={() => setRules(rules.filter((_,i)=>i !== index))}>移除条件</button>
            </div>)}
            {rules.length < 5 && <button type="button" className="work-button" onClick={() => setRules([...rules, { requirement:'', statement:'' }])}>添加硬条件</button>}
          </div>}
        </fieldset>
        <section className="work-card space-y-3">
          <p className="work-muted">有明确反证才提前结束；缺少证据不作不匹配处理。</p>
          <div className="flex flex-wrap gap-2">
            <button type="button" onClick={handleSubmit} disabled={loading || Boolean(limitError) || files.length === 0} className="work-button work-primary">
              {loading ? <><Loader2 className="w-4 h-4 animate-spin mr-1.5" />正在提交…</> : <>开始分析{files.length ? ` · ${files.length} 份` : ''}<ChevronRight className="w-4 h-4 ml-1" /></>}
            </button>
            <button type="button" onClick={onBack} disabled={loading} className="work-button">编辑岗位配置</button>
          </div>
        </section>
      </div>
    </div>
  )
}
