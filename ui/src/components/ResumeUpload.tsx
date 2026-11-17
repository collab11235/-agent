import React, { useCallback, useRef, useState } from 'react'
import { Upload, FileText, X, ChevronRight, Loader2, AlertCircle } from 'lucide-react'
import type { ScoringSchema } from '../types'
import { processResumes } from '../api/client'
import { isAxiosError } from 'axios'

interface Props {
  jdText: string
  scoringSchema: ScoringSchema
  interviewFocus: string
  hardGates: string[]
  overrideHardGates: boolean
  savedJobName?: string
  onBack: () => void
  uploading: boolean
  onUploadProgress: (progress: number | null) => void
  onProcessingStarted: (sessionId: string, totalFiles: number, skipped: string[]) => void
  onUploadFailed: (message: string) => void
}

export const ResumeUpload: React.FC<Props> = ({
  jdText,
  scoringSchema,
  interviewFocus,
  hardGates,
  overrideHardGates,
  savedJobName,
  onBack,
  uploading,
  onUploadProgress,
  onProcessingStarted,
  onUploadFailed,
}) => {
  const [files, setFiles] = useState<File[]>([])
  const [dragging, setDragging] = useState(false)
  const loading = uploading
  const submitting = useRef(false)
  const [error, setError] = useState<string | null>(null)
  const [focus, setFocus] = useState('')
  const [forceReanalysis, setForceReanalysis] = useState(false)
  const inputRef = useRef<HTMLInputElement>(null)

  const addFiles = (incoming: FileList | null) => {
    if (!incoming || loading) return
    const selected = Array.from(incoming)
    setFiles(prev => [...prev, ...selected])
  }
  const invalidFiles = files.filter(f => !/\.(pdf|docx)$/i.test(f.name) || f.size === 0 || f.size > 20 * 1024 ** 2)
  const limitError = files.length > 60 ? '每批最多上传 60 份简历。' :
    files.reduce((sum, f) => sum + f.size, 0) > 200 * 1024 ** 2 ? '每批总大小不能超过 200 MiB。' :
    invalidFiles.length ? '请移除空文件、超过 20 MiB 的文件和非 PDF/DOCX 文件。' : null

  const removeFile = (idx: number) => setFiles(prev => prev.filter((_, i) => i !== idx))

  const onDrop = useCallback((e: React.DragEvent) => {
    e.preventDefault()
    setDragging(false)
    addFiles(e.dataTransfer.files)
  }, [loading])

  const handleSubmit = async () => {
    if (!files.length || limitError || loading || submitting.current) return
    submitting.current = true
    onUploadProgress(0)
    setError(null)
    try {
      const res = await processResumes(jdText, files, scoringSchema, savedJobName, interviewFocus,
        focus.trim(), overrideHardGates ? hardGates : undefined, forceReanalysis,
        event => onUploadProgress(event.total ? Math.round(event.loaded / event.total * 100) : 0))
      setFiles([])
      onProcessingStarted(res.session_id, res.total_files, res.skipped || [])
    } catch (e) {
      const detail = isAxiosError(e) ? e.response?.data?.detail : null
      const msg = typeof detail === 'string' ? detail : '提交分析任务失败，请重试。'
      setError(msg)
      onUploadFailed(msg)
    } finally {
      submitting.current = false
      onUploadProgress(null)
    }
  }

  return (
    <div className="work-page pt-4 grid gap-4 md:grid-cols-[1.5fr_1fr] items-start">
      <section className="work-card space-y-3">
        <div className="flex items-center justify-between gap-2"><h2 className="work-heading">上传简历</h2>
          <span className="rounded-full bg-slate-100 px-2.5 py-1 text-xs font-semibold text-slate-600">PDF / DOCX</span>
        </div>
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
            <h2 className="work-heading">本次核验</h2>
            <p className="work-muted">岗位必备项会在每位候选人的报告里逐项展示。</p>
          </div></div>
          <div>
            <h3 className="text-sm font-medium">已确认硬门槛</h3>
            {hardGates.length
              ? <ul className="work-muted list-disc pl-5">{hardGates.map(gate => <li key={gate}>{gate}</li>)}</ul>
              : <p className="work-muted">未设置</p>}
          </div>
          {interviewFocus && <p className="work-muted whitespace-pre-wrap">岗位面试重点　{interviewFocus}</p>}
          <label className="block text-sm">本轮重点（可选，仅用于追问）
            <textarea className="work-input mt-1 block w-full" maxLength={500} rows={3}
              placeholder="例如：终面多问一次事故复盘" value={focus}
              onChange={event => setFocus(event.target.value)} />
          </label>
        </fieldset>
        <section className="work-card space-y-3">
          <label className="flex items-center gap-2 text-sm font-medium text-slate-800">
            <input type="checkbox" checked={forceReanalysis} disabled={loading}
              onChange={event => setForceReanalysis(event.target.checked)} aria-describedby="analysis-cache-help" />
            重新调用模型分析
          </label>
          <p id="analysis-cache-help" className="work-muted">默认复用相同简历和岗位配置的分析。勾选后，本轮跳过简历分析缓存，重新调用模型。</p>
          <div className="flex flex-wrap gap-2">
            <button type="button" onClick={handleSubmit} disabled={loading || Boolean(limitError) || files.length === 0} className="work-button work-primary">
              {loading ? <><Loader2 className="w-4 h-4 animate-spin mr-1.5" />正在提交…</> : <>提交分析{files.length ? ` · ${files.length} 份` : ''}<ChevronRight className="w-4 h-4 ml-1" /></>}
            </button>
            <button type="button" onClick={onBack} disabled={loading} className="work-button">编辑岗位配置</button>
          </div>
        </section>
      </div>
    </div>
  )
}
