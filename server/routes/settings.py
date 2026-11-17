"""Local administration for model settings and the MCP connector."""
import asyncio
import os
from pathlib import Path
import subprocess
import sys
from time import monotonic
from typing import Annotated
from urllib.parse import urlsplit

import psycopg
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from openai import APIConnectionError, APIStatusError
from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError

from agents.llm_client import probe_model
from core.config import get_settings
from core.model_settings import ModelConfig, ModelSettingsError, load_model_config, store_model_config
from models.schemas import ScoreLines
from server.storage import configuration

_LOOPBACK = {"localhost", "127.0.0.1", "::1"}
_PROJECT = Path(__file__).resolve().parents[2]
_model_status_lock = asyncio.Lock()
_model_status_cache: tuple[str, float, dict[str, str]] | None = None


def local_only(request: Request, response: Response) -> None:
    """Settings are available through the existing loopback web app and its local proxies."""
    try:
        host = urlsplit(f"//{request.headers.get('host', '')}").hostname
        origin = request.headers.get("origin")
        if host in _LOOPBACK and (origin is None or (
            urlsplit(origin).scheme in {"http", "https"} and urlsplit(origin).hostname in _LOOPBACK
        )):
            response.headers["Cache-Control"] = "no-store"
            return
    except ValueError:
        pass
    raise HTTPException(403, "请从本机网页打开系统设置。")


router = APIRouter(prefix="/api/settings", tags=["settings"], dependencies=[Depends(local_only)])


class ScoreLineSettings(BaseModel):
    lines: ScoreLines
    custom: bool


class ScoreLineUpdate(BaseModel):
    lines: ScoreLines | None


@router.get("/score-lines", response_model=ScoreLineSettings)
def get_score_lines(job: Annotated[str, Query(max_length=150)] = ""):
    try:
        lines, custom = configuration.score_line_settings(job)
    except psycopg.Error:
        raise HTTPException(503, "分数线设置暂不可用。") from None
    return ScoreLineSettings(lines=lines, custom=custom)


@router.put("/score-lines", response_model=ScoreLineSettings)
def save_score_lines(update: ScoreLineUpdate, job: Annotated[str, Query(max_length=150)] = ""):
    if not get_settings().DATABASE_URL:
        raise HTTPException(503, "保存分数线需要本机数据库。")
    try:
        configuration.write("score_lines", job, update.lines.model_dump() if update.lines else None)
    except psycopg.Error:
        raise HTTPException(503, "分数线保存失败，请重试。") from None
    return get_score_lines(job)


