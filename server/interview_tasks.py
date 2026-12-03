"""Persistent, separately submitted transcript-import and interview-review tasks."""
import asyncio
from contextlib import contextmanager
from contextvars import ContextVar
import hashlib
import json
from uuid import uuid4

from fastapi import HTTPException, Response
import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from core.config import get_settings
from core.logging_config import get_logger
from models.interview import InterviewGeneration, InterviewImport
from server.storage import history

logger = get_logger(__name__)
current_task = ContextVar('interview_task', default=None)
WORKER_LOCK = 618510245


class TaskConflict(ValueError):
    pass


@contextmanager
def connection():
    with psycopg.connect(get_settings().DATABASE_URL, connect_timeout=4) as conn:
        history._initialize(conn)
        if not conn.execute("SELECT to_regclass('hopewise_interview_tasks')").fetchone()[0]:
            conn.execute('SELECT pg_advisory_xact_lock(618510246)')
            conn.execute('''CREATE TABLE IF NOT EXISTS hopewise_interview_tasks (
                id uuid PRIMARY KEY, request_id uuid UNIQUE NOT NULL, fingerprint text NOT NULL,
                batch_id uuid NOT NULL REFERENCES hopewise_analysis_history(id) ON DELETE CASCADE,
                candidate_id uuid NOT NULL, candidate_name text NOT NULL, kind text NOT NULL,
                status text NOT NULL DEFAULT 'queued', created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
                payload jsonb NOT NULL, result jsonb, error text NOT NULL DEFAULT '',
                phase text NOT NULL DEFAULT '等待处理', completed integer NOT NULL DEFAULT 0,
                total integer NOT NULL DEFAULT 0, retryable boolean NOT NULL DEFAULT true
            )''')
            conn.execute('''CREATE UNIQUE INDEX IF NOT EXISTS hopewise_interview_one_active
                ON hopewise_interview_tasks(batch_id,candidate_id) WHERE status IN ('queued','running')''')
        conn.row_factory = dict_row
        yield conn


def fingerprint(payload):
    return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def existing_request(request_id, payload):
    with connection() as conn:
        row = conn.execute('SELECT * FROM hopewise_interview_tasks WHERE request_id=%s', (request_id,)).fetchone()
        if row and row['fingerprint'] != fingerprint(payload):
            raise TaskConflict('该提交编号已用于其他内容，请重新提交。')
        return row


def enqueue(request_id, bid, cid, name, payload):
    digest = fingerprint(payload)
    with connection() as conn:
        conn.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,0))', (f'interview-request:{request_id}',))
        # Serialize submissions for one candidate, including concurrent double clicks.
        conn.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,0))', (f'interview:{bid}:{cid}',))
        prior = conn.execute('SELECT * FROM hopewise_interview_tasks WHERE request_id=%s', (request_id,)).fetchone()
        if prior:
            if prior['fingerprint'] != digest or prior['batch_id'] != bid or prior['candidate_id'] != cid:
                raise TaskConflict('该提交编号已用于其他内容，请重新提交。')
            return prior
        active = conn.execute("""SELECT * FROM hopewise_interview_tasks
            WHERE batch_id=%s AND candidate_id=%s AND status IN ('queued','running')""", (bid, cid)).fetchone()
        if active:
            if active['fingerprint'] == digest:
                return active
            raise TaskConflict('该候选人已有后台任务，请等待完成后再提交。')
        total = sum(row.get('kind', 'interviewer') == 'interviewer' and bool(row.get('answer'))
                    for row in payload.get('exchanges', []))
        return conn.execute('''INSERT INTO hopewise_interview_tasks
            (id,request_id,fingerprint,batch_id,candidate_id,candidate_name,kind,payload,total)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *''',
            (uuid4(), request_id, digest, bid, cid, name, payload['kind'], Jsonb(payload), total)).fetchone()


def list_tasks():
    with connection() as conn:
        return conn.execute('SELECT * FROM hopewise_interview_tasks ORDER BY created_at DESC LIMIT 60').fetchall()


def claim():
    with connection() as conn:
        return conn.execute('''UPDATE hopewise_interview_tasks SET status='running',phase='开始处理',error=''
            WHERE id=(SELECT id FROM hopewise_interview_tasks WHERE status='queued'
                ORDER BY created_at,id LIMIT 1 FOR UPDATE SKIP LOCKED) RETURNING *''').fetchone()


