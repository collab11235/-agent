import { useEffect, useState } from 'react'
import { api } from '../api/client'
import type { FeedbackRecord } from '../types'
import { FeedbackReview, feedbackLabels, feedbackStatuses, judgmentLabels } from './FeedbackReview'
import { WorkbenchDialog } from './WorkbenchDialog'

type RecordRow = FeedbackRecord & { batch_id: string; candidate_id: string; candidate_name: string; job: string; label_conflict?: boolean }
type Change = { case_id: string; requirement: string; evidence: string; expected: string | number; baseline: string | number | null; candidate: string | number | null; change: 'improved' | 'regressed' | 'same' }
type Metric = { available: number; status_cases: number; status_correct: number; score_cases: number; score_absolute_error: number }
type Evaluation = { id: string; job: string; created_at: string; purpose: 'development' | 'holdout'; baseline_version: string; candidate_version: string; labeled_cases: number; dataset_sha256: string; changes: Change[]; baseline: Metric; candidate: Metric; improved: number; regressed: number; same: number }
type Overview = { jobs: string[]; stats: { total: number; pending: number; accepted: number; labeled: number; samples: number; conflicts: number }; records: RecordRow[]; evaluations: Evaluation[] }
const display = (value: string | number | null) => value === null ? '结果缺失' : judgmentLabels[String(value)] || value

