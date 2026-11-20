import type { CandidateOutcome, CandidateReview, Citation, Evaluation, InterviewQuestion, RequirementCheck } from '../types'
import { outcomeLabels } from './HistoryCandidateTable'

const requirementLabels: Record<RequirementCheck['status'], string> = {
  supported: '有简历证据', partial: '部分支持', missing: '未披露', conflict: '明确冲突',
}
const topicLabels = { jd: '岗位缺口', project: '项目缺口', theme: '主题缺口', focus: '面试重点' }
const questionSources = { personal: '候选人专属', common: '同岗通用' }
export const matchVerdictLabels = {
  gate_conflict: '不符合岗位门槛', needs_review: '需核实后再判断',
  strong: '可推进，带问题面试', moderate: '可推进，带问题面试', low: '匹配度偏低',
}
const projectLabels = { direct: '直接匹配', transferable: '经验可迁移', gap: '仍有关键缺口' }
const projectStyles = {
  direct: { card: 'border-l-emerald-500', badge: 'bg-emerald-100 text-emerald-900', order: 0 },
  transferable: { card: 'border-l-blue-400', badge: 'bg-blue-100 text-blue-900', order: 1 },
  gap: { card: 'border-l-amber-500', badge: 'bg-amber-100 text-amber-900', order: 2 },
}
const summaryCards = [
  { label: '过往经历', style: 'border-blue-200 bg-blue-50 text-blue-950' },
  { label: '岗位亮点', style: 'border-emerald-200 bg-emerald-50 text-emerald-950' },
  { label: '优先核实', style: 'border-amber-200 bg-amber-50 text-amber-950' },
]
const isGap = (label: string) => /缺口|差距|不足|短板|待核/.test(label)
function shortSentence(text: string) {
  const line = text.trim().match(/^[^。！？!?\r\n]+[。！？!?]?/)?.[0] || text.trim()
  return [...line].length <= 82 ? line : `${[...line].slice(0, 81).join('').trimEnd()}…`
}

function Source({ citation, previewUrl, label }: { citation: Citation; previewUrl?: string; label?: string }) {
  if (!citation.evidence) return null
  const { location, evidence } = citation
  const quote = evidence.trim().replace(/\s+/g, ' ')
  const excerpt = location?.excerpt || quote
  const start = excerpt.indexOf(quote)
  return <details className="mt-1">
    <summary className="cursor-pointer text-sm font-medium text-blue-700">{label || location?.label || '简历原文'}</summary>
    <blockquote className="mt-1 whitespace-pre-wrap border-l-2 border-slate-200 pl-3 text-sm text-slate-700">
      {start < 0 ? evidence : <>{excerpt.slice(0, start)}<mark className="bg-amber-100">{quote}</mark>{excerpt.slice(start + quote.length)}</>}
    </blockquote>
    {previewUrl && location?.page && <a
      className="mt-2 inline-block text-sm font-medium text-blue-700 underline"
      href={`${previewUrl}#page=${location.page}`} target="_blank" rel="noreferrer"
    >打开 PDF 第 {location.page} 页</a>}
    {citation.evidence_refs?.map((ref, index) => <Source key={index} citation={ref} previewUrl={previewUrl} label={`补充原文 ${index + 1}`} />)}
  </details>
}

interface ReviewEditor {
  value: CandidateReview
  onChange: (review: CandidateReview) => void
}

type QuestionSource = keyof typeof questionSources
interface QuestionEntry {
  key: string
  source: QuestionSource
  question: InterviewQuestion & { requirement?: string }
}

const normalized = (value = '') => value.trim().replace(/\s+/g, ' ').replace(/^[。？！?!]+|[。？！?!]+$/g, '')

function groupQuestions(personal: InterviewQuestion[], common: InterviewQuestion[]): QuestionEntry[][] {
  const groups: QuestionEntry[][] = []
  const entries: QuestionEntry[] = [
    ...personal.map((question, index): QuestionEntry => ({ key: `personal-${index}`, source: 'personal', question })),
    ...common.map((question, index): QuestionEntry => ({ key: `common-${index}`, source: 'common', question })),
  ]
  for (const entry of entries) {
    const { question } = entry
    const requirement = normalized(question.requirement)
    const group = groups.find(([existing]) =>
      (normalized(existing.question.target) === normalized(question.target) &&
        normalized(existing.question.question) === normalized(question.question)) ||
      (entry.source === 'common' && existing.source === 'personal' && existing.question.topic === 'jd' &&
        requirement && requirement === normalized(existing.question.requirement)),
    )
    if (group) group.push(entry)
    else groups.push([entry])
  }
  return groups
}