def finish(task_id, status, *, result=None, error='', retryable=True):
    with connection() as conn:
        if status == 'done' and result and (result.get('draft') or {}).get('input_key'):
            row = conn.execute('SELECT batch_id,candidate_id FROM hopewise_interview_tasks WHERE id=%s', (task_id,)).fetchone()
            if row:
                saved = conn.execute("SELECT details->'interview_reviews'->%s AS record FROM hopewise_analysis_history WHERE id=%s",
                                     (str(row['candidate_id']), row['batch_id'])).fetchone()
                record = saved['record'] if saved else None
                if record and not record.get('draft') and (record.get('confirmed') or {}).get('input_key') == result['draft'].get('input_key'):
                    status, result = 'published', {key: value for key, value in record.items() if key != 'recent_drafts'}
        conn.execute('''UPDATE hopewise_interview_tasks SET status=%s,result=%s,error=%s,retryable=%s,
            phase=%s,completed=CASE WHEN %s IN ('done','published') THEN total ELSE completed END WHERE id=%s''',
            (status, Jsonb(result) if result is not None else None, error, retryable,
             '已确认并同步报告' if status == 'published' else '处理完成' if status == 'done' else '处理未完成', status, task_id))


def retry_task(task_id):
    with connection() as conn:
        row = conn.execute('SELECT * FROM hopewise_interview_tasks WHERE id=%s FOR UPDATE', (task_id,)).fetchone()
        if not row or row['status'] not in {'failed', 'interrupted'} or not row['retryable']:
            raise TaskConflict('此任务不能直接重试，请打开候选人核对最新内容后重新提交。')
        conn.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,0))',
                     (f"interview:{row['batch_id']}:{row['candidate_id']}",))
        if conn.execute("SELECT 1 FROM hopewise_interview_tasks WHERE batch_id=%s AND candidate_id=%s AND status IN ('queued','running')",
                        (row['batch_id'], row['candidate_id'])).fetchone():
            raise TaskConflict('该候选人已有后台任务。')
        return conn.execute("""UPDATE hopewise_interview_tasks SET status='queued',phase='等待重试',
            completed=0,error='',result=NULL WHERE id=%s RETURNING *""", (task_id,)).fetchone()


def reconcile():
    with connection() as conn:
        conn.execute("""UPDATE hopewise_interview_tasks SET status='interrupted',
            error='服务重启导致任务中断，输入已保留，可重试。' WHERE status='running'""")


async def report_progress(phase, completed, total):
    task_id = current_task.get()
    if task_id is None:
        return
    def write():
        with connection() as conn:
            conn.execute('UPDATE hopewise_interview_tasks SET phase=%s,completed=%s,total=%s WHERE id=%s',
                         (phase, completed, total, task_id))
    await asyncio.to_thread(write)


async def run_task(row):
    from server.routes import history as routes
    token = current_task.set(row['id'])
    try:
        if row['kind'] == 'import':
            result = await routes.preview_interview_import(row['batch_id'], row['candidate_id'],
                InterviewImport.model_validate(row['payload']), Response())
        else:
            await report_progress('正在生成复评草稿', 0, row['total'])
            result = await routes._generate_interview(row['batch_id'], row['candidate_id'],
                InterviewGeneration.model_validate(row['payload']), apply=False)
        values = result.model_dump(mode='json') if hasattr(result, 'model_dump') else result
        await asyncio.to_thread(finish, row['id'], 'done', result=values)
    except HTTPException as exc:
        await asyncio.to_thread(finish, row['id'], 'failed', error=str(exc.detail),
                                retryable=exc.status_code not in {404, 409, 422})
    except Exception as exc:
        logger.warning('interview_background_failed', task_id=str(row['id']), error_type=type(exc).__name__)
        await asyncio.to_thread(finish, row['id'], 'failed', error='后台处理失败，输入和已发布结果已保留，请重试。')
    finally:
        current_task.reset(token)


async def run_worker():
    while True:
        owner = None
        try:
            owner = await asyncio.to_thread(psycopg.connect, get_settings().DATABASE_URL, autocommit=True, connect_timeout=4)
            locked = await asyncio.to_thread(lambda: owner.execute('SELECT pg_try_advisory_lock(%s)', (WORKER_LOCK,)).fetchone()[0])
            if locked:
                await asyncio.to_thread(reconcile)
                while True:
                    await asyncio.to_thread(owner.execute, 'SELECT 1')
                    row = await asyncio.to_thread(claim)
                    if row:
                        await run_task(row)
                    else:
                        await asyncio.sleep(.5)
        except (psycopg.Error, OSError) as exc:
            logger.warning('interview_worker_unavailable', error_type=type(exc).__name__)
        finally:
            if owner:
                await asyncio.to_thread(owner.close)
        await asyncio.sleep(3)
