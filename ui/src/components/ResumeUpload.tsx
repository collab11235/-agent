import React, { useCallback, useRef, useState } from 'react'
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
  const [screen, setScreen] = useState(false)
  const [rules, setRules] = useState([{ requirement: '', statement: '' }])
  const inputRef = useRef<HTMLInputElement>(null)

  const addFiles = (incoming: FileList | null) => {
    if (!incoming) return
    setFiles(prev => [...prev, ...Array.from(incoming)])
  }
  const invalidFiles = files.filter(f => !/\.(pdf|docx)$/i.test(f.name) || f.size === 0 || f.size > 20 * 1024 ** 2)
  const limitError = screen && rules.some(r => r.requirement.trim().length < 2 || r.statement.trim().length < 6)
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
  }, [])

  const handleSubmit = async () => {
    if (!files.length || limitError || loading) return
    setLoading(true)
    setError(null)
    try {
      const res = await processResumes(jdText, files, scoringSchema, graduationFilter, theme, savedJobName, screen ? rules : [])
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
    <div className="max-w-4xl mx-auto px-4 py-10">
      <div className="text-center mb-8">
        <div className="inline-flex items-center justify-center w-14 h-14 rounded-2xl bg-brand-600 mb-4">
          <Upload className="w-7 h-7 text-white" />
        </div>
        <h1 className="text-3xl font-bold text-gray-900">上传简历</h1>
        <p className="text-gray-500 mt-2">
          支持 PDF 和 DOCX &nbsp;·&nbsp; 支持批量上传
        </p>
        <div className="mt-2 inline-flex items-center gap-2 px-3 py-1 rounded-full bg-brand-50 border border-brand-100 text-xs text-brand-700">
          <span className="font-medium">岗位：</span> {jdStructured.role_title}
          <span className="font-medium">主题：</span> {theme.title || THEME_NAMES[theme.preset]}
        </div>
        {graduationFilter.enabled && graduationFilter.accepted_years.length > 0 && (
          <div className="mt-2 inline-flex items-center gap-2 px-3 py-1 rounded-full bg-amber-50 border border-amber-100 text-xs text-amber-700">
            <span className="font-medium">毕业年份：</span> {graduationFilter.accepted_years.join(', ')}
          </div>
        )}
      </div>

      <fieldset disabled={loading} className="mb-5 space-y-3 rounded-xl border bg-white p-4">
        <label className="flex items-center gap-2 font-semibold">
          <input type="checkbox" checked={screen} onChange={e => setScreen(e.target.checked)} /> 分层初筛
        </label>
        {screen && <>
          <p className="text-sm text-gray-600">只有简历中出现与下方设置一致的独立否定句才提前结束。缺少信息的简历继续深评。</p>
          {rules.map((rule, index) => <div key={index} className="flex flex-wrap items-end gap-2">
            {(['requirement', 'statement'] as const).map(key => <label className="flex-1 min-w-48 text-sm" key={key}>
              {key === 'requirement' ? '岗位硬条件' : '可提前结束的候选人自述'}
              <input value={rule[key]} maxLength={key === 'requirement' ? 150 : 160}
                placeholder={key === 'requirement' ? '例如：做过 Python 项目' : '例如：本人没有 Python 项目经验'}
                className="block w-full rounded-lg border px-2 py-2" onChange={e => {
                  const value = e.target.value
                  setRules(items => items.map((item, i) => i === index ? { ...item, [key]: value } : item))
                }} />
            </label>)}
            {rules.length > 1 && <button type="button" className="p-2 text-sm text-red-700"
              onClick={() => setRules(items => items.filter((_, i) => i !== index))}>删除</button>}
          </div>)}
          {rules.length < 5 && <button type="button" className="text-sm text-brand-700"
            onClick={() => setRules(items => [...items, { requirement: '', statement: '' }])}>添加硬条件</button>}
        </>}
      </fieldset>

      {/* Drop zone */}
      <div
        onDragOver={e => { e.preventDefault(); setDragging(true) }}
        onDragLeave={() => setDragging(false)}
        onDrop={onDrop}
        onClick={() => inputRef.current?.click()}
        className={`relative border-2 border-dashed rounded-2xl p-10 text-center cursor-pointer transition-colors ${
          dragging ? 'border-brand-500 bg-brand-50' : 'border-gray-300 bg-white hover:border-brand-400 hover:bg-gray-50'
        }`}
      >
        <input
          ref={inputRef}
          type="file"
          multiple
          accept=".pdf,.docx"
          className="hidden"
          onChange={e => addFiles(e.target.files)}
        />
        <Upload className={`w-10 h-10 mx-auto mb-3 ${dragging ? 'text-brand-500' : 'text-gray-400'}`} />
        <p className="text-gray-600 font-medium">将简历拖到这里，或<span className="text-brand-600">选择文件</span></p>
        <p className="text-gray-500 text-sm mt-1">PDF · DOCX · 最多 60 份 · 单份 20 MiB · 每批 200 MiB</p>
      </div>

      {/* File list */}
      {files.length > 0 && (
        <div className="mt-4">
          <div className="flex items-center justify-between mb-2">
            <p className="text-sm font-semibold text-gray-700">已选 {files.length} 份简历</p>
            <button onClick={() => setFiles([])} className="text-xs text-red-500 hover:text-red-700">清空</button>
          </div>
          <div className="max-h-64 overflow-y-auto space-y-1 scrollbar-thin pr-1">
            {files.map((f, i) => (
              <div key={i} className="flex items-center justify-between bg-white border border-gray-100 rounded-lg px-3 py-2 text-sm">
                <div className="flex items-center gap-2 min-w-0">
                  <FileText className="w-4 h-4 text-brand-500 flex-shrink-0" />
                  <span className={invalidFiles.includes(f) ? 'truncate text-red-700' : 'truncate text-gray-700'}>{f.name}</span>
                  <span className="text-gray-400 text-xs flex-shrink-0">{(f.size / 1024).toFixed(0)} KB</span>
                </div>
                <button onClick={() => removeFile(i)} className="ml-2 flex-shrink-0 text-gray-400 hover:text-red-500">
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

      <div className="mt-6 flex justify-between">
        <button type="button" onClick={onBack} disabled={loading}
          className="px-4 py-2 rounded-xl border border-gray-300 text-sm disabled:opacity-50">返回主题和岗位设置</button>
        <button
          onClick={handleSubmit}
          disabled={loading || Boolean(limitError) || files.length === 0}
          className="flex items-center gap-2 px-6 py-3 rounded-xl bg-brand-600 text-white font-semibold text-sm hover:bg-brand-700 disabled:opacity-50 disabled:cursor-not-allowed transition-colors shadow-md"
        >
          {loading ? (
            <><Loader2 className="w-4 h-4 animate-spin" /> 正在开始筛选…</>
          ) : (
            <>开始评分 {files.length > 0 && `(${files.length})`} <ChevronRight className="w-4 h-4" /></>
          )}
        </button>
      </div>
    </div>
  )
}
