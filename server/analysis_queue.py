"""Persistent batch queue for the local workbench."""
from __future__ import annotations

import asyncio
import shutil
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from agents.orchestrator import close_session, create_session, get_results, get_session, run_pipeline
from core.config import get_settings
from core.logging_config import get_logger
from core.model_settings import get_model_config, use_model_config
from server.storage.history import get_batch

logger = get_logger(__name__)
settings = get_settings()
WORKER_LOCK = 618510239


class SubmissionConflict(ValueError):
    """A stable submission key was already used for different inputs."""


class RetryInProgress(ValueError):
    """A retry for this candidate has already been queued."""


@dataclass(frozen=True)
class SubmissionReceipt:
    task_id: str
    total_files: int
    skipped: list[str]


@contextmanager
def connect():
    with psycopg.connect(settings.DATABASE_URL, connect_timeout=4, row_factory=dict_row) as conn:
        if not conn.execute("SELECT to_regclass('hopewise_analysis_queue') AS name").fetchone()["name"]:
            conn.execute("SELECT pg_advisory_xact_lock(618510238)")
            conn.execute("""CREATE TABLE IF NOT EXISTS hopewise_analysis_queue (
                id uuid PRIMARY KEY, created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
                status text NOT NULL DEFAULT 'queued', payload jsonb NOT NULL,
                completed integer NOT NULL DEFAULT 0, failed integer NOT NULL DEFAULT 0,
                skipped integer NOT NULL DEFAULT 0, detail text NOT NULL DEFAULT ''
            )""")
            conn.commit()
        yield conn


def _ensure_submission_table(conn):
    if not conn.execute("SELECT to_regclass('hopewise_feishu_analysis_submission') AS name").fetchone()["name"]:
        conn.execute("SELECT pg_advisory_xact_lock(618510237)")
        conn.execute("""CREATE TABLE IF NOT EXISTS hopewise_feishu_analysis_submission (
            submission_key text PRIMARY KEY, fingerprint text NOT NULL,
            task_id uuid NOT NULL REFERENCES hopewise_analysis_queue(id) ON DELETE CASCADE
        )""")


def _submission_receipt(conn, submission_key: str, fingerprint: str) -> SubmissionReceipt | None:
    row = conn.execute("""SELECT q.id, s.fingerprint,
        jsonb_array_length(q.payload->'files') AS total_files, q.payload->'upload_skipped' AS skipped
        FROM hopewise_feishu_analysis_submission AS s
        JOIN hopewise_analysis_queue AS q ON q.id=s.task_id WHERE s.submission_key=%s""",
        (submission_key,)).fetchone()
    if row is None:
        return None
    if row["fingerprint"] != fingerprint:
        raise SubmissionConflict
    return SubmissionReceipt(str(row["id"]), row["total_files"], row["skipped"])


def _lock_submission(conn, submission_key: str):
    conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"feishu-submit:{submission_key}",))


def lookup_submission(submission_key: str, fingerprint: str) -> SubmissionReceipt | None:
    with connect() as conn:
        _ensure_submission_table(conn)
        _lock_submission(conn, submission_key)
        return _submission_receipt(conn, submission_key, fingerprint)


def enqueue_submission(task_id: str, payload: dict, submission_key: str, fingerprint: str) -> SubmissionReceipt:
    with connect() as conn:
        _ensure_submission_table(conn)
        _lock_submission(conn, submission_key)
        receipt = _submission_receipt(conn, submission_key, fingerprint)
        if receipt is not None:
            return receipt
        if _retry_in_progress(conn, payload.get("retry_source")):
            raise RetryInProgress
        _insert_task(conn, task_id, payload)
        conn.execute("""INSERT INTO hopewise_feishu_analysis_submission(submission_key, fingerprint, task_id)
            VALUES (%s, %s, %s)""", (submission_key, fingerprint, task_id))
        return SubmissionReceipt(task_id, len(payload["files"]), payload["upload_skipped"])


