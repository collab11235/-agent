"""Remember submitted demo tasks across connector processes on this computer."""
import json
import os
from contextlib import closing
from pathlib import Path
import sqlite3


def _connect():
    root = Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".local" / "state")
    path = root / "resume-analysis-mcp" / "tasks.sqlite3"
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=5)
    conn.execute("""CREATE TABLE IF NOT EXISTS demo_tasks (
        origin TEXT NOT NULL, session_id TEXT NOT NULL, names TEXT NOT NULL,
        PRIMARY KEY (origin, session_id)
    )""")
    conn.execute("""CREATE TABLE IF NOT EXISTS inbox_tasks (
        origin TEXT NOT NULL, file_name TEXT NOT NULL, digest TEXT NOT NULL,
        session_id TEXT NOT NULL, PRIMARY KEY (origin, file_name)
    )""")
    return conn


def remember(origin: str, session_id: str, names: dict[str, str]) -> None:
    with closing(_connect()) as conn, conn:
        conn.execute("INSERT OR REPLACE INTO demo_tasks VALUES (?, ?, ?)",
                     (origin, session_id, json.dumps(names, ensure_ascii=False)))


def lookup(origin: str, session_id: str) -> dict[str, str] | None:
    with closing(_connect()) as conn:
        row = conn.execute("SELECT names FROM demo_tasks WHERE origin=? AND session_id=?",
                           (origin, session_id)).fetchone()
    return json.loads(row[0]) if row else None


def remember_inbox(origin: str, file_name: str, digest: str, session_id: str) -> None:
    with closing(_connect()) as conn, conn:
        conn.execute("INSERT OR REPLACE INTO inbox_tasks VALUES (?, ?, ?, ?)",
                     (origin, file_name, digest, session_id))


def latest_inbox(origin: str, file_name: str, digest: str) -> str | None:
    with closing(_connect()) as conn:
        row = conn.execute("SELECT session_id FROM inbox_tasks WHERE origin=? AND file_name=? AND digest=?",
                           (origin, file_name, digest)).fetchone()
    return row[0] if row else None


def listed_inbox(origin: str) -> set[str]:
    with closing(_connect()) as conn:
        return {row[0] for row in conn.execute("SELECT file_name FROM inbox_tasks WHERE origin=?", (origin,))}