class ModelDraft(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    base_url: str = Field(min_length=1, max_length=500)
    model: str = Field(min_length=1, max_length=200)
    api_key: SecretStr = Field(default=SecretStr(""), max_length=2048)


class ModelSummary(BaseModel):
    base_url: str
    model: str
    has_api_key: bool


def _stored_model() -> ModelConfig:
    try:
        return load_model_config()
    except ModelSettingsError as error:
        raise HTTPException(503, str(error)) from None


def _summary(config: ModelConfig) -> ModelSummary:
    return ModelSummary(base_url=config.base_url, model=config.model, has_api_key=config.has_api_key)


async def _draft(request: Request) -> ModelDraft:
    try:
        return ModelDraft.model_validate(await request.json())
    except (ValidationError, ValueError, RecursionError):
        raise HTTPException(422, "请检查模型地址、模型名称和 API 密钥格式。") from None


def _candidate(draft: ModelDraft) -> ModelConfig:
    base_url = draft.base_url.rstrip("/")
    try:
        url = urlsplit(base_url)
        port = url.port
        valid = bool(url.hostname and not url.username and not url.password and
                     "?" not in base_url and "#" not in base_url and "\\" not in base_url and
                     not any(char.isspace() for char in base_url) and
                     (port is None or port > 0) and (
                         url.scheme == "https" or (url.scheme == "http" and url.hostname in _LOOPBACK)
                     ))
    except ValueError:
        valid = False
    if not valid:
        raise HTTPException(422, "模型地址须使用 HTTPS，本机模型可使用 HTTP。请填写 API 基础地址，例如 https://example.com/v1。")
    key = draft.api_key.get_secret_value().strip()
    if not key:
        current = _stored_model()
        if current.base_url != base_url:
            raise HTTPException(422, "更换模型地址时，请填写新服务的 API 密钥。")
        key = current.api_key
    if any(not "!" <= char <= "~" for char in key):
        raise HTTPException(422, "API 密钥须为不含空白的 ASCII 字符。")
    config = ModelConfig(base_url, draft.model, key)
    if not config.has_api_key:
        raise HTTPException(422, "请填写 API 密钥。")
    return config


@router.get("/model")
def get_model() -> ModelSummary:
    return _summary(_stored_model())


@router.get("/model/status")
async def model_status():
    global _model_status_cache
    async with _model_status_lock:
        try:
            config = load_model_config()
        except ModelSettingsError:
            return {"status": "error", "detail": "无法读取模型配置，请检查设置。"}
        if not config.has_api_key:
            return {"status": "error", "detail": "请先在设置里配置模型 API。"}
        if _model_status_cache and _model_status_cache[0] == config.cache_key and _model_status_cache[1] > monotonic():
            return _model_status_cache[2]
        result = {"status": "error", "detail": "模型检测失败，请检查地址、模型名称或调用额度。"}
        for attempt in range(2):
            try:
                async with asyncio.timeout(12):
                    await probe_model(config)
                result = {"status": "ok", "detail": "模型已通过实际请求检测。"}
                break
            except APIStatusError as error:
                if error.status_code < 500 and error.status_code != 429:
                    break
            except (APIConnectionError, TimeoutError, ValueError):
                pass
            except Exception:
                break
            if attempt == 0:
                await asyncio.sleep(0.35)
        _model_status_cache = (config.cache_key, monotonic() + (180 if result["status"] == "ok" else 30), result)
        return result


@router.put("/model")
async def save_model(request: Request) -> ModelSummary:
    config = _candidate(await _draft(request))
    try:
        store_model_config(config)
    except ModelSettingsError as error:
        raise HTTPException(503, str(error)) from None
    return _summary(config)


@router.post("/model/test")
async def test_model(request: Request) -> dict[str, bool]:
    config = _candidate(await _draft(request))
    try:
        async with asyncio.timeout(15):
            for attempt in range(2):
                try:
                    await probe_model(config)
                    break
                except (APIConnectionError, TimeoutError, ValueError):
                    if attempt:
                        raise
                except APIStatusError as error:
                    if attempt or (error.status_code < 500 and error.status_code != 429):
                        raise
                await asyncio.sleep(.35)
    except APIStatusError as error:
        messages = {
            401: "模型服务拒绝了 API 密钥。",
            403: "当前 API 密钥没有调用该模型的权限。",
            404: "模型服务找不到这个接口或模型。",
            429: "模型服务暂时限流或额度不足。",
        }
        raise HTTPException(502, messages.get(error.status_code, "模型服务拒绝了测试请求。")) from None
    except (APIConnectionError, TimeoutError):
        raise HTTPException(502, "无法连接模型服务，请检查模型地址、本机网络或代理设置后重试。") from None
    except Exception:
        raise HTTPException(502, "模型连接测试失败，请检查模型地址、名称以及 JSON 输出支持。") from None
    return {"ok": True}


def _connector_python() -> Path:
    relative = Path("Scripts/python.exe") if os.name == "nt" else Path("bin/python")
    configured = os.environ.get("HOPEWISE_MCP_PYTHON")
    if configured:
        path = Path(configured).expanduser()
        if path.is_absolute() and path.is_file():
            return path
    for env in (_PROJECT / ".venv-mcp", _PROJECT.parent / ".venvs" / "hopewise-mcp"):
        path = env / relative
        if path.is_file():
            return path
    return Path(sys.executable)


def _mcp_origin(request: Request) -> str:
    origin = urlsplit(request.headers.get("origin") or "")
    if origin.scheme == "http" and origin.hostname in _LOOPBACK and not (
        origin.username or origin.password or origin.path or origin.query or origin.fragment
    ):
        try:
            origin.port
        except ValueError:
            raise HTTPException(422, "本机服务端口无效。") from None
        return f"http://{origin.netloc}"
    return f"http://{request.url.netloc}"


@router.get("/mcp/config")
def get_mcp_config(request: Request) -> dict:
    return {"mcpServers": {"resume-analysis": {
        "type": "stdio",
        "timeout": 60000,
        "command": _connector_python().as_posix(),
        "args": ["-m", "workbuddy.mcp_server"],
        "cwd": _PROJECT.as_posix(),
        "env": {"HOPEWISE_LOCAL_URL": _mcp_origin(request), "PYTHONPATH": _PROJECT.as_posix()},
    }}}


@router.post("/mcp/check")
def check_mcp_connector(request: Request) -> dict[str, bool | str]:
    command = [str(_connector_python()), "-m", "workbuddy.check", "--url", _mcp_origin(request)]
    try:
        process = subprocess.run(command, cwd=_PROJECT, capture_output=True, timeout=24,
                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired:
        return {"ok": False, "message": "MCP 连接检测超时。请检查本机服务后重试。"}
    except OSError:
        return {"ok": False, "message": "无法启动 MCP 连接器的 Python 环境。"}
    if process.returncode == 0:
        return {"ok": True, "message": "MCP 握手成功，连接器可以读取岗位。"}
    if b"No module named 'mcp'" in (process.stderr or b""):
        return {"ok": False, "message": "当前 Python 未安装 MCP 依赖，请安装 requirements-mcp.txt 后重试。"}
    return {"ok": False, "message": "MCP 握手或岗位读取失败。请检查连接器环境与本机网页服务。"}
