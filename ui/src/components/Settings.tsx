import { useEffect, useState } from 'react'
import { isAxiosError } from 'axios'
import { Loader2 } from 'lucide-react'
import { api, listSavedJobs } from '../api/client'
import type { SavedJobSummary, ScoreLines } from '../types'
import { FeishuSettings } from './FeishuSettings'

type ModelSummary = { base_url: string; model: string; has_api_key: boolean }
type Notice = { text: string; error?: boolean }

function errorNotice(error: unknown, fallback: string): Notice {
  const detail = isAxiosError(error) ? error.response?.data?.detail : null
  return { text: typeof detail === 'string' ? detail : fallback, error: true }
}

function Feedback({ notice }: { notice?: Notice }) {
  if (!notice) return null
  return (
    <p role={notice.error ? 'alert' : 'status'} className={notice.error ? 'text-sm text-red-700' : 'text-sm text-emerald-700'}>
      {notice.text}
    </p>
  )
}

function ModelSettings({ readOnly }: { readOnly: boolean }) {
  const [stored, setStored] = useState<ModelSummary>()
  const [baseUrl, setBaseUrl] = useState('')
  const [model, setModel] = useState('')
  const [key, setKey] = useState('')
  const [notice, setNotice] = useState<Notice>()
  const [busy, setBusy] = useState<'load' | 'test' | 'save' | ''>('load')

  useEffect(() => {
    const controller = new AbortController()
    void api.get<ModelSummary>('/api/settings/model', { signal: controller.signal }).then(({ data }) => {
      setStored(data)
      setBaseUrl(data.base_url)
      setModel(data.model)
    }).catch(error => {
      if (!controller.signal.aborted) setNotice(errorNotice(error, '无法读取模型设置，请重新打开本页。'))
    }).finally(() => {
      if (!controller.signal.aborted) setBusy('')
    })
    return () => controller.abort()
  }, [])

  const normalizedUrl = baseUrl.trim().replace(/\/+$/, '')
  const reuseKey = stored?.has_api_key && normalizedUrl === stored.base_url
  const ready = Boolean(normalizedUrl && model.trim() && (key.trim() || reuseKey))
  const locked = readOnly || Boolean(busy) || !stored

  async function submit(action: 'test' | 'save') {
    if (!ready || locked) return
    setBusy(action)
    setNotice(undefined)
    const draft = { base_url: normalizedUrl, model: model.trim(), api_key: key.trim() }
    try {
      if (action === 'test') {
        await api.post('/api/settings/model/test', draft)
        setNotice({ text: '连接成功，模型已返回测试所需的 JSON。' })
      } else {
        const { data } = await api.put<ModelSummary>('/api/settings/model', draft)
        window.dispatchEvent(new Event('hopewise:model-config-saved'))
        setStored(data)
        setBaseUrl(data.base_url)
        setModel(data.model)
        setKey('')
        setNotice({ text: '已保存。下一批分析将使用这套模型设置。' })
      }
    } catch (error) {
      setNotice(errorNotice(error, action === 'test' ? '连接测试失败。' : '模型设置保存失败。'))
    } finally {
      setBusy('')
    }
  }

  return (
    <section className="work-card space-y-4" aria-labelledby="model-settings-heading">
      <div>
        <h2 className="work-heading" id="model-settings-heading">模型配置</h2>
        <p className="work-muted mt-1">填写支持 OpenAI 聊天接口的模型服务。测试请求只发送一段固定文本。</p>
      </div>
      {busy === 'load' && <p className="work-muted flex items-center gap-1.5" role="status"><Loader2 aria-hidden="true" className="size-4 animate-spin text-brand-500" />正在读取模型配置…</p>}
      {readOnly && <p className="work-muted">当前是只读预览。请在本机服务或可写测试版修改配置。</p>}
      <form className="space-y-4" onSubmit={event => { event.preventDefault(); void submit('save') }}>
        <fieldset disabled={locked} className="grid grid-cols-1 gap-4 sm:grid-cols-2">
          <label className="grid gap-1.5 text-sm font-medium">
            API 基础地址
            <input className="work-input" type="url" value={baseUrl} maxLength={500} placeholder="https://example.com/v1"
              onChange={event => { setBaseUrl(event.target.value); setNotice(undefined) }} />
          </label>
          <label className="grid gap-1.5 text-sm font-medium">
            模型名称
            <input className="work-input" value={model} maxLength={200} placeholder="填写服务商提供的模型 ID"
              onChange={event => { setModel(event.target.value); setNotice(undefined) }} />
          </label>
          <label className="grid gap-1.5 text-sm font-medium sm:col-span-2">
            API 密钥
            <input className="work-input" type="password" autoComplete="new-password" value={key} maxLength={2048}
              placeholder={reuseKey ? '已配置，留空沿用' : '填写这个服务的 API 密钥'}
              onChange={event => { setKey(event.target.value); setNotice(undefined) }} />
          </label>
        </fieldset>
        <div className="flex flex-wrap gap-2">
          <button type="button" className="work-button" disabled={locked || !ready} onClick={() => void submit('test')}>
            {busy === 'test' ? <><Loader2 aria-hidden="true" className="size-4 animate-spin" />正在测试…</> : '测试连接'}
          </button>
          <button type="submit" className="work-button work-primary" disabled={locked || !ready}>
            {busy === 'save' ? <><Loader2 aria-hidden="true" className="size-4 animate-spin" />正在保存…</> : '保存模型配置'}
          </button>
        </div>
        <Feedback notice={notice} />
      </form>
    </section>
  )
}

