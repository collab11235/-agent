import { useEffect, useRef, useState, type ReactNode } from 'react'

export function RowMenu({ children }: { children: ReactNode }) {
  const [open, setOpen] = useState(false)
  const root = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (!open) return
    function outside(event: PointerEvent) {
      if (!root.current?.contains(event.target as Node)) setOpen(false)
    }
    document.addEventListener('pointerdown', outside)
    return () => document.removeEventListener('pointerdown', outside)
  }, [open])
  return <div ref={root} className="relative inline-block" onKeyDown={event => {
    if (event.key === 'Escape') { setOpen(false); root.current?.querySelector('button')?.focus() }
  }} onBlur={event => { if (!event.currentTarget.contains(event.relatedTarget)) setOpen(false) }}>
    <button className="history-action" type="button" aria-expanded={open} onClick={() => setOpen(!open)}>更多 ▾</button>
    {open && <div className="absolute right-0 top-full z-20 mt-1 grid min-w-36 gap-1 rounded-lg border border-slate-200 bg-white p-1.5 shadow-lg"
      onClick={() => setOpen(false)}>{children}</div>}
  </div>
}
