"""Feishu owner-authenticated access to the workbench's existing JD review."""

import base64
import hashlib
import hmac
import json
import re
import secrets
import time
from dataclasses import dataclass
from typing import Literal
from urllib.parse import urlencode
from uuid import UUID

import httpx
import psycopg
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field

from core.config import get_settings
from models.schemas import (
    JobConflict,
    JobDescriptionStructured,
    ParseJDRequest,
    ParseJDResponse,
    SaveJobProfileRequest,
    SaveJobProfileResponse,
    ScoringDimension,
)
from server.routes import jobs
from server.storage import feishu_settings, job_drafts

_PREFIX = "/api/job-drafts"
_CALLBACK = f"{_PREFIX}/auth/callback"
_SESSION = "hopewise_feishu_review"
_STATE_PREFIX = "hopewise_feishu_oauth_"
_STATE_TTL = 8 * 60
_SESSION_TTL = 60 * 60
_PRIVATE_HEADERS = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}
_AUTHORIZE_URL = "https://accounts.feishu.cn/open-apis/authen/v1/authorize"
_TOKEN_URL = "https://open.feishu.cn/open-apis/authen/v2/oauth/token"
_USER_URL = "https://open.feishu.cn/open-apis/authen/v1/user_info"

router = APIRouter(prefix=_PREFIX, tags=["job-drafts"])


@dataclass(frozen=True)
class ReviewConfig:
    app_id: str
    app_secret: str
    origin: str
    allowed_open_ids: frozenset[str]
    allowed_tenant: str

    @property
    def redirect_uri(self) -> str:
        return self.origin + _CALLBACK

    @property
    def secure_cookie(self) -> bool:
        return self.origin.startswith("https://")


def _review_config() -> ReviewConfig:
    settings = get_settings()
    invalid = HTTPException(503, "飞书岗位审核尚未配置，请联系管理员。", headers=_PRIVATE_HEADERS)
    try:
        config = feishu_settings.load_config(settings)
        origin = feishu_settings.workbench_origin(config.workbench_url)
    except (ValueError, psycopg.Error, feishu_settings.FeishuConfigError):
        raise invalid from None
    if not config.app_id or not config.app_secret or not settings.DATABASE_URL or not config.allowed_open_ids:
        raise invalid
    return ReviewConfig(config.app_id, config.app_secret, origin, frozenset(config.allowed_open_ids), config.tenant_key)


