import { useEffect, useState } from 'react'
import { isAxiosError } from 'axios'
import { Loader2 } from 'lucide-react'
import { api } from '../api/client'

type Scope = 'current' | 'mine'
type Preferences = { enabled: boolean; default_scope: Scope; quiet: boolean; completion_reminder: boolean }
type Interpretation = {
  kind: 'chat' | 'clarify' | 'tools'
  calls: Array<{
    name: string
    requires_previous_completed: boolean
    arguments: {
      scope?: Scope
      date_from?: string
      date_to?: string
      match_status?: string
      follow_up_status?: string
      quiet?: boolean
      min_score?: number
      max_score?: number
      limit?: number
      sort?: string
    }
  }>
}
type Notice = { text: string; tone: 'error' | 'success' }

const URL = '/api/settings/feishu/dialogue'
const SCOPE: Record<Scope, string> = { current: '当前岗位或批次', mine: '我提交的记录' }
const INTENT: Record<Interpretation['kind'], string> = { chat: '普通对话', clarify: '需要补充信息', tools: '识别到工作请求' }
const ACTIONS: Record<string, string> = {
  search_candidates: '查询候选人', candidate_details: '查看候选人详情', get_progress: '查询分析进度',
  list_jobs: '查看岗位', get_pending: '查看待处理事项', start_analysis: '开始简历分析', select_job: '选择岗位',
  parse_job: '解析岗位要求', compare_candidates: '比较候选人', interview_plan: '准备面试方案',
  retry_task: '重试批次', retry_candidate: '重试候选人分析', import_interview: '导入面试记录',
  reopen_review: '重新打开审核', open_review: '打开审核页', open_report: '查看报告',
  file_original: '获取原件', file_report: '获取报告文件', notify_preference: '调整进度通知',
  await_input: '等待补充材料', add_attachment_as_jd: '添加岗位附件', select_case: '选择批次',
  open_current: '打开当前工作项', retry_jd: '重试岗位解析', compare_final: '比较最终结论',
  show_exchanges: '查看面试问答', cancel_input: '取消补充材料', collection_wait: '等待接收后续附件',
}
const MATCH_STATUS: Record<string, string> = {
  advance: '建议推进', priority_review: '优先复核', information_needed: '待补充信息',
  backup: '备选', filtered: '已筛除', other: '其他',
}
const FOLLOW_UP_STATUS: Record<string, string> = {
  awaiting_interview: '待面试', interviewed: '已面试', reviewed: '已审核',
}
const SORT: Record<string, string> = { score_desc: '分数从高到低', score_asc: '分数从低到高', newest: '最近提交优先', oldest: '最早提交优先' }

function errorMessage(error: unknown, fallback: string) {
  const detail: unknown = isAxiosError(error) ? error.response?.data?.detail : undefined
  return typeof detail === 'string' ? detail : fallback
}

function argumentsText(args: Interpretation['calls'][number]['arguments']) {
  const dates = args.date_from && args.date_to ? `${args.date_from} 至 ${args.date_to}`
    : args.date_from ? `从 ${args.date_from} 起` : args.date_to ? `截至 ${args.date_to}` : undefined
  return [
    args.scope && SCOPE[args.scope], dates,
    args.match_status && MATCH_STATUS[args.match_status],
    args.follow_up_status && FOLLOW_UP_STATUS[args.follow_up_status],
    typeof args.quiet === 'boolean' && (args.quiet ? '减少进度提示' : '跟随进度'),
    args.min_score !== undefined && `最低 ${args.min_score} 分`,
    args.max_score !== undefined && `最高 ${args.max_score} 分`,
    args.sort && SORT[args.sort], args.limit && `最多 ${args.limit} 条`,
  ].filter(Boolean).join(' · ')
}

