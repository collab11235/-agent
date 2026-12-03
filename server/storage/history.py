"""Completed analysis batches, independent of temporary upload sessions."""
import hashlib
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID

from psycopg.types.json import Jsonb

from core.logging_config import get_logger
from models.schemas import CandidateResult, SessionInfo
from server.history_view import batch_group, history_candidates, outcome_counts
from server.storage.configuration import connection

logger = get_logger(__name__)


class CandidateReviewConflict(Exception):
    pass


def _initialize(conn):
    if conn.execute("SELECT to_regclass('hopewise_analysis_history')").fetchone()[0]:
        return
    conn.execute("SELECT pg_advisory_xact_lock(618510234)")
    conn.execute("""CREATE TABLE IF NOT EXISTS hopewise_analysis_history (
        id uuid PRIMARY KEY,
        created_at timestamptz NOT NULL,
        details jsonb NOT NULL
    )""")


def _initialize_originals(conn):
    if conn.execute("SELECT to_regclass('hopewise_original_resumes')").fetchone()[0]:
        return
    conn.execute("SELECT pg_advisory_xact_lock(618510235)")
    conn.execute("""CREATE TABLE IF NOT EXISTS hopewise_original_resumes (
        batch_id uuid NOT NULL REFERENCES hopewise_analysis_history(id) ON DELETE CASCADE,
        candidate_id uuid NOT NULL,
        filename text NOT NULL,
        pdf bytea NOT NULL,
        PRIMARY KEY (batch_id, candidate_id)
    )""")


def save_batch(session: SessionInfo, candidates: list[CandidateResult], configuration: dict, elapsed: float,
               original_pdfs: dict[str, str] | None = None):
    stats = {key: 0 for key in ("passed", "scored", "review", "filtered", "other")}
    for candidate in candidates:
        if candidate.stage == "done":
            match = candidate.analysis.match_summary if candidate.analysis else None
            priority = match.verdict == "strong" if match else candidate.score is not None and candidate.score >= 80
            stats["passed" if priority else "scored"] += 1
        else:
            stats[candidate.stage if candidate.stage in {"review", "filtered"} else "other"] += 1
    payload = {
        "title": session.role_title or session.theme_title,
        "role": session.role_title,
        "theme": session.theme_title,
        "status": "pending",
        "note": "",
        "elapsed": elapsed,
        "total": len(candidates),
        "counts": stats,
        "configuration": configuration,
        "candidates": [c.model_dump(mode="json", exclude={"email", "phone", "preview_available"}) for c in candidates],
    }
    with connection() as conn:
        _initialize(conn)
        batch_id = UUID(session.session_id)
        inserted = conn.execute("""INSERT INTO hopewise_analysis_history (id, created_at, details)
            VALUES (%s, %s, %s) ON CONFLICT (id) DO NOTHING""",
                                (batch_id, datetime.now(timezone.utc), Jsonb(payload)))
        if inserted.rowcount and original_pdfs:
            _initialize_originals(conn)
            for entry in payload["candidates"]:
                candidate_id = entry["candidate_id"]
                path = original_pdfs.get(candidate_id)
                if not path:
                    continue
                try:
                    content = Path(path).read_bytes()
                except OSError:
                    logger.warning("original_pdf_unavailable", candidate_id=candidate_id)
                    continue
                is_pdf = content.startswith(b"%PDF-") and Path(entry["file_name"]).suffix.lower() == ".pdf"
                is_docx = content.startswith(b"PK\x03\x04") and Path(entry["file_name"]).suffix.lower() == ".docx"
                if not is_pdf and not is_docx:
                    continue
                conn.execute("INSERT INTO hopewise_original_resumes VALUES (%s,%s,%s,%s)",
                             (batch_id, UUID(candidate_id), entry["file_name"], content))
                entry["has_original_pdf"] = is_pdf
                entry["has_original_docx"] = is_docx
                entry["has_retry_original"] = True
            conn.execute("UPDATE hopewise_analysis_history SET details=%s WHERE id=%s", (Jsonb(payload), batch_id))


