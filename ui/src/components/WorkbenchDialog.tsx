import { useEffect, useId, useRef, type ReactNode } from 'react'
import { createPortal } from 'react-dom'
import { JobTaskNotice } from './JobParseTasks'
import { X } from 'lucide-react'

export function WorkbenchDialog({ title, description, onClose, busy, children, footer, wide }: {
  title: string
  description?: string
  onClose: () => void
  busy?: boolean
  wide?: boolean
  children: ReactNode
  footer?: ReactNode
}) {
  const dialog = useRef<HTMLDialogElement>(null)
  const titleId = useId()
  useEffect(() => {
    const node = dialog.current
    const trigger = document.activeElement
    const previousOverflow = document.body.style.overflow
    node?.showModal()
    document.body.style.overflow = 'hidden'
    return () => {
      node?.close()
      document.body.style.overflow = previousOverflow
      if (trigger instanceof HTMLElement && trigger.isConnected) trigger.focus()
    }
  }, [])

  return createPortal(<dialog ref={dialog} aria-labelledby={titleId}
    onCancel={event => { event.preventDefault(); if (!busy) onClose() }}
    className={wide ? 'work-dialog work-dialog-wide' : 'work-dialog'}>
    <div className="work-dialog-header">
      <div><h2 id={titleId} className="text-xl sm:text-2xl font-bold text-slate-900">{title}</h2>
        {description && <p className="work-muted mt-1">{description}</p>}</div>
      <button type="button" className="work-button" aria-label="关闭窗口" disabled={busy} onClick={onClose}><X size={18} /></button>
    </div>
    <div className="work-dialog-content"><JobTaskNotice inDialog />{children}</div>
    {footer && <div className="work-dialog-footer">{footer}</div>}
  </dialog>, document.body)
}
