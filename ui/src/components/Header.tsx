import { FileText } from 'lucide-react'

export function Header() {
  return <header className="bg-slate-900 text-white">
    <div className="mx-auto max-w-6xl px-4 sm:px-6 h-[68px] flex items-center gap-3">
      <span className="rounded-lg bg-blue-600 p-2"><FileText aria-hidden="true" size={19} /></span>
      <span className="text-lg font-semibold">简历分析 Agent</span>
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