type McpDefaults = { mcpServers: { 'resume-analysis': {
  cwd: string; command: string; env: { HOPEWISE_LOCAL_URL: string }
} } }
type McpCheck = { ok: boolean; message: string }

function McpSettings({ readOnly }: { readOnly: boolean }) {
  const [cwd, setCwd] = useState('')
  const [python, setPython] = useState('')
  const [inbox, setInbox] = useState('')
  const origin = window.location.origin
  const browserUrl = /^http:\/\/(localhost|127\.0\.0\.1|\[::1\])(:\d+)?$/.test(origin) ? origin : ''
  const [webUrl, setWebUrl] = useState(browserUrl || 'http://127.0.0.1:8090')
  const [notice, setNotice] = useState<Notice>()
  const [status, setStatus] = useState<Notice>()
  const [defaults, setDefaults] = useState<McpDefaults['mcpServers']['resume-analysis']>()
  const [busy, setBusy] = useState(false)
  const folder = cwd.trim().replace(/[\\/]+$/, '')
  const command = python.trim() || (folder ? folder + '/.venv-mcp/Scripts/python.exe' : '')
  const trimmedUrl = webUrl.trim().replace(/\/+$/, '')
  const absolutePath = /^(?:[A-Za-z]:[\\/]|\\\\|\/)/
  const valid = absolutePath.test(folder) && absolutePath.test(command)
    && /^http:\/\/(localhost|127\.0\.0\.1|\[::1\])(:\d+)?$/.test(trimmedUrl)
  const config = valid ? JSON.stringify({
    mcpServers: {
      'resume-analysis': {
        type: 'stdio',
        timeout: 60000,
        command,
        args: ['-m', 'workbuddy.mcp_server'],
        cwd: folder,
        env: {
          HOPEWISE_LOCAL_URL: trimmedUrl,
          PYTHONPATH: folder,
          ...(inbox.trim() ? { HOPEWISE_RESUME_INBOX: inbox.trim() } : {}),
        },
      },
    },
  }, null, 2) : ''
  const quote = (value: string) => "'" + value.replace(/'/g, "''") + "'"
  const checkCommand = valid
    ? 'Set-Location -LiteralPath ' + quote(folder) + '\n& ' + quote(command) + ' -m workbuddy.check --url ' + quote(trimmedUrl)
    : ''
  const customized = defaults && (
    folder !== defaults.cwd || command !== defaults.command ||
    trimmedUrl !== (browserUrl || defaults.env.HOPEWISE_LOCAL_URL)
  )

  useEffect(() => {
    const controller = new AbortController()
    const load = async () => {
      try {
        const { data } = await api.get<McpDefaults>('/api/settings/mcp/config', { signal: controller.signal })
        const detected = data.mcpServers['resume-analysis']
        setDefaults(detected)
        setCwd(detected.cwd)
        setPython(detected.command)
        if (!browserUrl) {
          setWebUrl(detected.env.HOPEWISE_LOCAL_URL)
        }
      } catch (error) {
        if (!controller.signal.aborted) setNotice(errorNotice(error, '无法自动生成 MCP 配置。'))
      }
      if (!readOnly && !controller.signal.aborted) await checkConnector(controller.signal)
    }
    const timer = window.setTimeout(() => void load(), 0)
    return () => { window.clearTimeout(timer); controller.abort() }
  }, [browserUrl, readOnly])

  async function copy(value: string, label: string) {
    try {
      await navigator.clipboard.writeText(value)
      setNotice({ text: label + '已复制。' })
    } catch {
      setNotice({ text: '剪贴板不可用，请手动复制下方内容。', error: true })
    }
  }

  async function checkConnector(signal?: AbortSignal) {
    setBusy(true)
    setStatus(undefined)
    try {
      const { data } = await api.post<McpCheck>('/api/settings/mcp/check', undefined, { signal })
      setStatus({ text: data.message, error: !data.ok })
    } catch (error) {
      if (!signal?.aborted) setStatus(errorNotice(error, '无法自动检测 MCP 连接。'))
    } finally {
      if (!signal?.aborted) setBusy(false)
    }
  }

  return (
    <section className="work-card space-y-4" aria-labelledby="mcp-settings-heading">
      <div>
        <h2 className="work-heading" id="mcp-settings-heading">MCP 连接</h2>
        <p className="work-muted mt-1">复制自动生成的 JSON，导入同一台电脑上支持本地 MCP 的客户端。</p>
      </div>
      <details className="space-y-2">
        <summary className="cursor-pointer text-sm font-medium">修改连接配置</summary>
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
        <label className="grid gap-1.5 text-sm font-medium">项目绝对路径
          <input className="work-input" value={cwd} onChange={event => setCwd(event.target.value)}
            placeholder="D:/projects/resume-analysis-agent" />
        </label>
        <label className="grid gap-1.5 text-sm font-medium">连接器 Python 路径
          <input className="work-input" value={python} onChange={event => setPython(event.target.value)}
            placeholder={command || '默认使用项目下的 .venv-mcp'} />
        </label>
        <label className="grid gap-1.5 text-sm font-medium">本机网页地址
          <input className="work-input" value={webUrl} onChange={event => setWebUrl(event.target.value)} />
        </label>
        <label className="grid gap-1.5 text-sm font-medium">简历收件目录（选填）
          <input className="work-input" value={inbox} onChange={event => setInbox(event.target.value)}
            placeholder="D:/resumes/inbox" />
        </label>
        </div>
      </details>
      <div className="flex flex-wrap gap-2">
        <button type="button" className="work-button work-primary" disabled={!valid} onClick={() => void copy(config, '连接 JSON')}>复制连接 JSON</button>
        <button type="button" className="work-button" disabled={busy || readOnly} onClick={() => void checkConnector()}>
          {busy ? <><Loader2 aria-hidden="true" className="size-4 animate-spin" />正在检测 MCP…</> : '重新检测'}
        </button>
      </div>
      {busy && <p className="work-muted flex items-center gap-1.5" role="status"><Loader2 aria-hidden="true" className="size-4 animate-spin text-brand-500" />正在进行 MCP 握手并读取岗位…</p>}
      {readOnly && <p className="work-muted">请在运行连接器的电脑上打开本地服务进行自动检测。</p>}
      {customized && <p className="work-muted">自动检测使用默认连接。自定义配置可通过下方命令检查。</p>}
      <Feedback notice={status} />
      <Feedback notice={notice} />
      {valid && (
        <>
          <textarea className="work-input w-full font-mono" rows={8} aria-label="MCP 连接 JSON"
            readOnly value={config} onFocus={event => event.currentTarget.select()} />
          <details className="work-muted space-y-2">
            <summary className="cursor-pointer font-medium">在 PowerShell 检查本机连接器</summary>
            <textarea className="work-input w-full font-mono" rows={3} aria-label="本机连接器检查命令"
              readOnly value={checkCommand} onFocus={event => event.currentTarget.select()} />
            <button type="button" className="work-button" onClick={() => void copy(checkCommand, '检查命令')}>复制检查命令</button>
          </details>
        </>
      )}
    </section>
  )
}

function ScoreLineSettings({ readOnly }: { readOnly: boolean }) {
  const [jobs, setJobs] = useState<SavedJobSummary[]>([])
  const [job, setJob] = useState('')
  const [excellent, setExcellent] = useState('')
  const [mismatch, setMismatch] = useState('')
  const [custom, setCustom] = useState(false)
  const [busy, setBusy] = useState(true)
  const [loaded, setLoaded] = useState(false)
  const [notice, setNotice] = useState<Notice>()
  const valid = Number.isInteger(Number(excellent)) && Number.isInteger(Number(mismatch)) &&
    Number(mismatch) >= 1 && Number(excellent) <= 99 && Number(mismatch) < Number(excellent)

  useEffect(() => {
    if (readOnly) return
    void listSavedJobs().then(setJobs).catch(() => setNotice({ text: '岗位列表暂不可用。', error: true }))
  }, [readOnly])

  function show(data: { lines: ScoreLines; custom: boolean }) {
    setExcellent(String(data.lines.excellent_above))
    setMismatch(String(data.lines.mismatch_below))
    setCustom(data.custom)
    setLoaded(true)
  }

  useEffect(() => {
    if (readOnly) return
    let active = true
    setBusy(true)
    setLoaded(false)
    setNotice(undefined)
    void api.get('/api/settings/score-lines', { params: { job } }).then(({ data }) => {
      if (active) show(data)
    }).catch(error => {
      if (active) setNotice(errorNotice(error, '无法加载分数线。'))
    }).finally(() => { if (active) setBusy(false) })
    return () => { active = false }
  }, [job, readOnly])

  async function save(lines: ScoreLines | null) {
    setBusy(true)
    setNotice(undefined)
    try {
      const { data } = await api.put('/api/settings/score-lines', { lines }, { params: { job } })
      show(data)
      setNotice({ text: '已保存，后续分析将使用这套分数线。' })
    } catch (error) {
      setNotice(errorNotice(error, '分数线保存失败，请重试。'))
    } finally {
      setBusy(false)
    }
  }

  if (readOnly) return null
  return <section className="work-card space-y-4" aria-labelledby="score-line-heading">
    <div><h2 className="work-heading" id="score-line-heading">候选人分数线</h2>
      <p className="work-muted">岗位可覆盖全局默认值。每次分析保存当时使用的分数线。</p></div>
    <form className="space-y-3" onSubmit={event => {
      event.preventDefault()
      if (valid && loaded && !busy) void save({ excellent_above: Number(excellent), mismatch_below: Number(mismatch) })
    }}>
      <label className="block">应用范围
        <select className="work-input mt-1 block w-full" disabled={busy} value={job} onChange={event => setJob(event.target.value)}>
          <option value="">全局默认</option>{jobs.map(item => <option key={item.name}>{item.name}</option>)}
        </select>
      </label>
      <div className="grid gap-3 sm:grid-cols-2">
        <label>优秀线（高于此分）<input className="work-input mt-1 block w-full" type="number" required min={1} max={99}
          value={excellent} disabled={busy || !loaded} onChange={event => setExcellent(event.target.value)} /></label>
        <label>岗位不匹配线（低于此分）<input className="work-input mt-1 block w-full" type="number" required min={1} max={99}
          value={mismatch} disabled={busy || !loaded} onChange={event => setMismatch(event.target.value)} /></label>
      </div>
      {loaded && <p className="work-muted">{valid ? `备选范围 ${mismatch}–${excellent} 分，含两端。` : '岗位不匹配线必须低于优秀线，两个值都须为 1–99 的整数。'}{job && !custom ? ' 当前沿用全局默认。' : ''}</p>}
      {busy && !loaded && <p role="status" className="work-muted flex items-center gap-1.5"><Loader2 aria-hidden="true" className="size-4 animate-spin text-brand-500" />正在加载分数线…</p>}
      <div className="flex flex-wrap gap-2">
        <button type="submit" className="work-button work-primary" disabled={busy || !loaded || !valid}>
          {busy && loaded ? <><Loader2 aria-hidden="true" className="size-4 animate-spin" />正在保存…</> : '保存分数线'}
        </button>
        {custom && <button type="button" className="work-button" disabled={busy} onClick={() => void save(null)}>
          {job ? '恢复使用全局默认' : '恢复默认 80 / 60'}
        </button>}
      </div>
    </form>
    <Feedback notice={notice} />
  </section>
}

export function Settings() {
  const readOnly = Boolean(import.meta.env.VITE_HOPEWISE_REMOTE_PREVIEW)
  return (
    <main className="work-page space-y-5">
      <h1 className="work-title">系统设置</h1>
      <ScoreLineSettings readOnly={readOnly} />
      <ModelSettings readOnly={readOnly} />
      <McpSettings readOnly={readOnly} />
      <FeishuSettings readOnly={readOnly} />
    </main>
  )
}
