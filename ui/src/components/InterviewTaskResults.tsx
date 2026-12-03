import { CandidateReviewDialog } from './CandidateReviewDialog'
import { InterviewTaskNotice, useInterviewTasks } from './InterviewTasks'

export function InterviewTaskResults() {
  const { selected, close } = useInterviewTasks()
  return <>
    <InterviewTaskNotice />
    {selected && <CandidateReviewDialog key={`${selected.batch_id}/${selected.candidate_id}`}
      batchId={selected.batch_id} candidateId={selected.candidate_id} name={selected.candidate_name}
      initialView="interview" onClose={close} />}
  </>
}
