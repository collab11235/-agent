"""PostgreSQL storage for Feishu JD drafts and pending save notifications."""

from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass
from functools import lru_cache
from uuid import UUID, uuid4

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from core.config import get_settings
from models.schemas import SavedJobProfile
from server.storage import configuration

MAX_JD_LENGTH = 20_000
_OWNER_FILTER = "tenant_key=%s AND chat_id=%s AND open_id=%s"


@dataclass(frozen=True)
class DraftOwner:
    tenant_key: str
    chat_id: str
    open_id: str

    def values(self) -> tuple[str, str, str]:
        return self.tenant_key, self.chat_id, self.open_id


class DraftNotFound(LookupError):
    pass


class DraftStateConflict(ValueError):
    pass


@lru_cache(maxsize=4)
def _initialize(dsn: str) -> None:
    with psycopg.connect(dsn, connect_timeout=4) as conn:
        conn.execute("SELECT pg_advisory_xact_lock(618510261)")
        conn.execute("""
            CREATE TABLE IF NOT EXISTS hopewise_feishu_job_drafts (
                id uuid PRIMARY KEY,
                tenant_key text NOT NULL,
                chat_id text NOT NULL,
                open_id text NOT NULL,
                event_id text NOT NULL,
                original_text text NOT NULL,
                status text NOT NULL CHECK (status IN ('parsing', 'review', 'failed', 'saved')),
                revision integer NOT NULL DEFAULT 1,
                parsed jsonb,
                error text,
                review_edits jsonb,
                saved_job_name text,
                saved_job jsonb,
                save_request_key text,
                notification_pending boolean NOT NULL DEFAULT false,
                created_at timestamptz NOT NULL DEFAULT now(),
                updated_at timestamptz NOT NULL DEFAULT now(),
                UNIQUE (tenant_key, chat_id, open_id, event_id)
            )
        """)
        conn.execute("""
            CREATE INDEX IF NOT EXISTS hopewise_feishu_job_drafts_owner_updated
              ON hopewise_feishu_job_drafts (tenant_key, chat_id, open_id, updated_at DESC)
        """)


@contextmanager
def _connection(*, save_job: bool = False):
    dsn = get_settings().DATABASE_URL
    if not dsn:
        raise RuntimeError("DATABASE_URL 未配置。")
    _initialize(dsn)
    if save_job:
        with configuration.connection() as conn:
            yield conn.cursor(row_factory=dict_row)
    else:
        with psycopg.connect(dsn, connect_timeout=4, row_factory=dict_row) as conn:
            yield conn.cursor()


def _draft_row(row: dict | None) -> dict | None:
    if row:
        row["id"] = str(row["id"])
    return row


def create_draft(owner: DraftOwner, event_id: str, original_text: str) -> dict:
    if not all(owner.values()) or not event_id:
        raise ValueError("岗位草稿缺少所属会话或消息编号。")
    if not original_text.strip() or len(original_text) > MAX_JD_LENGTH or "\x00" in original_text:
        raise ValueError("请输入有效的岗位描述，最多 20,000 字符。")
    with _connection() as cur:
        row = cur.execute("""
            INSERT INTO hopewise_feishu_job_drafts
                (id, tenant_key, chat_id, open_id, event_id, original_text, status)
            VALUES (%s,%s,%s,%s,%s,%s,'parsing')
            ON CONFLICT (tenant_key, chat_id, open_id, event_id) DO NOTHING
            RETURNING *
        """, (uuid4(), *owner.values(), event_id, original_text)).fetchone()
        if not row:
            row = cur.execute(f"""
                SELECT * FROM hopewise_feishu_job_drafts WHERE {_OWNER_FILTER} AND event_id=%s
            """, (*owner.values(), event_id)).fetchone()
        return _draft_row(row)


def get_draft(owner: DraftOwner, draft_id: str | UUID) -> dict | None:
    with _connection() as cur:
        return _draft_row(cur.execute(f"""
            SELECT * FROM hopewise_feishu_job_drafts WHERE {_OWNER_FILTER} AND id=%s
        """, (*owner.values(), draft_id)).fetchone())


def owner_for_identity(draft_id: UUID, tenant_key: str, open_id: str) -> DraftOwner | None:
    with _connection() as cur:
        row = cur.execute("""
            SELECT chat_id FROM hopewise_feishu_job_drafts WHERE id=%s AND tenant_key=%s AND open_id=%s
        """, (draft_id, tenant_key, open_id)).fetchone()
        return DraftOwner(tenant_key, row["chat_id"], open_id) if row else None


