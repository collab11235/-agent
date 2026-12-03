"""Single and batch job-description parsing, plus saved job profiles."""
import asyncio
from datetime import datetime, timezone
from functools import partial

from psycopg import Connection

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from models.schemas import (
    GetSavedJobResponse,
    ListSavedJobsResponse,
    confirmed_job_text,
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
from core.model_settings import ModelSettingsError, get_model_config, use_model_config
from server.storage.saved_jobs import SavedJobConflictError, SavedJobStore
from server.storage import configuration

logger = get_logger(__name__)
router = APIRouter(prefix="/api/jobs", tags=["jobs"])
saved_job_store = SavedJobStore(get_settings().SAVED_JOBS_FILE)
MAX_JD_LENGTH = 20_000


class BatchJDRequest(BaseModel):
    jobs: list[ParseJDRequest] = Field(min_length=1, max_length=10)


class BatchJDItem(BaseModel):
    index: int
    result: ParseJDResponse | None = None
    error: str | None = None


class BatchJDResponse(BaseModel):
    results: list[BatchJDItem]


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


async def _parse_response(text: str) -> ParseJDResponse:
    text = text.strip()
    if not text:
        raise HTTPException(status_code=400, detail="请输入岗位描述。")
    if len(text) > MAX_JD_LENGTH:
        raise HTTPException(status_code=422, detail="单个岗位描述最多 20,000 字符。")

    try:
        async with asyncio.timeout(180):
            jd_id, structured, scoring_schema = await parse_job_description(text)
        build_rubric(scoring_schema, AnalysisTheme())
        summary = "；".join(filter(None, [
            structured.role_title,
            "必备：" + "、".join(structured.required_skills) if structured.required_skills else "",
            "职责：" + "；".join(structured.responsibilities) if structured.responsibilities else "",
        ]))
        return ParseJDResponse(jd_id=jd_id, structured=structured, scoring_schema=scoring_schema, summary=summary[:2500])
    except TimeoutError:
        raise HTTPException(504, "岗位解析超时，已保留原文。请稍后重试或检查模型服务。") from None
    except ModelSettingsError as exc:
        raise HTTPException(503, str(exc)) from None
    except Exception as exc:
        logger.warning("parse_jd_error", error_type=type(exc).__name__)
        raise HTTPException(502, "模型未能完成岗位解析，请检查设置中的模型连接后重试。") from None


@router.post("/prescreen/defaults")
async def prescreen_defaults(body: ParseJDRequest):
    from agents.prescreen import suggest_conditions
    try:
        text = confirmed_job_text(body.jd_text, body.conflicts)
        if not text or len(text) > MAX_JD_LENGTH:
            raise ValueError("请输入有效岗位描述。")
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    try:
        return await suggest_conditions(text)
    except Exception as exc:
        raise HTTPException(502, "生成初筛条件失败，请重试或手动填写。") from exc


@router.post("/parse", response_model=ParseJDResponse)
async def parse_jd(body: ParseJDRequest):
    try:
        text = confirmed_job_text(body.jd_text, body.conflicts)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    result = await _parse_response(text)
    if body.conflicts:
        if result.structured.conflicts:
            raise HTTPException(422, "确认后仍有相互冲突的条件，请核对或修改岗位原文。")
        result.structured = result.structured.model_copy(update={"conflicts": body.conflicts})
    return result


@router.post("/parse/batch", response_model=BatchJDResponse)
async def parse_jobs_batch(body: BatchJDRequest):
    limit = asyncio.Semaphore(max(1, min(3, get_settings().MAX_CONCURRENCY)))
    try:
        config = get_model_config()
    except ModelSettingsError as exc:
        raise HTTPException(503, str(exc)) from None

    async def parse_one(text: str):
        async with limit:
            try:
                return await _parse_response(text), None
            except HTTPException as exc:
                return None, str(exc.detail)

    inputs = [item.jd_text.strip() for item in body.jobs]
    unique = list(dict.fromkeys(inputs))
    with use_model_config(config):
        parsed = await asyncio.gather(*(parse_one(text) for text in unique))
    by_text = dict(zip(unique, parsed))
    return BatchJDResponse(results=[
        BatchJDItem(index=index, result=by_text[text][0], error=by_text[text][1])
        for index, text in enumerate(inputs)
    ])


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


def validate_job_profile(body: SaveJobProfileRequest):
    if not body.name.strip():
        raise HTTPException(status_code=400, detail="请输入岗位名称。")
    if not body.jd_text.strip():
        raise HTTPException(status_code=400, detail="请输入岗位描述。")
    try:
        build_rubric(body.scoring_schema, AnalysisTheme())
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.post("/saved", response_model=SaveJobProfileResponse)
def save_job_profile(body: SaveJobProfileRequest):
    try:
        validate_job_profile(body)
        if get_settings().DATABASE_URL:
            return SaveJobProfileResponse(job=store_job(body, create=True))
        job = saved_job_store.save_job(
            name=body.name,
            jd_text=body.jd_text,
            structured=body.structured,
            scoring_schema=body.scoring_schema,
            summary=body.summary,
            interview_focus=body.interview_focus.strip(),
            hard_gates=body.hard_gates,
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


def store_job(
    body: SaveJobProfileRequest, *, create: bool, prior: SavedJobProfile | None = None,
    conn: Connection | None = None,
) -> SavedJobProfile:
    now = datetime.now(timezone.utc).isoformat()
    payload = body.model_dump()
    payload["interview_focus"] = body.interview_focus.strip()
    if prior is not None:
        payload["initial_rules"] = prior.initial_rules
        if "hard_gates" not in body.model_fields_set:
            payload["hard_gates"] = prior.hard_gates
    payload["name"] = body.name.strip()
    job = SavedJobProfile(**payload, created_at=prior.created_at if prior else now, updated_at=now)
    write = configuration.write if conn is None else partial(configuration.write_on, conn)
    load = configuration.load if conn is None else partial(configuration.load_on, conn)
    if not write("jobs", job.name.lower(), job.model_dump(), create=create):
        raise HTTPException(409, "已存在同名岗位，请使用其他岗位名称。")
    if create:
        board = load("history_job_board", job.name.lower())
        if board and board.get("hidden"):
            write("history_job_board", job.name.lower(), {**board, "hidden": False})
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