export function DataFlywheel({ initialStatus = '' }: { initialStatus?: string }) {
  const [data, setData] = useState<Overview>()
  const [job, setJob] = useState('')
  const [status, setStatus] = useState(initialStatus)
  const [samples, setSamples] = useState<RecordRow[]>()
  const [revision, setRevision] = useState(0)
  const [error, setError] = useState('')
  const [record, setRecord] = useState<RecordRow>()
  const [evaluation, setEvaluation] = useState<Evaluation>()
  const [change, setChange] = useState('')
  const [importing, setImporting] = useState(false)
  const [busy, setBusy] = useState(false)
  const [purpose, setPurpose] = useState('development')
  const [oldVersion, setOldVersion] = useState('')
  const [newVersion, setNewVersion] = useState('')
  const [files, setFiles] = useState<Record<string, File | undefined>>({})
  function load() { setRevision(value => value + 1) }
  useEffect(() => {
    const request = new AbortController()
    setData(undefined)
    setError('')
    api.get<Overview>('/api/flywheel', { params: { job }, signal: request.signal })
      .then(result => setData(result.data))
      .catch(() => { if (!request.signal.aborted) setError('无法读取数据飞轮，请刷新重试。') })
    return () => request.abort()
  }, [job, revision])
  useEffect(() => {
    if (status !== 'samples') return
    const request = new AbortController()
    setSamples(undefined)
    api.get<{ samples: RecordRow[] }>('/api/flywheel/dataset', { params: { job }, signal: request.signal })
      .then(result => setSamples(result.data.samples))
      .catch(() => { if (!request.signal.aborted) setError('无法读取纠错样本，请刷新重试。') })
    return () => request.abort()
  }, [job, revision, status])
  async function evaluate() {
    setBusy(true); setError('')
    try {
      const payload: Record<string, unknown> = { job, baseline_version: oldVersion, candidate_version: newVersion, purpose }
      for (const name of ['dataset', 'baseline', 'candidate']) {
        if (!files[name] || files[name]!.size > 2_500_000) throw new Error('请选择完整的 JSON 文件，每份不超过 2.5 MB。')
        payload[name] = JSON.parse((await files[name]!.text()).replace(/^\uFEFF/, ''))
      }
      await api.post('/api/flywheel/evaluations', payload)
      setImporting(false); load()
    } catch { setError('评估未保存：请检查 JSON 格式、文件大小、人工标签及新旧结果的岗位标准，版本名称必须不同。') }
    finally { setBusy(false) }
  }
  const latest = data?.evaluations[0]
  const rows = status === 'samples' ? samples || [] : data?.records.filter(r => !status || r.status === status) || []
  const summary = data?.stats
  return <section className="work-page space-y-5">
    <div className="flex flex-wrap justify-between gap-3 items-start"><div><h1 className="work-title">数据飞轮</h1><p className="work-muted mt-1">把原文纠错积累为样本，用固定样本检验分析版本。</p></div>
      <div className="flex flex-wrap gap-2"><select aria-label="飞轮岗位" className="work-input" value={job} onChange={e => setJob(e.target.value)}><option value="">全部岗位</option>{data?.jobs.map(j => <option key={j}>{j}</option>)}</select><button className="work-button" onClick={() => void load()}>刷新</button></div></div>
    {error && <p role="alert" className="work-alert work-alert-error">{error}</p>}
    {!data && !error && <p role="status">正在读取反馈…</p>}
    {data && <>
      <div className="grid grid-cols-3 gap-3">
        {([['pending_review', '等待人工审核', data.stats.pending], ['', '收集到的反馈', data.stats.total], ['samples', '可用纠错样本', data.stats.samples]] as const).map(([filter, label, value]) =>
          <button type="button" key={label} className="work-card desk-kpi" aria-pressed={filter === status} onClick={() => setStatus(filter)}>
            <span>{label}</span><strong>{value}</strong>
          </button>)}
      </div>
      <div className="work-card space-y-4"><div className="flex flex-wrap justify-between gap-3 items-center"><h2 className="work-heading">反馈记录</h2><div className="flex flex-wrap gap-2"><select aria-label="反馈状态" className="work-input" value={status} onChange={e => setStatus(e.target.value)}><option value="">全部状态</option><option value="samples">可用纠错样本</option>{Object.entries(feedbackStatuses).map(([v, label]) => <option value={v} key={v}>{label}</option>)}</select><a className="work-button" href={`/api/flywheel/dataset?job=${encodeURIComponent(job)}`}>导出已确认样本</a></div></div>
        <div className="overflow-x-auto"><table className="w-full text-sm text-left"><thead className="bg-slate-50 text-slate-500"><tr>{['候选人 / 岗位', '反馈类型', '对应要求', '状态', '操作'].map(t => <th className="p-3 whitespace-nowrap" key={t}>{t}</th>)}</tr></thead><tbody>{rows.map(r => <tr key={`${r.batch_id}:${r.candidate_id}:${r.request_id}`} className="border-t border-slate-100"><td className="p-3"><strong>{r.candidate_name}</strong><p className="work-muted">{r.job}</p></td><td className="p-3">{feedbackLabels[r.kind]}</td><td className="p-3">{r.item_snapshot.requirement || r.item_snapshot.name}{r.label_conflict && <p className="text-amber-700">标签冲突</p>}</td><td className="p-3 whitespace-nowrap">{feedbackStatuses[r.status]}</td><td className="p-3"><button className="work-button whitespace-nowrap" onClick={() => setRecord(r)}>{r.status === 'pending_review' ? '审核反馈' : '查看详情'}</button></td></tr>)}</tbody></table>{rows.length === 0 && <p className="py-8 text-center work-muted">{status === 'samples' && !samples ? '正在读取样本…' : '当前范围没有记录。可在候选人的「复核与补充」中提交原文纠错。'}</p>}</div></div>
      <div className="work-card space-y-4"><h2 className="work-heading">样本积累</h2><div className="grid sm:grid-cols-4 gap-3">{[['收集反馈', summary!.total], ['人工确认', summary!.accepted], ['标注人工期望', summary!.labeled], ['去重后样本', summary!.samples]].map(([label, value], i) => <div key={label} className="rounded-lg border border-slate-200 bg-slate-50 p-4"><p className="work-muted">0{i + 1} · {label}</p><p className="text-2xl font-semibold mt-1">{value}</p></div>)}</div><p className="work-muted">新增事实通过信息补充复评。样本按简历、岗位标准及要求去重；无人工期望的反馈不计入样本。独立评估需另行准备固定样本。</p>
        {summary!.conflicts > 0 && <p role="alert" className="text-amber-800">有 {summary!.conflicts} 组人工标签冲突，已暂时排除；请在反馈列表中复核。</p>}</div>
      <div className="grid lg:grid-cols-2 gap-4"><div className="work-card space-y-4"><h2 className="work-heading">问题来自哪里</h2>{Object.entries(feedbackLabels).map(([kind, label]) => { const count = data.records.filter(r => r.kind === kind).length; return <div key={kind} className="flex items-center gap-3 text-sm"><span className="w-32 shrink-0">{label}</span><div className="bg-slate-100 rounded-full h-2 flex-1"><div className="h-2 bg-brand-400 rounded-full" style={{ width: `${count / Math.max(1, data.stats.total) * 100}%` }} /></div><span>{count}</span></div> })}</div>
      <div className="work-card space-y-3"><div className="flex flex-wrap justify-between items-center gap-2"><h2 className="work-heading">版本评估</h2><button className="work-button" disabled={!job} onClick={() => { setError(''); setImporting(true) }}>创建版本评估</button></div>
        {!job && <p className="work-muted">选择具体岗位后，可导入样本与两份结果创建评估。</p>}
        {latest ? <><p className="text-sm">{latest.baseline_version} → {latest.candidate_version} · {latest.labeled_cases} 项标注</p><p className="work-muted">{latest.purpose === 'holdout' ? '独立留出评估（创建者声明）' : '开发样本评估'} · 待人工评审，未自动发布</p>
          {(['baseline', 'candidate'] as const).map(k => <p className="text-sm" key={k}>{k === 'baseline' ? '旧版' : '新版'}：判断一致 {latest[k].status_correct}/{latest[k].status_cases}；分数绝对误差合计 {latest[k].score_absolute_error}（{latest[k].score_cases} 项）</p>)}
          <div className="flex flex-wrap gap-4">{(['improved', 'regressed', 'same'] as const).map((key, i) => <button className="text-sm text-brand-700 underline" key={key} onClick={() => { setEvaluation(latest); setChange(key) }}>{['改善', '退步', '保持'][i]} {latest[key]} 项</button>)}</div><p className="work-muted">衡量与人工期望的一致性，不能等同于招聘准确率。</p></> : <p className="work-muted">尚无版本评估。选择岗位，导入固定样本和两份分析结果即可对比。</p>}</div></div>
      {data.evaluations.length > 0 && <details className="work-card"><summary className="cursor-pointer font-semibold">历史版本评估（{data.evaluations.length}）</summary><div className="space-y-2 mt-3">{data.evaluations.map(item => <button key={item.id} className="work-button block" onClick={() => { setEvaluation(item); setChange('') }}>{item.job} · {item.baseline_version} → {item.candidate_version} · {new Date(item.created_at).toLocaleString()}</button>)}</div></details>}
    </>}
    {record && <WorkbenchDialog title="审核分析反馈" description={record.candidate_name + ' · ' + record.job} onClose={() => setRecord(undefined)}><FeedbackReview key={record.request_id} record={record} batchId={record.batch_id} candidateId={record.candidate_id} onSaved={() => { setRecord(undefined); void load() }} /></WorkbenchDialog>}
    {evaluation && <WorkbenchDialog title="版本评估详情" description={`${evaluation.baseline_version} → ${evaluation.candidate_version}`} onClose={() => setEvaluation(undefined)}><p className="work-muted break-all">固定数据摘要：{evaluation.dataset_sha256}</p><label className="block text-sm my-3">样本变化<select className="work-input ml-2" value={change} onChange={e => setChange(e.target.value)}><option value="">全部</option><option value="improved">改善</option><option value="regressed">退步</option><option value="same">保持</option></select></label><div className="space-y-4">{evaluation.changes.filter(c => !change || c.change === change).map(c => <article key={c.case_id} className="border rounded-lg p-4 space-y-3"><h3 className="font-semibold">{c.requirement}</h3><blockquote className="bg-slate-50 p-3 border-l-2 whitespace-pre-wrap">{c.evidence || '样本没有附引文，请回到源报告核对。'}</blockquote><p>人工期望：{display(c.expected)}</p><div className="grid sm:grid-cols-2 gap-2"><p className="bg-blue-50 p-3 rounded">旧版：{display(c.baseline)}</p><p className="bg-blue-50 p-3 rounded">新版：{display(c.candidate)}</p></div><p className="work-muted">{c.change === 'same' ? '保持不变可能包含两个版本都不符合人工期望的情况。' : c.change === 'regressed' ? '新版比旧版更偏离人工期望，需修正后复测。' : '新版更接近人工期望。'}</p></article>)}{!evaluation.changes.some(c => !change || c.change === change) && <p className="work-muted">该分类没有样本。</p>}</div></WorkbenchDialog>}
    {importing && <WorkbenchDialog title="创建版本评估" busy={busy} onClose={() => setImporting(false)}><div className="space-y-4"><p className="work-muted">岗位：{job}。使用已确认、含人工期望的样本和同一岗位标准下的两份分析结果；不会调用模型。</p><label className="block text-sm">评估用途<select className="work-input w-full mt-1" value={purpose} onChange={e => setPurpose(e.target.value)}><option value="development">开发样本评估</option><option value="holdout">独立留出评估（我确认未用于本轮调整）</option></select></label>{[['旧版名称', oldVersion, setOldVersion], ['新版名称', newVersion, setNewVersion]].map(([label, value, setter]) => <label key={String(label)} className="block text-sm">{String(label)}<input className="work-input w-full mt-1" value={String(value)} maxLength={80} onChange={e => (setter as (v: string) => void)(e.target.value)} /></label>)}{[['dataset', '固定标注样本 JSON'], ['baseline', '旧版分析结果 JSON'], ['candidate', '新版分析结果 JSON']].map(([key, label]) => <label key={key} className="block text-sm">{label}<input className="block mt-1 w-full" type="file" accept=".json" onChange={e => setFiles(f => ({ ...f, [key]: e.target.files?.[0] }))} /></label>)}<p className="work-muted">从反馈记录导出样本；新旧结果可在候选人的证据复核区导出所属批次原始分析结果。开发样本不能冒充独立评估。</p>{error && <p role="alert" className="text-red-700">{error}</p>}<button className="work-button" disabled={busy || !oldVersion.trim() || !newVersion.trim() || !files.dataset || !files.baseline || !files.candidate} onClick={() => void evaluate()}>{busy ? '正在评估…' : '计算并保存评估'}</button></div></WorkbenchDialog>}
  </section>
}
