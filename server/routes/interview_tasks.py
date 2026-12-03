from typing import Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, model_validator
from starlette.concurrency import run_in_threadpool

from models.interview import InterviewExchange, InterviewGeneration, InterviewImport
from server import interview_tasks as queue
from server.routes.history import _interview_context, _saved_report, read_batch

router = APIRouter(prefix='/api/interview-tasks', tags=['interview-tasks'])


class Submission(BaseModel):
    kind: Literal['import', 'review']
    request_id: UUID
    text: str = ''
    use_model: bool = True
    revision: int = Field(default=0, ge=0)
    exchanges: list[InterviewExchange] = Field(default_factory=list)

    @model_validator(mode='after')
    def validate_step(self):
        if self.kind == 'import':
            if not self.text.strip():
                raise ValueError('请填写面试对话。')
            InterviewImport(text=self.text, use_model=self.use_model)
        else:
            InterviewGeneration(revision=self.revision, exchanges=self.exchanges)
        return self


def public(row):
    return {**{key: value for key, value in row.items() if key not in {'payload', 'fingerprint', 'request_id'}},
            'input': row['payload']}


@router.get('')
def list_tasks():
    return {'tasks': [public(row) for row in queue.list_tasks()]}


@router.post('/{task_id}/retry', status_code=202)
def retry_task(task_id: UUID):
    try:
        return public(queue.retry_task(task_id))
    except queue.TaskConflict as exc:
        raise HTTPException(409, str(exc)) from None


@router.post('/{bid}/{cid}', status_code=202)
async def submit_task(bid: UUID, cid: UUID, request: Submission):
    payload = request.model_dump(mode='json', exclude={'request_id'})
    try:
        prior = await run_in_threadpool(queue.existing_request, request.request_id, payload)
        if prior:
            if prior['batch_id'] != bid or prior['candidate_id'] != cid:
                raise queue.TaskConflict('提交编号已用于其他候选人。')
            return public(prior)
        if request.kind == 'review':
            await run_in_threadpool(_interview_context, bid, cid, request.revision)
        batch = await run_in_threadpool(read_batch, bid)
        candidate = _saved_report(next((row for row in batch['candidates'] if row['candidate_id'] == str(cid)), None))
        row = await run_in_threadpool(queue.enqueue, request.request_id, bid, cid,
                                     candidate.name or candidate.file_name, payload)
        return public(row)
    except queue.TaskConflict as exc:
        raise HTTPException(409, str(exc)) from None