def restore_original(key: UUID, candidate_id: UUID, content: bytes):
    """Attach only byte-identical originals to an existing analysis."""
    with connection() as conn:
        _initialize(conn)
        row = conn.execute("SELECT details FROM hopewise_analysis_history WHERE id=%s FOR UPDATE", (key,)).fetchone()
        candidate = next((r for r in row[0]["candidates"] if r["candidate_id"] == str(candidate_id)), None) if row else None
        if candidate is None:
            raise KeyError("候选人记录不存在。")
        if not candidate.get("resume_fingerprint"):
            raise ValueError("这条旧记录没有文件指纹，无法核验补传原件。")
        if hashlib.sha256(content).hexdigest() != candidate["resume_fingerprint"]:
            raise ValueError("文件与初次分析的原件不一致，请选择当时上传的文件。")
        name = candidate["file_name"]
        pdf = name.lower().endswith(".pdf") and content.startswith(b"%PDF-")
        docx = name.lower().endswith(".docx") and content.startswith(b"PK\x03\x04")
        if not (pdf or docx):
            raise ValueError("原件格式无效。")
        _initialize_originals(conn)
        conn.execute("INSERT INTO hopewise_original_resumes VALUES (%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                     (key, candidate_id, name, content))
        candidate.update(has_original_pdf=pdf, has_original_docx=docx, has_retry_original=True)
        conn.execute("UPDATE hopewise_analysis_history SET details=%s WHERE id=%s", (Jsonb(row[0]), key))
        return {"format": "pdf" if pdf else "docx"}


def get_original_docx(batch_id: UUID, candidate_id: UUID) -> tuple[str, bytes] | None:
    original = get_original_resume(batch_id, candidate_id)
    return original if original and original[0].lower().endswith(".docx") and original[1].startswith(b"PK\x03\x04") else None


def get_original_pdf(batch_id: UUID, candidate_id: UUID) -> tuple[str, bytes] | None:
    original = get_original_resume(batch_id, candidate_id)
    return original if original and original[1].startswith(b"%PDF-") else None


def get_original_resume(batch_id: UUID, candidate_id: UUID) -> tuple[str, bytes] | None:
    with connection() as conn:
        if not conn.execute("SELECT to_regclass('hopewise_original_resumes')").fetchone()[0]:
            return None
        return conn.execute("SELECT filename, pdf FROM hopewise_original_resumes WHERE batch_id=%s AND candidate_id=%s",
                            (batch_id, candidate_id)).fetchone()


def _serialize(row):
    key, created_at, details = row
    return {"id": str(key), "created_at": created_at.isoformat(), **details}


def list_batches():
    rows = list_candidate_batches()
    stats = {"batches": len(rows), "total": sum(r["total"] for r in rows)}
    summaries = []
    for row in rows:
        summary = {key: val for key, val in row.items() if key not in {"configuration", "candidates", "interview_reviews"}}
        summary["counts"] = outcome_counts(history_candidates(row))
        summaries.append({**summary, **batch_group(row)})
    for key in outcome_counts([]):
        stats[key] = sum(row["counts"][key] for row in summaries)
    return {"batches": summaries, "stats": stats}


def list_candidate_batches():
    with connection() as conn:
        _initialize(conn)
        rows = conn.execute("""SELECT id, created_at, (details - 'candidates' - 'candidate_reviews') ||
            jsonb_build_object('candidates', COALESCE((
                SELECT jsonb_agg((candidate - 'analysis') || jsonb_build_object(
                    'has_report', COALESCE(candidate#>'{analysis,report}' <> 'null'::jsonb, false),
                    'analysis', CASE WHEN jsonb_typeof(candidate->'analysis') = 'object'
                        THEN (candidate->'analysis') - 'report' - 'common_questions' - 'customer_checks'
                        ELSE NULL END))
                FROM jsonb_array_elements(details->'candidates') AS candidate
            ), '[]'::jsonb))
            FROM hopewise_analysis_history ORDER BY created_at DESC, id DESC""").fetchall()
    return [_serialize(row) for row in rows]


def get_batch(key: UUID):
    with connection() as conn:
        _initialize(conn)
        row = conn.execute("SELECT id, created_at, details FROM hopewise_analysis_history WHERE id=%s",
                           (key,)).fetchone()
    return _serialize(row) if row else None


def update_batch(key: UUID, values: dict):
    with connection() as conn:
        _initialize(conn)
        return conn.execute("UPDATE hopewise_analysis_history SET details=details || %s WHERE id=%s",
                            (Jsonb(values), key)).rowcount == 1


def save_candidate_follow_up(key: UUID, candidate_id: UUID, status: str) -> bool:
    candidate_key = str(candidate_id)
    with connection() as conn:
        _initialize(conn)
        return conn.execute("""
            UPDATE hopewise_analysis_history
            SET details = jsonb_set(details, '{candidate_follow_up}',
                COALESCE(details->'candidate_follow_up', '{}'::jsonb) || jsonb_build_object(%s::text, %s::text))
            WHERE id=%s AND EXISTS (
                SELECT 1 FROM jsonb_array_elements(details->'candidates') AS candidate
                WHERE candidate->>'candidate_id'=%s
            )
        """, (candidate_key, status, key, candidate_key)).rowcount == 1


def save_candidate_review(key: UUID, candidate_id: UUID, values: dict) -> dict | None:
    candidate_key = str(candidate_id)
    with connection() as conn:
        _initialize(conn)
        row = conn.execute("SELECT details FROM hopewise_analysis_history WHERE id=%s FOR UPDATE", (key,)).fetchone()
        if not row:
            return None
        details = row[0]
        candidate = next((entry for entry in details["candidates"] if entry["candidate_id"] == candidate_key), None)
        analysis = candidate.get("analysis") if candidate else None
        report = analysis.get("report") if analysis else None
        if not report:
            return None
        question_keys = {
            f"{kind}-{index}"
            for kind, questions in (("common", analysis.get("common_questions") or []),
                                    ("personal", report.get("questions") or []))
            for index in range(len(questions))
        }
        if values["questions"].keys() - question_keys:
            raise ValueError("复核问题与该候选人的报告不匹配。")
        reviews = details.get("candidate_reviews", {})
        revision = reviews.get(candidate_key, {}).get("revision", 0)
        if values["revision"] != revision:
            raise CandidateReviewConflict
        updated = {**values, "revision": revision + 1}
        reviews[candidate_key] = updated
        conn.execute("UPDATE hopewise_analysis_history SET details=details || %s WHERE id=%s",
                     (Jsonb({"candidate_reviews": reviews}), key))
        return updated


def delete_batch(key: UUID):
    with connection() as conn:
        _initialize(conn)
        return conn.execute("DELETE FROM hopewise_analysis_history WHERE id=%s", (key,)).rowcount == 1


def delete_candidate(key: UUID, candidate_id: UUID) -> bool:
    candidate_key = str(candidate_id)
    with connection() as conn:
        _initialize(conn)
        row = conn.execute("SELECT details FROM hopewise_analysis_history WHERE id=%s FOR UPDATE", (key,)).fetchone()
        if not row or not any(item["candidate_id"] == candidate_key for item in row[0]["candidates"]):
            return False
        details = row[0]
        details["candidates"] = [item for item in details["candidates"] if item["candidate_id"] != candidate_key]
        if conn.execute("SELECT to_regclass('hopewise_interview_tasks')").fetchone()[0]:
            conn.execute("DELETE FROM hopewise_interview_tasks WHERE batch_id=%s AND candidate_id=%s", (key, candidate_id))
        for field in ("interview_reviews", "candidate_reviews", "candidate_follow_up", "analysis_feedback"):
            details.get(field, {}).pop(candidate_key, None)
        if details["candidates"]:
            details["total"] = len(details["candidates"])
            conn.execute("UPDATE hopewise_analysis_history SET details=%s WHERE id=%s", (Jsonb(details), key))
            if conn.execute("SELECT to_regclass('hopewise_original_resumes')").fetchone()[0]:
                conn.execute("DELETE FROM hopewise_original_resumes WHERE batch_id=%s AND candidate_id=%s",
                             (key, candidate_id))
        else:
            conn.execute("DELETE FROM hopewise_analysis_history WHERE id=%s", (key,))
        return True


def delete_job_history(job_key: str, keep_profile: bool = False) -> int:
    with connection() as conn:
        _initialize(conn)
        if conn.execute("SELECT to_regclass('hopewise_analysis_queue')").fetchone()[0]:
            active = conn.execute("""SELECT 1 FROM hopewise_analysis_queue
                WHERE lower(trim(payload->>'job_name'))=%s AND status IN ('queued','running') LIMIT 1""",
                (job_key,)).fetchone()
            if active:
                raise ValueError("该岗位仍有分析任务，请等待任务完成后删除。")
        rows = conn.execute("SELECT id, details FROM hopewise_analysis_history FOR UPDATE").fetchall()
        ids = [key for key, details in rows if
               (details.get("configuration", {}).get("job_name") or details.get("role") or
                details.get("title") or "").strip().lower() == job_key]
        if ids:
            conn.execute("DELETE FROM hopewise_analysis_history WHERE id=ANY(%s)", (ids,))
        conn.execute("DELETE FROM hopewise_configuration WHERE category=%s AND item_key=%s",
                     ("history_job_board", job_key))
        if not keep_profile:
            conn.execute("DELETE FROM hopewise_configuration WHERE category=%s AND item_key=%s",
                         ("jobs", job_key))
        return len(ids)


def save_interview_review(key: UUID, candidate_id: UUID, revision: int, values: dict) -> dict | None:
    candidate_key = str(candidate_id)
    with connection() as conn:
        _initialize(conn)
        row = conn.execute("SELECT details FROM hopewise_analysis_history WHERE id=%s FOR UPDATE", (key,)).fetchone()
        if not row or not any(entry["candidate_id"] == candidate_key for entry in row[0]["candidates"]):
            return None
        reviews = row[0].get("interview_reviews", {})
        if reviews.get(candidate_key, {}).get("revision", 0) != revision:
            raise CandidateReviewConflict
        saved = {**values, "revision": revision + 1}
        reviews[candidate_key] = saved
        conn.execute("UPDATE hopewise_analysis_history SET details=details || %s WHERE id=%s",
                     (Jsonb({"interview_reviews": reviews}), key))
        confirmed = saved.get('confirmed')
        if not saved.get('draft') and confirmed and confirmed.get('input_key') and conn.execute(
                "SELECT to_regclass('hopewise_interview_tasks')").fetchone()[0]:
            conn.execute("""UPDATE hopewise_interview_tasks SET status='published',phase='已确认并同步报告',result=%s
                WHERE batch_id=%s AND candidate_id=%s AND kind='review' AND status='done'
                AND result->'draft'->>'input_key'=%s""",
                (Jsonb({k: v for k, v in saved.items() if k != 'recent_drafts'}), key, candidate_id, confirmed['input_key']))
        return saved


def save_analysis_feedback(key: UUID, candidate_id: UUID, values: dict) -> dict | None:
    """Append once under a row lock and retain the exact judged item and job snapshot."""
    candidate_key = str(candidate_id)
    with connection() as conn:
        _initialize(conn)
        row = conn.execute("SELECT details FROM hopewise_analysis_history WHERE id=%s FOR UPDATE", (key,)).fetchone()
        if not row:
            return None
        details = row[0]
        candidate = next((item for item in details["candidates"] if item["candidate_id"] == candidate_key), None)
        if not candidate:
            return None
        feedback = details.get("analysis_feedback", {})
        records = feedback.get(candidate_key, [])
        existing = next((item for item in records if item["request_id"] == values["request_id"]), None)
        if existing:
            if any(existing.get(field) != value for field, value in values.items()):
                raise CandidateReviewConflict
            return existing
        items = (candidate.get("analysis") or {}).get(values["section"]) or []
        if values["index"] >= len(items):
            raise ValueError("反馈项目与已保存报告不匹配，请刷新报告。")
        saved = {
            **values, "created_at": datetime.now(timezone.utc).isoformat(),
            "status": "pending_review", "item_snapshot": items[values["index"]],
            "configuration_snapshot": details.get("configuration", {}),
        }
        feedback[candidate_key] = [*records, saved]
        conn.execute("UPDATE hopewise_analysis_history SET details=details || %s WHERE id=%s",
                     (Jsonb({"analysis_feedback": feedback}), key))
        return saved


def review_analysis_feedback(key: UUID, candidate_id: UUID, request_id: UUID, status: str, reason: str = '') -> dict | None:
    with connection() as conn:
        _initialize(conn)
        row = conn.execute("SELECT details FROM hopewise_analysis_history WHERE id=%s FOR UPDATE", (key,)).fetchone()
        if not row:
            return None
        feedback = row[0].get("analysis_feedback", {})
        record = next((item for item in feedback.get(str(candidate_id), [])
                       if item["request_id"] == str(request_id)), None)
        if record is None:
            return None
        record.update(status=status, reviewed_at=datetime.now(timezone.utc).isoformat(), review_reason=reason)
        conn.execute("UPDATE hopewise_analysis_history SET details=details || %s WHERE id=%s",
                     (Jsonb({"analysis_feedback": feedback}), key))
        return record
