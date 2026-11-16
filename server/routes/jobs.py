"""POST /api/jobs/parse — Step 1: Parse a job description (cached)."""
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException
from models.schemas import (
    GetSavedJobResponse,
    ListSavedJobsResponse,
    ParseJDRequest,
    ParseJDResponse,
    SaveJobProfileRequest,
    SaveJobProfileResponse,
    SavedJobProfile,
    SavedJobProfileSummary,
)
from agents.jd_agent import parse_job_description
from agents.jd_preview import preview_jd
from agents.analysis_theme import build_rubric
from models.schemas import AnalysisTheme
from core.logging_config import get_logger
from core.config import get_settings
from server.storage.saved_jobs import SavedJobConflictError, SavedJobStore
from server.storage import configuration

logger = get_logger(__name__)
router = APIRouter(prefix="/api/jobs", tags=["jobs"])
saved_job_store = SavedJobStore(get_settings().SAVED_JOBS_FILE)


def lookup_job(name: str) -> SavedJobProfile | None:
    if get_settings().DATABASE_URL:
        row = configuration.load("jobs", name.strip().lower())
        return SavedJobProfile.model_validate(row) if row else None
    return saved_job_store.get_job(name)


@router.post("/preview")
def preview_job(body: ParseJDRequest):
    if not body.jd_text.strip():
        raise HTTPException(400, "请输入岗位描述。")
    return preview_jd(body.jd_text)


@router.post("/parse", response_model=ParseJDResponse)
async def parse_jd(body: ParseJDRequest):
    if not body.jd_text.strip():
        raise HTTPException(status_code=400, detail="请输入岗位描述。")

    try:
        jd_id, structured, scoring_schema = await parse_job_description(body.jd_text)
        summary = "；".join(filter(None, [
            structured.role_title,
            "必备：" + "、".join(structured.required_skills) if structured.required_skills else "",
            "职责：" + "；".join(structured.responsibilities) if structured.responsibilities else "",
        ]))
        return ParseJDResponse(jd_id=jd_id, structured=structured, scoring_schema=scoring_schema, summary=summary[:2500])
    except Exception as e:
        logger.error("parse_jd_error", error=str(e))
        raise HTTPException(status_code=500, detail="岗位解析失败，请重试。")


@router.get("/saved", response_model=ListSavedJobsResponse)
def list_saved_jobs():
    try:
        if get_settings().DATABASE_URL:
            rows = configuration.load_all("jobs")
            jobs = [SavedJobProfileSummary(name=row["name"], role_title=row["structured"]["role_title"],
                                           updated_at=row["updated_at"]) for row in rows.values() if row]
            return ListSavedJobsResponse(jobs=sorted(jobs, key=lambda item: item.updated_at, reverse=True))
        return ListSavedJobsResponse(jobs=saved_job_store.list_jobs())
    except Exception as e:
        logger.error("list_saved_jobs_error", error=str(e))
        raise HTTPException(status_code=500, detail="加载岗位列表失败，请重试。")


@router.get("/saved/{name}", response_model=GetSavedJobResponse)
def get_saved_job(name: str):
    try:
        job = lookup_job(name)
    except Exception as e:
        logger.error("get_saved_job_error", name=name, error=str(e))
        raise HTTPException(status_code=500, detail="加载岗位失败，请重试。")

    if not job:
        raise HTTPException(status_code=404, detail="找不到该岗位配置。")
    return GetSavedJobResponse(job=job)


@router.post("/saved", response_model=SaveJobProfileResponse)
def save_job_profile(body: SaveJobProfileRequest):
    if not body.name.strip():
        raise HTTPException(status_code=400, detail="请输入岗位名称。")
    if not body.jd_text.strip():
        raise HTTPException(status_code=400, detail="请输入岗位描述。")

    try:
        build_rubric(body.scoring_schema, AnalysisTheme())
        if get_settings().DATABASE_URL:
            return SaveJobProfileResponse(job=store_job(body, create=True))
        job = saved_job_store.save_job(
            name=body.name,
            jd_text=body.jd_text,
            structured=body.structured,
            scoring_schema=body.scoring_schema,
            summary=body.summary,
            interview_focus=body.interview_focus.strip(),
        )
        return SaveJobProfileResponse(job=job)
    except SavedJobConflictError as e:
        raise HTTPException(status_code=409, detail=str(e))
    except HTTPException:
        raise
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    except Exception as e:
        logger.error("save_job_profile_error", name=body.name, error=str(e))
        raise HTTPException(status_code=500, detail="保存岗位失败，请重试。")


def store_job(body: SaveJobProfileRequest, *, create: bool, prior: SavedJobProfile | None = None) -> SavedJobProfile:
    now = datetime.now(timezone.utc).isoformat()
    payload = body.model_dump()
    payload["interview_focus"] = body.interview_focus.strip()
    if prior is not None:
        payload["initial_rules"] = prior.initial_rules
    payload["name"] = body.name.strip()
    job = SavedJobProfile(**payload, created_at=prior.created_at if prior else now, updated_at=now)
    if not configuration.write("jobs", job.name.lower(), job.model_dump(), create=create):
        raise HTTPException(409, "已存在同名岗位。")
    return job


@router.put("/saved/{name}", response_model=SaveJobProfileResponse)
def update_job(name: str, body: SaveJobProfileRequest):
    if not get_settings().DATABASE_URL:
        raise HTTPException(503, "未配置岗位数据库。")
    current = lookup_job(name)
    if not current:
        raise HTTPException(404, "找不到该岗位配置。")
    if body.name.strip().lower() != name.strip().lower() or not body.jd_text.strip():
        raise HTTPException(400, "更新时请保留原岗位名称，并填写岗位描述。")
    try:
        build_rubric(body.scoring_schema, AnalysisTheme())
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return SaveJobProfileResponse(job=store_job(body, create=False, prior=current))


@router.delete("/saved/{name}", status_code=204)
def delete_job(name: str):
    if not get_settings().DATABASE_URL:
        raise HTTPException(503, "未配置岗位数据库。")
    if not lookup_job(name):
        raise HTTPException(404, "找不到该岗位配置。")
    with configuration.connection() as conn:
        conn.execute("DELETE FROM hopewise_configuration WHERE category=%s AND item_key=%s", ("jobs", name.strip().lower()))