def _insert_task(conn, task_id: str, payload: dict):
    conn.execute("INSERT INTO hopewise_analysis_queue(id, payload) VALUES (%s, %s)", (task_id, Jsonb(payload)))


def _retry_in_progress(conn, source: str | None) -> bool:
    if not source:
        return False
    conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (source,))
    return conn.execute("""SELECT 1 FROM hopewise_analysis_queue
        WHERE payload->>'retry_source'=%s AND status IN ('queued', 'running') LIMIT 1""", (source,)).fetchone() is not None


def enqueue(task_id: str, payload: dict) -> bool:
    with connect() as conn:
        if _retry_in_progress(conn, payload.get("retry_source")):
            return False
        _insert_task(conn, task_id, payload)
        return True


def set_status(task_id, status, detail="", completed=0, failed=0, skipped=0):
    with connect() as conn:
        conn.execute("""UPDATE hopewise_analysis_queue
                        SET status=%s, detail=%s, completed=%s, failed=%s, skipped=%s WHERE id=%s""",
                     (status, detail, completed, failed, skipped, task_id))


def get_task(task_id: UUID):
    with connect() as conn:
        return conn.execute("""SELECT id, status, completed, failed, skipped, detail,
            jsonb_array_length(payload->'files') AS total, payload->'upload_skipped' AS upload_skipped
            FROM hopewise_analysis_queue WHERE id=%s""", (task_id,)).fetchone()


def list_tasks():
    with connect() as conn:
        rows = conn.execute("""
            SELECT id, status, created_at, completed, failed, skipped, detail,
                   payload->>'job_name' AS job_name, jsonb_array_length(payload->'files') AS total,
                   payload->'upload_skipped' AS upload_skipped,
                   CASE WHEN status='queued' THEN row_number() OVER (
                       PARTITION BY status ORDER BY created_at, id
                   ) END AS position
            FROM hopewise_analysis_queue
            WHERE status IN ('queued', 'running') OR id IN (
                SELECT id FROM hopewise_analysis_queue WHERE status NOT IN ('queued', 'running')
                ORDER BY created_at DESC LIMIT 30
            )
            ORDER BY created_at DESC, id DESC
        """).fetchall()
        done_ids = [row["id"] for row in rows if row["status"] == "done"]
        saved_counts = {}
        if done_ids and conn.execute("SELECT to_regclass('hopewise_analysis_history') AS name").fetchone()["name"]:
            saved_counts = {row["id"]: row for row in conn.execute("""
                SELECT h.id, h.created_at AS archived_at,
                    count(*) FILTER (WHERE candidate->>'stage' IN ('done','review','filtered')) AS completed,
                    count(*) FILTER (WHERE candidate->>'stage' = 'error') AS failed,
                    count(*) FILTER (WHERE candidate->>'stage' = 'skipped') AS skipped
                FROM hopewise_analysis_history h
                LEFT JOIN LATERAL jsonb_array_elements(h.details->'candidates') AS candidate ON true
                WHERE h.id=ANY(%s) GROUP BY h.id
            """, (done_ids,)).fetchall()}
    for row in rows:
        if row["status"] == "running" and (session := get_session(str(row["id"]))):
            row.update(completed=session.completed + session.filtered, failed=session.failed,
                       skipped=sum(item.stage == "skipped" for item in get_results(str(row["id"]))))
        elif row["id"] in saved_counts:
            row.update(saved_counts[row["id"]])
    return rows


def retry_task(task_id: UUID):
    with connect() as conn:
        return conn.execute("""UPDATE hopewise_analysis_queue
            SET status='queued', detail='', completed=0, failed=0, skipped=0, created_at=clock_timestamp()
            WHERE id=%s AND status IN ('failed', 'interrupted')""", (task_id,)).rowcount == 1


def claim():
    with connect() as conn:
        return conn.execute("""UPDATE hopewise_analysis_queue SET status='running'
            WHERE id=(SELECT id FROM hopewise_analysis_queue WHERE status='queued'
                      ORDER BY created_at, id LIMIT 1 FOR UPDATE SKIP LOCKED)
            RETURNING id, payload""").fetchone()


