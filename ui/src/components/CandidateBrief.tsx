import type { CandidateReview, Citation, Evaluation, InterviewQuestion, RequirementCheck } from '../types'

const requirementLabels: Record<RequirementCheck['status'], string> = {
  supported: '有简历证据', partial: '部分支持', missing: '未披露', conflict: '明确冲突',
}
const topicLabels = { jd: '岗位缺口', project: '项目缺口', theme: '主题缺口', focus: '面试重点' }
const questionSources = { personal: '候选人专属', common: '同岗通用' }
export const matchVerdictLabels = {
  gate_conflict: '不符合岗位门槛', needs_review: '需核实',
  strong: '适合进一步面试', moderate: '可进一步了解', low: '匹配度偏低',
}
const projectLabels = { direct: '直接匹配', transferable: '经验可迁移', gap: '仍有关键缺口' }
const isGap = (label: string) => /缺口|差距|不足|短板|待核/.test(label)

function Source({ citation, previewUrl }: { citation: Citation; previewUrl?: string }) {
  if (!citation.evidence) return null
  const { location, evidence } = citation
  const quote = evidence.trim().replace(/\s+/g, ' ')
  const excerpt = location?.excerpt || quote
  const start = excerpt.indexOf(quote)
  return <details className="mt-1">
    <summary className="cursor-pointer text-sm font-medium text-blue-700">{location?.label || '简历原文'}</summary>
    <blockquote className="mt-1 whitespace-pre-wrap border-l-2 border-slate-200 pl-3 text-sm text-slate-700">
      {start < 0 ? evidence : <>{excerpt.slice(0, start)}<mark className="bg-amber-100">{quote}</mark>{excerpt.slice(start + quote.length)}</>}
    </blockquote>
    {previewUrl && location?.page && <a
      className="mt-2 inline-block text-sm font-medium text-blue-700 underline"
      href={`${previewUrl}#page=${location.page}`} target="_blank" rel="noreferrer"
    >打开 PDF 第 {location.page} 页</a>}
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

export function CandidateBrief({ analysis, previewUrl, editor }: {
  analysis: Evaluation; previewUrl?: string; editor?: ReviewEditor
}) {
  const report = analysis.report
  if (!report) return null
  const match = analysis.match_summary
  const checks = [...(analysis.required_checks || [])].sort((left, right) =>
    Number(left.status === 'supported') - Number(right.status === 'supported'))
  const deferred = checks.some(check => check.status !== 'supported')
  const pendingGate = checks.find(check => check.hard_gate && check.status === 'conflict') ||
    checks.find(check => check.hard_gate && check.status !== 'supported')
  const priorityCheck = pendingGate || checks.find(check => check.status !== 'supported')
  const mainGap = priorityCheck ? `${priorityCheck.requirement}：${priorityCheck.reason || requirementLabels[priorityCheck.status]}`
    : report.observations.find(item => isGap(item.label))?.finding || analysis.dimensions.find(item => item.gap)?.gap
  const highlights = report.observations.filter(item => !isGap(item.label)).slice(0, 2)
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
        <h3 className="text-xl font-semibold">{matchVerdictLabels[match.verdict]}</h3>
        <p className="text-emerald-100">{match.reason}</p>
        <p className="text-xs text-emerald-100">按简历中可核对的证据计算，仅供人工筛选参考。</p>
      </div>
      <div className="rounded-xl bg-emerald-50 px-4 py-3 text-emerald-950 sm:text-right">
        <p className="text-xs font-semibold">简历证据分</p>
        <p className="text-3xl font-bold tabular-nums">{match.evidence_score}<span className="text-sm font-medium"> / 100</span></p>
        {match.covered_points != null && <p className="mt-1 text-xs">证据覆盖权重：{match.covered_points} / 100</p>}
      </div>
    </section>}
    <section className="space-y-4 rounded-2xl border border-slate-200 bg-white p-4 sm:p-6">
      <div className="space-y-2">
        <h3 className="text-lg font-semibold text-slate-900">候选人总结</h3>
        {report.summary && <p className="text-base leading-relaxed text-slate-700">{report.summary}</p>}
      </div>
      <div className="grid gap-3 sm:grid-cols-2">
        <article className="space-y-2 rounded-xl border border-l-4 border-emerald-200 border-l-emerald-600 bg-emerald-50 p-4 text-emerald-950">
          <h4 className="text-base font-semibold">主要亮点</h4>
          {highlights.length ? <ul className="list-disc space-y-1.5 pl-4">
            {highlights.map((item, index) => <li key={index}>{item.finding}</li>)}
          </ul> : <p>暂无可核对的亮点。</p>}
        </article>
        <article className="space-y-2 rounded-xl border border-l-4 border-amber-200 border-l-amber-500 bg-amber-50 p-4 text-amber-950">
          <h4 className="text-base font-semibold">差距与优先核验</h4>
          <p>{mainGap || '未列出具体缺口，结合分项依据核对。'}</p>
        </article>
      </div>
      {firstQuestion && <p className="rounded-lg bg-slate-100 px-4 py-3 text-slate-800"><strong>首要面试问题　</strong>{firstQuestion}</p>}
      {observations && (match ? <details>
        <summary className="mb-2 cursor-pointer text-sm font-medium text-blue-700">查看亮点与差距的简历依据</summary>
        {observations}
      </details> : observations)}
    </section>
    {!match && <Questions personal={report.questions} common={analysis.common_questions || []} previewUrl={previewUrl} editor={editor} />}
    {checks.length > 0 && <details className="space-y-2">
      <summary className="cursor-pointer font-medium text-blue-700">
        岗位必备项{(match ? Boolean(pendingGate) : deferred) && <span className="ml-2 rounded bg-amber-100 px-2 py-1 text-amber-900">{match ? '优先核验' : '评分暂缓'}</span>}
      </summary>
      <ul className="space-y-2">{checks.map(check => <li key={check.requirement} className="rounded-lg bg-slate-50 p-3">
        <strong>{check.requirement}</strong>
        {check.hard_gate && <span className="ml-2 text-xs text-slate-600">硬性条件</span>}
        <span className={`ml-2 ${check.status === 'supported' ? 'text-emerald-800' : 'text-amber-800'}`}>
          {requirementLabels[check.status]}
        </span>
        {check.reason && <p className="text-slate-700">{check.reason}</p>}
        <Source citation={check} previewUrl={previewUrl} />
      </li>)}</ul>
    </details>}
    {analysis.dimensions.length > 0 && <details open={Boolean(match)}>
      <summary className="cursor-pointer font-medium text-blue-700">{match ? '岗位要求与评分依据' : '全部评分依据'}</summary>
      <ul className="mt-2 space-y-3">{analysis.dimensions.map(dimension => {
        const meta = analysis.rubric.find(item => item.name === dimension.name)
        return <li key={dimension.name} className={match ? 'rounded-lg border border-slate-200 p-3' : undefined}>
          <strong>{meta?.label || dimension.name} · {dimension.score}{meta && ` / ${meta.max_points}`}</strong>
          {match && meta?.description && <p className="mt-1"><strong>岗位考察　</strong>{meta.description}</p>}
          <p>{match && <strong>得分原因　</strong>}{dimension.reason}</p>
          {dimension.gap && <p><strong>尚缺证据　</strong>{dimension.gap}</p>}
          {match && !dimension.evidence && <p className="text-slate-600">简历未提供可核对的原文。</p>}
          <Source citation={dimension} previewUrl={previewUrl} />
          {!!meta?.anchors?.length && <details className="mt-1">
            <summary className="cursor-pointer text-sm font-medium text-blue-700">查看评分标准</summary>
            <ul className="ml-5 list-disc text-slate-700">{meta.anchors.map((anchor, index) => <li key={index}>{anchor}</li>)}</ul>
          </details>}
        </li>
      })}</ul>
    </details>}
    {(match || !!report.project_matches?.length) && <section className="space-y-3">
      <h3 className="work-heading">过往项目与岗位对照</h3>
      {!report.project_matches?.length && <p className="text-slate-600">简历中暂未找到可核对的相关项目。</p>}
      <div className="grid gap-3 sm:grid-cols-2">{report.project_matches?.map((project, index) =>
        <article key={index} className="rounded-lg border border-slate-200 p-4">
          <h4 className="font-semibold">{project.title} <span className="ml-1 rounded-full bg-emerald-50 px-2 py-1 text-xs font-medium text-emerald-900">{projectLabels[project.relation]}</span></h4>
          {!!project.requirements.length && <p className="mt-2"><strong>对照岗位要求　</strong>{project.requirements.join('、')}</p>}
          <p className="mt-1"><strong>关联　</strong>{project.relevance}</p>
          {project.gap && <p className="mt-1"><strong>仍需核验　</strong>{project.gap}</p>}
          {project.evidence ? <Source citation={project} previewUrl={previewUrl} /> : <p className="mt-1 text-slate-600">简历未提供可核对的原文。</p>}
        </article>,
      )}</div>
    </section>}
    {match && <Questions personal={report.questions} common={analysis.common_questions || []} previewUrl={previewUrl} editor={editor} />}
  </div>
}