function QuestionNote({ entry, editor }: { entry: QuestionEntry; editor: ReviewEditor }) {
  const answer = editor.value.questions[entry.key] || { status: 'pending', note: '' }
  const update = (value: typeof answer) => editor.onChange({
    ...editor.value, questions: { ...editor.value.questions, [entry.key]: value },
  })
  return <div className="mt-3 grid gap-2 rounded-lg border border-slate-200 bg-white p-3">
    <p className="text-xs font-semibold text-slate-600">{questionSources[entry.source]} · {entry.question.target}</p>
    <label>核验状态
      <select className="work-input ml-2" value={answer.status} onChange={e => update({
        ...answer, status: e.target.value === 'verified' ? 'verified' : 'pending',
      })}><option value="pending">待核实</option><option value="verified">已核实</option></select>
    </label>
    <label>面试记录
      <textarea className="work-input mt-1 block w-full" rows={2} maxLength={1000} value={answer.note}
        onChange={e => update({ ...answer, note: e.target.value })} />
    </label>
  </div>
}

function Questions({ personal, common, previewUrl, editor }: {
  personal: InterviewQuestion[]; common: InterviewQuestion[]; previewUrl?: string; editor?: ReviewEditor
}) {
  const groups = groupQuestions(personal, common)
  return <section className="space-y-3">
    <h3 className="work-heading">面试提问与追问</h3>
    {!groups.length && <p className="text-slate-600">暂无面试问题。</p>}
    <div className="grid gap-3">{groups.map(group => {
      const [{ key, question }] = group
      const branches = new Map<string, { when: string; question: string }>()
      for (const { question: item } of group) {
        const followUps = item.follow_ups?.length ? item.follow_ups
          : item.follow_up ? [{ when: '', question: item.follow_up }] : []
        for (const branch of followUps) {
          const branchKey = JSON.stringify([normalized(branch.when), normalized(branch.question)])
          if (normalized(branch.question) && !branches.has(branchKey)) branches.set(branchKey, branch)
        }
      }
      const details = group.filter(({ question: item }) => item.gap || item.evidence || item.candidate_preparation ||
        normalized(item.question) !== normalized(question.question))
      return <article key={key} className="rounded-xl border border-slate-200 bg-slate-50 p-4">
        <div className="flex flex-wrap items-center gap-2">
          <h4 className="font-semibold text-slate-900">{question.target}</h4>
          {[...new Set(group.map(entry => entry.source))].map(source =>
            <span key={source} className="rounded-full bg-white px-2 py-0.5 text-xs font-medium text-slate-600 ring-1 ring-inset ring-slate-200">
              {questionSources[source]}
            </span>,
          )}
        </div>
        <p className="mt-2 text-base font-semibold leading-relaxed text-slate-900">{question.question}</p>
        {branches.size > 0 && <ul className="mt-2 space-y-2 border-l-2 border-emerald-200 pl-3">
          {[...branches].map(([branchKey, branch]) => <li key={branchKey} className="text-slate-700">
            <span className="mr-2 text-xs font-semibold text-emerald-800">追问</span>
            {branch.when && <span className="mr-2 text-xs text-slate-600">{branch.when}</span>}{branch.question}
          </li>)}
        </ul>}
        {details.length > 0 && <details className="mt-3">
          <summary className="cursor-pointer text-sm font-medium text-blue-700">查看核验依据与补充材料</summary>
          <div className="mt-2 space-y-3 text-slate-700">{details.map(({ key: detailKey, source, question: item }) =>
            <div key={detailKey}>
              {item.gap && <p><strong>{item.topic ? topicLabels[item.topic] : '缺口'}</strong>　{item.gap}</p>}
              {normalized(item.question) !== normalized(question.question) &&
                <p><strong>{questionSources[source]}问法</strong>　{item.question}</p>}
              <Source citation={item} previewUrl={previewUrl} />
              {item.candidate_preparation && <p><strong>候选人可补充</strong>　{item.candidate_preparation}</p>}
            </div>,
          )}</div>
        </details>}
        {editor && group.map(entry => <QuestionNote key={entry.key} entry={entry} editor={editor} />)}
      </article>
    })}</div>
  </section>
}

