"""Structured configuration storage for the local workbench."""
from contextlib import contextmanager

import psycopg
from psycopg.types.json import Jsonb

from core.config import get_settings
from models.schemas import ScoreLines


@contextmanager
def connection():
    dsn = get_settings().DATABASE_URL
    if not dsn:
        raise RuntimeError("DATABASE_URL 未配置。")
    with psycopg.connect(dsn, connect_timeout=4) as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS hopewise_configuration (
                category text NOT NULL, item_key text NOT NULL, payload jsonb,
                PRIMARY KEY (category, item_key)
            )
        """)
        yield conn


def load_all(category: str) -> dict:
    with connection() as conn:
        return dict(conn.execute("SELECT item_key,payload FROM hopewise_configuration WHERE category=%s", (category,)))


def load(category: str, key: str) -> dict | None:
    with connection() as conn:
        row = conn.execute(
            "SELECT payload FROM hopewise_configuration WHERE category=%s AND item_key=%s", (category, key),
        ).fetchone()
        return row[0] if row else None


def write(category: str, key: str, payload: dict | None, *, create: bool = False) -> bool:
    with connection() as conn:
        if create:
            result = conn.execute(
                "INSERT INTO hopewise_configuration VALUES (%s,%s,%s) ON CONFLICT DO NOTHING",
                (category, key, Jsonb(payload)),
            )
        else:
            result = conn.execute(
                """INSERT INTO hopewise_configuration VALUES (%s,%s,%s)
                   ON CONFLICT (category,item_key) DO UPDATE SET payload=excluded.payload""",
                (category, key, Jsonb(payload)),
            )
        return result.rowcount == 1


def score_line_settings(job: str = "") -> tuple[ScoreLines, bool]:
    rows = load_all("score_lines") if get_settings().DATABASE_URL else {}
    saved = rows.get(job)
    return ScoreLines.model_validate(saved or rows.get("") or {}), saved is not None