def remove_sources(files):
    for filename, _, _ in files:
        try:
            Path(filename).unlink(missing_ok=True)
        except OSError:
            logger.warning("queue_source_cleanup_failed")


def reconcile():
    with connect() as conn:
        rows = conn.execute("""SELECT id, payload FROM hopewise_analysis_queue
            WHERE status='running'""").fetchall()
    for row in rows:
        task_id = row["id"]
        batch = get_batch(task_id)
        if batch:
            candidates = batch["candidates"]
            completed = sum(item["stage"] in {"done", "review", "filtered"} for item in candidates)
            failed = sum(item["stage"] == "error" for item in candidates)
            remove_sources(row["payload"]["files"])
            set_status(task_id, "done", completed=completed, failed=failed,
                       skipped=sum(item["stage"] == "skipped" for item in candidates))
        else:
            set_status(task_id, "interrupted", "服务重启时分析尚未保存，可重新排队。")


async def run_task(row):
    task_id = str(row["id"])
    payload = row["payload"]
    try:
        model = await asyncio.to_thread(get_model_config)
        if not model.has_api_key:
            await asyncio.to_thread(set_status, task_id, "failed", "请配置模型后重新排队。")
            return
        with tempfile.TemporaryDirectory(prefix="queue-work-", dir=settings.UPLOAD_DIR) as directory:
            work_files = []
            for index, (source, name, kind) in enumerate(payload["files"]):
                target = Path(directory) / f"{index}.{kind}"
                await asyncio.to_thread(shutil.copyfile, source, target)
                work_files.append((str(target), name, kind))
            create_session(payload["jd_id"], len(work_files), "", payload["role_title"], session_id=task_id)
            try:
                with use_model_config(model):
                    await run_pipeline(work_files, task_id, payload["job"], payload["scoring_schema"],
                                       configuration_snapshot=payload["configuration"],
                                       force_reanalysis=payload["force_reanalysis"])
                session = get_session(task_id)
                if not session.history_saved:
                    await asyncio.to_thread(set_status, task_id, "failed", "结果未能保存到历史，可重新排队。")
                    return
                skipped = sum(item.stage == "skipped" for item in get_results(task_id))
                await asyncio.to_thread(remove_sources, payload["files"])
                await asyncio.to_thread(set_status, task_id, "done", "", session.completed + session.filtered, session.failed, skipped)
            finally:
                close_session(task_id)
    except Exception as exc:
        logger.error("analysis_queue_task_failed", task_id=task_id, error_type=type(exc).__name__)
        # If history committed before status update failed, let the worker reconcile it.
        batch = await asyncio.to_thread(get_batch, row["id"])
        if batch:
            raise
        await asyncio.to_thread(set_status, task_id, "failed", "分析中断，可重新排队。")


def acquire_worker():
    owner = psycopg.connect(settings.DATABASE_URL, connect_timeout=4, autocommit=True)
    try:
        if owner.execute("SELECT pg_try_advisory_lock(%s)", (WORKER_LOCK,)).fetchone()[0]:
            return owner
    except Exception:
        owner.close()
        raise
    owner.close()
    return None


async def run_queue():
    while True:
        owner = None
        try:
            acquisition = asyncio.create_task(asyncio.to_thread(acquire_worker))
            try:
                owner = await asyncio.shield(acquisition)
            except asyncio.CancelledError:
                owner = await acquisition
                raise
            if owner:
                await asyncio.to_thread(reconcile)
                while True:
                    await asyncio.to_thread(owner.execute, "SELECT 1")
                    row = await asyncio.to_thread(claim)
                    if row:
                        await run_task(row)
                    else:
                        await asyncio.sleep(1)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("analysis_queue_worker_unavailable", error_type=type(exc).__name__)
        finally:
            if owner:
                await asyncio.to_thread(owner.close)
        await asyncio.sleep(3)
