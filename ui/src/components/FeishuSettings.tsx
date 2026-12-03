import { useEffect, useRef, useState } from 'react'
import { isAxiosError } from 'axios'
import { Loader2 } from 'lucide-react'
import { api } from '../api/client'
import { FeishuDialogueSettings } from './FeishuDialogueSettings'

type ListenerState = 'disabled' | 'starting' | 'online' | 'reconnecting' | 'error'
type VerificationState = 'waiting' | 'received' | 'passed' | 'expired'
type CredentialState = 'unchecked' | 'passed' | 'failed'
type CredentialCheck = CredentialState | 'unavailable'
type FormValues = { app_id: string; tenant_key: string; allowed_open_ids: string; workbench_url: string }
type FeishuSummary = FormValues & {
  has_app_secret: boolean
  oauth_redirect_url: string
  enabled: boolean
  configured: boolean
  credentials: CredentialState
  listener: ListenerState
  listener_detail: string
  verification: { state: VerificationState; phrase: string } | null
  card_action_verified_at: number | null
}
type Notice = { text: string; tone: 'info' | 'success' | 'error' }
type BadgeValue = { text: string; tone?: 'good' | 'warn' | 'bad' }
type Action = 'test' | 'save' | 'toggle' | 'verify'

const SETTINGS_URL = '/api/settings/feishu'
const EMPTY_FORM: FormValues = { app_id: '', tenant_key: '', allowed_open_ids: '', workbench_url: '' }
const LISTENER: Record<ListenerState | 'unavailable', BadgeValue> = {
  disabled: { text: '未启动' },
  starting: { text: '启动中', tone: 'warn' },
  online: { text: '在线', tone: 'good' },
  reconnecting: { text: '重新连接中', tone: 'warn' },
  error: { text: '监听异常', tone: 'bad' },
  unavailable: { text: '状态暂不可用', tone: 'warn' },
}
const CREDENTIALS: Record<CredentialCheck, BadgeValue> = {
  unchecked: { text: '未检测' },
  passed: { text: '通过', tone: 'good' },
  failed: { text: '凭证无效', tone: 'bad' },
  unavailable: { text: '测试失败', tone: 'warn' },
}
const VERIFICATION: Record<VerificationState, BadgeValue> = {
  waiting: { text: '等待私聊', tone: 'warn' },
  received: { text: '已收到，等待回复', tone: 'warn' },
  passed: { text: '收发通过', tone: 'good' },
  expired: { text: '口令已过期', tone: 'warn' },
}

function formValues(data: FormValues): FormValues {
  return {
    app_id: data.app_id,
    tenant_key: data.tenant_key,
    allowed_open_ids: data.allowed_open_ids,
    workbench_url: data.workbench_url,
  }
}

function workbenchOrigin(value: string) {
  try {
    const url = new URL(value)
    const local = ['localhost', '127.0.0.1', '[::1]'].includes(url.hostname)
    if ((url.protocol === 'https:' || (local && url.protocol === 'http:')) && url.pathname === '/' &&
        !url.search && !url.hash && !url.username && !url.password) return url.origin
  } catch {
    return ''
  }
  return ''
}

function messageFor(error: unknown, fallback: string, secret = ''): Notice {
  const detail = isAxiosError(error) ? error.response?.data?.detail : null
  const text = typeof detail === 'string' && (!secret || !detail.includes(secret)) ? detail : fallback
  return { text, tone: 'error' }
}

function Badge({ text, tone }: BadgeValue) {
  const colors = {
    good: 'bg-emerald-100 text-emerald-800',
    warn: 'bg-amber-100 text-amber-800',
    bad: 'bg-red-100 text-red-800',
  }
  return <span className={`rounded-full px-2.5 py-0.5 text-xs font-semibold ${tone ? colors[tone] : 'bg-slate-100 text-slate-700'}`}>{text}</span>
}

function Check({ title, badge, detail }: { title: string; badge: BadgeValue; detail: string }) {
  return <div className="min-w-0 rounded-lg border border-slate-200 p-3">
    <div className="flex flex-wrap items-center justify-between gap-2"><strong className="text-sm">{title}</strong><Badge {...badge} /></div>
    <p className="work-muted mt-2 break-words">{detail}</p>
  </div>
}