export function FeishuDialogueSettings({ cardVerifiedAt }: { cardVerifiedAt?: number | null }) {
  const [stored, setStored] = useState<Preferences>()
  const [draft, setDraft] = useState<Preferences>()
  const [loadError, setLoadError] = useState('')
  const [loadAttempt, setLoadAttempt] = useState(0)
  const [busy, setBusy] = useState<'save' | 'interpret'>()
  const [notice, setNotice] = useState<Notice>()
  const [sentence, setSentence] = useState('')
  const [interpretation, setInterpretation] = useState<Interpretation>()
  const [interpretError, setInterpretError] = useState('')

  useEffect(() => {
    const controller = new AbortController()
    void api.get<Preferences>(URL, { signal: controller.signal, timeout: 6000 }).then(({ data }) => {
      if (controller.signal.aborted) return
      setStored(data)
      setDraft(data)
    }).catch(error => {
      if (!controller.signal.aborted) setLoadError(errorMessage(error, '无法读取飞书对话偏好。'))
    })
    return () => controller.abort()
  }, [loadAttempt])

  const dirty = Boolean(draft && stored && (
    draft.enabled !== stored.enabled || draft.default_scope !== stored.default_scope ||
    draft.quiet !== stored.quiet || draft.completion_reminder !== stored.completion_reminder
  ))
  const verifiedDate = cardVerifiedAt ? new Date(cardVerifiedAt * 1000) : undefined

  function clearInterpretation() {
    setInterpretation(undefined)
    setInterpretError('')
  }

  function edit(change: Partial<Preferences>) {
    if (!draft) return
    setDraft({ ...draft, ...change })
    setNotice(undefined)
    if (change.default_scope || change.quiet !== undefined) clearInterpretation()
  }

  async function save() {
    if (!draft || !dirty || busy) return
    setBusy('save')
    setNotice(undefined)
    try {
      const { data } = await api.put<Preferences>(URL, draft, { timeout: 10000 })
      setStored(data)
      setDraft(data)
      setNotice({ text: '对话偏好已保存。', tone: 'success' })
    } catch (error) {
      setNotice({ text: errorMessage(error, '对话偏好保存失败。'), tone: 'error' })
    } finally {
      setBusy(undefined)
    }
  }

  async function interpret() {
    const text = sentence.trim()
    if (!draft || !text || busy) return
    clearInterpretation()
    setBusy('interpret')
    try {
      const { data } = await api.post<Interpretation>(`${URL}/interpret`, {
        text, default_scope: draft.default_scope, quiet: draft.quiet,
      }, { timeout: 30000 })
      setInterpretation(data)
    } catch (error) {
      setInterpretError(errorMessage(error, '暂时无法试解析，请检查工作台的模型设置后重试。'))
    } finally {
      setBusy(undefined)
    }
  }

  return <section className="space-y-4 border-t border-slate-200 pt-4" aria-labelledby="feishu-dialogue-heading">
    <h3 className="text-base font-semibold text-slate-900" id="feishu-dialogue-heading">对话与查询</h3>
    {!draft && !loadError && <p className="work-muted flex items-center gap-1.5" role="status">
      <Loader2 aria-hidden="true" className="size-4 animate-spin text-brand-500" />正在读取对话偏好…
    </p>}
    {loadError && <div className="flex flex-wrap items-center gap-2">
      <p className="work-muted" role="alert">{loadError}</p>
      <button type="button" className="work-button" onClick={() => { setLoadError(''); setLoadAttempt(value => value + 1) }}>重新读取对话偏好</button>
    </div>}

    {draft && <form className="space-y-3" onSubmit={event => { event.preventDefault(); void save() }}>
      <fieldset disabled={Boolean(busy)} className="min-w-0 space-y-3 disabled:opacity-60">
        <label className="flex items-start gap-2 text-sm font-medium">
          <input type="checkbox" role="switch" className="mt-1 accent-brand-600" checked={draft.enabled}
            onChange={event => edit({ enabled: event.target.checked })} />启用自然语言对话
        </label>
        <div className="grid gap-3 sm:grid-cols-2">
          <label className="grid min-w-0 gap-1.5 text-sm font-medium">默认查询范围
            <select className="work-input" value={draft.default_scope}
              onChange={event => edit({ default_scope: event.target.value === 'mine' ? 'mine' : 'current' })}>
              <option value="current">{SCOPE.current}</option>
              <option value="mine">{SCOPE.mine}</option>
            </select>
          </label>
          <label className="grid min-w-0 gap-1.5 text-sm font-medium">默认进度提醒
            <select className="work-input" value={draft.quiet ? 'quiet' : 'follow'}
              onChange={event => edit({ quiet: event.target.value === 'quiet' })}>
              <option value="follow">跟随进度</option>
              <option value="quiet">减少进度提示</option>
            </select>
          </label>
        </div>
        <p className="work-muted">在飞书里说清这次要查的范围或提醒方式时，按这次的要求处理。</p>
        <label className="flex items-start gap-2 text-sm font-medium">
          <input type="checkbox" role="switch" className="mt-1 accent-brand-600" checked={draft.completion_reminder}
            onChange={event => edit({ completion_reminder: event.target.checked })} />完成后另发一条短消息
        </label>
      </fieldset>
      <div className="flex flex-wrap items-center gap-2">
        <button type="submit" className="work-button work-primary" disabled={!dirty || Boolean(busy)}>
          {busy === 'save' ? <><Loader2 aria-hidden="true" className="size-4 animate-spin" />正在保存…</> : '保存对话偏好'}
        </button>
        {notice && <p className={`work-muted ${notice.tone === 'error' ? 'text-red-700' : 'text-emerald-700'}`}
          role={notice.tone === 'error' ? 'alert' : 'status'}>{notice.text}</p>}
      </div>
    </form>}

    <div className="space-y-1 rounded-lg border border-slate-200 p-3">
      <div className="flex flex-wrap items-center justify-between gap-2" aria-live="polite">
        <strong className="text-sm">卡片按钮</strong>
        <span className={`rounded-full px-2.5 py-0.5 text-xs font-semibold ${verifiedDate ? 'bg-emerald-100 text-emerald-800' : 'bg-slate-100 text-slate-700'}`}>
          {verifiedDate ? '已验证' : cardVerifiedAt === null ? '未验证' : '状态暂不可用'}
        </span>
      </div>
      {verifiedDate ? <p className="work-muted">最近收到的有效按钮操作 <time dateTime={verifiedDate.toISOString()}>
        {verifiedDate.toLocaleString('zh-CN', { dateStyle: 'medium', timeStyle: 'medium' })}</time></p>
        : <p className="work-muted">在飞书私聊点击一张业务卡片上的按钮，工作台收到有效操作后更新状态。</p>}
    </div>

    {draft && <form className="space-y-2 rounded-lg border border-slate-200 p-3"
      onSubmit={event => { event.preventDefault(); void interpret() }}>
      <label className="grid gap-1.5 text-sm font-semibold">试解析一句话
        <input className="work-input font-normal" value={sentence} placeholder="例如，查我这周待面试的候选人"
          maxLength={500} disabled={Boolean(busy)} onChange={event => { setSentence(event.target.value); clearInterpretation() }} />
      </label>
      <p className="work-muted">输入测试句子，按当前选择的偏好预览解析结果。</p>
      <button type="submit" className="work-button" disabled={!sentence.trim() || Boolean(busy)}>
        {busy === 'interpret' ? <><Loader2 aria-hidden="true" className="size-4 animate-spin" />正在解析…</> : '试解析'}
      </button>
      {interpretError && <p className="work-alert work-alert-error" role="alert">{interpretError}</p>}
      {interpretation && <div className="space-y-1 rounded-lg bg-slate-50 p-2.5" role="status">
        <p className="text-sm font-medium">{INTENT[interpretation.kind]}</p>
        {interpretation.kind === 'tools' && <ul className="work-muted list-disc space-y-1 pl-5">
          {interpretation.calls.map((call, index) => {
            const parameters = argumentsText(call.arguments)
            return <li key={`${call.name}-${index}`}>
              {call.requires_previous_completed && '分析完成后，'}{ACTIONS[call.name] ?? '其他操作'}{parameters && ` · ${parameters}`}
            </li>
          })}
        </ul>}
      </div>}
    </form>}
  </section>
}
