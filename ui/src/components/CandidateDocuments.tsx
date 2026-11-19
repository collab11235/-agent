import { useEffect, useState } from 'react'
import { isAxiosError } from 'axios'
import { api, getHistoryOriginalDocxUrl, getHistoryOriginalPdfUrl, getHistoryReportUrl } from '../api/client'
import { WorkbenchDialog } from './WorkbenchDialog'

export interface DocumentRecord {
  batchId: string
  candidateId: string
  name?: string | null
  fileName: string
  hasReport: boolean
  hasOriginalPdf?: boolean
  hasOriginalDocx?: boolean
  fingerprint?: string | null
}

export function CandidateDocuments({ row, initialView, onClose, onRestored }: {
  row: DocumentRecord; initialView: 'original' | 'report'; onClose: () => void; onRestored: () => void
}) {
  const [view, setView] = useState(initialView)
  const [format, setFormat] = useState(row.hasOriginalPdf ? 'pdf' : row.hasOriginalDocx ? 'docx' : '')
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState('')
  const [previewError, setPreviewError] = useState(false)
  const original = format === 'pdf' ? getHistoryOriginalPdfUrl(row.batchId, row.candidateId)
    : format === 'docx' ? getHistoryOriginalDocxUrl(row.batchId, row.candidateId) : ''
  const report = getHistoryReportUrl(row.batchId, row.candidateId, 'html')
  const src = view === 'original' ? original : report
  useEffect(() => setPreviewError(false), [src])

  async function restore(file?: File) {
    if (!file) return
    if (file.size > 20 * 1024 * 1024) { setMessage('单份简历不能超过 20 MiB。'); return }
    setMessage('')
    setBusy(true)
    try {
      const form = new FormData()
      form.append('file', file)
      const { data } = await api.put('/api/history/' + row.batchId + '/candidates/' + row.candidateId + '/original', form)
      setFormat(data.format)
      setMessage('文件已与初次上传的指纹核对，原件已恢复。')
      onRestored()
    } catch (err) {
      const detail = isAxiosError(err) ? err.response?.data?.detail : null
      setMessage(typeof detail === 'string' ? detail : '补传失败，请重试。')
    } finally { setBusy(false) }
  }
  return <WorkbenchDialog wide title={(row.name || row.fileName) + ' · 文档查看'} description={row.fileName} busy={busy} onClose={onClose}>
    <div className="space-y-4">
      <div className="flex gap-2 border-b border-slate-200 pb-3">
        <button className="work-button" aria-pressed={view === 'original'} onClick={() => setView('original')}>简历原件</button>
        <button className="work-button" aria-pressed={view === 'report'} disabled={!row.hasReport} onClick={() => setView('report')}>分析报告</button>
      </div>
      {src ? <>
        <div className="flex items-center justify-between">
          <strong>{view === 'report' ? '分析报告' : format === 'pdf' ? 'PDF 原件' : 'Word 正文预览'}</strong>
          <div className="flex gap-2"><a className="work-button" href={src} target="_blank" rel="noreferrer">单独打开</a>
            <a className="work-button" href={view === 'report' ? getHistoryReportUrl(row.batchId, row.candidateId, 'docx') : original + '?download=true'}>
              {view === 'report' ? '下载 Word 报告' : '下载原件'}</a></div>
        </div>
        {previewError ? <p className="work-alert work-alert-warning">预览暂不可用，可下载文件后打开。</p> :
          <iframe key={src} className="w-full rounded-lg border border-slate-200 bg-white" style={{ height: '49vh' }}
            title={view === 'report' ? '分析报告预览' : '简历原件预览'} src={src}
            onError={() => setPreviewError(true)}
            onLoad={e => {
              try { if (e.currentTarget.contentDocument?.contentType === 'application/json') setPreviewError(true) }
              catch { /* Native PDF viewers may isolate the embedded document. */ }
            }} />}
      </> : <div className="space-y-3 rounded-lg bg-slate-50 p-4">
        <strong>此历史记录未保存原件</strong>
        {row.hasReport && <p className="work-muted">已生成的报告可在“分析报告”中查看。</p>}
        {!import.meta.env.VITE_HOPEWISE_REMOTE_PREVIEW && (row.fingerprint ? <label className="block text-sm">补传初次上传的同一份文件
          <input type="file" className="mt-2 block" accept=".pdf,.docx" disabled={busy} onChange={e => {
            const file = e.target.files?.[0]; e.target.value = ''; void restore(file)
          }} /></label> : <p className="work-muted">旧记录缺少文件指纹，无法核验补传原件。</p>)}
      </div>}
      {message && <p role="status" className="work-muted">{message}</p>}
    </div>
  </WorkbenchDialog>
}