export function FeishuSettings({ readOnly }: { readOnly: boolean }) {
  const [stored, setStored] = useState<FeishuSummary>()
  const [form, setForm] = useState<FormValues>(EMPTY_FORM)
  const [secret, setSecret] = useState('')
  const [testResult, setTestResult] = useState<CredentialCheck>()
  const [notice, setNotice] = useState<Notice>()
  const [busy, setBusy] = useState<Action>()
  const [loadAttempt, setLoadAttempt] = useState(0)
  const [loadFailed, setLoadFailed] = useState(false)
  const [pollFailed, setPollFailed] = useState(false)
  const advanced = useRef<HTMLDetailsElement>(null)
  const callbackInput = useRef<HTMLInputElement>(null)

  useEffect(() => {
    if (readOnly) return
    const controller = new AbortController()
    void api.get<FeishuSummary>(SETTINGS_URL, { signal: controller.signal, timeout: 6000 }).then(({ data }) => {
      if (controller.signal.aborted) return
      setStored(data)
      setForm(formValues(data))
    }).catch(error => {
      if (controller.signal.aborted) return
      setLoadFailed(true)
      setNotice(messageFor(error, '无法读取飞书设置，请重试。'))
    })
    return () => controller.abort()
  }, [loadAttempt, readOnly])

  const enabled = Boolean(stored?.enabled)
  useEffect(() => {
    if (readOnly || !enabled || busy) return
    const controller = new AbortController()
    let timer: number
    async function poll() {
      try {
        const { data } = await api.get<FeishuSummary>(SETTINGS_URL, { signal: controller.signal, timeout: 6000 })
        if (controller.signal.aborted) return
        setStored(data)
        setPollFailed(false)
      } catch {
        if (!controller.signal.aborted) setPollFailed(true)
      } finally {
        if (!controller.signal.aborted) timer = window.setTimeout(poll, 2500)
      }
    }
    timer = window.setTimeout(poll, 2500)
    return () => {
      controller.abort()
      window.clearTimeout(timer)
    }
  }, [busy, enabled, readOnly])

  const appId = form.app_id.trim()
  const appSecret = secret.trim()
  const tenant = form.tenant_key.trim()
  const allowedUsers = form.allowed_open_ids.trim()
  const origin = workbenchOrigin(form.workbench_url.trim())
  const savedOrigin = workbenchOrigin(stored?.workbench_url ?? '')
  const sameApp = Boolean(stored?.has_app_secret && stored.app_id === appId)
  const changedCredentials = !sameApp || Boolean(appSecret)
  const credentialState = testResult ?? (changedCredentials ? 'unchecked' : stored?.credentials ?? 'unchecked')
  const canTest = Boolean(appId && (appSecret || sameApp))
  const dirty = changedCredentials || tenant !== stored?.tenant_key || allowedUsers !== stored?.allowed_open_ids || origin !== savedOrigin
  const locked = readOnly || Boolean(busy) || !stored
  const callbackUrl = origin && (origin === savedOrigin && stored?.oauth_redirect_url
    ? stored.oauth_redirect_url : `${origin}/api/job-drafts/auth/callback`)
  const listenerState = pollFailed ? 'unavailable' : stored?.listener ?? 'disabled'
  const verification = stored?.verification
  const overall = enabled ? LISTENER[listenerState] : { text: stored?.configured ? '已保存 · 未启动' : '未配置' }

  function edit(field: keyof FormValues, value: string) {
    setForm(current => ({ ...current, [field]: value }))
    if (field === 'app_id') setTestResult(undefined)
    setNotice(undefined)
  }

  async function submit(action: Action) {
    if (locked || !stored) return
    setNotice(undefined)
    if (action === 'save') {
      if (!canTest || !tenant || !allowedUsers || !origin) {
        if ((!tenant || !allowedUsers) && advanced.current) advanced.current.open = true
        setNotice({ text: '请补全应用凭证、租户标识、允许私聊的用户和有效的工作台地址。', tone: 'error' })
        return
      }
      if ((changedCredentials || stored.credentials !== 'passed') && credentialState !== 'passed') {
        setNotice({ text: '请先测试凭证，通过后再保存。', tone: 'error' })
        return
      }
    }
    setBusy(action)
    const credentials = { app_id: appId, ...(appSecret ? { app_secret: appSecret } : {}) }
    try {
      if (action === 'test') {
        await api.post(SETTINGS_URL + '/test', credentials, { timeout: 15000 })
        setTestResult('passed')
        setNotice({ text: '应用凭证通过。保存配置后可启动监听。', tone: 'success' })
        return
      }
      if (action === 'save') {
        const { data } = await api.put<FeishuSummary>(SETTINGS_URL, {
          ...credentials, tenant_key: tenant, allowed_open_ids: allowedUsers, workbench_url: origin,
        }, { timeout: 15000 })
        setStored(data)
        setForm(formValues(data))
        setSecret('')
        setTestResult(undefined)
        setNotice({ text: '飞书配置已保存。', tone: 'success' })
      } else {
        const { data } = action === 'toggle'
          ? await api.post<FeishuSummary>(SETTINGS_URL + '/enable', { enabled: !enabled }, { timeout: 15000 })
          : await api.post<FeishuSummary>(SETTINGS_URL + '/verify', undefined, { timeout: 15000 })
        setStored(data)
        if (action === 'toggle' && enabled) setNotice({ text: '监听已停止。', tone: 'success' })
      }
      setPollFailed(false)
    } catch (error) {
      const fallback = { test: '应用凭证测试失败。', save: '飞书配置保存失败。', toggle: '监听状态修改失败。', verify: '无法创建私聊验证口令。' }
      if (action === 'test') setTestResult(isAxiosError(error) && error.response?.status === 422 ? 'failed' : 'unavailable')
      if (action === 'save' && (changedCredentials || stored.credentials !== 'passed')) setTestResult(undefined)
      setNotice(messageFor(error, fallback[action], appSecret))
    } finally {
      setBusy(undefined)
    }
  }

  async function copyCallback() {
    if (!callbackUrl) return
    try {
      await navigator.clipboard.writeText(callbackUrl)
      setNotice({ text: '已复制审核登录回调地址。', tone: 'success' })
    } catch {
      callbackInput.current?.focus()
      callbackInput.current?.select()
      setNotice({ text: '回调地址已选中，按 Ctrl+C 复制。', tone: 'info' })
    }
  }

  return <section className="work-card space-y-4" aria-labelledby="feishu-settings-heading">
    <div className="flex flex-wrap items-center justify-between gap-2">
      <h2 className="work-heading" id="feishu-settings-heading">飞书连接</h2>
      {stored && <Badge {...overall} />}
    </div>
    {readOnly && <p className="work-muted">请在本机工作台配置飞书连接。</p>}
    {!readOnly && !stored && !loadFailed && <p className="work-muted flex items-center gap-1.5" role="status">
      <Loader2 aria-hidden="true" className="size-4 animate-spin text-brand-500" />正在读取飞书配置…
    </p>}
    {loadFailed && <button type="button" className="work-button" onClick={() => {
      setLoadFailed(false)
      setNotice(undefined)
      setLoadAttempt(value => value + 1)
    }}>重新读取</button>}

    <div className="grid gap-2.5 sm:grid-cols-3" aria-label="飞书连接状态" aria-live="polite">
      <Check title="应用凭证" badge={CREDENTIALS[credentialState]} detail="用企业自建应用的 App ID 和 App Secret 检查。" />
      <Check title="长连接监听" badge={LISTENER[listenerState]} detail={pollFailed
        ? '暂时无法读取服务状态，正在重试。' : stored?.listener_detail || '由服务器状态确认是否连上飞书。'} />
      <Check title="私聊收发" badge={verification ? VERIFICATION[verification.state] : { text: '未验证' }}
        detail={verification?.state === 'passed' ? '本次口令已收到，机器人已发送匹配的回复。' : '发送验证口令并收到机器人回复后通过。'} />
    </div>

    <form className="space-y-4" autoComplete="off" noValidate onSubmit={event => { event.preventDefault(); void submit('save') }}>
      <fieldset disabled={locked} className="grid min-w-0 grid-cols-1 gap-3 sm:grid-cols-2">
        <label className="grid gap-1.5 text-sm font-medium">App ID
          <input className="work-input" value={form.app_id} placeholder="cli_…" spellCheck={false}
            onChange={event => edit('app_id', event.target.value)} />
        </label>
        <label className="grid gap-1.5 text-sm font-medium">App Secret
          <input className="work-input" type="password" autoComplete="new-password" value={secret}
            placeholder={sameApp ? '已配置，留空沿用' : '在本机输入'} onChange={event => {
              setSecret(event.target.value)
              setTestResult(undefined)
              setNotice(undefined)
            }} />
        </label>
        <label className="grid gap-1.5 text-sm font-medium sm:col-span-2">工作台地址
          <input className="work-input" type="url" value={form.workbench_url} placeholder="http://127.0.0.1:8193"
            onChange={event => edit('workbench_url', event.target.value)} />
        </label>
      </fieldset>

      <details ref={advanced} className="rounded-lg border border-slate-200 p-3">
        <summary className="cursor-pointer text-sm font-semibold">测试范围和审核回调</summary>
        <div className="mt-3 space-y-3">
          <fieldset disabled={locked} className="grid min-w-0 grid-cols-1 gap-3 sm:grid-cols-2">
            <label className="grid gap-1.5 text-sm font-medium">租户标识
              <input className="work-input" value={form.tenant_key} placeholder="测试应用所在租户"
                onChange={event => edit('tenant_key', event.target.value)} />
            </label>
            <label className="grid gap-1.5 text-sm font-medium">允许私聊的用户
              <input className="work-input" value={form.allowed_open_ids} placeholder="一个或多个 Open ID，逗号分隔"
                onChange={event => edit('allowed_open_ids', event.target.value)} />
            </label>
          </fieldset>
          <label className="grid gap-1.5 text-sm font-medium">审核登录回调地址
            <input ref={callbackInput} className="work-input" value={callbackUrl || ''} readOnly
              onFocus={event => event.currentTarget.select()} />
          </label>
          <button type="button" className="work-button" disabled={!callbackUrl || Boolean(busy)}
            onClick={() => void copyCallback()}>复制回调地址</button>
        </div>
      </details>

      <div className="flex flex-wrap gap-2">
        <button type="button" className="work-button" disabled={locked || !canTest} onClick={() => void submit('test')}>
          {busy === 'test' ? <><Loader2 aria-hidden="true" className="size-4 animate-spin" />正在测试…</> : '测试凭证'}
        </button>
        <button type="submit" className="work-button work-primary" disabled={locked}>
          {busy === 'save' ? <><Loader2 aria-hidden="true" className="size-4 animate-spin" />正在保存…</> : '保存配置'}
        </button>
      </div>
    </form>

    <div className="flex flex-wrap gap-2 border-t border-slate-200 pt-4">
      <button type="button" className="work-button work-primary"
        disabled={locked || (!enabled && (dirty || !stored?.configured || stored.credentials !== 'passed' || credentialState === 'failed'))}
        onClick={() => void submit('toggle')}>
        {busy === 'toggle' ? <><Loader2 aria-hidden="true" className="size-4 animate-spin" />{enabled ? '正在停止…' : '正在启动…'}</>
          : enabled ? '停止监听' : '启动监听'}
      </button>
      <button type="button" className="work-button" disabled={locked || dirty || !enabled || listenerState !== 'online' || credentialState === 'failed'}
        onClick={() => void submit('verify')}>
        {busy === 'verify' ? <><Loader2 aria-hidden="true" className="size-4 animate-spin" />正在生成口令…</> : '验证私聊'}
      </button>
    </div>
    {notice && <p role={notice.tone === 'error' ? 'alert' : 'status'} className={`work-alert work-alert-${notice.tone}`}>{notice.text}</p>}
    {!notice && !readOnly && stored && (!stored.configured || dirty) && <p className="work-alert work-alert-info">
      {stored.configured ? '配置有未保存的修改，保存后可使用这组配置。' : '填写应用凭证和测试范围，测试凭证后保存配置。'}
    </p>}
    {verification && <div aria-live="polite">
      {verification.state === 'waiting' && <p className="work-alert work-alert-info flex-wrap">
        请在飞书机器人私聊发送 <strong className="break-all">{verification.phrase}</strong>
      </p>}
      {verification.state === 'received' && <p className="work-alert work-alert-info">已收到验证口令，正在等待机器人回复。</p>}
      {verification.state === 'passed' && <p className="work-alert work-alert-success">私聊验收通过，已收到口令并发送回复。</p>}
      {verification.state === 'expired' && <p className="work-alert work-alert-warning">口令已过期，请重新验证私聊。</p>}
    </div>}

    {!readOnly && <FeishuDialogueSettings cardVerifiedAt={stored?.card_action_verified_at} />}

    <details className="rounded-lg border border-slate-200 p-3">
      <summary className="cursor-pointer text-sm font-semibold">开发者后台怎么配置</summary>
      <ol className="work-muted mt-2 list-decimal space-y-1 pl-5">
        <li>创建并启用企业自建机器人，设置测试账号的应用可用范围。</li>
        <li>机器人建立长连接后，在后台保存长连接订阅方式，添加接收消息和卡片回传，然后发布测试版本。</li>
        <li>要打开网页审核，再登记上方的登录回调。手机审核需要手机能访问的工作台地址。</li>
      </ol>
      <p className="mt-3 text-sm"><a className="text-brand-700 underline underline-offset-2"
        href="https://open.feishu.cn/document/ukTMukTMukTM/uYDNxYjL2QTM24iN0EjN/event-subscription-configure-"
        target="_blank" rel="noreferrer">飞书长连接配置文档</a></p>
    </details>
  </section>
}