def list_drafts(owner: DraftOwner, *, limit: int = 20) -> list[dict]:
    with _connection() as cur:
        return [_draft_row(row) for row in cur.execute(f"""
            SELECT * FROM hopewise_feishu_job_drafts
            WHERE {_OWNER_FILTER} ORDER BY updated_at DESC, id LIMIT %s
        """, (*owner.values(), min(100, max(1, limit))))]


def start_parse(owner: DraftOwner, draft_id: str | UUID, revision: int) -> dict | None:
    with _connection() as cur:
        return _draft_row(cur.execute(f"""
            UPDATE hopewise_feishu_job_drafts
            SET status='parsing', error=NULL, revision=revision+1, updated_at=now()
            WHERE {_OWNER_FILTER} AND id=%s AND revision=%s AND status='failed'
            RETURNING *
        """, (*owner.values(), draft_id, revision)).fetchone())


def finish_parse(
    owner: DraftOwner, draft_id: str | UUID, revision: int, *, parsed: dict | None = None, error: str | None = None,
) -> dict | None:
    if (parsed is None) == (error is None):
        raise ValueError("必须且只能提供岗位解析结果或失败原因。")
    with _connection() as cur:
        return _draft_row(cur.execute(f"""
            UPDATE hopewise_feishu_job_drafts
            SET status=%s, parsed=%s, error=%s, revision=revision+1, updated_at=now()
            WHERE {_OWNER_FILTER} AND id=%s AND revision=%s AND status='parsing'
            RETURNING *
        """, ("review" if parsed is not None else "failed", Jsonb(parsed), error,
              *owner.values(), draft_id, revision)).fetchone())


def defer_review(owner: DraftOwner, draft_id: str | UUID, revision: int, edits: dict) -> dict | None:
    with _connection() as cur:
        return _draft_row(cur.execute(f"""
            UPDATE hopewise_feishu_job_drafts
            SET review_edits=%s, revision=revision+1, updated_at=now()
            WHERE {_OWNER_FILTER} AND id=%s AND revision=%s AND status='review'
            RETURNING *
        """, (Jsonb(edits), *owner.values(), draft_id, revision)).fetchone())


def save_draft(
    owner: DraftOwner, draft_id: str | UUID, revision: int,
    create_job: Callable[[psycopg.Connection], SavedJobProfile], *, request_key: str | None = None,
) -> SavedJobProfile:
    with _connection(save_job=True) as cur:
        draft = cur.execute(f"""
            SELECT status, revision, saved_job, save_request_key FROM hopewise_feishu_job_drafts
            WHERE {_OWNER_FILTER} AND id=%s FOR UPDATE
        """, (*owner.values(), draft_id)).fetchone()
        if not draft:
            raise DraftNotFound
        if draft["status"] == "saved" and draft["revision"] == revision + 1 and draft["save_request_key"] == request_key:
            return SavedJobProfile.model_validate(draft["saved_job"])
        if draft["revision"] != revision or draft["status"] != "review":
            raise DraftStateConflict("草稿状态或版本已更新，请重新加载后再审查。")

        job = create_job(cur.connection)
        cur.execute(f"""
            UPDATE hopewise_feishu_job_drafts
            SET status='saved', revision=revision+1, updated_at=now(), saved_job_name=%s,
                saved_job=%s, save_request_key=%s, notification_pending=true
            WHERE {_OWNER_FILTER} AND id=%s
        """, (job.name, Jsonb(job.model_dump()), request_key, *owner.values(), draft_id))
        return job


def pending_saved_drafts(owner: DraftOwner) -> list[dict]:
    with _connection() as cur:
        return [_draft_row(row) for row in cur.execute(f"""
            SELECT id, saved_job_name, revision FROM hopewise_feishu_job_drafts
            WHERE {_OWNER_FILTER} AND notification_pending ORDER BY updated_at, id LIMIT 20
        """, owner.values())]


def mark_saved_notified(owner: DraftOwner, draft_id: str | UUID) -> None:
    with _connection() as cur:
        cur.execute(f"""
            UPDATE hopewise_feishu_job_drafts SET notification_pending=false
            WHERE {_OWNER_FILTER} AND id=%s AND status='saved' AND notification_pending
        """, (*owner.values(), draft_id))
