import React, { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { AxiosError } from 'axios'
import { JobRequirementsReview } from './JobRequirementsReview'
import { WorkbenchDialog } from './WorkbenchDialog'
import { JobBatchParser } from './JobBatchParser'
import { useJobTasks, type JobTask } from './JobParseTasks'
import { ChevronRight, Loader2, Plus, Trash2 } from 'lucide-react'
import { usePrescreenDraft } from './usePrescreenDraft'
import {
  deferFeishuJobDraft, deleteSavedJob, feishuDraftLogin, getSavedJob, listSavedJobs, parseFeishuJobDraft, parseJD,
  prescreenFeishuJobDraft, previewFeishuJobDraft, previewJD, saveFeishuJobDraft, saveJobProfile, type JobDraftEdits,
} from '../api/client'
import type {
  JDStructured,
  SavedJobSummary,
  SavedJobProfile,
  ScoringDimension,
  ScoringSchema,
} from '../types'

interface Props {
  newJobRequest?: number
  draftOnly?: boolean
  onParsed: (jdText: string, structured: JDStructured, schema: ScoringSchema, savedName?: string, interviewFocus?: string, hardGates?: string[], overrideHardGates?: boolean) => void
  onProceed: (schema: ScoringSchema) => void
}

function toSnakeCase(label: string): string {
  return label.trim().toLowerCase().replace(/[^a-z0-9]+/g, '_').replace(/^_|_$/g, '')
}

const EMPTY_NEW_DIM = { label: '', description: '', max_points: '' }
const scoreSourceLabel = { ai: 'AI 建议', fallback: '默认模板' }
const nonEmptyLines = (text: string) => text.split(/\r\n?|\n/).map(line => line.trim()).filter(Boolean)
const scoreRanges = (max: number) => {
  const ranges = [{ label: '0 分', tier: 0 }]
  for (let tier = 1; tier <= 4; tier++) {
    const lower = Math.floor((tier - 1) * max / 4) + 1
    const upper = Math.floor(tier * max / 4)
    if (lower <= upper) ranges.push({ label: lower === upper ? `${lower} 分` : `${lower}–${upper} 分`, tier })
  }
  return ranges
}

function resizeScoreExamples(lines: string[], max: number) {
  const last = lines[lines.length - 1]?.match(/^(?:\d+–)?(\d+) 分：/)
  if (!last) return null
  const previous = scoreRanges(Number(last[1]))
  if (previous.length !== lines.length || !previous.every(({ label }, index) => lines[index].startsWith(`${label}：`))) {
    return null
  }
  const criteria = [
    '简历未提供可核对的相关证据。',
    '简历提到相关技能或场景，具体应用和本人职责仍需核实。',
    '简历给出实际任务或案例，能证明部分岗位要求。',
    '能核对本人负责的关键环节，职责或复杂度与岗位要求接近。',
    '证据覆盖该维度的核心要求，交付结果或产出可以核对。',
  ]
  previous.forEach(({ label, tier }, index) => { criteria[tier] = lines[index].slice(label.length + 1) })
  return scoreRanges(max).map(({ label, tier }) => `${label}：${[...criteria[tier]].slice(0, 199 - label.length).join('')}`).join('\n')
}
const seniorityLabels: Record<string, string> = {
  Junior: '初级', 'Mid-level': '中级', Senior: '高级', Lead: '负责人', Principal: '资深专家',
}


export function JobDescriptionForm(props: Props) {
  const { tasks, current } = useJobTasks()
  const revision = tasks.filter(task => task.state === '已保存').length
  return <>
    {!props.draftOnly && <JobForm {...props} revision={revision} />}
    {tasks.filter(task => task.result && task.state === '待审查' && Boolean(task.draft) === Boolean(props.draftOnly)).map(task =>
      <JobForm key={task.draft ? `${task.id}:${task.draft.revision}` : task.id}
        {...props} newJobRequest={0} review={task} visible={current === task.id} />)}
  </>
}

function JobForm({ onParsed, onProceed, newJobRequest = 0, revision = 0, review, visible }: Props & {
  revision?: number; review?: JobTask; visible?: boolean
}) {
  const jobs = useJobTasks()
  const [jdText, setJdText] = useState('')
  const [search, setSearch] = useState('')
  const [editorOpen, setEditorOpen] = useState(false)
  const [batchOpen, setBatchOpen] = useState(false)
  const resultHeading = useRef<HTMLHeadingElement>(null)
  const revealParsed = useRef(false)
  const [viewJob, setViewJob] = useState<SavedJobProfile | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [preview, setPreview] = useState<JDStructured | null>(null)
  const [savedJobs, setSavedJobs] = useState<SavedJobSummary[]>([])
  const [loadingSavedJobs, setLoadingSavedJobs] = useState(true)
  const [savedJobsError, setSavedJobsError] = useState<string | null>(null)
  const [editingSavedJob, setEditingSavedJob] = useState('')
  const [savedText, setSavedText] = useState('')
  const [loadingSavedJob, setLoadingSavedJob] = useState(false)
  const [dims, setDims] = useState<ScoringDimension[]>([])
  const [resolving, setResolving] = useState(false)
  const [resolutionError, setResolutionError] = useState('')
  const pending = Boolean(preview?.conflicts?.some(conflict => !conflict.selected))
  const [scoreSource, setScoreSource] = useState<ScoringSchema['generation_source']>(null)
  const [anchorDrafts, setAnchorDrafts] = useState<Map<string, string>>(() => new Map())
  const [showAddForm, setShowAddForm] = useState(false)
  const [newDim, setNewDim] = useState(EMPTY_NEW_DIM)
  const [addError, setAddError] = useState<string | null>(null)
  const [saveName, setSaveName] = useState('')
  const [saveLoading, setSaveLoading] = useState(false)
  const [saveError, setSaveError] = useState<string | null>(null)
  const [saveStatus, setSaveStatus] = useState<number>()
  const [deferring, setDeferring] = useState(false)
  const [saveSuccess, setSaveSuccess] = useState<string | null>(null)
  const [interviewFocus, setInterviewFocus] = useState('')
  const [summary, setSummary] = useState('')
  const [requiredSkills, setRequiredSkills] = useState('')
  const draft = review?.draft
  const screen = usePrescreenDraft(draft ? (text, conflicts, signal) => prescreenFeishuJobDraft(draft.id, text, conflicts, signal) : undefined)
  const { text: screenText, busy: screenBusy, note: screenNote } = screen
  const scoreRequest = useRef<AbortController>()
  const updateTimer = useRef<number>()
  const [queuedSave, setQueuedSave] = useState(false)
  const [editingChoice, setEditingChoice] = useState(false)
  const [pendingChoice, setPendingChoice] = useState<JobDraftEdits['pending_choice']>(null)
  const [parseProof, setParseProof] = useState('')
  const activeQuestion = useRef(0)
  const questionPosition = useRef<{ node: HTMLElement; top: number; scroll: HTMLElement }>()
  function rememberQuestionPosition() {
    const scroll = resultHeading.current?.closest<HTMLElement>('.work-dialog-content')
    const node = scroll?.querySelector<HTMLElement>(`[data-review-question="${activeQuestion.current}"]`)
    if (!scroll || !node) return
    const box = node.getBoundingClientRect()
    const viewport = scroll.getBoundingClientRect()
    if (box.bottom > viewport.top && box.top < viewport.bottom)
      questionPosition.current = { node, top: box.top, scroll }
  }
  useLayoutEffect(() => {
    const anchor = questionPosition.current
    questionPosition.current = undefined
    if (anchor?.node.isConnected) anchor.scroll.scrollTop += anchor.node.getBoundingClientRect().top - anchor.top
  }, [preview])
  const humanFields = useRef({ summary: false, skills: false })
  const [scoreUpdated, setScoreUpdated] = useState(false)
  function cancelUpdates() {
    scoreRequest.current?.abort()
    window.clearTimeout(updateTimer.current)
  }
  useEffect(() => cancelUpdates, [])

  const [skipUnrelated, setSkipUnrelated] = useState(false)
  const conditions = [...new Set(nonEmptyLines(screenText))]
  const invalidScreen = conditions.length > 10 || conditions.some(row => [...row].length > 200)
  const [hardGateText, setHardGateText] = useState('')
  const [quick, setQuick] = useState<JDStructured | null>(null)
  const [quickLoading, setQuickLoading] = useState(false)

  const total = dims.reduce((s, d) => s + d.max_points, 0)
  const totalOk = total === 100 && dims.every(d => d.max_points > 0 && d.label.trim() && d.description.trim())
  const showingSavedScoring = Boolean(editingSavedJob) && jdText.trim() === savedText.trim()
  const hardGates = [...new Set(nonEmptyLines(hardGateText))]
  const hardGateError = hardGates.length > 10 || hardGates.some(gate => [...gate].length > 200)
    ? '硬门槛最多 10 项，每项最多 200 字。'
    : ''
  const anchorErrors = new Set(dims.filter(dim => {
    const anchors = nonEmptyLines(anchorDrafts.get(dim.name) ?? '')
    return anchors.length > 5 || anchors.some(anchor => [...anchor].length > 200)
  }).map(dim => dim.name))
  const configuredSchema = (): ScoringSchema => ({
    dimensions: dims.map(dim => {
      const draft = anchorDrafts.get(dim.name)
      return draft === undefined ? dim : { ...dim, anchors: nonEmptyLines(draft) }
    }),
  })

  useEffect(() => {
    if (!review) void refreshSavedJobs()
  }, [revision])

  useEffect(() => {
    if ((review && !visible) || !editorOpen || !preview || !revealParsed.current || !resultHeading.current) return
    revealParsed.current = false
    resultHeading.current.focus({ preventScroll: true })
    resultHeading.current.scrollIntoView({ block: 'start' })
  }, [editorOpen, preview, visible])

  const refreshSavedJobs = async () => {
    setLoadingSavedJobs(true)
    setSavedJobsError(null)
    try {
      setSavedJobs(await listSavedJobs())
    } catch (err: unknown) {
      const msg = '加载已保存的岗位失败，请重试。'
      setSavedJobsError(msg)
    } finally {
      setLoadingSavedJobs(false)
    }
  }

  const applyParsedJD = (text: string, structured: JDStructured, schema: ScoringSchema, brief = '', focus = '', saved = false) => {
    cancelUpdates()
    setEditingChoice(false)
    setPendingChoice(null)
    setScoreUpdated(false)
    setResolving(false)
    humanFields.current = { summary: false, skills: false }
    setResolutionError('')
    setJdText(text)
    setPreview(structured)
    screen.reset(structured.prescreen?.conditions ?? [], saved)
    setSkipUnrelated(Boolean(structured.prescreen?.skip_unrelated))
    setDims(schema.dimensions)
    setScoreSource(schema.generation_source)
    setAnchorDrafts(new Map())
    setShowAddForm(false)
    setNewDim(EMPTY_NEW_DIM)
    setAddError(null)
    setSaveError(null)
    setSaveStatus(undefined)
    setSaveSuccess(null)
    setSaveName(structured.role_title)
    setSummary(brief)
    setInterviewFocus(focus)
    setRequiredSkills(structured.required_skills.join('\n'))
  }

  async function parseForEditor(text: string, conflicts?: JDStructured['conflicts'], proof = '', signal?: AbortSignal) {
    if (!draft) return parseJD(text, conflicts, signal)
    const response = await parseFeishuJobDraft(draft.id, text, conflicts, proof, signal)
    if (!signal?.aborted) setParseProof(response.parse_proof)
    return response.result
  }

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!jdText.trim()) return
    if (preview && (preview.citations?.length || preview.conflicts?.length)) {
      setSaveSuccess('岗位原文未变化，继续使用当前解析。')
      resultHeading.current?.focus({ preventScroll: true })
      resultHeading.current?.scrollIntoView({ block: 'start' })
      return
    }
    if (!editingSavedJob && !preview && !review) {
      jobs.submit([{ text: jdText }])
      setEditorOpen(false)
      return
    }
    setLoading(true)
    setError(null)
    setSaveError(null)
    setSaveSuccess(null)
    try {
      const res = await parseForEditor(jdText)
      revealParsed.current = true
      if (preview) {
        setPreview({ ...preview, citations: res.structured.citations, conflicts: res.structured.conflicts })
      } else {
        applyParsedJD(jdText, res.structured, res.scoring_schema, res.summary)
        void screen.generate(jdText, res.structured.conflicts ?? [])
      }
      if (editingSavedJob) setSaveName(editingSavedJob)
    } catch (err: unknown) {
      const detail = err instanceof AxiosError ? err.response?.data?.detail : null
      setError(typeof detail === 'string' ? detail : '岗位解析失败，原文已保留，请检查服务连接后重试。')
    } finally {
      setLoading(false)
    }
  }

  const handleLoadSavedJob = async (name: string, action: 'use' | 'view' | 'edit' = 'edit') => {
    setEditingSavedJob('')
    setSavedText('')
    if (!name) return
    setLoadingSavedJob(true)
    setError(null)
    setSavedJobsError(null)
    try {
      const job = await getSavedJob(name)
      if (action === 'view') { setViewJob(job); return }
      if (action === 'use') {
        onParsed(job.jd_text, job.structured, job.scoring_schema, job.name, job.interview_focus, job.hard_gates)
        onProceed(job.scoring_schema)
        return
      }
      setViewJob(null)
      revealParsed.current = true
      applyParsedJD(job.jd_text, job.structured, job.scoring_schema, job.summary, job.interview_focus, true)
      setHardGateText((job.hard_gates ?? []).join('\n'))
      setQuick(null)
      setEditingSavedJob(job.name)
      setSavedText(job.jd_text)
      setSaveName(job.name)
      setEditorOpen(true)
    } catch (err: unknown) {
      const msg = '加载岗位失败，请重试。'
      setSavedJobsError(msg)
    } finally {
      setLoadingSavedJob(false)
    }
  }

  const removeSavedJob = async (name: string) => {
    if (!window.confirm(`删除「${name}」？历史批次仍保留原岗位配置。`)) return
    try {
      await deleteSavedJob(name)
      if (editingSavedJob === name) {
        setEditingSavedJob('')
        setSavedText('')
      }
      await refreshSavedJobs()
    } catch {
      setSavedJobsError('删除岗位失败，请重试。')
    }
  }

  useEffect(() => {
    if (newJobRequest) startNewJob()
  }, [newJobRequest])

  function startNewJob() {
    cancelUpdates()
    screen.reset([], false)
    setResolving(false)
    setScoreUpdated(false)
    setResolutionError('')
    setEditorOpen(true)
    setEditingSavedJob('')
    setSavedText('')
    setJdText('')
    setDims([])
    setAnchorDrafts(new Map())
    setPreview(null)
    setQuick(null)
    setSaveName('')
    setSummary('')
    setInterviewFocus('')
    setRequiredSkills('')
    setHardGateText('')
    setError(null)
    setSaveError(null)
    setSaveSuccess(null)
  }

  useEffect(() => {
    if (!review?.result || (draft && !visible)) return
    revealParsed.current = true
    const result = review.result
    applyParsedJD(review.text, result.structured, result.scoring_schema, result.summary)
    setEditorOpen(true)
    setParseProof(draft?.parse_proof ?? '')
    const edits = draft?.review_edits
    if (edits) {
      setJdText(edits.jd_text)
      setPreview(edits.preview)
      setDims(edits.dimensions)
      setScoreSource(edits.score_source)
      setAnchorDrafts(new Map(Object.entries(edits.anchor_drafts)))
      setSaveName(edits.save_name)
      setSummary(edits.summary)
      setInterviewFocus(edits.interview_focus)
      setRequiredSkills(edits.required_skills)
      setHardGateText(edits.hard_gates)
      screen.edit(edits.prescreen_text)
      setSkipUnrelated(edits.skip_unrelated)
      setPendingChoice(edits.pending_choice)
      setEditingChoice(Boolean(edits.pending_choice))
      setParseProof(edits.parse_proof)
      humanFields.current = { summary: true, skills: true }
      if (edits.new_dimension) {
        setShowAddForm(true)
        setNewDim(edits.new_dimension)
      }
      const conflicts = edits.preview?.conflicts ?? []
      if (edits.needs_score_update && conflicts.length && conflicts.every(item => item.selected)) {
        updateScore(conflicts, edits.jd_text, edits.parse_proof)
      }
      return
    }
    const timer = window.setTimeout(() => void screen.generate(review.text, result.structured.conflicts ?? []), 0)
    return () => window.clearTimeout(timer)
  }, [review?.id, draft ? visible : undefined])

  function presentSaveError(err: unknown, fallback: string) {
    const detail = err instanceof AxiosError ? err.response?.data?.detail : undefined
    setSaveStatus(err instanceof AxiosError ? err.response?.status : undefined)
    setSaveError(typeof detail === 'string' ? detail : fallback)
  }

  async function closeEditor() {
    if (saveLoading) return
    setQueuedSave(false)
    if (draft) {
      setSaveError(null)
      setSaveStatus(undefined)
      setSaveLoading(true)
      setDeferring(true)
      try {
        const edits: JobDraftEdits = {
          jd_text: jdText, preview, dimensions: dims, score_source: scoreSource ?? null,
          anchor_drafts: Object.fromEntries(anchorDrafts), save_name: saveName, summary, interview_focus: interviewFocus,
          required_skills: requiredSkills, hard_gates: hardGateText, prescreen_text: screenText, skip_unrelated: skipUnrelated,
          needs_score_update: resolving || Boolean(resolutionError), pending_choice: pendingChoice, parse_proof: parseProof,
          new_dimension: showAddForm ? newDim : null,
        }
        jobs.stageDraft(await deferFeishuJobDraft(draft.id, draft.revision, edits), false)
      } catch (err) {
        presentSaveError(err, '暂存审查失败，当前编辑仍保留在窗口中。')
      } finally {
        setSaveLoading(false)
        setDeferring(false)
      }
      return
    }
    setEditingChoice(false)
    if (review) jobs.later()
    else setEditorOpen(false)
  }

  async function handleQuickPreview() {
    setQuickLoading(true)
    setError(null)
    try { setQuick(await (draft ? previewFeishuJobDraft(draft.id, jdText) : previewJD(jdText))) }
    catch { setError('快速提取失败。') }
    finally { setQuickLoading(false) }
  }

  const updatePts = (idx: number, raw: string) => {
    const val = parseInt(raw, 10)
    setDims(prev => prev.map((d, i) => i === idx ? { ...d, max_points: isNaN(val) ? 0 : Math.max(0, Math.min(100, val)) } : d))
  }

  const updateExampleRanges = (dimension: ScoringDimension) => {
    if (!dimension.max_points) return
    const draft = anchorDrafts.get(dimension.name)
    const lines = draft === undefined ? dimension.anchors ?? [] : nonEmptyLines(draft)
    const updated = resizeScoreExamples(lines, dimension.max_points)
    if (updated !== null && updated !== lines.join('\n')) {
      setAnchorDrafts(prev => new Map(prev).set(dimension.name, updated))
    }
  }

  const updateLabel = (idx: number, label: string) => {
    setDims(prev => prev.map((d, i) => i === idx ? { ...d, label } : d))
  }

  const updateDescription = (idx: number, description: string) => {
    setDims(prev => prev.map((d, i) => i === idx ? { ...d, description } : d))
  }

  const removeDim = (idx: number) => {
    const name = dims[idx].name
    setDims(prev => prev.filter((_, i) => i !== idx))
    setAnchorDrafts(prev => {
      const next = new Map(prev)
      next.delete(name)
      return next
    })
  }

  const handleAddDim = () => {
    setAddError(null)
    if (!newDim.label.trim()) { setAddError('请输入维度名称。'); return }
    if (!newDim.description.trim()) { setAddError('请输入维度说明。'); return }
    const pts = parseInt(newDim.max_points as string, 10)
    if (isNaN(pts) || pts <= 0) { setAddError('分值必须大于 0。'); return }
    const name = toSnakeCase(newDim.label) || `custom_${crypto.randomUUID().replace(/-/g, '_')}`
    if (dims.some(d => d.name === name || d.label.trim() === newDim.label.trim())) { setAddError('已有同名评分维度。'); return }
    setDims(prev => [...prev, { name, label: newDim.label.trim(), description: newDim.description.trim(), max_points: pts }])
    setNewDim(EMPTY_NEW_DIM)
    setShowAddForm(false)
  }

  function updateScore(conflicts: NonNullable<JDStructured['conflicts']>, text = jdText, proof = parseProof) {
    cancelUpdates()
    setQueuedSave(false)
    const request = new AbortController()
    scoreRequest.current = request
    setResolutionError('')
    setScoreUpdated(false)
    setResolving(true)
    // Coalesce quick corrections before sending the expensive analysis request.
    updateTimer.current = window.setTimeout(async () => {
      try {
        const res = await parseForEditor(text, conflicts, proof, request.signal)
        if (request.signal.aborted) return
        rememberQuestionPosition()
        setPreview(res.structured)
        if (!humanFields.current.skills) setRequiredSkills(res.structured.required_skills.join('\n'))
        if (!humanFields.current.summary) setSummary(res.summary)
        setDims(res.scoring_schema.dimensions)
        setScoreSource(res.scoring_schema.generation_source)
        setAnchorDrafts(new Map())
        setScoreUpdated(true)
      } catch (error) {
        if (request.signal.aborted) return
        const detail = error instanceof AxiosError ? error.response?.data?.detail : null
        setResolutionError(typeof detail === 'string' ? detail : '更新评分表失败，请重试。')
      } finally {
        if (!request.signal.aborted) setResolving(false)
      }
    }, 350)
  }

  function confirmRequirement(index: number, choice: string) {
    if (!preview || loading || saveLoading) return false
    activeQuestion.current = index
    rememberQuestionPosition()
    const conflicts = (preview.conflicts ?? []).map((item, i) => i === index ? { ...item, selected: choice } : item)
    setPreview({ ...preview, conflicts })
    setSaveSuccess(null)
    if (conflicts.every(item => item.selected)) {
      updateScore(conflicts)
      void screen.generate(jdText, conflicts, true)
    }
    return true
  }

  const structuredForUse = (structured: JDStructured) => ({
    ...structured,
    prescreen: { conditions, skip_unrelated: skipUnrelated },
    required_skills: [...new Set(nonEmptyLines(requiredSkills))],
  })

  function saveBlocker() {
    if (loading) return '正在解析岗位描述。'
    if (!preview || !jdText.trim()) return '请先解析岗位描述。'
    if (editingChoice) return '所选要求尚未确认，请先点击「确认要求」。'
    if (pending) return '还有待确认的岗位要求，请选定后点击「确认要求」。'
    if (resolutionError) return resolutionError
    if (!saveName.trim()) return '请填写岗位配置名称。'
    if (invalidScreen) return '请检查初筛条件，最多 10 条，每条最多 200 字。'
    if (hardGateError) return hardGateError
    if (anchorErrors.size) return '请展开评分表检查评分示例，每个维度最多 5 条，每条最多 200 字。'
    if (!totalOk) return '请检查评分表，每个维度都需要名称、依据和正分值，合计须为 100 分。'
    return ''
  }
  const blocked = saveBlocker()
  const handleProceed = async () => {
    if (!preview || invalidScreen || pending || editingChoice || resolving || resolutionError || hardGateError || anchorErrors.size) return
    let savedName = jdText.trim() === savedText.trim() ? editingSavedJob : undefined
    const schema = configuredSchema()
    if (review || preview.conflicts?.length || conditions.length || skipUnrelated || preview.prescreen?.conditions.length || preview.prescreen?.skip_unrelated) {
      const saved = await handleSaveJob()
      if (!saved) return
      savedName = saved.name
    }
    onParsed(jdText, structuredForUse(preview), schema, savedName, interviewFocus, hardGates, true)
    setEditorOpen(false)
    onProceed(schema)
  }

  const handleSaveJob = async () => {
    if (!preview || blocked || resolving || saveLoading) return
    setSaveLoading(true)
    setSaveError(null)
    setSaveStatus(undefined)
    setSaveSuccess(null)
    try {
      const profile = {
        name: saveName,
        jd_text: jdText,
        structured: structuredForUse(preview),
        scoring_schema: configuredSchema(),
        summary,
        interview_focus: interviewFocus,
        hard_gates: hardGates,
      }
      const job = draft ? await saveFeishuJobDraft(draft.id, draft.revision, profile, parseProof) :
        await saveJobProfile(profile, editingSavedJob && editingSavedJob === saveName.trim() ? editingSavedJob : undefined)
      setSaveSuccess(`已保存「${job.name}」，下次可直接加载。`)
      setEditingSavedJob(job.name)
      setSavedText(job.jd_text)
      if (review) {
        jobs.saved(review.id, job.name)
      } else {
        await refreshSavedJobs()
      }
      return job
    } catch (err: unknown) {
      presentSaveError(err, '保存岗位失败，请检查填写内容后重试。')
    } finally {
      setSaveLoading(false)
    }
  }

  useEffect(() => {
    if (!queuedSave || resolving) return
    setQueuedSave(false)
    if (!blocked) void handleSaveJob()
  }, [queuedSave, resolving, blocked])

  return (
    <>
    {!review && <div className="work-page space-y-4">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div><h1 className="work-title">岗位解析</h1><p className="work-muted mt-1">解析并保存岗位配置。选已保存的岗位可直接复用。</p></div>
        <div className="flex flex-wrap gap-2">
          <button type="button" className="work-button" onClick={() => setBatchOpen(true)} disabled={loading || loadingSavedJob}>批量解析 JD</button>
          <button type="button" className="work-button work-primary" onClick={startNewJob} disabled={loading || loadingSavedJob}>新建岗位</button>
        </div>
      </div>
      <div className="flex gap-2">
        <input type="search" className="work-input flex-1" aria-label="搜索岗位" placeholder="搜索岗位名称" value={search} onChange={e => setSearch(e.target.value)} />
        <button type="button" className="work-button" onClick={() => { void refreshSavedJobs() }}>刷新</button>
      </div>
      {savedJobsError && <p role="alert" className="work-alert work-alert-error">{savedJobsError}</p>}
      {loadingSavedJobs && <p role="status" className="work-muted flex items-center gap-1.5"><Loader2 aria-hidden="true" className="size-4 animate-spin text-brand-500" />正在读取已保存岗位…</p>}
      <div className="grid gap-4 sm:grid-cols-2">
        {savedJobs.filter(item => (item.name + item.role_title).toLowerCase().includes(search.trim().toLowerCase())).map(item =>
          <article className="work-card space-y-2" key={item.name}>
            <div className="flex items-start justify-between gap-2"><h2 className="work-heading">{item.name}</h2><span className="text-xs font-medium rounded-full bg-emerald-50 text-emerald-800 px-2 py-1 shrink-0">已保存解析</span></div>
            <p className="work-muted">{item.role_title}</p>
            <div className="flex gap-2 flex-wrap">
              <button className="work-button work-primary" disabled={loading || loadingSavedJob} onClick={() => void handleLoadSavedJob(item.name, 'use')}>使用岗位</button>
              <button className="work-button" disabled={loading || loadingSavedJob} onClick={() => void handleLoadSavedJob(item.name, 'view')}>查看</button>
              <button className="work-button" disabled={loading || loadingSavedJob} onClick={() => void handleLoadSavedJob(item.name)}>编辑</button>
              <button className="work-button text-red-700" disabled={loading || loadingSavedJob} onClick={() => void removeSavedJob(item.name)}>删除</button>
            </div>
          </article>)}
      </div>
      {!loadingSavedJobs && !savedJobs.some(item => (item.name + item.role_title).toLowerCase().includes(search.trim().toLowerCase())) &&
        <p className="work-muted">没有符合条件的岗位。</p>}
      {viewJob && <WorkbenchDialog title={viewJob.name} wide description="已保存的岗位配置" busy={loadingSavedJob} onClose={() => setViewJob(null)}
        footer={<><button className="work-button" onClick={() => void handleLoadSavedJob(viewJob.name)}>编辑岗位</button>
          <button className="work-button work-primary" onClick={() => { const job = viewJob; setViewJob(null); onParsed(job.jd_text, job.structured, job.scoring_schema, job.name, job.interview_focus, job.hard_gates); onProceed(job.scoring_schema) }}>使用岗位</button></>}>
        <div className="space-y-4">
          <section className="work-card"><h3 className="work-heading">岗位总结</h3><p className="work-muted mt-1">{viewJob.summary || viewJob.structured.role_title}</p></section>
          <section className="work-card"><h3 className="work-heading">自动初筛</h3>
            <p className="work-muted whitespace-pre-line">{viewJob.structured.prescreen?.conditions.join('\n') || '未设置必备初筛条件'}</p>
            {viewJob.structured.prescreen?.skip_unrelated && <p className="work-muted">同时跳过已披露经历方向明显不相关的简历</p>}</section>
          <JobRequirementsReview text={viewJob.jd_text} job={viewJob.structured} />
          <div>
            <section className="work-card">
              <h3 className="work-heading">已确认硬门槛</h3>
              {viewJob.hard_gates?.length
                ? <ul className="work-muted list-disc pl-5 mt-1">{viewJob.hard_gates.map(gate => <li key={gate}>{gate}</li>)}</ul>
                : <p className="work-muted mt-1">未设置</p>}
            </section>
          </div>
          <details className="work-card"><summary className="cursor-pointer font-semibold">建议评分表 · {viewJob.scoring_schema.dimensions.length} 个维度</summary><ul className="divide-y divide-slate-100 mt-2">
            {viewJob.scoring_schema.dimensions.map(d => (
              <li key={d.name} className="py-2 text-sm">
                <div className="flex justify-between gap-3"><span>{d.label}</span><strong>{d.max_points} 分</strong></div>
                {Boolean(d.anchors?.length) && (
                  <ul className="work-muted list-disc pl-5 mt-1">{d.anchors?.map((anchor, index) => <li key={index}>{anchor}</li>)}</ul>
                )}
              </li>
            ))}
          </ul></details>
          {viewJob.interview_focus && <section className="work-card"><h3 className="work-heading">岗位面试重点</h3><p className="work-muted whitespace-pre-wrap">{viewJob.interview_focus}</p></section>}

        </div>
      </WorkbenchDialog>}
      <JobBatchParser open={batchOpen} onClose={() => setBatchOpen(false)} />
    </div>}
      {editorOpen && (!review || visible) && <WorkbenchDialog title={review ? '岗位解析审查' : editingSavedJob ? '编辑岗位' : '新建岗位'}
        wide
        description="已有解析可直接调整；只在岗位原文变化后重新提取。"
        busy={loading || quickLoading || saveLoading} onClose={() => void closeEditor()}
        footer={<>
          <div role="status" className="mr-auto self-center text-sm text-slate-700">
            {saveError || blocked || (queuedSave ? '评分表更新后将自动保存。' : resolving ? '正在按已确认的要求更新评分表。' : screenBusy ? '初筛建议生成中，可保存当前已填写的条件。' : '')}
            {resolutionError && <button type="button" className="ml-2 underline" onClick={() => updateScore(preview?.conflicts ?? [])}>重试评分更新</button>}
            {draft && saveStatus === 401 && <a className="ml-2 underline" href={feishuDraftLogin(draft.id)} target="_blank" rel="noreferrer">重新登录飞书</a>}
            {draft && saveStatus === 409 && saveError?.includes('重新加载') &&
              <button type="button" className="ml-2 underline" onClick={() => window.location.reload()}>重新加载草稿</button>}
          </div>
          {queuedSave && <button type="button" className="work-button" onClick={() => setQueuedSave(false)}>取消自动保存</button>}
          <button className="work-button" onClick={() => void closeEditor()} disabled={loading || quickLoading || saveLoading}>
            {deferring ? '正在暂存…' : review ? '稍后审查' : '取消'}
          </button>
          <button className="work-button work-primary" disabled={Boolean(blocked) || saveLoading || queuedSave}
            onClick={() => resolving ? setQueuedSave(true) : void handleSaveJob()}>{saveLoading && !deferring ? '正在保存…' : queuedSave ? '等待评分表' : resolving ? '更新完成后保存' : review ? '确认并保存岗位' : '保存岗位'}</button></>}>
      <div onChangeCapture={() => setQueuedSave(false)}>
      <fieldset disabled={saveLoading} className="min-w-0">
      <form onSubmit={handleSubmit} className="work-card space-y-4">
        <textarea
          value={jdText}
          disabled={loading || loadingSavedJob || quickLoading}
          onChange={e => {
            cancelUpdates()
            screen.reset([], false)
            setResolving(false)
            setResolutionError('')
            setEditingChoice(false)
            setPendingChoice(null)
            setParseProof('')
            setJdText(e.target.value)
            setPreview(null)
            setQuick(null)
                  }}
          placeholder="在此粘贴完整的岗位描述…"
          aria-label="岗位描述"
          rows={11}
          className="w-full rounded-xl border border-gray-200 bg-white px-4 py-3 text-sm text-gray-800 placeholder-gray-400 shadow-sm focus:outline-none focus:ring-2 focus:ring-brand-500 resize-y font-mono"
        />

        {error && (
          <div className="rounded-lg bg-red-50 border border-red-200 px-4 py-3 text-sm text-red-700">
            {error}
          </div>
        )}

        {quick && <div className="rounded-xl bg-white border p-4 text-sm">
          <strong>快速预览 · {quick.role_title}</strong>
          <p>必备技能：{quick.required_skills.join('、') || '待核实'} · 最低年限：{quick.min_years_experience ?? '待核实'}</p>
          <p>职责：{quick.responsibilities.join('；') || '待核实'}</p>
        </div>}
        <div className="flex justify-end gap-3">
          <button type="button" disabled={loading || quickLoading || loadingSavedJob || !jdText.trim()}
            className="rounded-xl border bg-white px-4 py-2 text-sm disabled:opacity-50"
            onClick={() => void handleQuickPreview()}>{quickLoading ? '正在提取…' : '快速提取字段'}</button>
          <button
            type="submit"
            disabled={loading || quickLoading || loadingSavedJob || !jdText.trim()}
            className="flex items-center gap-2 px-6 py-3 rounded-xl bg-brand-600 text-white font-semibold text-sm hover:bg-brand-700 disabled:opacity-50 disabled:cursor-not-allowed transition-colors shadow-md"
          >
            {loading ? (
              <><Loader2 className="w-4 h-4 animate-spin" /> 正在解析岗位描述…</>
            ) : (
              <>{preview && !preview.citations?.length && !preview.conflicts?.length ? '补全原文对照' : '解析岗位描述'} <ChevronRight className="w-4 h-4" /></>
            )}
          </button>
        </div>
      </form>

      </fieldset>
      {preview && (
        <div className="mt-8 space-y-4">
          <h3 ref={resultHeading} tabIndex={-1} className="work-heading scroll-mt-4">{preview.role_title}</h3>
          <JobRequirementsReview text={jdText} job={{ ...preview, required_skills: nonEmptyLines(requiredSkills) }} busy={loading || saveLoading} onConfirm={confirmRequirement}
            choice={draft ? pendingChoice : undefined} onChoiceChange={draft ? setPendingChoice : undefined}
            onEditingChange={editing => { setEditingChoice(editing); if (editing) setQueuedSave(false) }} />
          <section className="work-card space-y-2">
            <div className="flex items-center justify-between gap-2"><h3 className="work-heading">自动初筛</h3>
              <button type="button" className="work-button" disabled={saveLoading || screenBusy}
                onClick={() => void screen.generate(jdText, preview.conflicts ?? [])}>{screenBusy ? '正在生成…' : '重新生成建议'}</button></div>
            <label className="block text-sm">初筛条件（每行一条）
              <textarea className="work-input mt-1 block w-full" rows={3} value={screenText} disabled={saveLoading}
                onChange={e => screen.edit(e.target.value)} placeholder="例如：能到客户现场交付" /></label>
            <p className="work-muted">明确冲突才跳过完整分析。缺少证据继续分析；不填条件且关闭下方选项时直接完整分析。</p>
            <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={skipUnrelated} disabled={saveLoading}
              onChange={e => setSkipUnrelated(e.target.checked)} />同时跳过已披露经历方向明显不相关的简历</label>
            {invalidScreen && <p role="alert">最多 10 条条件，每条最多 200 字。</p>}
            {screen.suggestions.map(rule => <div key={rule} className="flex items-center justify-between gap-2 text-sm">
              <span>{rule}</span><button className="work-button" type="button" disabled={saveLoading} onClick={() => screen.adopt(rule)}>添加此条</button>
            </div>)}
            {screenNote && <p role="status" className="work-muted">{screenNote}</p>}
          </section>
          {Boolean(preview.conflicts?.length) && <p className="work-muted">{pending ? '请确认各处歧义，系统将按最终要求重新生成建议评分表。' : resolving ? '本次选择已记录，正在更新评分表。可继续审查或稍后返回。' : scoreUpdated ? '评分表已按当前选择更新。' : '修改已确认要求后，将更新建议评分表。'}</p>}
          {resolutionError && <p role="alert" className="work-alert work-alert-error">{resolutionError} <button type="button" className="work-button" onClick={() => updateScore(preview.conflicts ?? [])}>重试更新评分表</button></p>}
          <details className="work-card"><summary className="cursor-pointer font-semibold">建议评分表 · {dims.length} 个维度 · {total} 分</summary>
          <fieldset disabled={resolving || saveLoading} className="mt-3 rounded-xl border border-blue-200 bg-blue-50 p-5">
            <div className="mb-2 flex flex-wrap items-start justify-between gap-3">
              <div>
                {!showingSavedScoring && <p role="status" className="text-sm font-semibold text-emerald-700">岗位解析完成</p>}
                <h4 className="font-bold">评分标准</h4>
                <p className="mt-1 text-sm font-medium text-blue-800">
                  {showingSavedScoring ? '已保存的岗位配置' : scoreSource ? scoreSourceLabel[scoreSource] : '按岗位描述生成的建议'}
                </p>
              </div>
              <p aria-live="polite" className={`rounded-lg px-4 py-2 text-sm font-medium ${
                totalOk ? 'bg-emerald-100 text-emerald-900' : 'bg-red-100 text-red-900'
              }`}>
                <span className="mr-2">总分</span><strong className="text-2xl tabular-nums">{total}</strong> / 100
              </p>
            </div>
            <p className="mb-4 text-sm text-slate-700">
              可调整维度名称、说明和分值，总分必须为 100 分。
            </p>

            <ul className="mb-4 flex flex-wrap gap-2">
              {dims.map(dim => <li key={dim.name} className="rounded-lg border border-blue-200 bg-white px-3 py-2 text-sm text-slate-800">
                {dim.label} <strong className="ml-1 text-base tabular-nums text-blue-900">{dim.max_points} 分</strong>
              </li>)}
            </ul>

            <div className="space-y-2">
              {dims.map((dim, idx) => (
                <div key={dim.name} className="rounded-lg bg-white border border-blue-100 px-4 py-3 space-y-2">
                  <div className="flex items-center gap-2">
                    <input
                      type="text"
                      aria-label={`维度 ${idx + 1} 名称`}
                      value={dim.label}
                      onChange={e => updateLabel(idx, e.target.value)}
                      className="work-input min-w-0 flex-1 text-base font-semibold text-slate-900"
                      placeholder="维度名称"
                    />
                    <div className="flex items-center gap-1 shrink-0">
                      <input
                        type="number"
                        aria-label={`维度 ${idx + 1} 分值`}
                        min={1}
                        max={100}
                        value={dim.max_points}
                        onChange={e => updatePts(idx, e.target.value)}
                        onBlur={() => updateExampleRanges(dim)}
                        className="work-input w-20 text-center text-xl font-bold tabular-nums text-blue-900"
                      />
                      <span className="text-sm text-slate-700">分</span>
                    </div>
                    <button
                      type="button"
                      onClick={() => removeDim(idx)}
                      className="shrink-0 rounded-lg p-2 text-slate-500 hover:bg-red-50 hover:text-red-700 focus-visible:ring-2 focus-visible:ring-red-500"
                      title="删除维度"
                    >
                      <Trash2 className="w-4 h-4" />
                    </button>
                  </div>
                  <label className="block text-sm font-medium text-slate-700">评分依据
                    <textarea className="work-input mt-1 block w-full resize-y text-base leading-relaxed" rows={4}
                      value={dim.description} onChange={e => updateDescription(idx, e.target.value)}
                      placeholder="填写这个维度的评分依据" />
                  </label>
                  <label className="block text-sm text-slate-700">评分示例（可选，每行一条，最多 5 条）
                    <textarea className="work-input mt-1 block w-full resize-y text-sm" rows={5}
                      value={anchorDrafts.get(dim.name) ?? dim.anchors?.join('\n') ?? ''}
                      aria-invalid={anchorErrors.has(dim.name)}
                      placeholder={'0 分：缺少直接证据\n按分值区间填写可核对的证据'}
                      onChange={event => {
                        const draft = event.target.value
                        setAnchorDrafts(prev => new Map(prev).set(dim.name, draft))
                      }} />
                  </label>
                  {anchorErrors.has(dim.name) && <p role="alert" className="text-xs text-red-700">每个维度最多填写 5 条评分示例，每条最多 200 字。</p>}
                </div>
              ))}
            </div>

            {!showAddForm ? (
              <button
                type="button"
                onClick={() => { setShowAddForm(true); setAddError(null) }}
                className="mt-3 flex items-center gap-1.5 text-xs text-blue-600 hover:text-blue-800 font-medium"
              >
                <Plus className="w-3.5 h-3.5" /> 添加维度
              </button>
            ) : (
              <div className="mt-3 rounded-lg bg-white border border-blue-200 px-4 py-3 space-y-2">
                <p className="text-xs font-semibold text-gray-600">新增评分维度</p>
                <input
                  type="text"
                  value={newDim.label}
                  onChange={e => setNewDim(d => ({ ...d, label: e.target.value }))}
                  placeholder="维度名称（例如沟通能力）"
                  className="w-full text-sm border border-gray-200 rounded-lg px-3 py-1.5 focus:outline-none focus:ring-1 focus:ring-brand-500"
                />
                <input
                  type="text"
                  value={newDim.description}
                  onChange={e => setNewDim(d => ({ ...d, description: e.target.value }))}
                  placeholder="用一句话描述评分标准"
                  className="w-full text-sm border border-gray-200 rounded-lg px-3 py-1.5 focus:outline-none focus:ring-1 focus:ring-brand-500"
                />
                <div className="flex items-center gap-2">
                  <input
                    type="number"
                    min={1}
                    max={100}
                    value={newDim.max_points}
                    onChange={e => setNewDim(d => ({ ...d, max_points: e.target.value }))}
                    placeholder="分值"
                    className="w-24 text-sm border border-gray-200 rounded-lg px-3 py-1.5 focus:outline-none focus:ring-1 focus:ring-brand-500"
                  />
                  <span className="text-xs text-gray-400">分</span>
                </div>
                {addError && <p className="text-xs text-red-600">{addError}</p>}
                <div className="flex gap-2 pt-1">
                  <button
                    type="button"
                    onClick={handleAddDim}
                    className="px-3 py-1.5 rounded-lg bg-brand-600 text-white text-xs font-semibold hover:bg-brand-700 transition-colors"
                  >
                    添加
                  </button>
                  <button
                    type="button"
                    onClick={() => { setShowAddForm(false); setNewDim(EMPTY_NEW_DIM); setAddError(null) }}
                    className="px-3 py-1.5 rounded-lg border border-gray-200 text-xs text-gray-600 hover:bg-gray-50 transition-colors"
                  >
                    取消
                  </button>
                </div>
              </div>
            )}

            {!totalOk && (
              <p role="alert" className="mt-3 text-sm font-medium text-red-700">
                {total !== 100 ? `各维度分值之和必须为 100 分，当前为 ${total} 分。` : '请补齐每个维度的名称、评分依据和正数分值。'}
              </p>
            )}
          </fieldset>

          </details>
          <details className="work-card"><summary className="cursor-pointer font-semibold">其他岗位配置</summary>
          <div className="mt-3 space-y-3">
            <h3 className="mb-3 text-lg font-semibold text-green-900">岗位要求</h3>
            <label className="block text-sm mb-3">岗位总结
              <textarea value={summary} maxLength={2500} onChange={e => { humanFields.current.summary = true; setSummary(e.target.value) }}
                className="block mt-1 w-full rounded-lg border p-2 bg-white" rows={3} />
            </label>
            <label className="block text-sm mb-3">岗位必备技能
              <textarea value={requiredSkills} onChange={e => { humanFields.current.skills = true; setRequiredSkills(e.target.value) }}
                className="work-input block mt-1 w-full" rows={2} placeholder="每行一项，在候选人报告里逐项核验" />
            </label>
            <label className="block text-sm font-medium">岗位面试重点（可选）
              <textarea className="work-input mt-1 block w-full resize-y text-base leading-relaxed" maxLength={500} rows={5}
                value={interviewFocus} onChange={e => setInterviewFocus(e.target.value)}
                placeholder="例如：核实本人负责的上线和回滚步骤" />
            </label>
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 text-sm">
              <div>
                <span className="font-medium text-gray-700">岗位：</span>{' '}
                <span className="text-gray-900">{preview.role_title}</span>
              </div>
              {preview.seniority_level && (
                <div>
                  <span className="font-medium text-gray-700">级别：</span>{' '}
                  <span className="text-gray-900">{seniorityLabels[preview.seniority_level] ?? preview.seniority_level}</span>
                </div>
              )}
              {preview.min_years_experience !== undefined && preview.min_years_experience !== null && (
                <div>
                  <span className="font-medium text-gray-700">最低工作年限：</span>{' '}
                  <span className="text-gray-900">{preview.min_years_experience} 年</span>
                </div>
              )}
            </div>
            {preview.required_skills?.length > 0 && (
              <div className="mt-3">
                <p className="text-xs font-semibold text-gray-500 uppercase tracking-wider mb-2">必备技能</p>
                <div className="flex flex-wrap gap-1.5">
                  {preview.required_skills.map(s => (
                    <span key={s} className="px-2 py-0.5 rounded-full bg-brand-100 text-brand-700 text-xs font-medium">{s}</span>
                  ))}
                </div>
              </div>
            )}
          </div>

          <section className="work-card space-y-2">
            <label className="block text-sm font-medium" htmlFor="job-hard-gates">岗位硬门槛（可选）</label>
            <p className="work-muted" id="job-hard-gates-help">只填写已确认必须满足的条件，每行一项。例如：持有效低压电工作业证。保存岗位或确认配置时会采用这些条件；留空表示不设门槛。</p>
            <textarea id="job-hard-gates" className="work-input block w-full" rows={3}
              aria-describedby={hardGateError ? 'job-hard-gates-help job-hard-gates-error' : 'job-hard-gates-help'}
              aria-invalid={Boolean(hardGateError)}
              value={hardGateText} onChange={event => setHardGateText(event.target.value)} />
            {hardGateError && <p id="job-hard-gates-error" role="alert" className="text-xs text-red-700">{hardGateError}</p>}
          </section>

          </details>
          <div className="rounded-xl border border-emerald-200 bg-emerald-50 p-5">
            <div className="flex items-start justify-between gap-4">
              <div>
                <h3 className="font-semibold text-emerald-900">保存岗位配置</h3>
                <p className="text-xs text-emerald-700 mt-1">
                  保存岗位描述和评分标准，方便下次直接使用。
                </p>
              </div>
              {saveSuccess && <span className="text-xs font-medium text-emerald-700">{saveSuccess}</span>}
            </div>
            <div className="mt-4 flex flex-col gap-3 sm:flex-row sm:items-center">
              <input
                type="text"
                value={saveName}
                aria-label="岗位配置名称"
                disabled={Boolean(editingSavedJob) || saveLoading}
                onChange={e => setSaveName(e.target.value)}
                placeholder="输入岗位配置名称"
                className="w-full rounded-xl border border-emerald-200 bg-white px-4 py-3 text-sm text-gray-800 shadow-sm focus:outline-none focus:ring-2 focus:ring-brand-500"
              />
            </div>
            {saveError && (
              <p className="mt-2 text-xs text-red-600">{saveError}</p>
            )}
          </div>

          {!draft && <div className="flex justify-end">
            <button
              type="button"
              onClick={handleProceed}
              disabled={invalidScreen || pending || editingChoice || resolving || Boolean(resolutionError) || !totalOk || dims.length === 0 || Boolean(hardGateError) || saveLoading || anchorErrors.size > 0}
              className="flex items-center gap-2 px-6 py-3 rounded-xl bg-brand-600 text-white font-semibold text-sm hover:bg-brand-700 disabled:opacity-50 disabled:cursor-not-allowed transition-colors shadow-md"
            >
              {preview.conflicts?.length ? '保存并上传简历' : '确认配置，上传简历'} <ChevronRight className="w-4 h-4" />
            </button>
          </div>}
        </div>
      )}
      </div>
      </WorkbenchDialog>}
    </>
  )
}