def _encoded(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def _json_bytes(value) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _signature(config: ReviewConfig, purpose: str, value: bytes) -> str:
    context = f"hopewise:feishu:{purpose}:{config.app_id}:{config.origin}:".encode()
    return _encoded(hmac.digest(config.app_secret.encode(), context + value, "sha256"))


def _cookie(config: ReviewConfig, purpose: str, value: dict, ttl: int) -> str:
    payload = _encoded(_json_bytes({**value, "expires": int(time.time()) + ttl}))
    return payload + "." + _signature(config, purpose, payload.encode())


def _read_cookie(config: ReviewConfig, purpose: str, value: str) -> dict | None:
    payload, _, signature = value.partition(".")
    if not signature.isascii() or not hmac.compare_digest(_signature(config, purpose, payload.encode()), signature):
        return None
    try:
        claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
        return claims if claims["expires"] > int(time.time()) else None
    except (ValueError, TypeError, KeyError):
        return None


def _set_cookie(response: Response, config: ReviewConfig, name: str, value: str, path: str, ttl: int) -> None:
    response.set_cookie(name, value, max_age=ttl, path=path, httponly=True, secure=config.secure_cookie, samesite="lax")


async def _exchange_identity(config: ReviewConfig, code: str, verifier: str) -> tuple[str, str]:
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            exchange = await client.post(_TOKEN_URL, json={
                "grant_type": "authorization_code",
                "client_id": config.app_id,
                "client_secret": config.app_secret,
                "code": code,
                "redirect_uri": config.redirect_uri,
                "code_verifier": verifier,
            })
            exchange.raise_for_status()
            result = exchange.json()
            token = result.get("access_token")
            if result.get("code") not in (0, "0") or not isinstance(token, str) or not token:
                raise ValueError
            response = await client.get(_USER_URL, headers={"Authorization": f"Bearer {token}"})
            response.raise_for_status()
            identity = response.json()
            data = identity.get("data", {})
            tenant, actor = data.get("tenant_key"), data.get("open_id")
            if identity.get("code") not in (0, "0") or not all(isinstance(v, str) and v for v in (tenant, actor)):
                raise ValueError
            return tenant, actor
    except (httpx.HTTPError, ValueError, TypeError, AttributeError):
        raise HTTPException(401, "飞书身份验证失败，请从原卡片重新打开审核。", headers=_PRIVATE_HEADERS) from None


@router.get("/auth/callback")
async def finish_login(request: Request, state: str = "", code: str = ""):
    config = _review_config()
    if not re.fullmatch(r"[A-Za-z0-9_-]{43}", state) or not code or len(code) > 4096:
        raise HTTPException(400, "飞书登录已取消或过期，请从原卡片重新打开。", headers=_PRIVATE_HEADERS)
    cookie_name = _STATE_PREFIX + state
    flow = _read_cookie(config, "oauth", request.cookies.get(cookie_name, ""))
    if not flow or flow["state"] != state:
        raise HTTPException(400, "飞书登录已过期，请从原卡片重新打开。", headers=_PRIVATE_HEADERS)
    draft_id = UUID(flow["draft_id"])
    tenant, actor = await _exchange_identity(config, code, flow["verifier"])
    if actor not in config.allowed_open_ids or (config.allowed_tenant and tenant != config.allowed_tenant):
        raise HTTPException(404, "找不到当前飞书账号的岗位草稿。", headers=_PRIVATE_HEADERS)
    owner = await run_in_threadpool(job_drafts.owner_for_identity, draft_id, tenant, actor)
    if not owner:
        raise HTTPException(404, "找不到当前飞书账号的岗位草稿。", headers=_PRIVATE_HEADERS)

    response = RedirectResponse(f"{config.origin}/?jobDraft={draft_id}", status_code=303, headers=_PRIVATE_HEADERS)
    session = _cookie(config, "review", {
        "draft_id": str(draft_id), "tenant_key": owner.tenant_key, "open_id": owner.open_id, "chat_id": owner.chat_id,
    }, _SESSION_TTL)
    _set_cookie(response, config, _SESSION, session, f"{_PREFIX}/{draft_id}", _SESSION_TTL)
    response.delete_cookie(cookie_name, path=_CALLBACK, httponly=True, secure=config.secure_cookie, samesite="lax")
    return response


@router.get("/{draft_id}/auth")
def start_login(draft_id: UUID):
    config = _review_config()
    state = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(48)
    params = {
        "client_id": config.app_id,
        "redirect_uri": config.redirect_uri,
        "response_type": "code",
        "scope": "contact:user.base:readonly",
        "state": state,
        "code_challenge_method": "S256",
        "code_challenge": _encoded(hashlib.sha256(verifier.encode("ascii")).digest()),
    }
    if config.allowed_tenant:
        params["target_tenant"] = config.allowed_tenant
    authorization = urlencode(params)
    response = RedirectResponse(f"{_AUTHORIZE_URL}?{authorization}", status_code=303, headers=_PRIVATE_HEADERS)
    flow = _cookie(config, "oauth", {"draft_id": str(draft_id), "state": state, "verifier": verifier}, _STATE_TTL)
    _set_cookie(response, config, _STATE_PREFIX + state, flow, _CALLBACK, _STATE_TTL)
    return response


@dataclass(frozen=True)
class ReviewAccess:
    draft_id: UUID
    config: ReviewConfig
    owner: job_drafts.DraftOwner

    def get_draft(self) -> dict:
        row = job_drafts.get_draft(self.owner, self.draft_id)
        if not row:
            raise HTTPException(404, "找不到当前飞书账号的岗位草稿。", headers=_PRIVATE_HEADERS)
        return row


def _require_access(draft_id: UUID, request: Request, response: Response) -> ReviewAccess:
    config = _review_config()
    claims = _read_cookie(config, "review", request.cookies.get(_SESSION, ""))
    if (not claims or claims.get("draft_id") != str(draft_id) or claims.get("open_id") not in config.allowed_open_ids
            or (config.allowed_tenant and claims.get("tenant_key") != config.allowed_tenant)):
        raise HTTPException(401, "请登录飞书后审查岗位草稿。", headers=_PRIVATE_HEADERS)
    if request.method not in {"GET", "HEAD"} and request.headers.get("origin") != config.origin:
        raise HTTPException(403, "请从当前工作台审查岗位草稿。", headers=_PRIVATE_HEADERS)
    response.headers.update(_PRIVATE_HEADERS)
    owner = job_drafts.DraftOwner(claims["tenant_key"], claims["chat_id"], claims["open_id"])
    return ReviewAccess(draft_id, config, owner)


def _parse_proof(access: ReviewAccess, text: str, conflicts: list[JobConflict]) -> str:
    basis = sorted((item.question, sorted(item.quotes)) for item in conflicts)
    choices = sorted((item.question, sorted(item.quotes), item.selected or "") for item in conflicts)
    source = [str(access.draft_id), text.strip()]
    return ".".join([
        _signature(access.config, "parse-basis", _json_bytes([*source, basis])),
        _signature(access.config, "parse-choices", _json_bytes([*source, choices])),
    ])


def _check_proof(
    access: ReviewAccess, text: str, conflicts: list[JobConflict], proof: str, *, confirmed: bool,
) -> None:
    expected = _parse_proof(access, text, conflicts)
    if not confirmed:
        expected, proof = expected.partition(".")[0], proof.partition(".")[0]
    if not proof.isascii() or not hmac.compare_digest(expected, proof):
        raise HTTPException(422, "请重新解析岗位原文，并确认已识别的岗位要求。", headers=_PRIVATE_HEADERS)


class PendingChoice(BaseModel):
    index: int = Field(ge=0)
    quote: str = Field(max_length=jobs.MAX_JD_LENGTH)


class PendingDimension(BaseModel):
    label: str = ""
    description: str = ""
    max_points: str = ""


class ReviewEdits(BaseModel):
    jd_text: str = Field(max_length=jobs.MAX_JD_LENGTH)
    preview: JobDescriptionStructured | None = None
    dimensions: list[ScoringDimension] = Field(default_factory=list, max_length=100)
    score_source: Literal["ai", "fallback"] | None = None
    anchor_drafts: dict[str, str] = Field(default_factory=dict)
    save_name: str = ""
    summary: str = ""
    interview_focus: str = ""
    required_skills: str = ""
    hard_gates: str = ""
    prescreen_text: str = ""
    skip_unrelated: bool = False
    needs_score_update: bool = False
    pending_choice: PendingChoice | None = None
    new_dimension: PendingDimension | None = None
    parse_proof: str = Field(default="", max_length=96)


class DeferRequest(BaseModel):
    revision: int = Field(ge=1)
    edits: ReviewEdits


class SaveRequest(BaseModel):
    revision: int = Field(ge=1)
    profile: SaveJobProfileRequest
    parse_proof: str = Field(max_length=96)


class ReviewParseRequest(ParseJDRequest):
    parse_proof: str = Field(default="", max_length=96)


class DraftResponse(BaseModel):
    id: UUID
    status: Literal["parsing", "review", "failed", "saved"]
    revision: int
    original_text: str
    parsed: ParseJDResponse | None = None
    parse_proof: str = ""
    error: str | None = None
    review_edits: ReviewEdits | None = None
    saved_job_name: str | None = None


def _draft_response(access: ReviewAccess, row: dict) -> DraftResponse:
    draft = DraftResponse.model_validate(row)
    if draft.parsed:
        draft.parse_proof = _parse_proof(access, draft.original_text, draft.parsed.structured.conflicts)
    return draft


def _reviewable(access: ReviewAccess) -> dict:
    row = access.get_draft()
    if row["status"] != "review":
        raise HTTPException(409, "岗位草稿当前无法审查，请重新加载。", headers=_PRIVATE_HEADERS)
    return row


@router.get("/{draft_id}", response_model=DraftResponse)
def read_draft(access: ReviewAccess = Depends(_require_access)):
    return _draft_response(access, access.get_draft())


@router.patch("/{draft_id}", response_model=DraftResponse)
def review_later(body: DeferRequest, access: ReviewAccess = Depends(_require_access)):
    _reviewable(access)
    edits = body.edits.model_dump()
    if len(_json_bytes(edits)) > 256_000:
        raise HTTPException(422, "岗位审查暂存内容过长，请缩短后再保存。", headers=_PRIVATE_HEADERS)
    row = job_drafts.defer_review(access.owner, access.draft_id, body.revision, edits)
    if not row:
        raise HTTPException(409, "草稿状态或版本已更新，请重新加载后再审查。", headers=_PRIVATE_HEADERS)
    return _draft_response(access, row)


@router.post("/{draft_id}/parse")
async def parse_review(body: ReviewParseRequest, access: ReviewAccess = Depends(_require_access)):
    row = await run_in_threadpool(_reviewable, access)
    if body.conflicts:
        _check_proof(access, body.jd_text, body.conflicts, body.parse_proof, confirmed=False)
    original = ParseJDResponse.model_validate(row["parsed"])
    if not body.conflicts and original.structured.conflicts and body.jd_text.strip() == row["original_text"].strip():
        result = original
    else:
        result = await jobs.parse_jd(body)
    return {"result": result, "parse_proof": _parse_proof(access, body.jd_text, result.structured.conflicts)}


@router.post("/{draft_id}/preview")
def preview_review(body: ParseJDRequest, access: ReviewAccess = Depends(_require_access)):
    _reviewable(access)
    if len(body.jd_text) > jobs.MAX_JD_LENGTH:
        raise HTTPException(422, "单个岗位描述最多 20,000 字符。", headers=_PRIVATE_HEADERS)
    return jobs.preview_job(body)


@router.post("/{draft_id}/prescreen/defaults")
async def prescreen_review(body: ParseJDRequest, access: ReviewAccess = Depends(_require_access)):
    await run_in_threadpool(_reviewable, access)
    return await jobs.prescreen_defaults(body)


@router.post("/{draft_id}/save", response_model=SaveJobProfileResponse)
def save_review(body: SaveRequest, access: ReviewAccess = Depends(_require_access)):
    profile = body.profile
    _check_proof(access, profile.jd_text, profile.structured.conflicts, body.parse_proof, confirmed=True)
    jobs.validate_job_profile(profile)
    request_key = hashlib.sha256(_json_bytes(profile.model_dump(mode="json"))).hexdigest()
    try:
        job = job_drafts.save_draft(
            access.owner, access.draft_id, body.revision,
            lambda conn: jobs.store_job(profile, create=True, conn=conn), request_key=request_key,
        )
    except job_drafts.DraftNotFound:
        raise HTTPException(404, "找不到当前飞书账号的岗位草稿。", headers=_PRIVATE_HEADERS) from None
    except job_drafts.DraftStateConflict as exc:
        raise HTTPException(409, str(exc), headers=_PRIVATE_HEADERS) from None
    return SaveJobProfileResponse(job=job)