export function CandidateBrief({ analysis, outcome, previewUrl, editor }: {
  analysis: Evaluation; outcome?: CandidateOutcome | null; previewUrl?: string; editor?: ReviewEditor
}) {
  const report = analysis.report
  if (!report) return null
  const match = analysis.match_summary
  const checks = [...(analysis.required_checks || [])].sort((left, right) =>
    Number(left.status === 'supported') - Number(right.status === 'supported'))
  const deferred = checks.some(check => check.status !== 'supported')
  const pendingGate = checks.find(check => check.hard_gate && check.status === 'conflict') ||
    checks.find(check => check.hard_gate && check.status !== 'supported')
  const mainGap = report.observations.find(item => isGap(item.label))?.finding || report.project_matches?.find(project => project.gap)?.gap
  const highlights = report.observations.find(item => !isGap(item.label))?.finding
  const summaryLines = report.summary.split(/\r?\n/).map(line => line.trim()).filter(Boolean)
  const points = ['简历未提供可概括的经历。', highlights || '暂无可核对的亮点。',
    mainGap || '未列出具体缺口，结合分项依据核对。',
  ].map((fallback, index) => shortSentence(summaryLines[index] || fallback))
  const projects = [...(report.project_matches || [])].sort((a, b) => projectStyles[a.relation].order - projectStyles[b.relation].order)
  const customers = analysis.customer_checks || []
  const customerHits = customers.filter(check => check.status === 'supported').length
  const customerPending = customers.find(check => check.status !== 'supported')
  const score = outcome?.current_score ?? match?.evidence_score ?? analysis.fit_score
  const verdict = outcome ? outcomeLabels[outcome.status] : match ? matchVerdictLabels[match.verdict] : '简历分析'
  const firstQuestion = groupQuestions(report.questions, analysis.common_questions || [])[0]?.[0]?.question.question
  const observations = report.observations.length > 0 && <div className="grid gap-3 sm:grid-cols-2">{report.observations.map((item, index) => {
    const gap = isGap(item.label)
    return <article key={index} className={`rounded-xl border p-4 ${gap ? 'border-amber-200 bg-amber-50/50' : 'border-emerald-100 bg-emerald-50/40'}`}>
      <h4 className={`font-semibold ${gap ? 'text-amber-900' : 'text-emerald-900'}`}>{item.label}</h4>
      <p className="mt-1 leading-relaxed text-slate-800">{item.finding}</p>
      {item.limit && <p className="mt-2 text-sm text-amber-900">待核实　{item.limit}</p>}
      <Source citation={item} previewUrl={previewUrl} />
    </article>
  })}</div>
  return <div className="space-y-4 text-sm">
    {match && <section className="grid gap-4 rounded-2xl bg-emerald-950 p-5 text-white sm:grid-cols-[minmax(0,1fr)_auto]">
      <div className="space-y-2">
        <h3 className="text-xl font-semibold">{verdict}</h3>
        <p className="text-emerald-100">{outcome?.reason || match.reason}</p>
        <p className="text-xs text-emerald-100">按简历中可核对的证据计算，仅供人工筛选参考。</p>
      </div>
      <div className="rounded-xl bg-emerald-50 px-4 py-3 text-emerald-950 sm:text-right">
        <p className="text-xs font-semibold">{outcome?.confirmed_at ? '当前分' : '简历证据分'}</p>
        <p className="text-3xl font-bold tabular-nums">{score}<span className="text-sm font-medium"> / 100</span></p>
        {match.covered_points != null && <p className="mt-1 text-xs">证据覆盖权重：{match.covered_points} / 100</p>}
      </div>
    </section>}
    <section className="space-y-4 rounded-2xl border border-slate-200 bg-white p-4 sm:p-6">
      <div className="space-y-2">
        <h3 className="text-lg font-semibold text-slate-900">候选人总结</h3>
      </div>
      <div className="grid gap-2 sm:grid-cols-3">
        {summaryCards.map(({ label, style }, index) => <article key={label} className={`min-w-0 rounded-xl border p-3 ${style}`}>
          <h4 className="flex items-center gap-2 font-semibold"><span className="rounded-md bg-white/70 px-1.5 py-0.5 text-xs tabular-nums">0{index + 1}</span>{label}</h4>
          <p className="mt-1 break-words leading-relaxed text-slate-800">{points[index]}</p>
        </article>)}
      </div>
      {(firstQuestion || observations) && <details>
        <summary className="mb-2 cursor-pointer text-sm font-medium text-blue-700">查看总结依据与首要面试问题</summary>
        {observations}
        {firstQuestion && <p className="mt-2 rounded-lg bg-slate-100 px-4 py-3 text-slate-800"><strong>首要面试问题　</strong>{firstQuestion}</p>}
      </details>}
    </section>
    {(match || projects.length > 0) && <section className="space-y-3">
      <h3 className="work-heading">过往项目与岗位对照</h3>
      {!projects.length && <p className="text-slate-600">简历中暂未找到可核对的相关项目。</p>}
      {projects.map((project, index) => {
        const pending = project.evidence_status === 'unverified'
        const style = projectStyles[pending ? 'gap' : project.relation]
        const fields = [
          { label: '对应 JD', value: project.requirements.join('、') || '详见匹配依据' },
          { label: project.contribution ? '本人贡献' : '匹配依据', value: project.contribution || project.relevance },
          { label: '待核实', value: project.gap || '暂无明确待核实事项' },
        ]
        return <article key={`${project.title}-${index}`} className={`rounded-xl border border-l-4 border-slate-200 bg-white p-4 ${style.card}`}>
          <h4 className="flex flex-wrap items-center gap-2 text-base font-semibold text-slate-900">
            {project.title}<span className={`rounded-full px-2 py-0.5 text-xs font-medium ${style.badge}`}>{pending ? '匹配待核实' : projectLabels[project.relation]}</span>
          </h4>
          <dl className="mt-3 grid gap-2 sm:grid-cols-3">{fields.map(({ label, value }, i) => <div key={label} className={`min-w-0 rounded-lg px-3 py-2 ${i === 2 ? 'bg-amber-50' : 'bg-slate-50'}`}>
            <dt className="text-xs font-semibold text-slate-700">{label}</dt><dd className="mt-1 break-words text-slate-800">{value}</dd>
          </div>)}</dl>
          {project.outcome && <p className="mt-2 text-slate-700"><strong>交付成果　</strong>{project.outcome}</p>}
          <Source citation={project} previewUrl={previewUrl} label="查看简历原文" />
        </article>
      })}
    </section>}
    <section className="space-y-3 rounded-2xl border border-slate-200 bg-white p-4 sm:p-6">
      <h3 className="work-heading">匹配结论</h3>
      {analysis.jd_warnings?.map(warning => <p key={warning} className="rounded-lg bg-amber-50 px-3 py-2 text-amber-900">{warning}</p>)}
      <div className={`grid gap-2 ${customers.length ? 'sm:grid-cols-2' : ''}`}>
        <article className="min-w-0 rounded-xl border border-emerald-100 bg-emerald-50/50 p-3">
          <h4 className="font-semibold text-slate-800">岗位匹配</h4>
          <p className="mt-1 text-2xl font-bold tabular-nums text-emerald-950">{score != null ? `${score} / 100 · ` : ''}{verdict}</p>
          {outcome?.mismatch_below != null && <span className="text-base text-slate-600">不匹配线 {outcome.mismatch_below} 分</span>}
          {outcome?.match_points?.length ? <ol className="mt-4 list-decimal space-y-3 pl-7 text-lg leading-relaxed marker:font-semibold">
            {outcome.match_points.map(point => <li key={point.title + point.detail}><strong>{point.title}</strong><div>{point.detail}</div></li>)}
          </ol> : <p className="mt-3 text-lg leading-relaxed">{outcome?.reason || [points[1], points[2]].join(' ')}</p>}
        </article>
        {customers.length > 0 && <article className="min-w-0 rounded-xl border border-emerald-100 bg-emerald-50/50 p-3">
          <h4 className="font-semibold text-slate-800">客户明确提出的要求</h4>
          <p className="mt-1 text-2xl font-bold tabular-nums text-emerald-950">{customerHits} / {customers.length} 项有证据</p>
          <p className="mt-1 break-words text-slate-700">{customerPending ? `${requirementLabels[customerPending.status]} · ${customerPending.requirement}` : '各项均有简历证据。'}</p>
          <details className="mt-2"><summary className="cursor-pointer text-sm font-medium text-blue-700">查看客户要求对照</summary>
            <ul className="mt-1 list-disc space-y-1 pl-5">{customers.map(check => <li key={check.requirement}>
              {check.requirement} · {requirementLabels[check.status]}<Source citation={check} previewUrl={previewUrl} />
            </li>)}</ul>
          </details>
        </article>}
      </div>
    </section>
    {analysis.dimensions.length > 0 && <details className="rounded-lg border border-slate-200 bg-white p-3">
      <summary className="cursor-pointer font-medium text-blue-700">{match ? '岗位要求与评分依据' : '全部评分依据'}</summary>
      <ul className="mt-2 space-y-3">{analysis.dimensions.map(dimension => {
        const meta = analysis.rubric.find(item => item.name === dimension.name)
        return <li key={dimension.name} className={match ? 'rounded-lg border border-slate-200 p-3' : undefined}>
          <strong>{meta?.label || dimension.name} · {dimension.evidence_status === 'unverified' ? '引用待核实，暂不计分' : `${dimension.score}${meta ? ` / ${meta.max_points}` : ''}`}</strong>
          {match && meta?.description && <p className="mt-1"><strong>岗位考察　</strong>{meta.description}</p>}
          <p>{match && <strong>得分原因　</strong>}{dimension.reason}</p>
          {dimension.gap && <p><strong>尚缺证据　</strong>{dimension.gap}</p>}
          {match && !dimension.evidence && dimension.evidence_status !== 'unverified' && <p className="text-slate-600">简历未提供可核对的原文。</p>}
          <Source citation={dimension} previewUrl={previewUrl} />
          {!!meta?.anchors?.length && <details className="mt-1">
            <summary className="cursor-pointer text-sm font-medium text-blue-700">查看评分标准</summary>
            <ul className="ml-5 list-disc text-slate-700">{meta.anchors.map((anchor, index) => <li key={index}>{anchor}</li>)}</ul>
          </details>}
        </li>
      })}</ul>
    </details>}
    {editor ? <Questions personal={report.questions} common={analysis.common_questions || []} previewUrl={previewUrl} editor={editor} /> :
      <details className="space-y-2 rounded-lg border border-slate-200 bg-white p-3">
        <summary className="cursor-pointer font-medium text-blue-700">面试提问与追问</summary>
        <Questions personal={report.questions} common={analysis.common_questions || []} previewUrl={previewUrl} />
      </details>}
    {checks.length > 0 && <details className="space-y-2 rounded-lg border border-slate-200 bg-white p-3">
      <summary className="cursor-pointer font-medium text-blue-700">
        岗位必备项{(match ? Boolean(pendingGate) : deferred) && <span className="ml-2 rounded bg-amber-100 px-2 py-1 text-amber-900">{match ? '优先核验' : '评分暂缓'}</span>}
      </summary>
      <ul className="space-y-2">{checks.map(check => <li key={check.requirement} className="rounded-lg bg-slate-50 p-3">
        <strong>{check.requirement}</strong>
        {check.hard_gate && <span className="ml-2 text-xs text-slate-600">硬性条件</span>}
        {!check.hard_gate && check.decision_role && <span className="ml-2 text-xs text-slate-600">{check.decision_role === 'screen' ? '需先核实' : '面试补证'}</span>}
        <span className={`ml-2 ${check.status === 'supported' ? 'text-emerald-800' : 'text-amber-800'}`}>
          {check.evidence_status === 'unverified' ? '引用待核实' : requirementLabels[check.status]}
        </span>
        {check.reason && <p className="text-slate-700">{check.reason}</p>}
        <Source citation={check} previewUrl={previewUrl} />
      </li>)}</ul>
    </details>}
  </div>
}
