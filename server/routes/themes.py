from uuid import uuid4

from fastapi import APIRouter, HTTPException
import psycopg
from pydantic import BaseModel, Field

from agents.analysis_theme import PRESETS, THEME_TITLES, build_rubric
from agents.llm_client import build_chain, invoke_with_retry
from core.config import get_settings
from models.schemas import AnalysisTheme, ScoringDimension, ScoringSchema
from server.storage import configuration

router = APIRouter(prefix="/api/themes", tags=["themes"])


class ThemeProfile(BaseModel):
    theme: AnalysisTheme
    portrait: str = Field(default="", max_length=700)
    summary: str = Field(default="", max_length=700)


class ThemeRequest(BaseModel):
    description: str = Field(min_length=5, max_length=2000)


def presets() -> dict[str, ThemeProfile]:
    return {
        key: ThemeProfile(theme=AnalysisTheme(preset=key, title=label, dimensions=[
            ScoringDimension(name=name, label=title, description=description, max_points=weight)
            for name, title, description, weight in PRESETS.get(key, [])
        ]))
        for key, label in THEME_TITLES.items()
    }


def profiles() -> dict:
    data = {key: value.model_dump() for key, value in presets().items()}
    data.update(configuration.load_all("themes"))
    return {key: value for key, value in data.items() if value is not None}


def validate(profile: ThemeProfile) -> None:
    if not profile.theme.title.strip():
        raise HTTPException(400, "请填写主题名称。")
    try:
        build_rubric(ScoringSchema(dimensions=[
            ScoringDimension(name="job", label="岗位", description="岗位要求", max_points=100),
        ]), profile.theme)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.get("")
def list_themes():
    try:
        data = profiles()
    except psycopg.OperationalError:
        raise HTTPException(503, "主题数据库无法连接，请检查 PostgreSQL 服务和 DATABASE_URL。") from None
    except RuntimeError:
        if not get_settings().DATABASE_URL:
            raise HTTPException(503, "主题数据库未配置，请在网页后端设置 DATABASE_URL。") from None
        raise
    return [{"id": key, **value} for key, value in data.items()]


@router.post("")
def create_theme(profile: ThemeProfile):
    validate(profile)
    key = uuid4().hex
    configuration.write("themes", key, profile.model_dump(), create=True)
    return {"id": key, **profile.model_dump()}


@router.post("/generate")
async def generate_theme(body: ThemeRequest, save: bool = True):
    try:
        raw = await invoke_with_retry(build_chain("theme_generation", ThemeProfile), {"description": body.description})
        profile = ThemeProfile.model_validate(raw)
        profile.theme.preset = "custom"
        validate(profile)
    except (ValueError, HTTPException):
        raise HTTPException(422, "生成内容不完整，请补充具体的岗位能力和核验重点后重试。") from None
    except Exception:
        raise HTTPException(502, "模型暂时无法生成主题，请重试。") from None
    if not save:
        return {"id": "", **profile.model_dump()}
    from starlette.concurrency import run_in_threadpool
    return await run_in_threadpool(create_theme, profile)


@router.put("/{key}")
def update_theme(key: str, profile: ThemeProfile):
    if key not in profiles():
        raise HTTPException(404, "主题不存在。")
    validate(profile)
    configuration.write("themes", key, profile.model_dump())
    return {"id": key, **profile.model_dump()}


@router.delete("/{key}", status_code=204)
def delete_theme(key: str):
    if key not in profiles():
        raise HTTPException(404, "主题不存在。")
    configuration.write("themes", key, None)
