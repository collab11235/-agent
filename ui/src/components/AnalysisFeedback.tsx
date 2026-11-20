import { useState } from 'react'
import type { Evaluation, FeedbackRecord } from '../types'
import { FeedbackReview, judgmentLabels } from './FeedbackReview'

export function AnalysisFeedback({ batchId, candidateId, analysis, initial = [] }: {
  batchId: string; candidateId: string; analysis: Evaluation; initial?: FeedbackRecord[]
}) {
  const [records, setRecords] = useState(initial)
  const targets = [
    ...(analysis.required_checks || []).map((item, index) => ({ value: `required_checks:${index}`, label: `必备条件 · ${item.requirement}` })),
    ...(analysis.customer_checks || []).map((item, index) => ({ value: `customer_checks:${index}`, label: `客户要求 · ${item.requirement}` })),
    ...analysis.dimensions.map((item, index) => ({ value: `dimensions:${index}`, label: `评分维度 · ${item.name}` })),
  ]

  return <section className="rounded-xl border border-slate-200 p-4 space-y-3" aria-label="分析反馈">
    <h3 className="font-semibold text-slate-900">证据复核</h3>
    <p className="work-muted">对照岗位要求、AI 判断和原文。面试新事实请切换到「补充面试信息」生成复评。</p>
    <div className="space-y-3">{targets.map(t => {
      const [section, rawIndex] = t.value.split(':')
      const item = section === 'dimensions' ? analysis.dimensions[Number(rawIndex)] : section === 'required_checks' ? analysis.required_checks![Number(rawIndex)] : analysis.customer_checks![Number(rawIndex)]
      return <article key={t.value} className="rounded-xl border border-slate-200 overflow-hidden">
        <div className="grid md:grid-cols-2 gap-4 p-4">
          <div><h4 className="font-semibold">{t.label}</h4><p className="work-muted mt-2">AI 原始判断</p>
            <p>{'status' in item ? judgmentLabels[item.status] : `${item.score} 分`}</p><p className="text-sm mt-1 whitespace-pre-wrap">{item.reason}</p></div>
          <div><p className="work-muted">简历原文</p><blockquote className="border-l-2 border-brand-300 bg-slate-50 p-3 text-sm whitespace-pre-wrap mt-2">{item.evidence || '该项没有已保存引文，请查看原始简历后再判断。'}</blockquote>
            <p className="work-muted mt-1">{item.location?.label}</p></div>
        </div>
        <div className="border-t border-slate-100 px-4 py-2 flex justify-between items-center gap-2"><span className="work-muted">{records.filter(r => `${r.section}:${r.index}` === t.value).length} 条反馈</span>
        </div>
      </article>
    })}</div>
    {records.length > 0 && <details>
      <summary className="cursor-pointer text-sm font-medium">已保存反馈（{records.length}）</summary>
      <ul className="mt-2 space-y-3">{records.map(item => <li key={item.request_id} className="rounded-lg bg-slate-50 p-3 text-sm">
        <FeedbackReview record={item} batchId={batchId} candidateId={candidateId}
          onSaved={saved => setRecords(previous => previous.map(r => r.request_id === saved.request_id ? saved : r))} />
        <time className="text-slate-500">{new Date(item.created_at).toLocaleString()}</time>
      </li>)}</ul>
    </details>}
    {records.some(item => item.status === 'accepted' && item.kind !== 'new_information') && <a
      className="inline-block text-sm text-blue-700 underline"
      href={`/api/history/${batchId}/analysis-feedback/dataset`}>导出本批次已确认纠错样本</a>}
  </section>
}
