import { FileText } from 'lucide-react'
import { useEffect, useState } from 'react'
import { api } from '../api/client'

type Health = { status: 'ok' | 'error' | 'checking'; detail: string }
const checking: Health = { status: 'checking', detail: '正在检测。' }

function StatusBadge({ title, health }: { title: string; health: Health }) {
  const colors = {
    ok: 'border-emerald-400/30 bg-emerald-400/10 text-emerald-100',
    error: 'border-red-400/40 bg-red-400/10 text-red-100',
    checking: 'border-slate-500 bg-slate-800 text-slate-200',
  }
  return <span title={health.detail} className={`inline-flex items-center gap-1.5 whitespace-nowrap rounded-full border px-2.5 py-1 text-xs font-medium ${colors[health.status]}`}>
    <span aria-hidden="true" className={`size-1.5 rounded-full ${health.status === 'ok' ? 'bg-emerald-300' : health.status === 'error' ? 'bg-red-300' : 'bg-slate-400 animate-pulse'}`} />
    {title} {health.status === 'ok' ? '正常' : health.status === 'error' ? '异常' : '检测中'}
    <span className="sr-only">{health.detail}</span>
  </span>
}

function HeaderStatus() {
  const [system, setSystem] = useState(checking)
  const [model, setModel] = useState(checking)
  const [configurationRevision, setConfigurationRevision] = useState(0)

  useEffect(() => {
    const refresh = () => { setModel(checking); setConfigurationRevision(value => value + 1) }
    window.addEventListener('hopewise:model-config-saved', refresh)
    return () => window.removeEventListener('hopewise:model-config-saved', refresh)
  }, [])

  useEffect(() => {
    const controller = new AbortController()
    async function poll() {
      try {
        const { data } = await api.get<Health>('/api/status', { signal: controller.signal, timeout: 6000 })
        if (!controller.signal.aborted) setSystem(data)
      } catch {
        if (!controller.signal.aborted) setSystem({ status: 'error', detail: '系统服务暂不可访问。' })
      }
    }
    void poll()
    const timer = window.setInterval(poll, 15000)
    return () => { controller.abort(); window.clearInterval(timer) }
  }, [])

  useEffect(() => {
    const controller = new AbortController()
    async function poll() {
      try {
        const { data } = await api.get<Health>('/api/settings/model/status', { signal: controller.signal, timeout: 30000 })
        if (!controller.signal.aborted) setModel(data)
      } catch {
        if (!controller.signal.aborted) setModel({ status: 'error', detail: '暂时无法检测模型，请检查系统连接。' })
      }
    }
    void poll()
    const timer = window.setInterval(poll, 45000)
    return () => { controller.abort(); window.clearInterval(timer) }
  }, [configurationRevision])

  return <div aria-live="polite" aria-label="运行状态" className="flex flex-wrap items-center gap-2 sm:ml-auto">
    <StatusBadge title="系统运行" health={system} />
    <StatusBadge title="模型连接" health={model} />
  </div>
}

export function Header({ children, showStatus = true }: { children?: React.ReactNode; showStatus?: boolean }) {
  return <header className="sticky top-0 z-30 bg-slate-900 text-white shadow-md">
    <div className="mx-auto px-4 py-3 sm:px-6 sm:min-h-[68px] flex flex-wrap items-center gap-x-3 gap-y-2">
      <div className="flex items-center gap-3">
        <span className="rounded-lg bg-brand-600 p-2"><FileText aria-hidden="true" size={19} /></span>
        <span className="text-lg font-semibold tracking-tight">简历分析 Agent</span>
      </div>
      <div className="ml-auto flex items-center gap-3">{children}{showStatus && <HeaderStatus />}</div>
    </div>
  </header>
}

export function WorkSteps({ current }: { current: number }) {
  return <ol aria-label="分析步骤" className="mt-4 grid grid-cols-3 overflow-hidden rounded-xl border border-slate-200 bg-white">
    {['配置与上传', '分析进度', '查看结果'].map((label, index) => {
      const active = current === index
      const complete = current > index
      const color = active ? 'bg-blue-50 text-blue-800' : complete ? 'bg-emerald-50 text-emerald-800' : 'text-slate-600'
      const badge = active ? 'bg-blue-700 text-white' : complete ? 'bg-emerald-100' : 'bg-slate-100'
      return <li key={label} aria-current={active ? 'step' : undefined}
        className={'flex justify-center items-center gap-1.5 sm:gap-2 px-1 py-3 text-xs sm:text-sm font-semibold border-r last:border-0 border-slate-200 ' + color}>
        <span className={'grid place-items-center rounded-full w-6 h-6 ' + badge}>{complete ? '✓' : index + 1}</span>{label}
      </li>
    })}
  </ol>
}
