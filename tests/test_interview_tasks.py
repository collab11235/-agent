import asyncio
import os
from uuid import uuid4

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from core.config import get_settings
from models.schemas import CandidateResult, SessionInfo
from server.storage import history


def test_interview_task_validates_the_selected_step():
    from server.routes.interview_tasks import Submission
    from pydantic import ValidationError
    with pytest.raises(ValidationError):
        Submission(kind='import', request_id=uuid4(), text=' ')
    with pytest.raises(ValidationError):
        Submission(kind='review', request_id=uuid4(), exchanges=[])


@pytest.fixture
def task_context(monkeypatch):
    dsn = os.environ.get('HOPEWISE_TEST_DATABASE_URL')
    if not dsn:
        pytest.skip('requires isolated PostgreSQL')
    monkeypatch.setattr(get_settings(), 'DATABASE_URL', dsn)
    from server import interview_tasks as queue
    from server.routes.interview_tasks import router
    bid, cid = uuid4(), uuid4()
    candidate = CandidateResult(candidate_id=str(cid), file_name='虚构后台测试.docx', name='虚构测试', stage='done', score=75,
        analysis={'fit_score': 75, 'explanation': [], 'report': {'summary': '虚构报告'},
                  'rubric': [{'name': 'delivery', 'label': '交付', 'description': '交付能力', 'max_points': 100}],
                  'dimensions': [{'name': 'delivery', 'score': 75, 'reason': ''}]})
    other = CandidateResult(candidate_id=str(uuid4()), file_name='保留的另一条.docx', stage='error', error='虚构测试')
    history.save_batch(SessionInfo(session_id=str(bid), jd_hash='test', total_files=2), [candidate, other], {}, 0)
    app = FastAPI(); app.include_router(router)
    from server.routes.history import router as history_router
    app.include_router(history_router)
    try:
        with TestClient(app) as client:
            yield queue, client, bid, cid
    finally:
        history.delete_batch(bid)


def test_import_returns_immediately_is_deduplicated_and_does_not_start_review(task_context, monkeypatch):
    queue, client, bid, cid = task_context
    from server.routes import history as routes
    calls = []

    async def recognize(*args):
        calls.append('import')
        return {'exchanges': [{'question': '谁负责？', 'answer': '我负责。', 'kind': 'interviewer'}], 'unresolved': []}

    monkeypatch.setattr(routes, 'preview_interview_import', recognize)
    path = f'/api/interview-tasks/{bid}/{cid}'
    body = {'kind': 'import', 'request_id': str(uuid4()), 'text': '面试官：谁负责？\n候选人：我负责。'}
    first = client.post(path, json=body); assert first.status_code == 202, first.text
    task = first.json(); assert task['status'] == 'queued' and not calls
    assert client.post(path, json=body).json()['id'] == task['id']
    conflicting = dict(body, text='其他内容', request_id=str(uuid4()))
    assert client.post(path, json=conflicting).status_code == 409
    claimed = queue.claim()
    assert str(claimed['id']) == task['id']
    asyncio.run(queue.run_task(claimed))
    done = next(x for x in client.get('/api/interview-tasks').json()['tasks'] if x['id'] == task['id'])
    assert done['status'] == 'done' and len(done['result']['exchanges']) == 1
    assert calls == ['import']
    assert not history.get_batch(bid).get('interview_reviews')
    assert client.post(path, json=body).json()['id'] == task['id']


def test_failed_tasks_keep_inputs_and_can_retry_without_changing_published_scores(task_context, monkeypatch):
    queue, client, bid, cid = task_context
    from server.routes import history as routes

    async def fail(*args, **kwargs):
        raise HTTPException(409, '面试复评已有更新，请重新打开候选人。')

    monkeypatch.setattr(routes, '_generate_interview', fail)
    response = client.post(f'/api/interview-tasks/{bid}/{cid}', json={
        'kind': 'review', 'request_id': str(uuid4()), 'exchanges': [{'question': '谁负责？', 'answer': '我负责。'}]})
    assert response.status_code == 202
    task = response.json()
    asyncio.run(queue.run_task(queue.claim()))
    failed = next(x for x in queue.list_tasks() if str(x['id']) == task['id'])
    assert failed['status'] == 'failed' and '已有更新' in failed['error']
    assert history.get_batch(bid)['candidates'][0]['score'] == 75
    assert client.post(f'/api/interview-tasks/{task["id"]}/retry').status_code == 409
    # Stale revisions require reopening; transient errors are safely retryable.
    queue.finish(task['id'], 'failed', error='模型暂时不可用。', retryable=True)
    assert client.post(f'/api/interview-tasks/{task["id"]}/retry').status_code == 202
    assert queue.claim()['payload']['exchanges'][0]['answer'] == '我负责。'


def test_restart_marks_inflight_task_and_deletion_removes_task_payload(task_context):
    queue, client, bid, cid = task_context
    response = client.post(f'/api/interview-tasks/{bid}/{cid}', json={
        'kind': 'import', 'request_id': str(uuid4()), 'text': '测试原文'})
    assert response.status_code == 202
    queue.claim(); queue.reconcile()
    task = next(x for x in queue.list_tasks() if str(x['id']) == response.json()['id'])
    assert task['status'] == 'interrupted'
    assert client.post(f'/api/interview-tasks/{task["id"]}/retry').status_code == 202
    assert history.delete_candidate(bid, cid)
    assert all(str(x['id']) != str(task['id']) for x in queue.list_tasks())


def test_publication_updates_task_and_history_together(task_context, monkeypatch):
    queue, client, bid, cid = task_context
    from server.routes import history as routes

    async def generate(key, candidate_id, request, *, apply):
        assert not apply
        draft = {'exchanges': [row.model_dump() for row in request.exchanges], 'original_score': 75,
                 'input_key': 'background-publication', 'follow_ups': [], 'dimensions': [{
                     'name': 'delivery', 'label': '交付', 'max_points': 100, 'original_score': 75,
                     'suggestion': {'name': 'delivery', 'score': 85, 'reason': '补充证据',
                                    'exchange_index': 1, 'quote': '我负责。'}}]}
        return history.save_interview_review(key, candidate_id, request.revision,
                                            {'draft': draft, 'confirmed': None, 'recent_drafts': [draft]})

    monkeypatch.setattr(routes, '_generate_interview', generate)
    submitted = client.post(f'/api/interview-tasks/{bid}/{cid}', json={
        'kind': 'review', 'request_id': str(uuid4()), 'exchanges': [{'question': '谁负责？', 'answer': '我负责。'}]})
    assert submitted.status_code == 202
    asyncio.run(queue.run_task(queue.claim()))
    assert history.get_batch(bid)['candidates'][0]['score'] == 75
    published = client.post(f'/api/history/{bid}/candidates/{cid}/interview/publish', json={'revision': 1})
    assert published.status_code == 200, published.text
    task = next(row for row in queue.list_tasks() if str(row['id']) == submitted.json()['id'])
    assert task['status'] == 'published'
    assert task['result']['confirmed']['score'] == 85
